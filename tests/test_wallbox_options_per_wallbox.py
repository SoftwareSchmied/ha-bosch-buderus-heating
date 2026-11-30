"""X118: the wallbox settings per wallbox, with the entry setting as the
fallback. Synthetic data only; no real wallbox was involved."""

import copy
import json
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.data import tokens_to_data
from custom_components.bosch_buderus_heating.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.bosch_buderus_heating.pointt import AuthTokens, Gateway
from custom_components.bosch_buderus_heating.pointt.exceptions import ResourceNotFound
from custom_components.bosch_buderus_heating.wallbox_charge_log_action import (
    _async_read_one,
)
from custom_components.bosch_buderus_heating.wallbox_control import (
    OPTION_AUTHENTICATE,
    OPTION_AUTHENTICATION_NAME,
    authentication_name,
)
from custom_components.bosch_buderus_heating.wallbox_entities import (
    _authentication_allowed,
)
from custom_components.bosch_buderus_heating.wallbox_history import (
    OPTION_WALLBOX_HISTORY,
    history_enabled,
)
from custom_components.bosch_buderus_heating.wallbox_options import (
    OPTION_WALLBOXES,
    coordinator_settings,
    wallbox_key,
    wallbox_settings,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.managed_runtime import wait_for_sources, wallbox_coordinators
from tests.helpers.options_menu import outcome

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

ROOT = "custom_components.bosch_buderus_heating"
FIXTURE = Path(__file__).parent / "fixtures/contracts/pointt-wallbox/cp0-control.json"
GW_A = "wallbox-A"
GW_B = "wallbox-B"


# The stored settings -------------------------------------------------------


def test_a_wallbox_block_wins_per_setting_and_the_entry_fills_the_rest():
    options = {
        OPTION_AUTHENTICATE: True,
        OPTION_AUTHENTICATION_NAME: "Entry",
        OPTION_WALLBOX_HISTORY: False,
        OPTION_WALLBOXES: {
            wallbox_key(GW_B): {
                OPTION_WALLBOX_HISTORY: True,
                OPTION_AUTHENTICATE: False,
            }
        },
    }
    assert wallbox_settings(options, GW_A) == {
        OPTION_AUTHENTICATE: True,
        OPTION_AUTHENTICATION_NAME: "Entry",
        OPTION_WALLBOX_HISTORY: False,
    }
    assert wallbox_settings(options, GW_B) == {
        OPTION_AUTHENTICATE: False,
        OPTION_AUTHENTICATION_NAME: "Entry",
        OPTION_WALLBOX_HISTORY: True,
    }


def test_broken_blocks_and_foreign_keys_are_ignored():
    base = {OPTION_WALLBOX_HISTORY: True, "connections": {"keep": 1}}
    for blocks in (None, [], "x", {wallbox_key(GW_A): "x"}, {wallbox_key(GW_A): None}):
        assert wallbox_settings({**base, OPTION_WALLBOXES: blocks}, GW_A) == {
            OPTION_WALLBOX_HISTORY: True
        }
    # A block only holds the three wallbox settings.
    foreign = {OPTION_WALLBOXES: {wallbox_key(GW_A): {"connections": {}, "x": 1}}}
    assert wallbox_settings({**base, **foreign}, GW_A) == {OPTION_WALLBOX_HISTORY: True}
    assert wallbox_settings(None, GW_A) == {}


def test_the_key_of_a_wallbox_does_not_contain_its_identifier():
    key = wallbox_key(GW_A)
    assert GW_A not in key
    assert len(key) == 24
    assert key != wallbox_key(GW_B)


# Two wallboxes in a running Home Assistant ---------------------------------


def entry(hass, gateways, options=None):
    config = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        data={
            "brand": "buderus",
            "gateway_ids": list(gateways),
            **tokens_to_data(AuthTokens("synthetic-access", "synthetic-refresh", 4e9)),
        },
        options={"polling_profile": "standard", **(options or {})},
    )
    config.add_to_hass(hass)
    return config


def cloud(gateways):
    data = json.loads(FIXTURE.read_text())
    calls = []

    async def section(gateway, name):
        return copy.deepcopy(data[name])

    async def leaf(gateway, path):
        if path not in data["leaves"]:
            raise ResourceNotFound(path, 404)
        return copy.deepcopy(data["leaves"][path])

    async def gateway_state(gateway, path):
        raise ResourceNotFound(path, 404)

    async def history(gateway, kind, start, end):
        calls.append((gateway, kind))
        raise ResourceNotFound(kind, 404)

    return calls, (
        patch(
            ROOT + ".PointTClient.get_gateways",
            AsyncMock(
                return_value=tuple(
                    Gateway(gateway, device_type="commodule") for gateway in gateways
                )
            ),
        ),
        patch(ROOT + ".PointTClient.get_wallbox_section", side_effect=section),
        patch(ROOT + ".PointTClient.get_wallbox_leaf", side_effect=leaf),
        patch(
            ROOT + ".PointTClient.get_wallbox_gateway_state", side_effect=gateway_state
        ),
        patch(ROOT + ".PointTClient.get_wallbox_history", side_effect=history),
        patch(ROOT + "._async_load_startup_data", AsyncMock()),
        patch(ROOT + ".async_setup_notifications", AsyncMock(return_value=())),
    )


