"""The store of the request gate (Plan 3.7, 3.13, 3.17; package OA-2b).

``bosch_buderus_heating.request_gate`` keeps what the request gate and the
cleanup of local single entities need over a restart. This module is its
only writer (one instance per Home Assistant, ``gate_store``);
everything else goes through its methods. Version 1 holds:

* ``gateways``: per gateway under a running number, the gateway named only
  by a hash of its ID (as the fault store names it): the TAT, quota and
  window of the daily rule, the request book (96 + 1 slots of a quarter of
  an hour per purpose), the pause of the gateway and the cooldowns of written
  paths, with the wall time of the last update. A gateway expires 24 h
  after it. Optional: the book of other programs (``foreign``, 96 + 1
  slots, OA-UX2 Teil B); a record without it (an earlier version) reads
  with an empty one, an unreadable row of it is left out alone.
* ``gates``: per request gate the step of its access pause and the wall time
  of its last 429; the access pause itself is a row of ``cloud_pauses`` for
  every access of the gate (``GATE_SERVICE``).
* ``accesses``: per access (``<entry_id>:<connection_id>``) its sign-in epoch,
  the permission and the discovery progress per gateway; a new epoch drops
  them, they go with the access or the entry. Optional (ON-2 P10, written
  only when known, so an earlier reader reads the rest unchanged): whether
  the Open Web API ended for the access (``ended``) and per gateway (by its
  hash) whether its note "not supported" is due (``unsupported``).
* ``plants``: per plant (``<entry_id>:<target_id>``) the marker of the
  cleanup of local single entities (E16, format 1), owned by
  ``local_only_cleanup``; it stays over a new epoch and the removal of an
  access and goes only with its entry.

Saving: a pause, a cooldown, the permission and a new marker at once; the
book, the discovery progress and the updates of a marker at most 60 s later
and when Home Assistant stops. The file is created with its first content
(D14): an installation without such content never gets one; when the last
content goes, the file goes too. A file of a
higher store version is never overwritten: it is read as far as possible
and the state stays in memory. A missing or damaged file starts empty (the
gate is then in its state "unknown", never locked); an unreadable record is
left out. Orphaned sections and access pause rows are removed at the start.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from time import time
from typing import Any, Final, TypeGuard

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import UnsupportedStorageVersionError
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from .cloud_pauses import GATE_SERVICE, ConnectionKey, cloud_pause_store, service_key
from .const import DOMAIN
from .gcra import BOOK_SLOTS
from .log_helpers import log_failure
from .numbers import finite
from .request_gate import (
    ACCESS_PAUSE_MAX_SECONDS,
    SNAPSHOT_VERSION,
    GateClock,
    Purpose,
    RequestGate,
    SystemClock,
)

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION: Final = 1
STORAGE_MINOR_VERSION: Final = 1
STORAGE_KEY: Final = f"{DOMAIN}.request_gate"
# The book and other frequent changes are saved at most this much later.
SAVE_DELAY_SECONDS: Final = 60.0
# A gateway expires this long after its last update.
GATEWAY_LIFETIME_SECONDS: Final = 86400.0
CLEANUP_MARKER_FORMAT: Final = 1
PERMISSIONS: Final = ("unknown", "read_only", "read_write")
# The limits of each section.
MAX_GATES: Final = 8
MAX_GATEWAYS: Final = 64
MAX_ACCESSES: Final = 64
MAX_PLANTS: Final = 256
# The candidates of one plant whose first finding a marker keeps.
MAX_FINDINGS: Final = 512
_FINDING: Final = re.compile(r"[0-9a-f]{16}")
MAX_COOLDOWNS: Final = 64
# 96 + 1 slots for every purpose and the reconciled shortfall.
MAX_BOOK_ROWS: Final = BOOK_SLOTS * (len(Purpose) + 1)
# The slots of the book of other programs (OA-UX2 Teil B).
MAX_FOREIGN_ROWS: Final = BOOK_SLOTS
MAX_PROGRESS_ITEMS: Final = 512
MAX_TEXT: Final = 256
# A wall time or a duration beyond this is no time of this world.
_MAX_TIME: Final = 1e12
_MAX_QUOTA: Final = 2**31
_SECTIONS: Final = ("gateways", "gates", "accesses", "plants")
_DIGEST = re.compile(r"[0-9a-f]{16}")
# Only ASCII digits: str.isdigit also takes "²" or "٣" (int() fails or reads it).
_NUMBER = re.compile(r"[0-9]{1,6}")
_NAME = re.compile(r"[a-z][a-z0-9_]{0,63}")

_STORES: HassKey[RequestGateStore] = HassKey(f"{DOMAIN}.request_gate_store")


def gateway_digest(gateway_id: str) -> str:
    """The name of a gateway in the store: a hash, never its ID."""
    return hashlib.sha256(gateway_id.encode()).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class CleanupMarker:
    """The marker of the cleanup of local single entities of one plant
    (Plan 3.16 rules 4 and 5; its content belongs to local_only_cleanup)."""

    integration_version: str
    last_seen: float
    fingerprint: str
    first_finding: float | None = None
    # The first finding of each candidate (rule 5 per entry): a hash of its
    # unique ID (never the ID, which names the gateway) and the wall time;
    # sorted. Written only when there is one, so an older reader of format 1
    # reads the rest unchanged.
    findings: tuple[tuple[str, float], ...] = ()

    def to_data(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "format": CLEANUP_MARKER_FORMAT,
            "version": self.integration_version,
            "last_seen": self.last_seen,
            "fingerprint": self.fingerprint,
            "first_finding": self.first_finding,
        }
        if self.findings:
            data["findings"] = dict(self.findings)
        return data

    @classmethod
    def from_data(cls, data: object) -> CleanupMarker | None:
        """The marker of a stored record, None for anything unreadable."""
        if not isinstance(data, Mapping) or data.get("format") != CLEANUP_MARKER_FORMAT:
            return None
        version, fingerprint = data.get("version"), data.get("fingerprint")
        last_seen, first = data.get("last_seen"), data.get("first_finding")
        if (
            not _text(version)
            or not _text(fingerprint)
            or not _time(last_seen)
            or (first is not None and not _time(first))
        ):
            return None
        stored = data.get("findings", {})
        if (
            not isinstance(stored, Mapping)
            or len(stored) > MAX_FINDINGS
            or not all(
                isinstance(key, str) and _FINDING.fullmatch(key) and _time(when)
                for key, when in stored.items()
            )
        ):
            return None
        return cls(
            version,
            float(last_seen),
            fingerprint,
            None if first is None else float(first),
            tuple(sorted((key, float(when)) for key, when in stored.items())),
        )


def _text(value: object) -> TypeGuard[str]:
    return isinstance(value, str) and 0 < len(value) <= MAX_TEXT


def _time(value: object) -> TypeGuard[int | float]:
    return finite(value) and abs(value) <= _MAX_TIME


def _identifier(value: object) -> TypeGuard[str]:
    return (
        _text(value)
        and value.isprintable()
        and not any(character.isspace() for character in value)
    )


def _key(owner: str, item: str) -> str:
    return f"{owner}:{item}"


def _split(key: object) -> tuple[str, str] | None:
    """The entry and the access or plant of a section key."""
    if not isinstance(key, str):
        return None
    owner, colon, item = key.partition(":")
    if not colon or not _identifier(owner) or not _identifier(item):
        return None
    return owner, item


def _gate_state(record: Mapping[str, Any]) -> dict[str, Any] | None:
    """The state of a gateway as the request gate takes it back
    (``RequestGate(restored=...)``), None if a part is unreadable.

    TOR-KL KL-B2: fields of the record this version does not know are read
    over and not written again. The record is rebuilt from the live gate at
    every save; a field of a later version kept beside it would no longer
    fit the TAT and the books written anew (stale data passed on unchecked).
    Every field of the record is optional and only a cache of 24 h: a later
    version starts it empty again. A field that has to survive needs a
    higher minor version, and this version never writes such a file
    (``_NewerStore``)."""
    tat, quota, window = record.get("tat"), record.get("quota"), record.get("window")
    pause, book, cooldowns = (
        record.get("pause_until"),
        record.get("book"),
        record.get("cooldowns"),
    )
    if (
        (tat is not None and not _time(tat))
        or type(quota) is not int
        or not 0 < quota <= _MAX_QUOTA
        or not _time(window)
        or window <= 0
        or (pause is not None and not _time(pause))
        or not isinstance(book, list)
        or len(book) > MAX_BOOK_ROWS
        or not isinstance(cooldowns, Mapping)
        or len(cooldowns) > MAX_COOLDOWNS
    ):
        return None
    rows: list[list[Any]] = []
    for row in book:
        if (
            not isinstance(row, list)
            or len(row) != 3
            or not _time(row[0])
            or not isinstance(row[1], str)
            or not 0 < len(row[1]) <= 32
            or not finite(row[2])
            or not 0 <= row[2] <= _MAX_QUOTA
        ):
            return None
        rows.append([float(row[0]), row[1], float(row[2])])
    paths: dict[str, float] = {}
    for path, until in cooldowns.items():
        if not _text(path) or not _time(until):
            return None
        paths[path] = float(until)
    foreign = _foreign_rows(record.get("foreign"))
    return {
        "tat": None if tat is None else float(tat),
        "quota": quota,
        "window": float(window),
        "book": rows,
        "pause_until": None if pause is None else float(pause),
        "cooldowns": paths,
        **({"foreign": foreign} if foreign else {}),
    }


def _foreign_rows(rows: object) -> list[list[float]]:
    """The book of other programs of a gateway (OA-UX2 Teil B): optional; a
    row that is no [wall time, positive amount] pair is left out on its own
    (the rest of the record stays), at most MAX_FOREIGN_ROWS rows."""
    found: list[list[float]] = []
    for row in rows if isinstance(rows, list) else ():
        if (
            isinstance(row, list)
            and len(row) == 2
            and _time(row[0])
            and finite(row[1])
            and 0 < row[1] <= _MAX_QUOTA
        ):
            found.append([float(row[0]), float(row[1])])
    return found[-MAX_FOREIGN_ROWS:]


class _NewerStore(Exception):
    """A file of a higher minor version: read, never written."""

    def __init__(self, data: object) -> None:
        super().__init__("newer store version")
        self.data = data


class _GateStore(Store[dict[str, Any]]):
    async def _async_migrate_func(
        self,
        old_major_version: int,
        old_minor_version: int,
        old_data: dict[str, Any],
    ) -> dict[str, Any]:
        """Version 1 is the first; a higher one is never written over."""
        if (old_major_version, old_minor_version) > (
            STORAGE_VERSION,
            STORAGE_MINOR_VERSION,
        ):
            raise _NewerStore(old_data)
        return old_data


class _AccessPause:
    """The access pause of a request gate as seen by one access: what
    cloud_pauses keeps as the row of this access."""

    def __init__(self, binding: GateBinding) -> None:
        self._binding = binding
        self.restored = False
        self.on_change: Callable[[], None] | None = None

    @property
    def remaining(self) -> float:
        return self._binding.access_pause_remaining()

    def restore(self, remaining: float) -> None:
        if self._binding.restore_access_pause(remaining):
            self.restored = True


class GateBinding:
    """One request gate and the store: what it gets back when it is built
    (``restored``), the listener of its changes (``changed``) and the rows of
    its access pause in cloud_pauses, one per access.

    One binding per gate name for the whole run of Home Assistant; a gate is
    attached after it was built with ``restored`` and detached when its entry
    unloads (its state stays in the store)::

        binding = store.bind_gate("open_web_api", gateways=..., accesses=...)
        gate = RequestGate(policy, restored=binding.restored,
                           on_change=binding.changed)
        binding.attach(gate)
    """

    def __init__(self, store: RequestGateStore, name: str, clock: GateClock) -> None:
        self._store = store
        self.name = name
        self.clock = clock
        self.gate: RequestGate | None = None
        self.restored: dict[str, object] = {}
        self.digests: set[str] = set()
        self._pauses: dict[ConnectionKey, _AccessPause] = {}
        self._pause_until: float | None = None
        self._announced: float | None = None

    @property
    def accesses(self) -> tuple[ConnectionKey, ...]:
        return tuple(self._pauses)

    @callback
    def attach(self, gate: RequestGate) -> None:
        """The gate built with ``restored``; from now on it is saved."""
        if self.gate is not None:
            raise RuntimeError("A request gate is attached already")
        self.gate = gate
        self._announced = self._pause_until

    @callback
    def detach(self) -> None:
        """The gate ends (its entry unloads); its state stays in the store."""
        gate = self.gate
        if gate is None:
            return
        self._store.capture(self)
        self._pause_until = self._gate_pause(gate)
        self.gate = None
        self._store.save_later()

    @callback
    def changed(self, urgent: bool) -> None:
        """The listener of the gate (``on_change``): a pause or a cooldown at
        once, the book at most 60 s later."""
        if self.gate is None:
            return
        if urgent:
            self._announce_access_pause()
            self._store.save_now()
        else:
            self._store.save_later()

    @callback
    def add_access(self, entry_id: str, connection_id: str) -> None:
        """An access of the gate: its row of the access pause."""
        key = (entry_id, connection_id)
        if key in self._pauses:
            return
        pause = self._pauses[key] = _AccessPause(self)
        pauses = cloud_pause_store(self._store.hass)
        pauses.attach(service_key(key, GATE_SERVICE), pause)

    @callback
    def remove_access(self, entry_id: str, connection_id: str) -> None:
        """An access left the gate: its row goes."""
        key = (entry_id, connection_id)
        if self._pauses.pop(key, None) is not None:
            cloud_pause_store(self._store.hass).discard(service_key(key, GATE_SERVICE))

    def access_pause_remaining(self) -> float:
        """The rest of the access pause in seconds (0 without one)."""
        gate = self.gate
        until = self._gate_pause(gate) if gate is not None else self._pause_until
        if until is None:
            return 0.0
        return max(0.0, until - self.clock.time())

    def restore_access_pause(self, remaining: float) -> bool:
        """A row of cloud_pauses after a restart, before the gate is built
        (a gate built already keeps its own pause)."""
        if self.gate is not None or not finite(remaining) or remaining <= 0:
            return False
        until = self.clock.time() + min(ACCESS_PAUSE_MAX_SECONDS, remaining)
        self._pause_until = max(self._pause_until or until, until)
        return True

    def restored_access(self, gate_state: Mapping[str, Any]) -> dict[str, object]:
        until = self._pause_until
        if until is not None and until <= self.clock.time():
            until = None
        return {
            "pause_until": until,
            "backoff_step": gate_state.get("backoff_step", 0),
            "last_rate_limit": gate_state.get("last_rate_limit"),
        }

    @staticmethod
    def _gate_pause(gate: RequestGate) -> float | None:
        access = gate.snapshot()["access"]
        until = access.get("pause_until") if isinstance(access, Mapping) else None
        return float(until) if finite(until) else None

    def _announce_access_pause(self) -> None:
        """A new access pause reaches every row in cloud_pauses."""
        gate = self.gate
        assert gate is not None
        until = self._gate_pause(gate)
        if until == self._announced:
            return
        self._announced = until
        for pause in self._pauses.values():
            if pause.on_change is not None:
                pause.on_change()


class RequestGateStore:
    """The HA-wide owner of the file of the request gate (see module)."""

    def __init__(
        self, hass: HomeAssistant, *, wall_clock: Callable[[], float] = time
    ) -> None:
        self.hass = hass
        self._store = _GateStore(
            hass,
            STORAGE_VERSION,
            STORAGE_KEY,
            private=True,
            atomic_writes=True,
            minor_version=STORAGE_MINOR_VERSION,
        )
        self._wall_clock = wall_clock
        self._lock = asyncio.Lock()
        self._loaded = False
        self._writable = True
        self._exists = False
        self._newer = False
        self._unreadable = False
        self._due_at: float | None = None
        self._urgent = False
        self._removal: asyncio.Task[None] | None = None
        self._gateways: dict[tuple[str, str], dict[str, Any]] = {}
        self._numbers: dict[tuple[str, str], int] = {}
        self._gates: dict[str, dict[str, Any]] = {}
        self._accesses: dict[str, dict[str, Any]] = {}
        self._plants: dict[str, dict[str, Any]] = {}
        self._later: dict[str, Any] = {}
        self._bindings: dict[str, GateBinding] = {}

    @property
    def store(self) -> Store[dict[str, Any]]:
        return self._store

    # ------------------------------------------------------------ loading
    async def async_initialize(self) -> None:
        """Load once. Missing, damaged or unreadable: start empty; a higher
        version: read it and never write."""
        if self._loaded:
            return
        async with self._lock:
            if self._loaded:
                return
            raw: object = None
            try:
                raw = await self._store.async_load()
            except _NewerStore as newer:
                self._newer, self._writable, raw = True, False, newer.data
            except UnsupportedStorageVersionError:
                self._newer, self._writable = True, False
            except Exception as err:
                log_failure(
                    _LOGGER,
                    logging.WARNING,
                    "The saved state of the request gate could not be read",
                    error=err,
                )
                self._unreadable, self._writable = True, False
            self._exists = raw is not None or self._newer
            try:
                self._read(raw)
            except Exception as err:  # B-025: never a store that cannot start
                log_failure(
                    _LOGGER,
                    logging.WARNING,
                    "The saved state of the request gate could not be read",
                    error=err,
                )
                self._forget_all()
                self._unreadable, self._writable = True, False
            self._loaded = True

    def _read(self, raw: object) -> None:
        if not isinstance(raw, Mapping):
            return
        now = self._wall_clock()
        self._later = {
            key: value
            for key, value in raw.items()
            if isinstance(key, str) and key not in _SECTIONS
        }
        readers: tuple[tuple[str, Callable[[object, object], None]], ...] = (
            (
                "gateways",
                lambda number, record: self._read_gateway(number, record, now),
            ),
            ("gates", self._read_gate),
            ("accesses", self._read_access),
            ("plants", self._read_plant),
        )
        left_out = 0
        failure: Exception | None = None
        for section, read in readers:
            records = raw.get(section)
            for key, record in records.items() if isinstance(records, Mapping) else ():
                try:
                    read(key, record)
                except Exception as err:  # B-025: the record is left out
                    left_out, failure = left_out + 1, err
        if failure is not None:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "%s saved records of the request gate were left out",
                left_out,
                error=failure,
            )

    def _forget_all(self) -> None:
        for section in (
            self._gateways,
            self._numbers,
            self._gates,
            self._accesses,
            self._plants,
            self._later,
        ):
            section.clear()

    def _read_gate(self, name: object, record: object) -> None:
        if (
            len(self._gates) < MAX_GATES
            and isinstance(name, str)
            and _NAME.fullmatch(name)
            and isinstance(record, Mapping)
            and (state := _backoff(record)) is not None
        ):
            self._gates[name] = state

    def _read_access(self, key: object, record: object) -> None:
        if (
            len(self._accesses) < MAX_ACCESSES
            and isinstance(key, str)
            and _split(key) is not None
            and (access := _access_record(record)) is not None
        ):
            self._accesses[key] = access

    def _read_plant(self, key: object, record: object) -> None:
        if (
            len(self._plants) < MAX_PLANTS
            and isinstance(key, str)
            and _split(key) is not None
            and (marker := CleanupMarker.from_data(record)) is not None
        ):
            self._plants[key] = marker.to_data()

    def _read_gateway(self, number: object, record: object, now: float) -> None:
        if (
            len(self._gateways) >= MAX_GATEWAYS
            or not isinstance(number, str)
            or not _NUMBER.fullmatch(number)
            or not isinstance(record, Mapping)
        ):
            return
        name, digest, updated = (
            record.get("gate"),
            record.get("gateway"),
            record.get("updated"),
        )
        if (
            not isinstance(name, str)
            or not _NAME.fullmatch(name)
            or not isinstance(digest, str)
            or not _DIGEST.fullmatch(digest)
            or not _time(updated)
            or now - updated >= GATEWAY_LIFETIME_SECONDS
            or (state := _gate_state(record)) is None
        ):
            return
        key = (name, digest)
        if key in self._gateways or int(number) in self._numbers.values():
            return
        self._gateways[key] = {"updated": float(updated), "state": state}
        self._numbers[key] = int(number)

    # ------------------------------------------------------------ the gate
    @callback
    def bind_gate(
        self,
        name: str,
        *,
        gateways: Iterable[str] = (),
        accesses: Iterable[ConnectionKey] = (),
        clock: GateClock | None = None,
    ) -> GateBinding:
        """The binding of one request gate, with what it gets back for these
        gateways and accesses (load the store and cloud_pauses first)."""
        if not self._loaded:
            raise RuntimeError("The store of the request gate is not loaded")
        if not _NAME.fullmatch(name):
            raise ValueError("A gate name is a lower-case word")
        binding = self._bindings.get(name)
        if binding is None:
            binding = self._bindings[name] = GateBinding(
                self, name, clock or SystemClock()
            )
        elif binding.gate is not None:
            raise RuntimeError("A request gate is attached already")
        elif clock is not None:
            binding.clock = clock
        binding.digests = set()
        for entry_id, connection_id in accesses:
            binding.add_access(entry_id, connection_id)
        scopes: dict[str, object] = {}
        for gateway_id in gateways:
            digest = gateway_digest(gateway_id)
            binding.digests.add(digest)
            record = self._gateways.get((name, digest))
            if record is not None:
                scopes[gateway_id] = _copy_state(record["state"])
        binding.restored = {
            "version": SNAPSHOT_VERSION,
            "scopes": scopes,
            "access": binding.restored_access(self._gates.get(name, {})),
        }
        return binding

    @callback
    def capture(self, binding: GateBinding) -> None:
        """Take the state of an attached gate into the sections."""
        gate = binding.gate
        if gate is None:
            return
        snapshot = gate.snapshot()
        now = self._wall_clock()
        scopes = snapshot.get("scopes")
        seen: set[str] = set()
        for scope, item in scopes.items() if isinstance(scopes, dict) else ():
            if not isinstance(scope, str) or not isinstance(item, Mapping):
                continue
            state = _gate_state(item)
            if state is None:
                continue
            digest = gateway_digest(scope)
            seen.add(digest)
            binding.digests.add(digest)
            key = (binding.name, digest)
            self._gateways[key] = {"updated": now, "state": state}
            if key not in self._numbers:
                self._numbers[key] = max(self._numbers.values(), default=0) + 1
        for digest in binding.digests - seen:
            # Known to this gate and no longer in its state: nothing to keep.
            key = (binding.name, digest)
            self._gateways.pop(key, None)
            self._numbers.pop(key, None)
        access = snapshot.get("access")
        state = _backoff(access) if isinstance(access, Mapping) else None
        if state is None or state["backoff_step"] == 0:
            self._gates.pop(binding.name, None)
        else:
            self._gates[binding.name] = state

    # ------------------------------------------------------------ accesses
    def permission(self, entry_id: str, connection_id: str, epoch: int) -> str:
        """The permission of an access in this epoch ("unknown" without);
        reads only (an older epoch is dropped in memory and goes with the
        next write)."""
        access = self._access(entry_id, connection_id, epoch)
        return "unknown" if access is None else str(access["permission"])

    @callback
    def set_permission(
        self, entry_id: str, connection_id: str, epoch: int, permission: str
    ) -> None:
        """Saved at once."""
        if permission not in PERMISSIONS:
            raise ValueError("Unknown permission")
        access = self._access(entry_id, connection_id, epoch, create=True)
        if access is None or access["permission"] == permission:
            return
        access["permission"] = permission
        self._tidy_access(entry_id, connection_id)
        self.save_now()

    def access_facts(
        self,
        entry_id: str,
        connection_id: str,
        epoch: int,
        gateways: Iterable[str],
    ) -> tuple[bool | None, dict[str, bool]]:
        """ON-2 P10: what the store knows for the notes of an access in this
        epoch: whether the Open Web API ended for it (None: not known) and
        the known state of each of these gateways; reads only."""
        access = self._access(entry_id, connection_id, epoch)
        if access is None:
            return None, {}
        stored = access.get("unsupported", {})
        return access.get("ended"), {
            gateway_id: stored[digest]
            for gateway_id in gateways
            if (digest := gateway_digest(gateway_id)) in stored
        }

    @callback
    def set_access_facts(
        self,
        entry_id: str,
        connection_id: str,
        epoch: int,
        *,
        ended: bool | None,
        unsupported: Mapping[str, bool],
    ) -> None:
        """Saved at once when they changed (a note follows them over a
        restart); the states of the gateways replace the stored ones."""
        if len(unsupported) > MAX_GATEWAYS:
            raise ValueError("Too many gateways")
        states = {
            gateway_digest(gateway_id): bool(due)
            for gateway_id, due in unsupported.items()
        }
        access = self._access(entry_id, connection_id, epoch, create=True)
        if access is None:
            return
        if access.get("ended") == ended and access.get("unsupported", {}) == states:
            # Nothing new; a record created just now for nothing goes again.
            self._tidy_access(entry_id, connection_id)
            return
        if ended is None:
            access.pop("ended", None)
        else:
            access["ended"] = ended
        if states:
            access["unsupported"] = states
        else:
            access.pop("unsupported", None)
        self._tidy_access(entry_id, connection_id)
        self.save_now()

    def discovery_progress(
        self, entry_id: str, connection_id: str, epoch: int, gateway_id: str
    ) -> tuple[str, ...]:
        """The finished parts of the discovery of one gateway in this epoch;
        reads only, like ``permission``."""
        access = self._access(entry_id, connection_id, epoch)
        if access is None:
            return ()
        return tuple(access["progress"].get(gateway_digest(gateway_id), ()))

    @callback
    def set_discovery_progress(
        self,
        entry_id: str,
        connection_id: str,
        epoch: int,
        gateway_id: str,
        done: Iterable[str],
    ) -> None:
        """Saved at most 60 s later; nothing done: the gateway is dropped."""
        items = list(done)
        if len(items) > MAX_PROGRESS_ITEMS or not all(_text(item) for item in items):
            raise ValueError("The discovery progress is too long")
        access = self._access(entry_id, connection_id, epoch, create=True)
        if access is None:
            return
        digest = gateway_digest(gateway_id)
        if items:
            access["progress"][digest] = items
        else:
            access["progress"].pop(digest, None)
        self._tidy_access(entry_id, connection_id)
        self.save_later()

    def _access(
        self, entry_id: str, connection_id: str, epoch: int, *, create: bool = False
    ) -> dict[str, Any] | None:
        if not _identifier(entry_id) or not _identifier(connection_id):
            raise ValueError("Invalid identifier")
        key = _key(entry_id, connection_id)
        access = self._accesses.get(key)
        if access is not None and access["epoch"] != epoch:
            # A new epoch: what belonged to the old key is gone. A getter
            # never saves (the next write takes it along).
            del self._accesses[key]
            access = None
            if create:
                self.save_now()
        if access is None and create:
            if len(self._accesses) >= MAX_ACCESSES:
                return None
            access = self._accesses[key] = {
                "epoch": epoch,
                "permission": "unknown",
                "progress": {},
            }
        return access

    @callback
    def drop_access(self, entry_id: str, connection_id: str) -> None:
        """A new key of an access (Plan 6.3, ``replace_key``): what belonged
        to the access goes at once, also for the same key (the permission is
        "unknown" again); the budgets of its gateways and its access pause
        stay. Saved at once."""
        if not _identifier(entry_id) or not _identifier(connection_id):
            raise ValueError("Invalid identifier")
        if self._accesses.pop(_key(entry_id, connection_id), None) is not None:
            self.save_now()

    def _tidy_access(self, entry_id: str, connection_id: str) -> None:
        key = _key(entry_id, connection_id)
        access = self._accesses.get(key)
        if (
            access is not None
            and access["permission"] == "unknown"
            and not access["progress"]
            and "ended" not in access
            and not access.get("unsupported")
        ):
            del self._accesses[key]

    # ------------------------------------------------------------ plants
    def cleanup_marker(self, entry_id: str, target_id: str) -> CleanupMarker | None:
        """The E16 marker of a plant, None without one."""
        if not _identifier(entry_id) or not _identifier(target_id):
            raise ValueError("Invalid identifier")
        return CleanupMarker.from_data(self._plants.get(_key(entry_id, target_id)))

    @callback
    def set_cleanup_marker(
        self, entry_id: str, target_id: str, marker: CleanupMarker | None
    ) -> None:
        """A new marker is saved at once, an update at most 60 s later; None
        removes it (at once)."""
        if not _identifier(entry_id) or not _identifier(target_id):
            raise ValueError("Invalid identifier")
        key = _key(entry_id, target_id)
        if marker is None:
            if self._plants.pop(key, None) is not None:
                self.save_now()
            return
        data = marker.to_data()
        if CleanupMarker.from_data(data) != marker:
            raise ValueError("The marker cannot be stored")
        new = key not in self._plants
        if new and len(self._plants) >= MAX_PLANTS:
            return
        if self._plants.get(key) == data:
            return
        self._plants[key] = data
        if new:
            self.save_now()
        else:
            self.save_later()

    # ------------------------------------------------------------ removal
    async def async_remove_access(self, entry_id: str, connection_id: str) -> None:
        """An access was removed: its section and its access pause row go
        (OA-M-18)."""
        await self.async_initialize()
        for binding in self._bindings.values():
            binding.remove_access(entry_id, connection_id)
        cloud_pause_store(self.hass).discard(
            service_key((entry_id, connection_id), GATE_SERVICE)
        )
        if self._accesses.pop(_key(entry_id, connection_id), None) is not None:
            await self._async_settle()

    async def async_remove_owner(self, entry_id: str) -> None:
        """An entry was removed: its accesses, plants and access pause rows go
        (OA-M-18)."""
        await self.async_initialize()
        for binding in self._bindings.values():
            for owner, connection_id in binding.accesses:
                if owner == entry_id:
                    binding.remove_access(owner, connection_id)
        prefix = f"{entry_id}:"
        removed = False
        for section in (self._accesses, self._plants):
            for key in [key for key in section if key.startswith(prefix)]:
                del section[key]
                removed = True
        if removed:
            await self._async_settle()

    async def async_sweep(self, entries: Iterable[ConfigEntry[Any]]) -> None:
        """At the start: sections and access pause rows of entries, accesses
        and plants that no longer exist go, and expired gateways (OA-M-19).
        An entry whose accesses or plants cannot be read keeps everything."""
        await self.async_initialize()
        connections: dict[str, set[str] | None] = {}
        targets: dict[str, set[str] | None] = {}
        for entry in entries:
            connections[entry.entry_id] = _ids(entry, "connections")
            targets[entry.entry_id] = _ids(entry, "targets")

        def exists(known: dict[str, set[str] | None], key: ConnectionKey) -> bool:
            owner, item = key
            if owner not in known:
                return False
            items = known[owner]
            return items is None or item in items

        cloud_pause_store(self.hass).discard_unknown(
            GATE_SERVICE, lambda key: exists(connections, key)
        )
        removed = False
        for section, known in ((self._accesses, connections), (self._plants, targets)):
            for key in list(section):
                parts = _split(key)
                if parts is None or not exists(known, parts):
                    del section[key]
                    removed = True
        removed = self._expire() or removed
        if removed or (self._exists and _empty(self._collect())):
            # Also a file left empty (a stop right after its last content
            # went): it goes as well.
            await self._async_settle()

    # ------------------------------------------------------------ saving
    @callback
    def save_now(self) -> None:
        if not self._loaded or not self._writable:
            return
        self._due_at = None
        if not self._exists and _empty(self._collect()):
            return  # D14: no file without content
        self._exists = True
        self._urgent = True
        self._store.async_delay_save(self._write_data, 0)

    @callback
    def save_later(self) -> None:
        """At most 60 s later (a later change never pushes the write out)."""
        if not self._loaded or not self._writable:
            return
        now = self.hass.loop.time()
        if self._urgent or (self._due_at is not None and now < self._due_at):
            # A write is on its way; it takes the newest state (a later
            # delay would also push an urgent write out).
            return
        if not self._exists and _empty(self._collect()):
            return
        self._exists = True
        self._due_at = now + SAVE_DELAY_SECONDS
        self._store.async_delay_save(self._write_data, SAVE_DELAY_SECONDS)

    async def _async_settle(self) -> None:
        """After a removal: the rest saved at once, or no file at all."""
        if not self._writable:
            return
        if _empty(self._collect()):
            if self._exists:
                self._due_at = None
                self._urgent = False
                await self._store.async_remove()
                self._exists = False
            if _empty(self._collect()):
                return
        self.save_now()

    def _expire(self) -> bool:
        now = self._wall_clock()
        live = {
            (binding.name, digest)
            for binding in self._bindings.values()
            if binding.gate is not None
            for digest in binding.digests
        }
        expired = [
            key
            for key, record in self._gateways.items()
            if key not in live and now - record["updated"] >= GATEWAY_LIFETIME_SECONDS
        ]
        for key in expired:
            del self._gateways[key]
            self._numbers.pop(key, None)
        return bool(expired)

    def _write_data(self) -> dict[str, Any]:
        """The data of a write that happens now: the next change schedules
        a write of its own."""
        self._due_at = None
        self._urgent = False
        data = self._collect()
        if _empty(data):
            # The last content went (a marker, a permission of an old epoch):
            # the file goes right after this write.
            self._remove_file_soon()
        return data

    @callback
    def _remove_file_soon(self) -> None:
        if self._removal is None or self._removal.done():
            # Not eager: it waits for the write lock of the store.
            self._removal = self.hass.async_create_task(
                self._async_settle(),
                "remove the empty file of the request gate",
                eager_start=False,
            )

    def _collect(self) -> dict[str, Any]:
        """The content of the file: the live gates first, then every section
        within its limits."""
        for binding in self._bindings.values():
            self.capture(binding)
        self._expire()
        newest = sorted(self._gateways.items(), key=_recent, reverse=True)[
            :MAX_GATEWAYS
        ]
        gateways = {
            str(self._numbers[key]): {
                "gate": key[0],
                "gateway": key[1],
                "updated": record["updated"],
                **_copy_state(record["state"]),
            }
            for key, record in sorted(newest, key=lambda item: self._numbers[item[0]])
        }
        return {
            **self._later,
            "gateways": gateways,
            "gates": {name: dict(state) for name, state in self._gates.items()},
            "accesses": {
                key: {
                    "epoch": access["epoch"],
                    "permission": access["permission"],
                    "progress": {
                        digest: list(done)
                        for digest, done in access["progress"].items()
                    },
                    **_facts_data(access),
                }
                for key, access in self._accesses.items()
            },
            "plants": {key: dict(marker) for key, marker in self._plants.items()},
        }

    def diagnostics(self) -> dict[str, Any]:
        """The state of the file, counts only (never an ID)."""
        return {
            "loaded": self._loaded,
            "saved": self._exists,
            "writable": self._writable,
            "newer_version": self._newer,
            "unreadable": self._unreadable,
            "gateways": len(self._gateways),
            "accesses": len(self._accesses),
            "plants": len(self._plants),
        }


def _recent(item: tuple[tuple[str, str], dict[str, Any]]) -> tuple[float, float]:
    """The order of the limit: the gateways used last first (the TAT moves
    with every request), then the last update."""
    record = item[1]
    return (record["state"]["tat"] or 0.0, record["updated"])


def _copy_state(state: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "tat": state["tat"],
        "quota": state["quota"],
        "window": state["window"],
        "book": [list(row) for row in state["book"]],
        "pause_until": state["pause_until"],
        "cooldowns": dict(state["cooldowns"]),
        **(
            {"foreign": [list(row) for row in state["foreign"]]}
            if state.get("foreign")
            else {}
        ),
    }


def _backoff(record: Mapping[str, Any]) -> dict[str, Any] | None:
    step, last = record.get("backoff_step"), record.get("last_rate_limit")
    if type(step) is not int or not 0 <= step <= 32:
        return None
    if last is not None and not _time(last):
        return None
    return {
        "backoff_step": step,
        "last_rate_limit": None if last is None else float(last),
    }


def _access_record(record: object) -> dict[str, Any] | None:
    if not isinstance(record, Mapping):
        return None
    epoch, permission, progress = (
        record.get("epoch"),
        record.get("permission"),
        record.get("progress"),
    )
    if (
        type(epoch) is not int
        or not 0 <= epoch < 2**63
        or permission not in PERMISSIONS
        or not isinstance(progress, Mapping)
        or len(progress) > MAX_GATEWAYS
    ):
        return None
    parts: dict[str, list[str]] = {}
    for digest, done in progress.items():
        if (
            not isinstance(digest, str)
            or not _DIGEST.fullmatch(digest)
            or not isinstance(done, list)
            or len(done) > MAX_PROGRESS_ITEMS
            or not all(_text(item) for item in done)
        ):
            return None
        parts[digest] = list(done)
    access: dict[str, Any] = {
        "epoch": epoch,
        "permission": permission,
        "progress": parts,
    }
    # ON-2 P10: optional; an unreadable part is left out alone (not known).
    ended = record.get("ended")
    if isinstance(ended, bool):
        access["ended"] = ended
    unsupported = record.get("unsupported")
    if (
        isinstance(unsupported, Mapping)
        and len(unsupported) <= MAX_GATEWAYS
        and all(
            isinstance(digest, str) and _DIGEST.fullmatch(digest) and type(due) is bool
            for digest, due in unsupported.items()
        )
        and unsupported
    ):
        access["unsupported"] = dict(unsupported)
    return access


def _facts_data(access: Mapping[str, Any]) -> dict[str, Any]:
    """The optional facts of an access as saved (only the known ones)."""
    data: dict[str, Any] = {}
    if "ended" in access:
        data["ended"] = access["ended"]
    if access.get("unsupported"):
        data["unsupported"] = dict(access["unsupported"])
    return data


def _ids(entry: ConfigEntry[Any], section: str) -> set[str] | None:
    """The accesses or plants of an entry; None when they cannot be read.
    An entry before version 4 has none."""
    if entry.version < 4:
        return set()
    items = entry.data.get(section)
    if not isinstance(items, Mapping):
        return None
    return {key for key in items if isinstance(key, str)}


def _empty(data: Mapping[str, Any]) -> bool:
    return not any(data.values())


@callback
def gate_store(hass: HomeAssistant) -> RequestGateStore:
    """The HA-wide store of the request gate, created without I/O."""
    if (store := hass.data.get(_STORES)) is None:
        store = hass.data[_STORES] = RequestGateStore(hass)
    return store


async def async_sweep_request_gate(hass: HomeAssistant) -> None:
    """At the start, before any entry: orphaned sections and rows go
    (OA-M-19). A failure is logged and never stops the start."""
    try:
        await gate_store(hass).async_sweep(hass.config_entries.async_entries(DOMAIN))
    except Exception as err:
        log_failure(
            _LOGGER,
            logging.WARNING,
            "Orphaned state of the request gate could not be removed",
            error=err,
        )
