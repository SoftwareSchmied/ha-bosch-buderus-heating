"""Phase 9, time programs: reading and writing the weekly programs.

F-01/R-06 (the hot water program of a CAN system: one segment a day, read
and written like the app), S-05 (a repeated point of the further kinds),
S-06/S-09 (the program type), S-12 (hot water temperatures), S-31/S-34
(more points than reported), S-37 (an unknown weekday) and R-21 (time
raster 0). Every value is synthetic; expected, untested on a real
installation.
"""

from __future__ import annotations

import copy
from typing import Any
from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating.pointt import (
    RateLimited,
    Resource,
    WriteNotConfirmed,
    WriteRefused,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.switch_program_edit import (
    edit_issue,
    editable_program,
    encode_body,
    mode_text,
    program_mode_issue,
    segment_pair,
    week_issue,
    wire_week,
)
from custom_components.bosch_buderus_heating.switch_program_sensor import (
    attributes,
    sensor_kind,
    state,
)
from custom_components.bosch_buderus_heating.switch_program_service import (
    SwitchProgramService,
)
from custom_components.bosch_buderus_heating.switch_programs import (
    SwitchPoint,
    assess_switch_program,
    segment_day,
)
from custom_components.bosch_buderus_heating.write_policies import ContractRejected
from tests import test_dynamic_controls
from tests.helpers.write_contract import TIMEOUT, write_error
from tests.program_kind_helpers import CountingGateway, payloads, resource

CAN = "/dhwCircuits/dhw1/dhwTimePrograms/A"
DAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
WORKDAY = ((360, "comfort"), (1320, "eco"))
# The week as read: Monday to Friday 06:00-22:00, Saturday 08:00-23:00,
# Sunday without a segment (both times 0, start level first).
WEEK: dict[str, tuple[tuple[int, str], ...]] = {
    **{day: WORKDAY for day in DAYS[:5]},
    "Sa": ((480, "comfort"), (1380, "eco")),
    "Su": ((0, "comfort"), (0, "eco")),
}


def can_item(
    week: dict[str, tuple[tuple[int, str], ...]] | None = None, **fields: Any
) -> dict[str, Any]:
    item: dict[str, Any] = {
        "id": CAN,
        "type": "switchProgram",
        "writeable": 1,
        "maxNbOfSwitchPoints": 14,
        "maxNbOfSwitchPointsPerDay": 2,
        "switchPointTimeRaster": 15,
        "switchPoints": [
            {"dayOfWeek": day, "setpoint": level, "time": minute}
            for day, points in (week or WEEK).items()
            for minute, level in points
        ],
    }
    for key, value in fields.items():
        if value is ...:
            item.pop(key, None)
        else:
            item[key] = value
    return item


def can(week=None, **fields) -> Resource:
    return resource(can_item(week, **fields))


def labels(points) -> list[str]:
    return [point.label for point in points]


# --- F-01: reading ----------------------------------------------------------------


def test_a_can_day_runs_on_the_end_level_outside_its_segment():
    assessment = assess_switch_program(can())
    assert assessment.supported and assessment.read_only is None
    assert assessment.segments and not assessment.carry_over
    # Before the start and from the end on: the level of the end point.
    assert assessment.active_level(0, 5 * 60) == "eco"
    assert assessment.active_level(0, 6 * 60) == "comfort"
    assert assessment.active_level(0, 21 * 60 + 59) == "comfort"
    assert assessment.active_level(0, 22 * 60) == "eco"
    # The same time twice: all day on the end level (no repeated point rule).
    assert assessment.active_level(6, 0) == "eco"
    assert assessment.active_level(6, 12 * 60) == "eco"
    schedule = assessment.schedule()
    assert schedule["Mo"] == ["00:00 eco", "06:00 comfort", "22:00 eco"]
    assert schedule["Su"] == ["00:00 eco"]
    assert "duplicate_switch_point" not in assessment.notes
    # The points as read stay, in their order, for writing them back.
    assert labels(assessment.raw_points)[-2:] == ["00:00 comfort", "00:00 eco"]
    assert len(assessment.raw_points) == 14


def test_a_can_sensor_shows_the_level_before_the_segment():
    assessment = assess_switch_program(can())
    kind = sensor_kind(can())
    assert kind.translation_key == "legacy_bus_dhw_switch_program"
    assert state(assessment, kind.numeric, 0, 3 * 60) == "eco"
    assert state(assessment, kind.numeric, 5, 9 * 60) == "comfort"
    shown = attributes(can(), {}, kind.numeric, 0, 600)
    assert shown is not None
    assert shown["switch_points"]["Mo"] == ["00:00 eco", "06:00 comfort", "22:00 eco"]


@pytest.mark.parametrize(
    ("pair", "expected"),
    [
        (
            ((360, "comfort"), (1320, "eco")),
            ["00:00 eco", "06:00 comfort", "22:00 eco"],
        ),
        # A segment from 00:00 on.
        (((0, "comfort"), (480, "eco")), ["00:00 comfort", "08:00 eco"]),
        # A segment up to 24:00.
        (((360, "comfort"), (1440, "eco")), ["00:00 eco", "06:00 comfort"]),
        # Equal times: no segment, all day on the end level.
        (((600, "comfort"), (600, "eco")), ["00:00 eco"]),
        # Both points on one level: one point.
        (((360, "eco"), (1320, "eco")), ["00:00 eco"]),
    ],
)
def test_one_can_day(pair, expected):
    start, end = (SwitchPoint(0, minute, level) for minute, level in pair)
    assert labels(segment_day(0, start, end)) == expected
    assessment = assess_switch_program(can({**WEEK, "Mo": pair}))
    assert assessment.read_only is None
    assert assessment.schedule()["Mo"] == expected


@pytest.mark.parametrize(
    "day",
    [
        ((360, "comfort"),),
        ((360, "comfort"), (600, "eco"), (900, "comfort")),
        # The start after the end.
        ((1320, "eco"), (360, "comfort")),
        (),
    ],
)
def test_a_can_day_of_another_shape_is_shown_only(day):
    assessment = assess_switch_program(can({**WEEK, "Mo": day}))
    assert assessment.supported
    assert assessment.read_only == "segment_day_shape"
    # Shown as read, without a level before its first point.
    assert assessment.active_level(0, 0) is None or day[0][0] == 0
    assert edit_issue(can({**WEEK, "Mo": day}), {}) == "segment_day_shape"


def test_the_next_can_switch_skips_a_midnight_without_change():
    assessment = assess_switch_program(can())
    # Monday 23:00, eco until Tuesday 06:00: the midnight point is no switch.
    assert assessment.next_switch_in_minutes(0, 23 * 60) == 7 * 60
    # Saturday 23:30: eco until Monday 06:00 (Sunday all day eco).
    assert assessment.next_switch_in_minutes(5, 23 * 60 + 30) == 30 + 24 * 60 + 6 * 60
    flat = assess_switch_program(can({day: ((0, "eco"), (0, "eco")) for day in DAYS}))
    assert flat.next_switch_in_minutes(0, 0) is None


def test_can_temperatures_are_shown_only():
    """S-12 also for the CAN program: numbers are temperatures, shown only."""
    week = {**WEEK, "Mo": ((360, "55.0"), (1320, "45.0"))}
    assessment = assess_switch_program(can({day: week["Mo"] for day in DAYS}))
    assert assessment.supported and assessment.value_type == "absolute"
    assert assessment.read_only == "dhw_temperature_points"
    assert assessment.active_level(0, 300) == "45.0"
    mixed = assess_switch_program(can(week))
    assert mixed.value_type == "mixed"
    assert mixed.read_only == "dhw_temperature_points"


# --- R-06: writing ----------------------------------------------------------------


def test_a_can_program_with_limits_is_editable():
    program = editable_program(can(), {})
    assert program is not None and program.segments
    assert program.levels == ("eco", "comfort")
    assert program.max_switch_points_per_day == 3
    assert program.keep_days == frozenset(range(7))
    assert edit_issue(can(writeable=0), {}) == "not_writable"
    assert edit_issue(can(maxNbOfSwitchPoints=...), {}) == "program_limits_missing"
    # More points than the gateway reports: shown only.
    assert edit_issue(can(maxNbOfSwitchPointsPerDay=1), {}) == "program_over_limit"


def _week(program, **days: tuple[tuple[int, str], ...]):
    result = [point for point in program.points if DAYS[point.day] not in days]
    for name, points in days.items():
        result += [
            SwitchPoint(DAYS.index(name), minute, level) for minute, level in points
        ]
    return tuple(result)


def test_a_can_week_is_written_as_two_points_a_day_and_unchanged_days_as_read():
    program = editable_program(can(), {})
    assert program is not None
    # Unchanged: exactly as read, Sunday included (start level first).
    assert encode_body(program.points, program) == can_item()["switchPoints"]
    week = _week(
        program,
        # A shorter segment.
        Mo=((0, "eco"), (420, "comfort"), (1260, "eco")),
        # The segment deleted: both times 00:00, the start level as read.
        Tu=((0, "eco"),),
        # A segment from 00:00 on.
        We=((0, "comfort"), (600, "eco")),
        # All day comfort.
        Th=((0, "comfort"),),
    )
    assert week_issue(week, program) is None
    body = encode_body(wire_week(CAN, week), program)
    by_day = {
        day: [
            (item["time"], item["setpoint"])
            for item in body
            if item["dayOfWeek"] == day
        ]
        for day in DAYS
    }
    assert by_day["Mo"] == [(420, "comfort"), (1260, "eco")]
    assert by_day["Tu"] == [(0, "comfort"), (0, "eco")]
    assert by_day["We"] == [(0, "comfort"), (600, "eco")]
    assert by_day["Th"] == [(0, "comfort"), (0, "comfort")]
    assert by_day["Fr"] == list(WORKDAY)
    assert by_day["Su"] == [(0, "comfort"), (0, "eco")]
    assert len(body) == 14
    # Read back, the written week runs as shown.
    written = can_item()
    written["switchPoints"] = body
    assert wire_week(CAN, assess_switch_program(resource(written)).points) == (
        wire_week(CAN, week)
    )


def test_days_of_another_written_form_stay_exactly_as_read():
    """R-06: a day that runs as read keeps its two points as read, also where
    they are not the form a change would write (no normalization)."""
    week = {
        **WEEK,
        # The same time twice, not at 00:00: all day eco.
        "Fr": ((360, "comfort"), (360, "eco")),
        # The end at 24:00: comfort from 06:00 to midnight.
        "Sa": ((360, "comfort"), (1440, "eco")),
    }
    program = editable_program(can(week), {})
    assert program is not None
    changed = _week(program, Mo=((0, "eco"), (420, "comfort"), (1260, "eco")))
    assert week_issue(changed, program) is None
    body = encode_body(wire_week(CAN, changed), program)
    by_day = {
        day: [
            (item["time"], item["setpoint"])
            for item in body
            if item["dayOfWeek"] == day
        ]
        for day in DAYS
    }
    assert by_day["Mo"] == [(420, "comfort"), (1260, "eco")]
    assert by_day["Fr"] == [(360, "comfort"), (360, "eco")]
    assert by_day["Sa"] == [(360, "comfort"), (1440, "eco")]


@pytest.mark.parametrize(
    ("day", "issue"),
    [
        # Two segments in a day.
        (
            ((0, "eco"), (360, "comfort"), (600, "eco"), (900, "comfort")),
            "one_segment_per_day",
        ),
        # Back to another level than the day started on.
        (((0, "eco"), (360, "comfort"), (600, "high")), "level_not_allowed"),
        # No point at 00:00.
        (((360, "comfort"), (1320, "eco")), "one_segment_per_day"),
        # An empty day.
        ((), "day_emptied"),
        # A level the program does not use.
        (((0, "high"),), "level_not_allowed"),
        # Off the raster.
        (((0, "eco"), (365, "comfort")), "off_raster"),
    ],
)
def test_a_can_week_keeps_one_segment_a_day(day, issue):
    program = editable_program(can(), {})
    assert program is not None
    assert week_issue(_week(program, Mo=day), program) == issue


def test_a_can_week_returns_to_its_first_level():
    program = editable_program(can(), {})
    assert program is not None
    day = ((0, "eco"), (360, "comfort"), (600, "comfort"), (900, "eco"))
    # A repeated level is one point: still one segment.
    assert week_issue(_week(program, Mo=day), program) is None
    start, other = SwitchPoint(0, 0, "comfort"), SwitchPoint(0, 360, "eco")
    assert segment_pair(0, (start, other, SwitchPoint(0, 600, "comfort"))) == (
        other,
        SwitchPoint(0, 600, "comfort"),
    )
    # Back to another level than the day started on: no segment.
    assert segment_pair(0, (start, other, SwitchPoint(0, 600, "high"))) is None


@pytest.fixture
def environment(hass, enable_custom_integrations):
    yield from test_dynamic_controls.environment.__wrapped__(hass)


def gateway_for(environment, items: dict[str, dict[str, Any]]) -> CountingGateway:
    coordinator, client, _ = environment
    coordinator._switch_program_service = SwitchProgramService(
        client, sleep=AsyncMock()
    )
    return CountingGateway(coordinator, client, items)


async def test_a_can_week_is_sent_once_and_read_back(environment):
    gateway = gateway_for(environment, {CAN: can_item()})
    shown = gateway.read(CAN)
    program = editable_program(shown, {})
    assert program is not None
    week = _week(program, Mo=((0, "eco"), (420, "comfort"), (1260, "eco")))
    confirmed = await gateway.coordinator.async_write_switch_program(shown, week)
    assert len(gateway.raw_puts) == 1
    path, body = gateway.raw_puts[0]
    assert path == CAN and len(body) == 14
    assert body[:2] == [
        {"dayOfWeek": "Mo", "setpoint": "comfort", "time": 420},
        {"dayOfWeek": "Mo", "setpoint": "eco", "time": 1260},
    ]
    # Every other day as read, no normalization.
    assert body[2:] == can_item()["switchPoints"][2:]
    assert assess_switch_program(confirmed).schedule()["Mo"] == [
        "00:00 eco",
        "07:00 comfort",
        "21:00 eco",
    ]
    # The same week again sends nothing.
    await gateway.coordinator.async_write_switch_program(gateway.read(CAN), week)
    assert len(gateway.raw_puts) == 1


async def test_a_can_week_of_two_segments_sends_nothing(environment):
    gateway = gateway_for(environment, {CAN: can_item()})
    shown = gateway.read(CAN)
    program = editable_program(shown, {})
    assert program is not None
    week = _week(
        program, Mo=((0, "eco"), (360, "comfort"), (600, "eco"), (900, "comfort"))
    )
    with pytest.raises(ContractRejected, match="program_one_segment_per_day"):
        await gateway.coordinator.async_write_switch_program(shown, week)
    assert gateway.puts == 0


@pytest.mark.parametrize(
    ("failure", "raised"),
    [
        (403, WriteRefused),
        (404, WriteRefused),
        (429, RateLimited),
        (500, WriteNotConfirmed),
        (TIMEOUT, WriteNotConfirmed),
    ],
)
async def test_a_failed_can_write_is_never_repeated(environment, failure, raised):
    gateway = gateway_for(environment, {CAN: can_item()})
    shown = gateway.read(CAN)
    program = editable_program(shown, {})
    assert program is not None
    week = _week(program, Fr=((0, "eco"),))
    gateway.client.put_resource_raw_json.side_effect = write_error(failure, CAN)
    with pytest.raises(raised):
        await gateway.coordinator.async_write_switch_program(shown, week)
    assert gateway.client.put_resource_raw_json.await_count == 1


async def test_a_can_read_back_that_differs_is_not_confirmed(environment):
    gateway = gateway_for(environment, {CAN: can_item()})
    gateway.ignore_writes = True
    shown = gateway.read(CAN)
    program = editable_program(shown, {})
    assert program is not None
    with pytest.raises(WriteNotConfirmed):
        await gateway.coordinator.async_write_switch_program(
            shown, _week(program, Fr=((0, "eco"),))
        )
    assert len(gateway.raw_puts) == 1


async def test_a_can_program_changed_meanwhile_sends_nothing(environment):
    gateway = gateway_for(environment, {CAN: can_item()})
    shown = gateway.read(CAN)
    program = editable_program(shown, {})
    assert program is not None
    # Only the start level of Sunday changed: not visible, still a change.
    changed = can_item()
    changed["switchPoints"][-2]["setpoint"] = "eco"
    gateway.change(CAN, switchPoints=changed["switchPoints"])
    with pytest.raises(ContractRejected):
        await gateway.coordinator.async_write_switch_program(
            shown, _week(program, Fr=((0, "eco"),))
        )
    assert gateway.puts == 0


# --- S-05: a repeated point of the further kinds ------------------------------------

COOLING = "/heatingCircuits/hc1/cooling/switchPrograms/A"
VENT = "/ventilation/zone1/switchPrograms/cp"
WDDW2 = "/dhwCircuits/dhw1/switchPrograms/program1"


def _repeated(name: str, path: str, level: str) -> tuple[Resource, dict]:
    items = payloads(name)
    item = copy.deepcopy(items[path])
    first = item["switchPoints"][0]
    item["switchPoints"].append({**first, "setpoint": level})
    readings = {key: resource(value) for key, value in items.items()}
    readings[path] = resource(item)
    return readings[path], readings


def test_a_repeated_cooling_point_keeps_the_later_entry():
    program, readings = _repeated(
        "connectkey/cooling-switch-programs.json", COOLING, "off"
    )
    assessment = assess_switch_program(program)
    first = assessment.points[0]
    assert assessment.read_only is None
    assert "duplicate_switch_point" in assessment.notes
    assert first.level == "off"
    assert edit_issue(program, readings) is None


def test_a_repeated_ventilation_point_keeps_the_later_entry():
    items = payloads("connectkey/ventilation-switch-program.json")
    item = copy.deepcopy(items[VENT])
    first = item["switchPoints"][0]
    other = next(
        point["setpoint"]
        for point in item["switchPoints"]
        if point["setpoint"] != first["setpoint"]
    )
    item["switchPoints"].append({**first, "setpoint": other})
    assessment = assess_switch_program(resource(item))
    assert assessment.read_only is None
    assert "duplicate_switch_point" in assessment.notes
    assert [
        point.level
        for point in assessment.points
        if point.minute == first["time"] and point.day == 0
    ] == [other]


def test_a_repeated_wddw2_point_stays_shown_only():
    items = payloads("wddw2/switch-program.json")
    item = copy.deepcopy(items[WDDW2])
    first = item["switchPoints"][0]
    item["switchPoints"].append({**first, "setpoint": "off"})
    assessment = assess_switch_program(resource(item))
    assert assessment.read_only == "duplicate_switch_point"


# --- S-06/S-09: the program type --------------------------------------------------

HC_A = "/heatingCircuits/hc1/switchPrograms/A"
MODE = "/heatingCircuits/hc1/switchProgramMode"


def mode(value: Any = "level", *, has_value: bool = True) -> Resource:
    item: dict[str, Any] = {"id": MODE, "type": "stringValue", "writeable": 1}
    if has_value:
        item["value"] = value
    return parse_resource(item, path=MODE)


@pytest.mark.parametrize(
    ("reading", "issue"),
    [
        (mode("level"), None),
        (mode("levels"), None),
        # S-06: an empty or unknown type is a level program, like the app.
        (mode(""), None),
        (mode("weekly"), None),
        (mode(has_value=False), None),
        (mode("absolute"), "not_level_program"),
        # No current reading: nothing is changed.
        (None, "program_mode_unknown"),
    ],
)
def test_the_program_type_of_a_level_program(reading, issue):
    assert program_mode_issue(HC_A, reading) == issue
    assert program_mode_issue(HC_A, reading, "absolute") == (
        None
        if reading is not None and mode_text(HC_A, reading) == "absolute"
        else "program_mode_not_absolute"
        if reading is not None
        else "program_mode_unknown"
    )


def heating(points: list[dict[str, Any]] | None = None, **fields: Any) -> Resource:
    item: dict[str, Any] = {
        "id": HC_A,
        "type": "switchProgram",
        "writeable": 1,
        "setpointProperty": {"id": "/heatingCircuits/hc1/temperatureLevels"},
        "maxNbOfSwitchPoints": 42,
        "maxNbOfSwitchPointsPerDay": 6,
        "switchPointTimeRaster": 15,
        "switchPoints": points
        if points is not None
        else [
            {"dayOfWeek": day, "setpoint": level, "time": minute}
            for day in DAYS
            for minute, level in ((360, "comfort2"), (1320, "eco"))
        ],
    }
    for key, value in fields.items():
        if value is ...:
            item.pop(key, None)
        else:
            item[key] = value
    return parse_resource(item, path=HC_A)


LEVELS = {
    f"/heatingCircuits/hc1/temperatureLevels/{key}": Resource(
        f"/heatingCircuits/hc1/temperatureLevels/{key}"
    )
    for key in ("eco", "comfort2")
}


def test_a_level_program_with_an_unknown_type_is_editable():
    program = heating()
    readings = {**LEVELS, MODE: mode("")}
    assert edit_issue(program, readings, program_mode=mode("")) is None
    assert edit_issue(program, readings, program_mode=mode("absolute")) == (
        "not_level_program"
    )
    # Without a current reading the refusal stays.
    assert edit_issue(program, readings) == "program_mode_unknown"


def test_an_empty_program_follows_an_absolute_type():
    """S-09: an empty program in absolute mode is an absolute program."""
    empty = heating([])
    readings = {**LEVELS, MODE: mode("absolute")}
    assert assess_switch_program(empty).value_type == "level"
    absolute = assess_switch_program(empty, program_mode="absolute")
    assert absolute.value_type == "absolute"
    assert absolute.numbers_as_text is True
    assert (absolute.minimum, absolute.maximum, absolute.step) == (5.0, 30.0, 0.5)
    assert edit_issue(empty, readings, program_mode=mode("absolute")) is None
    program = editable_program(empty, readings, program_mode=mode("absolute"))
    assert program is not None and program.value_type == "absolute"
    week = (SwitchPoint(0, 360, "21.0"), SwitchPoint(0, 1320, "17.5"))
    assert week_issue(week, program) is None
    assert encode_body(week, program) == [
        {"dayOfWeek": "Mo", "setpoint": "21.0", "time": 360},
        {"dayOfWeek": "Mo", "setpoint": "17.5", "time": 1320},
    ]
    # A level type or a program with points keeps its own type.
    assert editable_program(empty, readings, program_mode=mode("level")).value_type == (
        "level"
    )
    assert assess_switch_program(heating(), program_mode="absolute").value_type == (
        "level"
    )


# --- S-12: hot water temperatures -------------------------------------------------

DHW_A = "/dhwCircuits/dhw1/switchPrograms/A"


def dhw(points: list[tuple[int, Any]]) -> Resource:
    return parse_resource(
        {
            "id": DHW_A,
            "type": "switchProgram",
            "writeable": 1,
            "setpointProperty": {"id": "/dhwCircuits/dhw1/temperatureLevels"},
            "maxNbOfSwitchPoints": 42,
            "maxNbOfSwitchPointsPerDay": 6,
            "switchPointTimeRaster": 15,
            "switchPoints": [
                {"dayOfWeek": "Mo", "setpoint": setpoint, "time": minute}
                for minute, setpoint in points
            ],
        },
        path=DHW_A,
    )


def test_a_hot_water_program_with_temperatures_is_shown():
    program = dhw([(360, "55.0"), (1320, "45.0")])
    assessment = assess_switch_program(program)
    assert assessment.supported and assessment.value_type == "absolute"
    assert assessment.read_only == "dhw_temperature_points"
    kind = sensor_kind(program)
    assert kind.translation_key == "absolute_switch_program" and kind.numeric
    assert state(assessment, True, 0, 600) == 55.0
    assert edit_issue(program, {}) == "dhw_temperature_points"
    # JSON numbers and levels mixed with temperatures are shown as well.
    numbers = assess_switch_program(dhw([(360, 55), (1320, 45.5)]))
    assert numbers.supported and numbers.read_only == "dhw_temperature_points"
    mixed = assess_switch_program(dhw([(360, "eco"), (1320, "45.0")]))
    assert mixed.value_type == "mixed" and mixed.read_only == "dhw_temperature_points"
    # A level program stays a level program; an unreadable setpoint hides it.
    assert assess_switch_program(dhw([(360, "eco")])).read_only is None
    assert not assess_switch_program(dhw([(360, "Eco!")])).supported


# --- S-31/S-34: more points than reported ------------------------------------------


@pytest.mark.parametrize(
    "fields",
    [{"maxNbOfSwitchPoints": 13}, {"maxNbOfSwitchPointsPerDay": 1}],
)
def test_more_points_than_reported_are_shown_only(fields):
    program = heating(**fields)
    assessment = assess_switch_program(program)
    assert assessment.supported
    assert assessment.read_only == "program_over_limit"
    assert len(assessment.points) == 14
    assert edit_issue(program, {**LEVELS}) == "program_over_limit"


def test_only_absurd_lengths_hide_a_program():
    points = [
        {"dayOfWeek": DAYS[index % 7], "setpoint": "eco", "time": (index // 7) * 15}
        for index in range(505)
    ]
    assert assess_switch_program(heating(points, maxNbOfSwitchPoints=600)).reason == (
        "too_many_switch_points"
    )
    shown = assess_switch_program(heating(points[:504], maxNbOfSwitchPoints=10))
    assert shown.supported and shown.read_only == "program_over_limit"


# --- S-37: an unknown weekday -----------------------------------------------------


@pytest.mark.parametrize(
    ("day", "text"),
    [("Monday", "Monday"), (0, "0"), ("x" * 40, "x" * 16), ("\n", "?")],
)
def test_a_point_with_an_unknown_weekday_is_kept_aside(day, text):
    points = [
        {"dayOfWeek": "Mo", "setpoint": "comfort2", "time": 360},
        {"dayOfWeek": day, "setpoint": "eco", "time": 1320},
    ]
    program = heating(points)
    assessment = assess_switch_program(program)
    assert assessment.supported
    assert assessment.read_only == "point_unknown_day"
    assert labels(assessment.points) == ["06:00 comfort2"]
    assert assessment.unassigned == (f"{text} 22:00 eco",)
    shown = attributes(program, LEVELS, False, 0, 600)
    assert shown is not None
    assert shown["unassigned_switch_points"] == [f"{text} 22:00 eco"]
    assert edit_issue(program, LEVELS) == "point_unknown_day"
    # Without such a point there is no such attribute.
    assert "unassigned_switch_points" not in (
        attributes(heating(), LEVELS, False, 0, 0) or {}
    )


def test_an_unknown_weekday_still_needs_a_readable_point():
    points = [{"dayOfWeek": "Someday", "setpoint": "eco", "time": "06:00"}]
    assert assess_switch_program(heating(points)).reason == "invalid_switch_point"


# --- R-21: time raster 0 ----------------------------------------------------------


def test_a_time_raster_of_zero_counts_as_fifteen_minutes():
    program = heating(switchPointTimeRaster=0)
    assessment = assess_switch_program(program)
    assert assessment.time_raster == 15
    assert "time_raster_default" in assessment.notes
    assert assessment.read_only is None
    assert edit_issue(program, LEVELS) is None
    shown = editable_program(program, LEVELS)
    assert shown is not None and shown.time_raster == 15
    week = (SwitchPoint(0, 365, "eco"),)
    assert week_issue(week, shown) == "off_raster"
    # A point off that raster leaves the program shown only.
    off = heating(
        [{"dayOfWeek": "Mo", "setpoint": "eco", "time": 370}], switchPointTimeRaster=0.0
    )
    assert assess_switch_program(off).read_only == "point_off_raster"
    # A missing raster stays shown only.
    missing = heating(switchPointTimeRaster=...)
    assert assess_switch_program(missing).read_only == "program_limits_missing"
    # The further kinds and the CAN program take it alike.
    assert assess_switch_program(can(switchPointTimeRaster=0)).time_raster == 15
