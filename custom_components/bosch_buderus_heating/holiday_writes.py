"""Validated PointT holiday calendar writes with mandatory read-back."""

from __future__ import annotations

import asyncio
import math
from collections.abc import Awaitable, Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass, fields, replace
from datetime import UTC, date, datetime, time, timedelta, tzinfo
from time import monotonic
from typing import Literal

import aiohttp

from .holiday_timezones import async_resolve_holiday_timezones
from .holidays import (
    HOLIDAY_CREATE_PATH,
    HOLIDAY_FIRST_YEAR,
    HOLIDAY_LAST_YEAR,
    HOLIDAY_LIST_PATH,
    HOLIDAY_TIMEZONE_PATH,
    ConfirmedHolidayList,
    HolidayPeriod,
    HolidayWriteConfiguration,
    HolidayWriteValues,
    encode_holiday_name,
    holiday_limit,
    holiday_period_id,
    is_holiday_resource_path,
    parse_confirmed_holiday_list,
    parse_confirmed_holiday_rows,
    parse_holiday_state,
    parse_holiday_write_configuration,
)
from .legacy_holidays import SYSTEM_INFO_PATH
from .pointt import (
    AuthenticationError,
    PointTClient,
    RateLimited,
    RequestTimeout,
    Resource,
    ResourceError,
    ServiceUnavailable,
    UnexpectedHttpStatus,
    WriteNotConfirmed,
    WriteValidationError,
)
from .write_window import ensure_send_window

DEFAULT_HOLIDAY_READ_BACK_DELAY = 0.5
DEFAULT_HOLIDAY_READ_BACK_ATTEMPTS = 3
# C36: an unresolved creation blocks further ones only this long. After it, a
# complete list without such an entry shows that the request created none.
PENDING_CREATION_EXPIRY = timedelta(minutes=10)
_DATE_TIME_STEP_MINUTES = 15


class HolidayChangedError(WriteValidationError):
    """The period no longer matches the details confirmed for deletion."""


class HolidayAlreadyExists(WriteValidationError):
    """A period with this start and circuit assignment already exists."""

    def __init__(self, resource: Resource, *, previous_request: bool = False) -> None:
        self.resource = resource
        self.previous_request = previous_request
        super().__init__("A corresponding holiday already exists; edit it instead")


class HolidayLimitReached(WriteValidationError):
    """Every place for a holiday is taken; nothing was sent (P08.8)."""

    translation_key = "holiday_limit_reached"

    def __init__(self, limit: int) -> None:
        self.limit = limit
        super().__init__("The heating system stores no further holiday")


class HolidayWriteNotConfirmed(WriteNotConfirmed):
    """Retain a validated read-back without claiming the requested write succeeded."""

    def __init__(
        self,
        resource: Resource | None,
        *,
        actual: HolidayPeriod | None = None,
        requested: HolidayPeriod | None = None,
    ) -> None:
        self.resource = resource
        self.actual = actual
        self.requested = requested
        # Values stay in memory for the local UI, never in exception/log text.
        super().__init__(
            "PointT holiday read-back did not confirm the requested settings"
        )


class HolidayCircuitsNotConfirmed(HolidayWriteNotConfirmed):
    """A new iCom holiday has its dates, but its circuits are not confirmed.

    The gateway took the dates before the circuits, and the circuits could
    not be confirmed afterwards. Nothing is rolled back or sent again: the
    holiday stays as the gateway has it, to be checked.
    """

    translation_key = "holiday_circuits_unconfirmed"


class HolidayDeleteNeedsFreeSlot(WriteValidationError):
    """An iCom slot without a delete command can be cleared only with the
    empty value of a free slot; none is known, so nothing more is sent."""

    translation_key = "holiday_delete_needs_free_slot"

    def __init__(self) -> None:
        super().__init__("No empty value of a free holiday slot is known")


class HolidayAllDayOnly(WriteValidationError):
    """X95: the gateway stores whole days only; nothing was sent."""

    translation_key = "holiday_all_day_only"

    def __init__(self) -> None:
        super().__init__("This system supports all-day holidays only")


class HolidayNameNotStored(WriteValidationError):
    """X95: the gateway keeps no holiday name; nothing was sent."""

    translation_key = "holiday_name_not_stored"

    def __init__(self) -> None:
        super().__init__(
            "This gateway does not support storing holiday names in PointT"
        )


class HolidayDeleteFreeSlotUnread(HolidayDeleteNeedsFreeSlot):
    """X65: like ``HolidayDeleteNeedsFreeSlot``, but not every slot is taken:
    a slot that may be free has no current reading right now."""

    translation_key = "holiday_delete_free_slot_unread"


