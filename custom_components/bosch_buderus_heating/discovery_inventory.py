"""Remember discovered resources and search again for parts missing at start.

Discovery runs once per integration load. A start with a partial cloud answer
(single 4xx or unreadable items, a container without its usual references, a
timeout on one root) used to lose that part until the next restart. The
inventory keeps every resource discovered before, per gateway, so a gap is
noticed and searched again on a bounded schedule. Values are stored only to
rebuild the same entities later; they are never shown from here.

It is the only store of the descriptions (plan 3.14). Each one names its
origin: none for the app cloud (as every release wrote them), ``open_web_api``
for the Open Web API. The app's descriptions come first: the Open Web API
writes only paths without one and otherwise only confirms them (``record``
with an origin). Under the Open Web API only the descriptions of paths it
offers age; a known description it does not offer is held while the plant
has an entity for it (``hold_unoffered``, INV-34). It also keeps the
paths of the app's descriptions the Open Web API refused, each with the time
of its last refusal (``refused``, RV-OA-LL round 12), in an optional field
the released versions ignore.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from time import monotonic
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util.hass_dict import HassKey

from .const import DOMAIN
from .log_helpers import log_failure
from .numbers import finite
from .open_web_api._spec_catalog import OPEN_WEB_API
from .pointt import Gateway, Resource, ResourceMetadata, ResourceReference
from .pointt.parsers import ERROR_STATE_NAMES
from .pointt.redaction import resource_path_template
from .resource_catalog import is_never_read
from .resource_privacy import is_private_path
from .rrc import (
    DEVICE_LIST,
    in_device_scope,
    is_unread_event_entry,
    profile_evidence,
)
from .rrc_contract_energy import is_unread_energy_entry
from .storage_compat import project_description
from .system_update import stored_resource as system_update_stored

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1
SAVE_DELAY_SECONDS = 30
# O66: a pure "still seen" confirmation is written at most this often; content
# changes keep SAVE_DELAY_SECONDS. A later write includes held confirmations.
CONFIRM_SAVE_SECONDS = 3600
# A part not seen for this long is no longer expected after a start.
MAX_AGE = timedelta(days=30)
# The origin of a description the Open Web API wrote (plan 3.14); a
# description without one is the app cloud's.
ORIGIN_OPEN_WEB_API = OPEN_WEB_API
ORIGINS = frozenset({ORIGIN_OPEN_WEB_API})
MAX_RESOURCES_PER_GATEWAY = 1024
# Seconds after the start-up discovery: 5, 15 and 60 minutes, then every six
# hours until one day has passed. Afterwards only the next load searches again
# for parts never seen before. X148/P79: parts known before are searched at
# least every hour (HOURLY_RECOVERY_SECONDS) from the first hour on, also
# after the schedule, while the inventory still expects them.
RECOVERY_SCHEDULE = (300, 900, 3600, 21600, 43200, 64800, 86400)
HOURLY_RECOVERY_SECONDS = 3600
MIN_RECOVERY_GAP_SECONDS = 300
# #138/RV095B2: a switch of the hybrid strategy to cost brings this many
# searches forward, at the first gaps of the schedule after the switch.
SOON_SEARCHES = 2
# START-2: a search without an answer moves without using an attempt. After
# this many such postponements in a row (two hours at the minimum gap; an
# answered search starts the count anew) the series ends until the next start,
# which still expects the parts. A search the request gate held back was not
# sent: it counts neither as an attempt nor here (DiscoveryRecovery.hold).
MAX_RECOVERY_POSTPONEMENTS = 24
_TEMPLATE_LIMIT = 20

_INVENTORIES: HassKey[dict[str, DiscoveryInventory]] = HassKey(
    f"{DOMAIN}.discovery_inventories"
)


def _storage_key(entry_id: str) -> str:
    return f"{DOMAIN}.discovery_inventory.{entry_id}"


# ------------------------------------------------------------------ resources


def metadata_only(resource: Resource) -> Resource:
    """The description of a resource without any value (1A, P49b): type,
    unit, allowed values, limits, step and writable flag."""
    return Resource(path=resource.path, metadata=resource.metadata)


def stored_resource(resource: Resource) -> Resource:
    """What the inventory keeps of one discovered resource (D34).

    Serial numbers, UUIDs, module data and other private or identifier
    values are never needed to rebuild an entity; only their description is
    kept, so a shared backup does not carry them in plain text.
    """
    if is_private_path(resource.path):
        return metadata_only(resource)
    # P19-F4: the system's update status and report without IDs or logs.
    return system_update_stored(resource)


def resource_to_data(resource: Resource) -> dict[str, Any]:
    """Serialize a parsed resource losslessly as JSON."""
    metadata = resource.metadata
    return {
        "path": resource.path,
        "value": resource.value,
        "has_value": resource.has_value,
        "values": list(resource.values),
        "has_values": resource.has_values,
        "metadata": {
            "resource_type": metadata.resource_type,
            "unit": metadata.unit,
            "allowed_values": list(metadata.allowed_values),
            "allowed_values_missing": metadata.allowed_values_missing,
            "minimum": metadata.minimum,
            "maximum": metadata.maximum,
            "writable": metadata.writable,
            "numeric_error_values": list(metadata.numeric_error_values),
            "numeric_error_states_valid": metadata.numeric_error_states_valid,
            "below_range_values": list(metadata.below_range_values),
            "error_state_names": [list(item) for item in metadata.error_state_names],
            "off_values": list(metadata.off_values),
            "step_size": metadata.step_size,
            "step_size_valid": metadata.step_size_valid,
            "used": metadata.used,
            "available": metadata.available,
            "availability_flags_valid": metadata.availability_flags_valid,
            "metadata_issues": list(metadata.metadata_issues),
        },
        "references": [
            {"path": reference.path, "name": reference.name}
            for reference in resource.references
        ],
        "unknown_fields": sorted(resource.unknown_fields),
        "program_fields": dict(resource.program_fields),
        # L-50: the short state text of an operation mode; stored by
        # earlier versions without it.
        **({"info_text": resource.info_text} if resource.info_text is not None else {}),
    }


class _Invalid(ValueError):
    """A stored resource does not have the expected shape."""


def _json(value: object) -> Any:
    if value is None or isinstance(value, str | bool | int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise _Invalid
        return value
    if isinstance(value, list):
        return [_json(item) for item in value]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return {key: _json(item) for key, item in value.items()}
    raise _Invalid


def _optional(value: object, kind: type | tuple[type, ...]) -> Any:
    if value is None:
        return None
    if isinstance(value, bool) and bool not in (
        kind if isinstance(kind, tuple) else (kind,)
    ):
        raise _Invalid
    if not isinstance(value, kind):
        raise _Invalid
    return value


def _number(value: object) -> float | None:
    number = _optional(value, (int, float))
    if number is None:
        return None
    if not finite(number):
        raise _Invalid
    return float(number)


def _flag(value: object) -> bool:
    if not isinstance(value, bool):
        raise _Invalid
    return value


def _texts(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise _Invalid
    return tuple(value)


def _scalars(value: object) -> tuple[Any, ...]:
    if not isinstance(value, list):
        raise _Invalid
    items = tuple(_json(item) for item in value)
    if any(isinstance(item, list | dict) for item in items):
        raise _Invalid
    return items


def _error_names(value: object) -> tuple[tuple[int | float, str], ...]:
    """P94: the error markers with the names of their entries."""
    if not isinstance(value, list):
        raise _Invalid
    names: list[tuple[int | float, str]] = []
    for item in value:
        if not isinstance(item, list) or len(item) != 2:
            raise _Invalid
        marker, name = item
        if (
            isinstance(marker, bool)
            or not isinstance(marker, int | float)
            or not math.isfinite(marker)
            or not isinstance(name, str)
            or name not in ERROR_STATE_NAMES
        ):
            raise _Invalid
        names.append((marker, name))
    return tuple(names)


def resource_from_data(data: object) -> Resource:
    """Rebuild a resource; any unexpected shape raises ``ValueError``."""
    if not isinstance(data, Mapping):
        raise _Invalid
    path = data.get("path")
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 512:
        raise _Invalid
    metadata = data.get("metadata")
    if not isinstance(metadata, Mapping):
        raise _Invalid
    errors = _scalars(metadata.get("numeric_error_values"))
    # A4: stored before alpha.3 without it.
    below = _scalars(metadata.get("below_range_values", []))
    # P10.2: stored before beta.7 without it.
    off = _scalars(metadata.get("off_values", []))
    if any(
        isinstance(item, bool) or not isinstance(item, int | float)
        for item in (*errors, *below, *off)
    ):
        raise _Invalid
    references = data.get("references")
    if not isinstance(references, list):
        raise _Invalid
    parsed_references = []
    for reference in references:
        if not isinstance(reference, Mapping):
            raise _Invalid
        reference_path = reference.get("path")
        if not isinstance(reference_path, str):
            raise _Invalid
        parsed_references.append(
            ResourceReference(reference_path, _optional(reference.get("name"), str))
        )
    values = data.get("values")
    unknown = data.get("unknown_fields")
    program = data.get("program_fields")
    if not isinstance(values, list) or not isinstance(unknown, list):
        raise _Invalid
    if not all(isinstance(item, str) for item in unknown):
        raise _Invalid
    if not isinstance(program, dict):
        raise _Invalid
    return Resource(
        path=path,
        value=_json(data.get("value")),
        has_value=_flag(data.get("has_value")),
        values=tuple(_json(item) for item in values),
        metadata=ResourceMetadata(
            resource_type=_optional(metadata.get("resource_type"), str),
            unit=_optional(metadata.get("unit"), str),
            allowed_values=_scalars(metadata.get("allowed_values")),
            # #113: stored by alpha.3 and earlier without it; read strictly.
            allowed_values_missing=_flag(metadata.get("allowed_values_missing", False)),
            minimum=_number(metadata.get("minimum")),
            maximum=_number(metadata.get("maximum")),
            writable=_flag(metadata.get("writable")),
            numeric_error_values=errors,
            numeric_error_states_valid=_flag(
                metadata.get("numeric_error_states_valid")
            ),
            below_range_values=below,
            # P94: stored before 0.9.4 without it.
            error_state_names=_error_names(metadata.get("error_state_names", [])),
            off_values=off,
            step_size=_number(metadata.get("step_size")),
            step_size_valid=_flag(metadata.get("step_size_valid")),
            used=_optional(metadata.get("used"), bool),
            available=_optional(metadata.get("available"), bool),
            availability_flags_valid=_flag(metadata.get("availability_flags_valid")),
            # Stored by earlier versions without it.
            metadata_issues=_texts(metadata.get("metadata_issues", [])),
        ),
        references=tuple(parsed_references),
        has_values=_flag(data.get("has_values")),
        unknown_fields=frozenset(unknown),
        program_fields=_json(program),
        info_text=_optional(data.get("info_text"), str),
    )


def _gateway_to_data(gateway: Gateway) -> dict[str, Any]:
    return {
        "device_type": gateway.device_type,
        "model": gateway.model,
        "firmware_version": gateway.firmware_version,
    }


def _gateway_from_data(gateway_id: str, data: object) -> Gateway:
    if not isinstance(data, Mapping):
        raise _Invalid
    return Gateway(
        gateway_id,
        device_type=_optional(data.get("device_type"), str),
        model=_optional(data.get("model"), str),
        firmware_version=_optional(data.get("firmware_version"), str),
    )


def _time(value: object) -> datetime:
    if not isinstance(value, str):
        raise _Invalid
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as err:
        raise _Invalid from err
    if parsed.tzinfo is None:
        raise _Invalid
    return parsed


# ------------------------------------------------------------------ inventory


@dataclass(slots=True)
class _Seen:
    resource: Resource
    seen: datetime
    # None: the app cloud's description (plan 3.14).
    origin: str | None = None


@dataclass(slots=True)
class GatewayInventory:
    """Resources discovered before for one gateway."""

    gateway: Gateway
    saved_at: datetime
    resources: dict[str, _Seen] = field(default_factory=dict)
    # 1A (P49b): descriptions without values, kept beyond the age limit until
    # the gateway is deselected or forgotten; only templates, never present.
    templates: dict[str, Resource] = field(default_factory=dict)
    # The origin of the templates the Open Web API wrote (absent: the app's).
    template_origins: dict[str, str] = field(default_factory=dict)
    # RV-OA-LL round 12 (0f Nr. 33): the paths of the app's descriptions the
    # Open Web API refused, with the time of the last refusal; kept over a
    # new start of Home Assistant. Ignored by the released versions.
    refused: dict[str, datetime] = field(default_factory=dict)


class DiscoveryInventory:
    """Per config entry: the resources each selected gateway had before."""

    def __init__(self, hass: HomeAssistant, entry_id: str) -> None:
        self._store: Store[dict[str, Any]] = Store(
            hass,
            STORAGE_VERSION,
            _storage_key(entry_id),
            private=True,
            atomic_writes=True,
        )
        self._gateways: dict[str, GatewayInventory] = {}
        self._loaded = False
        self._confirm_saved_at: float | None = None

    @property
    def store(self) -> Store[dict[str, Any]]:
        return self._store

    async def async_load(self) -> None:
        """Load once; a damaged file starts empty and is not fatal."""
        if self._loaded:
            return
        try:
            stored = await self._store.async_load()
        except Exception as err:
            log_failure(
                _LOGGER,
                logging.WARNING,
                "Saved discovery inventory could not be read",
                error=err,
            )
            stored = None
        if not self._loaded:
            self._gateways = dict(_gateways(stored, datetime.now(UTC)))
            self._loaded = True

    def gateway(self, gateway_id: str) -> GatewayInventory | None:
        return self._gateways.get(gateway_id)

    def resources(self, gateway_id: str) -> dict[str, Resource]:
        """Resources seen for this gateway within the age limit."""
        stored = self._gateways.get(gateway_id)
        if stored is None:
            return {}
        cutoff = datetime.now(UTC) - MAX_AGE
        return {
            path: item.resource
            for path, item in stored.resources.items()
            if item.seen >= cutoff
        }

    def expected(self, gateway_id: str, origin: str | None) -> dict[str, Resource]:
        """The resources a discovery of ``origin`` is expected to find again
        (the reference of the search for missing parts, P46). The app cloud
        (None) expects only its own descriptions: a path only the Open Web
        API described is no part the app ever gave (OA-ON-1: after a cloud
        change back to the app it was searched in vain, with requests to the
        app account). Another origin expects every description; its view
        keeps the paths it offers."""
        found = self.resources(gateway_id)
        if origin is not None:
            return found
        return {
            path: resource
            for path, resource in found.items()
            if self.origin(gateway_id, path) is None
        }

    def templates(self, gateway_id: str) -> dict[str, Resource]:
        """Descriptions (no values) of every resource seen for this gateway,
        also beyond the age limit. Never a sign that a resource exists."""
        stored = self._gateways.get(gateway_id)
        return dict(stored.templates) if stored is not None else {}

    def keep_templates(self, gateway_ids: Iterable[str]) -> None:
        """Forget the descriptions of gateways that are no longer selected
        (1A); the resources keep their own age limit."""
        keep = set(gateway_ids)
        changed = False
        for gateway_id, stored in self._gateways.items():
            if gateway_id not in keep and stored.templates:
                stored.templates = {}
                stored.template_origins = {}
                changed = True
        if changed:
            self._store.async_delay_save(self._data, SAVE_DELAY_SECONDS)

    @property
    def loaded(self) -> bool:
        return self._loaded

    def remember_gateways(self, gateways: Iterable[Gateway]) -> None:
        """The cloud listed these gateways now (P47), also without resources.

        Listing confirms the gateway itself; its resources age separately by
        the time they were last read successfully.
        """
        now = datetime.now(UTC)
        for gateway in gateways:
            stored = self._gateways.get(gateway.gateway_id)
            if stored is None:
                self._gateways[gateway.gateway_id] = GatewayInventory(gateway, now)
            else:
                stored.gateway = gateway
                stored.saved_at = now
        self._store.async_delay_save(self._data, SAVE_DELAY_SECONDS)

    def confirm(self, gateway_id: str, paths: Iterable[str]) -> None:
        """Stored resources that a normal poll read successfully are current."""
        stored = self._gateways.get(gateway_id)
        if stored is None:
            return
        now = datetime.now(UTC)
        confirmed = False
        for path in paths:
            if (item := stored.resources.get(path)) is not None:
                item.seen = now
                confirmed = True
        if not confirmed:
            return
        stored.saved_at = now
        # O66: ages count in memory at once; the file follows at most hourly.
        moment = monotonic()
        if (
            self._confirm_saved_at is None
            or moment - self._confirm_saved_at >= CONFIRM_SAVE_SECONDS
        ):
            self._confirm_saved_at = moment
            self._store.async_delay_save(self._data, SAVE_DELAY_SECONDS)

    def origin(self, gateway_id: str, path: str) -> str | None:
        """Who wrote the stored description of a path: None for the app cloud
        (also for a path without a description)."""
        stored = self._gateways.get(gateway_id)
        if stored is None:
            return None
        item = stored.resources.get(path)
        if item is not None:
            return item.origin
        return stored.template_origins.get(path)

    def hold_unoffered(
        self,
        gateway_id: str,
        paths: Iterable[str],
        offered: Callable[[str], bool],
    ) -> tuple[str, ...]:
        """INV-34: under the Open Web API only the descriptions of paths it
        offers age. A known description of a path it does not offer (an app
        path outside the positive list) does not age while the plant has an
        entity for it: ``paths`` are those of the plant's registered entities.
        Returns the paths held."""
        stored = self._gateways.get(gateway_id)
        if stored is None:
            return ()
        now = datetime.now(UTC)
        cutoff = now - MAX_AGE
        held = []
        for path in dict.fromkeys(paths):
            item = stored.resources.get(path)
            if item is None or item.seen < cutoff or offered(path):
                continue
            item.seen = now
            held.append(path)
        if held:
            self._store.async_delay_save(self._data, SAVE_DELAY_SECONDS)
        return tuple(held)

    def refused(self, gateway_id: str) -> dict[str, datetime]:
        """The paths the Open Web API refused for this gateway, each with the
        time of its last refusal (RV-OA-LL round 12)."""
        stored = self._gateways.get(gateway_id)
        return dict(stored.refused) if stored is not None else {}

    def note_refused(
        self, gateway_id: str, paths: Iterable[str], at: datetime | None = None
    ) -> None:
        """The Open Web API refused these paths now (or at ``at``)."""
        stored = self._gateways.get(gateway_id)
        if stored is None:
            return
        moment = datetime.now(UTC) if at is None else at
        changed = False
        for path in paths:
            if stored.refused.get(path) != moment:
                stored.refused[path] = moment
                changed = True
        if changed:
            self._store.async_delay_save(self._data, SAVE_DELAY_SECONDS)

    def release_refused(self, gateway_id: str, paths: Iterable[str]) -> None:
        """These paths answered (or a discovery found them): no longer refused."""
        stored = self._gateways.get(gateway_id)
        if stored is None:
            return
        removed = [path for path in paths if stored.refused.pop(path, None)]
        if removed:
            self._store.async_delay_save(self._data, SAVE_DELAY_SECONDS)

    def knows(self, gateway_id: str, path: str) -> bool:
        """P78: whether this gateway gave the resource within the age limit."""
        stored = self._gateways.get(gateway_id)
        item = stored.resources.get(path) if stored is not None else None
        return item is not None and item.seen >= datetime.now(UTC) - MAX_AGE

    def seen(self, gateway_id: str) -> dict[str, datetime]:
        stored = self._gateways.get(gateway_id)
        return (
            {path: item.seen for path, item in stored.resources.items()}
            if stored is not None
            else {}
        )

    def startup_gateways(
        self, gateway_ids: Iterable[str]
    ) -> tuple[Gateway, ...] | None:
        """Every selected gateway as stored, or ``None`` if one is unknown or old."""
        cutoff = datetime.now(UTC) - MAX_AGE
        gateways = []
        for gateway_id in sorted(gateway_ids):
            stored = self._gateways.get(gateway_id)
            if stored is None or stored.saved_at < cutoff:
                return None
            gateways.append(stored.gateway)
        return tuple(gateways)

    def startup_expiry(self, gateway_id: str) -> datetime | None:
        """When ``startup_gateways`` stops accepting this gateway (P49b)."""
        stored = self._gateways.get(gateway_id)
        return stored.saved_at + MAX_AGE if stored is not None else None

    def age_seconds(self, gateway_id: str) -> int | None:
        stored = self._gateways.get(gateway_id)
        if stored is None:
            return None
        return max(0, int((datetime.now(UTC) - stored.saved_at).total_seconds()))

    def record(
        self,
        gateway: Gateway,
        resources: Mapping[str, Resource],
        *,
        origin: str | None = None,
    ) -> None:
        """Add or refresh discovered resources; keep parts missing right now.

        ``origin``: None for the app cloud, which replaces every description it
        reads. Another origin (the Open Web API) writes only paths without a
        description of the app and only confirms those (plan 3.14).
        """
        if not resources:
            return
        if origin is not None and origin not in ORIGINS:
            raise ValueError("Unknown origin of a description")
        resources = {
            path: stored_resource(resource)
            for path, resource in resources.items()
            if not is_never_read(path)
        }
        if not resources:
            return
        now = datetime.now(UTC)
        cutoff = now - MAX_AGE
        previous = self._gateways.get(gateway.gateway_id)
        if origin is not None and previous is not None:
            # The app's descriptions stay as they are: only seen again.
            described = {
                path
                for path, item in previous.resources.items()
                if item.origin is None and item.seen >= cutoff and path in resources
            }
            for path in described:
                previous.resources[path].seen = now
            resources = {
                path: resource
                for path, resource in resources.items()
                if path not in described
            }
        kept = {
            path: item
            for path, item in (previous.resources if previous else {}).items()
            if item.seen >= cutoff and path not in resources
        }
        current = {
            path: _Seen(resource, now, origin) for path, resource in resources.items()
        }
        merged = {**kept, **current}
        if len(merged) > MAX_RESOURCES_PER_GATEWAY:
            # Keep the most recently seen parts.
            ordered = sorted(
                merged.items(), key=lambda item: item[1].seen, reverse=True
            )
            merged = dict(ordered[:MAX_RESOURCES_PER_GATEWAY])
        older_templates = previous.templates if previous else {}
        older_origins = previous.template_origins if previous else {}
        newer = {path: metadata_only(resource) for path, resource in resources.items()}
        if origin is not None:
            # Neither does a template of the app give way to the Open Web API.
            newer = {
                path: item
                for path, item in newer.items()
                if path not in older_templates or path in older_origins
            }
        templates = _bounded_templates(older_templates, newer)
        template_origins = {
            path: older_origins[path]
            for path in templates
            if path in older_origins and path not in newer
        }
        if origin is not None:
            template_origins.update(dict.fromkeys(set(newer) & set(templates), origin))
        self._gateways[gateway.gateway_id] = GatewayInventory(
            gateway,
            now,
            merged,
            templates,
            template_origins,
            dict(previous.refused) if previous else {},
        )
        self._store.async_delay_save(self._data, SAVE_DELAY_SECONDS)

    def forget(self, gateway_id: str, paths: Iterable[str]) -> None:
        """Stop expecting parts that a full search series did not find."""
        stored = self._gateways.get(gateway_id)
        if stored is None:
            return
        paths = tuple(paths)
        removed = [path for path in paths if stored.resources.pop(path, None)]
        removed += [path for path in paths if stored.templates.pop(path, None)]
        for path in paths:
            stored.template_origins.pop(path, None)
        if removed:
            self._store.async_delay_save(self._data, SAVE_DELAY_SECONDS)

    def retain(self, gateway_ids: Iterable[str]) -> None:
        """Forget gateways that are no longer selected."""
        keep = set(gateway_ids)
        removed = [key for key in self._gateways if key not in keep]
        for key in removed:
            del self._gateways[key]
        if removed:
            self._store.async_delay_save(self._data, SAVE_DELAY_SECONDS)

    def drop(self, gateway_id: str) -> None:
        """Forget one gateway, for example after it was exchanged (P50)."""
        if self._gateways.pop(gateway_id, None) is not None:
            self._store.async_delay_save(self._data, SAVE_DELAY_SECONDS)

    async def async_remove(self) -> None:
        self._gateways.clear()
        await self._store.async_remove()

    def _data(self) -> dict[str, Any]:
        return {
            "gateways": {
                gateway_id: {
                    "saved_at": stored.saved_at.isoformat(),
                    "gateway": _gateway_to_data(stored.gateway),
                    "resources": {
                        path: {
                            "seen": item.seen.isoformat(),
                            "resource": project_description(
                                _described(item.resource, item.origin)
                            ),
                        }
                        for path, item in stored.resources.items()
                    },
                    # Ignored by versions before 1A (P49b).
                    "templates": {
                        path: project_description(
                            _described(item, stored.template_origins.get(path))
                        )
                        for path, item in stored.templates.items()
                    },
                    # Optional, only with a refused path (RV-OA-LL round 12):
                    # the released versions ignore it.
                    **(
                        {
                            "refused": {
                                path: moment.isoformat()
                                for path, moment in stored.refused.items()
                            }
                        }
                        if stored.refused
                        else {}
                    ),
                }
                for gateway_id, stored in self._gateways.items()
            }
        }


def _described(resource: Resource, origin: str | None) -> dict[str, Any]:
    """A stored description; ``origin`` only for another origin than the app
    (the released versions read the fields they know and ignore it)."""
    data = resource_to_data(resource)
    if origin is not None:
        data["origin"] = origin
    return data


def _origin_of(data: object) -> str | None:
    """The origin of a stored description; a missing or unknown one is the
    app cloud's (a version that wrote the file back dropped it)."""
    origin = data.get("origin") if isinstance(data, Mapping) else None
    return origin if origin in ORIGINS else None


