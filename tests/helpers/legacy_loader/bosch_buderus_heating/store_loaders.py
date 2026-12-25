"""Loader parts of v0.9.6-beta.1 (equal in v0.9.5), copied character for
character by tests/helpers/legacy_loader/build.py. Do not edit; see
MANIFEST.json for the checksums and _shims.py for the left-out parts."""

# ruff: noqa
from __future__ import annotations

import asyncio
import logging
import math
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from dataclasses import fields
from typing import Final

from homeassistant.const import Platform
from homeassistant.core import callback

from ._shims import ConfigurationManagement, _not_kept, stored_resource
from .configuration import (
    ConfigurationError,
    JsonObject,
    json_object,
    require_identifier,
)
from .numbers import finite
from .platforms import PLATFORMS_V0_9_6_BETA_1 as PLATFORMS

_LOGGER = logging.getLogger(__name__)


# --- const.py


DOMAIN: Final = "bosch_buderus_heating"


# --- pointt/models.py


@dataclass(frozen=True, slots=True)
class Gateway:
    """Normalized PointT gateway metadata."""

    gateway_id: str
    device_type: str | None = None
    model: str | None = None
    firmware_version: str | None = None
    # Only whether the gateway list reports these fields as set (None: not
    # reported). Never their values; not part of the identity of a gateway.
    user_password_set: bool | None = field(default=None, compare=False)
    gateway_password_set: bool | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class ResourceReference:
    """A reference from one resource node to another."""

    path: str
    name: str | None = None
    # #187: the complete resource (value and metadata) a function list of an
    # air conditioner carries in its reference, as the apps read it
    # (``parsers.EMBEDDED_REFERENCE_CONTAINERS``); None for a reference that
    # names only a path. Never part of the hash (a resource has none).
    resource: Resource | None = field(default=None, hash=False)


@dataclass(frozen=True, slots=True)
class ResourceMetadata:
    """PointT metadata associated with one resource."""

    resource_type: str | None = None
    unit: str | None = None
    allowed_values: tuple[JsonScalar, ...] = ()
    # #113: the answer had no "allowedValues" key at all; an empty list or
    # null is advertised and stays empty.
    allowed_values_missing: bool = False
    minimum: float | None = None
    maximum: float | None = None
    writable: bool = False
    numeric_error_values: tuple[int | float, ...] = ()
    numeric_error_states_valid: bool = True
    # A4/#73: values a flow reports below its sensor's measuring range
    # ("lowflow"); they are in ``numeric_error_values`` as well.
    below_range_values: tuple[int | float, ...] = ()
    # P94: the name of the entry of each error marker (``open``, ``short``,
    # ``low_flow`` ...; ``parsers.ERROR_STATE_NAMES``), for the diagnostics.
    error_state_names: tuple[tuple[int | float, str], ...] = ()
    # P10.2: values the state list declares as "off" (a switched-off
    # setpoint); they are not in ``numeric_error_values``.
    off_values: tuple[int | float, ...] = ()
    step_size: float | None = None
    step_size_valid: bool = True
    used: bool | None = None
    available: bool | None = None
    availability_flags_valid: bool = True
    # Metadata fields of the wrong type, treated as not reported (for
    # example "minValue" as text, "writeable" as "true").
    metadata_issues: tuple[str, ...] = ()


MAX_SHARED_METADATA = 2048


_SHARED_METADATA: dict[object, ResourceMetadata] = {}


_METADATA_FIELDS = tuple(item.name for item in fields(ResourceMetadata))


def _typed(value: object) -> object:
    """A key that also tells 0, 0.0 and False apart, also inside tuples."""
    if isinstance(value, tuple):
        return tuple(_typed(item) for item in value)
    return type(value), value


def shared_metadata(metadata: ResourceMetadata) -> ResourceMetadata:
    """The one stored object equal to ``metadata`` with the same types."""
    key = tuple(_typed(getattr(metadata, name)) for name in _METADATA_FIELDS)
    try:
        shared = _SHARED_METADATA.get(key)
    except TypeError:  # an unhashable value: kept as it is
        return metadata
    if shared is not None:
        return shared
    if len(_SHARED_METADATA) < MAX_SHARED_METADATA:
        _SHARED_METADATA[key] = metadata
    return metadata


