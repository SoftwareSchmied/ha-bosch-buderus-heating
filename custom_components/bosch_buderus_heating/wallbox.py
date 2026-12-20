"""PointT wallbox adapter for the cp0 objects and single values.

The three objects ``telemetry``, ``conf`` and ``info`` are polled as before.
Single values (``conf/locked`` ...) are read only once the control
platforms ask for them: once to learn whether they exist and are writeable,
and again in the configuration interval while an enabled entity shows
them. Writes and commands live in ``wallbox_control``.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from math import isfinite
from time import monotonic
from typing import TYPE_CHECKING, Final, Literal

from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from .cloud_hold import GRACE_MAX_SECONDS
from .configuration_access import EntryConfiguration
from .const import DOMAIN, PollingProfile
from .coordinator import POLL_DUE_TOLERANCE_SECONDS
from .family_hold import CloudHoldCoordinator, explicit_refusal
from .name_match import same_as_any
from .numbers import finite_number_or_text
from .pointt import AuthenticationError, Gateway, PointTClient, PointTError
from .pointt.exceptions import ProtocolError, RateLimited, ResourceError
from .pointt.wallbox_paths import GATEWAY_READ_PATHS
from .wallbox_connection import REFUSED_FOR_GOOD, ConnectionStates
from .wallbox_details import detail_names, parse_details
from .wallbox_history import (
    MAX_UNKNOWN_NAMES as MAX_UNKNOWN_NAMES,
)
from .wallbox_history import (
    WallboxHistory,
    history_enabled,
    safe_field_names,
)
from .wallbox_leaves import (
    LEAVES,
    Firmware,
    Leaf,
    firmware_reaches,
    firmware_version,
    flag_text,
    parse_leaf,
)
from .wallbox_options import coordinator_settings
from .write_trace import WriteTraces

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from . import BoschBuderusConfigEntry

type Section = Literal["telemetry", "conf", "info"]
type Reading = str | float | int | datetime | None
SECTIONS: tuple[Section, ...] = ("telemetry", "conf", "info")
STATES = {
    "Init": "initializing",
    "Available": "available",
    "Authenticated": "authenticated",
    "Preparing": "preparing",
    "Charging": "charging",
    "SuspendedEV": "suspended_ev",
    "SuspendedEVSE": "suspended_evse",
    "Faulted": "faulted",
    "Locked": "locked",
    "Limited": "limited",
    "PhaseSwitch": "phase_switch",
}
# The limiting source the wallbox reports, as HA state keys.
LIMITERS: Final = {
    "none": "none",
    "nocar": "no_car",
    "derating": "derating",
    "key": "key",
    "paragraph14a": "paragraph_14a",
    "app": "app",
    "web": "web",
    "emma": "energy_manager",
    "modbustcp": "modbus_tcp",
    "ocpp": "ocpp",
    "loadbalancer": "load_balancer",
    "watchdog": "watchdog",
    "pv": "solar",
    "dynLmm": "dynamic_load_management",
    "staticLmm": "static_load_management",
    "powermeterFailSafe": "meter_fail_safe",
    "extlimit": "external_limit",
}
ENERGY_MANAGER_STATES: Final = {
    "inactive": "inactive",
    "activeCh": "active_heating",
    "activeDhw": "active_hot_water",
    "activeEm": "active_energy_manager",
}
# At most this many single values are read in one polling cycle.
MAX_LEAF_READS: Final = 4
# L-28: single values read only while their object field is unknown (the
# field of the object first, the single value as fallback).
FALLBACK_LEAVES: Final[dict[str, tuple[Section, str]]] = {
    "telemetry/emStatus": ("telemetry", "energy_manager"),
}
# The fields the object parsers read; every other key of an answer is only
# counted by name (diagnostics), never by value.
KNOWN_FIELDS: Final[dict[str, frozenset[str]]] = {
    "telemetry": frozenset(
        {
            "meter",
            "energyTotal",
            "wbState",
            "activeChargingTime",
            "limit",
            "chargingStart",
            "limiter",
            "energymanager",
            "emStatus",
        }
    )
    | detail_names("telemetry"),
    "conf": frozenset({"wallboxMode", "chargingStrategy", "locked", "auth", "label"})
    | detail_names("conf"),
    "info": frozenset(
        {
            "hwCurrentLimit",
            "productName",
            "softwareVersion",
            "paragraph14aConfigured",
            "paragraph14aActive",
            "relaisAvailable",
        }
    )
    | detail_names("info"),
}
_LOGGER = logging.getLogger(__name__)


def is_wallbox(gateway: Gateway) -> bool:
    """Use the reported transport family, never a retail-name substring."""
    return same_as_any(gateway.device_type, ("commodule", "commodule2"))


def _number(value: object) -> float | None:
    """A number the wallbox sends as text or as a JSON number."""
    number = finite_number_or_text(value, max_length=64)
    return number if number is not None and number >= 0 else None


# No wallbox counts a billion kWh; anything larger is a faulty answer.
_MAX_LIFETIME_KWH: Final = 1e9


def _amount(value: object) -> float | None:
    """A reported lifetime counter in kWh: finite, above 0 and plausible.

    Exactly 0 is unknown: a counter that falls to 0 for one reading and then
    returns would be added by Home Assistant as a jump of its whole value.
    """
    if isinstance(value, str):
        number = _number(value)
    elif isinstance(value, bool) or not isinstance(value, int | float):
        return None
    elif isinstance(value, int) and abs(value) > _MAX_LIFETIME_KWH:
        # float() of a huge integer would raise OverflowError.
        return None
    else:
        number = float(value)
    if number is None or not isfinite(number):
        return None
    return number if 0 < number <= _MAX_LIFETIME_KWH else None


def _text(value: object) -> str | None:
    if (
        isinstance(value, str)
        and 0 < len(value.strip()) <= 128
        and all(character.isprintable() for character in value)
    ):
        return value.strip()
    return None


def _on_off(value: object) -> str | None:
    text = value.strip().lower() if isinstance(value, str) else None
    return text if text in ("on", "off") else None


def _token(value: object) -> str | None:
    """A short printable token kept for the control rules, never displayed."""
    if (
        isinstance(value, str)
        and 0 < len(value) <= 64
        and all(character.isprintable() for character in value)
    ):
        return value
    return None


def _timestamp(value: object) -> datetime | None:
    """A time with an offset as given; X102: one without is local time of
    Home Assistant, as the times of the charge log."""
    if not isinstance(value, str) or len(value) > 64 or "T" not in value.upper():
        return None  # a date alone is no time
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        return parsed
    return parsed.replace(tzinfo=dt_util.get_default_time_zone())


# The largest charging time kept, in minutes.
_MAX_MINUTES: Final = 2**63 - 1


def _minutes(value: object) -> int | None:
    """X102: whole minutes as a JSON integer, as text or as a whole decimal
    ("45", 45.0); never negative."""
    if type(value) is int:
        return value if 0 <= value <= _MAX_MINUTES else None
    number = _number(value)
    if number is None or not number.is_integer() or number > _MAX_MINUTES:
        return None
    return int(number)


@dataclass(frozen=True, slots=True)
class SectionSnapshot:
    """Retain only interpreted, allowlisted fields from one response."""

    values: dict[str, Reading] = field(default_factory=dict)
    received: float = 0
    error: str | None = None
    # Names (never values) of keys the parser does not read, and how many
    # keys had no plain-token name or exceeded the limit.
    unknown_names: tuple[str, ...] = ()
    unnamed_count: int = 0


def unknown_field_names(
    section: Section, raw: dict[object, object]
) -> tuple[tuple[str, ...], int]:
    """The sorted safe names of keys no parser reads, and the rest's count."""
    return safe_field_names(raw, KNOWN_FIELDS[section])


