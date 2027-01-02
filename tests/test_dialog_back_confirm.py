"""The pages that show a change before it is sent lead back to the form the
change was entered in, still filled in with it, with the switch "Back
without saving"; nothing is sent then. The switch off sends as before. The
two lists that had no "Back" choice (the switch points of a room controller
day, the system for a new holiday) offer it as their first choice.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.data_entry_flow import FlowResultType

from custom_components.bosch_buderus_heating.config_flow import (
    CONF_HOLIDAY_PERIOD,
    BoschBuderusOptionsFlow,
)
from custom_components.bosch_buderus_heating.options_navigation import (
    BACK,
    CONFIRM_FORMS,
    CONFIRM_PAGES,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.recordings.manager import OPTION_IMPORT
from tests import test_dynamic_controls
from tests.helpers.options_menu import outcome
from tests.helpers.rrc_absence import EventCloud, setup, teardown
from tests.test_config_flow import (
    _configure_options,
    _entry_with_writable_holiday,
    _start_holiday_options,
)
from tests.test_cov_flows_auth_recordings import _recordings_flow
from tests.test_rrc_events import legacy_setup_path, today  # noqa: F401
from tests.test_rrc_point_add_delete import (
    ITEMS,
    RrcGateway,
    open_day,
)
from tests.test_rrc_point_add_delete import make_flow as make_rrc_flow
from tests.test_rrc_special_days import entry_values, open_special_days
from tests.test_rrc_special_days import make_flow as make_event_flow
from tests.test_switch_program_flow import _options, make_flow, open_program

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

STRINGS = Path(__file__).parents[1] / "custom_components/bosch_buderus_heating"
# Pages that ask before a change and already lead back without it: a holiday
# deleted or fast reads near the load limit return to their filled-in form,
# removing an access comes from a menu and returns to it, and revoking a
# token returns to the access (its list would be read from the gateway
# again).
OWN_WAY_BACK = frozenset(
    {
        "connection_remove",
        "connection_remove_cloud",
        # OA-UX2: a menu "Switch now" · "← Back" (OA-UX2-S02).
        "cloud_change_confirm",
        "delete_holiday",
        "local_fast_confirm",
        "local_token_revoke",
    }
)


@pytest.fixture
def environment(hass, enable_custom_integrations):
    yield from test_dynamic_controls.environment.__wrapped__(hass)


@pytest.fixture
def rrc(environment):
    from custom_components.bosch_buderus_heating.rrc_programs import RrcProgramService

    coordinator, client, _ = environment
    coordinator._rrc_program_service = RrcProgramService(client, sleep=AsyncMock())
    return RrcGateway(coordinator, client, ITEMS)


@pytest.fixture
async def events(hass):
    cloud = EventCloud()
    entry, _coordinator, _clock, _sleeps, stack = await setup(hass, cloud)
    try:
        yield cloud, entry
    finally:
        await teardown(hass, entry, stack)


def fields(result: dict[str, Any]) -> list[str]:
    return [str(key) for key in result["data_schema"].schema]


def suggested(result: dict[str, Any]) -> dict[str, Any]:
    """The values a form starts with beyond its defaults."""
    return {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if isinstance(key.description, dict) and "suggested_value" in key.description
    }


# The pages ----------------------------------------------------------------------


def test_every_page_before_sending_leads_back_to_a_step_of_the_dialog() -> None:
    for page in CONFIRM_PAGES:
        assert hasattr(BoschBuderusOptionsFlow, f"async_step_{page}"), page
    for form in CONFIRM_FORMS.values():
        assert hasattr(BoschBuderusOptionsFlow, f"async_step_{form}"), form


def test_every_page_before_sending_is_covered() -> None:
    """A new page that asks before sending is either given the switch or
    named here with its own way back."""
    steps = json.loads((STRINGS / "strings.json").read_text(encoding="utf-8"))[
        "options"
    ]["step"]
    asking = {step for step in steps if step.endswith(("_confirm", "_confirm_notes"))}
    assert asking - OWN_WAY_BACK <= CONFIRM_PAGES
    assert not CONFIRM_PAGES & OWN_WAY_BACK


@pytest.mark.parametrize(
    "path",
    [STRINGS / "strings.json", *sorted((STRINGS / "translations").glob("*.json"))],
    ids=lambda path: path.name,
)
def test_the_switch_is_translated_on_every_page(path: Path) -> None:
    steps = json.loads(path.read_text(encoding="utf-8"))["options"]["step"]
    label = steps["operate"]["data"]["back"]
    note = steps["operate"]["data_description"]["back"]
    for page in CONFIRM_PAGES:
        assert steps[page]["data"]["back"] == label, page
        assert steps[page]["data_description"]["back"] == note, page


# Schedules ------------------------------------------------------------------------


async def test_a_schedule_page_leads_back_to_the_week_with_the_draft(
    hass, environment
) -> None:
    hass.config.language = "en"
    flow, gateway = make_flow(hass, environment)
    await open_program(flow)
    await flow.async_step_switch_program_week({"action": "edit", "day": "sa"})
    await flow.async_step_switch_program_day({"point": "0"})
    await flow.async_step_switch_program_point(
        {"time": "08:15", "level": "comfort2", "delete": False}
    )
    await flow.async_step_switch_program_day({"point": "done"})
    confirm = await flow.async_step_switch_program_week({"action": "review"})
    assert confirm["step_id"] == "switch_program_confirm"
    assert fields(confirm) == [BACK]
    draft = flow._sp_draft
    week = await flow.async_step_switch_program_confirm({BACK: True})
    assert week["step_id"] == "switch_program_week"
    assert "**Saturday *:**" in week["description_placeholders"]["week"]
    assert flow._sp_draft == draft and gateway.raw_puts == []
    assert flow._with_draft is False
    # Off: the week is sent as before.
    confirm = await flow.async_step_switch_program_week({"action": "review"})
    done = await flow.async_step_switch_program_confirm({BACK: False})
    assert await outcome(hass, done) == "switch_program_saved"
    ((_path, body),) = gateway.raw_puts
    assert {"dayOfWeek": "Sa", "setpoint": "comfort2", "time": 495} in body


async def test_the_program_type_page_leads_back_with_the_chosen_type(
    hass, environment
) -> None:
    flow, gateway = make_flow(hass, environment)
    first = await flow.async_step_switch_programs()
    key = next(
        option["value"]
        for option in _options(first, "program")
        if option["value"].startswith("mode:")
    )
    shown = await flow.async_step_switch_programs({"program": key})
    assert suggested(shown) == {}
    target = _options(shown, "target")[0]["value"]
    confirm = await flow.async_step_switch_program_mode({"target": target})
    assert confirm["step_id"] == "switch_program_mode_confirm"
    assert fields(confirm) == ["confirm", BACK]
    # Back also with the confirmation switched on: nothing is sent.
    form = await flow.async_step_switch_program_mode_confirm(
        {"confirm": True, BACK: True}
    )
    assert form["step_id"] == "switch_program_mode"
    assert suggested(form) == {"target": target}
    assert gateway.value_puts == []
    # Off: the type is sent as before.
    await flow.async_step_switch_program_mode({"target": target, BACK: False})
    await flow.async_step_switch_program_mode_confirm({"confirm": True, BACK: False})
    assert gateway.value_puts[0][1] == target


# Room controller ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("choice", "answer", "form", "draft"),
    [
        (
            "1",
            {"time": "08:30", "temperature": 18, "delete": False},
            "rrc_point",
            {"time": "08:30", "temperature": 18.0},
        ),
        (
            "1",
            {"time": "08:00", "temperature": 17, "delete": True},
            "rrc_point",
            {"delete": True},
        ),
        (
            "add",
            {"time": "12:00", "temperature": 15},
            "rrc_add",
            {"time": "12:00", "temperature": 15.0},
        ),
        ("delete", {"points": ["0", "1"]}, "rrc_delete", {"points": ["0", "1"]}),
    ],
    ids=["changed", "deleted", "added", "several_deleted"],
)
async def test_a_switch_point_page_leads_back_to_its_form_with_the_draft(
    hass, rrc, choice, answer, form, draft
) -> None:
    flow = make_rrc_flow(hass, rrc)
    await open_day(flow)
    shown = await flow.async_step_rrc_day({"point": choice})
    assert shown["step_id"] == form
    step = getattr(flow, f"async_step_{form}")
    confirm = await step(answer)
    assert confirm["step_id"] == "rrc_confirm" and fields(confirm) == [BACK]
    again = await flow.async_step_rrc_confirm({BACK: True})
    assert again["step_id"] == form
    assert suggested(again) == draft
    assert rrc.puts == 0
    # Off: the change is sent as before.
    confirm = await getattr(flow, f"async_step_{form}")({**answer, BACK: False})
    assert confirm["step_id"] == "rrc_confirm"
    result = await flow.async_step_rrc_confirm({BACK: False})
    assert await outcome(hass, result) == "rrc_program_saved"
    assert rrc.puts == 1


async def test_a_copy_page_leads_back_to_the_chosen_days(hass, rrc) -> None:
    flow = make_rrc_flow(hass, rrc)
    await open_day(flow)
    copy = await flow.async_step_rrc_schedule({"action": "copy", "day": "mo"})
    assert copy["step_id"] == "rrc_copy" and suggested(copy) == {}
    confirm = await flow.async_step_rrc_copy({"days": ["tu", "we"]})
    assert confirm["step_id"] == "rrc_copy_confirm" and fields(confirm) == [BACK]
    again = await flow.async_step_rrc_copy_confirm({BACK: True})
    assert again["step_id"] == "rrc_copy"
    assert suggested(again) == {"days": ["tu", "we"]}
    assert rrc.puts == 0
    await flow.async_step_rrc_copy({"days": ["tu", "we"], BACK: False})
    result = await flow.async_step_rrc_copy_confirm({BACK: False})
    assert await outcome(hass, result) == "rrc_schedule_saved"
    assert rrc.puts == 1


async def test_a_special_day_page_leads_back_to_the_entered_day(hass, events) -> None:
    cloud, entry = events
    flow = make_event_flow(hass, entry)
    await open_special_days(flow)
    await flow.async_step_rrc_special_days({"event": "new"})
    entered = entry_values(type="su", name="Brückentag")
    confirm = await flow.async_step_rrc_special_day(entered)
    assert confirm["step_id"] == "rrc_special_day_confirm"
    assert fields(confirm) == [BACK]
    form = await flow.async_step_rrc_special_day_confirm({BACK: True})
    assert form["step_id"] == "rrc_special_day"
    assert suggested(form) == entered
    assert cloud.written() == []
    # Filled in, the new day can be left as well; off, it is sent as before.
    assert fields(form)[-1] == BACK
    await flow.async_step_rrc_special_day({**entered, BACK: False})
    result = await flow.async_step_rrc_special_day_confirm({BACK: False})
    assert await outcome(hass, result) == "rrc_special_day_saved"
    assert len(cloud.written()) == 1


async def test_the_switch_points_of_a_day_lead_back_to_the_week(hass, rrc) -> None:
    flow = make_rrc_flow(hass, rrc)
    day = await open_day(flow)
    selector = day["data_schema"].schema["point"].config
    assert selector["options"][0]["value"] == BACK
    assert selector["translation_key"] == "rrc_point_choice"
    week = await flow.async_step_rrc_day({"point": BACK})
    assert week["step_id"] == "rrc_schedule"
    assert rrc.puts == 0


# Recordings ---------------------------------------------------------------------


async def test_deleting_the_statistics_leads_back_to_the_filled_form(hass) -> None:
    entry, flow = _recordings_flow(hass, enabled=False)
    manager = SimpleNamespace(
        available=list,
        ledgers={},
        request_run=MagicMock(),
        async_delete_statistics=AsyncMock(return_value=3),
    )
    with patch(
        "custom_components.bosch_buderus_heating.recordings_flow.managers_of",
        return_value=[manager],
    ):
        await flow.async_step_recordings()
        confirm = await flow.async_step_recordings(
            {OPTION_IMPORT: True, "delete_statistics": True}
        )
        assert confirm["step_id"] == "recordings_delete"
        assert fields(confirm) == ["confirm", BACK]
        form = await flow.async_step_recordings_delete({"confirm": True, BACK: True})
        assert form["step_id"] == "recordings"
        assert suggested(form) == {OPTION_IMPORT: True, "delete_statistics": True}
        manager.async_delete_statistics.assert_not_awaited()
        assert entry.options.get(OPTION_IMPORT) is None
        # Off: deleted as before.
        await flow.async_step_recordings(
            {OPTION_IMPORT: True, "delete_statistics": True, BACK: False}
        )
        done = await flow.async_step_recordings_delete({"confirm": True, BACK: False})
    assert done["step_id"] == "result_recordings_deleted"
    manager.async_delete_statistics.assert_awaited_once()


# Holidays -----------------------------------------------------------------------


async def test_the_system_for_a_new_holiday_leads_back_to_the_holidays(hass) -> None:
    from copy import deepcopy

    entry, first = _entry_with_writable_holiday(hass)
    first.async_create_holiday = AsyncMock()
    second = SimpleNamespace(
        hass=hass,
        holiday_timezones={},
        gateway=Gateway("gateway-two", model="MX400"),
        data=deepcopy(first.data),
        async_create_holiday=AsyncMock(),
        async_update_holiday=AsyncMock(),
    )
    entry.runtime_data.coordinators = (first, second)
    entry.runtime_data.gateways = (first.gateway, second.gateway)
    result = await _start_holiday_options(hass, entry)
    result = await _configure_options(
        hass, result["flow_id"], {CONF_HOLIDAY_PERIOD: "create"}
    )
    assert result["step_id"] == "holiday_gateway"
    selector = result["data_schema"].schema["holiday_gateway"].config
    assert selector["options"][0]["value"] == BACK
    assert selector["translation_key"] == "navigation"
    result = await _configure_options(
        hass, result["flow_id"], {"holiday_gateway": BACK}
    )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "holidays"
    assert not result["errors"]
    first.async_create_holiday.assert_not_awaited()
    second.async_create_holiday.assert_not_awaited()
    hass.config_entries.options.async_abort(result["flow_id"])
