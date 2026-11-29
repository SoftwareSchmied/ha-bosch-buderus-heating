"""The heating circuit climate in the cooling season (P10.1, P10.4).

The season of a circuit comes from its pair ``currentSuWiMode``/
``heatCoolMode``. While a circuit of a K30/K40 cools and reports a writable
cooling mode, its climate shows and changes the cooling side with one request
and a read-back; without one its heating side stays controllable. An iCom
circuit shows its cooling side only. Every value is synthetic; the writes run
through the real coordinator and write service (``tests/helpers/write_contract``).
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from homeassistant.components.climate.const import ClimateEntityFeature, HVACMode
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating.coordinator import (
    Freshness,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.heating_climate import (
    COOLING_SEASON,
    HEATING_SEASON,
    IDLE_SEASON,
    HeatingCircuitClimate,
    circuit_season,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from tests.helpers.write_contract import (
    DEVIATING,
    ContractGateway,
    contract_coordinator,
)
from tests.test_heating_controls import scalar
from tests.test_setpoint_off import sensor

ROOT = "/heatingCircuits/hc1"
MODE = ROOT + "/operationMode"
MANUAL = ROOT + "/manualRoomSetpoint"
TEMPORARY = ROOT + "/temporaryRoomSetpoint"
SU_WI = ROOT + "/currentSuWiMode"
HEAT_COOL = ROOT + "/heatCoolMode"
COOLING_MODE = ROOT + "/cooling/operationMode"
COOLING_CONTROL = ROOT + "/cooling/controlType"
COOLING_SETPOINT = ROOT + "/cooling/roomTempSetpoint"
COOLING_LEVEL = ROOT + "/cooling/temperatureLevels/on"
SEASON_OPTIMIZER = "/system/seasonOptimizer/mode"
SEASON_PATHS = (
    ROOT + "/suWiSwitchMode",
    SEASON_OPTIMIZER,
    "/system/globalSeasonOptimizer/currentMode",
)
FEATURE = ClimateEntityFeature


def readings(
    *,
    su_wi: str | None = "cooling",
    heat_cool: str | None = "cool",
    mode: str = "auto",
    cooling: str | None = "manual",
    cooling_options: tuple[str, ...] = ("off", "manual", "auto"),
    cooling_writable: bool = True,
    control: str | None = "rtcc_synthetic",
    level_writable: bool = True,
    setpoint_minimum: float = 0,
    temporary: bool = False,
):
    items = [
        scalar(MODE, mode, options=("off", "manual", "auto")),
        scalar(MANUAL, 20),
        scalar(ROOT + "/roomtemperature", 23, writable=False),
        scalar(ROOT + "/currentRoomSetpoint", 21, writable=False),
        scalar(COOLING_SETPOINT, 24, minimum=setpoint_minimum, maximum=30),
        scalar(COOLING_LEVEL, 25, writable=level_writable, minimum=18, maximum=30),
    ]
    if su_wi is not None:
        items.append(
            scalar(SU_WI, su_wi, writable=False, options=("off", "forced", "cooling"))
        )
    if heat_cool is not None:
        items.append(scalar(HEAT_COOL, heat_cool, writable=False))
    if cooling is not None:
        items.append(
            scalar(
                COOLING_MODE,
                cooling,
                writable=cooling_writable,
                options=cooling_options,
            )
        )
    if control is not None:
        items.append(scalar(COOLING_CONTROL, control, writable=False))
    if temporary:
        items.append(scalar(TEMPORARY, -1, minimum=-1, maximum=30))
    return items


def climate(hass, *items, device_type: str | None = None):
    gateway = ContractGateway(*items)
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity.hass = hass
    return gateway, coordinator, entity


# --- the season of a circuit -------------------------------------------------


@pytest.mark.parametrize(
    "su_wi,heat_cool,season",
    [
        ("cooling", "cool", COOLING_SEASON),
        ("cooling", "heatCool", COOLING_SEASON),
        ("cooling", None, COOLING_SEASON),
        ("forced", "cool", COOLING_SEASON),
        ("forced", "heat", HEATING_SEASON),
        ("forced", "heatCool", HEATING_SEASON),
        ("forced", None, HEATING_SEASON),
        ("off", "heat", IDLE_SEASON),
        ("off", "heatCool", IDLE_SEASON),
        ("off", "cool", IDLE_SEASON),
        ("off", None, IDLE_SEASON),
        ("cooling", "heat", None),
        ("future", "heat", None),
        ("forced", "future", None),
        ("idle", "heat", None),
        # Not reported: heating as before, unless the circuit says cool.
        (None, "heat", HEATING_SEASON),
        (None, "heatCool", HEATING_SEASON),
        (None, None, HEATING_SEASON),
        (None, "cool", None),
    ],
)
def test_the_season_comes_from_the_pair(su_wi, heat_cool, season):
    assert circuit_season(su_wi, heat_cool) == season


@pytest.mark.parametrize("heat_cool", ["heat", "cool", None])
def test_idle_is_a_season_on_an_icom_gateway_only(heat_cool):
    assert circuit_season("idle", heat_cool, icom=True) == IDLE_SEASON
    assert circuit_season("idle", heat_cool) is None


# --- K30/K40: the cooling side -----------------------------------------------


@pytest.mark.parametrize(
    "value,shown",
    [("off", HVACMode.OFF), ("manual", HVACMode.COOL), ("auto", HVACMode.AUTO)],
)
async def test_the_cooling_side_is_shown_and_offered(hass, value, shown):
    _, _, entity = climate(hass, *readings(cooling=value))
    assert entity.hvac_mode == shown
    assert entity.hvac_modes == [HVACMode.OFF, HVACMode.COOL, HVACMode.AUTO]
    attributes = entity.extra_state_attributes
    assert attributes["circuit_side"] == "cooling"
    assert "write_lock" not in attributes and "season" not in attributes
    assert "temporary_override" not in attributes
    assert entity.native_current_temperature == 23
    assert entity.supported_features & FEATURE.TURN_OFF


async def test_cool_writes_the_cooling_setpoint_once_and_reads_it_back(hass):
    gateway, coordinator, entity = climate(hass, *readings(cooling="manual"))
    assert entity.native_target_temperature == 24
    assert entity.supported_features & FEATURE.TARGET_TEMPERATURE
    # 0 means "off": the lowest target is the first grid value above it.
    assert (entity.min_temp, entity.max_temp, entity.target_temperature_step) == (
        0.5,
        30,
        0.5,
    )
    await entity.async_set_temperature(temperature=22.5)
    assert [(item.path, item.value) for item in gateway.sent] == [
        (COOLING_SETPOINT, 22.5)
    ]
    assert gateway.read_back_count(COOLING_SETPOINT) >= 1
    assert coordinator.data[COOLING_SETPOINT].resource.value == 22.5


async def test_a_reported_minimum_above_zero_is_the_lowest_target(hass):
    _, _, entity = climate(hass, *readings(cooling="manual", setpoint_minimum=16))
    assert entity.min_temp == 16


async def test_zero_is_no_cooling_target(hass):
    gateway, _, entity = climate(hass, *readings(cooling="manual"))
    with pytest.raises(ServiceValidationError):
        await entity.async_set_temperature(temperature=0)
    assert gateway.sent == []


async def test_auto_writes_the_cooling_level_while_it_is_writable(hass):
    gateway, _, entity = climate(hass, *readings(cooling="auto"))
    assert entity.native_target_temperature == 25
    assert entity.supported_features & FEATURE.TARGET_TEMPERATURE
    assert (entity.min_temp, entity.max_temp) == (18, 30)
    await entity.async_set_temperature(temperature=26)
    assert [(item.path, item.value) for item in gateway.sent] == [(COOLING_LEVEL, 26)]


async def test_auto_only_shows_a_cooling_level_that_is_not_writable(hass):
    gateway, _, entity = climate(hass, *readings(cooling="auto", level_writable=False))
    assert entity.native_target_temperature == 25
    assert not entity.supported_features & FEATURE.TARGET_TEMPERATURE
    with pytest.raises(ServiceValidationError) as raised:
        await entity.async_set_temperature(temperature=26)
    assert raised.value.translation_key == "hc_climate_cooling_command"
    assert gateway.sent == []


async def test_cooling_without_room_temperature_control_has_no_target(hass):
    gateway, _, entity = climate(hass, *readings(cooling="manual", control="constant"))
    assert entity.hvac_mode == HVACMode.COOL
    assert entity.native_target_temperature is None
    assert entity.supported_features == FEATURE.TURN_OFF | FEATURE.TURN_ON
    with pytest.raises(ServiceValidationError) as raised:
        await entity.async_set_temperature(temperature=22)
    assert raised.value.translation_key == "hc_climate_cooling_command"
    assert gateway.sent == []


@pytest.mark.parametrize("control", ["future_control", None])
async def test_an_unknown_cooling_control_type_counts_as_room_control(hass, control):
    _, _, entity = climate(hass, *readings(cooling="manual", control=control))
    assert entity.native_target_temperature == 24
    assert entity.supported_features & FEATURE.TARGET_TEMPERATURE


async def test_the_cooling_mode_is_written_once(hass):
    gateway, coordinator, entity = climate(hass, *readings(cooling="manual"))
    await entity.async_set_hvac_mode(HVACMode.AUTO)
    assert [(item.path, item.value) for item in gateway.sent] == [
        (COOLING_MODE, "auto")
    ]
    assert coordinator.data[COOLING_MODE].resource.value == "auto"
    assert entity.hvac_mode == HVACMode.AUTO
    await entity.async_set_hvac_mode(HVACMode.OFF)
    assert gateway.sent[-1].path == COOLING_MODE and gateway.sent[-1].value == "off"
    assert not {item.path for item in gateway.sent} & set(SEASON_PATHS)


async def test_heat_is_no_mode_of_the_cooling_side(hass):
    gateway, _, entity = climate(hass, *readings(cooling="manual"))
    with pytest.raises(ServiceValidationError):
        await entity.async_set_hvac_mode(HVACMode.HEAT)
    assert gateway.sent == []


async def test_a_deviating_read_back_fails_without_a_second_request(hass):
    gateway, _, entity = climate(hass, *readings(cooling="manual"))
    gateway.read_back(DEVIATING)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_temperature(temperature=22)
    assert gateway.write_count() == 1


@pytest.mark.parametrize("command", ["temperature", "mode"])
async def test_a_season_changed_since_it_was_shown_sends_nothing(hass, command):
    gateway, _, entity = climate(hass, *readings(cooling="manual"))
    gateway.state[SU_WI] = scalar(
        SU_WI, "forced", writable=False, options=("off", "forced", "cooling")
    )
    gateway.state[HEAT_COOL] = scalar(HEAT_COOL, "heat", writable=False)
    with pytest.raises(HomeAssistantError):
        if command == "temperature":
            await entity.async_set_temperature(temperature=22)
        else:
            await entity.async_set_hvac_mode(HVACMode.AUTO)
    assert gateway.sent == []


async def test_a_side_without_a_current_reading_sends_nothing(hass):
    """A reported cooling mode without a current reading keeps the cooling
    side, locked; nothing is written, on neither side."""
    gateway, coordinator, entity = climate(hass, *readings(cooling="manual"))
    snapshot = coordinator.data[COOLING_MODE]
    coordinator.data[COOLING_MODE] = ResourceSnapshot(
        snapshot.resource,
        True,
        snapshot.last_success,
        freshness=Freshness.STALE,
    )
    attributes = entity.extra_state_attributes
    assert attributes["circuit_side"] == "cooling"
    assert attributes["write_lock"] == "mode"
    assert entity.hvac_mode is None
    assert entity.supported_features == FEATURE(0)
    for command in (
        entity.async_set_temperature(temperature=21),
        entity.async_set_hvac_mode(HVACMode.AUTO),
    ):
        with pytest.raises(ServiceValidationError):
            await command
    assert gateway.sent == []


async def test_a_cooling_mode_changed_since_it_was_shown_sends_nothing(hass):
    gateway, _, entity = climate(hass, *readings(cooling="manual"))
    gateway.state[COOLING_MODE] = scalar(
        COOLING_MODE, "auto", options=("off", "manual", "auto")
    )
    with pytest.raises(HomeAssistantError):
        await entity.async_set_temperature(temperature=22)
    assert gateway.sent == []


@pytest.mark.parametrize("variant", ["not_writable", "one_option"])
async def test_a_cooling_mode_that_cannot_be_changed_is_only_shown(hass, variant):
    items = readings(
        cooling="manual",
        cooling_writable=variant != "not_writable",
        cooling_options=("manual",)
        if variant == "one_option"
        else ("off", "manual", "auto"),
    )
    gateway, _, entity = climate(hass, *items)
    assert entity.hvac_mode == HVACMode.COOL
    assert entity.hvac_modes == [HVACMode.COOL]
    assert entity.supported_features == FEATURE(0)
    attributes = entity.extra_state_attributes
    assert attributes["circuit_side"] == "cooling"
    assert attributes["write_lock"] == "mode"
    assert entity.native_target_temperature == 24
    for command in (
        entity.async_set_temperature(temperature=22),
        entity.async_set_hvac_mode(HVACMode.AUTO),
    ):
        with pytest.raises(ServiceValidationError):
            await command
    assert gateway.sent == []


async def test_a_declared_off_cooling_setpoint_is_no_target(hass):
    items = readings(cooling="manual")
    items[4] = Resource(
        COOLING_SETPOINT,
        value=0,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit="C",
            writable=True,
            minimum=0,
            maximum=30,
            off_values=(0,),
        ),
    )
    _, _, entity = climate(hass, *items)
    assert entity.native_target_temperature is None
    assert entity.extra_state_attributes["target_state"] == "off"


# --- K30/K40: cooling without a cooling side --------------------------------


async def test_without_a_cooling_mode_the_heating_side_stays_controllable(hass):
    items = readings(cooling=None, mode="manual", temporary=True)
    gateway, _, entity = climate(hass, *items)
    assert entity.hvac_mode == HVACMode.HEAT
    assert entity.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
    attributes = entity.extra_state_attributes
    assert attributes["season"] == "cooling"
    assert "circuit_side" not in attributes and "write_lock" not in attributes
    await entity.async_set_temperature(temperature=21)
    assert [(item.path, item.value) for item in gateway.sent] == [(MANUAL, 21)]
    await entity.async_set_hvac_mode(HVACMode.AUTO)
    assert gateway.sent[-1].path == MODE and gateway.sent[-1].value == "auto"
    # No temporary setpoint while the circuit cools (like the apps).
    assert entity.hvac_mode == HVACMode.AUTO
    assert not entity.supported_features & FEATURE.TARGET_TEMPERATURE
    assert entity.extra_state_attributes["temporary_override"] is False
    with pytest.raises(ServiceValidationError):
        await entity.async_set_temperature(temperature=22)
    assert gateway.write_count() == 2
    assert not {item.path for item in gateway.sent} & set(SEASON_PATHS)


async def test_cooling_by_the_season_optimizer_alone_locks_nothing(hass):
    # The circuit's pair says heating; the central switching only guards.
    items = readings(su_wi="forced", heat_cool="heat", cooling=None, mode="manual")
    items.append(scalar(SEASON_OPTIMIZER, "forcedCool", writable=False))
    gateway, _, entity = climate(hass, *items)
    assert entity.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
    attributes = entity.extra_state_attributes
    assert not {"season", "circuit_side", "write_lock"} & set(attributes)
    await entity.async_set_temperature(temperature=21)
    assert gateway.write_count(path=MANUAL) == 1


async def test_the_heating_season_shows_no_new_attribute(hass):
    _, _, entity = climate(
        hass, *readings(su_wi="forced", heat_cool="heat", mode="manual")
    )
    assert entity.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
    assert entity.native_target_temperature == 20
    assert not {"season", "circuit_side", "write_lock", "target_state"} & set(
        entity.extra_state_attributes
    )


# --- unclear seasons ---------------------------------------------------------


@pytest.mark.parametrize("device_type", [None, "icom"])
@pytest.mark.parametrize(
    "variant", ["cooling_heat", "unknown", "stale", "optimizer_unknown"]
)
async def test_an_unclear_season_locks_every_change(hass, device_type, variant):
    su_wi, heat_cool = (
        ("cooling", "heat")
        if variant == "cooling_heat"
        else (
            "future" if variant == "unknown" else "cooling",
            "cool",
        )
    )
    items = readings(su_wi=su_wi, heat_cool=heat_cool)
    if variant == "optimizer_unknown":
        items.append(scalar(SEASON_OPTIMIZER, "future", writable=False))
    gateway, coordinator, entity = climate(hass, *items, device_type=device_type)
    if variant == "stale":
        snapshot = coordinator.data[SU_WI]
        coordinator.data[SU_WI] = ResourceSnapshot(
            snapshot.resource, True, datetime.now(UTC), freshness=Freshness.STALE
        )
    assert entity.extra_state_attributes["write_lock"] == "season"
    assert entity.supported_features == FEATURE(0)
    for command in (
        entity.async_set_temperature(temperature=22),
        entity.async_set_hvac_mode(HVACMode.OFF),
    ):
        with pytest.raises(ServiceValidationError) as raised:
            await command
        assert raised.value.translation_key == "heating_climate_season_locked"
    assert gateway.sent == []


# --- iCom: the cooling side is only shown (U-25) -----------------------------


async def test_an_icom_circuit_shows_its_cooling_side_read_only(hass):
    gateway, _, entity = climate(
        hass, *readings(heat_cool=None, cooling="manual"), device_type="icom"
    )
    assert entity.hvac_mode == HVACMode.COOL
    assert entity.hvac_modes == [HVACMode.COOL]
    assert entity.native_target_temperature == 24
    assert entity.supported_features == FEATURE(0)
    attributes = entity.extra_state_attributes
    assert attributes["circuit_side"] == "cooling"
    assert attributes["write_lock"] == "season"
    for command in (
        entity.async_set_temperature(temperature=22),
        entity.async_set_hvac_mode(HVACMode.OFF),
        entity.async_set_hvac_mode(HVACMode.HEAT),
    ):
        with pytest.raises(ServiceValidationError) as raised:
            await command
        assert raised.value.translation_key == "heating_climate_season_locked"
    assert gateway.sent == []


async def test_an_icom_circuit_without_cooling_values_stays_locked(hass):
    gateway, _, entity = climate(
        hass,
        *readings(heat_cool=None, cooling=None, mode="manual"),
        device_type="icom",
    )
    assert entity.hvac_mode == HVACMode.HEAT
    assert entity.hvac_modes == [HVACMode.HEAT]
    assert entity.native_target_temperature == 20
    attributes = entity.extra_state_attributes
    assert attributes["write_lock"] == "season"
    assert "circuit_side" not in attributes
    with pytest.raises(ServiceValidationError) as raised:
        await entity.async_set_temperature(temperature=22)
    assert raised.value.translation_key == "heating_climate_season_locked"
    assert gateway.sent == []


# --- iCom: the summer state idle (P10.4) -------------------------------------


async def test_an_icom_circuit_in_summer_stays_controllable(hass):
    gateway, _, entity = climate(
        hass,
        *readings(su_wi="idle", heat_cool=None, cooling=None, mode="manual"),
        device_type="icom",
    )
    assert "write_lock" not in entity.extra_state_attributes
    assert entity.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
    await entity.async_set_temperature(temperature=21)
    assert [(item.path, item.value) for item in gateway.sent] == [(MANUAL, 21)]


async def test_cooling_since_the_summer_state_was_shown_sends_nothing(hass):
    gateway, _, entity = climate(
        hass,
        *readings(su_wi="idle", heat_cool=None, cooling=None, mode="manual"),
        device_type="icom",
    )
    gateway.state[SU_WI] = scalar(
        SU_WI, "cooling", writable=False, options=("off", "forced", "cooling")
    )
    with pytest.raises(HomeAssistantError):
        await entity.async_set_temperature(temperature=21)
    assert gateway.sent == []


async def test_idle_stays_unclear_on_a_k40(hass):
    gateway, _, entity = climate(
        hass, *readings(su_wi="idle", heat_cool=None, cooling=None, mode="manual")
    )
    assert entity.extra_state_attributes["write_lock"] == "season"
    with pytest.raises(ServiceValidationError) as raised:
        await entity.async_set_temperature(temperature=21)
    assert raised.value.translation_key == "heating_climate_season_locked"
    assert gateway.sent == []


# --- the summer state idle on the sensor (P10.4) -----------------------------


@pytest.mark.parametrize("device_type", ["icom", None])
async def test_the_summer_winter_sensor_knows_idle_on_icom_only(
    hass, caplog, device_type
):
    options = ("off", "forced", "cooling")
    season = scalar(SU_WI, "forced", writable=False, options=options)
    entity = sensor(hass, season, device_type=device_type, path=SU_WI)
    if device_type == "icom":
        assert entity.options == ["off", "forced", "cooling", "idle"]
        idle = scalar(SU_WI, "idle", writable=False, options=options)
        entity.coordinator.data[SU_WI] = ResourceSnapshot(idle, True, datetime.now(UTC))
        assert entity.native_value == "idle"
        assert "idle" not in caplog.text
    else:
        # PointT: unchanged, idle is no state there.
        assert entity.options == ["off", "forced", "cooling"]


def test_the_summer_state_is_translated():
    package = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
    for name, text in (
        ("strings.json", "Summer mode"),
        ("translations/en.json", "Summer mode"),
        ("translations/de.json", "Sommerbetrieb"),
    ):
        data = json.loads((package / name).read_text(encoding="utf-8"))
        states = data["entity"]["sensor"]["heating_circuit_summer_winter_mode"]["state"]
        assert states["idle"] == text, name
