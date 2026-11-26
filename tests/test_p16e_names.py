"""P16e: heating circuit and hot water names like every other entity.

The controls of heating and hot water circuits ("HC 1: Boost" before) and the
signals of heating circuit 1 ("System - Supply setpoint HC1 (signal)" before)
are named in the form of every other entity of their group: the group written
out, a dash and the name. A new entity keeps the entity ID its name of before
gave it, so entity IDs stay the same for every installation; a name set in
Home Assistant stays as well.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.control_presentation import (
    control_name,
    control_names,
)
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.local_only import definition_for
from custom_components.bosch_buderus_heating.local_only_sensor import (
    BoschBuderusLocalOnlySensor,
)
from custom_components.bosch_buderus_heating.number import (
    BoschBuderusNumber,
    build_number_descriptions,
)
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceMetadata,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_device import _coordinator
from tests.test_x40_golden import (
    FROZEN,
    PLANTS,
    build_snapshot,
    for_this_home_assistant,
)

DASH = " \N{EN DASH} "
HC2_MODE = "/heatingCircuits/hc2/operationMode"
DHW3_COMFORT = "/dhwCircuits/dhw3/temperatureLevels/high"


def _controls(hass: HomeAssistant, language: str) -> BoschBuderusDataUpdateCoordinator:
    hass.config.language = language
    return _coordinator(
        hass,
        resources=(
            Resource(HC2_MODE, "auto", True),
            Resource(DHW3_COMFORT, 55, True),
            Resource("/system/awayMode/enabled", "false", True),
            Resource("/heatSources/additionalHeater/operationMode", "auto", True),
            Resource("/heatSources/hs1/heatPumpType", "air_water", True),
        ),
    )


@pytest.mark.parametrize(
    ("language", "path", "name", "earlier"),
    [
        (
            "en",
            HC2_MODE,
            f"Heating circuit 2{DASH}Operating mode",
            "HC 2: Operating mode",
        ),
        ("de", HC2_MODE, f"Heizkreis 2{DASH}Betriebsart", "HK 2: Betriebsart"),
        (
            "en",
            DHW3_COMFORT,
            f"Hot water 3{DASH}Start threshold Comfort",
            "DHW 3: Start threshold Comfort",
        ),
        (
            "de",
            DHW3_COMFORT,
            f"Warmwasser 3{DASH}Startschwelle Komfort",
            "WW 3: Startschwelle Komfort",
        ),
        (
            "cs",
            HC2_MODE,
            f"Topný okruh 2{DASH}Provozní režim",
            "Okruh 2: Provozní režim",
        ),
        (
            "sv",
            DHW3_COMFORT,
            f"Varmvatten 3{DASH}Starttröskel Komfort",
            "VV 3: Starttröskel Komfort",
        ),
        (
            "en",
            "/system/awayMode/enabled",
            f"System{DASH}Away mode",
            "System: Away mode",
        ),
        (
            "de",
            "/system/awayMode/enabled",
            f"Anlage{DASH}Abwesenheit",
            "Anlage: Abwesenheit",
        ),
        (
            "en",
            "/heatSources/additionalHeater/operationMode",
            f"Heat pump{DASH}Auxiliary heater",
            "Heat pump: Auxiliary heater",
        ),
    ],
)
def test_controls_are_named_like_every_other_entity(
    hass: HomeAssistant, language: str, path: str, name: str, earlier: str
) -> None:
    coordinator = _controls(hass, language)
    shown, kept = control_names(coordinator, path, "X")
    assert shown == control_name(coordinator, path, "X") == name
    assert ": " not in shown.split(DASH, 1)[0]
    assert kept == earlier


def test_a_configured_circuit_name_stays(hass: HomeAssistant) -> None:
    coordinator = _controls(hass, "de")
    name = Resource("/heatingCircuits/hc2/name", "Obergeschoss", True)
    coordinator.data[name.path] = ResourceSnapshot(name, True, datetime.now(UTC))
    assert control_names(coordinator, HC2_MODE, "X") == (
        f"Obergeschoss{DASH}Betriebsart",
        "Obergeschoss: Betriebsart",
    )


def test_a_name_that_did_not_change_keeps_nothing(hass: HomeAssistant) -> None:
    coordinator = _controls(hass, "en")
    # Not a heating presentation: named by its group as before.
    shown, kept = control_names(coordinator, "/system/variableTariff/enable", "Tariff")
    assert shown == f"System{DASH}Tariff"
    assert kept is None


SIGNALS = {
    "SC.HC1.FlowTempSetp": (
        ("Vorlauf-Sollwert (Signal)", "Supply setpoint (signal)"),
        ("Vorlauf-Sollwert HK1 (Signal)", "Supply setpoint HC1 (signal)"),
    ),
    "SRC.HC1.FlowCtrl.ReqFlowTemp": (
        (
            "Angeforderte Vorlauftemperatur (Signal)",
            "Requested supply temperature (signal)",
        ),
        (
            "Angeforderte Vorlauftemperatur HK1 (Signal)",
            "Requested supply temperature HC1 (signal)",
        ),
    ),
    "SC.HC1.MaxFlowTempSetp": (
        ("Maximale Vorlauftemperatur (Signal)", "Maximum supply temperature (signal)"),
        (
            "Maximale Vorlauftemperatur HK1 (Signal)",
            "Maximum supply temperature HC1 (signal)",
        ),
    ),
    "SC.HC1.RTSD.CurrentRoomTempSetp": (
        ("Aktueller Raum-Sollwert (Signal)", "Current room setpoint (signal)"),
        ("Aktueller Raum-Sollwert HK1 (Signal)", "Current room setpoint HC1 (signal)"),
    ),
    "SC.HC1.HolidayMode": (
        ("Urlaubsmodus", "Holiday mode"),
        ("Urlaubsmodus HK1", "Holiday mode HC1"),
    ),
    "SRC.CUHP.CH.HC1PumpRelay": (
        ("Heizkreispumpe (PC1)", "Heating circuit pump (PC1)"),
        ("Heizkreispumpe HK1 (PC1)", "Heating circuit pump HC1 (PC1)"),
    ),
    "SRC.HC1.FlowCtrl.PumpVolumeFlow": (
        ("Volumenstrom (PC1)", "Flow rate (PC1)"),
        ("Volumenstrom HK1 (PC1)", "Flow rate HC1 (PC1)"),
    ),
    "SRC.HC1.FlowCtrl.PumpRequest": (
        ("Pumpenanforderung (PC1)", "Pump request (PC1)"),
        (
            f"Heizkreis 1{DASH}Pumpenanforderung (PC1)",
            "Heating circuit 1 pump request (PC1)",
        ),
    ),
    "SRC.CUHP.CH.HC1PumpSpeed": (
        ("Drehzahl Heizkreispumpe (PC1)", "Heating circuit pump speed (PC1)"),
        (
            "Drehzahl Heizkreispumpe HK1 (PC1)",
            "Heating circuit pump speed HC1 (PC1)",
        ),
    ),
}


@pytest.mark.parametrize("signal", sorted(SIGNALS))
@pytest.mark.parametrize(("language", "index"), [("de", 0), ("en", 1)])
def test_signals_of_circuit_1_are_named_in_its_group(
    hass: HomeAssistant, signal: str, language: str, index: int
) -> None:
    hass.config.language = language
    coordinator = _coordinator(hass)
    path = f"/signals/{signal}"
    sensor = BoschBuderusLocalOnlySensor(coordinator, path, definition_for(path))
    names, earlier = SIGNALS[signal]
    circuit, system = (
        ("Heizkreis 1", "Anlage")
        if index == 0
        else (
            "Heating circuit 1",
            "System",
        )
    )
    assert sensor.name == f"{circuit}{DASH}{names[index]}"
    assert sensor.suggested_object_id == f"{system}{DASH}{earlier[index]}"
    # Same unique ID and device as before: only the name moved.
    assert sensor.unique_id == f"gateway-one:local_only:signals:{signal}"


def test_raw_signal_names_stay(hass: HomeAssistant) -> None:
    coordinator = _coordinator(hass)
    path = "/signals/SC.HC1.FPD.Active"
    sensor = BoschBuderusLocalOnlySensor(coordinator, path, definition_for(path))
    assert sensor.name == f"System{DASH}Signal SC.HC1.FPD.Active"
    assert sensor._kept_object_id is None


def _platform(hass: HomeAssistant, domain: str) -> Any:
    try:
        from pytest_homeassistant.common import MockEntityPlatform
    except ImportError:  # Home Assistant before 2026.11
        from pytest_homeassistant_custom_component.common import (  # type: ignore[no-redef]
            MockEntityPlatform,
        )
    return MockEntityPlatform(hass, domain=domain, platform_name=DOMAIN)


def _hc2_setpoint(hass: HomeAssistant, entry: MockConfigEntry) -> BoschBuderusNumber:
    path = "/heatingCircuits/hc2/manualRoomSetpoint"
    resource = Resource(
        path=path,
        value=20.0,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit="C",
            minimum=5.0,
            maximum=30.0,
            writable=True,
        ),
    )
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("gateway-one", device_type="K40"), entry
    )
    # No refresh timer: the test adds the entity and ends.
    coordinator.update_interval = None
    coordinator.resources = {path: resource}
    coordinator.data = {path: ResourceSnapshot(resource, True, datetime.now(UTC))}
    coordinator.last_update_success = True
    (description,) = build_number_descriptions(coordinator.resources)
    return BoschBuderusNumber(coordinator, description)


@pytest.mark.parametrize(
    ("language", "name", "object_id"),
    [
        ("en", f"Heating circuit 2{DASH}Manual setpoint", "hc_2_manual_setpoint"),
        ("de", f"Heizkreis 2{DASH}Manueller Sollwert", "hk_2_manueller_sollwert"),
    ],
)
async def test_a_new_entity_keeps_the_entity_id_of_before(
    hass: HomeAssistant, language: str, name: str, object_id: str
) -> None:
    hass.config.language = language
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    entity = _hc2_setpoint(hass, entry)
    platform = _platform(hass, "number")
    platform.config_entry = entry
    await platform.async_add_entities([entity])
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("number", DOMAIN, entity.unique_id)
    assert entity_id is not None
    item = registry.async_get(entity_id)
    assert item is not None
    assert item.original_name == name
    assert entity_id.endswith("_" + object_id) or entity_id == f"number.{object_id}"
    assert "heating_circuit" not in entity_id and "heizkreis" not in entity_id


async def test_an_existing_entity_keeps_its_entity_id_and_own_name(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    entity = _hc2_setpoint(hass, entry)
    registry = er.async_get(hass)
    old = registry.async_get_or_create(
        "number",
        DOMAIN,
        entity.unique_id,
        config_entry=entry,
        suggested_object_id="my_upstairs_setpoint",
        original_name="HC 2: Manual setpoint",
    )
    registry.async_update_entity(old.entity_id, name="Upstairs")
    platform = _platform(hass, "number")
    platform.config_entry = entry
    await platform.async_add_entities([entity])
    new = registry.async_get(old.entity_id)
    assert new is not None
    assert new.entity_id == "number.my_upstairs_setpoint"
    assert new.name == "Upstairs"
    assert new.original_name == f"Heating circuit 2{DASH}Manual setpoint"


# One entity of each family on a full setup (the plants of the golden files):
# the entity ID as recorded before, the new name.
FAMILIES = [
    (
        "k40_own_cloud",
        "number gateway-one:heatingCircuits:hc1:boostDuration:control",
        "number.mx400_hc_1_boost_duration",
        f"Heating circuit 1{DASH}Boost duration",
    ),
    (
        "icom_gateway",
        "number gateway-one:dhwCircuits:dhw1:chargeDuration:control",
        "number.icom_dhw_1_extra_hot_water_duration",
        f"Hot water 1{DASH}Extra hot water duration",
    ),
    (
        "rrc_ct200",
        "select gateway-one:dhwCircuits:dhw1:operationMode:control",
        "select.room_controller_dhw_1_operating_mode",
        f"Hot water 1{DASH}Operating mode",
    ),
    (
        "rrc_absence",
        "number gateway-one:heatingCircuits:hc1:boostTemperature:control",
        "number.heating_hc_1_boost_temperature",
        f"Heating circuit 1{DASH}Boost temperature",
    ),
    (
        "connectkey_zone_climate",
        "number gateway-one:heatingCircuits:hc2:manualRoomSetpoint:control",
        "number.heating_synthetic_manual_setpoint",
        f"synthetic{DASH}Manual setpoint",
    ),
    (
        "k40_local_view",
        "sensor 000123:local_only:signals:SC.HC1.FlowTempSetp",
        "sensor.heating_system_supply_setpoint_hc1_signal",
        f"Heating circuit 1{DASH}Supply setpoint (signal)",
    ),
]


@pytest.mark.parametrize(("plant", "key", "entity_id", "name"), FAMILIES)
@pytest.mark.usefixtures("enable_custom_integrations")
async def test_each_family_keeps_its_entity_ids(
    hass: HomeAssistant, freezer: Any, plant: str, key: str, entity_id: str, name: str
) -> None:
    freezer.move_to(FROZEN)
    actual = await build_snapshot(hass, PLANTS[plant])
    platform, unique_id = key.split(" ", 1)
    (row,) = [
        row
        for row in actual["entities"]
        if row["platform"] == platform and row["unique_id"] == unique_id
    ]
    expected = for_this_home_assistant(
        {
            "entities": [{**row, "entity_id": entity_id}],
            "states": {},
        },
        actual.get("areas", {}),
    )
    assert row["entity_id"] == expected["entities"][0]["entity_id"]
    assert row["original_name"] == name


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_german_setup_keeps_its_entity_ids(
    hass: HomeAssistant, freezer: Any
) -> None:
    freezer.move_to(FROZEN)
    hass.config.language = "de"
    actual = await build_snapshot(hass, PLANTS["k40_own_cloud"])
    rows = {f"{row['platform']} {row['unique_id']}": row for row in actual["entities"]}
    boost = rows["number gateway-one:heatingCircuits:hc1:boostDuration:control"]
    assert boost["original_name"].startswith(f"Heizkreis 1{DASH}")
    assert boost["entity_id"].startswith("number.mx400_hk_1_")
    charge = rows["number gateway-one:dhwCircuits:dhw1:chargeDuration:control"]
    assert charge["original_name"].startswith(f"Warmwasser 1{DASH}")
    assert charge["entity_id"].startswith("number.mx400_ww_1_")
