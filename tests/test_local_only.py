"""P45: readings only the local access provides become their own entities."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_api.catalog import request_for_path
from custom_components.bosch_buderus_heating.local_only import (
    CATALOG,
    GENERIC,
    STATE,
    definition_for,
    unit_and_class,
)
from custom_components.bosch_buderus_heating.local_only_sensor import (
    BoschBuderusLocalOnlySensor,
    keeps_local_entity,
    local_only_unique_id,
    track_local_only_sensors,
)
from custom_components.bosch_buderus_heating.local_selection import LocalSelection
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from tests.test_local_api import read
from tests.test_local_selection import TARGET, FakeRuntime
from tests.test_validity import _coordinator

INTEGRATION = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
EXAMPLES = json.loads(
    (Path(__file__).parent / "fixtures/local_api_examples.json").read_text(
        encoding="utf-8"
    )
)["examples"]

SETPOINT = "/heatSources/currentSupplySetpoint"
FLOW = "/heatSources/hs1/pumpVolumeFlow"
HOT_GAS = "/heatSources/hs1/refrigerant/hotGasTemp"
STATUS = "/heatSources/hs1/refrigerant/status"
FAN = "/heatSources/hs1/oduFanSpeed"
COMPRESSOR = "/heatSources/compressor/powerElecActual"
SIGNAL = "/signals/SRC.CUHP.HP1.ReturnTemp"
TEXT_SIGNAL = "/signals/GWEEBUS.Status"
PRIVATE = ("/signals/GWEEBUS.CEM.ID", "/signals/GWEEBUS.CEM.SKI")
RETURN = "/heatSources/returnTemperature"


def number(path, value, unit="C", kind="floatValue", **extra):
    raw = {"id": path, "type": kind, "writeable": 0, "value": value}
    if unit is not None:
        raw["unitOfMeasure"] = unit
    raw.update(extra)
    return read(raw)


def text(path, value, allowed=None):
    raw = {"id": path, "type": "stringValue", "writeable": 0, "value": value}
    if allowed is not None:
        raw["allowedValues"] = allowed
    return read(raw)


def coordinator_with(hass, observations, *resources, local_values=False, **kwargs):
    coordinator = _coordinator(hass, *resources)
    runtime = FakeRuntime(list(observations), enabled=local_values, **kwargs)
    coordinator.local_selection = LocalSelection(runtime, TARGET)
    return coordinator


def track(coordinator) -> list[BoschBuderusLocalOnlySensor]:
    added: list = []
    entry = SimpleNamespace(async_on_unload=Mock())
    track_local_only_sensors(entry, coordinator, added.extend)
    from custom_components.bosch_buderus_heating import local_only_sensor

    # This add completes at once: nothing is still being added.
    coordinator.hass.data.pop(local_only_sensor._PENDING_ADDS, None)
    return added


def by_path(entities) -> dict[str, BoschBuderusLocalOnlySensor]:
    return {entity.resource_path: entity for entity in entities}


def standard_readings():
    return [
        number(SETPOINT, 34.5),
        number(FLOW, 1180, unit="l/h", kind="integerValue"),
        number(HOT_GAS, 61.25),
        text(STATUS, "heating", ["idle", "heating", "defrost"]),
        number(FAN, 45, unit="%", kind="integerValue"),
        number(SIGNAL, 28.5),
        text(TEXT_SIGNAL, "connected"),
        *(text(path, "secret-identifier") for path in PRIVATE),
    ]


# ---------------------------------------------------------------- creation


async def test_entities_for_readable_local_only_paths(hass: HomeAssistant) -> None:
    coordinator = coordinator_with(hass, standard_readings())
    entities = by_path(track(coordinator))
    # G2 (decision 3 B): a text signal is a disabled diagnostic text entity.
    assert set(entities) == {SETPOINT, FLOW, HOT_GAS, STATUS, FAN, SIGNAL, TEXT_SIGNAL}
    # Identifiers are never offered.
    assert not set(PRIVATE) & set(entities)
    assert entities[TEXT_SIGNAL].entity_category is EntityCategory.DIAGNOSTIC
    enabled = {p for p, e in entities.items() if e.entity_registry_enabled_default}
    # Since alpha.6 the outdoor unit fan speed (PL3) and the hot gas
    # temperature (TR6) are enabled too.
    assert enabled == {SETPOINT, FLOW, STATUS, FAN, HOT_GAS}
    assert entities[SIGNAL].entity_category is EntityCategory.DIAGNOSTIC
    assert entities[SETPOINT].entity_category is None
    assert entities[SETPOINT].unique_id == local_only_unique_id("gateway-one", SETPOINT)
    await coordinator.async_shutdown()


def register_cloud_entity(coordinator, path) -> str:
    """The cloud's own sensor of a path, registered by an earlier start."""
    from custom_components.bosch_buderus_heating.local_only_heal import (
        cloud_unique_id,
    )

    return (
        er.async_get(coordinator.hass)
        .async_get_or_create(
            "sensor",
            DOMAIN,
            cloud_unique_id(coordinator.gateway.gateway_id, path),
            config_entry=coordinator.config_entry,
        )
        .entity_id
    )


async def test_a_cloud_entity_of_a_reviewed_reading_continues_as_local_one(
    hass: HomeAssistant,
) -> None:
    """The cloud was set up first: its entity in use becomes the local-only
    entity of the reading under the same entity ID, as if the local access
    had been there first (only the entity ID is the cloud's)."""
    cloud = Resource(
        COMPRESSOR,
        value=800.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="W"),
    )
    coordinator = coordinator_with(
        hass, [number(COMPRESSOR, 810.0, unit="W"), number(SETPOINT, 30.0)], cloud
    )
    entity_id = register_cloud_entity(coordinator, COMPRESSOR)
    entities = by_path(track(coordinator))
    assert set(entities) == {SETPOINT, COMPRESSOR}
    item = er.async_get(hass).async_get(entity_id)
    assert item.unique_id == local_only_unique_id("gateway-one", COMPRESSOR)
    assert entities[COMPRESSOR].unique_id == item.unique_id
    await coordinator.async_shutdown()


