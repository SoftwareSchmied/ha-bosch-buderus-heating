"""P06.5: mixed programs, repeated switch points and the normalized week.

Like the app, a heating program may hold temperature levels and
temperatures; a repeated point counts with its later entry; a week is written
without repeated values. Every write test runs the real coordinator write
and counts the PUT requests.
"""

from __future__ import annotations

import copy
from unittest.mock import AsyncMock

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers.translation import async_get_translations

from custom_components.bosch_buderus_heating import switch_program_sensor
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.switch_program_edit import (
    edit_issue,
    editable_program,
    normalize_week,
    value_issue,
    week_issue,
    wire_week,
)
from custom_components.bosch_buderus_heating.switch_program_service import (
    SwitchProgramService,
)
from custom_components.bosch_buderus_heating.switch_programs import (
    SwitchPoint,
    assess_switch_program,
)
from tests import test_dynamic_controls
from tests.program_kind_helpers import CountingGateway
from tests.switch_program_helpers import DHW, MODE, PAYLOADS, PROGRAM_A, resource
from tests.test_switch_points_service import run

MIXED = [
    {"dayOfWeek": day, "time": time, "setpoint": setpoint}
    for day in ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
    for time, setpoint in ((360, "21.5"), (1320, "eco"))
]


def mixed_item(points=None):
    item = copy.deepcopy(PAYLOADS[PROGRAM_A])
    item["switchPoints"] = copy.deepcopy(MIXED if points is None else points)
    return item


def readings(mode="levels"):
    result = {path: resource(copy.deepcopy(item)) for path, item in PAYLOADS.items()}
    result[MODE] = resource(copy.deepcopy(PAYLOADS[MODE]) | {"value": mode})
    return result


# Reading ---------------------------------------------------------------------


def test_a_mixed_program_is_read_and_shown():
    assessment = assess_switch_program(resource(mixed_item()))
    assert assessment.supported and assessment.read_only is None
    assert assessment.value_type == "mixed"
    assert "levels_and_temperatures" in assessment.notes
    assert (assessment.minimum, assessment.maximum, assessment.step) == (5.0, 30.0, 0.5)
    # The sensor: an enum of the level or the temperature in effect.
    kind = switch_program_sensor.sensor_kind(resource(mixed_item()))
    assert (kind.translation_key, kind.numeric) == ("heating_switch_program", False)
    assert switch_program_sensor.state(assessment, False, 0, 7 * 60) == "21.5"
    assert switch_program_sensor.state(assessment, False, 0, 23 * 60) == "eco"
    options = switch_program_sensor.options(
        resource(mixed_item()), "heating_switch_program"
    )
    assert options is not None and {"eco", "21.5"} <= set(options)
    attributes = switch_program_sensor.attributes(
        resource(mixed_item()), readings(), False, 0, 420
    )
    assert attributes is not None
    assert attributes["program_mode"] == "mixed"
    assert attributes["allowed_levels"] == ["eco", "comfort2"]
    assert (attributes["min_setpoint"], attributes["setpoint_step"]) == (5.0, 0.5)


def test_off_in_a_mixed_program_is_the_state_off():
    points = [*MIXED[:-1], {"dayOfWeek": "Su", "time": 1320, "setpoint": "0.0"}]
    assessment = assess_switch_program(resource(mixed_item(points)))
    assert assessment.value_type == "mixed"
    assert switch_program_sensor.state(assessment, False, 6, 23 * 60) == "off"


@pytest.mark.parametrize(
    ("change", "token"),
    [
        (
            {"setpointProperty": {"id": "/heatingCircuits/hc2/temperatureLevels"}},
            "unsupported_setpoint_property",
        ),
        (
            {
                "switchPoints": [
                    {"dayOfWeek": "Mo", "time": 360, "setpoint": 21.5},
                    {"dayOfWeek": "Mo", "time": 1320, "setpoint": "eco"},
                ]
            },
            "setpoint_form_other",
        ),
    ],
)
def test_a_mixed_program_in_another_form_is_only_shown(change, token):
    assessment = assess_switch_program(resource(mixed_item() | change))
    assert assessment.supported and assessment.read_only == token
    assert (
        edit_issue(
            resource(mixed_item() | change), readings(), program_mode=readings()[MODE]
        )
        == token
    )


