"""A settings form opened from a menu of **Configure** leads back to that
menu with the switch "Back without saving", and saves nothing then.

Home Assistant's dialog has no back button, and Esc is handled by its
frontend alone, so the way back is the last field of the form.
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.data_entry_flow import FlowResultType

from custom_components.bosch_buderus_heating.config_flow import BoschBuderusOptionsFlow
from custom_components.bosch_buderus_heating.ha_schema import validation as vol
from custom_components.bosch_buderus_heating.options_navigation import (
    BACK,
    FORM_PARENTS,
    NavigatingOptionsFlow,
)
from tests.test_connection_runtime import entry_for, settle
from tests.test_managed_connections import choose_connection

PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"


@pytest.mark.parametrize(
    "path",
    [PACKAGE / "strings.json", *sorted((PACKAGE / "translations").glob("*.json"))],
    ids=lambda path: path.stem,
)
def test_every_form_names_its_way_back_like_the_menu_entry(path: Path) -> None:
    data = json.loads(path.read_text("utf-8"))
    steps = data["options"]["step"]
    back = steps["connections"]["menu_options"][BACK]
    for step in FORM_PARENTS:
        assert steps[step]["data"][BACK].startswith(back), (path.stem, step)
        assert steps[step]["data_description"][BACK], (path.stem, step)


def test_every_form_with_a_way_back_and_its_menu_are_steps_of_the_dialog() -> None:
    for step, menu in FORM_PARENTS.items():
        assert hasattr(BoschBuderusOptionsFlow, f"async_step_{step}"), step
        assert hasattr(BoschBuderusOptionsFlow, f"async_step_{menu}"), menu


class _Flow(NavigatingOptionsFlow):
    """A dialog with the main menu and one settings form."""

    def __init__(self) -> None:
        self.answers: list[dict[str, Any]] = []
        self.left: list[str] = []

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> Any:
        return self.async_show_menu(step_id="init", menu_options=["rescan"])

    async def async_step_rescan(self, user_input: dict[str, Any] | None = None) -> Any:
        if user_input is not None:
            self.answers.append(user_input)
            return {"type": "saved"}
        return self.async_show_form(
            step_id="rescan",
            data_schema=vol.Schema({vol.Required("x", default=1): int}),
        )

    async def async_step_other(self, user_input: dict[str, Any] | None = None) -> Any:
        return self.async_show_form(step_id="other", data_schema=vol.Schema({}))

    def _form_left(self, step_id: str) -> None:
        self.left.append(step_id)
        super()._form_left(step_id)


def _flow(hass) -> _Flow:
    flow = _Flow()
    flow.hass = hass
    flow.handler = "x"
    flow.flow_id = "f"
    return flow


async def test_the_way_back_is_the_last_field_and_never_reaches_the_step(hass) -> None:
    flow = _flow(hass)
    shown = await flow.async_step_rescan()
    assert [str(key) for key in shown["data_schema"].schema] == ["x", BACK]
    assert shown["data_schema"]({}) == {"x": 1, BACK: False}
    # Off: the step gets its answer as before, without the switch.
    assert await flow.async_step_rescan({"x": 2, BACK: False}) == {"type": "saved"}
    assert flow.answers == [{"x": 2}]
    # On: back to the menu; the step never sees the answer.
    await flow.async_step_rescan()
    result = await flow.async_step_rescan({"x": 3, BACK: True})
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "init"
    assert flow.answers == [{"x": 2}] and flow.left == ["rescan"]
    # An answer without the switch (a step calling a step) passes unchanged.
    assert await flow.async_step_rescan({"x": 4}) == {"type": "saved"}
    assert flow.answers[-1] == {"x": 4}


async def test_only_listed_forms_and_forms_naming_a_menu_lead_back(hass) -> None:
    flow = _flow(hass)
    plain = await flow.async_step_other()
    assert BACK not in [str(key) for key in plain["data_schema"].schema]
    shown = flow.async_show_form(
        step_id="other", data_schema=vol.Schema({}), back_to="rescan"
    )
    assert [str(key) for key in shown["data_schema"].schema] == [BACK]
    result = await flow.async_step_other({BACK: True})
    assert result["step_id"] == "rescan"
    # A form of a step this dialog does not have gets no way back.
    alone = flow.async_show_form(step_id="notifications", data_schema=vol.Schema({}))
    assert BACK not in [str(key) for key in alone["data_schema"].schema]
    with pytest.raises(ValueError):
        flow.async_show_form(
            step_id="rescan",
            data_schema=vol.Schema({vol.Optional(BACK): bool}),
        )


@pytest.mark.parametrize(
    ("connection", "step", "changed"),
    [
        ("cloud", "connection_enabled", {"enabled": False}),
        ("cloud", "connection_targets", {"targets": []}),
        ("cloud", "connection_polling", {"polling_profile": "cloud_friendly"}),
        ("local", "local_polling", {"interval": 300}),
    ],
)
async def test_a_connection_setting_left_unsaved_returns_to_its_menu(
    hass, enable_custom_integrations, connection, step, changed
) -> None:
    entry, cloud, _ = entry_for(hass)
    access = cloud if connection == "cloud" else "local"
    data, options = deepcopy(dict(entry.data)), deepcopy(dict(entry.options))
    result = await choose_connection(hass, entry, access)
    flow_id = result["flow_id"]
    assert step in result["menu_options"]
    result = await hass.config_entries.options.async_configure(
        flow_id, {"next_step_id": step}
    )
    assert result["step_id"] == step
    assert [str(key) for key in result["data_schema"].schema][-1] == BACK
    with patch.object(hass.config_entries, "async_reload", AsyncMock()) as reload:
        result = await hass.config_entries.options.async_configure(
            flow_id, {**changed, BACK: True}
        )
        await settle(hass)
        reload.assert_not_awaited()
    # No outcome page: straight back to the menu of the access.
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "connection"
    assert dict(entry.data) == data and dict(entry.options) == options
    # The menu goes on working: the same form again, then up the menus.
    result = await hass.config_entries.options.async_configure(
        flow_id, {"next_step_id": step}
    )
    assert result["step_id"] == step
    result = await hass.config_entries.options.async_configure(
        flow_id, {**changed, BACK: True}
    )
    result = await hass.config_entries.options.async_configure(
        flow_id, {"next_step_id": BACK}
    )
    assert result["step_id"] == "connections"
    hass.config_entries.options.async_abort(flow_id)