async def test_a_cloud_resource_keeps_its_own_entity_with_another_unit(
    hass: HomeAssistant,
) -> None:
    """Its statistics would not continue: the cloud entity stays as it is."""
    cloud = Resource(
        COMPRESSOR,
        value=0.8,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="kW"),
    )
    coordinator = coordinator_with(
        hass, [number(COMPRESSOR, 810.0, unit="W"), number(SETPOINT, 30.0)], cloud
    )
    entity_id = register_cloud_entity(coordinator, COMPRESSOR)
    assert set(by_path(track(coordinator))) == {SETPOINT}
    item = er.async_get(hass).async_get(entity_id)
    assert item.unique_id.endswith("compressor:powerElecActual")
    await coordinator.async_shutdown()


async def test_a_reviewed_reading_new_to_the_entry_gets_its_local_entity(
    hass: HomeAssistant,
) -> None:
    """Nothing registered yet: the local access provides the reviewed reading,
    so its local-only entity takes it and the cloud reading is its second
    source."""
    cloud = Resource(
        COMPRESSOR,
        value=800.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="W"),
    )
    coordinator = coordinator_with(
        hass,
        [number(COMPRESSOR, 810.0, unit="W"), number(SETPOINT, 30.0)],
        cloud,
    )
    entities = by_path(track(coordinator))
    assert set(entities) == {SETPOINT, COMPRESSOR}
    assert entities[COMPRESSOR].unique_id == local_only_unique_id(
        "gateway-one", COMPRESSOR
    )
    await coordinator.async_shutdown()


async def test_new_readable_paths_are_added_once(hass: HomeAssistant) -> None:
    runtime_readings = [number(SETPOINT, 30.0)]
    coordinator = coordinator_with(hass, runtime_readings)
    added: list = []
    entry = SimpleNamespace(async_on_unload=Mock())
    track_local_only_sensors(entry, coordinator, added.extend)
    assert [e.resource_path for e in added] == [SETPOINT]
    coordinator.local_selection._runtime.observations.append(number(HOT_GAS, 60.0))
    coordinator.async_update_listeners()
    coordinator.async_update_listeners()
    assert [e.resource_path for e in added] == [SETPOINT, HOT_GAS]
    await coordinator.async_shutdown()


async def test_nothing_without_a_local_access(hass: HomeAssistant) -> None:
    coordinator = coordinator_with(hass, standard_readings(), binding_enabled=False)
    assert track(coordinator) == []
    await coordinator.async_shutdown()


async def test_a_removed_local_access_keeps_the_entities(hass: HomeAssistant) -> None:
    """Changed by BA-1 (OA-11b, plan 3.16 rule 7): after the local access was
    removed its local-only entries stay (an entry in use as an object without
    a source, LO-3); only the button of the repair notice of entities without
    a source removes one nobody uses (local_only_cleanup)."""
    coordinator = coordinator_with(hass, standard_readings(), target="other-target")
    registry = er.async_get(hass)
    entry = coordinator.config_entry
    kept = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:heatSources:returnTemperature",
        config_entry=entry,
    )
    stays = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        local_only_unique_id("gateway-one", SETPOINT),
        config_entry=entry,
    )
    assert track(coordinator) == []
    assert registry.async_get(stays.entity_id) is not None  # BA-1
    assert registry.async_get(kept.entity_id) is not None
    await coordinator.async_shutdown()


# ------------------------------------------------------------------ values


async def test_values_units_and_classes(hass: HomeAssistant) -> None:
    coordinator = coordinator_with(hass, standard_readings())
    entities = by_path(track(coordinator))
    setpoint = entities[SETPOINT]
    assert (setpoint.native_value, setpoint.native_unit_of_measurement) == (34.5, "°C")
    assert setpoint.device_class is SensorDeviceClass.TEMPERATURE
    assert setpoint.state_class is SensorStateClass.MEASUREMENT
    flow = entities[FLOW]
    assert (flow.native_value, flow.native_unit_of_measurement) == (1180, "L/h")
    assert flow.device_class is SensorDeviceClass.VOLUME_FLOW_RATE
    assert entities[FAN].native_unit_of_measurement == "%"
    status = entities[STATUS]
    assert status.device_class is SensorDeviceClass.ENUM
    assert status.native_value == "heating"
    assert "passive_defrost" in status.options
    assert status.translation_key == "refrigerant_status"
    # Generic signals: unit from the reading; a measurement unit gives
    # statistics (#80).
    signal = entities[SIGNAL]
    assert (signal.native_value, signal.native_unit_of_measurement) == (28.5, "°C")
    assert signal.device_class is SensorDeviceClass.TEMPERATURE
    assert signal.state_class is SensorStateClass.MEASUREMENT
    await coordinator.async_shutdown()


