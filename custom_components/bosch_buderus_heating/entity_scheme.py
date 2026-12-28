"""The form of an entity and the rule of existence (plan 3.16, OA-11a).

**Scheme.** One place answers which unique-ID form (scheme) the entity of a
path has: a local single entity ``<gateway>:local_only:<path>`` or a resource
entity ``<gateway>:<path>`` (``scheme``, LO-1, part of the identity freeze
INV-01). The form never depends on the kind of the access that delivers the
path: a path the app cloud does not deliver is a local single entity also
while another cloud delivers it, a path both deliver is a resource entity.
Today's rules become rules of this module:

- LO-1: a registered form stays; with both forms registered the local single
  entity is the entity of the reading (today's heal rules); otherwise the
  static table (``app_local_only``: the reviewed local single entities of
  local_only.CATALOG, which the app cloud does not deliver, and the
  maintained list ``APP_REFUSED_PATHS`` of further paths it refuses);
- LO-2: whether an entry moves between the forms (the hand-over 8C-c to a
  cloud sensor, local_only_sensor, and the heal back, local_only_heal)
  depends on the way, the registry field ``local_handover`` of the kind of
  the plant's active cloud (``moves_entries``), never on the kind's name; a
  kind without it feeds an existing local single entity as its second
  source;
- LO-5: the heal (local_only_heal) applies where the static table names the
  local single entity and a resource entry is registered, whichever access
  created it, under a way that moves entries; ``scheme`` gives the form
  before it;
- BA-2: local single entities are created and fed when any active source of
  the plant delivers the path (``cloud_feeds_local_only``), not only with a
  configured local access.

**Existence.** A registered, switched-on entity of a plant is always an
entity object while its form is known (rule of existence, INV-27, AR-08):
where no source builds it (a removed cloud access, readings the local view
reads again only after a start), ``SourcelessEntity`` stands in for it,
unavailable (reason ``no_source``), with the name, classes, unit,
capabilities and device the registry holds, so nothing in the registry
changes and Home Assistant shows no "no longer provided" entry. It gives
way as soon as a source builds the real entity (managed_platforms).
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum
from functools import lru_cache
from typing import TYPE_CHECKING, Any, Final

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity import Entity

from .access_types import access_type
from .const import DOMAIN
from .local_only import definition_for

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

# Plan 3.16: the reason an entity object without a source is unavailable.
NO_SOURCE: Final = "no_source"
# The unique ID of a local single entity after ``<gateway>:`` starts so.
LOCAL_ONLY_PART: Final = "local_only:"
# LO-1 (3): the paths the app cloud refuses although another access delivers
# them; their entity is a local single entity whichever access delivers it.
# Empty: the app cloud delivers every known path (local_only_under), and a
# reading behind a directory it refuses to list it still delivers when asked
# by its path (resource_catalog.REFUSED_CONTAINER_LEAVES, read one by one by
# discovery_containers). A path joins this list only with a recorded refusal
# of the app cloud; OA-11a-S12 reconciles it.
APP_REFUSED_PATHS: Final[frozenset[str]] = frozenset()


class Scheme(StrEnum):
    """The unique-ID form of the entity of a path."""

    RESOURCE = "resource"  # <gateway>:<path>
    LOCAL_ONLY = "local_only"  # <gateway>:local_only:<path>


def scheme(
    *,
    local_registered: bool,
    resource_registered: bool,
    app_local_only: bool,
) -> Scheme:
    """LO-1: the form of the entity of a path.

    (1) A registered form stays, whichever source and access change; (2)
    with both forms registered the local single entity is the entity of the
    reading (today's heal rules remove or keep the other); (3) otherwise the
    static table: a path the app cloud does not deliver (``app_local_only``,
    also when only the local access or another cloud delivers it, (4)) is a
    local single entity, any other path a resource entity. The heal of a
    registered resource entry (LO-5) is local_only_heal's: under a way that
    moves entries (``moves_entries``) it turns that entry into the local
    single entity, which then is registered.
    """
    if local_registered:
        return Scheme.LOCAL_ONLY
    if resource_registered:
        return Scheme.RESOURCE
    return Scheme.LOCAL_ONLY if app_local_only else Scheme.RESOURCE


def resource_unique_id(gateway_id: str, path: str) -> str:
    """The unique ID of the resource entity of a path (``<gateway>:<path>``)."""
    return f"{gateway_id}:{path.strip('/').replace('/', ':')}"


@lru_cache(maxsize=8192)
def app_local_only(path: str) -> bool:
    """LO-1 (3), INV-01: the static table: a path whose entity is a local
    single entity whichever access delivers it, a reviewed local reading the
    app cloud does not deliver (local_only.CATALOG) or a path it refuses
    (``APP_REFUSED_PATHS``). A path outside both that a cloud delivers
    keeps the resource form the app would give it."""
    return path in APP_REFUSED_PATHS or definition_for(path) is not None


def kind_moves_entries(kind: str | None) -> bool:
    """LO-2: whether the active cloud of this kind may move entries between
    the forms (8C-c, heal); a plant without a cloud keeps today's rules. An
    unknown kind never moves anything."""
    if kind is None:
        return True
    access = access_type(kind)
    return access is not None and access.local_handover is True


def cloud_kind(coordinator: object) -> str | None:
    """The kind of the access whose binding feeds this coordinator, if it is
    a cloud access; None for a view from local readings alone."""
    source = getattr(coordinator, "source", None)
    connection = getattr(source, "connection", None)
    connection_id = getattr(connection, "connection_id", None)
    snapshot = getattr(getattr(connection, "runtime", None), "snapshot", None)
    connections = getattr(snapshot, "connections", None)
    if not isinstance(connection_id, str) or connections is None:
        return None
    stored = connections.get(connection_id)
    kind = getattr(stored, "kind", None)
    if not isinstance(kind, str):
        return None
    access = access_type(kind)
    return kind if access is not None and access.role_in_plant == "cloud" else None


def moves_entries(coordinator: object) -> bool:
    """LO-2 for one coordinator: the way of its plant's active cloud."""
    return kind_moves_entries(cloud_kind(coordinator))


def cloud_feeds_local_only(coordinator: object) -> bool:
    """BA-2: the active cloud of the plant delivers paths whose entity is a
    local single entity and feeds them as a source of its own (a kind that
    does not move entries); the app cloud does not deliver those paths."""
    return cloud_kind(coordinator) is not None and not moves_entries(coordinator)


# ------------------------------------------------------- rule of existence


class SourcelessEntity(Entity):
    """A registered entity no source builds right now (plan 3.16).

    Unavailable; everything Home Assistant writes to the registry when an
    entity is added comes from the registry entry itself, so the entry, its
    device and its long-term statistics stay as they are.
    """

    _attr_should_poll = False
    _attr_available = False
    sourceless = True

    def __init__(self, entry: er.RegistryEntry, device: dr.DeviceInfo | None) -> None:
        self._entry = entry
        self._attr_unique_id = entry.unique_id
        self._attr_has_entity_name = entry.has_entity_name
        self._attr_name = entry.original_name
        self._attr_translation_key = entry.translation_key
        self._attr_icon = entry.original_icon
        self._attr_device_class = entry.original_device_class
        self._attr_entity_category = entry.entity_category
        self._attr_unit_of_measurement = entry.unit_of_measurement
        self._attr_supported_features = entry.supported_features
        self._attr_device_info = device
        self.reason = NO_SOURCE

    @property
    def capability_attributes(self) -> dict[str, Any] | None:
        return dict(self._entry.capabilities) if self._entry.capabilities else None

    @property
    def unit_of_measurement(self) -> str | None:
        return self._attr_unit_of_measurement


def _device_info(
    devices: dr.DeviceRegistry, device_id: str | None
) -> dr.DeviceInfo | None:
    """The registered device, so the stand-in stays assigned to it: by its
    identifiers, or by its connections for a device without identifiers;
    None without a device (the registry entry keeps its device anyway)."""
    device = devices.async_get(device_id) if device_id else None
    if device is None:
        return None
    if device.identifiers:
        return dr.DeviceInfo(identifiers=set(device.identifiers))
    if connections := getattr(device, "connections", None):
        return dr.DeviceInfo(connections=set(connections))
    return None


def sourceless_entities(
    hass: HomeAssistant,
    entry_id: str,
    domain: str,
    prefix: str,
    present: Iterable[str],
) -> list[SourcelessEntity]:
    """A stand-in for each switched-on registry entry of this entry, platform
    and unique-ID prefix (one gateway) that has no entity object: neither
    among ``present`` (unique IDs a source builds) nor added already."""
    registry = er.async_get(hass)
    devices = dr.async_get(hass)
    built = frozenset(present)
    found: list[SourcelessEntity] = []
    for item in er.async_entries_for_config_entry(registry, entry_id):
        if (
            item.domain != domain
            or item.platform != DOMAIN
            or item.disabled_by is not None
            or not item.unique_id.startswith(prefix)
            or item.unique_id in built
        ):
            continue
        found.append(SourcelessEntity(item, _device_info(devices, item.device_id)))
    return found
