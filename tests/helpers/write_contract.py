"""One fake gateway for the failure paths of a change (the write contract).

A change is read fresh, sent exactly once and confirmed by reading it back. A
refusal (HTTP 4xx except 401, 408, 429 and 499) changed nothing: nothing is
read back and nothing is sent again. No answer in time (a timeout, 408, 499)
and a server error leave the outcome open: only the read-back decides. A rate
limit stays a rate limit.

``ContractGateway`` answers the PointT client methods behind the real
coordinator, the real write service and ``RrcStructWrite``; nothing of the
write flow itself is replaced. A test chooses:

- for one write request (PUT, POST or DELETE, optionally of one path):
  ``fail_next_write(status_or_TIMEOUT, applied=...)``. The error is built by
  the status table of the real transport, so it is exactly the one the client
  raises; ``applied`` says whether the gateway took the change anyway (only
  meaningful where the outcome is open). ``UNREADABLE`` is an answer that
  arrived but could not be read (a protocol error of the client);
- how the reads of the written path answer after the write:
  ``read_back(CONFIRMED)`` (the new value), ``read_back(DEVIATING,
  value=...)`` (another value, the one from before by default),
  ``read_back(MISSING, error=...)`` (every read fails, a timeout by default)
  or ``read_back(LATE, after=n)`` (the new value from the n-th read on).
  Without a choice the reads show what the gateway holds.

It counts every write request (``sent``, ``write_count``), every read
(``reads``) and the reads after the first write (``read_backs``), and records
the waits of the read-back schedule (``sleeps``). ``contract_coordinator``
builds the real coordinator on it, ``struct_writer`` a real
``RrcStructWrite``. Every value is synthetic.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Final, Literal
from unittest.mock import AsyncMock

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.icom_profile import (
    ICOM_READ_BACK_DELAYS,
    is_icom_device_type,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    InvalidPayload,
    PointTError,
    RequestTimeout,
    Resource,
    ResourceNotFound,
)
from custom_components.bosch_buderus_heating.pointt.transport import PointTTransport
from custom_components.bosch_buderus_heating.rrc_write import RrcStructWrite
from custom_components.bosch_buderus_heating.write_policies import (
    RRC_READ_BACK_DELAYS,
)
from custom_components.bosch_buderus_heating.writes import WriteService
from tests.ha_test_helpers import MockConfigEntry

GATEWAY_ID: Final = "synthetic-gateway"
TIMEOUT: Final = "timeout"
# An answer that arrived but could not be read: the outcome is open.
UNREADABLE: Final = "unreadable"
type Failure = int | Literal["timeout", "unreadable"]

# Refused by the gateway: nothing changed, no read-back, no second request.
REFUSED_STATUSES: Final[tuple[int, ...]] = (400, 403, 404, 409, 412, 423)
# No answer in time on the cloud side: the read-back decides.
NO_ANSWER_STATUSES: Final[tuple[int, ...]] = (408, 499)
RATE_LIMIT_STATUS: Final = 429
SERVER_ERROR_STATUSES: Final[tuple[int, ...]] = (500, 503)
# Every failure the contract distinguishes, for a parametrised test.
ALL_FAILURES: Final[tuple[Failure, ...]] = (
    *REFUSED_STATUSES,
    *NO_ANSWER_STATUSES,
    RATE_LIMIT_STATUS,
    *SERVER_ERROR_STATUSES,
    TIMEOUT,
)

type ReadBackMode = Literal["shown", "confirmed", "deviating", "missing", "late"]
SHOWN: Final = "shown"
CONFIRMED: Final = "confirmed"
DEVIATING: Final = "deviating"
MISSING: Final = "missing"
LATE: Final = "late"

_BEFORE: Final = object()


def write_error(
    failure: Failure, path: str = "/", *, retry_after: str | None = "30"
) -> PointTError:
    """The error the real client raises for a request answered this way.

    A status goes through the transport's own status table (HTTP_STATUS_ERRORS,
    then 5xx and the rest); ``TIMEOUT`` is a request without an answer.
    """
    if failure == TIMEOUT:
        return RequestTimeout("PointT request timed out")
    if failure == UNREADABLE:
        return InvalidPayload("PointT answer could not be read")
    if not isinstance(failure, int) or not 400 <= failure < 600:
        raise ValueError(f"Not an error status: {failure!r}")
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    try:
        PointTTransport._raise_http_error(failure, headers, path)
    except PointTError as err:
        return err
    raise AssertionError("The status table raised nothing")  # pragma: no cover


def reads_back_after(failure: Failure) -> bool:
    """Whether the contract resolves a failed write by reading it back.

    True for a timeout, 408, 499, a server error and an unreadable answer; a
    refusal and a rate limit read nothing.
    """
    if failure in (TIMEOUT, UNREADABLE):
        return True
    return failure in NO_ANSWER_STATUSES or failure >= 500


@dataclass(frozen=True, slots=True)
class SentWrite:
    """One write request as the gateway received it."""

    method: str
    path: str
    value: Any


@dataclass(slots=True)
class _PlannedFailure:
    failure: Failure
    applied: bool
    method: str | None
    path: str | None
    retry_after: str | None


@dataclass(slots=True)
class _Written:
    before: Resource | None
    value: Any
    reads: int = 0


def applied_value(resource: Resource, value: Any) -> Resource:
    """A resource holding a written value: a list as its values, else its value."""
    if isinstance(value, list | tuple):
        return replace(resource, values=tuple(value), has_values=True)
    return replace(resource, value=value, has_value=True)


class ContractGateway:
    """The gateway behind the client: its state, the failures, the counts."""

    def __init__(self, *resources: Resource, gateway_id: str = GATEWAY_ID) -> None:
        self.gateway_id = gateway_id
        self.state: dict[str, Resource] = {item.path: item for item in resources}
        self.sent: list[SentWrite] = []
        self.reads: list[str] = []
        self.read_backs: list[str] = []
        self.sleeps: list[float] = []
        # How a write changes the state; POST and DELETE change nothing
        # unless a test sets its own rule.
        self.apply: Callable[[str, str, Any], None] = self._apply_put
        self._planned: list[_PlannedFailure] = []
        self._written: dict[str, _Written] = {}
        self._mode: ReadBackMode = SHOWN
        self._deviating: Any = _BEFORE
        self._read_error: PointTError | None = None
        self._late_after = 2
        self.client = AsyncMock()
        self.client.get_resources_bulk.side_effect = self._bulk
        self.client.get_resource.side_effect = self._single
        for name, method in (
            ("put_resource_value", "PUT"),
            ("put_resource_json", "PUT"),
            ("put_resource_raw_json", "PUT"),
            ("put_resource_object", "PUT"),
            ("post_resource", "POST"),
        ):
            getattr(self.client, name).side_effect = self._writer(method)
        self.client.delete_resource.side_effect = self._delete

    # ------------------------------------------------------------- choices
    def fail_next_write(
        self,
        failure: Failure,
        *,
        applied: bool = False,
        method: str | None = None,
        path: str | None = None,
        retry_after: str | None = "30",
    ) -> None:
        """The next write request (of this method and path) fails once.

        ``applied``: the gateway took the change although the request
        failed (an answer lost on the way back).
        """
        self._planned.append(
            _PlannedFailure(failure, applied, method, path, retry_after)
        )

    def read_back(
        self,
        mode: ReadBackMode,
        *,
        value: Any = _BEFORE,
        error: PointTError | None = None,
        after: int = 2,
    ) -> None:
        """How the reads of a written path answer after the write."""
        if mode not in (SHOWN, CONFIRMED, DEVIATING, MISSING, LATE):
            raise ValueError(f"Unknown read-back mode: {mode!r}")
        if after < 1:
            raise ValueError("A late confirmation needs at least one read")
        self._mode = mode
        self._deviating = value
        self._read_error = error
        self._late_after = after

    # ------------------------------------------------------------- results
    def write_count(self, method: str | None = None, path: str | None = None) -> int:
        """Write requests received, of one method and path if given."""
        return sum(
            1
            for item in self.sent
            if method in (None, item.method) and path in (None, item.path)
        )

    def read_back_count(self, path: str | None = None) -> int:
        """Reads after the first write request (of one path if given)."""
        return sum(1 for item in self.read_backs if path in (None, item))

    async def sleep(self, delay: float) -> None:
        """The read-back waits, recorded instead of waited."""
        self.sleeps.append(delay)

    # --------------------------------------------------------------- reads
    def _shown(self, path: str) -> Resource:
        written = self._written.get(path)
        current = self.state.get(path)
        if written is None:
            if current is None:
                raise ResourceNotFound(path, 404)
            return current
        written.reads += 1
        base = current or written.before
        if base is None:
            raise ResourceNotFound(path, 404)
        if self._mode == MISSING:
            raise self._read_error or RequestTimeout("PointT request timed out")
        if self._mode == CONFIRMED or (
            self._mode == LATE and written.reads >= self._late_after
        ):
            return applied_value(base, written.value)
        if self._mode == DEVIATING and self._deviating is not _BEFORE:
            return applied_value(base, self._deviating)
        if self._mode in (DEVIATING, LATE):
            return written.before or base
        return base

    def _note_read(self, path: str) -> None:
        self.reads.append(path)
        if self.sent:
            self.read_backs.append(path)

    async def _bulk(self, gateway_id: str, paths, **_kwargs: Any):
        results = []
        for path in paths:
            self._note_read(path)
            try:
                resource = self._shown(path)
            except PointTError as err:
                status = getattr(err, "status", None)
                results.append(BatchItemResult(gateway_id, path, status, error=err))
            else:
                results.append(
                    BatchItemResult(gateway_id, path, 200, resource=resource)
                )
        return tuple(results)

    async def _single(self, gateway_id: str, path: str, **_kwargs: Any) -> Resource:
        self._note_read(path)
        return self._shown(path)

    # -------------------------------------------------------------- writes
    def _apply_put(self, method: str, path: str, value: Any) -> None:
        if method == "PUT" and (current := self.state.get(path)) is not None:
            self.state[path] = applied_value(current, value)

    def _planned_for(self, method: str, path: str) -> _PlannedFailure | None:
        for index, planned in enumerate(self._planned):
            if planned.method in (None, method) and planned.path in (None, path):
                return self._planned.pop(index)
        return None

    async def _send(self, method: str, path: str, value: Any) -> None:
        self.sent.append(SentWrite(method, path, value))
        planned = self._planned_for(method, path)
        if (written := self._written.get(path)) is None:
            self._written[path] = _Written(self.state.get(path), value)
        else:
            written.value = value
        if planned is None or planned.applied:
            # A failure that was not applied leaves the state as it was.
            self.apply(method, path, value)
        if planned is not None:
            raise write_error(planned.failure, path, retry_after=planned.retry_after)

    def _writer(self, method: str):
        async def write(gateway_id: str, path: str, value: Any, **_kwargs: Any):
            await self._send(method, path, value)

        return write

    async def _delete(self, gateway_id: str, path: str, **_kwargs: Any) -> None:
        await self._send("DELETE", path, None)


def contract_coordinator(
    hass,
    gateway: ContractGateway,
    *polled: Resource,
    device_type: str | None = None,
    room_controller_checked: bool = True,
) -> BoschBuderusDataUpdateCoordinator:
    """The real coordinator on ``gateway``, polled once with ``polled`` (all
    of the gateway's state by default).

    The read-back schedules are the real ones of the gateway type (iCom with
    ``device_type="icom"``, a room controller with ``"rrc2"``); their waits
    go to ``gateway.sleeps`` instead of passing. As after a finished
    discovery, the room controller check is complete unless a test says not.
    """
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass,
        gateway.client,
        Gateway(gateway.gateway_id, device_type=device_type),
        entry,
    )
    coordinator._write_service = WriteService(
        gateway.client,
        sleep=gateway.sleep,
        read_back_schedule=(
            ICOM_READ_BACK_DELAYS if is_icom_device_type(device_type) else None
        ),
    )
    coordinator.rrc_struct_writes._sleep = gateway.sleep
    coordinator._switch_program_service.sleep = gateway.sleep
    readings = polled or tuple(gateway.state.values())
    now = datetime.now(UTC)
    coordinator.resources = {item.path: item for item in readings}
    coordinator.data = {
        item.path: ResourceSnapshot(item, True, now) for item in readings
    }
    coordinator.room_controller_checked = room_controller_checked
    coordinator.last_update_success = True
    coordinator.update_interval = None
    return coordinator


def struct_writer(
    gateway: ContractGateway, delays: tuple[float, ...] = RRC_READ_BACK_DELAYS
) -> RrcStructWrite:
    """A real ``RrcStructWrite`` whose waits go to ``gateway.sleeps``."""
    return RrcStructWrite(sleep=gateway.sleep, delays=delays)
