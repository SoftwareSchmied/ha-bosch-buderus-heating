"""R-11, L-18: installer settings of a room controller changed only through a
confirmed step of the options dialog, never by an entity or an automation.

- Heating system type (R-11, ``/heatingCircuits/hc1/type``): "radiator",
  "floor" or "convector", only for the first heating circuit and only while
  its current value is one of them; the values the controller lists among
  them, or all three without a list. A change resets the heating curve on
  the controller: the dialog shows the current curve values first, and
  after the confirmed change every curve value is read again.
- EMS interface (L-18, ``/system/interfaces/ems/enabled``): "true" or
  "false", in both directions, only from controller firmware 1.7.1 on. Off
  means the controller no longer passes demands to the heat generator over
  EMS: the heating may stop.

Both are offered only where the controller reports the path as writable and
neither unused nor unavailable. The value is read again right before the one
request and must still be the one the dialog showed; it is sent once, read
back with the schedule of the controller and never repeated. Expected,
untested on a real controller.

Pure apart from the coordinator it is given: no Home Assistant import.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from . import rrc
from .pointt import PointTError, ProtocolError, RateLimited, Resource, refusal_from
from .rrc_contract_circuit import LOWER_LIMITS, UPPER_LIMITS
from .rrc_write import RrcStructWrite
from .write_policies import ContractRejected

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator

HEATING_TYPE: Final = "heating_type"
EMS_INTERFACE: Final = "ems_interface"
HEATING_TYPE_PATH: Final = "/heatingCircuits/hc1/type"
HEATING_TYPES: Final = ("radiator", "floor", "convector")
EMS_PATH: Final = "/system/interfaces/ems/enabled"
EMS_VALUES: Final = ("true", "false")
FIRMWARE_PATH: Final = "/gateway/versionFirmware"
# The app writes the EMS interface only from this controller firmware on.
EMS_MIN_FIRMWARE: Final = (1, 7, 1)
# The heating curve values read again after a change of the heating type.
CURVE_LEAVES: Final = (*LOWER_LIMITS, *UPPER_LIMITS, "roomInfluence")
# The refusal tokens, also the dialog errors.
CHANGED: Final = "rrc_installer_changed"
INVALID: Final = "rrc_installer_value_invalid"
_FIRMWARE: Final = re.compile(r"([0-9]{1,3})\.([0-9]{1,3})(?:\.([0-9]{1,3}))?")


@dataclass(frozen=True, slots=True)
class InstallerSetting:
    """One installer setting as the dialog shows it."""

    key: str
    path: str
    current: str
    options: tuple[str, ...]


def firmware_version(value: object) -> tuple[int, int, int] | None:
    """``01.07.01`` (or ``1.7``, ``v5.3.0``) as a tuple; None otherwise."""
    if not isinstance(value, str):
        return None
    match = _FIRMWARE.match(value.strip().lstrip("vV"))
    if match is None:
        return None
    major, minor, patch = match.groups()
    return int(major), int(minor), int(patch or 0)


def _options(resource: Resource, known: tuple[str, ...]) -> tuple[str, ...] | None:
    """The known values the setting may take now, or None when it is not
    offered: a writable, usable text whose current value is a known one."""
    metadata = resource.metadata
    if (
        metadata.resource_type != "stringValue"
        or not metadata.writable
        or not rrc.available(resource)
        or not resource.has_value
        or resource.has_values
        or resource.value not in known
    ):
        return None
    listed = [value for value in metadata.allowed_values if isinstance(value, str)]
    options = tuple(value for value in known if not listed or value in listed)
    return options if len(options) >= 2 and resource.value in options else None


def heating_type(resource: Resource | None) -> InstallerSetting | None:
    """R-11: the heating system type of the first circuit, if offered."""
    if resource is None or resource.path != HEATING_TYPE_PATH:
        return None
    options = _options(resource, HEATING_TYPES)
    if options is None:
        return None
    return InstallerSetting(HEATING_TYPE, resource.path, str(resource.value), options)


def ems_interface(
    resource: Resource | None, firmware: Resource | None
) -> InstallerSetting | None:
    """L-18: the EMS interface, if offered (firmware 1.7.1 or later)."""
    if resource is None or resource.path != EMS_PATH:
        return None
    version = firmware_version(firmware.value) if firmware is not None else None
    if version is None or version < EMS_MIN_FIRMWARE:
        return None
    options = _options(resource, EMS_VALUES)
    if options is None:
        return None
    return InstallerSetting(EMS_INTERFACE, resource.path, str(resource.value), options)


def settings(resources: Mapping[str, Resource]) -> tuple[InstallerSetting, ...]:
    """The installer settings the dialog offers for these readings."""
    found = (
        heating_type(resources.get(HEATING_TYPE_PATH)),
        ems_interface(resources.get(EMS_PATH), resources.get(FIRMWARE_PATH)),
    )
    return tuple(item for item in found if item is not None)


def curve_paths(resources: Mapping[str, Resource]) -> tuple[str, ...]:
    """The heating curve values of the first circuit the controller reports."""
    return tuple(
        path
        for leaf in CURVE_LEAVES
        if (path := f"/heatingCircuits/hc1/{leaf}") in resources
    )


def _fresh(
    setting: InstallerSetting, reading: Resource, firmware: Resource | None
) -> InstallerSetting | None:
    if setting.key == HEATING_TYPE:
        return heating_type(reading)
    return ems_interface(reading, firmware)


async def async_write_setting(
    coordinator: BoschBuderusDataUpdateCoordinator,
    setting: InstallerSetting,
    value: str,
) -> None:
    """Write one installer setting once and read it back; after a heating
    type change read every heating curve value again."""
    if value not in setting.options or value == setting.current:
        raise ContractRejected(INVALID)
    path = setting.path
    client = coordinator.client
    gateway_id = coordinator.gateway.gateway_id
    firmware = coordinator.resources.get(FIRMWARE_PATH)
    curves = curve_paths(coordinator.resources) if setting.key == HEATING_TYPE else ()

    async def preflight() -> Resource:
        reading = await client.get_resource(gateway_id, path)
        fresh = _fresh(setting, reading, firmware)
        if (
            fresh is None
            or fresh.current != setting.current
            or value not in fresh.options
        ):
            # Changed since the dialog showed it, or no longer offered.
            raise ContractRejected(CHANGED)
        return reading

    async def send(_reading: Resource) -> None:
        try:
            await client.put_resource_value(gateway_id, path, value)
        except ProtocolError:
            # Accepted, but the answer could not be read: reading decides.
            return

    async def confirm(_reading: Resource) -> tuple[Resource, ...] | None:
        reading = await client.get_resource(gateway_id, path)
        if reading.path != path or reading.value != value:
            return None
        confirmed = [reading]
        for curve in curves:
            # R-11: the controller resets the curve with the heating type.
            try:
                confirmed.append(await client.get_resource(gateway_id, curve))
            except RateLimited:
                break
            except PointTError:
                continue
        return tuple(confirmed)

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
                # Refused: nothing changed and nothing is read back.
                raise refused from err
            raise

    await coordinator.async_run_rrc_operation(
        path,
        operation,
        late_check=lambda reading: reading.path == path and reading.value == value,
    )