def holiday_create_unconfirmed_key(source_path: str) -> str:
    """X65: the text for a new holiday that could not be confirmed.

    Only the holiday list (K30/K40) remembers such a request for ten minutes
    (``PENDING_CREATION_EXPIRY``); another attempt on an iCom slot takes the
    next free slot, so its text asks to check the holidays first.
    """
    if source_path == HOLIDAY_CREATE_PATH:
        return "holiday_create_unconfirmed"
    return "holiday_slot_create_unconfirmed"


@dataclass(frozen=True, slots=True)
class _PendingCreation:
    values: HolidayWriteValues
    previous_ids: frozenset[int]
    sent_at: float


class HolidayTimeError(WriteValidationError):
    """A local holiday time cannot identify a unique instant."""

    def __init__(self, reason: Literal["nonexistent", "ambiguous"]) -> None:
        self.translation_key = f"holiday_time_{reason}"
        super().__init__(f"Holiday time is {reason} in the heating system time zone")


class HolidayTimeStepError(WriteValidationError):
    """A holiday endpoint does not use the supported clock increments."""

    translation_key = "holiday_time_step"

    def __init__(self, field: Literal["holiday_start", "holiday_end"]) -> None:
        self.field = field
        super().__init__(
            "Holiday times must use the 15-minute steps supported by PointT"
        )


class HolidayTimeRangeError(WriteValidationError):
    """The exclusive end does not follow the beginning of the holiday."""

    translation_key = "holiday_end_not_after_start"

    def __init__(self) -> None:
        super().__init__("Holiday end must be after its start")


class HolidayDateRangeError(WriteValidationError):
    """A stored day of the holiday lies outside the years a holiday list
    is read in (2000 to 2100); nothing is sent, as such a holiday would
    never be read back."""

    translation_key = "holiday_dates_out_of_range"

    def __init__(self) -> None:
        super().__init__(
            f"Holiday dates must lie from {HOLIDAY_FIRST_YEAR} to {HOLIDAY_LAST_YEAR}"
        )


class HolidayFirstDayError(HolidayDateRangeError):
    """N-08: an iCom (EMS2) holiday starts before 1 January 2009, the first
    day written there; nothing is sent."""

    translation_key = "holiday_dates_before_first_day"

    def __init__(self) -> None:
        WriteValidationError.__init__(
            self, "Holiday dates must start on 2009-01-01 or later"
        )


