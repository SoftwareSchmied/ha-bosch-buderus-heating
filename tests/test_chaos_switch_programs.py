"""Property tests of the weekly programs (switch programs): reading any
form, the weekly view and the round trip read -> change -> write -> read.

The invariants: a program in any form is read or refused with a reason,
never with an error; a clean program within its limits can be changed; a
week the editor accepts is written in a form that is read back as the same
week and stays changeable; the weekly view covers every day from 00:00 to
24:00 with the level in effect.
"""

from __future__ import annotations

import asyncio
import copy
from typing import Any
from unittest.mock import AsyncMock

import pytest
from hypothesis import assume, given
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating import rrc_dhw_program, rrc_programs
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
    ResourceReference,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.schedule_week import week_days
from custom_components.bosch_buderus_heating.switch_program_edit import (
    display_program,
    edit_issue,
    editable_program,
    fingerprint,
    normalize_week,
    program_shapes,
    same_week,
    setpoint_text,
    value_issue,
    week_issue,
    wire_week,
)
from custom_components.bosch_buderus_heating.switch_program_service import (
    SwitchProgramService,
)
from custom_components.bosch_buderus_heating.switch_programs import (
    DAYS,
    MINUTES_PER_DAY,
    SwitchPoint,
    assess_switch_program,
    canonical_number,
)
from custom_components.bosch_buderus_heating.write_policies import ContractRejected
from tests.helpers.chaos_parsers import json_values

pytestmark = pytest.mark.chaos

HC = "/heatingCircuits/hc1"
DHW = "/dhwCircuits/dhw1"
RASTERS = (1, 5, 10, 15, 30, 60)
# The week issues the editor names; any other answer would be a new token.
WEEK_ISSUES = frozenset(
    {
        "empty_week",
        "invalid_day",
        "invalid_time",
        "off_raster",
        "duplicate_time",
        "level_not_allowed",
        "value_not_allowed",
        "value_out_of_range",
        "value_off_step",
        "off_not_offered",
        "too_many_per_day",
        "too_many_in_all",
        "day_emptied",
    }
)


def _number(path: str, value: float, **metadata: Any) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="C", **metadata),
    )


def _text(path: str, value: str) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue", writable=True),
    )


# kind: (path, setpoints, the readings the editor needs, the program mode)
def _kinds() -> dict[str, tuple[str, Any, dict[str, Resource], str | None]]:
    heating_levels = {
        f"{HC}/temperatureLevels/eco": _number(f"{HC}/temperatureLevels/eco", 17),
        f"{HC}/temperatureLevels/comfort2": _number(
            f"{HC}/temperatureLevels/comfort2", 21
        ),
    }
    dhw_levels = {
        f"{DHW}/temperatureLevels/{key}": _number(f"{DHW}/temperatureLevels/{key}", 45)
        for key in ("high", "low", "off")
    }
    ventilation = Resource(
        "/ventilation/zone1/ventilationLevels",
        references=tuple(
            ResourceReference(f"/ventilation/zone1/ventilationLevels/{key}")
            for key in ("min", "red", "nom", "max")
        ),
    )
    wddw2 = {
        "/dhwCircuits/dhw1/manualSetpoint": _number(
            "/dhwCircuits/dhw1/manualSetpoint", 45, minimum=30.0, maximum=60.0
        ),
        "/system/appliance/enabled": _text("/system/appliance/enabled", "on"),
        "/dhwCircuits/dhw1/operationMode": _text(
            "/dhwCircuits/dhw1/operationMode", "scheduling"
        ),
        "/gateway/tzInfo/timeZone": _text("/gateway/tzInfo/timeZone", "Europe/Berlin"),
    }
    return {
        "heating_levels": (
            f"{HC}/switchPrograms/A",
            ("eco", "comfort2"),
            heating_levels,
            "levels",
        ),
        "heating_absolute": (
            f"{HC}/switchPrograms/B",
            "absolute_text",
            heating_levels,
            "absolute",
        ),
        "dhw": (f"{DHW}/switchPrograms/A", ("high", "low", "off"), dhw_levels, None),
        "zone": ("/zones/zone1/switchPrograms/heating", "absolute_number", {}, None),
        "cooling": (
            f"{HC}/cooling/switchPrograms/A",
            ("on", "off"),
            {
                f"{HC}/cooling/temperatureLevels/on": _number(
                    f"{HC}/cooling/temperatureLevels/on", 24
                )
            },
            None,
        ),
        "ventilation": (
            "/ventilation/zone1/switchPrograms/cp",
            ("min", "red", "nom", "max"),
            {ventilation.path: ventilation},
            None,
        ),
        "wddw2": ("/dhwCircuits/dhw1/switchPrograms/program1", "degrees", wddw2, None),
    }


