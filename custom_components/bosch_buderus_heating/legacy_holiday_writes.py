"""Confirmed ICOM transactions; every changed leaf is sent at most once.

X57.2: the last transaction leaves a trace for the diagnostics
(``last_write``): its operation, the names of the fields it planned, sent and
saw confirmed, its stage, how its requests and read-backs ended and its
result; never a date, a circuit, a value or an ID.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import date
from functools import partial

from .holiday_writes import (
    DEFAULT_HOLIDAY_READ_BACK_ATTEMPTS,
    DEFAULT_HOLIDAY_READ_BACK_DELAY,
    HolidayChangedError,
    HolidayCircuitsNotConfirmed,
    HolidayDeleteFreeSlotUnread,
    HolidayDeleteNeedsFreeSlot,
    HolidayFirstDayError,
    HolidayWriteNotConfirmed,
    validate_holiday_values,
)
from .holidays import HolidayWriteValues, icom_write_configuration, icom_write_values
from .legacy_holidays import (
    HMI800_WRITABLE_FIELDS,
    ICOM_EMPTY_PERIODS,
    ICOM_FIELDS,
    ICOM_SHARED_DHW_MODES_PATH,
    SYSTEM_INFO_PATH,
    icom_components,
    icom_dates,
    icom_empty,
    icom_free,
    icom_slots,
    is_icom_slot,
)
from .pointt import (
    AuthenticationError,
    PointTClient,
    PointTError,
    RateLimited,
    RequestTimeout,
    Resource,
    ResourceNotFound,
    ServiceUnavailable,
    WriteRefused,
    WriteValidationError,
    refusal_from,
)
from .pointt.models import JsonValue
from .write_window import ensure_send_window

# X57.2: the field names a trace may name; any other leaf is "other".
_TRACED_FIELDS = (*ICOM_FIELDS, "delete")
# N-08: the first day a holiday of an EMS2 system is written for, like the
# app; reading keeps the years from 2000 on.
ICOM_FIRST_DATE = date(2009, 1, 1)


class IcomHolidayWriteService:
    """Keep the last authoritative read and invalidate any uncertain resources."""

    def __init__(
        self,
        client: PointTClient,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        read_back_delay: float = DEFAULT_HOLIDAY_READ_BACK_DELAY,
        read_back_attempts: int = DEFAULT_HOLIDAY_READ_BACK_ATTEMPTS,
        read_back_delays: tuple[float, ...] | None = None,
    ) -> None:
        if read_back_delay < 0 or any(delay < 0 for delay in read_back_delays or ()):
            raise ValueError("Read-back delay must not be negative")
        if read_back_attempts < 1 or read_back_delays == ():
            raise ValueError("Read-back attempts must be positive")
        self.client = client
        self.confirmed: dict[str, Resource] = {}
        self.invalidated: set[str] = set()
        # What this gateway showed while Home Assistant runs (one service per
        # gateway), never stored: it keeps the circuits of a new holiday only
        # once the slot has its dates; it refused the delete command of a
        # slot without a delete resource; the empty value of a free slot last
        # read during a deletion; how often circuits stayed unconfirmed.
        self.circuits_after_dates = False
        self.delete_refusal: WriteRefused | None = None
        self.empty_value: str | None = None
        self.circuits_not_confirmed = 0
        # The last read of a read-back (None: its last attempt failed) and
        # whether it ended on a change of another field.
        self._last_read: dict[str, Resource] | None = None
        self._last_conflict = False
        # X57.2: the trace of the last transaction (diagnostics only).
        self.last_write: dict[str, object] | None = None
        self._sleep = sleep
        # I1: an iCom gateway reads back after 1, 2, 3 and 4 seconds; the
        # default stays 0.5, 1 and 2 seconds.
        self._read_back_delays = read_back_delays or tuple(
            read_back_delay * (2**attempt) for attempt in range(read_back_attempts)
        )

    async def async_write(
        self,
        gateway_id: str,
        resources: Mapping[str, Resource],
        operation: str,
        source_path: str,
        values: HolidayWriteValues | None,
        expected: HolidayWriteValues | None,
        *,
        today: date | None = None,
        delete_missing: bool = False,
        stored_marker: str | None = None,
    ) -> Resource:
        """One transaction (``_async_write``) with its trace for the
        diagnostics (X57.2)."""
        self._begin_trace(operation)
        try:
            resource = await self._async_write(
                gateway_id,
                resources,
                operation,
                source_path,
                values,
                expected,
                today=today,
                delete_missing=delete_missing,
                stored_marker=stored_marker,
            )
        except BaseException as err:
            self._trace("result", _result_code(err))
            raise
        self._trace("result", "confirmed")
        return resource

    async def _async_write(
        self,
        gateway_id: str,
        resources: Mapping[str, Resource],
        operation: str,
        source_path: str,
        values: HolidayWriteValues | None,
        expected: HolidayWriteValues | None,
        *,
        today: date | None = None,
        delete_missing: bool = False,
        stored_marker: str | None = None,
    ) -> Resource:
        """Recheck each step, commit dates last and stop on any conflict or failure.

        ``today`` is the gateway's date: a new holiday may also take a slot
        whose holiday has ended before it (P08.1). ``delete_missing``: the
        gateway has no delete resource for the slot; ``stored_marker``: the
        empty value of a free slot last seen on this gateway
        (``_async_delete_without_resource``). A gateway that keeps no
        circuits in a free slot gets the dates before the circuits
        (``_circuits_dropped``).
        """
        self.confirmed = {}
        self.invalidated = set()
        if not is_icom_slot(source_path) or operation not in (
            "create",
            "update",
            "delete",
        ):
            raise WriteValidationError("Invalid legacy holiday request")
        paths = tuple(
            f"{source_path}/{field}"
            for field in (*ICOM_FIELDS, "delete")
            if f"{source_path}/{field}" in resources
        )
        if not paths:
            raise WriteValidationError("The legacy holiday was not discovered")
        current = await self._read(gateway_id, paths)
        # I2: the component list is not read again; the last fresh reading
        # of the coordinator applies its rules to this transaction.
        system_info = resources.get(SYSTEM_INFO_PATH)
        components = icom_components(system_info)

        # S-15: the hot water options of the first slot, which a slot without
        # its own takes, come from the same last reading; a fresh reading of
        # the slot itself wins.
        shared = resources.get(ICOM_SHARED_DHW_MODES_PATH)

        def with_components(read: Mapping[str, Resource]) -> Mapping[str, Resource]:
            if system_info is None and shared is None:
                return read
            extra: dict[str, Resource] = {}
            if shared is not None:
                extra[ICOM_SHARED_DHW_MODES_PATH] = shared
            if system_info is not None:
                extra[SYSTEM_INFO_PATH] = system_info
            return {**extra, **read}

        configuration = icom_write_configuration(
            with_components(current), source_path, delete_missing=delete_missing
        )
        baseline = icom_write_values(with_components(current), source_path)
        if configuration is None or baseline is None:
            raise WriteValidationError("Legacy holiday capabilities are incomplete")
        if expected is not None and baseline != expected:
            raise HolidayChangedError("The legacy holiday changed")
        start_path = f"{source_path}/startStop"
        if operation == "create":
            # P08.1: checked against this fresh read; a slot the app has
            # taken meanwhile is never overwritten.
            if not icom_free(current.get(start_path), today):
                raise HolidayChangedError("The legacy holiday slot is no longer free")
        elif icom_dates(current.get(start_path)) is None:
            raise HolidayChangedError("The legacy holiday no longer exists")
        if operation == "delete":
            if not configuration.can_delete or expected is None:
                raise WriteValidationError(
                    "Deleting this legacy holiday is unavailable"
                )
            self._trace_fields("planned_fields", ("delete",))
            if f"{source_path}/delete" not in current:
                # Only a slot whose gateway has no delete resource gets here.
                return await self._async_delete_without_resource(
                    gateway_id,
                    resources,
                    source_path,
                    paths,
                    current,
                    stored_marker=stored_marker,
                )
            self._trace("delete_method", "command")
            await self._async_send(
                current,
                paths,
                partial(self._async_put, gateway_id, f"{source_path}/delete", "TRUE"),
            )
            actual = await self._async_read_back(
                gateway_id,
                paths,
                start_path,
                lambda read: icom_empty(read.get(start_path)),
            )
            self._trace_fields("confirmed_fields", ("delete",))
            return actual[start_path]
        if values is None or values.source_path != source_path:
            raise WriteValidationError("Legacy holiday source changed")
        validate_holiday_values(values, configuration)
        # C37: send the circuits in the order the slot advertises them, so
        # that the order of the form never matters for the gateway.
        values = replace(
            values,
            assigned_to=tuple(
                circuit
                for circuit in configuration.assigned_to
                if circuit in values.assigned_to
            ),
        )
        self._validate_dates(values)
        if (
            values.fix_temperature != baseline.fix_temperature
            and values.heating_mode not in ("FIX_TEMP", "FIX_TEMPERATURE")
        ):
            raise WriteValidationError(
                "Fixed temperature requires the fixed-temperature holiday mode"
            )
        if (
            values.name is not None
            or values.ventilation_mode is not None
            or values.thermal_disinfection is not None
        ):
            raise WriteValidationError("Legacy holidays do not support these fields")
        if (
            values.fix_temperature != baseline.fix_temperature
            and configuration.fix_temperature_min is None
        ):
            raise WriteValidationError("Legacy temperature is not writable")
        desired: dict[str, JsonValue] = {
            "dhwMode": values.dhw_mode,
            "hcMode": values.heating_mode,
            "fixTemperature": values.fix_temperature,
            "assignedTo": list(values.assigned_to),
            "startStop": f"{values.start_date}/{values.end_date}",
        }
        if configuration.dates_only:
            # P08.9 (expected, untested): with an HMI800 HP Light only the
            # dates are written; any other change is refused before a PUT.
            if not _same_values(
                replace(
                    values,
                    start_date=baseline.start_date,
                    end_date=baseline.end_date,
                ),
                baseline,
            ):
                raise WriteValidationError("This controller keeps the holiday settings")
            desired = {"startStop": desired["startStop"]}
        # I2: every field to change is checked before the first PUT, so a
        # field that may not be written never leaves half a holiday behind.
        steps = [
            (field, f"{source_path}/{field}", value)
            for field, value in desired.items()
            if f"{source_path}/{field}" in current
            and not _field_matches(field, current[f"{source_path}/{field}"], value)
        ]
        self._trace_fields("planned_fields", [field for field, _path, _value in steps])
        if any(not current[path].metadata.writable for _field, path, _ in steps):
            raise WriteValidationError("Legacy holiday field is not writable")
        if components.hmi800_hp_light and any(
            field not in HMI800_WRITABLE_FIELDS for field, _path, _value in steps
        ):
            # P08.9, expected, untested: only the dates change there.
            raise WriteValidationError("This controller keeps the holiday settings")
        assigned_path = f"{source_path}/assignedTo"
        # The circuits follow the dates (``_async_settle_circuits``).
        circuits_later = False
        if (
            operation == "create"
            and self.circuits_after_dates
            and _no_circuits(current.get(assigned_path))
        ):
            # This gateway has kept no circuits of a free slot before: they
            # follow the dates right away instead of being sent in vain.
            circuits_later = True
            self._trace("circuits_after_dates", True)
            steps = [step for step in steps if step[0] != "assignedTo"]
        applied = False
        for field, path, value in steps:
            if _field_matches(field, current[path], value):
                continue
            # C38: ``current`` is the complete read just before this step: the
            # initial one or the previous step's read-back, without any wait.
            # Each read-back compares every other field, so a change in the
            # app between steps stops the transaction. PointT provides no
            # atomic compare-and-set operation.
            answered = False
            try:
                if field == "assignedTo":
                    answered = await self._async_send(
                        current,
                        paths,
                        partial(
                            self._async_put_assignments,
                            gateway_id,
                            source_path,
                            values.assigned_to,
                        ),
                    )
                else:
                    await self._async_send(
                        current,
                        paths,
                        partial(self._async_put, gateway_id, path, value),
                    )
            except WriteRefused as err:
                if applied:
                    # An earlier step was applied and read back: the holiday
                    # is changed only in part, so it is no plain refusal.
                    raise HolidayWriteNotConfirmed(current.get(start_path)) from err
                raise
            applied = True
            before = current
            dates_first = circuits_later and field == "startStop"
            try:
                current = await self._async_read_back(
                    gateway_id,
                    paths,
                    start_path,
                    partial(_field_confirmed, field, path, value),
                    conflict=partial(_dates_conflict, path, before, value)
                    if dates_first
                    else partial(_other_field_changed, path, before),
                )
            except HolidayWriteNotConfirmed as err:
                read = self._last_read
                if (
                    operation == "create"
                    and field == "assignedTo"
                    and answered
                    and read is not None
                    and self._circuits_dropped(before, read, source_path, today)
                ):
                    # PR #149: a KM200 with iCom answers the circuits of a
                    # free slot with HTTP 204 but keeps none; it takes them
                    # once the slot has its dates. The dates follow now, then
                    # the circuits once more if needed.
                    self.circuits_after_dates = True
                    circuits_later = True
                    self._trace("circuits_after_dates", True)
                    current = read
                    continue
                if (
                    dates_first
                    and read is not None
                    and _field_matches(field, read[path], value)
                ):
                    # The holiday has its dates; its circuits stay open.
                    self.circuits_not_confirmed += 1
                    raise HolidayCircuitsNotConfirmed(read[start_path]) from err
                raise
            self._trace_fields("confirmed_fields", (field,))
        if circuits_later:
            current = await self._async_settle_circuits(
                gateway_id, paths, source_path, values.assigned_to, current
            )
        # A full final comparison also covers no-op submissions and slot identity.
        self._trace("stage", "final_check")
        actual_values = icom_write_values(with_components(current), source_path)
        if actual_values is None or not _same_values(actual_values, values):
            raise HolidayWriteNotConfirmed(current.get(start_path))
        return current[start_path]

    async def _async_send[T](
        self,
        current: Mapping[str, Resource],
        paths: tuple[str, ...],
        request: Callable[[], Awaitable[T]],
    ) -> T:
        """Send one request of the transaction.

        From the moment it goes out until it is read back, the readings of
        the slot are uncertain. A request that is not sent (no time left for
        it, a rate limit, an expired sign-in) or that the gateway refuses
        changes nothing: the readings just before it stay current and are
        shown as such, also while a rate limit holds the next cycle back.
        """
        ensure_send_window(sum(self._read_back_delays))
        self.invalidated.update(paths)
        self.confirmed.clear()
        self._trace("stage", "send")
        try:
            return await request()
        except WriteRefused, RateLimited, AuthenticationError:
            self._keep(current)
            raise

    async def _async_put(self, gateway_id: str, path: str, value: JsonValue) -> None:
        """Send one leaf once; resolve an unknown outcome only by reading."""
        self._trace_fields("sent_fields", (path.rsplit("/", 1)[-1],))
        try:
            await self.client.put_resource_value(gateway_id, path, value)
        except RateLimited:
            self._trace("last_request", "rate_limited")
            raise
        except RequestTimeout, ServiceUnavailable:
            # C38: a lost connection or server error may follow an applied
            # PUT. The read-back decides; the PUT is never sent again.
            self._trace("last_request", "no_answer")
        except PointTError as err:
            # P03.3: a client error refused the PUT; nothing was
            # applied, so nothing is read back or sent again.
            if (refused := refusal_from(err)) is not None:
                self._trace("last_request", f"refused_{refused.status}")
                raise refused from err
            self._trace("last_request", "failed")
            raise
        else:
            self._trace("last_request", "answered")

    async def _async_put_assignments(
        self, gateway_id: str, source_path: str, circuits: tuple[str, ...]
    ) -> bool:
        """Send the circuit list once; resolve an unknown outcome by reading.

        True: the gateway answered that it took the request (HTTP 2xx).
        """
        self._trace_fields("sent_fields", ("assignedTo",))
        try:
            await self.client.put_icom_holiday_assignments(
                gateway_id, int(source_path.rsplit("hm", 1)[-1]), circuits
            )
        except RateLimited:
            self._trace("last_request", "rate_limited")
            raise
        except RequestTimeout, ServiceUnavailable:
            self._trace("last_request", "no_answer")
            return False
        except PointTError as err:
            # P03.3: a client error refused the PUT; nothing was
            # applied, so nothing is read back or sent again.
            if (refused := refusal_from(err)) is not None:
                self._trace("last_request", f"refused_{refused.status}")
                raise refused from err
            self._trace("last_request", "failed")
            raise
        self._trace("last_request", "answered")
        return True

    def _circuits_dropped(
        self,
        before: Mapping[str, Resource],
        read: Mapping[str, Resource],
        source_path: str,
        today: date | None,
    ) -> bool:
        """Whether a free slot answered its circuits but kept none.

        Only then do the dates go first: the slot was free before (P08.1:
        also one whose holiday has ended), and the last read-back, without a
        change of another field, shows no circuit at all.
        """
        return (
            not self._last_conflict
            and _no_circuits(read.get(f"{source_path}/assignedTo"))
            and icom_free(before.get(f"{source_path}/startStop"), today)
        )

    async def _async_settle_circuits(
        self,
        gateway_id: str,
        paths: tuple[str, ...],
        source_path: str,
        circuits: tuple[str, ...],
        current: dict[str, Resource],
    ) -> dict[str, Resource]:
        """Send the circuits after the dates only if the gateway set others.

        Once the slot has its dates, the gateway fills in circuits by itself.
        Circuits other than the requested ones are sent once; if that is not
        confirmed, the holiday stays as it is (no rollback, nothing sent
        again) and is reported to be checked.
        """
        path = f"{source_path}/assignedTo"
        wanted: JsonValue = list(circuits)
        if _field_matches("assignedTo", current[path], wanted):
            return current
        try:
            # Refused, or stopped before it was sent: nothing changed, the
            # holiday shown stays current (``_async_send``).
            await self._async_send(
                current,
                paths,
                partial(self._async_put_assignments, gateway_id, source_path, circuits),
            )
            settled = await self._async_read_back(
                gateway_id,
                paths,
                f"{source_path}/startStop",
                partial(_field_confirmed, "assignedTo", path, wanted),
                conflict=partial(_other_field_changed, path, current),
            )
        except PointTError as err:
            self.circuits_not_confirmed += 1
            raise HolidayCircuitsNotConfirmed(
                current.get(f"{source_path}/startStop")
            ) from err
        self._trace_fields("confirmed_fields", ("assignedTo",))
        return settled

    async def _async_delete_without_resource(
        self,
        gateway_id: str,
        resources: Mapping[str, Resource],
        source_path: str,
        paths: tuple[str, ...],
        current: Mapping[str, Resource],
        *,
        stored_marker: str | None,
    ) -> Resource:
        """Delete the holiday of a slot whose gateway has no delete resource.

        The delete command goes out once, as for any slot. Only if the
        gateway refuses it (HTTP 4xx), the dates of the slot are set to the
        empty value of a free slot of the same gateway, read just before;
        with every slot taken, the empty value last seen on this gateway is
        used, and only one of the three known ones. The gateway then clears
        the circuits itself: the holiday counts as deleted once dates and
        circuits read back empty. Without a known empty value nothing more is
        sent. A refused delete command is not sent again while Home Assistant
        runs. A KM200 with iCom deleted this way in pull request #149.
        """
        start_path = f"{source_path}/startStop"
        refusal = self.delete_refusal
        if refusal is None:
            self._trace("delete_method", "command")
            try:
                await self._async_send(
                    current,
                    paths,
                    partial(
                        self._async_put, gateway_id, f"{source_path}/delete", "TRUE"
                    ),
                )
            except WriteRefused as err:
                self.delete_refusal = refusal = err
            else:
                actual = await self._async_read_back(
                    gateway_id,
                    paths,
                    start_path,
                    lambda read: icom_empty(read.get(start_path)),
                )
                self._trace_fields("confirmed_fields", ("delete",))
                return actual[start_path]
        self._trace("delete_method", "empty_value")
        marker = (
            await self._async_empty_value(gateway_id, resources, source_path)
            or stored_marker
        )
        if marker is None:
            if _slot_unread(resources, source_path):
                # X65: a slot that may be free has no current reading; not
                # every slot is taken, and the hint says so.
                raise HolidayDeleteFreeSlotUnread from refusal
            raise HolidayDeleteNeedsFreeSlot from refusal
        assigned_path = f"{source_path}/assignedTo"
        await self._async_send(
            current, paths, partial(self._async_put, gateway_id, start_path, marker)
        )
        actual = await self._async_read_back(
            gateway_id,
            paths,
            start_path,
            lambda read: (
                icom_empty(read.get(start_path))
                and _no_circuits(read.get(assigned_path))
            ),
        )
        self._trace_fields("confirmed_fields", ("startStop",))
        return actual[start_path]

    async def _async_empty_value(
        self, gateway_id: str, resources: Mapping[str, Resource], source_path: str
    ) -> str | None:
        """The empty value of a free slot of this gateway, read just now."""
        for slot in icom_slots(resources):
            path = f"{slot}/startStop"
            if not icom_empty(resources.get(path)):
                continue  # also the slot to delete: it has dates
            fresh = await self.client.get_resource(gateway_id, path)
            if fresh.path != path:
                raise WriteValidationError("Legacy holiday response has the wrong path")
            self.confirmed[path] = fresh
            if icom_empty(fresh):
                self.empty_value = str(fresh.value)
                return self.empty_value
        return None

    def diagnostics(self) -> dict[str, object]:
        """What this gateway showed, without any value; the trace of the last
        transaction (X57.2): field names, stages, result codes and counts."""
        trace = self.last_write
        return {
            "circuits_after_dates": self.circuits_after_dates,
            "delete_command_refused": self.delete_refusal is not None,
            "circuits_not_confirmed": self.circuits_not_confirmed,
            "last_write": None
            if trace is None
            else {
                key: list(value) if isinstance(value, list) else value
                for key, value in trace.items()
            },
        }

    def _begin_trace(self, operation: str) -> None:
        self.last_write = {
            "operation": operation
            if operation in ("create", "update", "delete")
            else "invalid",
            "stage": "read",
            "planned_fields": [],
            "sent_fields": [],
            "confirmed_fields": [],
            "last_request": None,
            "read_back_attempts": 0,
            "last_read_back": None,
            "delete_method": None,
            "circuits_after_dates": False,
            "result": None,
        }

    def _trace(self, key: str, value: object) -> None:
        if self.last_write is not None:
            self.last_write[key] = value

    def _trace_fields(self, key: str, fields: Sequence[str]) -> None:
        """Add field names to a list of the trace; any other leaf is "other"."""
        trace = self.last_write
        if trace is None:
            return
        names = trace.setdefault(key, [])
        if isinstance(names, list):
            names.extend(
                field if field in _TRACED_FIELDS else "other" for field in fields
            )

    def _keep(self, current: Mapping[str, Resource]) -> None:
        """A refused step changed nothing: the reading just before it stays
        current and is published as such."""
        self.invalidated.difference_update(current)
        self.confirmed.update(current)

    async def _async_read_back(
        self,
        gateway_id: str,
        paths: tuple[str, ...],
        start_path: str,
        confirmed: Callable[[dict[str, Resource]], bool],
        *,
        conflict: Callable[[dict[str, Resource]], bool] = lambda _read: False,
    ) -> dict[str, Resource]:
        """C38: read back like the scalar writes, with a short wait and retries.

        A change of another field is a conflict and ends at once; a value not
        yet updated is read again after 0.5, 1 and 2 seconds (iCom gateways:
        1, 2, 3 and 4 seconds, I1).
        """
        last_temporary_error: (
            RequestTimeout | ResourceNotFound | ServiceUnavailable | None
        ) = None
        actual: dict[str, Resource] | None = None
        self._last_conflict = False
        self._trace("stage", "read_back")
        for delay in self._read_back_delays:
            await self._sleep(delay)
            attempts = (self.last_write or {}).get("read_back_attempts")
            self._trace(
                "read_back_attempts", attempts + 1 if isinstance(attempts, int) else 1
            )
            try:
                actual = await self._read(gateway_id, paths)
            except (RequestTimeout, ResourceNotFound, ServiceUnavailable) as err:
                # PR #149: a KM200 answered 404 for a leaf of the slot right
                # after it had accepted a PUT. Like a timeout, it is read
                # again and the PUT is never sent again; a lasting 404 ends
                # unconfirmed. Before the first PUT a 404 still stops.
                last_temporary_error = err
                self._last_read = None
                self._trace(
                    "last_read_back",
                    "not_found"
                    if isinstance(err, ResourceNotFound)
                    else "no_answer"
                    if isinstance(err, RequestTimeout)
                    else "unavailable",
                )
                continue
            self._last_read = actual
            if conflict(actual):
                self._last_conflict = True
                self._trace("last_read_back", "other_field_changed")
                break
            if confirmed(actual):
                self._trace("last_read_back", "confirmed")
                return actual
            self._trace("last_read_back", "not_yet")
        raise HolidayWriteNotConfirmed(
            actual.get(start_path) if actual is not None else None
        ) from last_temporary_error

    async def _read(
        self, gateway_id: str, paths: tuple[str, ...]
    ) -> dict[str, Resource]:
        result: dict[str, Resource] = {}
        self.invalidated.update(paths)
        for path in paths:
            self.confirmed.pop(path, None)
        for path in paths:
            resource = await self.client.get_resource(gateway_id, path)
            if resource.path != path:
                raise WriteValidationError("Legacy holiday response has the wrong path")
            result[path] = resource
            self.confirmed[path] = resource
            self.invalidated.discard(path)
        return result

    @staticmethod
    def _validate_dates(values: HolidayWriteValues) -> None:
        try:
            start, end = (
                date.fromisoformat(values.start_date),
                date.fromisoformat(values.end_date),
            )
        except (TypeError, ValueError) as err:
            raise WriteValidationError("Invalid legacy holiday dates") from err
        if (
            start.isoformat() != values.start_date
            or end.isoformat() != values.end_date
            or start.year < 2000
            or end.year > 2100
            or end < start
            or f"{values.start_date}/{values.end_date}" in ICOM_EMPTY_PERIODS
        ):
            raise WriteValidationError("Invalid legacy holiday date range")
        if start < ICOM_FIRST_DATE:
            raise HolidayFirstDayError


def _result_code(error: BaseException) -> str:
    """The result of a transaction that ended with ``error`` (a fixed code)."""
    for kind, code in (
        (HolidayCircuitsNotConfirmed, "circuits_not_confirmed"),
        (HolidayWriteNotConfirmed, "not_confirmed"),
        (HolidayChangedError, "changed"),
        (HolidayDeleteNeedsFreeSlot, "no_empty_value"),
        (WriteRefused, "refused"),
        (RateLimited, "rate_limited"),
        (AuthenticationError, "sign_in"),
        (WriteValidationError, "not_sent"),
        (asyncio.CancelledError, "cancelled"),
        (PointTError, "failed"),
    ):
        if isinstance(error, kind):
            return code
    return "error"


def _field_matches(field: str, resource: Resource, value: JsonValue) -> bool:
    """C37: compare circuit assignments as a set, every other field exactly."""
    if field == "assignedTo":
        circuits = resource.values
        return (
            isinstance(value, list)
            and all(isinstance(circuit, str) for circuit in circuits)
            and len(circuits) == len(set(circuits))
            and set(circuits) == set(value)
        )
    return bool(resource.value == value)


def _field_confirmed(
    field: str, path: str, value: JsonValue, read: Mapping[str, Resource]
) -> bool:
    return _field_matches(field, read[path], value)


def _other_field_changed(
    path: str, before: Mapping[str, Resource], read: Mapping[str, Resource]
) -> bool:
    """C38: whether the app changed another field of the slot meanwhile."""
    return any(read[other] != before[other] for other in before if other != path)


def _dates_conflict(
    path: str,
    before: Mapping[str, Resource],
    wanted: JsonValue,
    read: Mapping[str, Resource],
) -> bool:
    """Like ``_other_field_changed``, for the dates of a slot without circuits.

    The gateway may fill in circuits itself once the slot has its dates;
    only offered circuits, each once, with the requested dates in place,
    are no conflict. Any other change is.
    """
    changed = [
        other for other in before if other != path and read[other] != before[other]
    ]
    if not changed:
        return False
    assigned_path = path.rsplit("/", 1)[0] + "/assignedTo"
    if changed != [assigned_path] or not _field_matches(
        "startStop", read[path], wanted
    ):
        return True
    # ``before`` shows no circuit (``_circuits_dropped``, ``circuits_after_dates``).
    old, new = before[assigned_path], read[assigned_path]
    circuits = new.values
    return not (
        new.metadata == old.metadata
        and len(circuits) == len(set(circuits))
        and all(circuit in old.metadata.allowed_values for circuit in circuits)
    )


def _no_circuits(resource: Resource | None) -> bool:
    """A circuit list that is read and holds no circuit."""
    return resource is not None and not resource.has_value and not resource.values


def _slot_unread(resources: Mapping[str, Resource], source_path: str) -> bool:
    """X65: another slot the gateway reports has no current date reading,
    so it may be free although no empty value could be read."""
    return any(
        f"{slot}/startStop" not in resources
        for slot in icom_slots(resources)
        if slot != source_path
    )


def _same_values(actual: HolidayWriteValues, expected: HolidayWriteValues) -> bool:
    """C37: equal values, with the circuit assignments compared as a set."""
    return set(actual.assigned_to) == set(expected.assigned_to) and replace(
        actual, assigned_to=()
    ) == replace(expected, assigned_to=())
