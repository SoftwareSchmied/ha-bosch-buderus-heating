"""OA-11a: the identity freeze and the rule of existence of the entities
(plan 3.16 LO-1 to LO-6, INV-01, INV-25, INV-27; catalog OA-U-19, OA-I-17,
OA-I-22, OA-I-25, OA-T-28, AR-08).

The rows with the Open Web API run with its source switched on (only here,
as after OA-ON: managed_open_web_api.source_offered) against the simulator
of the mode harness; nothing leaves the test. The gateway, keys and
identities are synthetic.
"""

from __future__ import annotations

import re
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import async_get_platforms

from custom_components.bosch_buderus_heating import (
    derived_activity,
    managed_open_web_api,
)
from custom_components.bosch_buderus_heating.access_types import ACCESS_TYPES
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.device import DeviceFacts
from custom_components.bosch_buderus_heating.entity_scheme import (
    LOCAL_ONLY_PART,
    NO_SOURCE,
    Scheme,
    SourcelessEntity,
    app_local_only,
    kind_moves_entries,
    scheme,
    sourceless_entities,
)
from custom_components.bosch_buderus_heating.open_web_api._spec_catalog import (
    K40_WEB,
    OPEN_WEB_API,
    load_web_catalog,
    local_only_under,
)
from tests.helpers import legacy_loader
from tests.helpers.mode_harness import (
    GATEWAY_ID,
    RESTART_STEP,
    _placeholders,
    mode_harness,
    transition_failures,
    transition_table,
    transition_variants,
)

pytestmark = pytest.mark.usefixtures("socket_enabled")

ROWS = {t.row: t for t in (*transition_table(), *transition_variants())}
# The fields of an inventory record today (v0.9.5 and v0.9.6-beta.1 read
# exactly these, connection_inventory._FIELDS).
INVENTORY_FIELDS = {
    "platform",
    "unique_id",
    "target_id",
    "binding_id",
    "adapter",
    "semantic_key",
    "resource_path",
}
WEB_ADAPTER = "open_web_api"
# The sensors of the local access go with it (INV-23, OA-11b).
LOCAL_LOAD = re.compile(rf"{GATEWAY_ID}:local_(data_points|signals)_\w+")
# Befund 1 of the model check: how long a restarted entry in L may take until
# every reading shown before shows a value again from a real entity (the
# local reads after a start, one path after the other: about 3 min in the
# simulator); the objects themselves exist at once.
VALUES_LIMIT = 600.0


@pytest.fixture
def web_source_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)


def _inventory(hass_storage: dict[str, Any], entry_id: str) -> list[dict[str, Any]]:
    stored = hass_storage.get(f"{DOMAIN}.inventory.{entry_id}")
    return [] if stored is None else list(stored["data"].get("entities", ()))


def _binding(harness: Any, adapter: str) -> str:
    snapshot = harness.entry.runtime_data.connections.snapshot
    (found,) = [
        key for key, item in snapshot.bindings.items() if item.adapter == adapter
    ]
    return found


def _objects(hass: Any) -> dict[str, Any]:
    return {
        entity_id: entity
        for platform in async_get_platforms(hass, DOMAIN)
        for entity_id, entity in platform.entities.items()
    }


def _web_coordinator(harness: Any) -> Any:
    connections = harness.entry.runtime_data.connections
    found = [
        driver.coordinator
        for key in connections.snapshot.bindings
        if isinstance(
            driver := connections.source_driver(key),
            managed_open_web_api.OpenWebApiSource,
        )
    ]
    # Exactly one running source of the Open Web API for the plant.
    assert len(found) == 1, found
    return found[0]


def _resource_of_local_only(unique_id: str) -> bool:
    """A resource unique ID of a path of the static table (app_local_only)."""
    path = unique_id.removeprefix(f"{GATEWAY_ID}:")
    return not path.startswith(LOCAL_ONLY_PART) and app_local_only(
        "/" + path.replace(":", "/")
    )


def _rows(harness: Any) -> dict[tuple[str, str], str]:
    return harness.register().entity_ids()


def test_oa_11a_s01_the_resolver_keeps_the_scheme_of_a_path() -> None:
    """OA-11a-S01 (LO-1, LO-5, INV-01): a registered entity keeps its scheme;
    with both registered the healing rule decides; else the table (a path
    the app cloud does not deliver is a local single entity), whichever
    access delivers the path."""
    # (local registered, resource registered, app local only, heals) -> scheme
    table = {
        (True, False, False, False): Scheme.LOCAL_ONLY,
        (True, True, False, False): Scheme.LOCAL_ONLY,
        (False, True, True, False): Scheme.RESOURCE,
        (False, True, True, True): Scheme.LOCAL_ONLY,
        (False, False, True, False): Scheme.LOCAL_ONLY,
        (False, False, False, False): Scheme.RESOURCE,
        (False, False, False, True): Scheme.LOCAL_ONLY,
    }
    for (local, resource, table_only, heals), expected in table.items():
        found = scheme(
            local_registered=local,
            resource_registered=resource,
            app_local_only=table_only,
            heals=heals,
        )
        assert found is expected, (local, resource, table_only, heals)