def _gateways(stored: object, now: datetime) -> Iterable[tuple[str, GatewayInventory]]:
    if not isinstance(stored, Mapping):
        return
    gateways = stored.get("gateways")
    if not isinstance(gateways, Mapping):
        return
    cutoff = now - MAX_AGE
    for gateway_id, data in gateways.items():
        if not isinstance(gateway_id, str) or not isinstance(data, Mapping):
            continue
        try:
            gateway = _gateway_from_data(gateway_id, data.get("gateway"))
            saved_at = _time(data.get("saved_at"))
        except ValueError:
            continue
        resources: dict[str, _Seen] = {}
        rows = data.get("resources")
        if not isinstance(rows, Mapping):
            continue
        described: dict[str, Resource] = {}
        origins: dict[str, str] = {}
        for path, row in list(rows.items())[:MAX_RESOURCES_PER_GATEWAY]:
            if not isinstance(row, Mapping):
                continue
            try:
                resource = resource_from_data(row.get("resource"))
                seen = _time(row.get("seen"))
            except ValueError:
                continue  # one damaged row does not discard the others
            if resource.path != path:
                continue
            described[path] = metadata_only(resource)
            origin = _origin_of(row.get("resource"))
            if origin is not None:
                origins[path] = origin
            if seen >= cutoff:
                # D34: private values an earlier release stored are not
                # loaded; the next save no longer contains them.
                resources[path] = _Seen(stored_resource(resource), seen, origin)
        # C8: device keys and personal data an earlier release stored, and
        # on an RRC controller the device parts it no longer reads, are not
        # loaded; the next save no longer contains them.
        dropped = _not_kept(
            gateway,
            {**described, **{path: item.resource for path, item in resources.items()}},
        )
        for path in dropped:
            resources.pop(path, None)
            described.pop(path, None)
        stored_templates: dict[str, Resource] = {}
        template_origins: dict[str, str] = {}
        raw_templates = data.get("templates")
        if isinstance(raw_templates, Mapping):
            for path, row in list(raw_templates.items())[:MAX_RESOURCES_PER_GATEWAY]:
                try:
                    resource = resource_from_data(row)
                except ValueError:
                    continue
                if resource.path == path and path not in dropped:
                    stored_templates[path] = metadata_only(resource)
                    if (origin := _origin_of(row)) is not None:
                        template_origins[path] = origin
        templates = _bounded_templates(stored_templates, described)
        # A template follows its newest description (``described`` first).
        template_origins = {
            path: origin
            for path, origin in {**template_origins, **origins}.items()
            if path in templates and (path not in described or path in origins)
        }
        yield (
            gateway_id,
            GatewayInventory(
                gateway,
                saved_at,
                resources,
                templates,
                template_origins,
                _refused(data.get("refused"), now),
            ),
        )


