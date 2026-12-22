"""R-16: the name of a room (zone) of an RRC room controller, changed like
in the app.

The controller keeps the name Base64 coded (``/zones/znN/name``). A text
entity per room shows it decoded and changes it where the controller reports
the name as writable: a configuration entity, disabled by default. A name is
trimmed and must be 1 to 32 bytes of printable UTF-8 text (refused
otherwise, never cut); it is read again right before the one request, sent
once as Base64 and read back; the read-back is compared decoded. Room names
are personal data: they never go into logs or diagnostics. Rooms are never
created, deleted or paired here.

The name of a radio device (``/devices/deviceN/name``, R-10) is written the
same way (``rrc_device_room``).

Pure apart from the coordinator it is given: no Home Assistant import.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Final

from . import rrc, rrc_events
from .pointt import PointTError, ProtocolError, Resource, refusal_from
from .rrc_contract_base import RRC_ID
from .rrc_contract_device_room import DEVICE_NAME
from .rrc_write import RrcStructWrite
from .write_policies import ContractRejected

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator

NAME_PATH: Final = re.compile(rf"^/zones/zn({RRC_ID})/name$")
# The refusal tokens, also the translation keys of the errors.
INVALID: Final = "rrc_room_name_invalid"
CHANGED: Final = "rrc_room_name_changed"


def is_name_path(path: str) -> bool:
    return NAME_PATH.fullmatch(path) is not None


def _named_path(path: str) -> bool:
    """A room name, or the name of a radio device (R-10, written alike)."""
    return is_name_path(path) or DEVICE_NAME.fullmatch(path) is not None


def writable_name(resource: Resource | None) -> bool:
    """A room or device name that may be changed: a writable, usable text."""
    return (
        resource is not None
        and _named_path(resource.path)
        and resource.metadata.resource_type == "stringValue"
        and resource.metadata.writable
        and rrc.available(resource)
        and resource.has_value
        and not resource.has_values
        and isinstance(resource.value, str)
    )


def shown_name(resource: Resource | None) -> str | None:
    """The decoded name, as the climate and the program dialogs show it."""
    if resource is None or not resource.has_value:
        return None
    return rrc.display_name(resource.value)


def checked_name(entered: object, invalid: str = INVALID) -> str:
    """The name as it is stored: trimmed, 1 to 32 bytes of printable text."""
    try:
        return rrc_events.name_text(entered)
    except ContractRejected as err:
        raise ContractRejected(invalid) from err


async def async_write_name(
    coordinator: BoschBuderusDataUpdateCoordinator,
    shown: Resource,
    entered: object,
    *,
    invalid: str = INVALID,
    changed: str = CHANGED,
) -> None:
    """Write one room or device name once and read it back (compared
    decoded); ``invalid`` and ``changed`` are the refusals."""
    text = checked_name(entered, invalid)
    path = shown.path
    if not writable_name(shown):
        raise ContractRejected(changed)
    client = coordinator.client
    gateway_id = coordinator.gateway.gateway_id

    def shows(reading: Resource) -> bool:
        return reading.path == path and shown_name(reading) == text

    async def preflight() -> Resource:
        reading = await client.get_resource(gateway_id, path)
        if not writable_name(reading) or shown_name(reading) != shown_name(shown):
            # Renamed elsewhere since it was shown, or no longer writable.
            raise ContractRejected(changed)
        return reading

    async def send(_reading: Resource) -> None:
        try:
            await client.put_resource_value(
                gateway_id, path, rrc_events.wire_name(text)
            )
        except ProtocolError:
            # Accepted, but the answer could not be read: reading decides.
            return

    async def confirm(_reading: Resource) -> tuple[Resource, ...] | None:
        reading = await client.get_resource(gateway_id, path)
        return (reading,) if shows(reading) else None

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
                raise refused from err
            raise

    if shown_name(shown) == text:
        return
    await coordinator.async_run_rrc_operation(path, operation, late_check=shows)