async def test_values_show_independently_of_the_local_values_option(
    hass: HomeAssistant,
) -> None:
    for option in (False, True):
        coordinator = coordinator_with(hass, standard_readings(), local_values=option)
        assert by_path(track(coordinator))[SETPOINT].native_value == 34.5
        await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("reading", "path"),
    [
        # Device states and markers are unknown, never a number.
        (number(HOT_GAS, -3276.8, state=[{"open": -32768}, {"short": 32767}]), HOT_GAS),
        (number(HOT_GAS, -32768, state=[{"open": -32768}]), HOT_GAS),
        (
            number(FLOW, 0, unit="l/h", kind="integerValue", state=[{"lowflow": 0}]),
            FLOW,
        ),
        (
            number(
                FLOW,
                65535,
                unit="l/h",
                kind="integerValue",
                state=[{"lowflow": 65535}],
            ),
            FLOW,
        ),
        # Another quantity is not shown (text in a number is already
        # rejected by the local decoder).
        (number(SETPOINT, 34.5, unit="W"), SETPOINT),
        # A state outside the reviewed options is unknown.
        (text(STATUS, "boost"), STATUS),
    ],
    ids=[
        "tenth_marker",
        "marker",
        "lowflow",
        "lowflow_65535",
        "other_quantity",
        "unknown_state",
    ],
)
async def test_unusable_readings_show_no_value(
    hass: HomeAssistant, reading, path
) -> None:
    coordinator = coordinator_with(hass, [reading])
    entity = by_path(track(coordinator))[path]
    assert entity.available
    assert entity.native_value is None
    await coordinator.async_shutdown()


async def test_without_a_current_reading_the_entity_is_unavailable(
    hass: HomeAssistant,
) -> None:
    coordinator = coordinator_with(hass, [number(SETPOINT, 30.0)])
    entity = by_path(track(coordinator))[SETPOINT]
    coordinator.local_selection._runtime.observations.clear()
    assert not entity.available
    assert entity.native_value is None
    # Also while the cloud is unavailable, a current local reading is shown.
    coordinator.local_selection._runtime.observations.append(number(SETPOINT, 31.0))
    coordinator.last_update_success = False
    assert entity.available and entity.native_value == 31.0
    await coordinator.async_shutdown()


# ----------------------------------------------------------------- updates


async def test_only_readings_of_enabled_entities_count_as_changes(
    hass: HomeAssistant,
) -> None:
    coordinator = coordinator_with(hass, [number(SETPOINT, 30.0), number(SIGNAL, 1.0)])
    selection = coordinator.local_selection
    runtime = selection._runtime
    assert selection.changed()
    assert not selection.changed()
    # A new reading of a path without an enabled entity: no change.
    runtime.observations[1] = read(
        {"id": SIGNAL, "type": "floatValue", "writeable": 0, "value": 2.0},
        observed_monotonic=99.0,
    )
    assert not selection.changed()
    # Once the entity is enabled, its readings count.
    selection.track_local_only(SIGNAL)
    assert selection.changed()
    runtime.observations[1] = read(
        {"id": SIGNAL, "type": "floatValue", "writeable": 0, "value": 3.0},
        observed_monotonic=120.0,
    )
    assert selection.changed()
    selection.untrack_local_only(SIGNAL)
    selection.changed()
    assert not selection.changed()
    # A newly readable path is a change (an entity may be added).
    runtime.observations.append(number(HOT_GAS, 60.0))
    assert selection.changed()
    await coordinator.async_shutdown()


# ---------------------------------------------------------------- contract


def _concrete(template: str) -> str:
    replacements = {
        "{heatSourceId}": "hs1",
        "{heatingCircuitId}": "hc1",
        "{dhwCircuitId}": "dhw1",
        "{inputId}": "input1",
        "{signalId}": "SRC.Example",
        "{ventilationZoneId}": "zone1",
    }
    for key, value in replacements.items():
        template = template.replace(key, value)
    return template


def test_reviewed_paths_are_documented_and_fit_the_examples() -> None:
    """Each reviewed path exists in the pinned specification; its example's
    unit fits the reviewed quantity and its states match the options."""
    templates = {row["template"]: row["response"] for row in EXAMPLES}
    # v16: a reviewed path may have two templates (hs1 and the others).
    checked = set()
    for template, response in templates.items():
        path = _concrete(template)
        definition = definition_for(path)
        if definition is None or definition.kind == GENERIC:
            continue
        checked.add(definition.key)
        request_for_path(path)  # documented, readable address
        if definition.kind == STATE:
            # The reviewed states cover the documented example; they may add
            # states real gateways declare (C5).
            assert set(response.get("allowedValues") or ()) <= set(
                definition.options
            ), template
        else:
            assert unit_and_class(definition, response.get("unitOfMeasure")), template
    # Controller signals (C7, C10-b) are not part of the documented examples.
    reviewed = [
        d
        for d in CATALOG
        if d.kind != GENERIC
        and not d.unverified
        and not d.pattern.pattern.startswith(re.escape("/signals/"))
    ]
    assert len(checked) == len(reviewed)


def test_the_state_translations_exist_in_every_language() -> None:
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        sensor = json.loads((INTEGRATION / name).read_text(encoding="utf-8"))["entity"][
            "sensor"
        ]
        for definition in CATALOG:
            if definition.translation_key is None:
                continue
            states = sensor[definition.translation_key]["state"]
            assert set(definition.options) <= set(states), (name, definition.key)


def test_identifier_signals_are_never_offered() -> None:
    for signal in ("GWEEBUS.CEM.ID", "GWEEBUS.CEM.SKI", "X.Serial", "Y.MAC", "Z.UUID"):
        assert definition_for(f"/signals/{signal}") is None
    assert definition_for("/signals/SC.HC1.FlowTempSetp") is not None
    assert definition_for("/signals/a/b") is None
    assert re.fullmatch(r"[a-z_]+", next(iter(CATALOG)).key)


# ------------------------------------------------- cases from the P45 review


GENERIC_PATH = "/heatingCircuits/hc1/mixerPosition"
GENERIC_IN_USE = "/heatingCircuits/hc2/mixerPosition"