@pytest.fixture
def two_wallboxes():
    calls, patches = cloud((GW_A, GW_B))
    with ExitStack() as stack:
        for item in patches:
            stack.enter_context(item)
        yield calls


@pytest.fixture
def one_wallbox():
    calls, patches = cloud((GW_A,))
    with ExitStack() as stack:
        for item in patches:
            stack.enter_context(item)
        yield calls


def defaults(form):
    return {str(marker): marker.default() for marker in form["data_schema"].schema}


def by_gateway(config):
    return {item.gateway.gateway_id: item for item in wallbox_coordinators(config)}


async def test_two_wallboxes_get_their_own_settings(hass, two_wallboxes):
    calls = two_wallboxes
    config = entry(hass, (GW_A, GW_B), {OPTION_AUTHENTICATE: True})
    assert await hass.config_entries.async_setup(config.entry_id)
    await wait_for_sources(hass, config, 2)
    await hass.async_block_till_done()
    flows = hass.config_entries.options
    with patch.object(hass.config_entries, "async_schedule_reload"):
        menu = await flows.async_init(config.entry_id)
        assert "wallbox" in menu["menu_options"]
        choice = await flows.async_configure(
            menu["flow_id"], {"next_step_id": "wallbox"}
        )
        assert choice["type"] is FlowResultType.FORM
        assert choice["step_id"] == "wallbox_choice"
        assert choice["last_step"] is False
        offered = choice["data_schema"].schema["wallbox"].config["options"]
        assert offered[0]["value"] == "back"
        assert sorted(item["value"] for item in offered[1:]) == sorted(
            (wallbox_key(GW_A), wallbox_key(GW_B))
        )
        # Both devices have the same name, so the number tells them apart;
        # the cloud identifiers are never shown.
        assert [item["label"] for item in offered[1:]] == ["Wallbox (1)", "Wallbox (2)"]
        assert not any(GW_A in str(item) or GW_B in str(item) for item in offered)

        # Back leads to the menu.
        back = await flows.async_configure(choice["flow_id"], {"wallbox": "back"})
        assert back["type"] is FlowResultType.MENU

        # The second wallbox: the form shows the entry setting at first.
        choice = await flows.async_configure(
            back["flow_id"], {"next_step_id": "wallbox"}
        )
        form = await flows.async_configure(
            choice["flow_id"], {"wallbox": wallbox_key(GW_B)}
        )
        assert form["step_id"] == "wallbox"
        assert defaults(form) == {
            OPTION_AUTHENTICATE: True,
            OPTION_AUTHENTICATION_NAME: "",
            OPTION_WALLBOX_HISTORY: False,
        }
        invalid = await flows.async_configure(
            form["flow_id"],
            {OPTION_AUTHENTICATE: False, OPTION_AUTHENTICATION_NAME: "x" * 65},
        )
        assert invalid["errors"] == {OPTION_AUTHENTICATION_NAME: "wallbox_name_invalid"}
        assert OPTION_WALLBOXES not in config.options
        saved = await flows.async_configure(
            invalid["flow_id"],
            {
                OPTION_AUTHENTICATE: False,
                OPTION_AUTHENTICATION_NAME: " Carport ",
                OPTION_WALLBOX_HISTORY: True,
            },
        )
        assert await outcome(hass, saved) == "wallbox_saved"

    # Only the block of the second wallbox; the entry setting stays.
    assert config.options[OPTION_WALLBOXES] == {
        wallbox_key(GW_B): {
            OPTION_AUTHENTICATE: False,
            OPTION_AUTHENTICATION_NAME: "Carport",
            OPTION_WALLBOX_HISTORY: True,
        }
    }
    assert config.options[OPTION_AUTHENTICATE] is True
    assert OPTION_WALLBOX_HISTORY not in config.options
    assert OPTION_AUTHENTICATION_NAME not in config.options

    # Each wallbox follows its own settings.
    calls.clear()
    assert await hass.config_entries.async_reload(config.entry_id)
    await wait_for_sources(hass, config, 2)
    await hass.async_block_till_done()
    wallboxes = by_gateway(config)
    first, second = wallboxes[GW_A], wallboxes[GW_B]
    assert coordinator_settings(first)[OPTION_AUTHENTICATE] is True
    assert coordinator_settings(second)[OPTION_AUTHENTICATE] is False
    assert authentication_name(first) == ""
    assert authentication_name(second) == "Carport"
    assert not history_enabled(coordinator_settings(first))
    assert history_enabled(coordinator_settings(second))
    for coordinator in (first, second):
        await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert calls
    assert {gateway for gateway, _kind in calls} == {GW_B}
    # The start button and the start itself ask the setting of their wallbox.
    view = SimpleNamespace(firmware=(5, 1, 0))
    assert _authentication_allowed(first, view) is True
    assert _authentication_allowed(second, view) is False
    # The charge log action is refused without a request only where it is off.
    calls.clear()
    with pytest.raises(ServiceValidationError) as refused:
        await _async_read_one(first, {})
    assert refused.value.translation_key == "wallbox_history_disabled"
    assert calls == []
    with pytest.raises(HomeAssistantError) as failed:
        await _async_read_one(second, {})
    assert failed.value.translation_key != "wallbox_history_disabled"
    assert [gateway for gateway, _kind in calls] == [GW_B]

    # Opened again, each form shows what applies to its wallbox.
    with patch.object(hass.config_entries, "async_schedule_reload"):
        menu = await flows.async_init(config.entry_id)
        choice = await flows.async_configure(
            menu["flow_id"], {"next_step_id": "wallbox"}
        )
        form = await flows.async_configure(
            choice["flow_id"], {"wallbox": wallbox_key(GW_A)}
        )
        assert defaults(form)[OPTION_AUTHENTICATE] is True
        assert defaults(form)[OPTION_WALLBOX_HISTORY] is False
        flows.async_abort(form["flow_id"])
        menu = await flows.async_init(config.entry_id)
        choice = await flows.async_configure(
            menu["flow_id"], {"next_step_id": "wallbox"}
        )
        form = await flows.async_configure(
            choice["flow_id"], {"wallbox": wallbox_key(GW_B)}
        )
        assert defaults(form) == {
            OPTION_AUTHENTICATE: False,
            OPTION_AUTHENTICATION_NAME: "Carport",
            OPTION_WALLBOX_HISTORY: True,
        }
        flows.async_abort(form["flow_id"])

    # The new block stays out of the diagnostics.
    diagnostics = json.dumps(await async_get_config_entry_diagnostics(hass, config))
    for private in ("Carport", wallbox_key(GW_B), wallbox_key(GW_A), GW_A, GW_B):
        assert private not in diagnostics
    assert await hass.config_entries.async_unload(config.entry_id)
    await hass.async_block_till_done()