@dataclass(frozen=True, slots=True)
class Resource:
    """A parsed PointT resource without unknown vendor fields."""

    path: str
    value: JsonValue = None
    has_value: bool = False
    values: tuple[JsonValue, ...] = ()
    metadata: ResourceMetadata = field(default_factory=ResourceMetadata)
    references: tuple[ResourceReference, ...] = ()
    has_values: bool = False
    unknown_fields: frozenset[str] = frozenset()
    program_fields: dict[str, JsonValue] = field(default_factory=dict)
    # L-50: the short state text an operation mode carries (``infoText``,
    # for example "off" when hot water is switched off at the appliance).
    info_text: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", shared_metadata(self.metadata))


# --- pointt/parsers.py


NUMERIC_ERROR_STATES = ("short", "open", "overflow", "underflow", "invalid")


NOT_AVAILABLE_STATE = "na"


LOW_FLOW_NAME = "low_flow"


ERROR_STATE_NAMES = frozenset(
    {*NUMERIC_ERROR_STATES, NOT_AVAILABLE_STATE, LOW_FLOW_NAME}
)


# --- connection_inventory.py


MAX_ENTITY_RECORDS = 4096


_FIELDS = frozenset(
    {
        "platform",
        "unique_id",
        "target_id",
        "binding_id",
        "adapter",
        "semantic_key",
        "resource_path",
    }
)


_INTERNED = ("platform", "target_id", "binding_id", "adapter")


@dataclass(frozen=True, slots=True)
class RetainedEntity:
    """No values, credentials, user names, areas or cached write permissions."""

    platform: str
    unique_id: str = field(repr=False)
    target_id: str = field(repr=False)
    binding_id: str = field(repr=False)
    adapter: str
    semantic_key: str = field(repr=False)
    resource_path: str | None = field(repr=False, default=None)

    def to_data(self) -> JsonObject:
        data = {key: getattr(self, key) for key in _FIELDS}
        if isinstance(self.platform, Platform):
            data["platform"] = self.platform.value
        return data

    @classmethod
    def from_data(cls, value: object) -> RetainedEntity:
        data = json_object(value)
        if set(data) != _FIELDS:
            raise ConfigurationError("invalid_inventory_fields")
        for name in _FIELDS - {"resource_path"}:
            require_identifier(data[name])
        if data["platform"] not in PLATFORMS or data["adapter"] not in (
            "pointt",
            "bacon",
            "k40_local",
        ):
            raise ConfigurationError("unsupported_inventory_adapter")
        path = data["resource_path"]
        if path is not None and (
            not isinstance(path, str)
            or not path.startswith("/")
            or len(path) > 1024
            or any(char in path for char in "?#\\")
            or not path.isprintable()
        ):
            raise ConfigurationError("invalid_inventory_path")
        for name in _INTERNED:
            value = data[name]
            if type(value) is str:
                data[name] = sys.intern(value)
        return cls(**cast(dict[str, Any], data))