def _watts(path: str, value: float) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="W"),
    )


@pytest.mark.parametrize("local_values", [False, True])
async def test_a_reviewed_entity_stays_when_the_cloud_offers_its_reading(
    hass: HomeAssistant, local_values: bool
) -> None:
    """The cloud starts offering a reviewed local-only reading while running:
    the entity stays (same entry) and shows the paired reading."""
    from datetime import UTC, datetime

    from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot

    coordinator = coordinator_with(
        hass, [number(COMPRESSOR, 810.0, unit="W")], local_values=local_values
    )
    registry = er.async_get(hass)
    entity_id = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        local_only_unique_id("gateway-one", COMPRESSOR),
        config_entry=coordinator.config_entry,
    ).entity_id
    (entity,) = track(coordinator)
    assert entity.available and entity.native_value == 810.0
    # 0f no. 26: under a cloud a reading only the local access has names it.
    assert entity.extra_state_attributes == {"source": "local"}
    resource = _watts(COMPRESSOR, 800.0)
    coordinator.resources[COMPRESSOR] = resource
    coordinator.data[COMPRESSOR] = ResourceSnapshot(resource, True, datetime.now(UTC))
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    # Neither handed over nor removed: the same entry, the same entity.
    assert (
        registry.async_get_entity_id(
            "sensor", DOMAIN, local_only_unique_id("gateway-one", COMPRESSOR)
        )
        == entity_id
    )
    assert entity.available
    # The pair rule: local first only with the option on.
    assert entity.native_value == (810.0 if local_values else 800.0)
    assert entity.extra_state_attributes == {
        "source": "local" if local_values else "cloud"
    }
    assert entity.native_unit_of_measurement == "W"
    assert entity.state_class is SensorStateClass.MEASUREMENT
    # Without a current cloud reading the local one stands in.
    coordinator.data[COMPRESSOR] = ResourceSnapshot(
        resource, False, datetime.now(UTC), last_error_category="not_found", ended=True
    )
    assert entity.native_value == 810.0
    assert entity.extra_state_attributes == {"source": "local"}
    await coordinator.async_shutdown()


@pytest.mark.parametrize("stored_unit", [True, False])
async def test_a_generic_entity_is_still_handed_over(
    hass: HomeAssistant, stored_unit: bool
) -> None:
    """Without a reviewed definition the cloud's sensor takes over (8C-c)
    when it can continue the entry. Changed by BA-3 (OA-11b, plan 3.16 rule
    7, D12, D19): without a stored unit there is no unique successor, and
    the entry in use is no longer removed: it stays the entity of its
    reading with the cloud reading as its second source."""
    coordinator = coordinator_with(
        hass, [number(GENERIC_PATH, 40, unit="%", kind="integerValue")]
    )
    registry = er.async_get(hass)
    entity_id = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        local_only_unique_id("gateway-one", GENERIC_PATH),
        config_entry=coordinator.config_entry,
    ).entity_id
    (entity,) = track(coordinator)
    assert entity.available
    if stored_unit:
        registry.async_update_entity_options(entity_id, DOMAIN, {"native_unit": "%"})
    coordinator.resources[GENERIC_PATH] = Resource(
        GENERIC_PATH,
        value=40,
        has_value=True,
        metadata=ResourceMetadata(resource_type="integerValue", unit="%"),
    )
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    if stored_unit:
        # Handed over while running (8C-c): the same entry continues.
        assert registry.async_get(entity_id).unique_id != local_only_unique_id(
            "gateway-one", GENERIC_PATH
        )
    else:
        # BA-3: kept, the cloud reading is its second source.
        assert registry.async_get(entity_id).unique_id == local_only_unique_id(
            "gateway-one", GENERIC_PATH
        )
        assert keeps_local_entity(coordinator, GENERIC_PATH)
    await coordinator.async_shutdown()


async def test_setup_removes_generic_entries_the_cloud_offers_now(
    hass: HomeAssistant,
) -> None:
    """Changed by BA-3 (OA-11b, plan 3.16 rule 7, D12, D19): a generic entry
    the cloud offers now is removed only when nobody uses it; one in use
    without a unique successor (no stored unit) stays the entity of its
    reading and shows the cloud's reading (no second sensor)."""
    generic = Resource(
        GENERIC_PATH,
        value=40,
        has_value=True,
        metadata=ResourceMetadata(resource_type="integerValue", unit="%"),
    )
    in_use_resource = Resource(
        GENERIC_IN_USE,
        value=7,
        has_value=True,
        metadata=ResourceMetadata(resource_type="integerValue", unit="%"),
    )
    coordinator = coordinator_with(
        hass,
        [number(SETPOINT, 30.0)],
        _watts(COMPRESSOR, 800.0),
        generic,
        in_use_resource,
    )
    registry = er.async_get(hass)
    entry = coordinator.config_entry
    orphan = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        local_only_unique_id("gateway-one", GENERIC_PATH),
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    in_use = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        local_only_unique_id("gateway-one", GENERIC_IN_USE),
        config_entry=entry,
    )
    reviewed = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        local_only_unique_id("gateway-one", COMPRESSOR),
        config_entry=entry,
    )
    kept = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        local_only_unique_id("gateway-one", SETPOINT),
        config_entry=entry,
    )
    added = by_path(track(coordinator))
    assert registry.async_get(orphan.entity_id) is None
    assert registry.async_get(kept.entity_id) is not None
    assert registry.async_get(in_use.entity_id) is not None  # BA-3
    # A reviewed reading keeps its entry and its entity, also before its
    # first local reading: it shows the cloud's.
    assert registry.async_get(reviewed.entity_id) is not None
    assert set(added) == {SETPOINT, COMPRESSOR, GENERIC_IN_USE}
    assert added[COMPRESSOR].native_value == 800.0
    assert added[GENERIC_IN_USE].native_value == 7
    await coordinator.async_shutdown()