@pytest.mark.parametrize("mode", ["levels", "level", "absolute"])
def test_a_mixed_program_is_changed_with_any_known_type(mode):
    """U-12: the type must be readable and known, whichever it is."""
    shown = resource(mixed_item())
    assert edit_issue(shown, readings(mode), program_mode=readings(mode)[MODE]) is None
    program = editable_program(shown, readings(mode), program_mode=readings(mode)[MODE])
    assert program is not None and program.mixed
    assert program.levels == ("eco", "comfort2")
    assert program.off_value == "0.0"
    assert value_issue("eco", program) is None
    assert value_issue("22.0", program) is None
    assert value_issue("0.0", program) is None
    assert value_issue("comfort1", program) == "level_not_allowed"
    assert value_issue("31.0", program) == "value_out_of_range"


@pytest.mark.parametrize("mode", ["heating", None])
def test_a_mixed_program_without_a_known_type_is_not_changed(mode):
    shown = resource(mixed_item())
    current = readings(mode) if mode else readings()
    program_mode = current[MODE] if mode else None
    assert edit_issue(shown, current, program_mode=program_mode) == (
        "program_mode_unknown"
    )


def test_a_level_the_circuit_does_not_list_leaves_a_mixed_program_shown():
    points = [*MIXED[:-1], {"dayOfWeek": "Su", "time": 1320, "setpoint": "comfort1"}]
    shown = resource(mixed_item(points))
    assert edit_issue(shown, readings(), program_mode=readings()[MODE]) == (
        "level_not_listed"
    )


# The normalized week ---------------------------------------------------------


def test_points_with_the_value_of_the_one_before_are_merged():
    week = (
        SwitchPoint(0, 360, "comfort2"),
        SwitchPoint(0, 600, "comfort2"),
        SwitchPoint(0, 1320, "eco"),
        SwitchPoint(1, 300, "eco"),
    )
    written, merged = normalize_week(PROGRAM_A, week)
    assert written == (SwitchPoint(0, 360, "comfort2"), SwitchPoint(0, 1320, "eco"))
    assert merged == 2
    assert wire_week(PROGRAM_A, week) == written


def test_the_first_point_goes_when_it_equals_the_last_one():
    week = (
        SwitchPoint(0, 0, "eco"),
        SwitchPoint(0, 360, "comfort2"),
        SwitchPoint(6, 1320, "eco"),
    )
    written, merged = normalize_week(DHW, week)
    assert written == (SwitchPoint(0, 360, "comfort2"), SwitchPoint(6, 1320, "eco"))
    assert merged == 1


def test_numbers_are_compared_as_numbers_and_one_point_always_stays():
    week = (SwitchPoint(0, 360, "21.5"), SwitchPoint(0, 600, "21.50"))
    assert normalize_week(PROGRAM_A, week) == ((SwitchPoint(0, 360, "21.5"),), 1)
    same = tuple(SwitchPoint(day, 360, "eco") for day in range(7))
    written, merged = normalize_week(PROGRAM_A, same)
    assert len(written) == 1 and merged == 6
    # A level and a number never count as the same value.
    assert (
        normalize_week(
            PROGRAM_A, (SwitchPoint(0, 0, "eco"), SwitchPoint(0, 60, "17.0"))
        )[1]
        == 0
    )


@pytest.mark.parametrize(
    "path",
    [
        "/zones/zone1/switchPrograms/heating",
        "/heatingCircuits/hc1/cooling/switchPrograms/A",
        "/ventilation/zone1/switchPrograms/cp",
        "/dhwCircuits/dhw1/switchPrograms/program1",
    ],
)
def test_further_program_kinds_are_not_normalized(path):
    week = (SwitchPoint(0, 360, "on"), SwitchPoint(0, 600, "on"))
    assert normalize_week(path, week) == (week, 0)


def test_the_day_limit_counts_for_the_normalized_week():
    shown = editable_program(
        resource(copy.deepcopy(PAYLOADS[PROGRAM_A])),
        readings(),
        program_mode=readings()[MODE],
    )
    assert shown is not None and shown.max_switch_points_per_day == 6
    monday = [
        SwitchPoint(0, minute, ("comfort2", "eco")[index % 2])
        for index, minute in enumerate((360, 480, 600, 720, 840, 1320))
    ]
    redundant = SwitchPoint(
        0, 1380, "comfort2" if monday[-1].level == "comfort2" else "eco"
    )
    rest = [point for point in shown.points if point.day != 0]
    assert week_issue((*monday, redundant, *rest), shown) is None
    extra = SwitchPoint(0, 1395, "comfort2" if redundant.level == "eco" else "eco")
    assert week_issue((*monday, redundant, extra, *rest), shown) == "too_many_per_day"
    # A repeated time entered by hand stays an error.
    assert week_issue((*monday, SwitchPoint(0, 360, "comfort2"), *rest), shown) == (
        "duplicate_time"
    )


