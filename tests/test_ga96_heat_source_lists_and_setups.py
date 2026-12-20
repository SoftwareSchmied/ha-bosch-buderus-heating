"""GA96 (Q4, Q9): the lists of a heat source and the setups of an entry.

Q4: ``/heatSources/hs<n>/info`` and ``/heatSources/delayTimer`` give only a
count of their entries (a diagnostic sensor, disabled by default, without
attributes); the diagnostics add their field names, never a value. Q9: the
diagnostics name the last setups of an entry with a fixed reason and the
time. Every value here is constructed; nothing confirms the behaviour on a
real installation.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import EntityCategory
from homeassistant.core import CoreState
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import entry_reloads
from custom_components.bosch_buderus_heating import (
    heat_source_lists as lists,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.diagnostics import (
    _capability_diagnostics,
    async_get_config_entry_diagnostics,
)
from custom_components.bosch_buderus_heating.heat_source_list_sensor import (
    HeatSourceListCountSensor,
    track_heat_source_list_sensors,
)
from custom_components.bosch_buderus_heating.icom_inventory import TreeInventory
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.resource_catalog import (
    CapabilityMaturity,
    capability_maturity,
    supports_entity,
    unknown_entity_kind,
    unknown_never_entity,
)
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from tests.circuit_control_helpers import coordinator_for
from tests.ha_test_helpers import MockConfigEntry
from tests.test_write_guards import _Lifecycle

INFO = "/heatSources/hs1/info"
INFO2 = "/heatSources/hs2/info"
DELAY = "/heatSources/delayTimer"
SECRET = "S3CR3T-VALUE"
NUMBER = 7654321


def info_payload(path: str = INFO, entries: int = 3) -> dict[str, object]:
    return {
        "id": path,
        "type": "systeminfo",
        "writeable": 0,
        "recordable": 0,
        "values": [
            {"alpha": SECRET, "betaValue": NUMBER, "x123456": "hidden name"}
            for _ in range(entries)
        ],
    }


def delay_payload(entries: int = 2) -> dict[str, object]:
    return {
        "id": DELAY,
        "type": "arrayData",
        "writeable": 0,
        "recordable": 0,
        "values": [SECRET] * entries,
    }


def resources(*payloads: dict[str, object]) -> dict[str, object]:
    return {
        str(payload["id"]): parse_resource(payload, path=str(payload["id"]))
        for payload in payloads
    }


# Q4: the paths and the form ------------------------------------------------------


@pytest.mark.parametrize(
    ("path", "listed"),
    [
        (INFO, True),
        ("/heatSources/hs12/info", True),
        (DELAY, True),
        ("/heatSources/hs0/info", False),
        ("/heatSources/info", False),
        ("/heatSources/hs1/info/x", False),
        ("/heatSources/hs1/delayTimer", False),
        ("/heatingCircuits/hc1/info", False),
    ],
)
def test_only_the_two_lists_are_entry_lists(path, listed):
    assert lists.is_entry_list(path) is listed


def test_the_structure_has_field_names_and_counts_but_no_value():
    shape = lists.structure(
        [
            {"alpha": SECRET, "betaValue": NUMBER, "x123456": SECRET},
            {"alpha": SECRET, 5: SECRET},
            SECRET,
            NUMBER,
        ]
    )
    assert shape == {
        "entries": 4,
        "entry_kinds": {"number": 1, "object": 2, "string": 1},
        "field_names": ["alpha", "betaValue"],
        # A name with many digits and one that is no text are only counted.
        "other_field_names": 2,
    }
    text = json.dumps(shape)
    assert SECRET not in text and str(NUMBER) not in text and "x123456" not in text


def test_the_field_names_are_bounded():
    many = {
        f"field{chr(97 + index // 26)}{chr(97 + index % 26)}": 1 for index in range(40)
    }
    shape = lists.structure([many])
    assert len(shape["field_names"]) == lists.MAX_FIELD_NAMES
    assert shape["other_field_names"] == 40 - lists.MAX_FIELD_NAMES


def test_the_count_follows_the_entries():
    found = resources(info_payload(entries=3), delay_payload(entries=2))
    assert lists.entry_count(found[INFO]) == 3
    assert lists.entry_count(found[DELAY]) == 2
    # One object instead of a list is one entry.
    single = parse_resource({**info_payload(), "values": {"alpha": SECRET}}, path=INFO)
    assert lists.entry_count(single) == 1
    empty = parse_resource({**info_payload(), "values": []}, path=INFO)
    assert lists.entry_count(empty) == 0
    scalar = parse_resource({"id": INFO, "type": "floatValue", "value": 1.0}, path=INFO)
    assert lists.entry_count(scalar) is None
    other = parse_resource({**info_payload(), "id": "/heatSources/info"})
    assert lists.entry_count(other) is None
    assert lists.entry_count(None) is None


@pytest.mark.parametrize("path", [INFO, INFO2, DELAY])
def test_no_generic_entity_for_the_lists(path):
    payload = delay_payload() if path == DELAY else info_payload(path)
    resource = parse_resource(payload, path=path)
    assert capability_maturity(path) is CapabilityMaturity.UNDERSTOOD
    assert not supports_entity(resource)
    assert unknown_entity_kind(resource) is None
    # Understood: never cleaned up as an unknown structure.
    assert unknown_never_entity(resource)
    assert build_sensor_descriptions({path: resource}) == ()


def test_the_resource_diagnostics_show_the_structure_only():
    found = resources(info_payload(), delay_payload())
    report = _capability_diagnostics(found[INFO], None, {}, 0)
    assert report["entry_structure"] == {
        "entries": 3,
        "entry_kinds": {"object": 3},
        "field_names": ["alpha", "betaValue"],
        "other_field_names": 1,
    }
    assert _capability_diagnostics(found[DELAY], None, {}, 0)["entry_structure"] == {
        "entries": 2,
        "entry_kinds": {"string": 2},
        "field_names": [],
        "other_field_names": 0,
    }
    text = json.dumps(report)
    assert SECRET not in text and str(NUMBER) not in text
    plain = parse_resource(
        {"id": "/heatSources/hs1/x", "type": "floatValue", "value": 1}
    )
    assert "entry_structure" not in _capability_diagnostics(plain, None, {}, 0)


def test_the_survey_of_the_local_tree_shows_the_structure_only():
    tree = {
        "/heatSources": {
            "id": "/heatSources",
            "type": "refEnum",
            "references": [{"id": "/heatSources/hs1"}, {"id": DELAY}],
        },
        "/heatSources/hs1": {
            "id": "/heatSources/hs1",
            "type": "refEnum",
            "references": [{"id": INFO}, {"id": "/heatSources/hs1/TB0"}],
        },
        INFO: info_payload(),
        DELAY: delay_payload(),
        "/heatSources/hs1/TB0": {
            "id": "/heatSources/hs1/TB0",
            "type": "floatValue",
            "value": 1,
        },
    }
    inventory = TreeInventory()
    inventory.begin(0.0, "2026-12-01T00:00:00+00:00")
    step = 0.0
    while (path := inventory.next_path(step)) is not None:
        step += 1
        if path in tree:
            inventory.answered(path, tree[path])
        else:
            inventory.refused(path, "http_404")
    report = inventory.diagnostics(step)
    paths = {item["path"]: item for item in report["paths"]}
    assert paths[INFO]["entry_structure"]["field_names"] == ["alpha", "betaValue"]
    assert paths[INFO]["entry_structure"]["entries"] == 3
    assert paths[DELAY]["entry_structure"]["entry_kinds"] == {"string": 2}
    assert "entry_structure" not in paths["/heatSources/hs1/TB0"]
    text = json.dumps(report)
    assert SECRET not in text and str(NUMBER) not in text


# Q4: the count sensor -----------------------------------------------------------


async def test_the_count_sensor_shows_the_number_only(hass):
    hass.config.language = "en"
    coordinator = coordinator_for(hass, resources(info_payload(entries=3)))
    sensor = HeatSourceListCountSensor(coordinator, INFO)
    assert sensor.entity_category is EntityCategory.DIAGNOSTIC
    assert not sensor.entity_registry_enabled_default
    assert sensor.unique_id == "gateway:heatSources:hs1:info:entries"
    assert sensor.name == "Heat source info (entries)"
    assert sensor.resource_path == INFO
    assert sensor.available and sensor.native_value == 3
    assert sensor.extra_state_attributes is None
    assert sensor.device_class is None and sensor.native_unit_of_measurement is None


async def test_the_count_sensor_names(hass):
    hass.config.language = "de"
    found = resources(info_payload(), info_payload(INFO2), delay_payload())
    coordinator = coordinator_for(hass, found)
    assert HeatSourceListCountSensor(coordinator, INFO).name == (
        "Wärmeerzeuger-Info (Einträge)"
    )
    assert HeatSourceListCountSensor(coordinator, INFO2).name == (
        "Wärmeerzeuger-Info (Einträge) 2"
    )
    assert HeatSourceListCountSensor(coordinator, DELAY).name == (
        "Verzögerungszeiten Wärmeerzeuger (Einträge)"
    )
    hass.config.language = "cs"
    assert HeatSourceListCountSensor(coordinator, DELAY).name == (
        "Časovače zpoždění zdroje tepla (položky)"
    )


async def test_a_reading_that_is_no_longer_current_shows_no_count(hass):
    coordinator = coordinator_for(hass, resources(info_payload()))
    coordinator.data[INFO] = replace(
        coordinator.data[INFO], last_success=datetime.now(UTC) - timedelta(days=30)
    )
    sensor = HeatSourceListCountSensor(coordinator, INFO)
    assert sensor.native_value is None and not sensor.available


async def test_the_sensors_are_added_per_list_also_later(hass):
    coordinator = coordinator_for(hass, resources(info_payload()))
    added: list = []
    lifecycle = _Lifecycle()
    track_heat_source_list_sensors(lifecycle, coordinator, added.extend)
    assert [entity.resource_path for entity in added] == [INFO]
    # A list found later (and a reading that is none) adds only its count.
    coordinator.resources.update(
        resources(delay_payload(), info_payload(INFO2))
        | resources({"id": "/heatSources/hs1/TB0", "type": "floatValue", "value": 1})
    )
    coordinator.async_update_listeners()
    assert sorted(entity.resource_path for entity in added) == [DELAY, INFO, INFO2]
    coordinator.async_update_listeners()
    assert len(added) == 3
    lifecycle.unload()


async def test_a_stored_list_adds_its_sensor_before_the_first_reading(hass):
    coordinator = coordinator_for(hass, {})
    coordinator._stored_resources = resources(delay_payload())
    added: list = []
    lifecycle = _Lifecycle()
    track_heat_source_list_sensors(lifecycle, coordinator, added.extend)
    assert [entity.resource_path for entity in added] == [DELAY]
    lifecycle.unload()


# Q9: the setups of an entry ----------------------------------------------------


@pytest.mark.parametrize(
    ("first", "starting", "pending", "reason"),
    [
        (True, True, None, entry_reloads.START),
        (True, False, None, entry_reloads.UNKNOWN),
        (False, True, None, entry_reloads.UNKNOWN),
        (False, False, ("options", 100.0), entry_reloads.OPTIONS),
        (True, True, ("reauth", 100.0), entry_reloads.REAUTH),
        # A cause noted too long ago explains nothing.
        (False, False, ("options", 100.0 - 121.0), entry_reloads.UNKNOWN),
        (True, True, ("options", 100.0 - 121.0), entry_reloads.START),
    ],
)
def test_the_reason_of_a_setup(first, starting, pending, reason):
    assert (
        entry_reloads.setup_reason(
            first=first, starting=starting, pending=pending, now=100.0
        )
        == reason
    )


async def test_the_first_setup_while_starting_is_the_start(hass):
    hass.set_state(CoreState.not_running)
    try:
        assert entry_reloads.note_setup(hass, "entry") == entry_reloads.START
    finally:
        hass.set_state(CoreState.running)
    assert entry_reloads.note_setup(hass, "entry") == entry_reloads.UNKNOWN
    report = entry_reloads.diagnostics(hass, "entry")
    assert report["setups_since_start"] == 2
    assert [item["reason"] for item in report["recent"]] == ["start", "unknown"]
    assert report["last"] == report["recent"][-1]
    assert datetime.fromisoformat(report["last"]["at"]).tzinfo is not None


async def test_a_noted_cause_is_used_once(hass):
    entry_reloads.note_cause(hass, "entry", entry_reloads.REAUTH)
    # A later cause that keeps a fresh one does not replace it.
    entry_reloads.note_cause(hass, "entry", entry_reloads.OPTIONS, replace=False)
    assert entry_reloads.note_setup(hass, "entry") == entry_reloads.REAUTH
    assert entry_reloads.note_setup(hass, "entry") == entry_reloads.UNKNOWN
    entry_reloads.note_cause(hass, "entry", "something else")
    assert entry_reloads.note_setup(hass, "entry") == entry_reloads.UNKNOWN


async def test_a_cause_noted_long_ago_is_not_the_reason(hass, monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(entry_reloads, "monotonic", lambda: now[0])
    entry_reloads.note_cause(hass, "entry", entry_reloads.OPTIONS)
    now[0] += entry_reloads.PENDING_SECONDS + 1
    assert entry_reloads.note_setup(hass, "entry") == entry_reloads.UNKNOWN


async def test_only_the_last_setups_are_kept(hass):
    for _ in range(entry_reloads.MAX_RECENT + 3):
        entry_reloads.note_setup(hass, "entry")
    report = entry_reloads.diagnostics(hass, "entry")
    assert report["setups_since_start"] == entry_reloads.MAX_RECENT + 3
    assert len(report["recent"]) == entry_reloads.MAX_RECENT
    entry_reloads.forget(hass, "entry")
    assert entry_reloads.diagnostics(hass, "entry") == {
        "setups_since_start": 0,
        "last": None,
        "recent": [],
    }


async def test_an_enabled_entity_is_the_reason_of_the_next_setup(hass):
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    other = MockConfigEntry(domain="other", data={})
    other.add_to_hass(hass)
    registry = er.async_get(hass)
    ours = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway:a",
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    theirs = registry.async_get_or_create(
        "sensor",
        "other",
        "b",
        config_entry=other,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    unsubscribe = entry_reloads.async_listen_entity_changes(hass)
    try:
        # Another integration's entity and a renamed entity are no cause.
        registry.async_update_entity(theirs.entity_id, disabled_by=None)
        registry.async_update_entity(ours.entity_id, name="Renamed")
        await hass.async_block_till_done()
        assert entry_reloads.note_setup(hass, other.entry_id) == "unknown"
        assert entry_reloads.note_setup(hass, entry.entry_id) == "unknown"
        # Disabling it is no cause either: Home Assistant does not reload.
        registry.async_update_entity(ours.entity_id, disabled_by=None)
        registry.async_update_entity(
            ours.entity_id, disabled_by=er.RegistryEntryDisabler.USER
        )
        await hass.async_block_till_done()
        # The enabling before the disabling was noted, the disabling not.
        assert entry_reloads.note_setup(hass, entry.entry_id) == "entity_change"
        registry.async_update_entity(ours.entity_id, disabled_by=None)
        await hass.async_block_till_done()
        assert entry_reloads.note_setup(hass, entry.entry_id) == "entity_change"
        # Disabling an enabled entity alone is no cause.
        registry.async_update_entity(
            ours.entity_id, disabled_by=er.RegistryEntryDisabler.USER
        )
        await hass.async_block_till_done()
        assert entry_reloads.note_setup(hass, entry.entry_id) == "unknown"
    finally:
        unsubscribe()


async def test_the_setup_of_an_entry_is_noted_and_reported(hass, monkeypatch):
    import custom_components.bosch_buderus_heating as package

    monkeypatch.setattr(package, "async_load_auth_histories", AsyncMock())
    monkeypatch.setattr(
        package, "_async_setup_legacy_entry", AsyncMock(return_value=True)
    )
    entry = MockConfigEntry(domain=DOMAIN, data={"brand": "buderus"}, version=1)
    entry.add_to_hass(hass)
    entry_reloads.note_cause(hass, entry.entry_id, entry_reloads.OPTIONS)
    assert await package.async_setup_entry(hass, entry)
    report = await async_get_config_entry_diagnostics(hass, entry)
    assert report["entry_setups"]["setups_since_start"] == 1
    assert report["entry_setups"]["last"]["reason"] == "options"
    text = json.dumps(report["entry_setups"])
    assert entry.entry_id not in text


async def test_a_renewed_sign_in_is_the_reason(hass):
    from custom_components.bosch_buderus_heating.config_flow import (
        BoschBuderusConfigFlow,
    )

    entry = MockConfigEntry(domain=DOMAIN, data={"brand": "buderus"}, version=1)
    entry.add_to_hass(hass)
    flow = BoschBuderusConfigFlow()
    flow.hass = hass
    flow.context = {"source": "reauth", "entry_id": entry.entry_id}
    flow._update_and_restart(entry, data_updates={}, reason="reauth_successful")
    assert entry_reloads.note_setup(hass, entry.entry_id) == "reauth"
    flow._update_and_restart(entry, data_updates={})
    assert entry_reloads.note_setup(hass, entry.entry_id) == "options"
