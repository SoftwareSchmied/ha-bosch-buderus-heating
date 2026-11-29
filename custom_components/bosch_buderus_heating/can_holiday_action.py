"""P17b (P17.2 k, U-39): the action `set_can_bus_holiday`.

The holiday of one heating circuit of an iCom system on a CAN bus. The action
targets the device of the gateway and names the circuit (`hc1` ...). It is
refused, with nothing sent, unless the gateway is an iCom gateway that
reports the bus CAN and both holiday paths of that circuit as writable.

Setting a holiday takes two steps, one after the other, each read fresh,
sent once and read back on the gateway's schedule: first the period
(`holidayMode/startStop`), then, only once the period is confirmed, the
switch (`holidayMode/activated` = `ON`). When the first step fails,
nothing else is sent. When the second fails, the period stays as written
(it is not taken back) and the action says that the period is set but the
holiday is not switched on. Ending a holiday (`active` false) sends only
`OFF`. A value the fresh reading already shows is not sent again. Only the
cloud sets the holiday: a system without a cloud account refuses the action
(`cloud_only_actions`). Expected, untested on a real installation.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Final

from homeassistant.core import HomeAssistant, ServiceCall, callback
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr

from . import can_holiday
from .action_targets import DEVICE_TARGET_FIELDS, target_devices
from .cloud_only_actions import refuse_cloudless_device, refuse_without_cloud
from .const import DOMAIN
from .control import cloud_down_error, refuse_in_hold, refused_error
from .coordinator import BoschBuderusDataUpdateCoordinator
from .device_family import BUS_CAN, FAMILY_ICOM
from .entry_sources import pointt_coordinators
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

SERVICE_SET_CAN_BUS_HOLIDAY: Final = "set_can_bus_holiday"
SERVICE_SCHEMA: Final = vol.Schema(
    {
        **DEVICE_TARGET_FIELDS,
        vol.Required("circuit"): cv.string,
        vol.Optional("start_date"): cv.date,
        vol.Optional("end_date"): cv.date,
        vol.Optional("active", default=True): cv.boolean,
    }
)


def _error(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


def _failure(key: str) -> HomeAssistantError:
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


@callback
def async_setup_actions(hass: HomeAssistant) -> None:
    """Register the action once, in `async_setup`."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_SET_CAN_BUS_HOLIDAY,
        async_set_can_bus_holiday,
        schema=SERVICE_SCHEMA,
    )


def _coordinator(
    hass: HomeAssistant, device_id: str
) -> BoschBuderusDataUpdateCoordinator:
    """The cloud coordinator whose gateway device `device_id` is."""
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
    raise _error("legacy_bus_holiday_no_target")


async def async_set_can_bus_holiday(call: ServiceCall) -> None:
    """Handle the devices one after the other; the first failure ends it.

    X101: every device is found and checked first (a gateway of the action,
    an iCom gateway on a CAN bus reporting the circuit writable, valid dates),
    so a device that cannot take the holiday stops the action before any
    other device is changed.
    """
    data = call.data
    coordinators = [
        _coordinator(call.hass, device_id) for device_id in target_devices(data)
    ]
    for coordinator in coordinators:
        _check(
            coordinator,
            data["circuit"],
            start=data.get("start_date"),
            end=data.get("end_date"),
            active=data["active"],
        )
    for coordinator in coordinators:
        await async_set_holiday(
            coordinator,
            data["circuit"],
            start=data.get("start_date"),
            end=data.get("end_date"),
            active=data["active"],
        )


def _writable_paths(
    coordinator: BoschBuderusDataUpdateCoordinator, circuit: str
) -> tuple[str, str]:
    """The period and switch of the circuit, refused unless the gateway is
    an iCom gateway on a CAN bus that reports both as writable."""
    context = coordinator.control_context()
    if context.family != FAMILY_ICOM or context.bus != BUS_CAN:
        raise _error("legacy_bus_holiday_not_supported")
    paths = can_holiday.holiday_paths(circuit.strip())
    if paths is None:
        raise _error("legacy_bus_holiday_no_circuit")
    snapshots = coordinator.data or {}
    for path in paths:
        snapshot = snapshots.get(path)
        if snapshot is None:
            raise _error("legacy_bus_holiday_no_circuit")
        if not snapshot.resource.metadata.writable:
            raise _error("legacy_bus_holiday_not_writable")
    return paths