def _limiter(raw: dict[object, object]) -> str | None:
    """The limiting source as a state key; "none" when the field is missing."""
    if "limiter" not in raw:
        return LIMITERS["none"]
    limiter = raw.get("limiter")
    return LIMITERS.get(limiter) if isinstance(limiter, str) else None


def parse_section(section: Section, payload: object) -> SectionSnapshot:
    """Parse object envelopes without defaulting missing or invalid data to zero."""
    if not isinstance(payload, dict) or not isinstance(payload.get("values"), dict):
        raise ProtocolError("Invalid wallbox object envelope")
    raw = payload["values"]
    values: dict[str, Reading]
    if section == "telemetry":
        meter = raw.get("meter")
        parts = (
            meter.split(";") if isinstance(meter, str) and len(meter) <= 1024 else []
        )
        # The meter reads "<power in W>;<energy of the charge in kWh>".
        power = _number(parts[0]) if len(parts) >= 2 else None
        energy = _number(parts[-1]) if len(parts) >= 2 else None
        state = raw.get("wbState")
        duration = raw.get("activeChargingTime")
        values = {
            "state": STATES.get(state) if isinstance(state, str) else None,
            "energy": energy,
            # Lifetime counter in kWh: the wallbox app shows the same total
            # (Power Charge 7000i S, software 5.3.0).
            "energy_total": _amount(raw.get("energyTotal")),
            "power": power / 1000 if power is not None else None,
            "duration": _minutes(duration),
            "current_limit": _number(raw.get("limit")),
            "charging_start": _timestamp(raw.get("chargingStart")),
            # The raw tokens below decide whether a command is allowed.
            "wb_state": state if isinstance(state, str) and state in STATES else None,
            "limiter_token": _token(raw.get("limiter")),
            # S-38: a missing field is "none" (no limit); an empty or
            # unknown text stays unknown.
            "limiter": _limiter(raw),
            "energy_manager_token": _token(raw.get("energymanager")),
            "energy_manager": ENERGY_MANAGER_STATES.get(em_status)
            if isinstance(em_status := raw.get("emStatus"), str)
            else None,
        }
    elif section == "conf":
        mode = raw.get("wallboxMode")
        strategy = raw.get("chargingStrategy")
        values = {
            "role": mode if mode in ("standalone", "leader", "follower") else None,
            "charging_strategy": strategy
            if strategy in ("default", "solar-eco")
            else None,
            "locked": _on_off(raw.get("locked")),
            "authentication": _on_off(raw.get("auth")),
            # Kept for the display-name entity only; never in diagnostics.
            "label": _text(raw.get("label")),
        }
    else:
        values = {
            "hardware_current_limit": _number(raw.get("hwCurrentLimit")),
            "product": _text(raw.get("productName")),
            "software": _text(raw.get("softwareVersion")),
            "grid_friendly_configured": flag_text(raw.get("paragraph14aConfigured")),
            "grid_friendly_active": flag_text(raw.get("paragraph14aActive")),
            "relays_available": flag_text(raw.get("relaisAvailable")),
        }
    # L-29/R-24: the further fields of the object (``wallbox_details``).
    values.update(parse_details(section, raw))
    unknown, unnamed = unknown_field_names(section, raw)
    return SectionSnapshot(
        values, monotonic(), unknown_names=unknown, unnamed_count=unnamed
    )


