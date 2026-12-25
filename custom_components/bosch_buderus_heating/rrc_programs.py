"""Lossless RRC schedules and single-write transactions for existing programs.

ZONE-13: a program selection and a switch point change go out exactly once
and are read back on the RRC schedule (1, 2, 4 and 8 seconds,
``rrc_write.RrcStructWrite``). A send that may have taken effect and is not
confirmed by then raises ``RrcWriteNotConfirmed``; the caller counts the
sends (``on_sent``) and a later regular reading may still confirm it
(``selection_shows`` and ``edit_shows``).

A switch point is ``{d, t, Th}``, optionally with an integer ``name``;
a day program may leave out ``d`` (its weekday comes from the path). Any other
key, or a ``name`` of another type, keeps the program read-only. A change is
sent as ``{d, t, Th}`` for every point of the day, and the preflight and the
read-back compare only ``(d, t, Th)``.

Reading is tolerant, writing stays strict: a minute sent as a whole number
with a decimal point (``360.0``) is taken, one outside 0 to 1439 is clamped
to that range (S-24), and any finite temperature is read (S-18). Such a
program is shown but stays read-only; a change is only offered on the
5-minute grid from 5 to 30 °C in steps of 0.5.
"""

from __future__ import annotations

import asyncio
import json
import math
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass

from . import rrc
from .pointt import (
    PointTClient,
    PointTError,
    ProtocolError,
    Resource,
    WriteValidationError,
    refusal_from,
)
from .pointt.models import JsonValue
from .rrc_write import RrcStructWrite
from .start_counters import value_shape
from .write_policies import RRC_READ_BACK_DELAYS, ContractRejected

DAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
DAY_PATHS = (
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
)
WEEK = re.compile(rf"^/programs/pg({rrc.RRC_ID})/week$")
DAY = re.compile(rf"^/programs/pg({rrc.RRC_ID})/({'|'.join(DAY_PATHS)})$")
# The keys of a switch point. ``name`` is optional and must be an
# integer; it is not part of a change and not compared.
POINT_KEYS = frozenset({"d", "t", "Th"})
OPTIONAL_POINT_KEYS: dict[str, type] = {"name": int}


# S-24: the minutes of a day; a minute read outside is clamped into it.
FIRST_MINUTE = 0
LAST_MINUTE = 1439


def read_minute(value: object) -> tuple[int, tuple[str, ...]] | None:
    """The minute of a switch point as read, with the reasons it is only
    readable (``minute_not_integer`` for a whole number with a decimal
    point, ``minute_clamped`` for one outside 0 to 1439); None for anything
    that is no whole number."""
    issues: tuple[str, ...] = ()
    if type(value) is int:
        minute = value
    elif isinstance(value, float) and math.isfinite(value) and value.is_integer():
        minute, issues = int(value), ("minute_not_integer",)
    else:
        return None
    if not FIRST_MINUTE <= minute <= LAST_MINUTE:
        minute = min(max(minute, FIRST_MINUTE), LAST_MINUTE)
        issues = (*issues, "minute_clamped")
    return minute, issues


def _readable_temperature(value: object) -> bool:
    """S-18: any finite number is read; editing checks its own range."""
    return (
        not isinstance(value, bool)
        and isinstance(value, int | float)
        and math.isfinite(value)
    )


@dataclass(frozen=True, slots=True)
class SwitchPoint:
    day: str
    minute: int
    temperature: float


@dataclass(frozen=True, slots=True)
class Schedule:
    """Retain the complete value, including unrecognized fields and order."""

    path: str
    points: tuple[SwitchPoint, ...]
    raw_value: str
    editable: bool

    def encode(self) -> list[JsonValue]:
        """Round-trip the original array without silently dropping fields."""
        value: list[JsonValue] = json.loads(self.raw_value)
        return value

    def day_points(self, day: str) -> tuple[SwitchPoint, ...]:
        """The ``(d, t, Th)`` projection of one day, in reading order."""
        return tuple(point for point in self.points if point.day == day)


def _point_key_issue(item: Mapping[str, object]) -> str | None:
    """``extra_key`` for a key outside the allowed set, ``optional_key_type``
    for an allowed optional key of another type; ``None`` otherwise."""
    issue: str | None = None
    for key, value in item.items():
        if key in POINT_KEYS:
            continue
        kind = OPTIONAL_POINT_KEYS.get(key)
        if kind is None:
            return "extra_key"
        if isinstance(value, bool) or not isinstance(value, kind):
            issue = "optional_key_type"
    return issue