# Writing (the action over the real coordinator write) ------------------------


@pytest.fixture
def environment(hass, enable_custom_integrations):
    yield from test_dynamic_controls.environment.__wrapped__(hass)


@pytest.fixture
def gateway(environment):
    coordinator, client, _ = environment
    coordinator._switch_program_service = SwitchProgramService(
        client, sleep=AsyncMock()
    )
    items = copy.deepcopy(PAYLOADS)
    items[PROGRAM_A] = mixed_item()
    return CountingGateway(coordinator, client, items)


MIXED_WEEK = [
    {"day": day, "time": time, "level": level}
    for day in ("mo", "tu", "we", "th", "fr", "sa", "su")
    for time, level in (("06:00", "22.0"), ("22:00", "eco"))
]


@pytest.mark.parametrize("mode", ["levels", "absolute"])
async def test_a_mixed_week_is_sent_once_with_numbers_as_text(gateway, mode):
    gateway.change(MODE, value=mode)
    gateway.refresh()
    response = await run(gateway, switch_points=MIXED_WEEK)
    assert gateway.puts == 1
    ((path, body),) = gateway.raw_puts
    assert path == PROGRAM_A
    assert body[0] == {"dayOfWeek": "Mo", "setpoint": "22.0", "time": 360}
    assert body[1] == {"dayOfWeek": "Mo", "setpoint": "eco", "time": 1320}
    answer = response["sensor.time_program_a"]
    assert answer["result"] == "sent" and answer["confirmed"] is True
    assert "merged_switch_points" not in answer


async def test_a_mixed_week_takes_a_level_and_a_number_from_the_action(gateway):
    points = [
        {"day": "mo", "time": "06:00", "level": 21.5},
        {"day": "mo", "time": "12:00", "level": "off"},
    ]
    with pytest.raises(ServiceValidationError) as err:
        await run(gateway, mode="replace_days", switch_points=points)
    # "off" is no level of this circuit: the levels are named.
    assert err.value.translation_key == "switch_points_level_not_allowed"
    with pytest.raises(ServiceValidationError) as err:
        await run(
            gateway,
            mode="replace_days",
            switch_points=[{"day": "mo", "time": "06:00", "level": 30.5}],
        )
    assert err.value.translation_key == "switch_points_value_not_allowed"
    assert gateway.puts == 0
    await run(
        gateway,
        mode="replace_days",
        switch_points=[
            {"day": "mo", "time": "06:00", "level": 21.5},
            {"day": "mo", "time": "12:00", "level": "0.0"},
        ],
    )
    ((_path, body),) = gateway.raw_puts
    assert [item["setpoint"] for item in body if item["dayOfWeek"] == "Mo"] == [
        "21.5",
        "0.0",
    ]


async def test_a_changed_program_type_sends_nothing(gateway):
    """U-12: the type must stay the same until the PUT."""
    original = gateway.get
    reads = []

    async def changing(gw, path, **kwargs):
        if path == MODE:
            reads.append(path)
            if len(reads) == 2:
                gateway.change(MODE, value="absolute")
        return await original(gw, path, **kwargs)

    gateway.client.get_resource.side_effect = changing
    with pytest.raises(ServiceValidationError) as err:
        await run(gateway, switch_points=MIXED_WEEK)
    assert err.value.translation_key == "switch_points_not_level_program"
    assert len(reads) >= 2
    assert gateway.puts == 0


@pytest.mark.parametrize("value", ["heating", None])
async def test_an_unknown_or_unreadable_type_sends_nothing(gateway, value):
    if value is None:
        original = gateway.get

        async def failing(gw, path, **kwargs):
            if path == MODE:
                from custom_components.bosch_buderus_heating.pointt import (
                    ServiceUnavailable,
                )

                raise ServiceUnavailable(503)
            return await original(gw, path, **kwargs)

        gateway.client.get_resource.side_effect = failing
    else:
        gateway.change(MODE, value=value)
        gateway.refresh()
    with pytest.raises(ServiceValidationError) as err:
        await run(gateway, switch_points=MIXED_WEEK)
    assert err.value.translation_key == "switch_points_not_level_program"
    assert gateway.puts == 0


