"""P98 (#166): readings an iCom system reads with a value and a clear unit
that had no name of their own and gave only a disabled, unnamed reading.

The supply temperature setpoint of a heating circuit
(``/heatingCircuits/<hc>/supplyTemperatureSetpoint``) is named and enabled
by default, like the measured supply temperature of the circuit, and so is
the second hot water temperature of a boiler; its power readings and its flue
gas temperature are named and stay disabled. The setpoint's states
``off_heat`` and ``off_cool`` (a circuit switched off for heating or
cooling) are no reading. They are part of the list of iCom readings
(``resource_catalog.ICOM_LOCAL_READINGS``): the cloud's reading becomes the
named entity, and where the cloud refuses one, a local iCom access reads it
for the same entity. Their unique IDs and entity IDs stay those of the
unnamed readings. Every value here is made up.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import (
    default_promotion,
    entity_id_names,
)
from custom_components.bosch_buderus_heating.diagnostics import _path_template
from custom_components.bosch_buderus_heating.icom_supplements import (
    LIVE,
    RARE,
    CloudView,
    cadence,
    expand,
    wanted,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.pointt.redaction import (
    diagnostic_resource_path,
    resource_path_template,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    CapabilityMaturity,
    capability_maturity,
    entity_enabled_by_default,
    icom_local_reading,
    poll_group,
    resource_name,
    supports_entity,
)
from custom_components.bosch_buderus_heating.unit_contracts import implied_unit
from tests import test_x40_golden as golden
from tests.test_icom_local_plant import (
    TRANSPORT,
    cycle,
    registered,
    started,
)
from tests.test_icom_source import fast, gateway  # noqa: F401 - fixtures

SETPOINT = "/heatingCircuits/hc1/supplyTemperatureSetpoint"
SUPPLY = "/heatingCircuits/hc1/actualSupplyTemperature"
SETPOINT_ID = "heatingCircuits:hc1:supplyTemperatureSetpoint"
# The entity ID the unnamed reading had and the named one keeps.
SETPOINT_ENTITY = "sensor.icom_heating_circuit_1_supply_temperature_setpoint"
SETPOINT_NAME = "Heating circuit 1 \N{EN DASH} Supply temperature setpoint"

GAS_AIR = "/heatSources/gasAirPressure"
CORRECTION = "/heatSources/energyMonitoring/correctionFactor"
START = "/heatSources/energyMonitoring/startDateTime"
CHIMNEY = "/heatSources/chimneyTemperature"
# path: German name, English name, type, unit ("" none), enabled by default.
READINGS: dict[str, tuple[str, str, str, str, bool]] = {
    SETPOINT: (
        "Vorlauf-Solltemperatur",
        "Supply temperature setpoint",
        "floatValue",
        "C",
        True,
    ),
    "/heatSources/actualPower": (
        "Aktuelle Leistung Wärmeerzeuger",
        "Heat source current power",
        "floatValue",
        "kW",
        True,
    ),
    "/heatSources/actualCHPower": (
        "Aktuelle Leistung Heizen",
        "Current heating power",
        "floatValue",
        "kW",
        True,
    ),
    "/heatSources/actualDHWPower": (
        "Aktuelle Leistung Warmwasser",
        "Current hot water power",
        "floatValue",
        "kW",
        True,
    ),
    "/heatSources/chimneyTemperature": (
        "Abgastemperatur Wärmeerzeuger",
        "Heat source flue gas temperature",
        "floatValue",
        "C",
        True,
    ),
    "/system/sensors/temperatures/hotWater_t2": (
        "Warmwassertemperatur 2",
        "Hot water temperature 2",
        "floatValue",
        "C",
        True,
    ),
    # Unclear meaning: disabled, named after the path, only the unit.
    "/heatSources/burnerPowerSetpoint": (
        "Brennerleistung Sollwert",
        "Burner power setpoint",
        "floatValue",
        "kW",
        False,
    ),
    GAS_AIR: (
        "Gas-Luft-Druck",
        "Gas air pressure",
        "floatValue",
        "Pascal",
        False,
    ),
    "/heatSources/energyMonitoring/tankLevel": (
        "Energie-Monitoring Tankstand",
        "Energy monitoring tank level",
        "floatValue",
        "kWh",
        False,
    ),
    "/heatSources/energyMonitoring/minTankLevel": (
        "Energie-Monitoring minimaler Tankstand",
        "Energy monitoring minimum tank level",
        "floatValue",
        "kWh",
        False,
    ),
    "/heatSources/energyMonitoring/maxTankLevel": (
        "Energie-Monitoring maximaler Tankstand",
        "Energy monitoring maximum tank level",
        "floatValue",
        "kWh",
        False,
    ),
    CORRECTION: (
        "Energie-Monitoring Korrekturfaktor",
        "Energy monitoring correction factor",
        "floatValue",
        "",
        False,
    ),
    START: (
        "Energie-Monitoring Startzeit",
        "Energy monitoring start time",
        "stringValue",
        "",
        False,
    ),
}
TEMPERATURES = [path for path, row in READINGS.items() if row[3] == "C"]
INTEGRATION = er.RegistryEntryDisabler.INTEGRATION
USER = er.RegistryEntryDisabler.USER


def _resource(path: str, value: Any, unit: str | None, kind: str = "floatValue"):
    document: dict[str, Any] = {
        "id": path,
        "type": kind,
        "writeable": 0,
        "recordable": 0,
        "value": value,
    }
    if unit is not None:
        document["unitOfMeasure"] = unit
    return parse_resource(document, path=path)


# ------------------------------------------------------------------ catalog


@pytest.mark.parametrize("path", list(READINGS))
def test_each_reading_has_its_name_shape_and_default(path: str) -> None:
    german, english, kind, unit, enabled = READINGS[path]
    reading = icom_local_reading(path)
    assert reading is not None
    assert reading.names == (german, english)
    assert resource_name(path, language="de") == german
    assert resource_name(path, language="en") == english
    assert capability_maturity(path) is not CapabilityMaturity.OBSERVED
    assert entity_enabled_by_default(path) is enabled
    value: Any = "2026-01-01T00:00:00" if kind == "stringValue" else 40.0
    assert supports_entity(_resource(path, value, unit or None, kind))
    if kind == "stringValue":
        assert not supports_entity(_resource(path, 40.0, None))
        return
    if unit:
        # Another unit gives no entity (the schema of the reading).
        assert not supports_entity(_resource(path, 40.0, "%", kind))
    assert not supports_entity(_resource(path, "40", None, "stringValue"))


def test_every_circuit_has_its_supply_setpoint() -> None:
    for circuit in ("hc1", "hc2", "hc12"):
        path = f"/heatingCircuits/{circuit}/supplyTemperatureSetpoint"
        assert resource_name(path, language="en") == "Supply temperature setpoint"
        assert entity_enabled_by_default(path)
    # Not below a deeper part of the circuit.
    assert (
        icom_local_reading("/heatingCircuits/hc1/cooling/supplyTemperatureSetpoint")
        is None
    )


def test_the_setpoint_is_read_like_the_supply_temperature() -> None:
    """The cloud reads it in the group of the circuit's measured supply
    temperature; the local access every minute like that one."""
    setpoint = _resource(SETPOINT, 41.0, "C")
    supply = _resource(SUPPLY, 39.5, "C")
    assert poll_group(setpoint, icom=True) is poll_group(supply, icom=True)
    reading = icom_local_reading(SETPOINT)
    assert reading is not None and cadence(reading) == LIVE
    paths = expand({"hc": ("hc1", "hc2"), "dhw": ("dhw1",), "hs": ("hs1",)})
    assert paths[SETPOINT] == LIVE
    assert paths["/heatingCircuits/hc2/supplyTemperatureSetpoint"] == LIVE
    # The power is read every minute, a disabled reading every 15 minutes.
    assert paths["/heatSources/actualCHPower"] == LIVE
    assert paths[GAS_AIR] == RARE
    assert paths[START] == RARE


@pytest.mark.parametrize(
    ("path", "value", "unit"),
    [
        ("/system/sensors/temperatures/hotWater_t2", 48.5, "C"),
        ("/heatSources/actualPower", 4.5, "kW"),
        ("/heatSources/actualCHPower", 4.5, "kW"),
        ("/heatSources/actualDHWPower", 0.0, "kW"),
        (CHIMNEY, 61.0, "C"),
    ],
)
def test_an_enabled_reading_is_read_every_minute(
    path: str, value: float, unit: str
) -> None:
    """The cloud reads an enabled measured value like the circuit's supply
    temperature, the second hot water temperature too."""
    supply = _resource(SUPPLY, 39.5, "C")
    reading = _resource(path, value, unit)
    assert poll_group(reading, icom=True) is poll_group(supply, icom=True)
    assert poll_group(supply, icom=True).value == "fast"


@pytest.mark.parametrize("path", TEMPERATURES)
def test_a_temperature_without_a_unit_is_in_celsius_on_icom(path: str) -> None:
    assert implied_unit(path, None, icom=True) == "C"
    assert implied_unit(path, None) is None


def test_a_reading_the_cloud_offers_is_not_read_locally() -> None:
    paths = expand({"hc": ("hc1",)})
    offered = CloudView(offered=frozenset({SETPOINT}), results={SETPOINT: "success"})
    assert SETPOINT not in wanted(paths, offered)
    refused = CloudView(offered=frozenset(), results={SETPOINT: "http_403"})
    assert wanted(paths, refused)[SETPOINT] == LIVE


@pytest.mark.parametrize("path", list(READINGS))
def test_the_unnamed_readings_keep_their_entity_ids(path: str) -> None:
    """N15: a reading named in this version keeps the entity ID of its
    unnamed reading, also when the round of 0.9.3 still runs."""
    unique_id = "gw:" + path.strip("/").replace("/", ":")
    assert entity_id_names._NAMED_READINGS.fullmatch(unique_id)
    assert entity_id_names._NAMED_READINGS.fullmatch(unique_id + ":source_local")


def test_the_setpoint_is_enabled_once_on_an_existing_installation() -> None:
    """The unnamed readings were registered disabled; the update enables the
    ones enabled by default now once (a round of its own), nothing else."""
    round_ = default_promotion.P98_ROUND
    assert default_promotion.promoted("sensor", "gw:" + SETPOINT_ID, round_)
    assert default_promotion.promoted(
        "sensor", "gw:heatingCircuits:hc3:supplyTemperatureSetpoint", round_
    )
    for path in READINGS:
        unique_id = "gw:" + path.strip("/").replace("/", ":")
        assert default_promotion.promoted(
            "sensor", unique_id, round_
        ) is entity_enabled_by_default(path), path
    assert not default_promotion.promoted(
        "sensor", "gw:heatSources:actualPowerMax", round_
    )
    assert not default_promotion.promoted(
        "sensor", "gw:heatSources:hs1:actualPower", round_
    )
    assert not default_promotion.promoted("number", "gw:" + SETPOINT_ID, round_)
    assert not default_promotion.promoted(
        "sensor", "gw:heatingCircuits:hc1:supplyTemperatureSetpoint:control", round_
    )
    # Not part of the round of 0.9.3-beta.8.
    assert not default_promotion.promoted("sensor", "gw:" + SETPOINT_ID)


async def test_an_installation_of_0_9_3_runs_only_the_new_round(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """The round of 0.9.3-beta.8 ran before: a control it enabled and the
    integration disabled again stays disabled; the setpoint is enabled once,
    one the user disabled stays so."""
    from tests.ha_test_helpers import MockConfigEntry

    entry = MockConfigEntry(domain="bosch_buderus_heating")
    entry.add_to_hass(hass)
    key = default_promotion.STORAGE_PREFIX + entry.entry_id
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {"rounds": [default_promotion.ROUND]},
    }
    registry = er.async_get(hass)

    def register(platform: str, unique_id: str, disabled_by) -> str:
        return registry.async_get_or_create(
            platform,
            "bosch_buderus_heating",
            unique_id,
            config_entry=entry,
            disabled_by=disabled_by,
        ).entity_id

    setpoint = register("sensor", "gw:" + SETPOINT_ID, INTEGRATION)
    by_user = register(
        "sensor", "gw:heatingCircuits:hc2:supplyTemperatureSetpoint", USER
    )
    boost = register("switch", "gw:heatingCircuits:hc1:boostMode:control", INTEGRATION)
    power = register("sensor", "gw:heatSources:actualCHPower", INTEGRATION)
    other = register("sensor", "gw:heatSources:gasAirPressure", INTEGRATION)
    await default_promotion.async_promote_defaults(hass, entry)
    assert registry.async_get(setpoint).disabled_by is None
    assert registry.async_get(by_user).disabled_by is USER
    assert registry.async_get(boost).disabled_by is INTEGRATION
    assert registry.async_get(power).disabled_by is None
    assert registry.async_get(other).disabled_by is INTEGRATION
    assert hass_storage[key]["data"] == {"rounds": sorted(default_promotion.ROUNDS)}
    # Never again: disabled by the integration afterwards, it stays so.
    registry.async_update_entity(setpoint, disabled_by=INTEGRATION)
    await default_promotion.async_promote_defaults(hass, entry)
    assert registry.async_get(setpoint).disabled_by is INTEGRATION


# ------------------------------------------------- off_heat and off_cool


def _with_states(path: str, value: Any, states: list[dict[str, Any]]):
    return parse_resource(
        {
            "id": path,
            "type": "floatValue",
            "writeable": 0,
            "recordable": 0,
            "value": value,
            "unitOfMeasure": "C",
            "state": states,
        },
        path=path,
    )


OFF_STATES = [{"off_heat": 0}, {"off_cool": 90}]


def test_the_off_states_of_the_setpoint_are_markers() -> None:
    assert _with_states(SETPOINT, 35.0, OFF_STATES).metadata.off_values == (0, 90)
    other = "/heatingCircuits/hc7/supplyTemperatureSetpoint"
    assert _with_states(other, 35.0, [{"off_cool": "90"}]).metadata.off_values == (90,)
    # "off" stays a marker beside them.
    assert _with_states(
        SETPOINT, 1.0, [{"off": -1}, *OFF_STATES]
    ).metadata.off_values == (
        -1,
        0,
        90,
    )


@pytest.mark.parametrize(
    "path",
    [
        SUPPLY,
        "/heatSources/supplyTemperatureSetpoint",
        "/heatingCircuits/hc1/manualRoomSetpoint",
        "/heatingCircuits/hc1/cooling/supplyTemperatureSetpoint",
        "/dhwCircuits/dhw1/supplyTemperatureSetpoint",
    ],
)
def test_other_paths_keep_off_alone(path: str) -> None:
    assert _with_states(path, 35.0, OFF_STATES).metadata.off_values == ()
    assert _with_states(path, 35.0, [{"off": 0}]).metadata.off_values == (0,)


@pytest.mark.parametrize(
    ("value", "code"),
    [
        (0, "off_marker"),
        (0.0, "off_marker"),
        (90, "off_marker"),
        (35.0, "shown"),
        (89.5, "shown"),
    ],
)
async def test_a_switched_off_circuit_shows_no_setpoint(
    hass: HomeAssistant, value: Any, code: str
) -> None:
    """The way of a local answer to the sensor (as in P72): 0 and 90 with
    the states off_heat and off_cool are "off", other values a reading."""
    from tests.test_p72_icom_supplement_chain import _document, _shown

    descriptions, available, shown, attributes, found = _shown(
        hass, _document(SETPOINT, value, state=OFF_STATES)
    )
    assert len(descriptions) == 1 and available is True
    assert found == code
    if code == "off_marker":
        assert shown is None
        assert attributes == {"reported_state": "off"}
    else:
        assert shown == pytest.approx(value)


@pytest.mark.parametrize("value", [-35.0, 0.0, 250.0, 30000.0])
async def test_the_gas_air_pressure_is_shown_in_pascal_also_below_0(
    hass: HomeAssistant, value: float
) -> None:
    """A pressure difference: no range of the water pressure; "Pascal" is Pa."""
    from tests.test_p72_icom_supplement_chain import _document, _shown

    (description,), available, shown, _, code = _shown(hass, _document(GAS_AIR, value))
    assert available is True and code == "shown"
    assert shown == pytest.approx(value)
    assert description.native_unit_of_measurement == "Pa"
    assert description.entity_registry_enabled_default is False


@pytest.mark.parametrize(
    ("states", "value", "code"),
    [
        ([{"open": -3276.8}, {"short": 3276.7}], -3276.8, "error_marker"),
        ([{"open": -3276.8}, {"short": 3276.7}], 3276.7, "error_marker"),
        ([{"open": 6553.5}], 6553.5, "error_marker"),
        (None, 3276.8, "placeholder"),
        ([{"open": -3276.8}], 230.0, "shown"),
    ],
)
async def test_the_flue_gas_temperature_knows_open_and_short(
    hass: HomeAssistant, states: Any, value: float, code: str
) -> None:
    """A sensor not connected or shorted shows unknown; a hot flue gas above
    200 °C is a reading."""
    from tests.test_p72_icom_supplement_chain import _document, _shown

    extra = {} if states is None else {"state": states}
    (description,), available, shown, _, found = _shown(
        hass, _document(CHIMNEY, value, **extra)
    )
    assert available is True
    assert found == code
    assert (shown is not None) is (code == "shown")
    assert description.entity_registry_enabled_default is True


async def test_an_unclear_reading_has_its_unit_only(hass: HomeAssistant) -> None:
    """The correction factor without a unit, also with "other"; the start of
    the energy monitoring as a text."""
    from tests.test_p72_icom_supplement_chain import _document, _shown

    for unit in (" ", "other", None):
        (description,), _, shown, _, code = _shown(
            hass, _document(CORRECTION, 0.95, unit=unit)
        )
        assert code == "shown" and shown == pytest.approx(0.95), unit
        assert description.native_unit_of_measurement is None
        assert description.device_class is None
    (description,), _, shown, _, code = _shown(
        hass, _document(START, "2026-10-01T00:00:00")
    )
    assert code == "shown" and shown == "2026-10-01T00:00:00"
    assert description.device_class is None
    assert description.entity_registry_enabled_default is False


# ------------------------------------------ a KM200 without a cloud (local)


@pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled", "fast")
async def test_a_local_system_shows_the_setpoint_with_its_rules(
    hass: HomeAssistant,
    gateway,  # noqa: F811
) -> None:
    """A system read in full from its iCom gateway, no cloud: the setpoint is
    an enabled sensor in °C with the entity ID of the unnamed reading; a
    placeholder and a value outside the plausible range show unknown over
    real cycles, a value without a unit is in °C."""
    gateway.documents[SETPOINT] = {
        **gateway.documents[SETPOINT],
        "value": 41.5,
        "unitOfMeasure": "C",
    }
    cloud_request = AsyncMock(side_effect=AssertionError("no cloud request"))
    with patch(TRANSPORT, cloud_request):
        entry, view = await started(hass, gateway)
        await cycle(hass, view)
        entity = registered(hass, entry)[f"000123:{SETPOINT_ID}"]
        assert entity.entity_id == SETPOINT_ENTITY
        assert entity.disabled_by is None
        assert entity.original_name == SETPOINT_NAME
        state = hass.states.get(SETPOINT_ENTITY)
        assert state is not None and float(state.state) == 41.5
        assert state.attributes["unit_of_measurement"] == "°C"
        assert state.attributes["device_class"] == "temperature"
        assert state.attributes["state_class"] == "measurement"
        for value in (3276.8, -3276.8, 250.0, -120.0):
            gateway.documents[SETPOINT] = {
                **gateway.documents[SETPOINT],
                "value": value,
            }
            await cycle(hass, view)
            assert hass.states.get(SETPOINT_ENTITY).state == "unknown", value
        document = {**gateway.documents[SETPOINT], "value": 0.0}
        document.pop("unitOfMeasure")
        gateway.documents[SETPOINT] = document
        await cycle(hass, view)
        state = hass.states.get(SETPOINT_ENTITY)
        assert float(state.state) == 0.0
        assert state.attributes["unit_of_measurement"] == "°C"
        # A circuit switched off: 0 (heating) and 90 (cooling) with their
        # states are "off", no temperature; a setpoint shows again after.
        for value in (0.0, 90.0):
            gateway.documents[SETPOINT] = {
                **gateway.documents[SETPOINT],
                "value": value,
                "state": OFF_STATES,
            }
            await cycle(hass, view)
            state = hass.states.get(SETPOINT_ENTITY)
            assert state.state == "unknown", value
            assert state.attributes["reported_state"] == "off"
        gateway.documents[SETPOINT] = {**gateway.documents[SETPOINT], "value": 33.0}
        await cycle(hass, view)
        state = hass.states.get(SETPOINT_ENTITY)
        assert float(state.state) == 33.0
        assert "reported_state" not in state.attributes
    cloud_request.assert_not_called()
    await hass.config_entries.async_unload(entry.entry_id)


# --------------------------------------------------------- iCom with a cloud


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_update_enables_the_cloud_setpoint_with_its_entity_id(
    hass: HomeAssistant, freezer: Any
) -> None:
    """The golden iCom plant through the cloud, as an installation of
    0.9.4-beta.5: the unnamed setpoint registered disabled by the integration.
    The update enables it before it is added, with its entity ID and the new
    name, and it shows the cloud's value. A reading the user disabled stays."""
    freezer.move_to(golden.FROZEN)
    original = golden.managed_entry
    registered_ids: dict[str, str] = {}
    unique_id = f"gateway-one:{SETPOINT_ID}"
    kept = "gateway-one:heatingCircuits:hc2:supplyTemperatureSetpoint"

    def existing(hass_: HomeAssistant, gateway_: Any) -> Any:
        entry = original(hass_, gateway_)
        registry = er.async_get(hass_)
        for item, disabled_by, object_id in (
            (
                unique_id,
                INTEGRATION,
                "icom_heating_circuit_1_supply_temperature_setpoint",
            ),
            (kept, USER, "icom_heating_circuit_2_supply_temperature_setpoint"),
        ):
            registered_ids[item] = registry.async_get_or_create(
                "sensor",
                "bosch_buderus_heating",
                item,
                config_entry=entry,
                disabled_by=disabled_by,
                suggested_object_id=object_id,
            ).entity_id
        return entry

    with patch.object(golden, "managed_entry", existing):
        snapshot = await golden.build_snapshot(hass, golden.PLANTS["icom_gateway"])
    registry = er.async_get(hass)
    entity = registry.async_get(registered_ids[unique_id])
    assert entity is not None
    assert entity.entity_id == SETPOINT_ENTITY
    assert entity.disabled_by is None
    assert entity.original_name == SETPOINT_NAME
    assert registry.async_get(registered_ids[kept]).disabled_by is USER
    state = snapshot["states"]["sensor " + unique_id]
    # The cloud's value of the fixture, as a number.
    assert float(state["state"]) == pytest.approx(float(state["state"]))
    assert state["attributes"]["unit_of_measurement"] == "°C"
    assert state["attributes"]["device_class"] == "temperature"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_new_cloud_installation_has_the_setpoint_enabled(
    hass: HomeAssistant, freezer: Any
) -> None:
    freezer.move_to(golden.FROZEN)
    snapshot = await golden.build_snapshot(hass, golden.PLANTS["icom_gateway"])
    (row,) = (
        item
        for item in snapshot["entities"]
        if item["unique_id"] == f"gateway-one:{SETPOINT_ID}"
    )
    assert row["entity_id"] == SETPOINT_ENTITY
    assert row["disabled_by"] is None
    assert row["original_name"] == SETPOINT_NAME
    assert row["platform"] == "sensor"