def parse_schedule(resource: Resource) -> Schedule | None:
    day_match = DAY.fullmatch(resource.path)
    # #113 (RRC-07): a single day is typed ``dayProgram`` with the same
    # switch points as the week; a hardware confirmation is pending. A week
    # stays ``weekProgram`` only.
    types = {"weekProgram", "dayProgram"} if day_match else {"weekProgram"}
    if (
        not (WEEK.fullmatch(resource.path) or day_match)
        or resource.metadata.resource_type not in types
        or not rrc.available(resource)
        or resource.references
        or resource.has_values
        or not resource.has_value
        or not isinstance(resource.value, list)
        or len(resource.value) > 512
    ):
        return None
    points: list[SwitchPoint] = []
    editable = resource.metadata.writable and not resource.unknown_fields
    last: dict[str, int] = {}
    path_day = DAYS[DAY_PATHS.index(day_match[2])] if day_match else None
    for item in resource.value:
        if not isinstance(item, dict):
            return None
        temperature = item.get("Th")
        read = read_minute(item.get("t"))
        # A day program may leave out the weekday; the path names it.
        day = item.get("d") if "d" in item or path_day is None else path_day
        if (
            not isinstance(day, str)
            or day not in DAYS
            or read is None
            or not _readable_temperature(temperature)
            or (path_day is not None and day != path_day)
        ):
            return None
        assert isinstance(temperature, int | float)
        minute, minute_issues = read
        if (
            minute_issues
            or _point_key_issue(item) is not None
            or minute <= last.get(day, -1)
            or minute % 5
            or not 5 <= temperature <= 30
            or not float(temperature * 2).is_integer()
        ):
            editable = False
        last[day] = minute
        points.append(SwitchPoint(day, minute, float(temperature)))
    return Schedule(
        resource.path,
        tuple(points),
        json.dumps(resource.value, ensure_ascii=True, allow_nan=False, sort_keys=True),
        editable,
    )


# R4 (T4): the reasons a program is not read or not editable, as stable
# tokens. ``parse_schedule`` decides; these only name why (diagnostics).
SHAPE_ISSUES = (
    "not_a_program",
    "type_unexpected",
    "not_available",
    "has_references",
    "has_values",
    "no_value",
    "not_a_list",
    "too_many_points",
    "point_not_object",
    "day_missing_d",
    "day_invalid",
    "day_mismatch",
    "minute_invalid",
    "temperature_invalid",
)
EDIT_ISSUES = (
    "not_writable",
    "unknown_fields",
    "extra_key",
    "optional_key_type",
    "minute_not_integer",
    "minute_clamped",
    "unsorted",
    "off_grid_minute",
    "temperature_range",
    "temperature_grid",
)


def schedule_issues(resource: Resource) -> tuple[str, ...]:
    """Why ``parse_schedule`` rejects a program or marks it read-only.

    Empty for an editable program. A rejected shape names its first
    rejecting reason (the parser stops there too) after the read-only
    reasons found up to that point; an accepted one names every reason.
    Tokens only, never values (R4, T4).
    """
    day_match = DAY.fullmatch(resource.path)
    if not (WEEK.fullmatch(resource.path) or day_match):
        return ("not_a_program",)
    types = {"weekProgram", "dayProgram"} if day_match else {"weekProgram"}
    for failed, token in (
        (resource.metadata.resource_type not in types, "type_unexpected"),
        (not rrc.available(resource), "not_available"),
        (bool(resource.references), "has_references"),
        (resource.has_values, "has_values"),
        (not resource.has_value, "no_value"),
        (not isinstance(resource.value, list), "not_a_list"),
    ):
        if failed:
            return (token,)
    assert isinstance(resource.value, list)
    if len(resource.value) > 512:
        return ("too_many_points",)
    found: set[str] = set()
    if not resource.metadata.writable:
        found.add("not_writable")
    if resource.unknown_fields:
        found.add("unknown_fields")
    last: dict[str, int] = {}
    path_day = DAYS[DAY_PATHS.index(day_match[2])] if day_match else None
    for item in resource.value:
        if not isinstance(item, dict):
            return (*_ordered(found), "point_not_object")
        temperature = item.get("Th")
        read = read_minute(item.get("t"))
        day = item.get("d") if "d" in item or path_day is None else path_day
        shape = (
            "day_missing_d"
            if "d" not in item and path_day is None
            else "day_invalid"
            if not isinstance(day, str) or day not in DAYS
            else "day_mismatch"
            if path_day is not None and day != path_day
            else "minute_invalid"
            if read is None
            else "temperature_invalid"
            if not _readable_temperature(temperature)
            else None
        )
        if shape is not None:
            return (*_ordered(found), shape)
        assert isinstance(day, str) and read is not None
        assert isinstance(temperature, int | float)
        minute, minute_issues = read
        found.update(minute_issues)
        if (key_issue := _point_key_issue(item)) is not None:
            found.add(key_issue)
        if minute <= last.get(day, -1):
            found.add("unsorted")
        if minute % 5:
            found.add("off_grid_minute")
        if not 5 <= temperature <= 30:
            found.add("temperature_range")
        if not float(temperature * 2).is_integer():
            found.add("temperature_grid")
        last[day] = minute
    return _ordered(found)