def test_oa_11a_s02_the_way_moves_entries_not_the_kind() -> None:
    """OA-11a-S02 (LO-2): whether a source may hand over (8C-c) or heal comes
    from the registry field local_handover of its kind; a source without a
    cloud kind (the local access) keeps today's rules; an unknown kind
    never moves anything."""
    for kind, access in ACCESS_TYPES.items():
        assert kind_moves_entries(kind) is (access.local_handover is True), kind
    assert kind_moves_entries(None) is True
    assert kind_moves_entries(OPEN_WEB_API) is False
    assert kind_moves_entries("unknown-kind") is False


def test_oa_11a_s03_a_derived_quantity_follows_the_paths_of_its_source() -> None:
    """OA-11a-S03 (3.16, B-043): the inputs of the derived activity
    (derived_activity) under the Open Web API: its controller signals are
    local only (local_only_under), the refrigerant circuit status and the
    flame status come from the Open Web API, the compressor and central
    heating status from neither (app only); under the app nothing is local
    only. Every input is read where it comes from (local first, then the
    cloud); none is taken from a source that does not deliver it."""
    catalog = load_web_catalog(K40_WEB)
    local_only = local_only_under(OPEN_WEB_API, catalog)
    assert local_only_under("singlekey_cloud") == frozenset()
    signals = (
        *derived_activity.COMPRESSOR_SIGNALS,
        derived_activity.DHW_VALVE,
        derived_activity.DHW_VALVE_RELAY,
        derived_activity.COOLING_SIGNAL,
    )
    assert "/signals/{signalId}" in local_only
    for path in signals:
        assert path.startswith("/signals/") and path not in catalog.read_paths, path
    for path in (
        "/heatSources/hs1/refrigerant/status",
        derived_activity.HEAT_SOURCE_ACTIVE,
    ):
        assert path in catalog.read_paths, path
    for path in (
        derived_activity.COMPRESSOR_STATUS,
        derived_activity.CENTRAL_HEATING_STATUS,
    ):
        assert path not in catalog.read_paths, path


def test_oa_11a_s07_device_facts_keep_what_a_source_does_not_read() -> None:
    """OA-11a-S07 (P11, DeviceFacts): a new device gets every field, also an
    empty one; a known device gets only the fields its source read, so the
    registry keeps model, firmware, hardware version and serial number a new
    source lacks (A -> O, O -> A); an unread /system/info keeps the model."""
    read = DeviceFacts("WLW176i", "K40RF", "05.04.00", "1.2", "SN-SYNTH-1")
    assert (
        read.fields(known=True)
        == read.fields(known=False)
        == {
            "model": "WLW176i",
            "model_id": "K40RF",
            "sw_version": "05.04.00",
            "hw_version": "1.2",
            "serial_number": "SN-SYNTH-1",
        }
    )
    lacking = DeviceFacts("Heating system", None, model_read=False)
    assert lacking.fields(known=True) == {}
    assert lacking.fields(known=False) == {
        "model": "Heating system",
        "model_id": None,
        "sw_version": None,
        "hw_version": None,
    }