async def test_a_local_access_removed_while_running_keeps_the_settings(
    hass: HomeAssistant,
) -> None:
    coordinator = coordinator_with(hass, [number(SETPOINT, 30.0)])
    registry = er.async_get(hass)
    entity_id = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        local_only_unique_id("gateway-one", SETPOINT),
        config_entry=coordinator.config_entry,
    ).entity_id
    added = track(coordinator)
    runtime = coordinator.local_selection._runtime
    saved = dict(runtime.snapshot.bindings)
    runtime.snapshot = copy.copy(runtime.snapshot)
    runtime.snapshot.bindings = {}
    coordinator.async_update_listeners()
    assert registry.async_get(entity_id) is not None  # a reload cleans up
    assert not added[0].available
    runtime.snapshot = copy.copy(runtime.snapshot)
    runtime.snapshot.bindings = saved
    coordinator.async_update_listeners()
    assert added[0].available and added[0].native_value == 30.0
    await coordinator.async_shutdown()


async def test_generic_kelvin_is_no_temperature(hass: HomeAssistant) -> None:
    coordinator = coordinator_with(hass, [number("/signals/SRC.Spread", 5.0, unit="K")])
    (entity,) = track(coordinator)
    assert entity.native_unit_of_measurement == "K"
    assert entity.device_class is None
    await coordinator.async_shutdown()


async def test_local_only_readings_are_reused_while_unchanged(
    hass: HomeAssistant,
) -> None:
    coordinator = coordinator_with(hass, [])
    selection = coordinator.local_selection
    # The runtime keeps one published state per binding until the next one.
    state = SimpleNamespace(current_observations=tuple(standard_readings()))
    selection._runtime.local_state = lambda binding: state
    first = selection.local_only_observations()
    assert SETPOINT in first
    assert selection.local_only_observations() is first  # outside a pass, too
    state = SimpleNamespace(current_observations=(number(SETPOINT, 31.0),))
    assert set(selection.local_only_observations()) == {SETPOINT}
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    "name",
    [
        "CEM.DeviceID",
        "X.RemoteSKI",
        "X.MacAddress",
        "X.WlanSSID",
        "X.IPAddress",
        "X.Fingerprint",
        "X.Key",
        pytest.param("X.Token", id="X.AccessKey"),
        pytest.param("X.Password", id="X.Passcode"),
        "X.CertHash",
    ],
)
def test_more_identifier_names_are_never_offered(name) -> None:
    assert definition_for(f"/signals/{name}") is None


async def test_reviewed_readings_suggest_a_fixed_precision(hass: HomeAssistant) -> None:
    """Independent of whether a reading had arrived at registration."""
    coordinator = coordinator_with(hass, standard_readings())
    entities = by_path(track(coordinator))
    assert entities[SETPOINT].suggested_display_precision == 1
    assert entities[FLOW].suggested_display_precision == 0
    assert entities[FAN].suggested_display_precision == 0
    assert entities[SIGNAL].suggested_display_precision is None
    await coordinator.async_shutdown()


# ----------------------------------------------- ventilation readings (P31)

VENT = "/ventilation/zone1"


def ventilation_readings():
    return [
        number(VENT + "/sensors/exhaustTemp", 8.5),
        number(VENT + "/sensors/supplyTemp", 19.0),
        number(VENT + "/sensors/internalHumidity", 48.0, unit="%"),
        number(VENT + "/maxRelativeHumidity", 61.0, unit="%"),
        number(VENT + "/sensors/internalAirQuality", 640.0, unit="ppm"),
        number(VENT + "/exhaustFanPower", 35.0, unit="%"),
        number(VENT + "/exhaustFanSpeed", 1450.0, unit="1/min"),
        number(VENT + "/sensors/supplyFanRotation", 1400.0, unit="rpm"),
        number(VENT + "/summerBypass/flapPower", 30.0, unit="%"),
        number(VENT + "/elAuxHeaterPower", 0.0, unit="%"),
        number(VENT + "/applianceRunTime", 1234.0, unit="mins"),
        number(VENT + "/filter/remainingTime", 90.0, unit="mins"),
        text(VENT + "/exhaustFanLevel", "nom", ["off", "min", "red", "nom"]),
    ]


async def test_ventilation_readings_are_offered_disabled(hass: HomeAssistant) -> None:
    coordinator = coordinator_with(hass, ventilation_readings())
    entities = by_path(track(coordinator))
    assert set(entities) == {reading.request.path for reading in ventilation_readings()}
    assert not any(e.entity_registry_enabled_default for e in entities.values())
    assert all(e.entity_category is None for e in entities.values())
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("suffix", "value", "unit", "device_class", "statistics"),
    [
        ("/sensors/exhaustTemp", 8.5, "°C", SensorDeviceClass.TEMPERATURE, True),
        ("/sensors/internalHumidity", 48.0, "%", SensorDeviceClass.HUMIDITY, True),
        ("/maxRelativeHumidity", 61.0, "%", SensorDeviceClass.HUMIDITY, True),
        ("/sensors/internalAirQuality", 640.0, "ppm", None, True),
        ("/exhaustFanPower", 35.0, "%", None, True),
        ("/exhaustFanSpeed", 1450.0, "rpm", None, True),
        # The documented unit is malformed: no class and no statistics.
        ("/sensors/supplyFanRotation", 1400.0, "rpm", None, False),
        ("/applianceRunTime", 1234.0, "min", SensorDeviceClass.DURATION, False),
        ("/filter/remainingTime", 90.0, "min", SensorDeviceClass.DURATION, False),
    ],
)
async def test_ventilation_units_and_classes(
    hass: HomeAssistant, suffix, value, unit, device_class, statistics
) -> None:
    coordinator = coordinator_with(hass, ventilation_readings())
    entity = by_path(track(coordinator))[VENT + suffix]
    assert entity.native_value == value
    assert entity.native_unit_of_measurement == unit
    assert entity.device_class == device_class
    assert (entity.state_class is SensorStateClass.MEASUREMENT) is statistics
    await coordinator.async_shutdown()