def _ordered(found: set[str]) -> tuple[str, ...]:
    return tuple(token for token in EDIT_ISSUES if token in found)


MAX_POINT_SHAPES = 4


def point_shapes(resource: Resource) -> tuple[str, ...]:
    """The distinct forms of a program's switch points for the
    diagnostics: key names and value types only, never a value.

    At most ``MAX_POINT_SHAPES`` forms, then ``"more"``; empty when the value
    is not a list.
    """
    if not (DAY.fullmatch(resource.path) or WEEK.fullmatch(resource.path)) or not (
        isinstance(resource.value, list)
    ):
        return ()
    shapes = sorted({value_shape(item) for item in resource.value[:512]})
    if len(shapes) > MAX_POINT_SHAPES:
        return (*shapes[:MAX_POINT_SHAPES], "more")
    return tuple(shapes)


def edit_point(
    schedule: Schedule, index: int, minute: int, temperature: float
) -> list[JsonValue]:
    """Change one existing point; do not infer device limits for new points."""
    if (
        not schedule.editable
        or type(index) is not int
        or not 0 <= index < len(schedule.points)
        or type(minute) is not int
        or not 0 <= minute < 1440
        or minute % 5
        or isinstance(temperature, bool)
        or not isinstance(temperature, int | float)
        or not math.isfinite(temperature)
        or not 5 <= temperature <= 30
        or not float(temperature * 2).is_integer()
    ):
        raise WriteValidationError("Unsupported RRC schedule change")
    original = schedule.points[index]
    if any(
        point.day == original.day and point.minute == minute and position != index
        for position, point in enumerate(schedule.points)
    ):
        raise WriteValidationError("A switch point already exists at this time")
    # Every point of the day as ``{d, t, Th}``; an optional ``name``
    # is not sent. Unchanged points keep the temperature as read.
    day_points: list[JsonValue] = []
    for position, item in enumerate(schedule.encode()):
        point = schedule.points[position]
        if point.day != original.day or not isinstance(item, dict):
            continue
        reading = item.get("Th")
        assert isinstance(reading, int | float)  # checked by the parser
        day_points.append(
            {"d": point.day, "t": minute, "Th": temperature}
            if position == index
            else {"d": point.day, "t": point.minute, "Th": reading}
        )
    # All entries have already passed the integer-minute parser.
    day_points.sort(key=_minute_of)
    return day_points


# TP-17: the most switch points a day may have. A fixed limit, not reported
# by the controller; never more.
APP_MAX_POINTS_PER_DAY = 6


def _valid_point(minute: object, temperature: object) -> bool:
    return (
        type(minute) is int
        and 0 <= minute < 1440
        and minute % 5 == 0
        and not isinstance(temperature, bool)
        and isinstance(temperature, int | float)
        and math.isfinite(temperature)
        and 5 <= temperature <= 30
        and float(temperature * 2).is_integer()
    )