def _refused(stored: object, now: datetime) -> dict[str, datetime]:
    """The refused paths of one gateway as stored (RV-OA-LL round 12): a
    damaged row is left out, a refusal older than the age limit as well; a
    time ahead of now counts as now (a clock set back would hold it longer
    than a day)."""
    if not isinstance(stored, Mapping):
        return {}
    refused: dict[str, datetime] = {}
    for path, value in list(stored.items())[:MAX_RESOURCES_PER_GATEWAY]:
        if not isinstance(path, str) or not path.startswith("/"):
            continue
        try:
            moment = _time(value)
        except ValueError:
            continue
        if moment >= now - MAX_AGE:
            refused[path] = min(moment, now)
    return refused


def _not_kept(gateway: Gateway, resources: Mapping[str, Resource]) -> set[str]:
    """C8: stored paths that a current discovery would never read."""
    rrc = bool(profile_evidence(gateway.device_type, resources))
    return {
        path
        for path in resources
        if is_never_read(path)
        or (
            rrc
            and path.startswith("/devices/")
            and not in_device_scope(path, resources.get(DEVICE_LIST))
        )
        or (rrc and is_unread_event_entry(path))
        or (rrc and is_unread_energy_entry(path))
    }


def _bounded_templates(
    older: Mapping[str, Resource], newer: Mapping[str, Resource]
) -> dict[str, Resource]:
    """Newer descriptions replace older ones; at most one per stored part."""
    merged = {path: item for path, item in older.items() if path not in newer}
    merged.update(newer)
    if len(merged) > MAX_RESOURCES_PER_GATEWAY:
        keep = list(newer)[:MAX_RESOURCES_PER_GATEWAY]
        rest = [path for path in merged if path not in newer]
        keep += rest[: MAX_RESOURCES_PER_GATEWAY - len(keep)]
        merged = {path: merged[path] for path in keep}
    return merged