async def test_repeated_points_are_cleaned_up_when_written(gateway):
    """B-26: the later entry counts; the written week holds it once."""
    level = copy.deepcopy(PAYLOADS[PROGRAM_A])
    level["switchPoints"].insert(1, {"dayOfWeek": "Mo", "time": 390, "setpoint": "eco"})
    gateway.payloads[PROGRAM_A] = level
    gateway.refresh()
    shown = gateway.read(PROGRAM_A)
    assessment = assess_switch_program(shown)
    assert assessment.read_only is None
    assert "duplicate_switch_point" in assessment.notes
    await run(
        gateway,
        mode="replace_days",
        switch_points=[
            {"day": "tu", "time": "05:00", "level": "comfort2"},
            {"day": "tu", "time": "22:00", "level": "eco"},
        ],
    )
    ((_path, body),) = gateway.raw_puts
    monday = [item for item in body if item["dayOfWeek"] == "Mo"]
    # Mo 06:30 eco (the later entry) follows Su 22:00 eco and Mo 22:00 eco
    # follows it: both are merged.
    assert monday == []


async def test_merged_points_are_named_in_the_answer(gateway):
    gateway.payloads[PROGRAM_A] = copy.deepcopy(PAYLOADS[PROGRAM_A])
    gateway.refresh()
    week = [
        {"day": day, "time": time, "level": level}
        for day in ("mo", "tu", "we", "th", "fr", "sa", "su")
        for time, level in (("06:00", "comfort2"), ("22:00", "eco"))
    ]
    response = await run(
        gateway,
        switch_points=[*week, {"day": "mo", "time": "12:00", "level": "comfort2"}],
    )
    answer = response["sensor.time_program_a"]
    assert answer["merged_switch_points"] == 1
    assert answer["switch_points"]["mo"] == [
        {"time": "06:00", "level": "comfort2"},
        {"time": "22:00", "level": "eco"},
    ]
    ((_path, body),) = gateway.raw_puts
    assert len(body) == 14


async def test_six_points_and_a_redundant_seventh_are_accepted(gateway):
    """Criterion 4: the day limit counts for the written week."""
    gateway.payloads[PROGRAM_A] = copy.deepcopy(PAYLOADS[PROGRAM_A])
    gateway.refresh()
    monday = [
        {"day": "mo", "time": f"{hour:02d}:00", "level": ("comfort2", "eco")[i % 2]}
        for i, hour in enumerate((6, 8, 10, 12, 14, 16))
    ]
    redundant = {"day": "mo", "time": "18:00", "level": "eco"}
    response = await run(
        gateway, mode="replace_days", switch_points=[*monday, redundant]
    )
    assert response["sensor.time_program_a"]["merged_switch_points"] == 1
    ((_path, body),) = gateway.raw_puts
    assert len([item for item in body if item["dayOfWeek"] == "Mo"]) == 6


async def test_a_week_that_differs_only_by_redundant_points_sends_nothing(gateway):
    gateway.payloads[PROGRAM_A] = copy.deepcopy(PAYLOADS[PROGRAM_A])
    gateway.refresh()
    current = [
        {
            "day": item["dayOfWeek"].lower(),
            "time": f"{item['time'] // 60:02d}:{item['time'] % 60:02d}",
            "level": item["setpoint"],
        }
        for item in PAYLOADS[PROGRAM_A]["switchPoints"]
    ]
    response = await run(
        gateway,
        switch_points=[*current, {"day": "mo", "time": "12:00", "level": "comfort2"}],
    )
    answer = response["sensor.time_program_a"]
    assert answer["result"] == "unchanged"
    assert gateway.puts == 0


async def test_a_week_of_one_value_is_written_as_one_point(gateway):
    gateway.payloads[PROGRAM_A] = copy.deepcopy(PAYLOADS[PROGRAM_A])
    gateway.refresh()
    week = [
        {"day": day, "time": "06:00", "level": "eco"}
        for day in ("mo", "tu", "we", "th", "fr", "sa", "su")
    ]
    response = await run(gateway, switch_points=week)
    ((_path, body),) = gateway.raw_puts
    assert body == [{"dayOfWeek": "Mo", "setpoint": "eco", "time": 360}]
    assert response["sensor.time_program_a"]["merged_switch_points"] == 6