class HolidayWriteService:
    """Write a holiday exactly once and confirm the resulting holiday list."""

    def __init__(
        self,
        client: PointTClient,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        read_back_delay: float = DEFAULT_HOLIDAY_READ_BACK_DELAY,
        read_back_attempts: int = DEFAULT_HOLIDAY_READ_BACK_ATTEMPTS,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        if read_back_delay < 0:
            raise ValueError("Read-back delay must not be negative")
        if read_back_attempts < 1:
            raise ValueError("Read-back attempts must be positive")
        self._client = client
        self._timezones: dict[str, tzinfo | None] = {}
        self._sleep = sleep
        self._clock = clock
        self._read_back_delay = read_back_delay
        self._read_back_attempts = read_back_attempts
        self._pending_creations: dict[str, _PendingCreation] = {}

    def _read_back_seconds(self) -> float:
        delay: float = self._read_back_delay
        return sum(
            delay * (1 << attempt) for attempt in range(self._read_back_attempts)
        )

    async def async_create(
        self,
        gateway_id: str,
        resources: Mapping[str, Resource],
        values: HolidayWriteValues,
        *,
        fallback_timezone: tzinfo,
    ) -> Resource:
        """Create one period and confirm a new matching numeric identifier."""
        values = _canonical_write_times(values)
        if configuration := parse_holiday_write_configuration(resources):
            validate_holiday_values(values, configuration)
        pending = self._pending_creations.get(gateway_id)
        if pending is not None and await self._async_creation_expired(
            gateway_id, resources, pending, fallback_timezone=fallback_timezone
        ):
            # C36: long after the request, a complete list still shows no
            # entry it could have created. Release the block; this attempt
            # checks the list again and creates the holiday normally.
            del self._pending_creations[gateway_id]
            pending = None
        if pending is None:
            current = await self._client.get_resource(gateway_id, HOLIDAY_LIST_PATH)
            current_resources = {**resources, HOLIDAY_LIST_PATH: current}
            self._timezones = await async_resolve_holiday_timezones(
                current_resources, self._timezones
            )
            rows = parse_confirmed_holiday_rows(
                current,
                current_resources,
                fallback_timezone=fallback_timezone,
                timezones=self._timezones,
            )
            if rows is None:
                raise WriteValidationError(
                    "Current holiday list is incomplete or invalid"
                )
            if any(_same_creation(period, values) for period in rows.periods):
                raise HolidayAlreadyExists(current)
            # P08.8: refused before sending when every place is taken; an
            # unreadable row takes a place too.
            if (limit := holiday_limit(resources)) is not None and len(
                rows.identifiers
            ) >= limit:
                raise HolidayLimitReached(limit)
            # P08.4: an unreadable row's ID counts too: the new holiday must
            # appear under an ID that no row had before.
            pending = _PendingCreation(values, rows.identifiers, self._clock())
            # D25: refused before sending when the time left is too short.
            ensure_send_window(self._read_back_seconds())
            # Record before POST: cancellation or a lost response must not cause
            # a second non-idempotent write from another form or the calendar.
            self._pending_creations[gateway_id] = pending
            try:
                await self._client.create_holiday_period(
                    gateway_id, values.as_payload()
                )
            except (RequestTimeout, ServiceUnavailable) as err:
                # C36: without a connection nothing was sent. Otherwise the
                # outcome is unknown and is resolved by reading, below.
                if _never_sent(err):
                    self._pending_creations.pop(gateway_id)
                    raise
            except UnexpectedHttpStatus as err:
                # C36: a 4xx answer is the server's final refusal.
                if 400 <= err.status < 500:
                    self._pending_creations.pop(gateway_id)
                raise
            except AuthenticationError, RateLimited, ResourceError:
                self._pending_creations.pop(gateway_id)
                raise

        attempted = pending.values
        previous_ids = pending.previous_ids

        def confirmed(rows: ConfirmedHolidayList) -> bool:
            return any(
                (identifier := holiday_period_id(period)) is not None
                and identifier not in previous_ids
                and _period_matches_values(period, attempted)
                for period in rows.periods
            )

        def candidate(periods: tuple[HolidayPeriod, ...]) -> HolidayPeriod | None:
            matches = [
                period
                for period in periods
                if holiday_period_id(period) not in previous_ids
                and _same_creation(period, attempted)
            ]
            return matches[0] if len(matches) == 1 else None

        try:
            result = await self._async_confirm(
                gateway_id,
                resources,
                confirmed,
                fallback_timezone=fallback_timezone,
                candidate=candidate,
                requested=attempted,
            )
        except HolidayWriteNotConfirmed as err:
            if err.actual is not None:
                # A real entry is now visible. Future create attempts will find
                # it in the preflight list and direct the user to edit it.
                self._pending_creations.pop(gateway_id)
            raise
        self._pending_creations.pop(gateway_id)
        if values != attempted:
            # This call checked an earlier request, not the newly entered data.
            raise HolidayAlreadyExists(result, previous_request=True)
        return result

    async def _async_creation_expired(
        self,
        gateway_id: str,
        resources: Mapping[str, Resource],
        pending: _PendingCreation,
        *,
        fallback_timezone: tzinfo,
    ) -> bool:
        """C36: whether an old unresolved creation evidently created nothing."""
        if self._clock() - pending.sent_at < PENDING_CREATION_EXPIRY.total_seconds():
            return False
        periods = await self._async_current_periods(
            gateway_id, resources, fallback_timezone=fallback_timezone
        )
        return not any(
            holiday_period_id(period) not in pending.previous_ids
            and _same_creation(period, pending.values)
            for period in periods
        )

    async def async_update(
        self,
        gateway_id: str,
        resources: Mapping[str, Resource],
        holiday_id: int,
        values: HolidayWriteValues,
        *,
        fallback_timezone: tzinfo,
        expected: HolidayWriteValues | None = None,
    ) -> Resource:
        """Update one period and confirm all known fields by numeric ID."""
        self._timezones = await async_resolve_holiday_timezones(
            resources, self._timezones
        )
        _require_existing_id(resources, holiday_id, fallback_timezone, self._timezones)
        baseline = expected or next(
            period.write_values
            for period in parse_holiday_state(
                resources,
                fallback_timezone=fallback_timezone,
                timezones=self._timezones,
            ).periods
            if holiday_period_id(period) == holiday_id
        )
        periods = await self._async_current_periods(
            gateway_id, resources, fallback_timezone=fallback_timezone
        )
        current = next(
            (
                period.write_values
                for period in periods
                if holiday_period_id(period) == holiday_id
            ),
            None,
        )
        if baseline is None or current is None:
            raise WriteValidationError("Holiday is no longer available for editing")
        values = _canonical_write_times(
            _merge_holiday_changes(baseline, values, current)
        )
        if configuration := parse_holiday_write_configuration(resources):
            validate_holiday_values(values, configuration, baseline=current)
        merged_resource = Resource(
            path=HOLIDAY_LIST_PATH,
            value=[{"id": holiday_id, **values.as_payload()}],
            has_value=True,
        )
        # The changed row must still read as a holiday; an unreadable row
        # would keep its ID only (P08.4).
        if not parse_confirmed_holiday_list(
            merged_resource,
            resources,
            fallback_timezone=fallback_timezone,
            timezones=self._timezones,
        ):
            raise WriteValidationError("Updated holiday no longer has a valid timespan")
        ensure_send_window(self._read_back_seconds())
        with suppress(RequestTimeout, ServiceUnavailable):
            await self._client.update_holiday_period(
                gateway_id, holiday_id, values.as_payload()
            )

        def confirmed(rows: ConfirmedHolidayList) -> bool:
            return any(
                period.source_path == "/holidayMode"
                and holiday_period_id(period) == holiday_id
                and _period_matches_values(period, values)
                for period in rows.periods
            )

        return await self._async_confirm(
            gateway_id,
            resources,
            confirmed,
            fallback_timezone=fallback_timezone,
            candidate=lambda periods: next(
                (
                    period
                    for period in periods
                    if holiday_period_id(period) == holiday_id
                ),
                None,
            ),
            requested=values,
        )

    async def async_delete(
        self,
        gateway_id: str,
        resources: Mapping[str, Resource],
        holiday_id: int,
        *,
        fallback_timezone: tzinfo,
        expected: HolidayWriteValues | None = None,
    ) -> Resource:
        """Delete one period and confirm that its numeric ID disappeared."""
        self._timezones = await async_resolve_holiday_timezones(
            resources, self._timezones
        )
        _require_existing_id(resources, holiday_id, fallback_timezone, self._timezones)
        if expected is not None:
            periods = await self._async_current_periods(
                gateway_id, resources, fallback_timezone=fallback_timezone
            )
            current = next(
                (
                    period.write_values
                    for period in periods
                    if holiday_period_id(period) == holiday_id
                ),
                None,
            )
            if current != expected:
                raise HolidayChangedError("Holiday changed before deletion")
        ensure_send_window(self._read_back_seconds())
        with suppress(RequestTimeout, ServiceUnavailable):
            await self._client.delete_holiday_period(gateway_id, holiday_id)

        def confirmed(rows: ConfirmedHolidayList) -> bool:
            # P08.4: a row that became unreadable under this ID is not gone.
            return holiday_id not in rows.identifiers

        return await self._async_confirm(
            gateway_id,
            resources,
            confirmed,
            fallback_timezone=fallback_timezone,
        )

    async def _async_current_periods(
        self,
        gateway_id: str,
        resources: Mapping[str, Resource],
        *,
        fallback_timezone: tzinfo,
    ) -> tuple[HolidayPeriod, ...]:
        """Establish an authoritative baseline before a non-idempotent write."""
        resource = await self._client.get_resource(gateway_id, HOLIDAY_LIST_PATH)
        current = {**resources, HOLIDAY_LIST_PATH: resource}
        self._timezones = await async_resolve_holiday_timezones(
            current, self._timezones
        )
        periods = parse_confirmed_holiday_list(
            resource,
            current,
            fallback_timezone=fallback_timezone,
            timezones=self._timezones,
        )
        if periods is None:
            raise WriteValidationError("Current holiday list is incomplete or invalid")
        return periods

    async def _async_confirm(
        self,
        gateway_id: str,
        resources: Mapping[str, Resource],
        confirmed: Callable[[ConfirmedHolidayList], bool],
        *,
        fallback_timezone: tzinfo,
        candidate: Callable[[tuple[HolidayPeriod, ...]], HolidayPeriod | None]
        | None = None,
        requested: HolidayWriteValues | None = None,
    ) -> Resource:
        last_temporary_error: RequestTimeout | ServiceUnavailable | None = None
        latest: Resource | None = None
        actual: HolidayPeriod | None = None
        for attempt in range(self._read_back_attempts):
            await self._sleep(self._read_back_delay * (2**attempt))
            try:
                holiday_list = await self._client.get_resource(
                    gateway_id, HOLIDAY_LIST_PATH
                )
            except (RequestTimeout, ServiceUnavailable) as err:
                last_temporary_error = err
                continue
            current = dict(resources)
            current[HOLIDAY_LIST_PATH] = holiday_list
            self._timezones = await async_resolve_holiday_timezones(
                current, self._timezones
            )
            rows = parse_confirmed_holiday_rows(
                holiday_list,
                current,
                fallback_timezone=fallback_timezone,
                timezones=self._timezones,
            )
            if rows is not None:
                latest = holiday_list
                actual = candidate(rows.periods) if candidate is not None else None
                if confirmed(rows):
                    return holiday_list
        expected_period: HolidayPeriod | None = None
        if actual is not None and requested is not None:
            expected = parse_confirmed_holiday_list(
                Resource(
                    path=HOLIDAY_LIST_PATH,
                    value=[{"id": holiday_period_id(actual), **requested.as_payload()}],
                    has_value=True,
                ),
                resources,
                fallback_timezone=fallback_timezone,
                timezones=self._timezones,
            )
            if expected:
                expected_period = expected[0]
        raise HolidayWriteNotConfirmed(
            latest, actual=actual, requested=expected_period
        ) from last_temporary_error


def _never_sent(err: RequestTimeout | ServiceUnavailable) -> bool:
    """C36: whether the connection failed before any request was sent."""
    return isinstance(
        err.__cause__, aiohttp.ClientConnectorError | aiohttp.ConnectionTimeoutError
    )


def _merge_holiday_changes(
    baseline: HolidayWriteValues,
    desired: HolidayWriteValues,
    current: HolidayWriteValues,
) -> HolidayWriteValues:
    """Apply only the user's changes and reject conflicting concurrent edits."""
    changes = {}
    for field in fields(HolidayWriteValues):
        before = getattr(baseline, field.name)
        after = getattr(desired, field.name)
        live = getattr(current, field.name)
        if before == after:
            continue
        if live != before and live != after:
            raise WriteValidationError(
                "Holiday changed concurrently; refresh before editing"
            )
        changes[field.name] = after
    return replace(current, **changes)


def create_holiday_values(
    start: date | datetime,
    end: date | datetime,
    summary: str,
    configuration: HolidayWriteConfiguration,
    timezone: tzinfo,
    *,
    validate_defaults: bool = True,
) -> HolidayWriteValues:
    """Build a new period using conservative safe defaults."""
    start_value, end_value = _format_timespan(
        start, end, configuration.date_time_mode, timezone
    )
    encoded_name = (
        _encode_name(summary, configuration)
        if configuration.source_path == "/holidayMode"
        else None
    )
    values = HolidayWriteValues(
        start_date=start_value,
        end_date=end_value,
        heating_mode=configuration.heating_mode,
        dhw_mode=configuration.dhw_mode,
        ventilation_mode=configuration.ventilation_mode,
        assigned_to=configuration.assigned_to,
        name=encoded_name,
        thermal_disinfection=configuration.thermal_disinfection,
        fix_temperature=configuration.fix_temperature,
        source_path=configuration.source_path,
    )
    if validate_defaults:
        validate_holiday_values(values, configuration)
    return values


def validate_holiday_values(
    values: HolidayWriteValues,
    configuration: HolidayWriteConfiguration,
    *,
    baseline: HolidayWriteValues | None = None,
) -> None:
    """Check changes against this installation's advertised holiday contract."""
    if values.source_path != configuration.source_path:
        raise WriteValidationError("Holiday source changed")
    if configuration.dates_only:
        # P08.9: the circuits stay as they are, also none at all.
        if set(values.assigned_to) != set(configuration.assigned_to):
            raise WriteValidationError("This controller keeps the holiday settings")
    elif not values.assigned_to or not set(values.assigned_to).issubset(
        configuration.assigned_to
    ):
        raise WriteValidationError("Holiday assignments are not supported")
    for field, allowed in (
        ("heating_mode", configuration.heating_modes),
        ("dhw_mode", configuration.dhw_modes),
        ("ventilation_mode", configuration.ventilation_modes),
        ("thermal_disinfection", configuration.thermal_disinfection_modes),
    ):
        value = getattr(values, field)
        if baseline is not None and value == getattr(baseline, field):
            continue
        if (allowed and value not in allowed) or (
            not allowed and value != getattr(configuration, field)
        ):
            raise WriteValidationError("Choose an advertised holiday mode explicitly")
    value = values.fix_temperature
    if baseline is not None and value == baseline.fix_temperature:
        # S-36: also a holiday read without a fixed temperature (left out).
        return
    if value is None or not math.isfinite(value):
        raise WriteValidationError("Holiday fixed temperature must be finite")
    step = configuration.fix_temperature_step
    minimum = configuration.fix_temperature_min
    if step is not None and minimum is not None:
        steps = (value - minimum) / step
        if not math.isclose(steps, round(steps), abs_tol=1e-7):
            raise WriteValidationError(
                "Holiday temperature does not use the advertised step"
            )
    if (
        configuration.fix_temperature_min is not None
        and value < configuration.fix_temperature_min
    ) or (
        configuration.fix_temperature_max is not None
        and value > configuration.fix_temperature_max
    ):
        raise WriteValidationError(
            "Choose a holiday temperature within the advertised limits"
        )


def update_holiday_values(
    period: HolidayPeriod,
    start: date | datetime,
    end: date | datetime,
    summary: str,
    configuration: HolidayWriteConfiguration,
    timezone: tzinfo,
    *,
    change_name: bool = True,
) -> HolidayWriteValues:
    """Change calendar fields while preserving every other PointT setting."""
    current = period.write_values
    if current is None or holiday_period_id(period) is None:
        raise WriteValidationError(
            "This holiday period does not have a complete writable PointT payload"
        )
    start_value, end_value = _format_timespan(
        start, end, configuration.date_time_mode, timezone
    )
    name = current.name
    if change_name:
        name = _encode_name(summary, configuration, require_storage=True)
    return replace(
        current,
        start_date=start_value,
        end_date=end_value,
        name=name,
    )


def configure_holiday_values(
    period: HolidayPeriod,
    configuration: HolidayWriteConfiguration,
    *,
    assigned_to: list[str],
    heating_mode: str | None,
    dhw_mode: str | None,
    ventilation_mode: str | None,
    thermal_disinfection: str | None,
    fix_temperature: float | None,
) -> HolidayWriteValues:
    """Validate and apply the PointT-specific settings of one holiday.

    S-36: ``fix_temperature`` ``None`` keeps the holiday's own (also none);
    a new one needs the advertised limits when the holiday has none."""
    current = period.write_values
    if current is None or holiday_period_id(period) is None:
        raise WriteValidationError(
            "This holiday period does not have a complete writable PointT payload"
        )

    assignments = tuple(dict.fromkeys(assigned_to))
    if (
        (not assignments and not configuration.dates_only)
        or len(assignments) != len(assigned_to)
        or not set(assignments).issubset(configuration.assigned_to)
    ):
        raise WriteValidationError("Holiday assignments are not supported")

    _validate_configured_mode(
        heating_mode,
        current.heating_mode,
        configuration.heating_modes,
        "heating",
    )
    _validate_configured_mode(
        dhw_mode,
        current.dhw_mode,
        configuration.dhw_modes,
        "hot-water",
    )
    _validate_configured_mode(
        ventilation_mode,
        current.ventilation_mode,
        configuration.ventilation_modes,
        "ventilation",
    )
    _validate_configured_mode(
        thermal_disinfection,
        current.thermal_disinfection,
        configuration.thermal_disinfection_modes,
        "thermal-disinfection",
    )

    if fix_temperature is None:
        fix_temperature = current.fix_temperature
    elif not math.isfinite(fix_temperature):
        raise WriteValidationError("Holiday fixed temperature must be finite")
    elif (
        configuration.fix_temperature_min is None
        or configuration.fix_temperature_max is None
    ):
        if not _same_temperature(fix_temperature, current.fix_temperature):
            raise WriteValidationError(
                "The gateway does not advertise safe fixed-temperature limits"
            )
    elif not (
        configuration.fix_temperature_min
        <= fix_temperature
        <= configuration.fix_temperature_max
    ) and not _same_temperature(fix_temperature, current.fix_temperature):
        # PR #156: the stored value the gateway reported stays as it is (the
        # field may be hidden and unused); only a new value must fit.
        raise WriteValidationError("Holiday fixed temperature is outside its limits")

    return replace(
        current,
        assigned_to=assignments,
        heating_mode=heating_mode,
        dhw_mode=dhw_mode,
        ventilation_mode=ventilation_mode,
        thermal_disinfection=thermal_disinfection,
        fix_temperature=fix_temperature,
    )


def _same_temperature(value: float | None, other: float | None) -> bool:
    """Two fixed temperatures that are the same (both missing, or close)."""
    if value is None or other is None:
        return value is other
    return math.isclose(value, other)


def _validate_configured_mode(
    value: str | None,
    current: str | None,
    allowed: tuple[str, ...],
    field: str,
) -> None:
    if allowed:
        if value not in allowed:
            raise WriteValidationError(f"Holiday {field} mode is not supported")
        return
    if value != current:
        raise WriteValidationError(f"Holiday {field} mode is not configurable")


def _format_timespan(
    start: date | datetime,
    end: date | datetime,
    date_time_mode: str,
    timezone: tzinfo,
) -> tuple[str, str]:
    try:
        return _stored_timespan(start, end, date_time_mode, timezone)
    except OverflowError as err:
        # A time at the very end or start of the calendar (9999-12-31 in a
        # zone behind UTC) cannot even be converted.
        raise HolidayDateRangeError() from err


def _stored_timespan(
    start: date | datetime,
    end: date | datetime,
    date_time_mode: str,
    timezone: tzinfo,
) -> tuple[str, str]:
    start_is_datetime = isinstance(start, datetime)
    end_is_datetime = isinstance(end, datetime)
    if start_is_datetime != end_is_datetime:
        raise WriteValidationError("Holiday start and end must use the same type")

    if date_time_mode == "date":
        start_date = (
            _local_datetime(start, timezone).date() if start_is_datetime else start
        )
        end_date = _local_datetime(end, timezone).date() if end_is_datetime else end
        if start_is_datetime and (
            _local_datetime(start, timezone).time() != time()
            or _local_datetime(end, timezone).time() != time()
        ):
            raise HolidayAllDayOnly()
        if end_date <= start_date:
            raise HolidayTimeRangeError()
        # PointT date end values are inclusive; Home Assistant ends are exclusive.
        last_date = end_date - timedelta(days=1)
        _validate_years(start_date, last_date)
        return start_date.isoformat(), last_date.isoformat()

    if date_time_mode != "dateTime":
        raise WriteValidationError("Unsupported PointT holiday date mode")
    start_datetime = (
        _local_datetime(start, timezone)
        if start_is_datetime
        else datetime.combine(start, time(), timezone)
    )
    end_datetime = (
        _local_datetime(end, timezone)
        if end_is_datetime
        else datetime.combine(end, time(), timezone)
    )
    if end_datetime <= start_datetime:
        raise HolidayTimeRangeError()
    _validate_years(start_datetime, end_datetime)
    _validate_time_step(start_datetime, "holiday_start")
    _validate_time_step(end_datetime, "holiday_end")
    return _format_start(start_datetime), _format_end(end_datetime)


def _validate_years(start: date, end: date) -> None:
    """The stored first and last value both lie in the years a holiday list
    is read in."""
    if not (
        HOLIDAY_FIRST_YEAR <= start.year <= HOLIDAY_LAST_YEAR
        and HOLIDAY_FIRST_YEAR <= end.year <= HOLIDAY_LAST_YEAR
    ):
        raise HolidayDateRangeError()


def _validate_time_step(
    value: datetime, field: Literal["holiday_start", "holiday_end"]
) -> None:
    if value.minute % _DATE_TIME_STEP_MINUTES or value.second or value.microsecond:
        raise HolidayTimeStepError(field)


def _local_datetime(value: date | datetime, timezone: tzinfo) -> datetime:
    if not isinstance(value, datetime):
        local = datetime.combine(value, time(), timezone)
    elif value.tzinfo is None:
        local = value.replace(tzinfo=timezone)
    else:
        local = value.astimezone(timezone)

    # PointT receives wall times without an offset or fold marker. Even an
    # offset-aware calendar input must remain unambiguous after serialization.
    wall_time = local.replace(tzinfo=None)
    instants = set()
    for fold in (0, 1):
        candidate = wall_time.replace(tzinfo=timezone, fold=fold).astimezone(UTC)
        if candidate.astimezone(timezone).replace(tzinfo=None) == wall_time:
            instants.add(candidate)
    if not instants:
        raise HolidayTimeError("nonexistent")
    if len(instants) > 1:
        raise HolidayTimeError("ambiguous")
    return local


def _format_start(value: datetime) -> str:
    return value.replace(tzinfo=None).isoformat(timespec="seconds")


def _format_end(value: datetime) -> str:
    # Keep the selected day and clock time, including midnight. A real write
    # using previous-day 24:00 was read back as 23:45 instead.
    return value.replace(tzinfo=None).isoformat(timespec="seconds")


def _normalize_summary(summary: str) -> str:
    value = " ".join(summary.split())
    if not value or len(value) > 80 or not value.isprintable():
        raise WriteValidationError(
            "Holiday name must contain 1 to 80 printable characters"
        )
    return value


def _encode_name(
    summary: str,
    configuration: HolidayWriteConfiguration,
    *,
    require_storage: bool = False,
) -> str | None:
    """The name to send. R-20: an empty name is sent as an empty text where
    the gateway reports a name format (ASCII or BASE64), like the app, and
    as null without one; the gateway then uses its default name (expected,
    untested)."""
    if not summary.split():
        return encode_holiday_name("", configuration.name_codec)
    normalized = _normalize_summary(summary)
    codec = configuration.name_codec
    if codec is not None and len(normalized) > codec.maximum_length:
        raise WriteValidationError(
            f"Holiday name must not exceed {codec.maximum_length} characters"
        )
    encoded = encode_holiday_name(normalized, codec)
    if require_storage and encoded is None:
        raise HolidayNameNotStored()
    return encoded


def _canonical_write_times(values: HolidayWriteValues) -> HolidayWriteValues:
    """Read legacy 24:00 timestamps, but never send them back to the gateway."""
    changes: dict[str, str] = {}
    for field in ("start_date", "end_date"):
        value = getattr(values, field)
        if "T24:" not in value:
            continue
        if not value.endswith("T24:00:00"):
            raise WriteValidationError("Invalid legacy midnight timestamp")
        try:
            parsed = _value_datetime(value, None, end=False)
        except (ValueError, OverflowError) as err:
            raise WriteValidationError("Invalid legacy midnight timestamp") from err
        changes[field] = parsed.isoformat(timespec="seconds")
    return replace(
        values,
        start_date=changes.get("start_date", values.start_date),
        end_date=changes.get("end_date", values.end_date),
    )


def _same_creation(period: HolidayPeriod, expected: HolidayWriteValues) -> bool:
    """Recognize a duplicate even when the gateway changed the requested end."""
    actual = period.write_values
    return (
        actual is not None
        and period.start
        == _value_datetime(expected.start_date, period.start.tzinfo, end=False)
        and set(actual.assigned_to) == set(expected.assigned_to)
    )


def _period_matches_values(period: HolidayPeriod, expected: HolidayWriteValues) -> bool:
    actual = period.write_values
    if actual is None:
        return False
    return (
        period.start
        == _value_datetime(expected.start_date, period.start.tzinfo, end=False)
        and period.end
        == _value_datetime(expected.end_date, period.end.tzinfo, end=True)
        # S-36: an empty mode left out is whatever the gateway keeps.
        and expected.heating_mode in (None, actual.heating_mode)
        and expected.dhw_mode in (None, actual.dhw_mode)
        and actual.ventilation_mode == expected.ventilation_mode
        and set(actual.assigned_to) == set(expected.assigned_to)
        # R-20: no name, null and "" all stand for the default name.
        and (actual.name or None) == (expected.name or None)
        and actual.thermal_disinfection == expected.thermal_disinfection
        # S-36: a fixed temperature left out is whatever the gateway keeps.
        and (
            expected.fix_temperature is None
            or _same_temperature(actual.fix_temperature, expected.fix_temperature)
        )
    )


def _require_existing_id(
    resources: Mapping[str, Resource],
    holiday_id: int,
    fallback_timezone: tzinfo,
    timezones: Mapping[str, tzinfo | None],
) -> None:
    if not any(
        holiday_period_id(period) == holiday_id
        for period in parse_holiday_state(
            resources, fallback_timezone=fallback_timezone, timezones=timezones
        ).periods
    ):
        raise WriteValidationError(
            "Holiday ID is not present in the current PointT holiday list"
        )


def _value_datetime(value: str, timezone: tzinfo | None, *, end: bool) -> datetime:
    if len(value) == 10:
        parsed_date = date.fromisoformat(value)
        if end:
            parsed_date += timedelta(days=1)
        return datetime.combine(parsed_date, time(), timezone)
    if value.endswith("T24:00:00"):
        return datetime.combine(
            date.fromisoformat(value[:10]) + timedelta(days=1), time(), timezone
        )
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=timezone) if parsed.tzinfo is None else parsed


def holiday_resources_from_snapshots(
    snapshots: Mapping[str, object],
) -> dict[str, Resource]:
    """Extract fresh-enough holiday resources without depending on coordinator types."""
    resources: dict[str, Resource] = {}
    for path, snapshot in snapshots.items():
        if not (
            is_holiday_resource_path(path)
            or path in (HOLIDAY_TIMEZONE_PATH, SYSTEM_INFO_PATH)
        ):
            continue
        resource = getattr(snapshot, "resource", None)
        available = getattr(snapshot, "available", False)
        if (
            available
            and isinstance(resource, Resource)
            and getattr(snapshot, "freshness", "fresh") == "fresh"
        ):
            resources[path] = resource
    return resources