def discovery_inventory(hass: HomeAssistant, entry_id: str) -> DiscoveryInventory:
    """Shared per entry, so a reload keeps pending writes."""
    inventories = hass.data.setdefault(_INVENTORIES, {})
    if (inventory := inventories.get(entry_id)) is None:
        inventory = inventories[entry_id] = DiscoveryInventory(hass, entry_id)
    return inventory


async def async_remove_discovery_inventory(hass: HomeAssistant, entry_id: str) -> None:
    inventory = hass.data.get(_INVENTORIES, {}).pop(entry_id, None)
    if inventory is None:
        inventory = DiscoveryInventory(hass, entry_id)
    await inventory.async_remove()


# ------------------------------------------------------------------- recovery

# Results that say nothing about whether a root exists.
_TRANSIENT = frozenset(
    {
        "timeout",
        "service_unavailable",
        "sign_in_unavailable",
        "transport_error",
        "malformed",
        "unavailable",
        "request_failed",
        # A request gate held the request back: nothing was sent (plan 3.12).
        "deferred",
    }
)


def is_transient_result(category: str | None) -> bool:
    if category is None:
        return False
    if category in _TRANSIENT:
        return True
    return category.startswith("http_5") and len(category) == 8


def recovery_roots(paths: Iterable[str]) -> tuple[str, ...]:
    """The shallowest missing paths: one search per missing subtree."""
    roots: list[str] = []
    for path in sorted(set(paths), key=lambda item: (item.count("/"), item)):
        if not any(path == root or path.startswith(f"{root}/") for root in roots):
            roots.append(path)
    return tuple(roots)


