"""P13.1: the action ``set_gateway_clock``: set the gateway clock to the time
of Home Assistant.

The action targets the device of a gateway and is offered for each gateway
whose clock (``/gateway/DateTime`` or ``/gateway/dateTime``) the gateway
reports as writable. R-17: on a room controller also ``/gateway/time/current``
(``DateTime`` first); its clock is set in the form it reports, with its
offset and its weekday where the reading has them. Nothing is set
automatically or periodically.

Before the one request, the clock is read again on the gateway (in the same
write transaction as the request). The change is refused, with nothing
sent, when that reading is not exactly local time without a zone
(``2026-11-24T10:00:00``; on a room controller also with an offset and a
weekday, ``2026-11-24T10:00:00+01:00 Tu``), when the deviation is nearly a
whole number of hours (the gateway probably keeps another time convention;
a wrong one would shift every time program by hours), or when ``confirm`` is not true.

The value is the current local time of Home Assistant in its time zone, in
the same form. It is sent once and read back with the read-back schedule of
the gateway; it counts as set when the gateway then deviates by at most 60
seconds. A refusal of the gateway (HTTP 4xx) is reported as such and not
read back; after a request without an answer only the read-back decides.
Nothing is sent again. ``validate_only`` reads and checks and answers with
the value and the deviation, without sending. The clock is set only through
the cloud access; a system without a cloud account refuses the action
(``cloud_only_actions``). Expected, untested on a real installation.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import tzinfo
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
from homeassistant.util import dt as dt_util

from .action_targets import DEVICE_TARGET_FIELDS, target_devices
from .cloud_only_actions import refuse_cloudless_device, refuse_without_cloud
from .const import DOMAIN
from .control import cloud_down_error, refuse_in_hold, refused_error
from .coordinator import BoschBuderusDataUpdateCoordinator, Freshness
from .device import is_rrc_plant
from .entry_sources import pointt_coordinators
from .gateway_clock import (
    clock_form,
    clock_path,
    clock_text,
    difference_seconds,
    form_clock_text,
    form_difference_seconds,
    hour_convention,
    rrc_clock_path,
)
from .ha_compat import device_entry_ids
from .ha_schema import validation as vol
from .pointt import (
    AuthenticationError,
    PointTError,
    ProtocolError,
    RateLimited,
    Resource,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
    refusal_from,
)
from .rrc_write import RrcStructWrite
from .write_policies import ContractRejected
from .writes import WriteBusy

SERVICE_SET_GATEWAY_CLOCK: Final = "set_gateway_clock"
# The gateway counts as set at most this far from Home Assistant's time.
CONFIRM_TOLERANCE_SECONDS: Final = 60
SERVICE_SCHEMA: Final = vol.Schema(
    {
        **DEVICE_TARGET_FIELDS,
        # Required in the dialog; missing here it is refused with a message.
        vol.Optional("confirm", default=False): cv.boolean,
        vol.Optional("validate_only", default=False): cv.boolean,
    }
)


def _error(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


def _failure(key: str) -> HomeAssistantError:
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


@callback
def async_setup_actions(hass: HomeAssistant) -> None:
    """Register the action once, in ``async_setup``."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_GATEWAY_CLOCK,
        async_set_gateway_clock,
        schema=SERVICE_SCHEMA,
        supports_response=SupportsResponse.OPTIONAL,
    )


def _coordinator(
    hass: HomeAssistant, device_id: str
) -> BoschBuderusDataUpdateCoordinator:
    """The cloud coordinator whose gateway device ``device_id`` is."""
    device = dr.async_get(hass).async_get(device_id)
    if device is not None:
        for entry_id in device_entry_ids(device):
            entry = hass.config_entries.async_get_entry(entry_id)
            if entry is None or entry.domain != DOMAIN:
                continue
            for coordinator in pointt_coordinators(entry) or ():
                identifier = coordinator.plant_model.gateway_device.identifier
                if (DOMAIN, identifier) in device.identifiers:
                    return coordinator
        refuse_cloudless_device(hass, device)
    raise _error("gateway_clock_no_target")