KINDS = _kinds()


@st.composite
def _setpoint(draw: st.DrawFn, setpoints: Any, low: float, high: float, step: float):
    if isinstance(setpoints, tuple):
        return draw(st.sampled_from(setpoints))
    if setpoints == "degrees":
        return draw(st.integers(min_value=int(low), max_value=int(high)))
    ticks = int(round((high - low) / step))
    value = low + draw(st.integers(min_value=0, max_value=ticks)) * step
    return canonical_number(value) if setpoints == "absolute_text" else value


@st.composite
def _clean_program(draw: st.DrawFn):
    """A program in its clean form within its limits, with its readings."""
    kind = draw(st.sampled_from(sorted(KINDS)))
    path, setpoints, readings, mode = KINDS[kind]
    raster = draw(st.sampled_from(RASTERS))
    per_day = draw(st.integers(min_value=1, max_value=8))
    total = draw(st.integers(min_value=per_day, max_value=7 * per_day))
    low, high, step = 5.0, 30.0, draw(st.sampled_from((0.5, 1.0)))
    if kind == "wddw2":
        low, high, step = 30.0, 60.0, 1.0
    slots = st.tuples(
        st.integers(min_value=0, max_value=6),
        st.integers(min_value=0, max_value=MINUTES_PER_DAY // raster - 1),
    )
    keys = draw(st.lists(slots, min_size=1, max_size=total, unique=True))
    counts = [sum(1 for day, _ in keys if day == index) for index in range(7)]
    assume(max(counts) <= per_day)
    points = [
        {
            "dayOfWeek": DAYS[day],
            "time": slot * raster,
            "setpoint": draw(_setpoint(setpoints, low, high, step)),
        }
        for day, slot in keys
    ]
    payload: dict[str, Any] = {
        "id": path,
        "type": "switchProgram",
        "writeable": 1,
        "maxNbOfSwitchPoints": total,
        "maxNbOfSwitchPointsPerDay": per_day,
        "switchPointTimeRaster": raster,
        "switchPoints": points,
    }
    if kind in ("heating_levels", "dhw"):
        payload["setpointProperty"] = {
            "id": f"{path.split('/switchPrograms')[0]}/temperatureLevels"
        }
    if setpoints in ("absolute_text", "absolute_number"):
        payload.update(
            switchPointMin=low, switchPointMax=high, switchPointResolution=step
        )
    program_mode = _text(f"{HC}/switchProgramMode", mode) if mode is not None else None
    resources = dict(readings)
    if program_mode is not None:
        resources[program_mode.path] = program_mode
    return payload, resources, program_mode


def _read(payload: dict[str, Any]) -> Resource:
    return parse_resource(payload, path=payload["id"])


@st.composite
def _new_week(draw: st.DrawFn, program):
    """A week drawn from the program's own levels, numbers and raster;
    sometimes off the limits, so that the editor's answer is checked too."""
    raster = program.time_raster
    count = draw(st.integers(min_value=0, max_value=program.max_switch_points + 2))
    slots = st.tuples(
        st.integers(min_value=0, max_value=6),
        st.integers(min_value=0, max_value=MINUTES_PER_DAY // raster - 1),
    )
    keys = draw(st.lists(slots, max_size=count, unique=True))
    if program.numeric or program.mixed:
        ticks = int(round((program.maximum - program.minimum) / program.step))
        levels = st.integers(min_value=0, max_value=ticks).map(
            lambda tick: setpoint_text(program, program.minimum + tick * program.step)
        )
    else:
        levels = st.sampled_from(program.levels)
    return [SwitchPoint(day, slot * raster, draw(levels)) for day, slot in keys]


class _Gateway:
    """A gateway that stores the program it is sent and counts the PUTs."""

    def __init__(self, payload: dict[str, Any], resources: dict[str, Resource]):
        self.payload = copy.deepcopy(payload)
        self.resources = resources
        self.puts = 0

    async def get_resource(self, _gateway: str, path: str, **_kwargs: Any) -> Resource:
        if path == self.payload["id"]:
            return _read(self.payload)
        return self.resources[path]

    async def put_resource_raw_json(self, _gateway: str, _path: str, body) -> None:
        self.puts += 1
        self.payload["switchPoints"] = copy.deepcopy(body)

    async def put_resource_object(self, _gateway: str, _path: str, body) -> None:
        self.puts += 1
        self.payload["switchPoints"] = copy.deepcopy(body["switchPoints"])


def _write(gateway: _Gateway, expected: Resource, week, resources, program_mode):
    service = SwitchProgramService(gateway, sleep=AsyncMock())  # type: ignore[arg-type]
    return asyncio.run(
        service.async_write(
            "gateway",
            expected,
            week,
            resources,
            program_mode=program_mode,
            delays=(0.0,),
        )
    )


@given(data=st.data())
def test_a_clean_program_is_changeable_and_a_new_week_reads_back_the_same(
    data,
) -> None:
    payload, resources, program_mode = data.draw(_clean_program())
    resource = _read(payload)
    assert edit_issue(resource, resources, program_mode=program_mode) is None
    program = editable_program(resource, resources, program_mode=program_mode)
    assert program is not None
    week = data.draw(_new_week(program))
    gateway = _Gateway(payload, resources)
    issue = week_issue(week, program) or week_issue(
        wire_week(program.path, week), program
    )
    if issue is not None:
        assert issue in WEEK_ISSUES
        with pytest.raises(ContractRejected):
            _write(gateway, resource, week, resources, program_mode)
        assert gateway.puts == 0
        return
    confirmed = _write(gateway, resource, week, resources, program_mode)
    assert gateway.puts <= 1
    again = _read(gateway.payload)
    assert confirmed == again
    assessment = assess_switch_program(again)
    assert assessment.supported
    assert same_week(program.path, assessment.points, week)
    if gateway.puts:
        # Sent as written; a week written the same already is not sent.
        assert set(assessment.points) == set(wire_week(program.path, week))
    # The stored week stays changeable; sent again, nothing is sent.
    assert edit_issue(again, resources, program_mode=program_mode) is None
    sent = gateway.puts
    _write(gateway, again, week, resources, program_mode)
    assert gateway.puts == sent


_PROGRAM_KEYS = st.sampled_from(
    (
        "type",
        "writeable",
        "maxNbOfSwitchPoints",
        "maxNbOfSwitchPointsPerDay",
        "switchPointTimeRaster",
        "switchPoints",
        "setpointProperty",
        "switchPointMin",
        "switchPointMax",
        "switchPointResolution",
        "used",
        "available",
    )
)
_POINT = st.fixed_dictionaries(
    {
        "dayOfWeek": st.one_of(st.sampled_from(DAYS), json_values()),
        "time": st.one_of(
            st.integers(min_value=-5, max_value=1500),
            st.floats(allow_nan=True, allow_infinity=True),
            json_values(),
        ),
        "setpoint": st.one_of(
            st.sampled_from(("eco", "comfort2", "off", "21.5", "045", "0.0", "on")),
            st.floats(allow_nan=True, allow_infinity=True),
            st.integers(min_value=-(10**20), max_value=10**20),
            json_values(),
        ),
    },
    optional={"extra": json_values()},
)


@given(
    path=st.sampled_from(
        [
            *(item[0] for item in KINDS.values()),
            "/airConditioning/switchPrograms/program1",
            "/dhwCircuits/dhw1/dhwTimePrograms/A",
        ]
    ),
    fields=st.dictionaries(_PROGRAM_KEYS, json_values(), max_size=8),
    points=st.one_of(st.lists(_POINT, max_size=12), json_values()),
)
def test_a_program_in_any_form_is_read_or_refused_without_error(
    path, fields, points
) -> None:
    payload = {"type": "switchProgram", **fields, "id": path, "switchPoints": points}
    try:
        resource = _read(payload)
    except Exception as err:
        assert type(err).__name__ in {"InvalidPayload"}, err
        return
    resources = {
        **next(item[2] for item in KINDS.values() if True),
    }
    assessment = assess_switch_program(resource)
    issue = edit_issue(resource, resources, program_mode=None)
    assert issue is None or isinstance(issue, str)
    shown = display_program(resource)
    fingerprint(resource)
    program_shapes(resource)
    if not assessment.supported:
        assert shown is None
        return
    for point in assessment.points:
        assert 0 <= point.day < 7
        assert 0 <= point.minute <= MINUTES_PER_DAY
    days = week_days(
        assessment.points,
        labels={},
        day_names={},
        carry_over=assessment.carry_over,
    )
    assert len(days) == 7
    for day in days:
        segments = day["segments"]
        assert segments[0]["start"] == 0
        assert segments[-1]["end"] == MINUTES_PER_DAY
        for left, right in zip(segments, segments[1:], strict=False):
            assert left["end"] == right["start"]
    if assessment.points:
        for day in range(7):
            for minute in (0, 719, 1439):
                wait = assessment.next_switch_in_minutes(day, minute)
                assert wait is not None and 1 <= wait <= 7 * MINUTES_PER_DAY


@given(
    points=st.lists(
        st.builds(
            SwitchPoint,
            st.integers(min_value=0, max_value=6),
            st.integers(min_value=0, max_value=MINUTES_PER_DAY - 1),
            st.sampled_from(("eco", "comfort2", "21.0", "21.5")),
        ),
        min_size=1,
        max_size=30,
        unique_by=lambda point: (point.day, point.minute),
    )
)
def test_the_weekly_view_shows_the_level_in_effect_at_every_switch(points) -> None:
    payload = {
        "id": f"{HC}/switchPrograms/A",
        "type": "switchProgram",
        "setpointProperty": {"id": f"{HC}/temperatureLevels"},
        "switchPoints": [
            {"dayOfWeek": DAYS[p.day], "time": p.minute, "setpoint": p.level}
            for p in points
        ],
    }
    assessment = assess_switch_program(_read(payload))
    assert assessment.supported
    for day in week_days(assessment.points, labels={}, day_names={}):
        index = DAYS.index(day["name"])
        for segment in day["segments"]:
            assert segment["level"] == assessment.active_level(index, segment["start"])
            assert segment["level"] == assessment.active_level(
                index, segment["end"] - 1
            )


@given(
    points=st.lists(
        st.builds(
            SwitchPoint,
            st.integers(min_value=0, max_value=6),
            st.integers(min_value=0, max_value=MINUTES_PER_DAY - 1),
            st.sampled_from(("eco", "comfort2", "21.0", "21.00", "21.5")),
        ),
        max_size=30,
        unique_by=lambda point: (point.day, point.minute),
    )
)
def test_normalizing_a_week_keeps_every_level_in_effect(points) -> None:
    path = f"{HC}/switchPrograms/A"
    written, left_out = normalize_week(path, points)
    assert len(written) + left_out == len(points)
    assert normalize_week(path, written) == (written, 0)
    if not points:
        return
    assert written
    before = assess_switch_program(_read(_payload(path, points)))
    after = assess_switch_program(_read(_payload(path, written)))
    for day in range(7):
        for minute in range(0, MINUTES_PER_DAY, 15):
            left = before.active_level(day, minute)
            right = after.active_level(day, minute)
            assert left == right or float(left) == float(right)


def _payload(path: str, points) -> dict[str, Any]:
    return {
        "id": path,
        "type": "switchProgram",
        "setpointProperty": {"id": f"{HC}/temperatureLevels"},
        "switchPoints": [
            {"dayOfWeek": DAYS[p.day], "time": p.minute, "setpoint": p.level}
            for p in points
        ],
    }


@given(
    value=st.one_of(
        st.floats(allow_nan=True, allow_infinity=True),
        st.integers(min_value=-(10**6), max_value=10**6),
        st.text(max_size=8),
    ),
    data=st.data(),
)
def test_an_entered_setpoint_is_kept_or_refused_never_rounded(value, data) -> None:
    payload, resources, program_mode = data.draw(_clean_program())
    program = editable_program(_read(payload), resources, program_mode=program_mode)
    assert program is not None
    if not (program.numeric or program.mixed):
        return
    text = setpoint_text(program, value)
    if text is None:
        return
    if value_issue(text, program) is None and text not in ("0.0", "off"):
        assert float(text) == float(value)


# --- programs of a room controller ------------------------------------------

_RRC_WEEK = "/programs/pg1/week"
_RRC_DHW_WEEK = "/dhwCircuits/dhw1/programs/pg1/week"


def _rrc_point(day: str):
    return st.builds(
        rrc_programs.SwitchPoint,
        st.just(day),
        st.integers(min_value=0, max_value=287).map(lambda slot: slot * 5),
        st.integers(min_value=10, max_value=60).map(lambda half: half / 2),
    )


@st.composite
def _rrc_week(draw: st.DrawFn, most: int = rrc_programs.APP_MAX_POINTS_PER_DAY):
    points = []
    for day in rrc_programs.DAYS:
        points += draw(
            st.lists(
                _rrc_point(day), max_size=most, unique_by=lambda point: point.minute
            )
        )
    return rrc_programs.sorted_week(points)


def _rrc_resource(value, path: str = _RRC_WEEK, kind: str = "weekProgram"):
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type=kind, writable=True),
    )