class ConnectionInventory:
    """Serialize only reviewed identity descriptions, with ordered disk writes."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry[Any]) -> None:
        self.hass = hass
        self.entry = entry
        self._store = Store[dict[str, Any]](
            hass,
            1,
            f"{DOMAIN}.inventory.{entry.entry_id}",
            private=True,
            atomic_writes=True,
        )
        self._entities: dict[tuple[str, str], RetainedEntity] = {}
        self._lock = asyncio.Lock()
        self._removed = False
        self._writable = True
        self.healthy = True

    @property
    def entities(self) -> tuple[RetainedEntity, ...]:
        return tuple(self._entities.values())

    async def load(self) -> None:
        try:
            raw = await self._store.async_load()
            if raw is None:
                return
            data = json_object(raw)
            records = data.get("entities")
            if (
                data.get("owner_id") != self.entry.entry_id
                or not isinstance(records, list)
                or len(records) > MAX_ENTITY_RECORDS
            ):
                raise ConfigurationError("invalid_inventory")
            items = [RetainedEntity.from_data(item) for item in records]
            snapshot = ConfigurationManagement(self.hass, self.entry).current()
            if any(item.target_id not in snapshot.targets for item in items):
                raise ConfigurationError("unknown_inventory_target")
            entities = {(item.platform, item.unique_id): item for item in items}
            if len(entities) != len(items):
                raise ConfigurationError("duplicate_inventory_entity")
            self._entities = entities
        except Exception as error:
            # STORE-3: HA's Store raises HomeAssistantError (read failure),
            # UnsupportedStorageVersionError (newer file), KeyError or
            # TypeError (no envelope). The registry fallback works without it.
            _LOGGER.warning(
                "The entity inventory could not be loaded (%s); the registry "
                "entries are used instead",
                str(error)
                if isinstance(error, ConfigurationError)
                else type(error).__name__,
            )
            _LOGGER.debug("Inventory load failure", exc_info=True)
            self.healthy = False
            self._writable = False

    @callback
    def record(self, item: RetainedEntity, context: SourceContext) -> bool:
        """Only a current, correctly bound source can extend the known inventory."""
        if (
            self._removed
            or not context.current
            or context.runtime.entry is not self.entry
        ):
            return False
        item = RetainedEntity.from_data(item.to_data())
        binding = context.runtime.snapshot.bindings.get(
            context.generation.binding_id or ""
        )
        if binding is None or (item.binding_id, item.target_id, item.adapter) != (
            context.generation.binding_id,
            binding.target_id,
            binding.adapter,
        ):
            raise ConfigurationError("inventory_binding_conflict")
        key = item.platform, item.unique_id
        old = self._entities.get(key)
        if old is not None and (
            old.target_id != item.target_id or old.adapter != item.adapter
        ):
            raise ConfigurationError("inventory_identity_conflict")
        if old is None and len(self._entities) >= MAX_ENTITY_RECORDS:
            raise ConfigurationError("inventory_limit")
        self._entities[key] = item
        self._writable = True
        return True

    async def save(self) -> None:
        async with self._lock:
            if self._removed or not self._writable:
                return
            data = {
                "owner_id": self.entry.entry_id,
                "entities": [item.to_data() for item in self.entities],
            }
            try:
                await self._store.async_save(data)
                self.healthy = True
            except OSError, ValueError:
                self.healthy = False

    @callback
    def restore_unavailable(self, *, bindings: set[str] | None = None) -> None:
        """Keep owned registry entries visible even when inventory is unavailable.

        The HA registry remains authoritative for entity IDs, device assignments
        and user customizations. No new device or control is created from a cache.
        """
        ConfigurationManagement(self.hass, self.entry).current()
        registry = er.async_get(self.hass)
        selected = {
            (item.platform, item.unique_id)
            for item in self.entities
            if bindings is not None and item.binding_id in bindings
        }
        for registered in er.async_entries_for_config_entry(
            registry, self.entry.entry_id
        ):
            if registered.platform != DOMAIN or registered.disabled:
                continue
            if (
                bindings is not None
                and (registered.domain, registered.unique_id) not in selected
            ):
                continue
            registered.write_unavailable_state(self.hass)
            state = self.hass.states.get(registered.entity_id)
            if state is not None:
                attributes = {
                    key: value
                    for key, value in state.attributes.items()
                    if key
                    in (
                        "restored",
                        "friendly_name",
                        "icon",
                        "device_class",
                        "unit_of_measurement",
                    )
                }
                attributes[ATTR_SUPPORTED_FEATURES] = 0
                self.hass.states.async_set(
                    registered.entity_id, STATE_UNAVAILABLE, attributes
                )

    async def rekey(self, binding_id: str, old_prefix: str, new_prefix: str) -> bool:
        """Move one binding's records to new unique IDs (P50, gateway exchange).

        Only while the owner is stopped: the stored file is rewritten. A record
        whose new key already exists is dropped. True when something changed.
        """
        await self.load()
        if not self.healthy:
            return False
        changed = False
        entities: dict[tuple[str, str], RetainedEntity] = {}
        for item in self._entities.values():
            if item.binding_id == binding_id and item.unique_id.startswith(old_prefix):
                item = RetainedEntity.from_data(
                    {
                        **item.to_data(),
                        "unique_id": new_prefix + item.unique_id[len(old_prefix) :],
                    }
                )
                changed = True
            entities.setdefault((item.platform, item.unique_id), item)
        if changed:
            self._entities = entities
            await self.save()
        return changed

    async def remove_owner(self) -> None:
        """Only deletion of the complete HA entry removes the inventory file."""
        async with self._lock:
            self._removed = True
            self._entities.clear()
            await self._store.async_remove()


# --- discovery_inventory.py


MAX_AGE = timedelta(days=30)


MAX_RESOURCES_PER_GATEWAY = 1024


def metadata_only(resource: Resource) -> Resource:
    """The description of a resource without any value (1A, P49b): type,
    unit, allowed values, limits, step and writable flag."""
    return Resource(path=resource.path, metadata=resource.metadata)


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


@dataclass(slots=True)
class _Seen:
    resource: Resource
    seen: datetime


@dataclass(slots=True)
class GatewayInventory:
    """Resources discovered before for one gateway."""

    gateway: Gateway
    saved_at: datetime
    resources: dict[str, _Seen] = field(default_factory=dict)
    # 1A (P49b): descriptions without values, kept beyond the age limit until
    # the gateway is deselected or forgotten; only templates, never present.
    templates: dict[str, Resource] = field(default_factory=dict)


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
            if seen >= cutoff:
                # D34: private values an earlier release stored are not
                # loaded; the next save no longer contains them.
                resources[path] = _Seen(stored_resource(resource), seen)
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
        raw_templates = data.get("templates")
        if isinstance(raw_templates, Mapping):
            for path, row in list(raw_templates.items())[:MAX_RESOURCES_PER_GATEWAY]:
                try:
                    resource = resource_from_data(row)
                except ValueError:
                    continue
                if resource.path == path and path not in dropped:
                    stored_templates[path] = metadata_only(resource)
        yield (
            gateway_id,
            GatewayInventory(
                gateway,
                saved_at,
                resources,
                _bounded_templates(stored_templates, described),
            ),
        )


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


# --- counter_selection.py


MAX_ROWS = 2048


SOURCES = frozenset({"local", "cloud"})


_ID = re.compile(r"[^|\x00-\x1f\x7f]{1,256}")


@dataclass(frozen=True, slots=True)
class ShownCounter:
    """Last numbers shown for one counter and the source they came from."""

    source: str
    values: Mapping[str, float]
    # Parts the current source itself has shown; None: all of them (also rows
    # of older versions). A part taken over from the previous source is not
    # confirmed until this source shows it at least as high (P49b).
    confirmed: frozenset[str] | None = None
    # Wall-clock time from which the unconfirmed parts wait; None: not known
    # yet (the wait starts with the next decision).
    since: float | None = None

    def unconfirmed(self) -> frozenset[str]:
        if self.confirmed is None:
            return frozenset()
        return frozenset(self.values) - self.confirmed


def _rows(stored: object) -> Iterable[tuple[str, ShownCounter]]:
    if not isinstance(stored, Mapping):
        return
    counters = stored.get("counters")
    if not isinstance(counters, Mapping):
        return
    for key, row in list(counters.items())[:MAX_ROWS]:
        if not isinstance(key, str) or not all(
            _ID.fullmatch(p) for p in key.split("|")
        ):
            continue
        if not isinstance(row, Mapping) or row.get("source") not in SOURCES:
            continue
        values = row.get("values")
        if not isinstance(values, Mapping) or not values:
            continue
        clean = {
            name: float(number)
            for name, number in values.items()
            if isinstance(name, str)
            and not isinstance(number, bool)
            and isinstance(number, int | float)
            and math.isfinite(number)
        }
        if len(clean) != len(values):
            continue
        if "confirmed" not in row:
            # Older versions: every stored part counts as confirmed.
            yield key, ShownCounter(row["source"], clean)
            continue
        confirmed = row["confirmed"]
        if not isinstance(confirmed, list):
            confirmed = []  # damaged: nothing counts as confirmed
        since = row.get("since")
        if (
            isinstance(since, bool)
            or not isinstance(since, int | float)
            or not math.isfinite(since)
        ):
            since = None  # missing or damaged: the wait starts again
        yield (
            key,
            ShownCounter(
                row["source"],
                clean,
                frozenset(name for name in confirmed if name in clean),
                float(since) if since is not None else None,
            ),
        )
