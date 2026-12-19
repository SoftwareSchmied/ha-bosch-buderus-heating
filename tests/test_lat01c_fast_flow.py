"""LAT01 C: the dialog "Fast reads (10 s)" with the real options flow."""

import pytest
from homeassistant.data_entry_flow import section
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


def _notes(result):
    """The notes of the page: its sections without fields."""
    return [
        str(key)
        for key, value in result["data_schema"].schema.items()
        if isinstance(value, section)
    ]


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
    # The load is a note of its own (a translated section), only numbers
    # fill it in; nothing else to note.
    assert _notes(result) == ["load"]
    assert placeholders["now"].isdigit() and placeholders["fast"].isdigit()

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
    # The menu entry names the state in its own translation; the status
    # text built by the server leaves the fast reads out.
    assert "local_fast_on" in result["menu_options"]
    assert "local_fast" not in result["menu_options"]
    assert result["description_placeholders"]["fast_count"] == "2"
    assert "Fast reads" not in result["description_placeholders"]["status"]
    result = await submit(hass, manager, result, {"next_step_id": "local_fast_on"})
    assert result["step_id"] == "local_fast"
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
    # RV095B2 F5: its only value disabled, nothing is read fast.
    assert "local_fast_none" in result["menu_options"]
    result = await submit(hass, manager, result, {"next_step_id": "local_fast_none"})
    assert "ignored_disabled" in _notes(result)
    assert result["description_placeholders"]["ignored_disabled"] == power
    assert result["data_schema"]({})["entities"] == []
    result = await submit(hass, manager, result, {"enabled": False, "entities": []})
    assert result["step_id"] == "result_connection_saved"
    saved = management.current().to_options()["connections"][connection]
    assert saved["local_fast"] == {"enabled": False, "paths": []}
    assert len(probes) == started


