"""A form opened from a list of **Configure** (a holiday, a schedule, the
controls of a system) leads back to that list with the switch "Back without
saving", and saves and sends nothing then. A list that opens its single
entry at once is skipped on the way back: it leads to the menu instead.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.data_entry_flow import FlowResultType, section
from homeassistant.helpers.selector import (
    BooleanSelector,
    DateSelector,
    NumberSelector,
    NumberSelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TimeSelector,
)

from custom_components.bosch_buderus_heating.config_flow import BoschBuderusOptionsFlow
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.ha_schema import validation as vol
from custom_components.bosch_buderus_heating.options_navigation import (
    BACK,
    FORM_PARENTS,
    LIST_PARENTS,
    NavigatingOptionsFlow,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from tests import test_dynamic_controls
from tests.helpers.options_menu import outcome
from tests.test_config_flow import (
    _entry_with_writable_holiday,
    _holiday_form_input,
    _open_existing_holiday,
    _open_new_holiday,
)
from tests.test_heating_controls import TARGET, flow, setup
from tests.test_legacy_holidays import (
    RESOURCES,
    WDDW2_HOLIDAY_PATH,
    flow_entry,
)
from tests.test_legacy_holidays import (
    _start_holiday_options as start_holidays,
)
from tests.test_switch_program_flow import _options, make_flow, open_program


@pytest.fixture
def environment(hass, enable_custom_integrations):
    yield from test_dynamic_controls.environment.__wrapped__(hass)


def fields(result: dict[str, Any]) -> list[str]:
    return [str(key) for key in result["data_schema"].schema]


def test_every_list_a_form_leads_back_to_is_a_step_of_the_dialog() -> None:
    for list_step, menu in LIST_PARENTS.items():
        assert list_step in FORM_PARENTS.values(), list_step
        assert hasattr(BoschBuderusOptionsFlow, f"async_step_{list_step}")
        assert hasattr(BoschBuderusOptionsFlow, f"async_step_{menu}")


class _Flow(NavigatingOptionsFlow):
    """The main menu, the list of systems and the form of one system."""

    def __init__(self, systems: int) -> None:
        self.systems = systems
        self.answers: list[dict[str, Any]] = []

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> Any:
        return self.async_show_menu(step_id="init", menu_options=["controls"])

    async def async_step_controls(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        if self.systems == 1 or user_input is not None:
            return await self.async_step_operate()
        return self.async_show_form(
            step_id="controls",
            data_schema=vol.Schema({vol.Required("installation"): str}),
        )

    async def async_step_operate(self, user_input: dict[str, Any] | None = None) -> Any:
        if user_input is not None:
            self.answers.append(user_input)
            return {"type": "saved"}
        return self.async_show_form(
            step_id="operate",
            data_schema=vol.Schema({vol.Required("controls", default={}): dict}),
        )


def _flow(hass, systems: int) -> _Flow:
    flow = _Flow(systems)
    flow.hass = hass
    flow.handler = "x"
    flow.flow_id = "f"
    return flow


async def test_back_leads_to_the_list_or_past_a_list_of_one(hass) -> None:
    several = _flow(hass, 2)
    await several.async_step_controls({"installation": "b"})
    result = await several.async_step_operate({"controls": {}, BACK: True})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "controls"
    # A list that would only open the same form again is skipped.
    single = _flow(hass, 1)
    shown = await single.async_step_controls()
    assert shown["step_id"] == "operate" and fields(shown)[-1] == BACK
    result = await single.async_step_operate({"controls": {}, BACK: True})
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "init"
    assert single.answers == several.answers == []
    # Off: the form saves as before.
    await single.async_step_controls()
    assert await single.async_step_operate({"controls": {}, BACK: False}) == {
        "type": "saved"
    }
    assert single.answers == [{"controls": {}}]


@pytest.mark.parametrize(
    ("field", "selector", "offered"),
    [
        # Home Assistant fills these in itself: the first choice, the
        # lowest number.
        (vol.Required("a"), SelectSelector(SelectSelectorConfig(options=["x"])), True),
        (vol.Required("a"), NumberSelector(NumberSelectorConfig(min=5, max=9)), True),
        (vol.Required("a", default="x"), TextSelector(), True),
        (vol.Required("a", description={"suggested_value": "x"}), TextSelector(), True),
        (vol.Optional("a"), TextSelector(), True),
        (vol.Required("a"), BooleanSelector(), True),
        (
            vol.Required("a", description={"suggested_value": "2026-12-20"}),
            DateSelector(),
            True,
        ),
        # Empty: the form could not be sent without an entry.
        (vol.Required("a"), TextSelector(), False),
        (vol.Required("a", default=""), TextSelector(), False),
        (vol.Required("a", description={"suggested_value": ""}), TextSelector(), False),
        (vol.Required("a"), SelectSelector(SelectSelectorConfig(options=[])), False),
        (vol.Required("a"), str, False),
        # A time and a date: the frontend fills them in with values the
        # selector of Home Assistant 2026.5 refuses (a date with a time).
        (vol.Required("a"), TimeSelector(), False),
        (vol.Required("a"), DateSelector(), False),
        # The fields of a section count as the form's own.
        (vol.Optional("s"), section(vol.Schema({vol.Optional("a"): str})), True),
        (
            vol.Optional("s"),
            section(vol.Schema({vol.Required("a"): TextSelector()})),
            False,
        ),
    ],
)
async def test_a_required_field_that_starts_empty_leaves_no_way_back(
    hass, field, selector, offered
) -> None:
    flow = _flow(hass, 2)
    shown = flow.async_show_form(
        step_id="operate", data_schema=vol.Schema({field: selector})
    )
    assert (BACK in fields(shown)) is offered


def test_a_date_filled_in_with_a_time_is_refused() -> None:
    """What the frontend of Home Assistant 2026.5 puts into a required date
    without a value: the date selector refuses it, so such a date counts as
    empty and its form gets no switch."""
    with pytest.raises(vol.Invalid):
        DateSelector()("2026-12-20T00:00:00")
    assert DateSelector()("2026-12-20") == "2026-12-20"


# Holidays -------------------------------------------------------------------


async def test_a_holiday_left_unsaved_returns_to_the_holiday_list(
    hass, enable_custom_integrations
) -> None:
    entry, coordinator = _entry_with_writable_holiday(hass)
    result = await _open_existing_holiday(hass, entry)
    assert fields(result)[-1] == BACK
    draft = {**_holiday_form_input(result), "holiday_fix_temperature": 18.5}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**draft, BACK: True}
    )
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "holidays"
    coordinator.async_update_holiday.assert_not_awaited()
    coordinator.async_delete_holiday.assert_not_awaited()
    hass.config_entries.options.async_abort(result["flow_id"])
    # Off: the same change is saved as before.
    result = await _open_existing_holiday(hass, entry)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {**draft, BACK: False}
    )
    assert await outcome(hass, result) == "holiday_updated"
    coordinator.async_update_holiday.assert_awaited_once()


async def test_a_new_holiday_offers_no_switch(hass, enable_custom_integrations) -> None:
    """Its dates start empty: the form is sent only with them filled in."""
    entry, _coordinator = _entry_with_writable_holiday(hass)
    result = await _open_new_holiday(hass, entry)
    assert result["step_id"] == "new_holiday"
    assert BACK not in fields(result)


async def test_the_only_holiday_mode_returns_to_the_main_menu(
    hass, enable_custom_integrations
) -> None:
    """The holiday list opens its single entry at once: leaving it leads to
    the main menu, not into the same form again."""
    entry, coordinator = flow_entry(
        hass, {WDDW2_HOLIDAY_PATH: RESOURCES[WDDW2_HOLIDAY_PATH]}
    )
    coordinator.async_write_control = AsyncMock()
    result = await start_holidays(hass, entry)
    assert result["step_id"] == "holiday_mode" and fields(result)[-1] == BACK
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"holiday_mode": "on", BACK: True}
    )
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "init"
    coordinator.async_write_control.assert_not_awaited()
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "holidays"}
    )
    assert result["step_id"] == "holiday_mode"
    hass.config_entries.options.async_abort(result["flow_id"])


# Operating the system ---------------------------------------------------------


async def test_the_controls_of_the_only_system_return_to_the_main_menu(
    hass, enable_custom_integrations
) -> None:
    entry, coordinator, _ = setup(hass)
    before = coordinator.data[TARGET].resource.value
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "controls"}
    )
    assert result["step_id"] == "operate" and fields(result)[-1] == BACK
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"controls": {"changes": {TARGET: 20}}, BACK: True}
    )
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "init"
    coordinator._write_service.async_write_number.assert_not_awaited()
    assert coordinator.data[TARGET].resource.value == before
    # Off: the change is written as before, and the form stays open.
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "controls"}
    )
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"controls": {"changes": {TARGET: 20}}, BACK: False}
    )
    assert result["step_id"] == "operate" and not result["errors"]
    assert coordinator.data[TARGET].resource.value == 20
    hass.config_entries.options.async_abort(result["flow_id"])


async def test_the_controls_of_one_of_several_systems_return_to_their_list(
    hass, enable_custom_integrations
) -> None:
    options, coordinator, _, _ = await flow(hass)
    second = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("second"), options._entry
    )
    second.data = coordinator.data.copy()
    second.last_update_success = True
    options._entry.runtime_data.coordinators = (coordinator, second)
    key = next(iter(options._control_gateways()))
    result = await options.async_step_controls({"installation": key})
    assert result["step_id"] == "operate" and fields(result)[-1] == BACK
    result = await options.async_step_operate(
        {"controls": {"changes": {TARGET: 20}}, BACK: True}
    )
    assert result["step_id"] == "controls"
    coordinator._write_service.async_write_number.assert_not_awaited()


# Schedules ------------------------------------------------------------------


async def test_a_week_left_unsaved_returns_to_the_list_of_schedules(
    hass, environment
) -> None:
    flow, gateway = make_flow(hass, environment)
    week, _ = await open_program(flow)
    assert week["step_id"] == "switch_program_week" and fields(week)[-1] == BACK
    # The action list starts with a choice: the form can be sent as it is.
    await flow.async_step_switch_program_week({"action": "edit", "day": "mo"})
    await flow.async_step_switch_program_day({"point": "0"})
    await flow.async_step_switch_program_point({"time": "06:45", "level": "eco"})
    week = await flow.async_step_switch_program_day({"point": "done"})
    assert "**Monday *:**" in week["description_placeholders"]["week"]
    result = await flow.async_step_switch_program_week({"action": "review", BACK: True})
    assert result["step_id"] == "switch_programs"
    assert gateway.raw_puts == []
    # Chosen again, the week shows the schedule as read, without the draft.
    week, _ = await open_program(flow)
    assert " *:**" not in week["description_placeholders"]["week"]


async def test_a_point_left_unsaved_returns_to_its_day(hass, environment) -> None:
    flow, gateway = make_flow(hass, environment)
    await open_program(flow)
    await flow.async_step_switch_program_week({"action": "edit", "day": "sa"})
    point = await flow.async_step_switch_program_day({"point": "0"})
    assert point["step_id"] == "switch_program_point" and fields(point)[-1] == BACK
    draft = flow._sp_draft
    day = await flow.async_step_switch_program_point(
        {"time": "08:15", "level": "comfort2", "delete": False, BACK: True}
    )
    assert day["step_id"] == "switch_program_day"
    assert flow._sp_draft == draft
    assert day["description_placeholders"]["points"].startswith("08:00")
    # A new point starts without a time: no switch, the time is needed.
    added = await flow.async_step_switch_program_day({"point": "add"})
    assert added["step_id"] == "switch_program_point" and BACK not in fields(added)
    # Off: the point is changed in the draft as before.
    await flow.async_step_switch_program_day({"point": "0"})
    day = await flow.async_step_switch_program_point(
        {"time": "08:15", "level": "comfort2", "delete": False, BACK: False}
    )
    assert day["description_placeholders"]["points"].startswith("08:15")
    assert gateway.raw_puts == []


async def test_a_copy_left_unsaved_returns_to_the_week(hass, environment) -> None:
    flow, gateway = make_flow(hass, environment)
    await open_program(flow)
    copy = await flow.async_step_switch_program_week({"action": "copy", "day": "mo"})
    assert copy["step_id"] == "switch_program_copy" and fields(copy)[-1] == BACK
    draft = flow._sp_draft
    week = await flow.async_step_switch_program_copy({"days": ["sa"], BACK: True})
    assert week["step_id"] == "switch_program_week"
    assert flow._sp_draft == draft and gateway.raw_puts == []


async def test_a_program_type_left_unchosen_returns_to_the_list(
    hass, environment
) -> None:
    flow, gateway = make_flow(hass, environment)
    first = await flow.async_step_switch_programs()
    mode = next(
        option["value"]
        for option in _options(first, "program")
        if option["value"].startswith("mode:")
    )
    shown = await flow.async_step_switch_programs({"program": mode})
    assert shown["step_id"] == "switch_program_mode" and fields(shown)[-1] == BACK
    target = _options(shown, "target")[0]["value"]
    result = await flow.async_step_switch_program_mode({"target": target, BACK: True})
    assert result["step_id"] == "switch_programs"
    assert gateway.raw_puts == []
