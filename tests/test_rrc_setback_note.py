"""P07.8: the efficiency note of a heat pump in the schedule dialog.

With a heat pump alone (not a hybrid system), the dialog points out a switch
point that differs from the week's first switch point by 2 K or more, like
the app; always against the first point, never the one before. Only a note:
sending is not affected. Every value is synthetic.
"""

# Fixtures are imported from the module that defines them.
# ruff: noqa: F811

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating.rrc_programs import (
    SwitchPoint,
    setback_note,
)
from tests.helpers.options_menu import outcome
from tests.test_rrc_point_add_delete import (  # noqa: F401 - fixtures
    WEEK,
    environment,
    gateway,
    make_flow,
)

NOTE = "With a heat pump, large setbacks can cost efficiency."


def points(*temperatures, day="Mo"):
    return [SwitchPoint(day, 60 * (6 + i), t) for i, t in enumerate(temperatures)]


@pytest.mark.parametrize(
    ("temperatures", "expected"),
    [
        ((21.0, 19.0), True),
        ((21.0, 19.5), False),
        ((21.0, 23.0), True),
        ((21.0,), False),
    ],
)
def test_two_kelvin_from_the_first_point(temperatures, expected):
    assert setback_note(points(*temperatures), heat_pump=True) is expected


def test_never_without_a_heat_pump_alone():
    assert setback_note(points(21.0, 16.0), heat_pump=False) is False
    assert setback_note([], heat_pump=True) is False


def test_against_the_first_point_of_the_week_not_the_one_before():
    # Each step is 1.5 K, but 21 to 18 is 3 K from the first point.
    assert setback_note(points(21.0, 19.5, 18.0), heat_pump=True)
    # The first point of the week is Monday's first, whatever the order given.
    week = [*points(17.0, day="Tu"), *points(21.0, 20.0)]
    assert setback_note(week, heat_pump=True)
    assert not setback_note([*points(20.0, day="Tu"), *points(21.0)], heat_pump=True)


HEAT_SOURCE = "/heatSources/type"


def with_heat_source(gateway, value):
    if value is not None:
        gateway.payloads[HEAT_SOURCE] = {
            "id": HEAT_SOURCE,
            "type": "stringValue",
            "value": value,
        }
        gateway.refresh()


async def open_schedule(flow):
    first = await flow.async_step_rrc_programs()
    options = next(iter(first["data_schema"].schema.values())).config["options"]
    return await flow.async_step_rrc_programs({"program": options[1]["value"]})


@pytest.mark.parametrize(
    ("value", "shown"), [("heatPump", True), ("hybridGas", False), (None, False)]
)
async def test_the_schedule_shows_the_note_with_a_heat_pump(
    hass, gateway, value, shown
):
    # The fixture's Monday goes from 21 to 17 °C.
    with_heat_source(gateway, value)
    flow = make_flow(hass, gateway)
    schedule = await open_schedule(flow)
    assert (NOTE in schedule["description_placeholders"]["note"]) is shown


async def test_the_note_follows_the_change_before_it_is_sent(hass, gateway):
    """The note shows in the before and after when only the change brings it,
    and the change is sent as usual."""
    with_heat_source(gateway, "heatPump")
    for day in ("monday", "tuesday", "wednesday", "friday"):
        gateway.payloads[f"/programs/pg3/{day}"]["value"] = []
    gateway.payloads[WEEK]["value"] = [{"d": "Mo", "t": 360, "Th": 21.0}]
    gateway.payloads["/programs/pg3/monday"]["value"] = [
        {"d": "Mo", "t": 360, "Th": 21.0}
    ]
    gateway.refresh()
    flow = make_flow(hass, gateway)
    schedule = await open_schedule(flow)
    assert schedule["description_placeholders"]["note"] == ""
    await flow.async_step_rrc_schedule({"day": "mo"})
    await flow.async_step_rrc_day({"point": "add"})
    confirm = await flow.async_step_rrc_add({"time": "22:00", "temperature": 19.0})
    assert NOTE in confirm["description_placeholders"]["note"]
    result = await flow.async_step_rrc_confirm({})
    assert await outcome(hass, result) == "rrc_program_saved"
    assert len(gateway.value_puts) == 1


async def test_exactly_two_kelvin_counts_in_the_point_change(hass, gateway):
    with_heat_source(gateway, "heatPump")
    gateway.payloads[WEEK]["value"] = [
        {"d": "Mo", "t": 360, "Th": 21.0},
        {"d": "Mo", "t": 1320, "Th": 20.0},
    ]
    gateway.payloads["/programs/pg3/monday"]["value"] = gateway.payloads[WEEK]["value"]
    gateway.refresh()
    flow = make_flow(hass, gateway)
    await open_schedule(flow)
    await flow.async_step_rrc_schedule({"day": "mo"})
    await flow.async_step_rrc_day({"point": "1"})
    confirm = await flow.async_step_rrc_point({"time": "22:00", "temperature": 19.0})
    assert NOTE in confirm["description_placeholders"]["note"]


async def test_the_copy_confirmation_shows_the_note(hass, gateway):
    with_heat_source(gateway, "heatPump")
    flow = make_flow(hass, gateway)
    await open_schedule(flow)
    await flow.async_step_rrc_schedule({"action": "copy", "day": "mo"})
    confirm = await flow.async_step_rrc_copy({"days": ["tu"]})
    assert NOTE in confirm["description_placeholders"]["note"]