class DiscoveryRecovery:
    """Bounded search for parts that were discovered before but are missing."""

    def __init__(self) -> None:
        self.state = "none"
        self.missing: dict[str, str] = {}
        self.reference_resources = 0
        self.initially_missing = 0
        self.recovered = 0
        # X128: late reads the cloud then refused or did not have; no longer
        # searched, and never counted as found again.
        self.dropped = 0
        # P61 K6: the late reads among the missing parts; never found before,
        # so the warning does not count them as previously known.
        self.late: frozenset[str] = frozenset()
        self.attempts = 0
        self.postponed = 0
        self.last_result: str | None = None
        # X148: the missing parts the inventory knew before (not the late
        # reads, roots or lists searched without one); P79: they are searched
        # every hour between and after the steps of the schedule, and again
        # with short gaps after an outage of the gateway.
        self.known: frozenset[str] = frozenset()
        # X149: since when each missing part is missing (UTC), kept while it
        # stays missing across further discoveries.
        self.since: dict[str, datetime] = {}
        # X148: how often an outage of the gateway started the series again.
        self.restarts = 0
        # X148: parts no longer searched (never known, or aged out of the
        # inventory) that the owner still has to forget.
        self.ended: tuple[str, ...] = ()
        self._started = 0.0
        # P79: the steps of the schedule done; the hourly searches of the
        # parts known before in between do not count.
        self._step = 0
        self._next_due: float | None = None
        # RV095B2: the searches a switch of the hybrid strategy to cost brings
        # forward (short gaps after the switch), without restarting the
        # schedule.
        self._soon: tuple[float, ...] = ()

    def plan(
        self,
        missing: Mapping[str, str],
        reference: int,
        now: float,
        *,
        announce: bool = True,
        late: Iterable[str] = (),
        known: Iterable[str] = (),
        offered: Callable[[str], bool] | None = None,
    ) -> None:
        """Start a new series after the start-up discovery.

        ``announce`` false: the caller keeps some of the parts first and then
        reports only the remaining ones (``announce``), as a requested or a
        firmware discovery does (START-5). ``late``: the late reads a failed
        request left unread (X128), named apart in the warning. ``known``:
        the missing parts the inventory knew before (X148). ``offered``: the
        positive list of the Open Web API; a path outside it is never asked,
        so no search series starts for it (plan 3.11).
        """
        if offered is not None:
            missing = {path: why for path, why in missing.items() if offered(path)}
        noticed = datetime.now(UTC)
        self.since = {path: self.since.get(path, noticed) for path in missing}
        self.missing = dict(missing)
        self.late = frozenset(late)
        self.known = frozenset(known).intersection(missing).difference(self.late)
        self.ended = ()
        self.reference_resources = reference
        self.initially_missing = len(missing)
        self.recovered = 0
        self.dropped = 0
        self.attempts = 0
        self.postponed = 0
        self.last_result = None
        self._started = now
        self._step = 0
        self._soon = ()
        if not missing:
            self.state = "none" if reference == 0 else "complete"
            self._next_due = None
            return
        self.state = "pending"
        self._next_due = now + RECOVERY_SCHEDULE[0]
        if announce:
            self.announce()

    def announce(self) -> None:
        """Warn about the parts the planned search looks for, if any."""
        if self.state != "pending" or not self.missing:
            return
        late = len(self.late.intersection(self.missing))
        known = len(self.missing) - late
        counts: tuple[int, ...]
        if self.reference_resources and known and late:
            message = (
                "%d previously known PointT resources are missing after discovery "
                "and %d more could not be read during discovery (%s); searching "
                "again in %d minutes"
            )
            counts = (known, late)
        elif self.reference_resources and known:
            message = (
                "%d previously known PointT resources are missing after discovery "
                "(%s); searching again in %d minutes"
            )
            counts = (known,)
        else:
            message = (
                # A root with a temporary error, the RRC program list or the
                # late reads a failed request left unread (X128).
                "%d PointT resources could not be read during discovery "
                "(%s); searching again in %d minutes"
            )
            counts = (len(self.missing),)
        _LOGGER.warning(
            message,
            *counts,
            ", ".join(self.templates()),
            RECOVERY_SCHEDULE[0] // 60,
        )

    def due(self, now: float) -> bool:
        return self._next_due is not None and now >= self._next_due

    def roots(self, now: float | None = None) -> tuple[str, ...]:
        """The subtrees to search. P79: an hourly search between two steps
        of the schedule (``now`` given) looks only for the parts known
        before; the others keep to the schedule."""
        if now is not None and not self._scheduled(now):
            known = self._known_missing()
            if known:
                return recovery_roots(known)
        return recovery_roots(self.missing)

    def _scheduled(self, now: float) -> bool:
        """Whether a search at ``now`` is the next step of the schedule.

        Without missing parts known before every search is one, as before.
        """
        return (
            self.state == "pending"
            and self._step < len(RECOVERY_SCHEDULE)
            and (
                now >= self._started + RECOVERY_SCHEDULE[self._step]
                or not self._known_missing()
            )
        )

    def drop(self, path: str) -> None:
        """X128: a late read the cloud answered without data (refused or not
        there) is not searched any more; it is not found again either."""
        if self.missing.pop(path, None) is not None:
            self.since.pop(path, None)
            self.dropped += 1

    def give_up(self, result: str) -> None:
        """End the series at once when a search cannot succeed."""
        self.attempts += 1
        self.last_result = result
        self.state = "given_up"
        self._next_due = None
        _LOGGER.warning(
            "%d PointT resources are missing and cannot be searched (%s): %s",
            len(self.missing),
            result,
            ", ".join(self.templates()),
        )

    def postpone(
        self, now: float | None = None, *, limited_at: float | None = None
    ) -> None:
        """A rate limit or no answer moves the search; no attempt is used.

        Without an own pause (rate limit: the coordinator's brake applies), the
        search is due again at once; after no answer it waits the minimum gap.
        After MAX_RECOVERY_POSTPONEMENTS in a row (P85: an answered search
        starts the count anew) the series ends (START-2): the parts
        stay expected, so the next start searches for them again. X148/P79:
        parts known before are then searched every hour instead.
        limited_at: the time of a rate limit, for which now stays None.
        """
        self.postponed += 1
        if self.state == "hourly":
            # P84: the hourly search starts no new series of short retries;
            # without an answer the next one follows an hour later. After a
            # rate limit it runs once the pause is over, as before; RV5: after
            # MAX_RECOVERY_POSTPONEMENTS rate limits in a row an hour after the
            # last one. Here the count holds only rate limits in a row: no
            # answer and an answered search end it.
            limit = self.postponed >= MAX_RECOVERY_POSTPONEMENTS
            if limit or now is not None:
                self.postponed = 0
            if now is not None:
                self._next_due = now + HOURLY_RECOVERY_SECONDS
            elif limit:
                base = limited_at if limited_at is not None else self._next_due
                self._next_due = (base or self._started) + HOURLY_RECOVERY_SECONDS
                _LOGGER.debug(
                    "The hourly search for %d missing PointT resources met %d "
                    "rate limits in a row; searching again in one hour (%s)",
                    len(self.missing),
                    MAX_RECOVERY_POSTPONEMENTS,
                    ", ".join(self.templates()),
                )
            return
        if self.postponed >= MAX_RECOVERY_POSTPONEMENTS and self._known_missing():
            base = now if now is not None else self._next_due or self._started
            self._search_hourly(base)
            return
        if self.postponed >= MAX_RECOVERY_POSTPONEMENTS:
            self.last_result = "unanswered"
            self.state = "given_up"
            self._next_due = None
            _LOGGER.warning(
                "%d PointT resources are still missing and %d searches got no "
                "answer; searching again after the next start (%s)",
                len(self.missing),
                self.postponed,
                ", ".join(self.templates()),
            )
            return
        if now is not None and self._next_due is not None:
            self._next_due = max(self._next_due, now + MIN_RECOVERY_GAP_SECONDS)

    def hold(self, now: float) -> None:
        """A request gate held the search back, nothing was sent (RV-OA-LL
        round 20 H-R20-1; P7, P1, P4).

        Neither an attempt nor a search without an answer: the series stands
        still while the gate holds it back (the steps of the schedule move on
        by the time held, so a long level critical or low of the gate never
        uses up its day) and asks again after the minimum gap. The gate
        decides when the search goes out, once its level or pause lets it.
        """
        last = now if self._next_due is None else self._next_due
        due = max(last, now) + MIN_RECOVERY_GAP_SECONDS
        if self.state == "pending":
            self._started += due - last
        self._next_due = due
        self.last_result = "deferred"

    def finish(self, found: Iterable[str], now: float, *, result: str) -> None:
        """Record one attempt and plan the next one, or give up.

        ``now``: the time the search started, as given to ``roots``.
        """
        if self._scheduled(now):
            self._step += 1
        found_paths = set(found)
        recovered = [path for path in self.missing if path in found_paths]
        for path in recovered:
            del self.missing[path]
            self.since.pop(path, None)
        self.recovered += len(recovered)
        self.attempts += 1
        # P85 (P83 B8): an answered search ends a series of searches without
        # an answer; only those in a row end the schedule (START-2).
        self.postponed = 0
        self.last_result = result
        if not self.missing:
            self.state = "recovered"
            self._next_due = None
            self._log_end()
            return
        if self.state == "hourly":
            # RV5: an answered search ends a series of rate limits.
            self.postponed = 0
            self._next_due = self._sooner(now, now + HOURLY_RECOVERY_SECONDS)
            _LOGGER.debug(
                "%d previously known PointT resources are still missing; "
                "searching again in one hour (%s)",
                len(self.missing),
                ", ".join(self.templates()),
            )
            return
        if self._step >= len(RECOVERY_SCHEDULE) and self._known_missing():
            self._search_hourly(now)
            return
        if self._step >= len(RECOVERY_SCHEDULE):
            self.state = "given_up"
            self._next_due = None
            _LOGGER.warning(
                "%d PointT resources are still missing after %d searches (%s); "
                "they are no longer expected at the next start",
                len(self.missing),
                self._step,
                ", ".join(self.templates()),
            )
            return
        self._next_due = max(
            self._started + RECOVERY_SCHEDULE[self._step],
            now + MIN_RECOVERY_GAP_SECONDS,
        )
        if self._known_missing():
            # P79: a part known before waits at most an hour, also between
            # the six-hour steps of the first day.
            self._next_due = min(self._next_due, now + HOURLY_RECOVERY_SECONDS)
            self._next_due = self._sooner(now, self._next_due)

    def found_by_read(self, paths: Iterable[str]) -> tuple[str, ...]:
        """K2: missing parts a regular or targeted read answered with a value
        are found again at once, not only by the next search; a later failed
        read of them is no longer counted from the time they went missing."""
        found = tuple(path for path in paths if path in self.missing)
        for path in found:
            del self.missing[path]
            self.since.pop(path, None)
        self.recovered += len(found)
        if found and not self.missing and self.state in ("pending", "hourly"):
            self.state = "recovered"
            self._next_due = None
        return found

    def _sooner(self, now: float, due: float) -> float:
        """RV095B2: the time due, or the next search a switch to cost brought
        forward if that comes first (never sooner than the minimum gap)."""
        self._soon = tuple(at for at in self._soon if at > now)
        if not self._soon or not self._known_missing():
            return due
        return min(due, max(self._soon[0], now + MIN_RECOVERY_GAP_SECONDS))

    def _known_missing(self) -> list[str]:
        return [path for path in self.missing if path in self.known]

    def _search_hourly(self, now: float) -> None:
        """X148/P79: the schedule is over and parts known before are missing:
        they are searched every hour; the others end as before."""
        others = tuple(path for path in self.missing if path not in self.known)
        if others:
            _LOGGER.warning(
                "%d PointT resources are still missing after %d searches (%s); "
                "they are no longer expected at the next start",
                len(others),
                self._step,
                ", ".join(_templates(others)),
            )
            for path in others:
                del self.missing[path]
                self.since.pop(path, None)
            self.ended = (*self.ended, *others)
        self.state = "hourly"
        self.postponed = 0
        self._next_due = now + HOURLY_RECOVERY_SECONDS
        _LOGGER.warning(
            "%d previously known PointT resources are still missing after %d "
            "searches (%s); searching once an hour and again when the gateway "
            "answers after an outage",
            len(self.missing),
            self.attempts,
            ", ".join(self.templates()),
        )

    def restart(self, now: float) -> bool:
        """X148: the gateway answers again after an outage (a power cut of the
        plant, for example): the search for parts known before starts again
        with the short gaps of the schedule."""
        if not self._start_again(now):
            return False
        self.restarts += 1
        _LOGGER.info(
            "The gateway answers again after an outage; searching %d missing "
            "PointT resources again in %d minutes (%s)",
            len(self.missing),
            RECOVERY_SCHEDULE[0] // 60,
            ", ".join(self.templates()),
        )
        return True

    def search_soon(self, now: float) -> bool:
        """#138: the hybrid strategy no longer explains missing energy prices
        (switched to cost); the gateway offers them again a few minutes later.
        The parts known before are searched again at the first short gaps of
        the schedule after the switch, so the hourly search, which may have
        come just before it, does not keep them missing until an hour after
        it. RV095B2: only these searches come sooner; the schedule itself
        goes on (its step, its attempts and an hourly search stay), so an
        automation that switches the strategy often does not keep it at its
        start."""
        if self.state not in ("pending", "hourly") or not self._known_missing():
            return False
        self._soon = tuple(now + gap for gap in RECOVERY_SCHEDULE[:SOON_SEARCHES])
        if self._next_due is None or self._next_due > self._soon[0]:
            self._next_due = self._soon[0]
        _LOGGER.debug(
            "The hybrid strategy no longer explains missing energy prices; "
            "searching %d missing PointT resources again in %d minutes (%s)",
            len(self.missing),
            RECOVERY_SCHEDULE[0] // 60,
            ", ".join(self.templates()),
        )
        return True

    def _start_again(self, now: float) -> bool:
        """The schedule starts again from its first step, while parts known
        before are missing and searched."""
        if self.state not in ("pending", "hourly") or not self._known_missing():
            return False
        self.state = "pending"
        self.attempts = 0
        self.postponed = 0
        self._started = now
        self._step = 0
        self._next_due = now + RECOVERY_SCHEDULE[0]
        return True

    def expire(self, paths: Iterable[str]) -> None:
        """X148: parts the inventory no longer expects (not seen within its
        age limit) are not searched any more.

        P79: during the schedule they are no longer taken as known before:
        they keep to the schedule and end with it, like parts never read.
        """
        expired = tuple(
            path for path in paths if path in self.missing and path in self.known
        )
        if not expired:
            return
        self.known = self.known.difference(expired)
        if self.state == "pending":
            _LOGGER.info(
                "%d previously known PointT resources were not seen for %d days; "
                "searching them only until the schedule ends (%s)",
                len(expired),
                MAX_AGE.days,
                ", ".join(_templates(expired)),
            )
            if not self._known_missing() and self._next_due is not None:
                step = min(self._step, len(RECOVERY_SCHEDULE) - 1)
                self._next_due = max(
                    self._next_due, self._started + RECOVERY_SCHEDULE[step]
                )
            return
        for path in expired:
            del self.missing[path]
            self.since.pop(path, None)
        self.ended = (*self.ended, *expired)
        _LOGGER.info(
            "%d previously known PointT resources were not seen for %d days and "
            "are no longer searched (%s)",
            len(expired),
            MAX_AGE.days,
            ", ".join(_templates(expired)),
        )
        if not self.missing:
            self.state = "given_up"
            self.last_result = "expired"
            self._next_due = None

    def take_ended(self) -> tuple[str, ...]:
        """The parts no longer searched since the last call (X148)."""
        ended, self.ended = self.ended, ()
        return ended

    def missing_since(self) -> dict[str, datetime]:
        """X149: the missing parts known before, with the time they were
        first noticed missing."""
        return {
            path: self.since[path]
            for path in self._known_missing()
            if path in self.since
        }

    def _log_end(self) -> None:
        """The search ended with nothing missing: say what was found again.

        X128: only paths that answered count as found again; late reads the
        cloud refused or did not have are named as such.
        """
        if not self.dropped:
            _LOGGER.info(
                "All %d missing PointT resources were found again after %d search(es)",
                self.recovered,
                self.attempts,
            )
        elif self.recovered:
            _LOGGER.info(
                "%d of %d missing PointT resources were found again after %d "
                "search(es); the cloud refuses or does not have the other %d, "
                "they are not searched any more",
                self.recovered,
                self.recovered + self.dropped,
                self.attempts,
                self.dropped,
            )
        else:
            _LOGGER.info(
                "%d missing PointT resources are not searched any more after %d "
                "search(es): the cloud refuses them or does not have them",
                self.dropped,
                self.attempts,
            )

    def templates(self) -> list[str]:
        return _templates(self.missing)

    def diagnostics(self, now: float) -> dict[str, object]:
        reasons: dict[str, int] = {}
        for reason in self.missing.values():
            reasons[reason] = reasons.get(reason, 0) + 1
        return {
            "state": self.state,
            "reference_resources": self.reference_resources,
            "missing_at_start": self.initially_missing,
            "missing": len(self.missing),
            "missing_templates": self.templates(),
            "missing_reasons": dict(sorted(reasons.items())),
            "recovered": self.recovered,
            # X148: missing parts known before (P79: searched every hour) and
            # how often an outage started the search again.
            "known_missing": len(self._known_missing()),
            "restarts": self.restarts,
            "attempts": self.attempts,
            "attempts_planned": len(RECOVERY_SCHEDULE),
            "postponed": self.postponed,
            "last_result": self.last_result,
            "next_attempt_in_seconds": (
                max(0, math.ceil(self._next_due - now))
                if self._next_due is not None
                else None
            ),
        }