@given(
    shown=_rrc_week(),
    new=_rrc_week(most=rrc_programs.APP_MAX_POINTS_PER_DAY + 1),
    whole=st.booleans(),
)
def test_a_room_controller_week_is_read_back_as_written(shown, new, whole) -> None:
    # Read with whole degrees as numbers without decimals, as some
    # controllers send them; the write keeps a point as read.
    resource = _rrc_resource(
        [
            {
                "d": point.day,
                "t": point.minute,
                "Th": int(point.temperature)
                if whole and point.temperature.is_integer()
                else point.temperature,
            }
            for point in shown
        ]
    )
    schedule = rrc_programs.parse_schedule(resource)
    assert schedule is not None and schedule.editable
    assert rrc_programs.schedule_issues(resource) == ()
    assert rrc_programs.week_shows(_RRC_WEEK, shown)(resource)
    try:
        body = rrc_programs.week_body(schedule, new)
    except ContractRejected as err:
        assert err.reason in {"rrc_point_limit", "rrc_point_duplicate"}
        return
    written = _rrc_resource(body)
    again = rrc_programs.parse_schedule(written)
    assert again is not None and again.editable
    assert rrc_programs.sorted_week(again.points) == rrc_programs.sorted_week(new)
    assert rrc_programs.week_shows(_RRC_WEEK, new)(written)
    # A point kept as read keeps the number as read (20, not 20.0).
    kept = {(p.day, p.minute, p.temperature) for p in shown}
    for item in body:
        if (item["d"], item["t"], float(item["Th"])) in kept:
            original = next(
                raw
                for raw in resource.value
                if (raw["d"], raw["t"]) == (item["d"], item["t"])
            )
            assert type(item["Th"]) is type(original["Th"])


