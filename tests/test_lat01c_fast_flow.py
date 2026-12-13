"""LAT01 C: the dialog "Fast reads (10 s)" with the real options flow."""

import pytest
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.entity_use import entity_use
from custom_components.bosch_buderus_heating.local_polling.capacity import (
    FastEstimate,
)
from tests.helpers.local_runtime import running_local_owner as running_local_owner
from tests.helpers.options_menu import connection_choice
from tests.test_entity_use import register
from tests.test_lat01c_fast import _gave
from tests.test_local_flow import imported, submit
from tests.test_local_flow import journal as journal
from tests.test_local_flow import supported as supported
from tests.test_managed_pointt import eventually

SLOW = 30
POWER = "/heatSources/compressor/powerElecActual"
MODULATION = "/heatSources/actualModulation"

pytestmark = pytest.mark.usefixtures("socket_enabled", "enable_custom_integrations")


class _Entity:
    def __init__(self, unique_id, path):
        self.unique_id, self.resource_path = unique_id, path
        self.shows_local_reading = True
        gateway = type("Gateway", (), {"gateway_id": "000123"})()
        self.coordinator = type("Coordinator", (), {"gateway": gateway})()


async def _local_access(hass, running_local_owner):
    entry, management, target, _backend, _clients, probes = running_local_owner
    manager = hass.config_entries.options
    result = await imported(hass, entry, target)
    result = await submit(hass, manager, result, {"confirm": True})
    result = await submit(hass, manager, result, {"confirm": True})
    assert result["reason"] == "local_setup_complete"
    local = next(
        key
        for key, value in management.current().bindings.items()
        if value.adapter == "k40_local"
    )
    connection = management.current().bindings[local].connection_id
    runtime = entry.runtime_data.connections
    await eventually(
        lambda: (
            runtime.source_driver(local) is not None
            and runtime.source_driver(local).service is not None
            and runtime.local_state(local) is not None
            and runtime.local_state(local).current_observations
        ),
        timeout=SLOW,
    )
    return entry, management, connection, runtime.source_driver(local), probes


async def _open(hass, entry, connection):
    manager = hass.config_entries.options
    result = await manager.async_init(entry.entry_id)
    result = await submit(hass, manager, result, {"next_step_id": "connections"})
    result = await submit(
        hass, manager, result, connection_choice(hass, result, connection)
    )
    return manager, result


def _estimate(percent):
    return FastEstimate(20, percent, 5.0, 1)


async def test_fast_reads_are_chosen_confirmed_and_saved_without_a_restart(
    hass, running_local_owner, monkeypatch
):
    entry, management, connection, driver, probes = await _local_access(
        hass, running_local_owner
    )
    use = entity_use(hass, entry)
    use.note("sensor", _Entity("000123:fast_power", POWER))
    use.note("sensor", _Entity("000123:fast_modulation", MODULATION))
    power = register(hass, entry, "sensor", "000123:fast_power", disabled=False)
    modulation = register(
        hass, entry, "sensor", "000123:fast_modulation", disabled=False
    )
    use.refresh()
    _gave(driver.service, driver.service._clock(), POWER)
    _gave(driver.service, driver.service._clock(), MODULATION)
    started = len(probes)

    manager, result = await _open(hass, entry, connection)
    assert "local_fast" in result["menu_options"]
    result = await submit(hass, manager, result, {"next_step_id": "local_fast"})
    assert result["step_id"] == "local_fast"
    schema = result["data_schema"].schema
    selector = next(value for key, value in schema.items() if key == "entities")
    assert {power, modulation} <= set(selector.config["include_entities"])
    defaults = result["data_schema"]({})
    assert defaults["enabled"] is False
    # No saved choice: the proposal, compressor power first.
    assert defaults["entities"][:2] == [power, modulation]
    placeholders = result["description_placeholders"]
    assert "%" in placeholders["load"] and placeholders["note"] == ""

    estimates = {"value": _estimate(101)}
    monkeypatch.setattr(
        driver, "fast_estimate", lambda paths: estimates["value"], raising=False
    )
    choice = {"enabled": True, "entities": [power, modulation]}
    result = await submit(hass, manager, result, choice)
    assert result["errors"] == {"base": "local_fast_overload"}
    assert result["description_placeholders"]["percent"] == "101"
    estimates["value"] = _estimate(80)
    result = await submit(hass, manager, result, choice)
    assert result["step_id"] == "local_fast_confirm"
    assert result["description_placeholders"]["percent"] == "80"
    result = await submit(hass, manager, result, {"confirm": False})
    assert result["step_id"] == "local_fast"
    estimates["value"] = _estimate(100)
    result = await submit(hass, manager, result, choice)
    assert result["step_id"] == "local_fast_confirm"
    result = await submit(hass, manager, result, {"confirm": True})
    assert result["step_id"] == "result_connection_saved"
    saved = management.current().to_options()["connections"][connection]
    assert saved["local_fast"] == {"enabled": True, "paths": [POWER, MODULATION]}
    await hass.async_block_till_done()
    assert len(probes) == started  # no new start check: no restart
    assert driver.service.inventory.is_fast(
        driver.service.inventory.records[POWER].request
    )
    monkeypatch.undo()

    manager, result = await _open(hass, entry, connection)
    assert (
        "Fast reads: 2 values every 10 s."
        in result["description_placeholders"]["status"]
    )
    result = await submit(hass, manager, result, {"next_step_id": "local_fast"})
    assert result["data_schema"]({})["entities"] == [power, modulation]
    assert result["data_schema"]({})["enabled"] is True
    monkeypatch.setattr(
        driver, "fast_estimate", lambda paths: _estimate(79), raising=False
    )
    result = await submit(hass, manager, result, {"enabled": True, "entities": [power]})
    assert result["step_id"] == "result_connection_saved"
    saved = management.current().to_options()["connections"][connection]
    assert saved["local_fast"] == {"enabled": True, "paths": [POWER]}
    monkeypatch.undo()

    # The entity disabled: listed as not read fast; saved again, it is gone.
    er.async_get(hass).async_update_entity(
        power, disabled_by=er.RegistryEntryDisabler.USER
    )
    use.refresh()
    manager, result = await _open(hass, entry, connection)
    result = await submit(hass, manager, result, {"next_step_id": "local_fast"})
    note = result["description_placeholders"]["note"]
    assert "entity disabled" in note
    assert result["data_schema"]({})["entities"] == []
    result = await submit(hass, manager, result, {"enabled": False, "entities": []})
    assert result["step_id"] == "result_connection_saved"
    saved = management.current().to_options()["connections"][connection]
    assert saved["local_fast"] == {"enabled": False, "paths": []}
    assert len(probes) == started