def day_body(
    schedule: Schedule, day: str, points: list[tuple[int, float]]
) -> list[JsonValue]:
    """TP-17: the new points of one day as ``{d, t, Th}``, sorted.

    At most ``APP_MAX_POINTS_PER_DAY`` points, each on the 5-minute grid
    from 5 to 30 °C in steps of 0.5, no two at the same time. P07.2: a day
    may be left without points, like the app (``{"value": []}``); what the
    controller does on such a day is not confirmed. A point as read keeps
    its temperature as read; ``name`` is never sent.
    """
    if not schedule.editable or day not in DAYS:
        raise WriteValidationError("Unsupported RRC schedule change")
    if len(points) > APP_MAX_POINTS_PER_DAY:
        raise ContractRejected("rrc_point_limit")
    if any(not _valid_point(minute, temperature) for minute, temperature in points):
        raise WriteValidationError("Unsupported RRC schedule change")
    minutes = [minute for minute, _temperature in points]
    if len(set(minutes)) != len(minutes):
        raise ContractRejected("rrc_point_duplicate")
    read: dict[tuple[int, float], JsonValue] = {}
    for position, item in enumerate(schedule.encode()):
        point = schedule.points[position]
        if point.day == day and isinstance(item, dict):
            read[(point.minute, point.temperature)] = item.get("Th")
    body: list[JsonValue] = [
        {
            "d": day,
            "t": minute,
            "Th": read.get((minute, float(temperature)), temperature),
        }
        for minute, temperature in points
    ]
    body.sort(key=_minute_of)
    return body


def day_change(
    schedule: Schedule,
    day: str,
    *,
    add: tuple[int, float] | None = None,
    delete: int | Iterable[int] | None = None,
) -> list[tuple[int, float]]:
    """TP-17: the points of ``day`` with one point added, or one or several
    deleted (P07.2; ``delete`` holds indexes in ``schedule.points``)."""
    deleted = (
        frozenset()
        if delete is None
        else frozenset((delete,))
        if isinstance(delete, int)
        else frozenset(delete)
    )
    if any(
        type(index) is not int
        or not 0 <= index < len(schedule.points)
        or schedule.points[index].day != day
        for index in deleted
    ):
        raise WriteValidationError("Unsupported RRC schedule change")
    points = [
        (point.minute, point.temperature)
        for position, point in enumerate(schedule.points)
        if point.day == day and position not in deleted
    ]
    if add is not None:
        if len(points) >= APP_MAX_POINTS_PER_DAY:
            raise ContractRejected("rrc_point_limit")
        points.append(add)
    return points


def sorted_week(points: Iterable[SwitchPoint]) -> tuple[SwitchPoint, ...]:
    """The points of a week by weekday (Monday first) and time."""
    return tuple(
        sorted(points, key=lambda point: (DAYS.index(point.day), point.minute))
    )


# P07.8: the difference to the week's first switch point from which the
# dialog points out a large setback with a heat pump. N-15: every point is
# compared with the first one (the app compares only the second point).
SETBACK_NOTE_KELVIN = 2.0


def setback_note(points: Iterable[SwitchPoint], heat_pump: bool) -> bool:
    """P07.8: whether a heat pump alone (``heat_pump``) gets the efficiency
    note: a switch point differs from the week's first one (Monday first,
    then by time) by 2 K or more. Always against the first point, never
    against the one before."""
    week = sorted_week(points)
    if not heat_pump or not week:
        return False
    first = week[0].temperature
    return any(abs(point.temperature - first) >= SETBACK_NOTE_KELVIN for point in week)


def copy_day(
    schedule: Schedule, source: str, targets: Iterable[str]
) -> tuple[SwitchPoint, ...]:
    """P07.3: the week with the points of each target day replaced by those
    of ``source``, like the app; an empty source day empties the targets."""
    chosen = frozenset(targets)
    if (
        not schedule.editable
        or source not in DAYS
        or not chosen
        or any(day not in DAYS or day == source for day in chosen)
    ):
        raise WriteValidationError("Unsupported RRC schedule change")
    copied = schedule.day_points(source)
    return sorted_week(
        (
            *(point for point in schedule.points if point.day not in chosen),
            *(
                SwitchPoint(day, point.minute, point.temperature)
                for day in chosen
                for point in copied
            ),
        )
    )