async def async_set_holiday(
    coordinator: BoschBuderusDataUpdateCoordinator,
    circuit: str,
    *,
    start: date | None,
    end: date | None,
    active: bool,
) -> None:
    """Set (or end) the holiday of one heating circuit; see the module notes."""
    period_path, switch_path, text = _check(
        coordinator, circuit, start=start, end=end, active=active
    )
    if text is None:
        refuse_in_hold(coordinator)
        await _async_step(
            coordinator, switch_path, can_holiday.OFF, can_holiday.shows_switched(False)
        )
        return
    refuse_in_hold(coordinator)
    # Step 1: the period. A failure here ends the action; nothing else is sent.
    await _async_step(coordinator, period_path, text, can_holiday.shows_period(text))
    # Step 2, only after the period is confirmed: switch the holiday on.
    try:
        await _async_step(
            coordinator, switch_path, can_holiday.ON, can_holiday.shows_switched(True)
        )
    except HomeAssistantError as err:
        # The period stays as written; it is not taken back.
        raise _failure("legacy_bus_holiday_not_activated") from err


def _check(
    coordinator: BoschBuderusDataUpdateCoordinator,
    circuit: str,
    *,
    start: date | None,
    end: date | None,
    active: bool,
) -> tuple[str, str, str | None]:
    """The checks before anything is sent: the period and switch paths and
    the period text (None to end the holiday); refused otherwise."""
    refuse_without_cloud(coordinator)
    if (down := cloud_down_error(coordinator)) is not None:
        raise down
    period_path, switch_path = _writable_paths(coordinator, circuit)
    if not active:
        return period_path, switch_path, None
    if start is None or end is None:
        raise _error("legacy_bus_holiday_dates_required")
    text = can_holiday.period_text(start, end)
    if text is None:
        raise _error("legacy_bus_holiday_invalid_dates")
    return period_path, switch_path, text


async def _async_step(
    coordinator: BoschBuderusDataUpdateCoordinator,
    path: str,
    value: str,
    shows: Callable[[Resource], bool],
) -> None:
    """One write: read fresh, send once, read back; the error translated."""
    gateway_id = coordinator.gateway.gateway_id
    client = coordinator.client

    async def preflight() -> Resource:
        reading = await client.get_resource(gateway_id, path)
        if reading.path != path or not reading.metadata.writable:
            raise ContractRejected("legacy_bus_holiday_not_writable")
        return reading

    async def send(_reading: Resource) -> None:
        try:
            await client.put_resource_value(gateway_id, path, value)
        except ProtocolError:
            # Accepted, but the answer could not be read: reading decides.
            return

    async def confirm(_reading: Resource) -> tuple[Resource, ...] | None:
        reading = await client.get_resource(gateway_id, path)
        if reading.path != path or not shows(reading):
            return None
        return (reading,)

    async def operation() -> tuple[Resource, ...]:
        writer = RrcStructWrite(
            sleep=coordinator._switch_program_service.sleep,
            delays=coordinator.write_read_back_delays(),
        )
        try:
            current = await preflight()
            if shows(current):
                # The gateway holds the value already: nothing is sent.
                return (current,)

            async def checked() -> Resource:
                return current

            return await writer.async_write(
                preflight=checked,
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


def _translated(err: PointTError) -> HomeAssistantError:
    """The message of a failed step."""
    if isinstance(err, ContractRejected):
        return _error(err.reason)
    if isinstance(err, WriteRefused):
        return refused_error(err)
    if isinstance(err, WriteNotConfirmed):
        return _failure("write_not_confirmed")
    if isinstance(err, WriteBusy):
        return _failure("write_busy")
    if isinstance(err, WriteValidationError):
        return _error("legacy_bus_holiday_not_writable")
    if isinstance(err, AuthenticationError):
        return _failure("write_authentication_failed")
    if isinstance(err, RateLimited):
        return _failure("write_rate_limited")
    return _failure("write_failed")