def _zone(hass: HomeAssistant) -> tzinfo:
    """The time zone of Home Assistant; refused when none is set."""
    zone = (
        dt_util.get_time_zone(hass.config.time_zone) if hass.config.time_zone else None
    )
    if zone is None:
        raise _error("gateway_clock_no_time_zone")
    return zone


def _clock(coordinator: BoschBuderusDataUpdateCoordinator) -> Resource:
    """The current reading of the clock the gateway reports as writable."""
    if not coordinator.control_context().room_controller_checked:
        raise _error("gateway_clock_not_supported")
    # R-17: a room controller's clock, DateTime before time/current.
    path = (
        rrc_clock_path(coordinator.resources)
        if is_rrc_plant(coordinator)
        else clock_path(coordinator.resources)
    )
    snapshot = (coordinator.data or {}).get(path) if path is not None else None
    if snapshot is None or not snapshot.resource.metadata.writable:
        raise _error("gateway_clock_not_writable")
    if not snapshot.available or snapshot.freshness is not Freshness.FRESH:
        raise _error("gateway_clock_not_readable")
    return snapshot.resource


def _deviation(value: object, zone: tzinfo, *, rrc: bool) -> int | None:
    """The deviation of a reading in the form of the gateway (R-17: a room
    controller's form), None for another form."""
    if rrc:
        return form_difference_seconds(value, dt_util.utcnow(), zone)
    return difference_seconds(value, dt_util.utcnow(), zone)


def _value(reading: Resource, zone: tzinfo, *, rrc: bool) -> str:
    """The time to send now, in the form of the reading."""
    form = clock_form(reading.value) if rrc else None
    if form is not None:
        return form_clock_text(dt_util.utcnow(), zone, form)
    return clock_text(dt_util.utcnow(), zone)


def _check(reading: Resource, path: str, zone: tzinfo, *, rrc: bool = False) -> int:
    """The deviation of a fresh reading; refused (``ContractRejected``, so
    nothing is sent) by any rule of the module notes."""
    if reading.path != path or not reading.metadata.writable:
        raise ContractRejected("gateway_clock_not_writable")
    deviation = _deviation(reading.value, zone, rrc=rrc)
    if not reading.has_value or deviation is None:
        raise ContractRejected("gateway_clock_format_unknown")
    if hour_convention(deviation):
        raise ContractRejected("gateway_clock_convention")
    return deviation


def _shows_time(zone: tzinfo, *, rrc: bool = False) -> Callable[[Resource], bool]:
    """Whether a reading is within the tolerance of Home Assistant's time."""

    def shows(reading: Resource) -> bool:
        deviation = _deviation(reading.value, zone, rrc=rrc)
        return deviation is not None and abs(deviation) <= CONFIRM_TOLERANCE_SECONDS

    return shows


async def async_set_gateway_clock(call: ServiceCall) -> ServiceResponse:
    """Handle the devices one after the other; the first failure ends it.

    X101: every device is found and checked first (a gateway of the action
    with a cloud, a clock it reports as writable and current, a time zone and
    the confirmation), so a device that cannot take the time stops the action
    before any other gateway is changed.
    """
    targets = [
        (device_id, _coordinator(call.hass, device_id))
        for device_id in target_devices(call.data)
    ]
    for _device_id, coordinator in targets:
        _check_target(call.hass, coordinator, call.data)
    responses: dict[str, Any] = {}
    for device_id, coordinator in targets:
        responses[device_id] = await _async_set_one(call.hass, coordinator, call.data)
    return responses


def _check_target(
    hass: HomeAssistant,
    coordinator: BoschBuderusDataUpdateCoordinator,
    data: Mapping[str, Any],
) -> None:
    """The checks of one gateway that need no request; refused otherwise."""
    refuse_without_cloud(coordinator)
    if (down := cloud_down_error(coordinator)) is not None:
        raise down
    _zone(hass)
    _clock(coordinator)
    if not data["validate_only"] and data["confirm"] is not True:
        raise _error("gateway_clock_confirm_required")