async def test_more_than_ten_values_are_refused(hass, running_local_owner):
    entry, management, connection, driver, _probes = await _local_access(
        hass, running_local_owner
    )
    from custom_components.bosch_buderus_heating.local_polling.policy import (
        CLASSES,
    )

    paths = [
        template
        for template, kind in CLASSES.items()
        if kind == "live"
        and template.startswith("/heatSources/")
        and "{" not in template
    ][:11]
    assert len(paths) == 11
    use = entity_use(hass, entry)
    ids = []
    for number, path in enumerate(paths):
        use.note("sensor", _Entity(f"000123:fast_{number}", path))
        ids.append(
            register(hass, entry, "sensor", f"000123:fast_{number}", disabled=False)
        )
        _gave(driver.service, driver.service._clock(), path)
    use.refresh()
    manager, result = await _open(hass, entry, connection)
    result = await submit(hass, manager, result, {"next_step_id": "local_fast"})
    before = management.current()
    result = await submit(hass, manager, result, {"enabled": True, "entities": ids})
    assert result["errors"] == {"entities": "local_fast_too_many"}
    assert management.current() == before


async def test_only_enabled_entities_are_offered_and_icom_has_no_fast_reads(
    hass, running_local_owner, monkeypatch
):
    entry, _management, connection, driver, _probes = await _local_access(
        hass, running_local_owner
    )
    use = entity_use(hass, entry)
    use.note("sensor", _Entity("000123:fast_power", POWER))
    use.note("sensor", _Entity("000123:fast_power_copy", POWER))
    shown = register(hass, entry, "sensor", "000123:fast_power", disabled=False)
    hidden = register(hass, entry, "sensor", "000123:fast_power_copy", disabled=True)
    use.refresh()
    _gave(driver.service, driver.service._clock(), POWER)
    manager, result = await _open(hass, entry, connection)
    result = await submit(hass, manager, result, {"next_step_id": "local_fast"})
    schema = result["data_schema"].schema
    selector = next(value for key, value in schema.items() if key == "entities")
    offered = set(selector.config["include_entities"])
    # The path has an enabled entity; its disabled twin is not offered.
    assert shown in offered and hidden not in offered

    from custom_components.bosch_buderus_heating import connection_flow, local_fast

    monkeypatch.setattr(local_fast, "is_icom_connection", lambda data: True)
    monkeypatch.setattr(connection_flow, "is_icom_connection", lambda data: True)
    assert local_fast.fast_choice(hass, entry, connection) is None
    manager, result = await _open(hass, entry, connection)
    assert "local_fast" not in result["menu_options"]
