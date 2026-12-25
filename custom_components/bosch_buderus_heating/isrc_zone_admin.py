"""R-19: the zones of a K30/K40 single-room control: create a zone, delete
a zone, remove a radio room device (three actions).

The actions act on the device of a K30/K40 gateway that lists its zones
(``/zones/list``), never on a room controller, and only through the cloud
access. Each needs ``confirm`` switched on; without it nothing is read or
sent. Deleting a zone removes its settings and its time program for good,
removing a device unpairs it (pairing again needs the app and the device
key); neither can be undone from Home Assistant.

Each action reads the list it changes fresh first (``/zones/list``, or
``/devices`` for a device) and refuses, with nothing sent, a zone or
device that is not listed (any more). Then it sends exactly one request
(``POST /zones``, ``DELETE /zones/zoneN``, ``DELETE /devices/deviceN``)
and reads the list back until it shows the change; nothing is ever sent
again, also not after a request without an answer (only the reading
decides). An outcome that stays open blocks the same action until a reading
confirms it or a few minutes have passed. A zone creation that stayed open
and shows when the action is called again answers with the zone it created
and sends nothing; a call with another name or symbol is refused while that
creation is open, and also when it shows only then (nothing is sent). A new
zone is also refused, with nothing sent, when a listed zone already has the
same name (decoded): this covers a creation that showed only after the block
ended or after a restart. A listed zone without a name in the regular readings
is read fresh, and a match from them is read fresh once more (a zone renamed
in the app does not block its old name); a zone that showed only now gets a
new search of the plant also after such a refusal. A refusal of the gateway
(HTTP 4xx) is reported as such and not read back.

The name of a new zone is coded as the zones of the gateway report it
(``valueConfig`` of a zone name); without any, as UTF-16 in Base64 with at
most 49 characters, the coding the apps use (N-19). A reported coding that is
not known refuses the name, like the name control does. Its symbol is
optional and must be one the gateway advertises for its zones; without
advertised symbols none can be given. The zone number to delete is a whole
number (2.0 counts as 2; 2.7 is refused). After a change the
plant is searched again (``request_rescan``), so a new zone gets its
entities. Expected, untested on a real installation.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from typing import Any, Final

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr

from .action_targets import DEVICE_TARGET_FIELDS, target_devices
from .circuit_controls import ZONE_LIST_PATH, zone_numbers
from .cloud_only_actions import refuse_cloudless_device, refuse_without_cloud
from .const import DOMAIN
from .control import cloud_down_error, refuse_in_hold, refused_error
from .coordinator import BoschBuderusDataUpdateCoordinator
from .device import is_rrc_plant
from .entry_sources import pointt_coordinators
from .ha_compat import device_entry_ids
from .ha_schema import validation as vol
from .pointt import (
    AuthenticationError,
    PointTError,
    ProtocolError,
    RateLimited,
    Resource,
    ResourceError,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
    refusal_from,
)
from .pointt.models import JsonValue
from .program_names import (
    ZONE_NAME_FALLBACK,
    ValueConfig,
    decoded_name,
    encode_name,
    is_zone_name_path,
    k30_k40_gateway,
    name_issue,
    value_config,
)
from .rrc_write import RrcWritePending
from .write_policies import ContractRejected
from .writes import WriteBusy

SERVICE_CREATE_ZONE: Final = "create_room_zone"
SERVICE_DELETE_ZONE: Final = "delete_room_zone"
SERVICE_REMOVE_DEVICE: Final = "remove_room_device"
ZONES_ROOT: Final = "/zones"
DEVICES_ROOT: Final = "/devices"
_ICON_PATH: Final = re.compile(r"^/zones/zone[1-9][0-9]?/icon$")
_DEVICE: Final = re.compile(r"^(?:device)?([1-9][0-9]{0,2})$", re.IGNORECASE)
# The guard keys: an open outcome blocks the same action (``RrcStructWrite``).
_GUARDS: Final = {
    SERVICE_CREATE_ZONE: "isrc_create_zone",
    SERVICE_DELETE_ZONE: "isrc_delete_zone",
    SERVICE_REMOVE_DEVICE: "isrc_remove_device",
}
_PENDING: Final = "isrc_change_pending"
# R-19: an open creation of another zone (another name or symbol).
_OTHER_CREATION: Final = "isrc_create_other_open"

_BASE = {
    **DEVICE_TARGET_FIELDS,
    # Required in the dialog; missing here it is refused with a message.
    vol.Optional("confirm", default=False): cv.boolean,
}
CREATE_SCHEMA: Final = vol.Schema(
    {
        **_BASE,
        vol.Required("name"): cv.string,
        vol.Optional("icon"): cv.string,
    }
)


def whole_number(value: object) -> int:
    """A zone number as a whole number: an int, a float without a fraction
    (2.0) or the digits of one ("2"); anything else (2.7, True, "2.7") is
    refused instead of being cut to a whole number."""
    if isinstance(value, bool):
        raise vol.Invalid("expected a whole number")
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and (text := value.strip()).isdecimal():
        return int(text)
    raise vol.Invalid("expected a whole number")


DELETE_SCHEMA: Final = vol.Schema(
    {**_BASE, vol.Required("zone"): vol.All(whole_number, vol.Range(1, 99))}
)
REMOVE_SCHEMA: Final = vol.Schema({**_BASE, vol.Required("radio_device"): cv.string})


def _error(key: str, **placeholders: str) -> ServiceValidationError:
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=key,
        translation_placeholders=placeholders or None,
    )


def _failure(key: str) -> HomeAssistantError:
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


@callback
def async_setup_actions(hass: HomeAssistant) -> None:
    """Register the three actions once, in ``async_setup``."""
    for name, handler, schema in (
        (SERVICE_CREATE_ZONE, async_create_zone, CREATE_SCHEMA),
        (SERVICE_DELETE_ZONE, async_delete_zone, DELETE_SCHEMA),
        (SERVICE_REMOVE_DEVICE, async_remove_device, REMOVE_SCHEMA),
    ):
        hass.services.async_register(
            DOMAIN,
            name,
            handler,
            schema=schema,
            supports_response=SupportsResponse.OPTIONAL,
        )


def zone_controller(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    """A K30/K40 gateway with a single-room control (a zone list), no room
    controller."""
    return (
        k30_k40_gateway(coordinator.gateway.device_type)
        and coordinator.control_context().room_controller_checked
        and not is_rrc_plant(coordinator)
        and ZONE_LIST_PATH in coordinator.resources
    )


def _coordinator(call: ServiceCall) -> BoschBuderusDataUpdateCoordinator:
    """The cloud coordinator of the one gateway device of the call, checked:
    a zone controller with a usable cloud and the confirmation."""
    devices = target_devices(call.data)
    if len(devices) != 1:
        raise _error("isrc_one_gateway")
    hass = call.hass
    device = dr.async_get(hass).async_get(devices[0])
    found: BoschBuderusDataUpdateCoordinator | None = None
    if device is not None:
        for entry_id in device_entry_ids(device):
            entry = hass.config_entries.async_get_entry(entry_id)
            if entry is None or entry.domain != DOMAIN:
                continue
            for coordinator in pointt_coordinators(entry) or ():
                identifier = coordinator.plant_model.gateway_device.identifier
                if (DOMAIN, identifier) in device.identifiers:
                    found = coordinator
        if found is None:
            refuse_cloudless_device(hass, device)
    if found is None:
        raise _error("isrc_no_target")
    refuse_without_cloud(found)
    if not zone_controller(found):
        raise _error("isrc_not_supported")
    if call.data["confirm"] is not True:
        raise _error("isrc_confirm_required")
    if (down := cloud_down_error(found)) is not None:
        raise down
    refuse_in_hold(found)
    return found


def _listed_zones(reading: Resource) -> frozenset[int]:
    numbers = zone_numbers(reading) if reading.path == ZONE_LIST_PATH else None
    if numbers is None:
        raise WriteValidationError("The zone list cannot be read")
    return numbers


def _listed_devices(reading: Resource) -> frozenset[str]:
    if reading.path != DEVICES_ROOT or reading.metadata.resource_type != "refEnum":
        raise WriteValidationError("The device list cannot be read")
    return frozenset(reference.path for reference in reading.references)


def device_path(value: object) -> str | None:
    """``/devices/deviceN`` for "deviceN", "N" or a whole number N (1-999)."""
    text = str(value).strip() if isinstance(value, str | int) else ""
    if isinstance(value, bool) or (match := _DEVICE.fullmatch(text)) is None:
        return None
    return f"{DEVICES_ROOT}/device{int(match.group(1))}"


def name_coding(resources: Mapping[str, Resource]) -> ValueConfig:
    """N-19: the coding the zone names of the gateway report, else the
    coding of the apps; refused (``ServiceValidationError``, nothing read or
    sent) when the zone names report only a coding that is not known, as the
    name control refuses it (``name_coding_unknown``)."""
    unknown = False
    for path in sorted(resources):
        if not is_zone_name_path(path):
            continue
        resource = resources[path]
        if (config := value_config(resource)) is not None:
            return config
        if (
            "valueConfig" in resource.program_fields
            or "valueConfig" in resource.unknown_fields
        ):
            unknown = True
    if unknown:
        raise _error("isrc_name_coding_unknown")
    return ZONE_NAME_FALLBACK


def advertised_icons(resources: Mapping[str, Resource]) -> frozenset[str]:
    """The symbols the zones of the gateway advertise."""
    return frozenset(
        value
        for path, resource in resources.items()
        if _ICON_PATH.fullmatch(path)
        for value in resource.metadata.allowed_values
        if isinstance(value, str) and value
    )


def creation_value(
    resources: Mapping[str, Resource], name: str, icon: str | None
) -> dict[str, JsonValue]:
    """The body of a new zone; refused (``ServiceValidationError``, nothing
    read or sent) for a name the coding cannot hold or an unknown symbol."""
    config = name_coding(resources)
    text = name.strip()
    if (issue := name_issue(text, config)) is not None:
        raise _error(issue, max=str(config.max_length), charset=config.charset)
    value: dict[str, JsonValue] = {"name": encode_name(text, config)}
    if icon is not None and icon.strip():
        symbol = icon.strip()
        # Only an advertised symbol; without any, none is sent.
        if symbol not in advertised_icons(resources):
            raise _error("isrc_icon_unknown")
        value["icon"] = symbol
    return value


async def _zone_named(
    client: Any,
    gateway_id: str,
    readings: Mapping[str, Resource],
    listed: frozenset[int],
    text: str,
) -> int | None:
    """R-19: the listed zone that already has the name ``text`` (decoded),
    else None. A listed zone without a name in the regular readings (a zone
    that shows only now) is read fresh, and a zone without a name resource
    has none. A match from the regular readings is read fresh once more: a
    zone renamed in the app since then does not block its old name."""
    for number in sorted(listed):
        path = f"{ZONES_ROOT}/zone{number}/name"
        known = readings.get(path)
        resource = known
        if resource is None:
            try:
                resource = await client.get_resource(gateway_id, path)
            except ResourceError:
                continue
        name = decoded_name(resource)
        if name is None or name.strip() != text:
            continue
        if known is not None:
            try:
                fresh = decoded_name(await client.get_resource(gateway_id, path))
            except ResourceError:
                fresh = name  # unreadable now: the known name still counts
            if fresh is None or fresh.strip() != text:
                continue
        return number
    return None


def _search_for_new_zones(
    coordinator: BoschBuderusDataUpdateCoordinator, numbers: frozenset[int]
) -> None:
    """R-19: plan a search of the plant when a listed zone has no resource of
    its own yet (none found by a search and none read), so a zone that showed
    only now gets its entities also after a refusal; a regular reading of the
    zone list alone does not count, it gives the zone no entities."""
    data = coordinator.data or {}
    for number in numbers:
        prefix = f"{ZONES_ROOT}/zone{number}/"
        if not any(path.startswith(prefix) for path in coordinator.resources) and (
            not any(path.startswith(prefix) for path in data)
        ):
            coordinator.request_rescan()
            return


async def _search_after_refusal(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> None:
    """R-19: after ``isrc_create_other_open`` the list is read once more (a
    read, nothing is sent); an unreadable list leaves it to the next search."""
    try:
        reading = await coordinator.client.get_resource(
            coordinator.gateway.gateway_id, ZONE_LIST_PATH
        )
        listed = _listed_zones(reading)
    except PointTError, WriteValidationError:
        return
    _search_for_new_zones(coordinator, listed)


async def _run(
    coordinator: BoschBuderusDataUpdateCoordinator,
    action: str,
    path: str,
    preflight: Callable[[], Awaitable[Any]],
    send: Callable[[Any], Awaitable[None]],
    confirm: Callable[[Any], Awaitable[Any]],
    late_check: Callable[[Resource], bool],
    *,
    earlier_settles: bool = False,
    request: object = None,
) -> Any:
    """One change in the write transaction of the gateway; the result of
    ``confirm`` (its first item: the readings to publish). With
    ``earlier_settles`` an open change of the same action that a reading now
    shows is the answer, and nothing is sent (``RrcStructWrite``). With a
    ``request`` an open change that asked for something else refuses this one
    (``isrc_create_other_open``), also when it shows only now."""
    outcome: dict[str, Any] = {}

    async def operation() -> tuple[Resource, ...]:
        async def confirmed(state: Any) -> Any:
            result = await confirm(state)
            if result is not None:
                outcome["result"] = result
            return result

        try:
            result = await coordinator.rrc_struct_writes.async_write(
                preflight=preflight,
                send=send,
                confirm=confirmed,
                guard=f"{coordinator.gateway.gateway_id}:{_GUARDS[action]}",
                pending_reason=_PENDING,
                on_sent=lambda: coordinator.note_rrc_write_sent(path),
                earlier_settles=earlier_settles,
                request=request,
                other_request_reason=_OTHER_CREATION if request is not None else None,
            )
        except PointTError as err:
            if (refused := refusal_from(err)) is not None:
                # Refused: nothing changed and nothing is read back.
                raise refused from err
            raise
        # Also the result of an earlier change that settles this one.
        outcome["result"] = result
        readings: tuple[Resource, ...] = result[0]
        return readings

    try:
        await coordinator.async_run_rrc_operation(
            path, operation, require_snapshot=False, late_check=late_check
        )
    except PointTError as err:
        raise _translated(err) from err
    return outcome.get("result")


def _translated(err: PointTError) -> HomeAssistantError:
    """The message of a failed change; nothing was sent unless it stayed
    unconfirmed."""
    if isinstance(err, ContractRejected | RrcWritePending):
        return _error(err.translation_key)
    if isinstance(err, WriteRefused):
        return refused_error(err)
    if isinstance(err, WriteNotConfirmed):
        return _failure("write_not_confirmed")
    if isinstance(err, WriteBusy):
        return _failure("write_busy")
    if isinstance(err, WriteValidationError):
        return _error("isrc_list_unreadable")
    if isinstance(err, AuthenticationError):
        return _failure("write_authentication_failed")
    if isinstance(err, RateLimited):
        return _failure("write_rate_limited")
    return _failure("write_failed")


async def async_create_zone(call: ServiceCall) -> ServiceResponse:
    """Create one zone; answers with its number."""
    coordinator = _coordinator(call)
    readings = {
        path: snapshot.resource for path, snapshot in (coordinator.data or {}).items()
    }
    value = creation_value(readings, call.data["name"], call.data.get("icon"))
    text = call.data["name"].strip()
    client = coordinator.app_client
    gateway_id = coordinator.gateway.gateway_id
    before: list[frozenset[int]] = []

    async def preflight() -> frozenset[int]:
        listed = _listed_zones(await client.get_resource(gateway_id, ZONE_LIST_PATH))
        # R-19: a zone of this name is listed already (a creation that showed
        # after the block ended or after a restart): none is created twice.
        if (
            number := await _zone_named(client, gateway_id, readings, listed, text)
        ) is not None:
            _search_for_new_zones(coordinator, frozenset({number}))
            raise ContractRejected("isrc_zone_name_taken")
        before[:] = [listed]
        return listed

    async def send(_before: frozenset[int]) -> None:
        try:
            await client.post_resource(gateway_id, ZONES_ROOT, value)
        except ProtocolError:
            return  # accepted, the answer unreadable: the list decides

    async def confirm(
        listed_before: frozenset[int],
    ) -> tuple[tuple[Resource, ...], tuple[int, ...]] | None:
        reading = await client.get_resource(gateway_id, ZONE_LIST_PATH)
        try:
            new = sorted(_listed_zones(reading) - listed_before)
        except WriteValidationError:
            return None
        return ((reading,), tuple(new)) if new else None

    def late_check(reading: Resource) -> bool:
        numbers = zone_numbers(reading)
        return bool(before) and numbers is not None and bool(numbers - before[0])

    try:
        result = await _run(
            coordinator,
            SERVICE_CREATE_ZONE,
            ZONE_LIST_PATH,
            preflight,
            send,
            confirm,
            late_check,
            # R-19: a creation that stayed open and shows now is the answer; a
            # second POST would create a second zone. Only for the same name
            # and symbol: a call asking for another zone is refused, nothing
            # sent.
            earlier_settles=True,
            request=value,
        )
    except HomeAssistantError as err:
        if err.translation_key == _OTHER_CREATION:
            # The open creation may show now: its zone gets its entities.
            await _search_after_refusal(coordinator)
        raise
    return {
        "result": "created",
        "zones": list(result[1]) if result else [],
        "rescan": coordinator.request_rescan(),
    }


async def async_delete_zone(call: ServiceCall) -> ServiceResponse:
    """Delete one listed zone."""
    coordinator = _coordinator(call)
    zone: int = call.data["zone"]
    client = coordinator.app_client
    gateway_id = coordinator.gateway.gateway_id

    async def preflight() -> None:
        listed = _listed_zones(await client.get_resource(gateway_id, ZONE_LIST_PATH))
        if zone not in listed:
            raise ContractRejected("isrc_zone_not_listed")

    async def send(_state: None) -> None:
        try:
            await client.delete_resource(gateway_id, f"{ZONES_ROOT}/zone{zone}")
        except ProtocolError:
            return

    async def confirm(_state: None) -> tuple[tuple[Resource, ...]] | None:
        reading = await client.get_resource(gateway_id, ZONE_LIST_PATH)
        try:
            listed = _listed_zones(reading)
        except WriteValidationError:
            return None
        return ((reading,),) if zone not in listed else None

    def late_check(reading: Resource) -> bool:
        numbers = zone_numbers(reading)
        return numbers is not None and zone not in numbers

    await _run(
        coordinator,
        SERVICE_DELETE_ZONE,
        ZONE_LIST_PATH,
        preflight,
        send,
        confirm,
        late_check,
    )
    return {"result": "deleted", "zone": zone, "rescan": coordinator.request_rescan()}


async def async_remove_device(call: ServiceCall) -> ServiceResponse:
    """Remove one listed radio room device from the single-room control."""
    path = device_path(call.data["radio_device"])
    if path is None:
        raise _error("isrc_device_unknown")
    coordinator = _coordinator(call)
    if DEVICES_ROOT not in coordinator.resources:
        raise _error("isrc_not_supported")
    client = coordinator.app_client
    gateway_id = coordinator.gateway.gateway_id

    async def preflight() -> None:
        listed = _listed_devices(await client.get_resource(gateway_id, DEVICES_ROOT))
        if path not in listed:
            raise ContractRejected("isrc_device_not_listed")

    async def send(_state: None) -> None:
        try:
            await client.delete_resource(gateway_id, path)
        except ProtocolError:
            return

    async def confirm(_state: None) -> tuple[tuple[Resource, ...]] | None:
        reading = await client.get_resource(gateway_id, DEVICES_ROOT)
        try:
            listed = _listed_devices(reading)
        except WriteValidationError:
            return None
        return ((reading,),) if path not in listed else None

    def late_check(reading: Resource) -> bool:
        try:
            return path not in _listed_devices(reading)
        except WriteValidationError:
            return False

    await _run(
        coordinator,
        SERVICE_REMOVE_DEVICE,
        DEVICES_ROOT,
        preflight,
        send,
        confirm,
        late_check,
    )
    return {
        "result": "removed",
        "radio_device": path.rsplit("/", 1)[1],
        "rescan": coordinator.request_rescan(),
    }