# Readings of an iCom gateway directly below the heat sources: names, no
# identifiers. Before, the diagnostics' templates and the logs gave each as
# "/heatSources/{hs}".
HEAT_SOURCE_NAMES = (
    "/heatSources/actualPower",
    "/heatSources/actualCHPower",
    "/heatSources/actualDHWPower",
    "/heatSources/chimneyTemperature",
    "/heatSources/supplyTemperatureSetpoint",
    "/heatSources/burnerPowerSetpoint",
    "/heatSources/burnerModulationSetpoint",
    "/heatSources/gasAirPressure",
    "/heatSources/CHpumpModulation",
    "/heatSources/ChimneySweeper",
    "/heatSources/applianceSupplyTemperature",
    "/heatSources/fanSpeed_setpoint",
    "/heatSources/nominalCHPower",
    "/heatSources/nominalDHWPower",
    "/heatSources/powerSetpoint",
    "/heatSources/energyMonitoring/tankLevel",
)


@pytest.mark.parametrize("path", HEAT_SOURCE_NAMES)
def test_the_diagnostics_template_keeps_a_heat_source_reading(path: str) -> None:
    assert _path_template(path) == path
    assert resource_path_template(path) == path
    assert diagnostic_resource_path(path) == path


@pytest.mark.parametrize(
    "path", ["/heatSources/0016d3cca427/actualPower", "/heatSources/hs1/actualPower"]
)
def test_a_heat_source_identifier_still_becomes_its_placeholder(path: str) -> None:
    assert _path_template(path) == "/heatSources/{hs}/actualPower"