def week_body(schedule: Schedule, points: Iterable[SwitchPoint]) -> list[JsonValue]:
    """P07.3: the whole week as ``{d, t, Th}``, sorted by day and time,
    without ``name``; a point as read keeps its temperature as read.

    The rules of a day hold for every day: at most
    ``APP_MAX_POINTS_PER_DAY`` points on the 5-minute grid from 5 to 30 °C
    in steps of 0.5, no two at the same time.
    """
    if not schedule.editable:
        raise WriteValidationError("Unsupported RRC schedule change")
    week = sorted_week(points)
    read: dict[tuple[str, int, float], JsonValue] = {}
    for position, item in enumerate(schedule.encode()):
        point = schedule.points[position]
        if isinstance(item, dict):
            read[(point.day, point.minute, point.temperature)] = item.get("Th")
    body: list[JsonValue] = []
    for day in DAYS:
        own = [point for point in week if point.day == day]
        if len(own) > APP_MAX_POINTS_PER_DAY:
            raise ContractRejected("rrc_point_limit")
        minutes = [point.minute for point in own]
        if len(set(minutes)) != len(minutes):
            raise ContractRejected("rrc_point_duplicate")
        for point in own:
            if not _valid_point(point.minute, point.temperature):
                raise WriteValidationError("Unsupported RRC schedule change")
            body.append(
                {
                    "d": day,
                    "t": point.minute,
                    "Th": read.get(
                        (day, point.minute, point.temperature), point.temperature
                    ),
                }
            )
    return body


def week_shows(path: str, desired: Iterable[SwitchPoint]) -> Callable[[Resource], bool]:
    """Whether a later reading of the week shows exactly ``desired``
    (compared as ``(d, t, Th)``, in any order)."""
    wanted = sorted_week(desired)

    def shows(resource: Resource) -> bool:
        parsed = parse_schedule(resource) if resource.path == path else None
        return parsed is not None and sorted_week(parsed.points) == wanted

    return shows


def day_shows(
    path: str, day: str, desired: tuple[SwitchPoint, ...]
) -> Callable[[Resource], bool]:
    """Whether a later reading of the week shows ``desired`` for ``day``."""

    def shows(resource: Resource) -> bool:
        return resource.path == path and _day_of(resource, day) == desired

    return shows


def _minute_of(item: JsonValue) -> int:
    assert isinstance(item, dict) and type(item["t"]) is int
    return item["t"]


def projection(points: list[JsonValue]) -> tuple[SwitchPoint, ...]:
    """The ``(d, t, Th)`` of a change built by ``edit_point``."""
    result: list[SwitchPoint] = []
    for item in points:
        assert isinstance(item, dict)
        day, minute, temperature = item["d"], item["t"], item["Th"]
        assert isinstance(day, str) and type(minute) is int
        assert isinstance(temperature, int | float)
        result.append(SwitchPoint(day, minute, float(temperature)))
    return tuple(result)


def selection_issue(resource: Resource, programs: Resource | None) -> str | None:
    """Why a program selection is not offered for a zone, or ``None``.

    The reasons are stable tokens for diagnostics (#113, RRC-02).
    """
    if rrc.scalar_field(resource.path) != "clockProgram":
        return "not_a_program_selection"
    if rrc.scalar_value(resource) is None:
        return "reading_invalid"
    if not resource.metadata.writable:
        return "selection_not_writable"
    if programs is None or programs.path != rrc.PROGRAM_LIST:
        return "program_list_missing"
    if (issue := rrc.list_issue(programs)) is not None:
        return f"program_list_invalid_{issue}"
    if not rrc.listed_ids(programs):
        return "program_list_empty"
    return None


# P07.7: the selection that detaches a zone from every heating schedule.
NO_PROGRAM = 0


def detach_offered(resource: Resource) -> bool:
    """P07.7: whether a zone can be detached from its schedule with 0, like
    the app: the controller reports the selection writable without a
    ``minValue`` or with one of 0 or less (S-26: only a reported minimum
    above 0 leaves it out), or the zone reads 0 already (then choosing it
    again sends nothing)."""
    minimum = resource.metadata.minimum
    return rrc.scalar_value(resource) == NO_PROGRAM or (
        resource.metadata.writable and (minimum is None or minimum <= NO_PROGRAM)
    )


def selection_options(resource: Resource, programs: Resource | None) -> tuple[int, ...]:
    """The listed program IDs and, where offered (P07.7), 0 last."""
    if selection_issue(resource, programs) is not None or programs is None:
        return ()
    listed = rrc.listed_ids(programs) or ()
    if detach_offered(resource) and NO_PROGRAM not in listed:
        return (*listed, NO_PROGRAM)
    return listed