async def test_ventilation_fan_level_is_a_translated_state(hass: HomeAssistant) -> None:
    coordinator = coordinator_with(hass, ventilation_readings())
    level = by_path(track(coordinator))[VENT + "/exhaustFanLevel"]
    assert level.device_class is SensorDeviceClass.ENUM
    assert level.translation_key == "ventilation_fan_level"
    assert level.options == ["off", "min", "red", "nom", "max", "dem"]
    assert level.native_value == "nom"
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("suffix", "unit"),
    [
        ("/sensors/internalHumidity", "ppm"),
        ("/sensors/internalHumidity", None),
        ("/sensors/internalAirQuality", "%"),
        ("/exhaustFanSpeed", "%"),
        ("/exhaustFanPower", "W"),
        ("/applianceRunTime", "kWh"),
        ("/sensors/exhaustTemp", "%"),
    ],
)
async def test_ventilation_readings_in_another_unit_are_not_shown(
    hass: HomeAssistant, suffix, unit
) -> None:
    coordinator = coordinator_with(hass, [number(VENT + suffix, 5.0, unit=unit)])
    entity = by_path(track(coordinator))[VENT + suffix]
    assert entity.available
    assert entity.native_value is None
    assert entity.device_class is None
    await coordinator.async_shutdown()


async def test_supply_fan_rotation_with_its_documented_unit_shows_no_value(
    hass: HomeAssistant,
) -> None:
    path = VENT + "/sensors/supplyFanRotation"
    coordinator = coordinator_with(hass, [number(path, 1400.0, unit='rpm"')])
    entity = by_path(track(coordinator))[path]
    # The local decoder does not accept the malformed unit: no numeric claim.
    assert entity.available
    assert entity.native_value is None
    assert entity.native_unit_of_measurement is None
    assert entity.device_class is None and entity.state_class is None
    await coordinator.async_shutdown()


async def test_ventilation_reading_with_a_cloud_entity_continues_it(
    hass: HomeAssistant,
) -> None:
    supply = VENT + "/sensors/supplyTemp"
    cloud = Resource(
        supply,
        value=19.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
    )
    coordinator = coordinator_with(hass, ventilation_readings(), cloud)
    entity_id = register_cloud_entity(coordinator, supply)
    entities = by_path(track(coordinator))
    assert entities[supply].unique_id == local_only_unique_id("gateway-one", supply)
    assert er.async_get(hass).async_get(entity_id).unique_id == (
        entities[supply].unique_id
    )
    assert VENT + "/sensors/exhaustTemp" in entities
    await coordinator.async_shutdown()


async def test_unread_ventilation_paths_create_no_entities(hass: HomeAssistant) -> None:
    coordinator = coordinator_with(hass, [number(VENT + "/sensors/exhaustTemp", 8.0)])
    assert set(by_path(track(coordinator))) == {VENT + "/sensors/exhaustTemp"}
    await coordinator.async_shutdown()


async def test_gateway_progress_and_internet_time_are_disabled_diagnostics(
    hass: HomeAssistant,
) -> None:
    """#9 (v16): the two gateway readings are diagnostic entities, disabled,
    and exist only where the gateway answers them."""
    templates = {row["template"]: row["response"] for row in EXAMPLES}
    progress, time_status = (
        "/gateway/dataProcessing/progress",
        "/gateway/internetTimeStatus",
    )
    coordinator = coordinator_with(
        hass, [read(templates[progress]), read(templates[time_status])]
    )
    entities = by_path(track(coordinator))
    assert set(entities) == {progress, time_status}
    for entity in entities.values():
        assert entity.entity_category is EntityCategory.DIAGNOSTIC
        assert not entity.entity_registry_enabled_default
    assert (
        entities[progress].native_value,
        entities[progress].native_unit_of_measurement,
    ) == (20, "%")
    status = entities[time_status]
    assert status.device_class is SensorDeviceClass.ENUM
    assert status.translation_key == "internet_time_status"
    assert status.options == ["not_available", "available"]
    assert status.native_value == "available"
    await coordinator.async_shutdown()
    # Without the readings (a gateway that does not offer them): no entities.
    coordinator = coordinator_with(hass, [number(SETPOINT, 34.5)])
    assert not {progress, time_status} & set(by_path(track(coordinator)))
    await coordinator.async_shutdown()


_VENTILATION_MARKERS = {
    "sensors/exhaustTemp": -32768,
    "sensors/extractTemp": 32767,
    "sensors/outdoorTemp": -32768,
    "sensors/supplyTemp": 32767,
    "sensors/internalHumidity": 255,
    "sensors/externalHumidity": 255,
    "maxRelativeHumidity": 255,
    "sensors/internalAirQuality": 65535,
    "sensors/externalAirQuality": 65535,
    "maxIndoorAirQuality": 65535,
}