async def test_a_vanished_choice_starts_the_step_again(hass, two_wallboxes):
    config = entry(hass, (GW_A, GW_B))
    assert await hass.config_entries.async_setup(config.entry_id)
    await wait_for_sources(hass, config, 2)
    await hass.async_block_till_done()
    flows = hass.config_entries.options
    menu = await flows.async_init(config.entry_id)
    choice = await flows.async_configure(menu["flow_id"], {"next_step_id": "wallbox"})
    with patch(
        ROOT + ".wallbox_flow.wallboxes_of",
        return_value=(by_gateway(config)[GW_A],),
    ):
        # The chosen wallbox is gone: the single one left gets the entry form.
        form = await flows.async_configure(
            choice["flow_id"], {"wallbox": wallbox_key(GW_B)}
        )
    assert form["step_id"] == "wallbox"
    flows.async_abort(form["flow_id"])
    assert await hass.config_entries.async_unload(config.entry_id)
    await hass.async_block_till_done()


async def test_a_single_wallbox_saves_the_entry_setting_and_drops_its_block(
    hass, one_wallbox
):
    # From a time with two wallboxes, the one left still has its own block.
    config = entry(
        hass,
        (GW_A,),
        {
            OPTION_WALLBOX_HISTORY: False,
            OPTION_WALLBOXES: {
                wallbox_key(GW_A): {OPTION_WALLBOX_HISTORY: True},
                wallbox_key(GW_B): {OPTION_WALLBOX_HISTORY: True},
            },
        },
    )
    assert await hass.config_entries.async_setup(config.entry_id)
    await wait_for_sources(hass, config, 1)
    await hass.async_block_till_done()
    flows = hass.config_entries.options
    with patch.object(hass.config_entries, "async_schedule_reload"):
        menu = await flows.async_init(config.entry_id)
        form = await flows.async_configure(menu["flow_id"], {"next_step_id": "wallbox"})
        # No choice with a single wallbox; the form shows what applies to it.
        assert form["step_id"] == "wallbox"
        assert defaults(form)[OPTION_WALLBOX_HISTORY] is True
        saved = await flows.async_configure(
            form["flow_id"], {OPTION_AUTHENTICATE: True, OPTION_WALLBOX_HISTORY: False}
        )
        assert await outcome(hass, saved) == "wallbox_saved"
    assert config.options[OPTION_AUTHENTICATE] is True
    assert config.options[OPTION_WALLBOX_HISTORY] is False
    # The block of the running wallbox is gone, so the entry setting applies;
    # the one of a wallbox that is not running stays.
    assert config.options[OPTION_WALLBOXES] == {
        wallbox_key(GW_B): {OPTION_WALLBOX_HISTORY: True}
    }
    assert not history_enabled(coordinator_settings(by_gateway(config)[GW_A]))
    assert await hass.config_entries.async_unload(config.entry_id)
    await hass.async_block_till_done()