async def test_oa_11a_s04_a_stand_in_keeps_the_registry_entry(hass) -> None:
    """OA-11a-S04 (LO-3, INV-27): an entity no source builds is an object
    without a source: unavailable with the reason no_source, the registered
    name, unit, class and device (Home Assistant would clear the device of
    an added entity without device info), never one of another entry, of
    another prefix, switched off or already present."""
    from tests.ha_test_helpers import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN, entry_id="entry-oa11a")
    entry.add_to_hass(hass)
    other = MockConfigEntry(domain=DOMAIN, entry_id="other-oa11a")
    other.add_to_hass(hass)
    devices = dr.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "000123:plant")}
    )
    registry = er.async_get(hass)
    kept = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "000123:local_only:heatSources:hs1:refrigerant:hotGasTemp",
        config_entry=entry,
        device_id=device.id,
        original_name="Hot gas",
        original_device_class="temperature",
        unit_of_measurement="°C",
        capabilities={"state_class": "measurement"},
    )
    registry.async_get_or_create(
        "sensor", DOMAIN, "000123:local_only:present", config_entry=entry
    )
    registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "000123:local_only:off",
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    registry.async_get_or_create(
        "sensor", DOMAIN, "000123:local_only:foreign", config_entry=other
    )
    registry.async_get_or_create(
        "sensor", DOMAIN, "000123:resource", config_entry=entry
    )
    registry.async_get_or_create(
        "number", DOMAIN, "000123:local_only:number", config_entry=entry
    )
    found = sourceless_entities(
        hass,
        entry.entry_id,
        "sensor",
        "000123:local_only:",
        {"000123:local_only:present"},
    )
    assert [item.unique_id for item in found] == [kept.unique_id]
    (stand_in,) = found
    assert isinstance(stand_in, SourcelessEntity) and stand_in.sourceless
    assert stand_in.available is False and stand_in.reason == NO_SOURCE
    assert stand_in.should_poll is False
    info = stand_in.device_info
    assert info is not None
    identifiers = info["identifiers"] if isinstance(info, dict) else info.identifiers
    assert identifiers == {(DOMAIN, "000123:plant")}
    assert (stand_in.name, stand_in.device_class) == ("Hot gas", "temperature")
    assert stand_in.unit_of_measurement == "°C"
    assert stand_in.capability_attributes == {"state_class": "measurement"}


