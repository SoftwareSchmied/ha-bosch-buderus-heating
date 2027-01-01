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
from dataclasses import replace
from typing import Any, Final
from unittest.mock import patch

import pytest
from homeassistant.const import Platform
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.entity_platform import async_get_platforms

from custom_components.bosch_buderus_heating import (
    derived_activity,
    entity_scheme,
    managed_open_web_api,
    managed_platforms,
)
from custom_components.bosch_buderus_heating.access_types import ACCESS_TYPES
from custom_components.bosch_buderus_heating.configuration_migration import (
    legacy_cloud_connection_id,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.derived_activity import circuit_activity
from custom_components.bosch_buderus_heating.device import DeviceFacts
from custom_components.bosch_buderus_heating.entity_scheme import (
    APP_REFUSED_PATHS,
    LOCAL_ONLY_PART,
    NO_SOURCE,
    Scheme,
    SourcelessEntity,
    app_local_only,
    kind_moves_entries,
    scheme,
    sourceless_entities,
)
from custom_components.bosch_buderus_heating.local_budget import ReadTrack, track_for
from custom_components.bosch_buderus_heating.local_only import (
    definition_for as local_definition_for,
)
from custom_components.bosch_buderus_heating.local_only_cleanup import (
    orphaned_connection_entity,
)
from custom_components.bosch_buderus_heating.local_plant_view import registered_paths
from custom_components.bosch_buderus_heating.open_web_api._spec_catalog import (
    K30_WEB,
    K40_WEB,
    OPEN_WEB_API,
    load_web_catalog,
    local_only_under,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    REFUSED_CONTAINER_LEAVES,
)
from tests.helpers import legacy_loader
from tests.helpers.mode_harness import (
    GATEWAY_ID,
    RESTART_LIMIT,
    RESTART_STEP,
    _placeholders,
    mode_harness,
    transition_failures,
    transition_table,
    transition_variants,
)
from tests.test_derived_values import (
    MODE,
    PUMP,
    PUMP_TYPE,
    REFRIGERANT,
    ROOT,
    SUWI,
    Plant,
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
# OA-11a-S09: a row P1 names new ("new: (platform, unique ID)").
NEW_ROW = re.compile(r"new: (\(.+\))")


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


def _read_paths(harness: Any) -> set[str]:
    """The paths the local access of the plant has a reading of."""
    connections = harness.entry.runtime_data.connections
    found: set[str] = set()
    for key in connections.snapshot.bindings:
        service = getattr(connections.source_driver(key), "service", None)
        if service is not None:
            found |= {
                record.request.path
                for record in service.inventory.records.values()
                if record.observation is not None
            }
    return found


def _rows(harness: Any) -> dict[tuple[str, str], str]:
    return harness.register().entity_ids()


def test_oa_11a_s01_the_resolver_keeps_the_scheme_of_a_path() -> None:
    """OA-11a-S01 (LO-1, INV-01): a registered entity keeps its scheme; with
    both registered the local single entity is the entity of the reading;
    else the table (a path the app cloud does not deliver is a local single
    entity), whichever access delivers the path. The heal of a registered
    resource entry (LO-5) is local_only_heal's, not the resolver's."""
    # (local registered, resource registered, app local only) -> scheme
    table = {
        (True, False, False): Scheme.LOCAL_ONLY,
        (True, True, False): Scheme.LOCAL_ONLY,
        (True, False, True): Scheme.LOCAL_ONLY,
        (False, True, True): Scheme.RESOURCE,
        (False, True, False): Scheme.RESOURCE,
        (False, False, True): Scheme.LOCAL_ONLY,
        (False, False, False): Scheme.RESOURCE,
    }
    for (local, resource, table_only), expected in table.items():
        found = scheme(
            local_registered=local,
            resource_registered=resource,
            app_local_only=table_only,
        )
        assert found is expected, (local, resource, table_only)


def test_oa_11a_s12_the_list_of_paths_the_app_refuses_is_reconciled(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-11a-S12 (LO-1 step 3): the maintained list of the paths the app
    cloud refuses (APP_REFUSED_PATHS) holds only paths another access
    delivers (a read path of an Open Web API catalog) that are no reviewed
    local single entity already; it is empty because the app cloud delivers
    every known path (local_only_under) and the readings behind a directory
    it refuses to list it delivers asked one by one (they keep the resource
    form). A path on the list is a local single entity whichever access
    delivers it."""
    catalogs = [load_web_catalog(K40_WEB), load_web_catalog(K30_WEB)]
    delivered = set().union(*(catalog.read_paths for catalog in catalogs))
    for path in APP_REFUSED_PATHS:
        assert path.startswith("/") and path in delivered, path
        assert local_definition_for(path) is None, path
    assert frozenset() == APP_REFUSED_PATHS
    assert local_only_under("singlekey_cloud") == frozenset()
    for leaf in REFUSED_CONTAINER_LEAVES:
        assert leaf.path not in APP_REFUSED_PATHS
        assert app_local_only(leaf.path) is (
            local_definition_for(leaf.path) is not None
        ), leaf.path
    # The list feeds the static table.
    refused = "/heatSources/hs1/synthetic/refusedReading"
    assert app_local_only(refused) is False
    monkeypatch.setattr(entity_scheme, "APP_REFUSED_PATHS", frozenset({refused}))
    app_local_only.cache_clear()
    try:
        assert app_local_only(refused) is True
    finally:
        app_local_only.cache_clear()


async def test_oa_11a_s13_the_derived_activity_under_the_open_web_api(
    hass: Any, freezer: Any
) -> None:
    """OA-11a-S13 (B-043, plan 3.16): under the Open Web API alone (O, no
    local access) the activity of a heating circuit comes only from the paths
    it delivers (operation mode, season, refrigerant circuit status), never
    from a path it does not deliver (the controller signals, the compressor
    and central heating status, the circuit pump). k40-web delivers no
    circuit pump reading: off, defrosting and idle are told, heating is not
    (no guess), and the plant offers no activity of the circuit (the
    diagnostics name the pump as missing input). Without the refrigerant
    circuit status the defrost of an air heat pump is not readable and the
    activity stays unknown. With a local access (OL) its pump reading comes
    first and the circuit heats again."""
    catalog = load_web_catalog(K40_WEB)
    plant = Plant(hass, freezer)
    selection = plant.coordinator.local_selection
    plant.coordinator.local_selection = None
    plant.cloud(MODE, "manual").cloud(SUWI, "forced").cloud(PUMP_TYPE, "air_water")
    plant.cloud(REFRIGERANT, "dhw")
    coordinator = plant.coordinator
    try:
        idle = circuit_activity(coordinator, ROOT)
        assert idle.value == "idle", idle
        assert idle.derived_from and all(
            origin == "cloud" and path in catalog.read_paths
            for path, origin in idle.derived_from.items()
        ), idle.derived_from
        plant.cloud(REFRIGERANT, "defrost")
        assert circuit_activity(coordinator, ROOT).value == "defrosting"
        plant.cloud(REFRIGERANT, "heating")
        heating = circuit_activity(coordinator, ROOT)
        assert heating.value is None and heating.derived_from == {}
        assert PUMP not in catalog.read_paths
        assert not derived_activity.circuit_has_pump(coordinator, ROOT)
        assert derived_activity.activity_inputs_missing(coordinator) == {
            "hc1": ["pump"]
        }
        del coordinator.data[REFRIGERANT], coordinator.resources[REFRIGERANT]
        assert circuit_activity(coordinator, ROOT).value is None
        plant.cloud(MODE, "off")
        assert circuit_activity(coordinator, ROOT).value == "off"
        # OL: the local access's pump reading comes first.
        coordinator.local_selection = selection
        plant.cloud(MODE, "manual").cloud(REFRIGERANT, "heating").local(PUMP, "on")
        with_local = circuit_activity(coordinator, ROOT)
        assert with_local.value == "heating", with_local
        assert with_local.derived_from[PUMP] == "local"
    finally:
        await coordinator.async_shutdown()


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
    # The origin of the facts (3.16) is never sent to the device registry.
    web = DeviceFacts("WLW176i", "K40", origin="open_web_api")
    assert web.origin == "open_web_api"
    assert "origin" not in web.fields(known=False)
    assert DeviceFacts().origin is None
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


async def test_oa_11a_s14_a_stand_in_keeps_a_device_without_identifiers(hass) -> None:
    """OA-11a-S14 (KL-4 of RV-OA-11a): the stand-in of an entity on a device
    the registry knows only by its connections names those connections, so
    the device stays assigned; without a device it names none (the registry
    entry keeps its device anyway)."""
    from tests.ha_test_helpers import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN, entry_id="entry-oa11a-s14")
    entry.add_to_hass(hass)
    devices = dr.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id,
        connections={(dr.CONNECTION_NETWORK_MAC, "02:00:00:00:00:01")},
    )
    assert not device.identifiers
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "000123:local_only:connected",
        config_entry=entry,
        device_id=device.id,
    )
    registry.async_get_or_create(
        "sensor", DOMAIN, "000123:local_only:loose", config_entry=entry
    )
    found = {
        item.unique_id: item
        for item in sourceless_entities(
            hass, entry.entry_id, "sensor", "000123:local_only:", ()
        )
    }
    info = found["000123:local_only:connected"].device_info
    assert info is not None
    connections = info["connections"] if isinstance(info, dict) else info.connections
    assert connections == {(dr.CONNECTION_NETWORK_MAC, "02:00:00:00:00:01")}
    assert found["000123:local_only:loose"].device_info is None


async def test_oa_11a_s15_a_way_that_moves_no_entry_hands_nothing_over(
    hass, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-11a-S15 (LO-2, KL-7 of RV-OA-11a): while running, a cloud whose
    way moves no entry (the Open Web API) never hands a registered local
    single entity over to its sensor (8C-c), also for a path the rule of the
    kept entities would not keep; under a way that moves entries the same
    entry is handed over."""
    from types import SimpleNamespace

    from custom_components.bosch_buderus_heating import local_only_sensor
    from tests.ha_test_helpers import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN, entry_id="entry-oa11a-s15")
    entry.add_to_hass(hass)
    path = "/heatSources/hs1/synthetic/reading"
    unique_id = local_only_sensor.local_only_unique_id(GATEWAY_ID, path)
    registry = er.async_get(hass)
    kept = registry.async_get_or_create("sensor", DOMAIN, unique_id, config_entry=entry)
    coordinator = SimpleNamespace(
        config_entry=entry, hass=hass, gateway=SimpleNamespace(gateway_id=GATEWAY_ID)
    )
    handed: list[frozenset[str]] = []

    async def hand_over(_coordinator: Any, paths: frozenset[str]) -> None:
        handed.append(paths)

    monkeypatch.setattr(local_only_sensor, "keeps_local_entity", lambda *_: False)
    monkeypatch.setattr(local_only_sensor, "_pending_adds", lambda *_: frozenset())
    monkeypatch.setattr(local_only_sensor, "_async_hand_over", hand_over)
    monkeypatch.setattr(local_only_sensor, "moves_entries", lambda _: False)
    assert local_only_sensor.hand_over_while_running(coordinator, [path]) is None
    await hass.async_block_till_done()
    assert handed == []
    assert registry.async_get_entity_id("sensor", DOMAIN, unique_id) == kept.entity_id
    monkeypatch.setattr(local_only_sensor, "moves_entries", lambda _: True)
    found = local_only_sensor.hand_over_while_running(coordinator, [path])
    assert found is not None and found[0] == frozenset({path})
    await found[1]
    assert handed == [frozenset({path})]


async def test_oa_11a_s16_a_view_builds_only_what_it_offers(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch
) -> None:
    """OA-11a-S16 (plan 3.16, the flag builds, KL-7 of RV-OA-11a): the local
    plant view (readings alone, no controls) builds nothing on a control
    platform; there it only stands in for the registered entities, and it
    builds on the reading platforms."""
    built: dict[str, set[bool]] = {}
    register = managed_platforms.ManagedPlatforms.register

    def spying(self: Any, name: Any, build: Any) -> None:
        def spy(scope: Any, add: Any) -> Any:
            views = {
                getattr(item, "read_only_view", False) is True
                for item in scope.coordinators
            }
            built.setdefault(str(name), set()).update(views)
            return build(scope, add)

        register(self, name, spy)

    monkeypatch.setattr(managed_platforms.ManagedPlatforms, "register", spying)
    async with mode_harness(
        hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        await harness.run_step("remove_app")
        await harness.advance(300, step=60)
    assert True in built.get("sensor", set())
    for name in ("number", "select", "switch", "climate", "water_heater"):
        assert True not in built.get(name, set()), name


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


async def test_oa_11a_s09_the_new_rows_of_t05_come_from_the_local_scan(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog
) -> None:
    """OA-11a-S09 (why P1 of the harness takes the rows of the local scan
    since OA-T1d): the rows P1 found new after AL -> L (OA-T-05) are local
    single entities of paths the local access had not read when the change
    began: its candidate scan reads on after the 300 s the start of the
    harness runs, and each row comes with the first reading of its path; P1
    with the paths read while the change ran (``scanned``) holds."""
    t = ROWS["T05"]
    async with mode_harness(
        hass, t.start, hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        read_before = _read_paths(harness)
        evidence = await harness.change(t.steps, caplog=caplog, restart=False)
        read_after = _read_paths(harness)
    assert transition_failures(evidence, t.named, ("P1",)) == {}
    unscanned = replace(evidence, scanned=frozenset())
    found = transition_failures(unscanned, t.named, ("P1",)).get("P1", [])
    new = [match.group(1) for text in found if (match := NEW_ROW.fullmatch(text))]
    assert found and len(new) == len(found), found
    assert read_before, "the local access read nothing in the start"
    for row in new:
        assert ":local_only:" in row, row
        path = "/" + row.split(":local_only:")[1].rstrip("')").replace(":", "/")
        assert path not in read_before and path in read_after, (row, path)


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


def _gone_with_access(harness: Any, register: Any) -> set[tuple[str, str]]:
    """B-080 (plan 3.16, OA-11c): the entities of an access no longer in the
    entry, which the start removes (a named exception from the rule of
    existence: they go with their access, never one in use)."""
    entry_id = harness.entry.entry_id
    connections = tuple(harness.entry.runtime_data.connections.snapshot.connections)
    legacy = legacy_cloud_connection_id(entry_id)
    return {
        key
        for key in register.entities
        if orphaned_connection_entity(key[1], entry_id, connections, legacy)
    }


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
    placeholder Home Assistant restored), and within RESTART_LIMIT (the
    time the harness gives a new start) every reading shown before shows a
    value again and every entity that was a real one before is a real one
    again: its stand-in gave way (the local reads after a start, one path
    after the other). OA-11c (B-080): the start removes the request counts
    of the removed app access, the only rows that go."""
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
        await _restart(hass, harness)
        restarted = harness.register()
        gone = _gone_with_access(harness, before)
        assert gone, "the request counts of the removed app access"
        assert set(restarted.entities) == set(before.entities) - gone
        assert _placeholders(restarted) == []
        waited, missing = await _values_back(hass, harness, shown, real)
    assert not missing, (waited, sorted(missing)[:5])


async def test_oa_11a_s10_readings_come_back_after_a_reload_and_a_restart(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-11a-S10 (W-1 of RV-OA-11a, a longer sequence of Befund 1): AL ->
    L (remove_app), an hour, a reload, another hour with more local single
    entities, then a new start: within RESTART_LIMIT every reading shown
    before has a value again and every entity real before is real again
    (the confirmed paths are due at once after a start, local_polling
    storage; they are read one after the other, those of registered
    entities first: AENDERUNGEN 0f no. 4, OA-11c). Strict: every reading
    shown before (at least S10_SHOWN) has its value at the end; the local scan
    runs at the pace of the plant after the app goes, before the last start
    and from it on (S10_SCAN, S10_CURRENT; KL-9 of RV-OA-11b: a live reading
    is current for 3 x 60 s only)."""
    async with mode_harness(
        hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        await harness.run_step("remove_app")
        await _at_the_pace_of_the_plant(harness, S10_SCAN)
        await harness.advance(3600 - S10_SCAN, step=S10_STEP)
        await _restart(hass, harness)
        await harness.advance(3600, step=S10_STEP)
        await _at_the_pace_of_the_plant(harness, S10_CURRENT)
        shown, real = _shown(hass, harness.register())
        assert len(shown) >= S10_SHOWN and shown <= real, len(shown)
        registered = registered_paths(hass, harness.entry.entry_id, GATEWAY_ID)
        harness.bridge.ordered = True
        first = len(harness.local.reads)
        await _restart(hass, harness)
        assert _placeholders(harness.register()) == []
        waited, missing = await _values_back(hass, harness, shown, real)
        early = [
            read.path
            for read in harness.local.reads[first:]
            if track_for(read.definition.template) is ReadTrack.DATA_POINTS
        ][:S10_FIRST]
    assert not missing, (waited, sorted(missing)[:5])
    # The paths of registered entities go first among the data points (they
    # come back within the same time without it, at the pace of the plant);
    # the signal list runs on its own track alongside (LAT01: since ON-N5
    # the local test plant answers it, as a K40 does, with a list).
    assert len(early) == S10_FIRST and set(early) <= registered, early


async def test_oa_11a_s11_a_stand_in_crosses_bindings(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-11a-S11 (KL-1 of RV-OA-11a, plan 3.16): a source change across
    bindings keeps every registered entity an object. An entity a replaced
    attachment removed and its successor does not build (here: the key is
    gone) becomes a stand-in of another active attachment of the same
    gateway; the real entity of a third attachment takes its place (give-way
    across bindings) and leaves the registry entry, so the entity ID, as it
    was; a new attachment counts that stand-in as present (no second one)."""
    async with mode_harness(
        hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        platform = harness.entry.runtime_data.platforms._platforms[Platform.SENSOR]
        holders = list(platform._active.values())
        assert len(holders) >= 2
        app, real = next(
            (holder, item)
            for holder in holders
            for item in holder.entities
            if not getattr(item, "sourceless", False)
            and item.unique_id
            and item.unique_id.startswith(f"{GATEWAY_ID}:")
        )
        unique_id, entity_id = real.unique_id, real.entity_id
        app.entities.remove(real)
        await real.async_remove()
        assert platform.platform.entities.get(entity_id) is None
        await platform._stand_in_for("gone", frozenset({unique_id}))
        stand_in = platform.platform.entities.get(entity_id)
        assert stand_in is not None and stand_in.sourceless is True
        (holder,) = [
            item for item in platform._active.values() if unique_id in item.stand_ins
        ]
        assert stand_in in holder.entities
        # A new attachment of the plant works out its stand-ins: the one held
        # by another attachment is present, no second object of the entry.
        fresh = managed_platforms._Attachment(holder.source)
        assert all(
            item.unique_id != unique_id for item in platform._stand_ins(fresh, [])
        )
        # The real entity of another attachment takes the place of the
        # stand-in, whichever attachment holds it.
        other = next(item for item in platform._active.values() if item is not holder)
        newcomer = type("Real", (), {"unique_id": unique_id, "sourceless": False})()
        await platform._give_way(other, [newcomer])
        assert all(
            unique_id not in item.stand_ins for item in platform._active.values()
        )
        assert stand_in not in holder.entities
        assert platform.platform.entities.get(entity_id) is None
        assert er.async_get(hass).async_get_entity_id("sensor", DOMAIN, unique_id) == (
            entity_id
        )


# OA-11a-S10 runs its hours on the old bridge (about one local path per
# step) but lets the local scan go at the pace of the plant (bridge ordered)
# for S10_SCAN after the app goes, so the local plant view has read its
# paths, and for S10_CURRENT before the last start, so every live reading is
# current then (KL-9 of RV-OA-11b: for 3 x 60 s); from the last start on it
# runs ordered and checks each reading at the end (no longer once). Ordered
# all through it took 209 s (TL-20), and the ageing loop of the local values
# woke up to 42 times a second.
S10_SCAN: Final = 300.0
S10_CURRENT: Final = 180.0
# The steps of the old bridge in the two hours (they make the register).
S10_STEP: Final = 300.0
# The readings shown before the last start at least (measured 100; with the
# old bridge all through 5, each counted from the first check it had a value).
S10_SHOWN: Final = 90
# The first reads after the last start: all of paths of registered entities.
S10_FIRST: Final = 10


async def _at_the_pace_of_the_plant(harness: Any, seconds: float) -> None:
    """Let the entry run for ``seconds`` with every timer at its own test
    time (bridge ordered), then on the old bridge again."""
    ordered = harness.bridge.ordered
    harness.bridge.ordered = True
    try:
        await harness.advance(seconds, step=30)
    finally:
        harness.bridge.ordered = ordered


async def _restart(hass: Any, harness: Any) -> None:
    entry_id = harness.entry.entry_id
    await hass.config_entries.async_unload(entry_id)
    await hass.async_block_till_done()
    await hass.config_entries.async_setup(entry_id)
    await hass.async_block_till_done()
    await harness.sources_started()


def _shown(hass: Any, register: Any) -> tuple[set[str], set[str]]:
    """The readings with a value and the real entities of the entry."""
    shown = {
        entity_id
        for entity_id, state in register.states.items()
        if state["state"] not in ("unavailable", "unknown")
    }
    real = {entity_id for entity_id, built in _built(hass).items() if built}
    return shown, real


async def _values_back(
    hass: Any, harness: Any, shown: set[str], real: set[str]
) -> tuple[float, set[str]]:
    """Run until every reading shown before has a value again and every
    entity real before is real again, at most RESTART_LIMIT: (the time it
    took, what is still missing)."""
    waited = 0.0
    missing = shown | real
    while waited <= RESTART_LIMIT:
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
    return waited, missing