async def _async_set_one(
    hass: HomeAssistant,
    coordinator: BoschBuderusDataUpdateCoordinator,
    data: Mapping[str, Any],
) -> dict[str, Any]:
    refuse_without_cloud(coordinator)
    if (down := cloud_down_error(coordinator)) is not None:
        raise down
    zone = _zone(hass)
    shown = _clock(coordinator)
    path = shown.path
    rrc = is_rrc_plant(coordinator)
    if data["validate_only"]:
        try:
            live = await coordinator.async_read_live((shown,))
        except PointTError as err:
            raise _translated(err) from err
        reading = live.get(path)
        if reading is None:
            raise _error("gateway_clock_not_readable")
        try:
            deviation = _check(reading, path, zone, rrc=rrc)
        except ContractRejected as err:
            raise _error(err.reason) from err
        return {
            "result": "validated",
            "value": _value(reading, zone, rrc=rrc),
            "deviation_before": deviation,
        }
    if data["confirm"] is not True:
        raise _error("gateway_clock_confirm_required")
    refuse_in_hold(coordinator)
    outcome: dict[str, Any] = {}
    shows = _shows_time(zone, rrc=rrc)
    gateway_id = coordinator.gateway.gateway_id
    client = coordinator.client

    async def preflight() -> Resource:
        reading = await client.get_resource(gateway_id, path)
        outcome["deviation_before"] = _check(reading, path, zone, rrc=rrc)
        return reading

    async def send(reading: Resource) -> None:
        # The time of the moment the request leaves, in the form read.
        outcome["value"] = _value(reading, zone, rrc=rrc)
        try:
            await client.put_resource_value(gateway_id, path, outcome["value"])
        except ProtocolError:
            # Accepted, but the answer could not be read: reading decides.
            return

    async def confirm(_reading: Resource) -> tuple[Resource, ...] | None:
        reading = await client.get_resource(gateway_id, path)
        if reading.path != path or not shows(reading):
            return None
        outcome["deviation_after"] = _deviation(reading.value, zone, rrc=rrc)
        return (reading,)

    async def operation() -> tuple[Resource, ...]:
        writer = RrcStructWrite(
            sleep=coordinator._switch_program_service.sleep,
            delays=coordinator.write_read_back_delays(),
        )
        try:
            return await writer.async_write(
                preflight=preflight,
                send=send,
                confirm=confirm,
                on_sent=lambda: coordinator.note_rrc_write_sent(path),
            )
        except PointTError as err:
            if (refused := refusal_from(err)) is not None:
                # P03.3: refused, nothing changed and nothing is read back.
                raise refused from err
            raise

    try:
        await coordinator.async_run_rrc_operation(path, operation, late_check=shows)
    except PointTError as err:
        raise _translated(err) from err
    return {
        "result": "sent",
        "value": outcome.get("value"),
        "deviation_before": outcome.get("deviation_before"),
        "deviation_after": outcome.get("deviation_after"),
    }


def _translated(err: PointTError) -> HomeAssistantError:
    """The message of a failed read or write; nothing was sent unless the
    write stayed unconfirmed."""
    if isinstance(err, ContractRejected):
        return _error(err.reason)
    if isinstance(err, WriteRefused):
        return refused_error(err)
    if isinstance(err, WriteNotConfirmed):
        return _failure("write_not_confirmed")
    if isinstance(err, WriteBusy):
        return _failure("write_busy")
    if isinstance(err, WriteValidationError):
        return _error("gateway_clock_not_readable")
    if isinstance(err, AuthenticationError):
        return _failure("write_authentication_failed")
    if isinstance(err, RateLimited):
        return _failure("write_rate_limited")
    return _failure("write_failed")