async def test_oa_u_19_the_inventory_writes_the_family_and_todays_fields(
    hass, enable_custom_integrations, hass_storage, tmp_path, web_source_on
) -> None:
    """OA-U-19 (M-31, M-53; FR-03, NFR-KO-03): the entities of an Open Web
    API binding are recorded with the resource family "pointt", never with
    the adapter, and with exactly today's fields (no "origin"); the loader
    of v0.9.5 and v0.9.6-beta.1 loads the file with every record."""
    async with mode_harness(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        web = _binding(harness, WEB_ADAPTER)
        entry_id = harness.entry.entry_id
        targets = list(harness.entry.runtime_data.connections.snapshot.targets)
    records = _inventory(hass_storage, entry_id)
    written = [item for item in records if item["binding_id"] == web]
    assert written, "the source of the Open Web API recorded nothing"
    assert {item["adapter"] for item in written} == {"pointt"}
    assert all(set(item) == INVENTORY_FIELDS for item in records)
    stored = hass_storage[f"{DOMAIN}.inventory.{entry_id}"]
    for tag in legacy_loader.TAGS:
        state, rows = legacy_loader.load_inventory(tag, stored, entry_id, targets)
        assert state == "ok", (tag, rows)
        assert len(rows) == len(records), tag


async def test_oa_i_25_a_removed_binding_gets_no_new_record(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, web_source_on
) -> None:
    """OA-I-25 (FR-34): after the binding of the Open Web API is removed
    (OL -> L, OA-T-09) no record of the inventory is written for it, also
    not by an entity that stays without a source."""
    t = ROWS["T09"]
    async with mode_harness(
        hass, t.start, hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        web = _binding(harness, WEB_ADAPTER)
        entry_id = harness.entry.entry_id
        before = {
            (item["platform"], item["unique_id"])
            for item in _inventory(hass_storage, entry_id)
            if item["binding_id"] == web
        }
        await harness.change(t.steps, caplog=caplog, restart=("reload",))
        await harness.advance(600, step=60)
    after = {
        (item["platform"], item["unique_id"])
        for item in _inventory(hass_storage, entry_id)
        if item["binding_id"] == web
    }
    assert before, "nothing was recorded for the binding before"
    assert after <= before, sorted(after - before)


class _Moves:
    """Every 8C-c hand-over or heal: a registry entry that gets a new
    unique ID."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []
        self._original = er.EntityRegistry.async_update_entity

    def __enter__(self) -> _Moves:
        original = self._original
        calls = self.calls

        def spy(registry: Any, entity_id: str, **changes: Any) -> Any:
            if "new_unique_id" in changes:
                calls.append((entity_id, changes["new_unique_id"]))
            return original(registry, entity_id, **changes)

        self._patch = patch.object(er.EntityRegistry, "async_update_entity", spy)
        self._patch.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._patch.stop()


@pytest.mark.parametrize(("start", "between"), [("A", "O"), ("AL", "OL")])
async def test_oa_i_17_there_and_back_keeps_every_identity(
    hass,
    enable_custom_integrations,
    hass_storage,
    tmp_path,
    caplog,
    web_source_on,
    start,
    between,
) -> None:
    """OA-I-17 (M-13, M-35; INV-01, INV-25): A -> O -> A and AL -> OL -> AL
    keep every unique ID with its entity ID (the statistic ID of a sensor),
    also of the local single entities; no entry is handed over (8C-c) or
    healed on the way (no new unique ID), as the Open Web API moves no
    entries. Under the Open Web API its entities carry the unique IDs of
    the plant (no access kind in them) and are real objects of its source."""
    steps = ("cloud_change_to_open_web_api", "cloud_change_to_app")
    async with mode_harness(
        hass, start, hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        first = _rows(harness)
        with _Moves() as moves:
            await harness.run_step(steps[0])
            await harness.advance(300, step=60)
            assert harness.current_mode() == between
            in_web = _rows(harness)
            await harness.run_step(steps[1])
            await harness.advance(300, step=60)
        assert harness.current_mode() == start
        last = _rows(harness)
    assert moves.calls == []
    assert {key: last.get(key) for key in first} == first
    assert {key: in_web.get(key) for key in first} == first
    prefix = f"{GATEWAY_ID}:"
    assert any(uid.startswith(prefix) for _, uid in in_web)
    assert [uid for _, uid in in_web if WEB_ADAPTER in uid] == []
    # LO-1 (3): a path of the static table keeps the form of a local single
    # entity under every cloud (no resource entity of it appears).
    for rows in (in_web, last):
        assert [uid for _, uid in rows if _resource_of_local_only(uid)] == []


async def test_oa_i_17_the_web_source_feeds_the_known_unique_ids(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, web_source_on
) -> None:
    """OA-I-17 (M-13): after A -> O (OA-T-16) the entities the source of the
    Open Web API builds have the unique IDs the app's entities had for the
    same paths (unique ID without the access kind, INV-01)."""
    t = ROWS["T13"]
    async with mode_harness(
        hass, t.start, hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        first = set(_rows(harness))
        await harness.change(t.steps, caplog=caplog, restart=False)
        web = _web_coordinator(harness)
        fed = {
            (entity.platform.domain, entity.unique_id)
            for entity in _objects(hass).values()
            if getattr(entity, "coordinator", None) is web
        }
    assert fed
    assert len(fed & first) > 10, sorted(fed - first)[:5]


@pytest.mark.parametrize("row", ["T13", "T14"])
async def test_oa_i_22_the_device_facts_stay_on_the_way_to_and_from_the_web(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, web_source_on, row
) -> None:
    """OA-I-22 (P11, DeviceFacts): A -> O (OA-T-16) and O -> A (OA-T-20) keep
    model, model ID, firmware, hardware version and serial number of every
    device; a field the new source lacks keeps its value."""
    t = ROWS[row]
    async with mode_harness(
        hass, t.start, hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        evidence = await harness.change(t.steps, caplog=caplog, restart=False)
    assert evidence.before.devices, row
    assert transition_failures(evidence, t.named, ("P11",)) == {}, row


async def test_ar_08_registered_entities_are_real_objects(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, web_source_on
) -> None:
    """AR-08 (R-8, INV-27; M-42): after A -> O (OA-T-16) every switched-on
    registered entity of the entry is a real object, none a placeholder Home
    Assistant restored; the app's own controls the Open Web API does not
    offer (boost, boost duration) are objects without a source, unavailable
    with the reason no_source (3.16), never only registry entries."""
    t = ROWS["T13"]
    async with mode_harness(
        hass, t.start, hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        await harness.change(t.steps, caplog=caplog, restart=False)
        register = harness.register()
        objects = _objects(hass)
    assert register.entities
    assert _placeholders(register) == []
    switched_on = [
        row["entity_id"]
        for row in register.entities.values()
        if row["disabled_by"] is None
    ]
    assert all(entity_id in objects for entity_id in switched_on)
    boost = [
        objects[entity_id]
        for entity_id in switched_on
        if entity_id.split(".")[0] in ("switch", "number") and "boost" in entity_id
    ]
    assert boost and all(getattr(item, "sourceless", False) for item in boost)
    assert all(item.reason == NO_SOURCE for item in boost)


async def test_oa_11a_s05_the_web_feeds_local_single_entities_without_local_access(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, web_source_on
) -> None:
    """OA-11a-S05 (BA-2, 3.16): in O, without a local access, the Open Web
    API feeds local single entities of the paths it delivers that the app
    does not (unique ID with "local_only", the entity of the plant whatever
    access delivers it); they show its values."""
    async with mode_harness(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(600, step=60)
        local_single = {
            entity_id: entity
            for entity_id, entity in _objects(hass).items()
            if ":local_only:" in (entity.unique_id or "")
            and not getattr(entity, "sourceless", False)
        }
        shown = [
            entity_id
            for entity_id in local_single
            if (state := hass.states.get(entity_id)) is not None
            and state.state not in ("unavailable", "unknown")
        ]
    assert local_single, "no local single entity under the Open Web API"
    assert shown, sorted(local_single)[:5]


@pytest.mark.parametrize("row", ["T04", "T08", "T12"])
async def test_oa_t_28_local_single_entities_stay_when_the_local_access_goes(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, web_source_on, row
) -> None:
    """OA-T-28 (FR-03, FR-20): T04, T08 and T12 end in O without the local
    access (the start runs an hour, so the local access has read its local
    single entities): the register contains the one before (but the sensors
    of the local access that go with it, INV-23, OA-11b); a local single
    entity whose path the Open Web API delivers stays an entity of its
    source, fed by it, one without stays an object without a source
    (unavailable, never restored; deleting it follows E16, OA-11b)."""
    t = ROWS[row]
    async with mode_harness(
        hass, t.start, hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(3600, step=60)
        before = harness.register()
        for step in t.steps:
            await harness.run_step(step)
            await harness.advance(300, step=60)
        after = harness.register()
        objects = _objects(hass)
        offered = set(_web_coordinator(harness).resources)
    assert harness.current_mode() == t.end == "O"
    kept = {key for key in before.entities if not LOCAL_LOAD.fullmatch(key[1])}
    assert kept <= set(after.entities), sorted(kept - set(after.entities))[:5]
    local_single = [
        row_["entity_id"]
        for key, row_ in after.entities.items()
        if ":local_only:" in key[1]
        and key in before.entities
        and row_["disabled_by"] is None
    ]
    assert local_single, row
    assert all(entity_id in objects for entity_id in local_single), row
    paths = {
        row_["entity_id"]: "/" + key[1].split(":local_only:")[1].replace(":", "/")
        for key, row_ in after.entities.items()
        if row_["entity_id"] in local_single
    }
    fed = [
        entity_id
        for entity_id in local_single
        if not getattr(objects[entity_id], "sourceless", False)
    ]
    without = [entity_id for entity_id in local_single if entity_id not in fed]
    assert {
        entity_id for entity_id in local_single if paths[entity_id] in offered
    } == set(fed), (row, paths)
    for entity_id in local_single:
        assert not after.states[entity_id]["restored"], entity_id
    for entity_id in without:
        assert after.states[entity_id]["state"] == "unavailable", entity_id


def _built(hass: Any) -> dict[str, bool]:
    """Every object of the integration: True for a real entity, False for a
    stand-in (rule of existence)."""
    return {
        entity.entity_id: not getattr(entity, "sourceless", False)
        for platform in async_get_platforms(hass, DOMAIN)
        for entity in platform.entities.values()
    }


async def test_oa_11a_s06_a_restart_in_l_shows_objects_at_once(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-11a-S06 (the first product finding of the model check of Home
    Assistant, rule of existence): AL -> L (the app
    goes, OA-T-05), an hour in L, then a new start: every entity that was a
    real object before is a real object at once (no time passed, none a
    placeholder Home Assistant restored), and within VALUES_LIMIT every
    reading shown before shows a value again and every entity that was a
    real one before is a real one again: its stand-in gave way (the local
    reads after a start, one path after the other)."""
    async with mode_harness(
        hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        await harness.run_step("remove_app")
        await harness.advance(3600, step=60)
        assert harness.current_mode() == "L"
        before = harness.register()
        assert _placeholders(before) == []
        shown = {
            entity_id
            for entity_id, state in before.states.items()
            if state["state"] not in ("unavailable", "unknown")
        }
        assert shown
        real = {entity_id for entity_id, built in _built(hass).items() if built}
        assert shown <= real
        entry_id = harness.entry.entry_id
        await hass.config_entries.async_unload(entry_id)
        await hass.async_block_till_done()
        await hass.config_entries.async_setup(entry_id)
        await hass.async_block_till_done()
        await harness.sources_started()
        restarted = harness.register()
        assert set(restarted.entities) == set(before.entities)
        assert _placeholders(restarted) == []
        waited = 0.0
        missing = shown
        while waited < VALUES_LIMIT:
            states = harness.register().states
            built = _built(hass)
            missing = {
                entity_id
                for entity_id in shown
                if states.get(entity_id, {}).get("state") in (None, "unavailable")
            } | {entity_id for entity_id in real if not built.get(entity_id)}
            if not missing:
                break
            await harness.advance(RESTART_STEP * 3, step=RESTART_STEP * 3)
            waited += RESTART_STEP * 3
    assert not missing, (waited, sorted(missing)[:5])
