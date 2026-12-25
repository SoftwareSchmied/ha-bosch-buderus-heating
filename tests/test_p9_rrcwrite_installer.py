"""R-11, L-18: the installer settings of a room controller in the options
dialog, through a real setup against the fake cloud.

The heating system type of heating circuit 1 and the EMS interface are
changed only after a page that names the change and asks for a
confirmation; one request, read back, never repeated; after a heating type
change every heating curve value is read again. No entity writes them.
Synthetic values; expected, untested on a real controller.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.bosch_buderus_heating import rrc_installer
from custom_components.bosch_buderus_heating.cloud_hold import GRACE_CYCLES
from tests.helpers.options_menu import menu_note
from tests.helpers.rrc_cloud import RrcCloud, load_tree
from tests.test_p9_rrcwrite_controls import (
    BLIP,
    FAILURES,
    _cycle,
    _entries,
    add_leaf,
    legacy_setup_path,  # noqa: F401  (autouse fixture)
    no_wait,
    setup,
    teardown,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

TYPE = rrc_installer.HEATING_TYPE_PATH
EMS = rrc_installer.EMS_PATH
CURVES = {
    "/heatingCircuits/hc1/heatCurveMin": 25.0,
    "/heatingCircuits/hc1/minSupply": 20.0,
    "/heatingCircuits/hc1/heatCurveMax": 45.0,
    "/heatingCircuits/hc1/maxSupply": 55.0,
}


def installer_tree(*, firmware: str = "05.04.00", **changes: Any):
    tree = load_tree("rrc/ct200-shapes.json")
    leaves: list[dict[str, Any]] = [
        {"id": TYPE, "type": "stringValue", "writeable": 1, "value": "radiator"},
        {"id": EMS, "type": "stringValue", "writeable": 1, "value": "true"},
        *(
            {
                "id": path,
                "type": "floatValue",
                "writeable": 0,
                "unitOfMeasure": "C",
                "value": value,
            }
            for path, value in CURVES.items()
        ),
    ]
    for leaf in leaves:
        add_leaf(tree, {**leaf, **changes.get(leaf["id"], {})})
    shown = tree[rrc_installer.FIRMWARE_PATH]
    tree[rrc_installer.FIRMWARE_PATH] = replace(shown, value=firmware)
    return tree


async def open_dialog(hass: HomeAssistant, entry) -> dict[str, Any]:
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.MENU
    return result


async def choose(hass: HomeAssistant, entry, key: str) -> dict[str, Any]:
    """Open the installer settings and choose one; the value form."""
    menu = await open_dialog(hass, entry)
    assert "rrc_installer" in menu["menu_options"]
    listing = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "rrc_installer"}
    )
    assert listing["step_id"] == "rrc_installer"
    options = listing["data_schema"].schema["setting"].config["options"]
    values = [item["value"] for item in options]
    assert f"1:{key}" in values
    return await hass.config_entries.options.async_configure(
        listing["flow_id"], {"setting": f"1:{key}"}
    )


def offered(result: dict[str, Any]) -> list[str]:
    return list(result["data_schema"].schema["value"].config["options"])


async def test_no_entity_writes_the_installer_settings(hass: HomeAssistant) -> None:
    cloud = RrcCloud(installer_tree())
    entry, _clock, stack = await setup(hass, cloud)
    try:
        for domain, unique_id in _entries(hass, entry):
            if domain in ("select", "switch", "number", "text"):
                assert ":heatingCircuits:hc1:type:" not in f"{unique_id}:", unique_id
                assert "interfaces:ems:enabled" not in unique_id, unique_id
    finally:
        await teardown(hass, entry, stack)


async def test_the_heating_type_is_changed_after_the_confirmation(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(installer_tree())
    entry, _clock, stack = await setup(hass, cloud)
    try:
        no_wait(entry)
        form = await choose(hass, entry, rrc_installer.HEATING_TYPE)
        assert form["step_id"] == "rrc_installer_value"
        assert offered(form) == ["floor", "convector"]
        placeholders = form["description_placeholders"]
        # The values by the names of the selection, never raw.
        assert placeholders["current"] == "Radiators"
        assert "45" in placeholders["curve"] and "55" in placeholders["curve"]
        confirm = await hass.config_entries.options.async_configure(
            form["flow_id"], {"value": "floor"}
        )
        assert confirm["step_id"] == "rrc_installer_confirm_heating_type"
        assert confirm["description_placeholders"]["current"] == "Radiators"
        assert confirm["description_placeholders"]["value"] == "Underfloor heating"
        # Without the confirmation nothing is sent.
        again = await hass.config_entries.options.async_configure(
            confirm["flow_id"], {"confirm": False}
        )
        assert again["errors"] == {"confirm": "rrc_installer_confirm_required"}
        assert cloud.written() == []
        cloud.single.clear()
        done = await hass.config_entries.options.async_configure(
            confirm["flow_id"], {"confirm": True}
        )
        assert cloud.written() == [("PUT", TYPE, "floor")]
        # Every heating curve value is read again after the change.
        for path in CURVES:
            assert path in cloud.single, path
        await menu_note(hass, done, "rrc_installer_heating_type_changed")
    finally:
        await teardown(hass, entry, stack)


async def test_the_ems_interface_is_switched_off_after_the_confirmation(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(installer_tree())
    entry, _clock, stack = await setup(hass, cloud)
    try:
        no_wait(entry)
        form = await choose(hass, entry, rrc_installer.EMS_INTERFACE)
        assert offered(form) == ["false"]
        confirm = await hass.config_entries.options.async_configure(
            form["flow_id"], {"value": "false"}
        )
        assert confirm["step_id"] == "rrc_installer_confirm_ems_interface"
        # "On" to "Off", not "true" to "false".
        assert confirm["description_placeholders"]["current"] == "On"
        assert confirm["description_placeholders"]["value"] == "Off"
        done = await hass.config_entries.options.async_configure(
            confirm["flow_id"], {"confirm": True}
        )
        assert cloud.written() == [("PUT", EMS, "false")]
        await menu_note(hass, done, "rrc_installer_ems_interface_changed")
    finally:
        await teardown(hass, entry, stack)


async def test_older_firmware_offers_no_ems_interface(hass: HomeAssistant) -> None:
    cloud = RrcCloud(installer_tree(firmware="01.07.00"))
    entry, _clock, stack = await setup(hass, cloud)
    try:
        menu = await open_dialog(hass, entry)
        listing = await hass.config_entries.options.async_configure(
            menu["flow_id"], {"next_step_id": "rrc_installer"}
        )
        values = [
            item["value"]
            for item in listing["data_schema"].schema["setting"].config["options"]
        ]
        assert f"1:{rrc_installer.HEATING_TYPE}" in values
        assert f"1:{rrc_installer.EMS_INTERFACE}" not in values
    finally:
        await teardown(hass, entry, stack)


async def test_without_writable_settings_the_menu_has_no_entry(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(installer_tree(**{TYPE: {"writeable": 0}, EMS: {"writeable": 0}}))
    entry, _clock, stack = await setup(hass, cloud)
    try:
        menu = await open_dialog(hass, entry)
        assert "rrc_installer" not in menu["menu_options"]
    finally:
        await teardown(hass, entry, stack)


async def test_a_value_changed_meanwhile_is_not_overwritten(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(installer_tree())
    entry, _clock, stack = await setup(hass, cloud)
    try:
        no_wait(entry)
        form = await choose(hass, entry, rrc_installer.HEATING_TYPE)
        confirm = await hass.config_entries.options.async_configure(
            form["flow_id"], {"value": "floor"}
        )
        cloud.tree[TYPE] = replace(cloud.tree[TYPE], value="convector")
        result = await hass.config_entries.options.async_configure(
            confirm["flow_id"], {"confirm": True}
        )
        assert result["errors"] == {"base": "rrc_installer_changed"}
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


@pytest.mark.parametrize(
    ("failure", "errors"),
    [
        ("403", {"write_refused"}),
        ("429", {"write_rate_limited"}),
        ("timeout", {"rrc_not_confirmed", "rrc_failed"}),
        ("not_taken", {"rrc_not_confirmed"}),
        ("404", {"rrc_failed", "write_refused"}),
        ("500", {"rrc_not_confirmed", "rrc_failed"}),
    ],
)
async def test_a_failed_change_is_sent_once_and_reported(
    hass: HomeAssistant, failure: str, errors: set[str]
) -> None:
    cloud = RrcCloud(installer_tree())
    entry, _clock, stack = await setup(hass, cloud)
    try:
        no_wait(entry)
        form = await choose(hass, entry, rrc_installer.HEATING_TYPE)
        confirm = await hass.config_entries.options.async_configure(
            form["flow_id"], {"value": "convector"}
        )
        FAILURES[failure](cloud, TYPE)
        result = await hass.config_entries.options.async_configure(
            confirm["flow_id"], {"confirm": True}
        )
        assert result["errors"]["base"] in errors
        assert cloud.written() == [("PUT", TYPE, "convector")]
    finally:
        await teardown(hass, entry, stack)


async def test_the_menu_entry_follows_the_cloud_through_real_cycles(
    hass: HomeAssistant,
) -> None:
    """Gone once the cloud hold ends (a confirmation then sends nothing),
    back with the cloud."""
    cloud = RrcCloud(installer_tree())
    entry, clock, stack = await setup(hass, cloud)
    try:
        no_wait(entry)
        coordinator = entry.runtime_data.coordinators[0]
        form = await choose(hass, entry, rrc_installer.HEATING_TYPE)
        confirm = await hass.config_entries.options.async_configure(
            form["flow_id"], {"value": "floor"}
        )
        cloud.bulk_error = BLIP
        for _ in range(GRACE_CYCLES + 1):
            await _cycle(hass, coordinator, clock)
        assert not coordinator.cloud_holding()
        assert not coordinator.last_update_success
        menu = await open_dialog(hass, entry)
        assert "rrc_installer" not in menu["menu_options"]
        result = await hass.config_entries.options.async_configure(
            confirm["flow_id"], {"confirm": True}
        )
        assert result.get("errors"), result
        assert cloud.written() == []
        cloud.bulk_error = None
        clock.now += 300
        await _cycle(hass, coordinator, clock)
        assert coordinator.last_update_success
        menu = await open_dialog(hass, entry)
        assert "rrc_installer" in menu["menu_options"]
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)
