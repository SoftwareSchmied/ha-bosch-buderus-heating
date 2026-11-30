"""Shared parts of the chaos runs over the holidays of an iCom gateway.

``HolidayCloud`` is the fake PointT cloud of the golden iCom plant whose five
holiday slots behave like a chosen gateway (``Behaviour``):

- a KM200 with iCom: its slots have no delete resource (HTTP 403 or 404 when
  discovered), a delete command is refused (HTTP 403) or deletes, a circuit
  list sent to a free slot is answered but not kept, the gateway sets
  circuits by itself once a slot has its dates, and the empty value of a free
  slot clears the dates and the circuits;
- a gateway with a writable delete resource that keeps every circuit list;
- a gateway that offers the fixed-temperature mode but reports no fixed
  temperature, or one that reports it.

Every read and write of a holiday leaf can fail: once (brief) or until the
cloud heals (lasting), with an HTTP status as the real transport turns it
into an error, without an answer in time, or with an answer that could not
be read; a failed write may have been applied. The app can change a slot
meanwhile, also between two requests of a change. Every request is recorded
in order, with its result, so a request sent twice shows. Every value is
synthetic.
"""

from __future__ import annotations

import copy
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Final

from custom_components.bosch_buderus_heating.legacy_holidays import (
    ICOM_EMPTY_PERIODS,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    PointTError,
    RateLimited,
    Resource,
    ResourceError,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import refusal_from
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from tests.helpers.chaos_coordinator import ChaosCloud, failure_error

ROOT: Final = "/system/holidayModes"
SLOTS: Final = (1, 2, 3, 4, 5)
EMPTY_VALUES: Final = tuple(sorted(ICOM_EMPTY_PERIODS))
CIRCUITS: Final = ("hc1", "dhw1")
# The circuits the gateway sets by itself once a slot has its dates.
AUTOMATIC: Final = ("hc1", "dhw1")
HC_MODES: Final = ("OFF", "ECO", "SATURDAY", "AUTO_SAT")
FIX_MODE: Final = "FIX_TEMP"
DHW_MODES: Final = ("OFF", "LOW", "AUTO_SAT")
FIELDS: Final = ("startStop", "assignedTo", "hcMode", "dhwMode", "fixTemperature")
# How a request of a holiday leaf can fail: a status as the transport turns
# it into an error, "timeout" without an answer, "broken" an answer that
# could not be read.
TIMEOUT: Final = "timeout"
UNREADABLE: Final = "broken"
FAILURES: Final[tuple[int | str, ...]] = (
    400,
    403,
    404,
    408,
    409,
    429,
    499,
    500,
    502,
    503,
    TIMEOUT,
    UNREADABLE,
)


def slot_path(number: int, leaf: str | None = None) -> str:
    path = f"{ROOT}/hm{number}"
    return path if leaf is None else f"{path}/{leaf}"


def slot_of(path: str) -> int | None:
    """The number of the slot a holiday leaf belongs to, else None."""
    if not path.startswith(ROOT + "/hm"):
        return None
    number = path[len(ROOT) + 3 :].split("/", 1)[0]
    return int(number) if number.isdecimal() else None


def is_holiday_leaf(path: str) -> bool:
    return slot_of(path) is not None and path.count("/") == 4


def period(start: date, end: date) -> str:
    """The dates of a slot: first and last day."""
    return f"{start.isoformat()}/{end.isoformat()}"


@dataclass(frozen=True, slots=True)
class Behaviour:
    """How the holiday slots of one gateway behave.

    ``delete``: "present" (a writable delete resource), "refused" (none; the
    delete command is refused with HTTP 403) or "accepted" (none; the delete
    command deletes). ``missing``: the status of a missing delete resource
    when it is discovered. ``keeps_free_circuits``: False for a KM200, whose
    free slot answers a circuit list but keeps none. ``fills_circuits``: the
    gateway sets circuits itself once a slot without circuits has dates.
    ``fixed``: "none" (no fixed-temperature mode), "missing" (the mode is
    offered, the temperature is not reported) or "present".
    """

    name: str
    delete: str = "present"
    missing: int = 403
    keeps_free_circuits: bool = True
    fills_circuits: bool = False
    fixed: str = "none"
    marker: str = EMPTY_VALUES[0]

    @property
    def without_delete(self) -> bool:
        return self.delete != "present"


BEHAVIOURS: Final = (
    Behaviour(
        "km200", delete="refused", keeps_free_circuits=False, fills_circuits=True
    ),
    Behaviour(
        "km200_404",
        delete="refused",
        missing=404,
        keeps_free_circuits=False,
        fills_circuits=True,
        marker=EMPTY_VALUES[1],
    ),
    Behaviour(
        "km200_deleting",
        delete="accepted",
        keeps_free_circuits=False,
        fills_circuits=True,
        marker=EMPTY_VALUES[2],
    ),
    Behaviour("delete_resource"),
    Behaviour("delete_resource_fixed", fixed="present"),
    Behaviour("without_fixed_temperature", fixed="missing"),
)


@dataclass(slots=True)
class Failure:
    """One way requests fail: ``times`` requests (None: until healed).

    ``method``: "GET" (single reads of a change), "BULK" (the readings of a
    polling cycle) or "PUT"; ``applied``: a failed write was applied anyway
    (only where the answer leaves it open: no answer, a server error, an
    answer that could not be read)."""

    method: str
    failure: int | str
    times: int | None = 1
    applied: bool = False
    slot: int | None = None

    def matches(self, method: str, path: str) -> bool:
        return (
            self.method == method
            and (self.times is None or self.times > 0)
            and (self.slot is None or slot_of(path) == self.slot)
        )

    def use(self) -> None:
        if self.times is not None:
            self.times -= 1


@dataclass(slots=True)
class Sent:
    """One holiday write the gateway received, and how it ended:
    "ok", "refused" (HTTP 4xx or a rate limit) or "failed" (no clear
    answer)."""

    path: str
    value: Any
    outcome: str = "ok"
    applied: bool = False
    # The failure of the answer (a status, "timeout", "broken"), else None.
    status: int | str | None = None

    @property
    def refused(self) -> bool:
        """Refused with HTTP 4xx (not a rate limit): nothing changed."""
        return self.outcome == "refused" and self.status != 429


@dataclass(slots=True)
class Slot:
    dates: str
    circuits: list[str] = field(default_factory=list)
    hc_mode: str = "ECO"
    dhw_mode: str = "OFF"
    fix_temperature: float = 15.0


class HolidayCloud(ChaosCloud):
    """The golden iCom plant behind the cloud, with simulated holiday slots."""

    def __init__(
        self,
        tree: dict[str, Resource],
        forbidden: set[str],
        behaviour: Behaviour,
        slots: dict[int, Slot] | None = None,
    ) -> None:
        super().__init__(
            {path: item for path, item in tree.items() if not is_holiday_leaf(path)},
            forbidden={path for path in forbidden if not is_holiday_leaf(path)},
            missing_as_500=False,
        )
        self.behaviour = behaviour
        self.slots: dict[int, Slot] = {
            number: Slot(behaviour.marker) for number in SLOTS
        }
        self.slots.update(copy.deepcopy(slots or {}))
        self.failures: list[Failure] = []
        self.sent: list[Sent] = []
        # Single holiday reads that failed (each one counts).
        self.failed_reads = 0
        # Called before every single read of a holiday leaf (the app changes
        # a slot between two requests of a change).
        self.before_read: Callable[[str], None] | None = None

    # -------------------------------------------------------------- state
    def heal(self) -> None:
        super().heal()
        self.failures.clear()
        self.before_read = None

    def taken(self) -> dict[int, Slot]:
        """The slots with dates (also an ended holiday)."""
        return {
            number: slot
            for number, slot in self.slots.items()
            if slot.dates not in ICOM_EMPTY_PERIODS
        }

    # ---------------------------------------------------------- resources
    def resource(self, path: str) -> Resource | int:
        """The answer of a holiday leaf: a resource or an HTTP status."""
        number = slot_of(path)
        leaf = path.rsplit("/", 1)[-1]
        if number is None or number not in self.slots:
            return 404
        slot = self.slots[number]
        behaviour = self.behaviour
        data: dict[str, Any]
        if leaf == "startStop":
            data = {"type": "stringValue", "value": slot.dates}
        elif leaf == "assignedTo":
            data = {
                "type": "arrayData",
                "values": list(slot.circuits),
                "allowedValues": list(CIRCUITS),
            }
        elif leaf == "hcMode":
            modes = [*HC_MODES, FIX_MODE] if behaviour.fixed != "none" else HC_MODES
            data = {
                "type": "stringValue",
                "value": slot.hc_mode,
                "allowedValues": list(modes),
            }
        elif leaf == "dhwMode":
            data = {
                "type": "stringValue",
                "value": slot.dhw_mode,
                "allowedValues": list(DHW_MODES),
            }
        elif leaf == "fixTemperature":
            if behaviour.fixed != "present":
                return 404
            data = {
                "type": "floatValue",
                "value": slot.fix_temperature,
                "unitOfMeasure": "C",
                "minValue": 5.0,
                "maxValue": 30.0,
                "stepSize": 0.5,
            }
        elif leaf == "delete":
            if behaviour.without_delete:
                return behaviour.missing
            data = {
                "type": "stringValue",
                "value": "FALSE",
                "allowedValues": ["TRUE", "FALSE"],
            }
        else:
            return 404
        return parse_resource({"id": path, "writeable": 1, **data})

    def _failure(self, method: str, path: str) -> Failure | None:
        for failure in self.failures:
            if failure.matches(method, path):
                failure.use()
                return failure
        return None

    # --------------------------------------------------------------- reads
    async def get_resources_bulk(self, gateway_id, paths, **kwargs):
        paths = tuple(paths)
        others = [path for path in paths if not is_holiday_leaf(path)]
        answered: dict[str, BatchItemResult] = {}
        if others:
            for item in await super().get_resources_bulk(gateway_id, others, **kwargs):
                answered[item.path] = item
        else:
            self._note("BULK", ",".join(paths))
            await self._answer()
            if self.read_failure is not None:
                raise failure_error(self.read_failure)
        for path in paths:
            if path in answered:
                continue
            failure = self._failure("BULK", path)
            item = self.resource(path) if failure is None else failure.failure
            if isinstance(item, Resource):
                answered[path] = BatchItemResult(gateway_id, path, 200, item)
            elif isinstance(item, int):
                answered[path] = BatchItemResult(
                    gateway_id,
                    path,
                    item,
                    error=ResourceError(path, item),
                    server_status=200,
                    gateway_status=item,
                )
            else:
                answered[path] = BatchItemResult(
                    gateway_id, path, None, error=failure_error(item, path)
                )
        return tuple(answered[path] for path in paths)

    async def get_resource(self, gateway_id, path, **kwargs):
        if not is_holiday_leaf(path):
            return await super().get_resource(gateway_id, path, **kwargs)
        self._note("GET", path)
        await self._answer()
        if self.before_read is not None:
            self.before_read(path)
        failure = self._failure("GET", path)
        answer = self.read_failure if failure is None else failure.failure
        item = self.resource(path) if answer is None else answer
        if not isinstance(item, Resource):
            self.failed_reads += 1
            raise failure_error(item, path)
        return item

    # -------------------------------------------------------------- writes
    async def put_resource_value(self, gateway_id, path, value, **kwargs):
        if not is_holiday_leaf(path):
            return await super().put_resource_value(gateway_id, path, value, **kwargs)
        await self._answer()
        self._receive(path, value, lambda: self._apply(path, value))
        return None

    async def assign(self, number: int, circuits: Sequence[str]) -> None:
        await self._answer()
        self._receive(
            slot_path(number, "assignedTo"),
            list(circuits),
            lambda: self._assign(number, circuits),
        )

    def _receive(self, path: str, value: Any, apply: Callable[[], None]) -> None:
        """One write: refuse it, fail it (applied or not) or apply it."""
        self._note("PUT", path)
        self.writes.append(("PUT", path, value))
        sent = Sent(path, value)
        self.sent.append(sent)
        failure = self._failure("PUT", path)
        if failure is None and self.write_failure is not None:
            failure = Failure("PUT", self.write_failure, applied=self.write_applied)
        error = failure_error(failure.failure, path) if failure is not None else None
        if failure is not None:
            sent.status = failure.failure
        if error is not None and (
            refusal_from(error) is not None or isinstance(error, RateLimited)
        ):
            sent.outcome = "refused"
            raise error
        if error is None or (failure is not None and failure.applied):
            try:
                apply()
            except PointTError as refused:
                sent.outcome = "refused"
                sent.status = getattr(refused, "status", None)
                raise
            sent.applied = True
        if error is not None:
            sent.outcome = "failed"
            raise error

    def _apply(self, path: str, value: Any) -> None:
        number = slot_of(path)
        assert number is not None
        slot = self.slots[number]
        leaf = path.rsplit("/", 1)[-1]
        if leaf == "delete":
            if self.behaviour.delete == "refused":
                raise failure_error(403, path)
            if value == "TRUE":
                slot.dates = self.behaviour.marker
                slot.circuits = []
        elif leaf == "startStop":
            if value in ICOM_EMPTY_PERIODS:
                slot.circuits = []
            elif self.behaviour.fills_circuits and not slot.circuits:
                slot.circuits = list(AUTOMATIC)
            slot.dates = str(value)
        elif leaf == "hcMode":
            slot.hc_mode = str(value)
        elif leaf == "dhwMode":
            slot.dhw_mode = str(value)
        elif leaf == "fixTemperature" and self.behaviour.fixed == "present":
            slot.fix_temperature = float(value)
        else:
            raise failure_error(404, path)

    def _assign(self, number: int, circuits: Sequence[str]) -> None:
        slot = self.slots[number]
        if not self.behaviour.keeps_free_circuits and slot.dates in ICOM_EMPTY_PERIODS:
            return  # answered with HTTP 204, nothing kept
        slot.circuits = list(circuits)


class _Assignments:
    """What ``PointTClient.put_icom_holiday_assignments`` needs of a client:
    the real method checks its arguments, the fake cloud gets the request."""

    def __init__(self, client: Any, cloud: HolidayCloud) -> None:
        self._client = client
        self._cloud = cloud

    def _encode_gateway(self, gateway_id: str) -> str:
        encoded: str = self._client._encode_gateway(gateway_id)
        return encoded

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        slot = slot_of(kwargs["resource_path"])
        assert method == "PUT" and slot is not None
        await self._cloud.assign(slot, kwargs["json_body"]["values"])
        return None, 204


@contextmanager
def holiday_patches(cloud: HolidayCloud) -> Iterator[None]:
    """Route the circuit lists of the real client to ``cloud``."""
    from unittest.mock import patch

    from custom_components.bosch_buderus_heating.pointt import PointTClient

    original = PointTClient.put_icom_holiday_assignments

    async def assignments(self: Any, gateway_id: str, slot: int, circuits: Any) -> None:
        await original(_Assignments(self, cloud), gateway_id, slot, circuits)  # type: ignore[arg-type]

    with patch.object(PointTClient, "put_icom_holiday_assignments", assignments):
        yield


def calendar_days(cloud: HolidayCloud) -> set[tuple[date, date]]:
    """The holidays of the gateway as Home Assistant's calendar shows them:
    whole days with an exclusive end (the day after the last day)."""
    found = set()
    for slot in cloud.taken().values():
        start, end = (date.fromisoformat(part) for part in slot.dates.split("/"))
        found.add((start, end + timedelta(days=1)))
    return found