async def test_official_ventilation_examples_show_no_marker_value(
    hass: HomeAssistant,
) -> None:
    """v16 declares the markers (open, short, invalid): the example values
    are shown, a reading of a marker is shown as unknown."""
    templates = {row["template"]: row["response"] for row in EXAMPLES}
    examples = [
        templates["/ventilation/{ventilationZoneId}/" + name]
        for name in _VENTILATION_MARKERS
    ]
    coordinator = coordinator_with(hass, [read(row) for row in examples])
    entities = by_path(track(coordinator))
    assert len(entities) == len(_VENTILATION_MARKERS)
    for row in examples:
        assert entities[row["id"]].native_value == row["value"], row["id"]
    await coordinator.async_shutdown()
    markers = [
        read({**row, "value": marker})
        for row, marker in zip(examples, _VENTILATION_MARKERS.values(), strict=True)
    ]
    coordinator = coordinator_with(hass, markers)
    for entity in by_path(track(coordinator)).values():
        assert entity.native_value is None, entity.resource_path
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("name", "value", "unit"),
    [
        ("sensors/internalHumidity", 255, "%"),
        ("maxRelativeHumidity", 255, "%"),
        ("sensors/internalAirQuality", 65535, "ppm"),
        ("maxIndoorAirQuality", 65535, "ppm"),
    ],
)
async def test_undeclared_ventilation_markers_show_no_value(
    hass: HomeAssistant, name, value, unit
) -> None:
    """An older firmware may send the invalid marker without declaring it."""
    path = VENT + "/" + name
    coordinator = coordinator_with(hass, [number(path, value, unit=unit)])
    assert by_path(track(coordinator))[path].native_value is None
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("value", "kind"),
    [
        (32767, "floatValue"),
        (-32768, "floatValue"),
        (3276.7, "floatValue"),
        (-3276.8, "floatValue"),
        (-32768.0, "floatValue"),
    ],
)
async def test_undeclared_temperature_markers_show_no_value(
    hass: HomeAssistant, value, kind
) -> None:
    path = VENT + "/sensors/outdoorTemp"
    coordinator = coordinator_with(hass, [number(path, value, kind=kind)])
    assert by_path(track(coordinator))[path].native_value is None
    await coordinator.async_shutdown()


async def test_other_quantities_keep_large_values(hass: HomeAssistant) -> None:
    # Only temperatures carry these markers; a large run time stays a value.
    path = VENT + "/applianceRunTime"
    coordinator = coordinator_with(hass, [number(path, 32767.0, unit="mins")])
    assert by_path(track(coordinator))[path].native_value == 32767.0
    await coordinator.async_shutdown()


# ------------------------------------------- P49b: value type, registered


async def test_a_generic_number_with_an_error_marker_is_offered(
    hass: HomeAssistant,
) -> None:
    """3A: the reported type decides, not the current value."""
    marker = number(SIGNAL, -32768, kind="integerValue", state=[{"open": -32768}])
    coordinator = coordinator_with(hass, [marker])
    entity = by_path(track(coordinator))[SIGNAL]
    assert not entity.entity_registry_enabled_default  # generic: disabled
    assert entity.available and entity.native_value is None  # "unknown"
    await coordinator.async_shutdown()


ROOM = "/heatingCircuits/hc1/roomtemperature"  # documented, no reviewed entry


def register_local_only(hass, coordinator, path):
    return er.async_get(hass).async_get_or_create(
        "sensor",
        DOMAIN,
        local_only_unique_id(coordinator.gateway.gateway_id, path),
        config_entry=coordinator.config_entry,
    )


async def test_a_registered_documented_reading_stays_served(
    hass: HomeAssistant,
) -> None:
    """4A: an entity the local plant view created keeps its local values."""
    readings = [number(ROOM, 21.25), number(SETPOINT, 34.5)]
    coordinator = coordinator_with(hass, readings)
    # C7: every reading becomes an entity (an unreviewed one disabled).
    added = by_path(track(coordinator))
    assert set(added) == {SETPOINT, ROOM}
    # Enabled like the cloud's entity of the same reading would be.
    assert added[ROOM].entity_registry_enabled_default
    await coordinator.async_shutdown()
    coordinator = coordinator_with(hass, readings)
    register_local_only(hass, coordinator, ROOM)
    entities = by_path(track(coordinator))
    assert set(entities) == {SETPOINT, ROOM}
    assert entities[ROOM].available and entities[ROOM].native_value == 21.25
    # The same entity as the local plant view's (unique ID and kind).
    assert entities[ROOM].unique_id == local_only_unique_id("gateway-one", ROOM)
    await coordinator.async_shutdown()


@pytest.mark.parametrize("in_use", [False, True])
async def test_a_cloud_resource_still_takes_over_a_registered_reading(
    hass: HomeAssistant, in_use: bool
) -> None:
    """Changed by BA-3 (OA-11b, plan 3.16 rule 7, D12, D19): the cloud's
    sensor still takes over a registered reading nobody uses; one in use
    without a unique successor (no stored unit) stays the entity of its
    reading."""
    cloud = Resource(
        ROOM,
        value=21.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
    )
    coordinator = coordinator_with(hass, [number(ROOM, 21.25)], cloud)
    entry = register_local_only(hass, coordinator, ROOM)
    registry = er.async_get(hass)
    if not in_use:
        registry.async_update_entity(
            entry.entity_id, disabled_by=er.RegistryEntryDisabler.INTEGRATION
        )
    added = by_path(track(coordinator))
    if in_use:
        assert ROOM in added
        assert registry.async_get(entry.entity_id) is not None
    else:
        assert ROOM not in added
        assert registry.async_get(entry.entity_id) is None
    await coordinator.async_shutdown()