def program_names(
    programs: Resource | None, names: Mapping[int, Resource | None] | None = None
) -> dict[int, str]:
    """#113 (RRC-05): the readable name of each listed program.

    The list entry's name comes first, then a known ``/programs/pgN/name``.
    Both are usually Base64 and are decoded like zone names. A program without
    a usable name has no entry; its ID stays the option.
    """
    if programs is None or not (identifiers := rrc.listed_ids(programs)):
        return {}
    assert isinstance(programs.value, list)  # checked by listed_ids
    listed = {
        item["id"]: item.get("name")
        for item in programs.value
        if isinstance(item, dict)
    }
    result: dict[int, str] = {}
    for identifier in identifiers:
        named = rrc.display_name(listed.get(identifier))
        if named is None and names is not None:
            resource = names.get(identifier)
            if (
                resource is not None
                and resource.path == f"/programs/pg{identifier}/name"
                and resource.metadata.resource_type == "stringValue"
                and rrc.available(resource)
                and resource.has_value
            ):
                named = rrc.display_name(resource.value)
        if named is not None:
            result[identifier] = named
    return result


def selection_shows(path: str, program: int) -> Callable[[Resource], bool]:
    """Whether a later reading of ``path`` shows the selected program."""

    def shows(resource: Resource) -> bool:
        return resource.path == path and rrc.scalar_value(resource) == program

    return shows


def _day_of(resource: Resource, day: str) -> tuple[SwitchPoint, ...] | None:
    parsed = parse_schedule(resource)
    if parsed is None:
        return None
    return parsed.day_points(day)


def edit_shows(
    expected: Resource, index: int, minute: int, temperature: float
) -> Callable[[Resource], bool] | None:
    """Whether a later reading of the week shows a switch point change;
    ``None`` for a change that is refused anyway."""
    original = parse_schedule(expected)
    if original is None:
        return None
    try:
        desired = projection(edit_point(original, index, minute, temperature))
    except WriteValidationError:
        return None
    day = original.points[index].day

    def shows(resource: Resource) -> bool:
        return resource.path == expected.path and _day_of(resource, day) == desired

    return shows