@dataclass(slots=True)
class ReconcilePlan:
    """The discovery after a start with the saved inventory: when it runs
    next and how it went (``startup_inventory`` in the diagnostics)."""

    attempts: int = 0
    postponed: int = 0
    due: float | None = None
    result: str | None = None

    def postpone(self, until: float) -> None:
        """A pause moves the discovery; it uses no attempt."""
        self.attempts -= 1
        self.postponed += 1
        self.due, self.result = until, "postponed"

    def hold(self, now: float) -> None:
        """A request gate held the discovery back: nothing was sent, so it is
        no attempt and no postponement; it asks the gate again after the
        minimum gap, not after the step of the schedule (RV-OA-LL round 21
        point 8; P7, P1)."""
        self.attempts -= 1
        self.due, self.result = now + MIN_RECOVERY_GAP_SECONDS, "deferred"

    def failed(self, now: float) -> None:
        index = min(self.attempts, len(RECOVERY_SCHEDULE)) - 1
        self.due, self.result = now + RECOVERY_SCHEDULE[index], "failed"

    def diagnostics(self, now: float) -> dict[str, object]:
        return {
            "discovery_attempts": self.attempts,
            "discovery_postponed": self.postponed,
            "discovery_result": self.result,
            "next_discovery_in_seconds": (
                max(0, math.ceil(self.due - now)) if self.due is not None else None
            ),
        }


def _templates(paths: Iterable[str]) -> list[str]:
    templates = sorted({resource_path_template(path) for path in paths})
    if len(templates) > _TEMPLATE_LIMIT:
        return [*templates[:_TEMPLATE_LIMIT], "…"]
    return templates