async def test_registered_identifiers_are_never_served(hass: HomeAssistant) -> None:
    path = "/gateway/eth/ip/ipv4"
    coordinator = coordinator_with(hass, [text(path, "192.0.2.10")])
    register_local_only(hass, coordinator, path)
    assert path not in by_path(track(coordinator))
    assert path not in coordinator.local_selection.local_only_observations()
    await coordinator.async_shutdown()


async def test_a_volume_flow_in_litres_per_hour_is_shown_unscaled(
    hass: HomeAssistant,
) -> None:
    reading = number(
        FLOW, 734, unit="l/h", kind="integerValue", state=[{"lowflow": 65535}]
    )
    coordinator = coordinator_with(hass, [reading])
    flow = by_path(track(coordinator))[FLOW]
    assert (flow.native_value, flow.native_unit_of_measurement) == (734, "L/h")
    assert flow.device_class is SensorDeviceClass.VOLUME_FLOW_RATE
    await coordinator.async_shutdown()


# --------------------------------------------------- power limitation domains

DOMAIN_ROOT = "/system/powerConstraints/affectedDomain"
SHOWN_DOMAINS = {
    "additionalHeaterCh": "power_constraint_additional_heater_ch",
    "additionalHeaterDhwTank": "power_constraint_additional_heater_dhw_tank",
    "additionalHeaterPrimaryCircuit": (
        "power_constraint_additional_heater_primary_circuit"
    ),
    "refrigerantCircuit": "power_constraint_refrigerant_circuit",
    # X117: the other four domains the controller reports.
    "ch": "power_constraint_ch",
    "cooling": "power_constraint_cooling",
    "dhw": "power_constraint_dhw",
    "pool": "power_constraint_pool",
}
ADDED_DOMAIN_NAMES = {
    "ch": ("Leistungsbegrenzung: Heizung", "Power limitation: heating"),
    "cooling": ("Leistungsbegrenzung: Kühlung", "Power limitation: cooling"),
    "dhw": ("Leistungsbegrenzung: Warmwasser", "Power limitation: hot water"),
    "pool": ("Leistungsbegrenzung: Pool", "Power limitation: pool"),
}


def domain_readings(value="powerGuard"):
    return [text(f"{DOMAIN_ROOT}/{domain}", value, []) for domain in SHOWN_DOMAINS]


def test_power_limitation_domains_are_defined() -> None:
    for domain, key in SHOWN_DOMAINS.items():
        definition = definition_for(f"{DOMAIN_ROOT}/{domain}")
        assert definition is not None, domain
        assert definition.key == key
        assert definition.kind == STATE
        assert definition.enabled is False
        assert definition.translation_key == "power_constraint_domain"
        assert definition.options == (
            "power_elec_limitation",
            "power_guard",
            "power_peak_shaving",
        )
        assert definition.names[1].startswith("Power limitation: ")
    for domain, names in ADDED_DOMAIN_NAMES.items():
        assert definition_for(f"{DOMAIN_ROOT}/{domain}").names == names


async def test_power_limitation_domains_are_eight_disabled_sensors(
    hass: HomeAssistant,
) -> None:
    coordinator = coordinator_with(hass, domain_readings())
    entities = by_path(track(coordinator))
    shown = {path for path in entities if path.startswith(DOMAIN_ROOT)}
    assert shown == {f"{DOMAIN_ROOT}/{domain}" for domain in SHOWN_DOMAINS}
    for path in shown:
        entity = entities[path]
        assert not entity.entity_registry_enabled_default
        assert entity.device_class is SensorDeviceClass.ENUM
        assert entity.translation_key == "power_constraint_domain"
        assert entity.native_value == "power_guard"
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("value", "state"),
    [
        ("powerElecLimitation", "power_elec_limitation"),
        ("powerGuard", "power_guard"),
        ("powerPeakShaving", "power_peak_shaving"),
        ("power_guard", "power_guard"),
        # Not translated: shown as reported, as a state of its own.
        ("externalInputs_pv", "external_inputs_pv"),
        ("lowSourceTempStopCooling", "low_source_temp_stop_cooling"),
    ],
)
async def test_power_limitation_domain_states(
    hass: HomeAssistant, value: str, state: str
) -> None:
    path = f"{DOMAIN_ROOT}/refrigerantCircuit"
    coordinator = coordinator_with(hass, [text(path, value, [])])
    entity = by_path(track(coordinator))[path]
    assert entity.native_value == state
    assert state in entity.options
    assert entity.options[:3] == [
        "power_elec_limitation",
        "power_guard",
        "power_peak_shaving",
    ]
    await coordinator.async_shutdown()


async def test_power_limitation_domain_without_a_text_has_no_state(
    hass: HomeAssistant,
) -> None:
    path = f"{DOMAIN_ROOT}/refrigerantCircuit"
    coordinator = coordinator_with(hass, [text(path, "", [])])
    entity = by_path(track(coordinator)).get(path)
    assert entity is None or entity.native_value is None
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    "raw",
    [
        {"type": "integerValue", "value": 3},
        {"type": "arrayData", "values": ["powerGuard"]},
    ],
)
def test_power_limitation_domain_of_another_type_is_no_reading(raw) -> None:
    """The local description reads these values as text only."""
    from custom_components.bosch_buderus_heating.local_api.errors import (
        LocalResourceError,
    )

    with pytest.raises(LocalResourceError):
        read({"id": f"{DOMAIN_ROOT}/refrigerantCircuit", "writeable": 0, **raw})


async def test_power_limitation_domains_need_the_local_access(
    hass: HomeAssistant,
) -> None:
    coordinator = coordinator_with(hass, [])
    assert not [
        entity
        for entity in track(coordinator)
        if entity.resource_path.startswith(DOMAIN_ROOT)
    ]
    await coordinator.async_shutdown()