@given(shown=_rrc_week(), day=st.sampled_from(rrc_programs.DAYS), data=st.data())
def test_a_room_controller_day_is_read_back_as_written(shown, day, data) -> None:
    resource = _rrc_resource(
        [{"d": p.day, "t": p.minute, "Th": p.temperature} for p in shown]
    )
    schedule = rrc_programs.parse_schedule(resource)
    assert schedule is not None
    points = data.draw(
        st.lists(
            st.tuples(
                st.integers(min_value=0, max_value=287).map(lambda slot: slot * 5),
                st.integers(min_value=10, max_value=60).map(lambda half: half / 2),
            ),
            max_size=rrc_programs.APP_MAX_POINTS_PER_DAY,
            unique_by=lambda point: point[0],
        )
    )
    body = rrc_programs.day_body(schedule, day, points)
    day_path = f"/programs/pg1/{rrc_programs.DAY_PATHS[rrc_programs.DAYS.index(day)]}"
    again = rrc_programs.parse_schedule(_rrc_resource(body, day_path, "dayProgram"))
    assert again is not None and again.editable
    assert sorted((p.minute, p.temperature) for p in again.points) == sorted(points)


@given(
    shown=st.lists(
        st.tuples(
            st.integers(min_value=0, max_value=6),
            st.integers(min_value=0, max_value=287),
            st.sampled_from(("high", "off", "Off", "low", "eco")),
        ),
        max_size=20,
        unique_by=lambda point: point[:2],
    ),
    heat_pump=st.booleans(),
    data=st.data(),
)
def test_a_hot_water_week_of_a_room_controller_is_read_back_as_written(
    shown, heat_pump, data
) -> None:
    shown = sorted(shown)
    counts = [sum(1 for day, _slot, _level in shown if day == d) for d in range(7)]
    assume(max(counts, default=0) <= rrc_programs.APP_MAX_POINTS_PER_DAY)
    resource = _rrc_resource(
        [{"d": DAYS[day], "t": slot * 5, "dhw": level} for day, slot, level in shown],
        _RRC_DHW_WEEK,
        "dhwProgram",
    )
    program = rrc_dhw_program.editable(resource, heat_pump=heat_pump)
    assert program is not None
    assert rrc_dhw_program.week_shows(_RRC_DHW_WEEK, program.points)(resource)
    week = data.draw(_new_week(program))
    if week_issue(week, program) is not None:
        return
    body = rrc_dhw_program.encode_week(resource, week)
    written = _rrc_resource(body, _RRC_DHW_WEEK, "dhwProgram")
    assert rrc_dhw_program.edit_issue(written) is None
    assert rrc_dhw_program.week_shows(_RRC_DHW_WEEK, week)(written)
    # A level as read is never re-coded ("Off" stays "Off").
    read = {(day, slot * 5): level for day, slot, level in shown}
    for item in body:
        key = (DAYS.index(item["d"]), item["t"])
        if key in read and read[key].lower() == item["dhw"].lower():
            assert item["dhw"] == read[key]
