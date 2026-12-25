"""One value written once and read back (R-04 date, R-32 sign-off, L-19
zone of a radio device).

The plain write of a text a dedicated entity owns, outside the generic
controls (whose texts must be advertised options): the value is read again
first and must still be the one shown, then exactly one request is sent
and the value is read back with the usual patience; nothing is ever
repeated. Optionally a refusal with HTTP 409 counts as sent (the cloud
answers so for a change it applies later), and further readings are read
again after the confirmed write. Errors leave as translated Home Assistant
errors without values.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from .const import DOMAIN
from .control import cloud_down_error, refuse_in_hold, refused_error
from .pointt import (
    AuthenticationError,
    PointTError,
    ProtocolError,
    RateLimited,
    Resource,
    WriteNotConfirmed,
    WriteValidationError,
)
from .pointt.exceptions import UnexpectedHttpStatus, refusal_from
from .pointt.models import JsonScalar
from .resource_client import ResourceClient
from .rrc_write import RrcStructWrite, RrcWritePending
from .write_policies import ContractRejected
from .writes import WriteBusy

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator

# The refusal when the value changed on the gateway before the write.
CHANGED_KEY = "write_validation_failed"


async def async_write_single_value(
    coordinator: BoschBuderusDataUpdateCoordinator,
    expected: Resource,
    wire: JsonScalar,
    shows: Callable[[Resource], bool],
    *,
    accept_conflict: bool = False,
    follow_up: Sequence[str] = (),
    changed_allowed: bool = False,
) -> None:
    """Write ``wire`` over the value ``expected`` was read as.

    ``shows`` tells whether a reading confirms the write; ``follow_up``:
    the paths read again after it (a failed one keeps its reading);
    ``changed_allowed``: a value that changed since ``expected`` was read is
    written all the same (N-04: the gateway reset it)."""
    refuse_in_hold(coordinator)
    if (down := cloud_down_error(coordinator)) is not None:
        raise down
    client: ResourceClient = coordinator.client
    gateway_id = coordinator.gateway.gateway_id
    path = expected.path

    async def preflight() -> Resource:
        current = await client.get_resource(gateway_id, path)
        if (
            current.path != path
            or not current.metadata.writable
            or (not changed_allowed and current.value != expected.value)
        ):
            raise ContractRejected(CHANGED_KEY)
        return current

    async def send(_current: Resource) -> None:
        try:
            await client.put_resource_value(gateway_id, path, wire)
        except ProtocolError:
            return  # accepted, the answer unreadable: reading decides
        except UnexpectedHttpStatus as err:
            if accept_conflict and err.status == 409:
                return  # taken, applied later: reading decides
            raise

    async def confirm(_current: Resource) -> tuple[Resource, ...] | None:
        reading = await client.get_resource(gateway_id, path)
        if not shows(reading):
            return None
        others: list[Resource] = []
        for other in follow_up:
            try:
                others.append(await client.get_resource(gateway_id, other))
            except PointTError:
                continue
        return (reading, *others)

    async def operation() -> tuple[Resource, ...]:
        writer = RrcStructWrite(
            # The waits of the coordinator (as for the program names).
            sleep=coordinator._switch_program_service.sleep,
            delays=coordinator.write_read_back_delays(),
        )
        return await writer.async_write(
            preflight=preflight,
            send=send,
            confirm=confirm,
            on_sent=lambda: coordinator.note_rrc_write_sent(path),
        )

    try:
        await coordinator.async_run_rrc_operation(path, operation, late_check=shows)
    except (ContractRejected, RrcWritePending) as err:
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key=err.translation_key
        ) from err
    except WriteValidationError as err:
        if (down := cloud_down_error(coordinator)) is not None:
            raise down from err
        raise ServiceValidationError(
            translation_domain=DOMAIN, translation_key=CHANGED_KEY
        ) from err
    except WriteNotConfirmed as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="write_not_confirmed"
        ) from err
    except WriteBusy as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="write_busy"
        ) from err
    except AuthenticationError as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="write_authentication_failed"
        ) from err
    except RateLimited as err:
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="write_rate_limited"
        ) from err
    except PointTError as err:
        if (refused := refusal_from(err)) is not None:
            raise refused_error(refused) from err
        raise HomeAssistantError(
            translation_domain=DOMAIN, translation_key="write_failed"
        ) from err