def _covered_fallbacks(snapshots: dict[Section, SectionSnapshot]) -> frozenset[str]:
    """L-28: the fallback single values whose object field is known now; they
    are not read (also not to learn whether they exist)."""
    covered = set()
    for path, (section, key) in FALLBACK_LEAVES.items():
        snapshot = snapshots.get(section)
        if (
            snapshot is not None
            and snapshot.error is None
            and snapshot.values.get(key) is not None
        ):
            covered.add(path)
    return frozenset(covered)


class WallboxCoordinator(CloudHoldCoordinator[dict[Section, SectionSnapshot]]):
    """Poll a selected wallbox without running generic heating discovery.

    Over a short cloud blip the entities show the last objects and single
    values (see ``family_hold``); a write reads them again and stays strict.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        client: PointTClient,
        gateway: Gateway,
        entry: BoschBuderusConfigEntry,
        *,
        connection_id: str | None = None,
    ) -> None:
        self.connection_id = connection_id
        friendly = (
            EntryConfiguration(entry, connection_id).polling_profile()
            is PollingProfile.CLOUD_FRIENDLY
        )
        self.fast_interval = 120 if friendly else 60
        self.intervals: dict[Section, int] = {
            "telemetry": self.fast_interval,
            "conf": 600 if friendly else 300,
            "info": 1800 if friendly else 900,
        }
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} wallbox",
            update_interval=timedelta(seconds=self.fast_interval),
            config_entry=entry,
        )
        self.client = client
        self.gateway = gateway
        self.data = {}
        # The objects of the last good cycle while a failed one is held.
        self._held_data: dict[Section, SectionSnapshot] = {}
        self._next: dict[Section, float] = {}
        self._poll_lock = asyncio.Lock()
        # Single values: read once the control platforms ask (``want_leaves``).
        self.leaves_wanted = False
        self.leaves: dict[str, Leaf] = {}
        # 403/404/406: not read again until the firmware changes or the
        # integration starts again.
        self.leaf_errors: dict[str, str] = {}
        # X83: any other refusal (such as 428 or 423, which concern the whole
        # gateway) or an unusable answer: read again in the next
        # configuration interval.
        self.leaf_retry: dict[str, str] = {}
        self._leaf_next: dict[str, float] = {}
        self._leaf_demand: dict[str, int] = {}
        self._firmware_text: str | None = None
        # Opt-in history (the wallbox option); nothing is read while it is off.
        self.history = WallboxHistory(interval=1800 if not friendly else 3600)
        # P19.4: Wi-Fi and LAN state of the wallbox gateway (diagnostic).
        self.connection = ConnectionStates()
        # Writes: the last command (5-second spacing) and counters without
        # values for the diagnostics.
        self.last_command: float | None = None
        self.write_counts: dict[str, int] = {}
        # P51b (X115): the traces of the last changes (diagnostics).
        self.write_traces = WriteTraces()

    def reading(self, section: Section, key: str) -> Reading:
        """Expire values even while a later request is still pending."""
        snapshot = self.shown_section(section) if self.section_fresh(section) else None
        return snapshot.values.get(key) if snapshot is not None else None

    def shown_section(self, section: Section) -> SectionSnapshot | None:
        """The object as displayed: current, or the last good one over a short
        cloud blip; None when missing, outdated or answered with an error."""
        window: float = 2 * self.intervals[section]
        if self.last_update_success:
            snapshot = self.data.get(section)
        elif self.cloud_holding():
            snapshot = self._held_data.get(section)
            window += GRACE_MAX_SECONDS
        else:
            return None
        if (
            snapshot is None
            or snapshot.error is not None
            or monotonic() - snapshot.received > window
        ):
            return None
        return snapshot

    def section_fresh(self, section: Section) -> bool:
        return self.shown_section(section) is not None

    async def _async_update_data(self) -> dict[Section, SectionSnapshot]:
        async with self._poll_lock:
            try:
                return await self.hold_cycle(self._read_due_sections)
            finally:
                self.settle_hold()

    async def _read_due_sections(self) -> dict[Section, SectionSnapshot]:
        snapshots = dict(self.data)
        for section in SECTIONS:
            # HA may fire just before the exact section deadline; the shared
            # tolerance keeps the cadence without touching error or rate-limit
            # pauses, which the PointT transport enforces before every request.
            if monotonic() + POLL_DUE_TOLERANCE_SECONDS < self._next.get(section, 0):
                continue
            try:
                payload = await self.client.get_wallbox_section(
                    self.gateway.gateway_id, section
                )
                snapshots[section] = parse_section(section, payload)
            except (ResourceError, ProtocolError) as err:
                category = (
                    f"http_{err.status}"
                    if isinstance(err, ResourceError)
                    else "invalid_payload"
                )
                snapshots[section] = SectionSnapshot(error=category)
            except PointTError as err:
                category = (
                    "authentication"
                    if isinstance(err, AuthenticationError)
                    else "request_failed"
                )
                if isinstance(err, RateLimited):
                    category = "rate_limited"
                # The objects read until now stay shown over a short blip.
                good = {
                    part: item for part, item in snapshots.items() if item.error is None
                }
                self._held_data = {**self._held_data, **good}
                self.data = {part: SectionSnapshot(error=category) for part in SECTIONS}
                self._next.clear()
                if explicit_refusal(getattr(err, "status", None)):
                    self.hold_refuses()
                if isinstance(err, AuthenticationError):
                    raise ConfigEntryAuthFailed(
                        "Wallbox authentication failed"
                    ) from err
                raise UpdateFailed("Wallbox request failed") from err
            self._next[section] = monotonic() + self.intervals[section]
        info = snapshots.get("info")
        if info is not None and info.error is None:
            self._note_firmware(info.values.get("software"))
        await self._read_due_leaves(snapshots)
        await self.connection.read_due(
            self.client,
            self.gateway.gateway_id,
            wanted=self.leaves_wanted,
            interval=self.intervals["info"],
            tolerance=POLL_DUE_TOLERANCE_SECONDS,
        )
        await self._read_history()
        self._held_data = {}
        return snapshots

    async def _read_history(self) -> None:
        await self.history.read_due(
            self.client,
            self.gateway.gateway_id,
            enabled=history_enabled(coordinator_settings(self)),
            local_now=dt_util.now(),
            tolerance=POLL_DUE_TOLERANCE_SECONDS,
        )

    # Single values ----------------------------------------------------------

    def want_leaves(self) -> None:
        """The control platforms are set up: learn which values exist."""
        self.leaves_wanted = True

    def firmware(self) -> Firmware | None:
        """The last reported software version, as a comparable triple."""
        return firmware_version(self._firmware_text)

    def _note_firmware(self, software: object) -> None:
        text = software if isinstance(software, str) else None
        if text is not None and text != self._firmware_text:
            if self._firmware_text is not None:
                # New firmware may bring values an older one refused.
                self.leaf_errors.clear()
                self.history.new_software()
                self.connection.new_software()
            self._firmware_text = text

    def leaf(self, path: str) -> Leaf | None:
        """The last answer of a single value, however old (its capability)."""
        return self.leaves.get(path)

    def leaf_fresh(self, path: str) -> bool:
        leaf = self.leaves.get(path)
        window: float = 2 * self.intervals["conf"]
        if self.last_update_success:
            pass
        elif self.cloud_holding():
            window += GRACE_MAX_SECONDS
        else:
            return False
        return (
            leaf is not None
            and path not in self.leaf_errors
            and monotonic() - leaf.received <= window
        )

    def leaf_value(self, path: str) -> object:
        """A single value while it is current, else None."""
        leaf = self.leaves.get(path)
        return leaf.value if leaf is not None and self.leaf_fresh(path) else None

    def demand_leaf(self, path: str) -> Callable[[], None]:
        """An enabled entity shows this value: poll it in the configuration
        interval until the returned function is called. A connection state
        of the gateway is read in the information interval instead."""
        if path in GATEWAY_READ_PATHS:
            return self.connection.want(path)
        self._leaf_demand[path] = self._leaf_demand.get(path, 0) + 1
        if not self.leaf_fresh(path):
            self._leaf_next[path] = 0

        def release() -> None:
            remaining = self._leaf_demand.get(path, 0) - 1
            if remaining > 0:
                self._leaf_demand[path] = remaining
            else:
                self._leaf_demand.pop(path, None)

        return release

    def _due_leaves(
        self, snapshots: dict[Section, SectionSnapshot] | None = None
    ) -> list[str]:
        now = monotonic() + POLL_DUE_TOLERANCE_SECONDS
        covered = _covered_fallbacks(snapshots if snapshots is not None else self.data)
        firmware = self.firmware()
        polled = sorted(
            (
                path
                for path in self._leaf_demand
                if path in LEAVES
                # Asked for the first time in the order of LEAVES (below).
                and path in self.leaves
                # An entity may show a value an older firmware does not have
                # (an info field as fallback): it is not asked for there.
                and firmware_reaches(firmware, LEAVES[path].firmware)
                and path not in self.leaf_errors
                and path not in covered
                and self._leaf_next.get(path, 0) <= now
            ),
            key=lambda path: self._leaf_next.get(path, 0),
        )
        unknown = [
            path
            for path, spec in LEAVES.items()
            if self.leaves_wanted
            and path not in self.leaves
            and path not in self.leaf_errors
            and path not in polled
            and path not in covered
            # X83: a value refused for a while waits for its next interval.
            and (path not in self.leaf_retry or self._leaf_next.get(path, 0) <= now)
            and firmware is not None
            and firmware_reaches(firmware, spec.firmware)
        ]
        return [*polled, *unknown][:MAX_LEAF_READS]

    async def _read_due_leaves(
        self, snapshots: dict[Section, SectionSnapshot] | None = None
    ) -> None:
        getter = getattr(self.client, "get_wallbox_leaf", None)
        if getter is None:
            return
        for path in self._due_leaves(snapshots):
            try:
                payload = await getter(self.gateway.gateway_id, path)
                self.leaves[path] = parse_leaf(LEAVES[path], payload, monotonic())
                self.leaf_errors.pop(path, None)
                self.leaf_retry.pop(path, None)
            except ResourceError as err:
                if err.status in REFUSED_FOR_GOOD:
                    self.leaf_errors[path] = f"http_{err.status}"
                else:
                    self.leaf_retry[path] = f"http_{err.status}"
            except ProtocolError:
                self.leaf_retry[path] = "invalid_payload"
            except PointTError:
                # A transport or account problem ends the single reads of
                # this cycle; the objects already read stay valid.
                return
            self._leaf_next[path] = monotonic() + self.intervals["conf"]

    def connection_state(self, path: str) -> str | None:
        """A connection state of the gateway while it is current, else None."""
        stamp = self.connection.received.get(path)
        window: float = 2 * self.intervals["info"]
        if self.last_update_success:
            pass
        elif self.cloud_holding():
            window += GRACE_MAX_SECONDS
        else:
            return None
        if (
            stamp is None
            or path in self.connection.errors
            or monotonic() - stamp > window
        ):
            return None
        return self.connection.values.get(path)

    def store_leaf(self, path: str, leaf: Leaf) -> None:
        """A fresh reading of a write transaction."""
        self.leaves[path] = leaf
        self.leaf_errors.pop(path, None)
        self.leaf_retry.pop(path, None)
        self._leaf_next[path] = monotonic() + self.intervals["conf"]

    def store_section(self, section: Section, snapshot: SectionSnapshot) -> None:
        """A fresh object read by a write transaction."""
        self.data = {**self.data, section: snapshot}
        if section == "info":
            self._note_firmware(snapshot.values.get("software"))

    # Controls ---------------------------------------------------------------

    def control_status(self) -> tuple[str | None, datetime | None]:
        """Why the cloud cannot take a command now (``cloud_down_error``)."""
        if isinstance(self.last_exception, ConfigEntryAuthFailed):
            return "auth_required", None
        shared = getattr(getattr(self.client, "backoff", None), "remaining", 0.0)
        if isinstance(shared, int | float) and shared > 0:
            return "rate_limited", None
        if not self.last_update_success:
            return "cloud_unreachable", None
        return None, None

    @property
    def poll_lock(self) -> asyncio.Lock:
        """Held by every poll and every write: a write never runs while the
        wallbox is being read."""
        return self._poll_lock

    def diagnostics(self) -> dict[str, object]:
        """Describe shape and freshness without identifiers, raw values or names."""
        return {
            "profile": "pointt_wallbox_cp0",
            "write_support": True,
            # Single values by state, never their contents, and write
            # outcomes as counters only.
            "values": {
                "known": sorted(self.leaves),
                "writeable": sorted(
                    path for path, leaf in self.leaves.items() if leaf.writeable
                ),
                "refused": dict(sorted(self.leaf_errors.items())),
                # X83: refused for a while, read again in the next interval.
                "retrying": dict(sorted(self.leaf_retry.items())),
                "polled": sorted(self._leaf_demand),
            },
            "cloud_hold": self.hold_diagnostics(),
            "firmware_known": self.firmware() is not None,
            "write_counts": dict(sorted(self.write_counts.items())),
            # P51b (X115): the last changes with their requests and answers;
            # masked paths and fixed codes, never a value.
            "write_traces": self.write_traces.as_dict(),
            "history": self.history.diagnostics(),
            # P19.4: the gateway state paths, never their values.
            "connection": self.connection.diagnostics(),
            "sections": {
                section: {
                    "error": snapshot.error,
                    "valid_field_count": sum(
                        value is not None for value in snapshot.values.values()
                    ),
                    "invalid_field_count": sum(
                        value is None for value in snapshot.values.values()
                    ),
                    "fresh": self.section_fresh(section),
                    "interval_seconds": self.intervals[section],
                    # Names only (no values) of keys no parser reads.
                    "unknown_field_names": list(snapshot.unknown_names),
                    "unnamed_field_count": snapshot.unnamed_count,
                }
                for section, snapshot in self.data.items()
            },
        }