async def test_an_over_limit_reading_is_not_normalized(gateway):
    """Criterion 7: the reading itself stays as read."""
    item = copy.deepcopy(PAYLOADS[PROGRAM_A])
    item["switchPoints"] = [
        {"dayOfWeek": "Mo", "time": minute, "setpoint": "eco"}
        for minute in range(0, 49 * 15, 15)
    ]
    item["maxNbOfSwitchPoints"] = 100
    item["maxNbOfSwitchPointsPerDay"] = 60
    assessment = assess_switch_program(resource(item))
    assert assessment.read_only == "program_over_limit"
    assert len(assessment.points) == 49


@pytest.mark.parametrize("language", ["de", "en"])
async def test_the_save_notes_exist(hass, enable_custom_integrations, language):
    options = await async_get_translations(hass, language, "options", {DOMAIN})
    prefix = f"component.{DOMAIN}.options.step.switch_program_confirm_notes."
    assert "{notes}" in options[prefix + "description"]
    selectors = await async_get_translations(hass, language, "selector", {DOMAIN})
    for token in ("merged", "duplicates", "mixed"):
        assert selectors[
            f"component.{DOMAIN}.selector.switch_program_save_note.options.{token}"
        ]
    assert (
        "{count}"
        in selectors[
            f"component.{DOMAIN}.selector.switch_program_save_note.options.merged"
        ]
    )


# The dialog ------------------------------------------------------------------


async def test_the_dialog_enters_a_temperature_in_a_mixed_program(hass, environment):
    from custom_components.bosch_buderus_heating.switch_program_flow import (
        TEMPERATURE_CHOICE,
    )
    from tests.test_switch_program_flow import _options, make_flow, open_program

    hass.config.language = "en"
    flow, gateway = make_flow(hass, environment, **{PROGRAM_A: mixed_item()})
    week, _ = await open_program(flow)
    assert "21.5 °C" in week["description_placeholders"]["week"]
    await flow.async_step_switch_program_week({"action": "edit", "day": "mo"})
    point = await flow.async_step_switch_program_day({"point": "add"})
    assert point["step_id"] == "switch_program_point"
    values = [option["value"] for option in _options(point, "level")]
    assert values == ["eco", "comfort2", TEMPERATURE_CHOICE]
    number = await flow.async_step_switch_program_point(
        {"time": "10:00", "level": TEMPERATURE_CHOICE}
    )
    assert number["step_id"] == "switch_program_point_value"
    assert number["description_placeholders"]["minimum"] == "5"
    day = await flow.async_step_switch_program_point_value(
        {"time": "10:00", "value": 23.0}
    )
    assert day["step_id"] == "switch_program_day"
    # An existing temperature opens the number step directly.
    point = await flow.async_step_switch_program_day({"point": "0"})
    assert point["step_id"] == "switch_program_point_value"
    await flow.async_step_switch_program_point_value({"time": "06:00", "value": 21.5})
    await flow.async_step_switch_program_day({"point": "done"})
    confirm = await flow.async_step_switch_program_week({"action": "review"})
    assert confirm["step_id"] == "switch_program_confirm_notes"
    assert (
        "mixes temperature levels and temperatures"
        in (confirm["description_placeholders"]["notes"])
    )
    await flow.async_step_switch_program_confirm_notes({})
    ((_path, body),) = gateway.raw_puts
    assert {"dayOfWeek": "Mo", "setpoint": "23.0", "time": 600} in body


async def test_the_dialog_names_merged_points_before_saving(hass, environment):
    from tests.test_switch_program_flow import make_flow, open_program

    hass.config.language = "en"
    flow, gateway = make_flow(hass, environment)
    await open_program(flow)
    await flow.async_step_switch_program_week({"action": "edit", "day": "mo"})
    await flow.async_step_switch_program_day({"point": "add"})
    # The same level as the point before (06:30 comfort2): merged on saving.
    await flow.async_step_switch_program_point({"time": "12:00", "level": "comfort2"})
    await flow.async_step_switch_program_day({"point": "add"})
    await flow.async_step_switch_program_point({"time": "05:00", "level": "comfort2"})
    await flow.async_step_switch_program_day({"point": "done"})
    confirm = await flow.async_step_switch_program_week({"action": "review"})
    assert confirm["step_id"] == "switch_program_confirm_notes"
    notes = confirm["description_placeholders"]["notes"]
    assert "the same value as the one before are merged: 2." in notes
    # "After" shows the week as written: 05:00 comfort2, 22:00 eco.
    assert "12:00" not in confirm["description_placeholders"]["after"]
    await flow.async_step_switch_program_confirm_notes({})
    ((_path, body),) = gateway.raw_puts
    assert [item["time"] for item in body if item["dayOfWeek"] == "Mo"] == [300, 1320]