async def _two_saved(hass, running_local_owner, monkeypatch):
    entry, management, connection, driver, _probes = await _local_access(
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
    monkeypatch.setattr(
        driver, "fast_estimate", lambda paths: _estimate(30), raising=False
    )
    management.set_local_fast(management.edit(connection), True, [POWER, MODULATION])
    return entry, management, connection, driver, power, modulation


async def test_saving_keeps_a_saved_value_the_gateway_does_not_give_now(
    hass, running_local_owner, monkeypatch
):
    """RV095B2 F3: a saved value that answers 404 now is shown as not read
    now and stays chosen; saving the page unchanged keeps it, and it is read
    fast again once the gateway gives it."""
    from custom_components.bosch_buderus_heating.local_api.catalog import (
        request_for_path,
    )
    from custom_components.bosch_buderus_heating.local_read import (
        ReadResult,
        ReadState,
    )

    entry, management, connection, driver, power, modulation = await _two_saved(
        hass, running_local_owner, monkeypatch
    )
    inventory = driver.service.inventory
    item = request_for_path(MODULATION)
    inventory.accept(
        ReadResult(item, ReadState.PATH_ERROR, 404, problem="not_found"),
        driver.service._clock(),
    )
    assert not inventory.is_fast(item)
    manager, result = await _open(hass, entry, connection)
    result = await submit(hass, manager, result, {"next_step_id": "local_fast_on"})
    assert _notes(result) == ["load", "unread"]
    assert result["description_placeholders"]["unread"] == modulation
    defaults = result["data_schema"]({})
    assert defaults == {
        "enabled": True,
        "entities": [power, modulation],
        "back": False,
    }
    # Submitted with the way back off: saved as before.
    result = await submit(hass, manager, result, defaults)
    assert result["step_id"] == "result_connection_saved"
    saved = management.current().to_options()["connections"][connection]
    assert saved["local_fast"] == {"enabled": True, "paths": [POWER, MODULATION]}
    _gave(driver.service, driver.service._clock(), MODULATION)
    assert inventory.is_fast(item)
    # Removed in the page: gone.
    manager, result = await _open(hass, entry, connection)
    result = await submit(hass, manager, result, {"next_step_id": "local_fast_on"})
    result = await submit(hass, manager, result, {"enabled": True, "entities": [power]})
    saved = management.current().to_options()["connections"][connection]
    assert saved["local_fast"] == {"enabled": True, "paths": [POWER]}


async def test_a_declined_confirmation_shows_the_choice_just_made(
    hass, running_local_owner, monkeypatch
):
    """RV095B2 F6: the confirmation declined, the page shows the choice just
    made (switch on, the chosen values), not the saved one."""
    entry, management, connection, driver, _power, modulation = await _two_saved(
        hass, running_local_owner, monkeypatch
    )
    management.set_local_fast(management.edit(connection), False, [POWER, MODULATION])
    monkeypatch.setattr(
        driver, "fast_estimate", lambda paths: _estimate(85), raising=False
    )
    manager, result = await _open(hass, entry, connection)
    result = await submit(hass, manager, result, {"next_step_id": "local_fast"})
    assert result["data_schema"]({})["enabled"] is False
    result = await submit(
        hass, manager, result, {"enabled": True, "entities": [modulation]}
    )
    assert result["step_id"] == "local_fast_confirm"
    result = await submit(hass, manager, result, {"confirm": False})
    assert result["step_id"] == "local_fast"
    assert result["data_schema"]({}) == {
        "enabled": True,
        "entities": [modulation],
        "back": False,
    }
    saved = management.current().to_options()["connections"][connection]
    assert saved["local_fast"] == {"enabled": False, "paths": [POWER, MODULATION]}
    # Submitted again and confirmed: saved.
    result = await submit(
        hass, manager, result, {"enabled": True, "entities": [modulation]}
    )
    assert result["step_id"] == "local_fast_confirm"
    result = await submit(hass, manager, result, {"confirm": True})
    saved = management.current().to_options()["connections"][connection]
    assert saved["local_fast"] == {"enabled": True, "paths": [MODULATION]}


async def test_without_a_load_the_choice_is_saved_without_the_check(
    hass, running_local_owner, monkeypatch
):
    """RV095B2 (REPAIRS K10): while the access does not run, the load cannot
    be worked out: the page says so and saves without the 80/100 % check."""
    entry, _management, connection, driver, power, modulation = await _two_saved(
        hass, running_local_owner, monkeypatch
    )
    monkeypatch.setattr(driver, "fast_estimate", lambda paths: None, raising=False)
    manager, result = await _open(hass, entry, connection)
    result = await submit(hass, manager, result, {"next_step_id": "local_fast_on"})
    assert _notes(result) == ["load_unknown"]
    result = await submit(
        hass, manager, result, {"enabled": True, "entities": [power, modulation]}
    )
    assert result["step_id"] == "result_connection_saved"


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


class _Twin(_Entity):
    def __init__(self, unique_id, path, local):
        super().__init__(unique_id, path)
        self.shows_local_reading = local


async def test_a_path_with_twins_offers_and_proposes_its_local_entity(
    hass, running_local_owner
):
    """A path shown by a cloud entity and by its local twin: one entity is
    offered and proposed, the local one; the cloud one only while the local
    one is disabled. The saved path opens with the local entity again."""
    entry, management, connection, driver, _probes = await _local_access(
        hass, running_local_owner
    )
    management.set_local_values(management.edit(connection), True)
    use = entity_use(hass, entry)
    # The cloud entity sorts first; the choice must not depend on that.
    use.note("sensor", _Twin("000123:a_modulation_cloud", MODULATION, False))
    use.note("sensor", _Twin("000123:b_modulation_local", MODULATION, True))
    cloud = register(hass, entry, "sensor", "000123:a_modulation_cloud", disabled=False)
    local = register(hass, entry, "sensor", "000123:b_modulation_local", disabled=False)
    use.refresh()
    _gave(driver.service, driver.service._clock(), MODULATION)

    manager, result = await _open(hass, entry, connection)
    result = await submit(hass, manager, result, {"next_step_id": "local_fast"})
    selector = next(
        value
        for key, value in result["data_schema"].schema.items()
        if key == "entities"
    )
    assert selector.config["include_entities"] == [local]
    assert result["data_schema"]({})["entities"] == [local]
    result = await submit(hass, manager, result, {"enabled": True, "entities": [local]})
    assert result["step_id"] == "result_connection_saved"
    saved = management.current().to_options()["connections"][connection]
    assert saved["local_fast"] == {"enabled": True, "paths": [MODULATION]}

    manager, result = await _open(hass, entry, connection)
    result = await submit(hass, manager, result, {"next_step_id": "local_fast_on"})
    assert result["data_schema"]({})["entities"] == [local]

    # The local twin disabled: the cloud entity shows the local value.
    er.async_get(hass).async_update_entity(
        local, disabled_by=er.RegistryEntryDisabler.USER
    )
    use.refresh()
    manager, result = await _open(hass, entry, connection)
    result = await submit(hass, manager, result, {"next_step_id": "local_fast_on"})
    selector = next(
        value
        for key, value in result["data_schema"].schema.items()
        if key == "entities"
    )
    assert selector.config["include_entities"] == [cloud]
    assert result["data_schema"]({})["entities"] == [cloud]


async def test_the_page_follows_the_profile_language_not_the_server(
    hass, running_local_owner
):
    """Every text of the page and of the menu entry is a translation: with a
    server in English the German profile sees German texts; the
    placeholders hold only numbers and entity IDs."""
    import re

    from homeassistant.helpers.translation import async_get_translations

    from custom_components.bosch_buderus_heating.const import DOMAIN

    hass.config.language = "en"
    entry, management, connection, _driver, _probes = await _local_access(
        hass, running_local_owner
    )
    use = entity_use(hass, entry)
    use.note("sensor", _Entity("000123:fast_power", POWER))
    power = register(hass, entry, "sensor", "000123:fast_power", disabled=True)
    use.refresh()
    management.set_local_fast(management.edit(connection), True, [POWER])
    manager, result = await _open(hass, entry, connection)
    menu_placeholders = result["description_placeholders"]
    entries = [item for item in result["menu_options"] if item.startswith("local_")]
    assert "local_fast_none" in entries
    result = await submit(hass, manager, result, {"next_step_id": "local_fast_none"})
    notes = _notes(result)
    assert notes == ["load", "no_choice", "ignored_disabled"]
    placeholders = result["description_placeholders"]
    for key, value in placeholders.items():
        assert re.fullmatch(
            r"[0-9]*|[a-z_]+\.[a-z0-9_]+(, [a-z_]+\.[a-z0-9_]+)*", value
        ), (
            key,
            value,
        )
    assert placeholders["ignored_disabled"] == power

    german = await async_get_translations(hass, "de", "options", {DOMAIN})
    step = f"component.{DOMAIN}.options.step.local_fast"
    texts = [german[f"{step}.description"].format(**placeholders)]
    for note in notes:
        texts.append(german[f"{step}.sections.{note}.name"].format(**placeholders))
        texts.append(
            german[f"{step}.sections.{note}.description"].format(**placeholders)
        )
    menu = f"component.{DOMAIN}.options.step.connection.menu_options"
    texts.extend(
        german[f"{menu}.{item}"].format(**menu_placeholders) for item in entries
    )
    page = " ".join(texts)
    assert "Auslastung der Datenpunkte jetzt:" in page
    assert "Nicht schnell gelesen: Entität deaktiviert" in page
    # RV095B2 F5: switched on with nothing read fast: not "aktiv (0/10)".
    assert "Schnell lesen (10 s): aktiv, gerade kein Wert schnell gelesen" in page
    assert "(0/10)" not in page
    for english in ("Load of", "Not read fast", "entity disabled", "Fast reads"):
        assert english not in page


async def test_fast_reads_left_unsaved_return_to_the_access_menu(
    hass, running_local_owner, monkeypatch
):
    """The wish of 13.12.: from *Fast reads (10 s)* one step back to the
    menu of the access, without saving and without closing the dialog."""
    entry, management, connection, _driver, power, _modulation = await _two_saved(
        hass, running_local_owner, monkeypatch
    )
    before = management.current().to_options()["connections"][connection]
    manager, result = await _open(hass, entry, connection)
    result = await submit(hass, manager, result, {"next_step_id": "local_fast_on"})
    assert result["step_id"] == "local_fast"
    assert [str(key) for key in result["data_schema"].schema][-1] == "back"
    result = await submit(
        hass, manager, result, {"enabled": False, "entities": [power], "back": True}
    )
    assert result["type"] == "menu" and result["step_id"] == "connection"
    assert management.current().to_options()["connections"][connection] == before
    manager.async_abort(result["flow_id"])
