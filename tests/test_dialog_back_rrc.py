"""Room controller forms opened from a list of **Configure** lead back to
that list with the switch "Back without saving", and send nothing then.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating.options_navigation import BACK
from custom_components.bosch_buderus_heating.rrc_programs import RrcProgramService
from tests import test_dynamic_controls
from tests import test_rrc_dhw_program as dhw
from tests.helpers.rrc_absence import EventCloud, setup, teardown
from tests.program_kind_helpers import CountingGateway
from tests.test_rrc_events import legacy_setup_path, today  # noqa: F401
from tests.test_rrc_flow import make_flow as make_rrc_flow
from tests.test_rrc_flow import open_point
from tests.test_rrc_program_management import (
    ProgramGateway,
    contract_coordinator,
    make_flow,
    open_program,
    resources,
)
from tests.test_rrc_special_days import entry_values, open_day, open_special_days
from tests.test_rrc_special_days import make_flow as make_event_flow

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture
def environment(hass, enable_custom_integrations):
    yield from test_dynamic_controls.environment.__wrapped__(hass)


@pytest.fixture
def programs(hass):
    """A room controller whose programs can be renamed, copied and deleted."""
    gateway = ProgramGateway(*resources())
    coordinator = contract_coordinator(hass, gateway, device_type="rrc2")
    coordinator._rrc_program_service.sleep = gateway.sleep
    return coordinator, gateway


@pytest.fixture
async def events(hass):
    """A room controller with special days."""
    cloud = EventCloud()
    entry, _coordinator, _clock, _sleeps, stack = await setup(hass, cloud)
    try:
        yield cloud, entry
    finally:
        await teardown(hass, entry, stack)


@pytest.fixture
def dhw_gateway(environment):
    coordinator, client, _ = environment
    coordinator._rrc_program_service = RrcProgramService(client, sleep=AsyncMock())
    return CountingGateway(coordinator, client, dhw.ITEMS)


def fields(result: dict[str, Any]) -> list[str]:
    return [str(key) for key in result["data_schema"].schema]


async def test_a_point_left_unsaved_returns_to_its_day(hass, environment) -> None:
    flow, coordinator = make_rrc_flow(hass, environment)
    point = await open_point(flow)
    assert point["step_id"] == "rrc_point" and fields(point)[-1] == BACK
    day = await flow.async_step_rrc_point(
        {"time": "07:10", "temperature": 22, "delete": False, BACK: True}
    )
    assert day["step_id"] == "rrc_day"
    # A new point and a deletion also lead back to the day.
    add = await flow.async_step_rrc_day({"point": "add"})
    assert add["step_id"] == "rrc_add" and fields(add)[-1] == BACK
    day = await flow.async_step_rrc_add(
        {"time": "12:00", "temperature": 15, BACK: True}
    )
    assert day["step_id"] == "rrc_day"
    delete = await flow.async_step_rrc_day({"point": "delete"})
    assert delete["step_id"] == "rrc_delete" and fields(delete)[-1] == BACK
    day = await flow.async_step_rrc_delete({"points": ["1"], BACK: True})
    assert day["step_id"] == "rrc_day"
    # Off: the change is shown before and after as before; nothing is sent.
    await flow.async_step_rrc_day({"point": "1"})
    confirm = await flow.async_step_rrc_point(
        {"time": "07:10", "temperature": 22, "delete": False, BACK: False}
    )
    assert confirm["step_id"] == "rrc_confirm"
    coordinator.client.put_resource_value.assert_not_awaited()


async def test_a_program_left_unsaved_returns_to_the_list(hass, programs) -> None:
    coordinator, gateway = programs
    flow = make_flow(hass, coordinator, gateway)
    schedule = await open_program(flow)
    assert schedule["step_id"] == "rrc_schedule" and fields(schedule)[-1] == BACK
    result = await flow.async_step_rrc_schedule({"action": "edit", BACK: True})
    assert result["step_id"] == "rrc_programs"
    new = await flow.async_step_rrc_programs({"program": "new:1"})
    assert new["step_id"] == "rrc_program_new" and fields(new)[-1] == BACK
    result = await flow.async_step_rrc_program_new({"name": "Neu", BACK: True})
    assert result["step_id"] == "rrc_programs"
    assert gateway.sent == []


@pytest.mark.parametrize("action", ["rename", "copy_program", "delete", "copy"])
async def test_an_action_left_unsaved_returns_to_the_program(
    hass, programs, action
) -> None:
    coordinator, gateway = programs
    flow = make_flow(hass, coordinator, gateway)
    await open_program(flow)
    form = await flow.async_step_rrc_schedule({"action": action, "day": "mo"})
    assert fields(form)[-1] == BACK
    answer = {
        "rename": {"name": "Wohnen"},
        "copy_program": {"name": "Kopie"},
        "delete": {"confirm": True},
        "copy": {"days": ["tu"]},
    }[action]
    step = getattr(flow, f"async_step_{form['step_id']}")
    result = await step({**answer, BACK: True})
    assert result["step_id"] == "rrc_schedule"
    assert gateway.sent == []


async def test_a_special_day_left_unsaved_returns_to_the_special_days(
    hass, events
) -> None:
    cloud, entry = events
    flow = make_event_flow(hass, entry)
    # A new special day starts without a name: it is needed to send it.
    new = await open_day(flow)
    assert BACK not in fields(new)
    days = await open_special_days(flow)
    listed = [
        item["value"]
        for item in days["data_schema"].schema["event"].config["options"]
        if item["value"] not in ("back", "new")
    ]
    form = await flow.async_step_rrc_special_days({"event": listed[0]})
    assert form["step_id"] == "rrc_special_day" and fields(form)[-1] == BACK
    result = await flow.async_step_rrc_special_day(
        {**entry_values(type="mo"), BACK: True}
    )
    assert result["step_id"] == "rrc_special_days"
    assert cloud.written() == []


async def test_the_hot_water_week_returns_to_the_room_controller_list(
    hass, dhw_gateway
) -> None:
    dhw.resets_to_default(dhw_gateway)
    flow, week = await dhw.open_dhw_week(hass, dhw_gateway)
    assert week["step_id"] == "switch_program_week_rrc_dhw"
    assert fields(week)[-1] == BACK
    # Reset asks first; leaving that question leads back to the week.
    ask = await flow.async_step_switch_program_week({"action": "reset"})
    assert ask["step_id"] == "switch_program_reset_rrc_dhw"
    assert fields(ask)[-1] == BACK
    week = await flow.async_step_switch_program_reset_rrc_dhw(
        {"confirm": True, BACK: True}
    )
    assert week["step_id"] == "switch_program_week_rrc_dhw"
    # The answer goes to the step of the form shown.
    result = await flow.async_step_switch_program_week_rrc_dhw(
        {"action": "edit", BACK: True}
    )
    assert result["step_id"] == "rrc_programs"
    assert dhw_gateway.deletes == [] and dhw_gateway.puts == 0