class RrcProgramService:
    """Fresh preflight, one PUT, bounded read-back, no guessed program IDs."""

    def __init__(
        self,
        client: PointTClient,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        delays: tuple[float, ...] = RRC_READ_BACK_DELAYS,
    ) -> None:
        self.client = client
        self.sleep = sleep
        self.delays = delays

    def _writer(self) -> RrcStructWrite:
        # ``sleep`` may be replaced after construction (tests).
        return RrcStructWrite(sleep=self.sleep, delays=self.delays)

    async def select(
        self,
        gateway_id: str,
        path: str,
        program: int,
        *,
        on_sent: Callable[[], None] | None = None,
    ) -> tuple[Resource, ...]:
        if rrc.scalar_field(path) != "clockProgram" or type(program) is not int:
            raise WriteValidationError("Invalid RRC program selection")
        programs = await self.client.get_resource(gateway_id, rrc.PROGRAM_LIST)
        current = await self.client.get_resource(gateway_id, path)
        if current.path != path or program not in selection_options(current, programs):
            raise WriteValidationError("RRC program is no longer offered")
        if rrc.scalar_value(current) == program:
            return programs, current
        shows = selection_shows(path, program)

        async def preflight() -> None:
            return None

        async def send(_state: None) -> None:
            # The program number is a float on the wire, as the controller
            # reports it (``floatValue``); 0 detaches the zone (P07.7).
            await self.client.put_resource_value(gateway_id, path, float(program))

        async def confirm(_state: None) -> tuple[Resource, ...] | None:
            confirmed = await self.client.get_resource(gateway_id, path)
            return (programs, confirmed) if shows(confirmed) else None

        return await _refused(
            self._writer().async_write(
                preflight=preflight, send=send, confirm=confirm, on_sent=on_sent
            )
        )

    async def edit(
        self,
        gateway_id: str,
        expected: Resource,
        index: int,
        minute: int,
        temperature: float,
        *,
        on_sent: Callable[[], None] | None = None,
    ) -> tuple[Resource, ...]:
        original = parse_schedule(expected)
        if original is None or WEEK.fullmatch(expected.path) is None:
            raise WriteValidationError("Unsupported RRC week")
        body = edit_point(original, index, minute, temperature)
        return await self._write_day(
            gateway_id, expected, original, original.points[index].day, body, on_sent
        )

    async def write_day(
        self,
        gateway_id: str,
        expected: Resource,
        day: str,
        points: list[tuple[int, float]],
        *,
        on_sent: Callable[[], None] | None = None,
    ) -> tuple[Resource, ...]:
        """TP-17: write one day with points added or deleted, once."""
        original = parse_schedule(expected)
        if original is None or WEEK.fullmatch(expected.path) is None:
            raise WriteValidationError("Unsupported RRC week")
        body = day_body(original, day, points)
        return await self._write_day(gateway_id, expected, original, day, body, on_sent)

    async def write_week(
        self,
        gateway_id: str,
        expected: Resource,
        points: Iterable[SwitchPoint],
        *,
        on_sent: Callable[[], None] | None = None,
    ) -> tuple[Resource, ...]:
        """P07.3: write the whole week once (``PUT /programs/pgN/week``),
        like the app when a day is copied to other days.

        The week is read fresh and must still show what was shown, so a
        change made in the app to any day is never overwritten. One PUT,
        read-back of the week, never a second PUT.
        """
        original = parse_schedule(expected)
        if original is None or WEEK.fullmatch(expected.path) is None:
            raise WriteValidationError("Unsupported RRC week")
        body = week_body(original, points)
        shows = week_shows(expected.path, projection(body))
        current_week = await self.client.get_resource(gateway_id, expected.path)
        current = parse_schedule(current_week)
        if (
            current is None
            or current_week.path != expected.path
            or not current.editable
            or current.points != original.points
        ):
            raise WriteValidationError("RRC schedule changed; reopen the schedule")
        if shows(current_week):
            return (current_week,)

        async def preflight() -> None:
            return None

        async def send(_state: None) -> None:
            try:
                await self.client.put_resource_value(gateway_id, expected.path, body)
            except ProtocolError:
                # Accepted (2xx) with an answer that cannot be read: only the
                # read-back tells whether the week was stored.
                return

        async def confirm(_state: None) -> tuple[Resource, ...] | None:
            confirmed = await self.client.get_resource(gateway_id, expected.path)
            return (confirmed,) if shows(confirmed) else None

        return await _refused(
            self._writer().async_write(
                preflight=preflight, send=send, confirm=confirm, on_sent=on_sent
            )
        )

    async def _write_day(
        self,
        gateway_id: str,
        expected: Resource,
        original: Schedule,
        day: str,
        body: list[JsonValue],
        on_sent: Callable[[], None] | None,
    ) -> tuple[Resource, ...]:
        desired = projection(body)
        day_path = expected.path.removesuffix("week") + DAY_PATHS[DAYS.index(day)]
        current_week = await self.client.get_resource(gateway_id, expected.path)
        current = parse_schedule(current_week)
        # Compared as ``(d, t, Th)``; an optional ``name`` is ignored.
        if (
            current is None
            or current_week.path != expected.path
            or not current.editable
            or current.points != original.points
        ):
            raise WriteValidationError("RRC schedule changed; reopen the schedule")
        day_resource = await self.client.get_resource(gateway_id, day_path)
        current_day = parse_schedule(day_resource)
        expected_day = original.day_points(day)
        if (
            current_day is None
            or day_resource.path != day_path
            or not current_day.editable
            or current_day.points != expected_day
        ):
            raise WriteValidationError("RRC day changed or is not writable")
        if desired == expected_day:
            return (current_week,)

        async def preflight() -> None:
            return None

        async def send(_state: None) -> None:
            try:
                await self.client.put_resource_value(gateway_id, day_path, body)
            except ProtocolError:
                # Accepted (2xx) with an answer that cannot be read: only the
                # read-back tells whether the day was stored.
                return

        async def confirm(_state: None) -> tuple[Resource, ...] | None:
            confirmed = await self.client.get_resource(gateway_id, expected.path)
            # Other days may legitimately have changed meanwhile.
            if confirmed.path == expected.path and _day_of(confirmed, day) == desired:
                return (confirmed,)
            return None

        return await _refused(
            self._writer().async_write(
                preflight=preflight, send=send, confirm=confirm, on_sent=on_sent
            )
        )


async def _refused[R](write: Awaitable[R]) -> R:
    """P03.3: a write the cloud refused (HTTP 4xx) as ``WriteRefused``;
    nothing changed, nothing is read back or sent again."""
    try:
        return await write
    except PointTError as err:
        if (refused := refusal_from(err)) is not None:
            raise refused from err
        raise
