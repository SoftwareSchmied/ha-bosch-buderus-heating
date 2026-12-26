"""PointT hot-water circuits, native readings and confirmed operation writes."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.components.water_heater import WaterHeaterEntityFeature
from homeassistant.const import UnitOfTemperature
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util.unit_conversion import TemperatureConverter
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    Freshness,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    RateLimited,
    RequestTimeout,
    Resource,
    ResourceMetadata,
    ResourceReference,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt_water_heater import (
    PointTWaterHeater,
    track_pointt_water_heaters,
)
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from custom_components.bosch_buderus_heating.runtime import BoschBuderusRuntimeData
from custom_components.bosch_buderus_heating.writes import WriteService
from tests.ha_test_helpers import (
    TEMPERATURE_UNIT_CAPABILITY,
    MockConfigEntry,
    device_info_dict,
)

ROOT = "/dhwCircuits/dhw2"
MODE = ROOT + "/operationMode"
ACTUAL = ROOT + "/actualTemp"
TARGET = ROOT + "/currentSetpoint"
MODES = ("Off", "low", "high", "ownprogram", "eco")


def resource(path, value, *, unit="C", writable=False, options=()):
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue" if isinstance(value, str) else "floatValue",
            unit=None if isinstance(value, str) else unit,
            writable=writable,
            allowed_values=options,
        ),
    )


def setup(hass, *, mode="ownprogram", options=MODES, writable=True):
    entry = MockConfigEntry(
        domain=DOMAIN, data={"brand": "buderus", "gateway_ids": ["gateway"]}
    )
    entry.add_to_hass(hass)
    client = AsyncMock()
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("gateway"), entry
    )
    resources = (
        resource(MODE, mode, writable=writable, options=options),
        resource(ACTUAL, 48.5),
        resource(TARGET, 52),
        resource(ROOT + "/temperatureLevels/low", 41, writable=True),
        resource(ROOT + "/singleChargeSetpoint", 65, writable=True),
    )
    plant = {item.path: item for item in resources}
    coordinator.resources = dict(plant)
    coordinator.data = {
        path: ResourceSnapshot(item, True, datetime.now(UTC))
        for path, item in plant.items()
    }
    coordinator.last_update_success = True
    client.get_resource.side_effect = lambda _gateway, path: plant[path]

    async def write(_gateway, path, value):
        plant[path] = replace(plant[path], value=value)

    async def poll(gateway, paths):
        return tuple(BatchItemResult(gateway, path, 200, plant[path]) for path in paths)

    client.put_resource_value.side_effect = write
    client.get_resources_bulk.side_effect = poll
    coordinator._write_service = WriteService(client, sleep=AsyncMock())
    coordinator._paths_by_group = {PollGroup.FAST: (MODE, ACTUAL, TARGET)}
    coordinator._next_update = {PollGroup.FAST: 0}
    entry.runtime_data = BoschBuderusRuntimeData(
        client, AsyncMock(), (coordinator.gateway,), (coordinator,)
    )
    heater = PointTWaterHeater(coordinator, ROOT)
    heater.hass = hass
    return entry, coordinator, heater, plant


@pytest.mark.parametrize("german", [False, True])
def test_identity_and_readings_use_the_exact_circuit(hass, german):
    hass.config.language = "de" if german else "en"
    _, coordinator, heater, _ = setup(hass)
    coordinator.data["/dhwCircuits/dhw1/actualTemp"] = ResourceSnapshot(
        resource("/dhwCircuits/dhw1/actualTemp", 12), True, datetime.now(UTC)
    )
    assert heater.name == ("Warmwasser 2" if german else "Hot water 2")
    assert heater.unique_id == "gateway:dhwCircuits:dhw2:water_heater"
    assert device_info_dict(heater.device_info)["identifiers"] == {(DOMAIN, "gateway")}
    assert heater.native_current_temperature == 48.5
    assert heater.native_target_temperature == 52
    assert heater.current_operation == "ownprogram"
    assert heater.operation_list == ["off", "low", "high", "ownprogram", "eco"]
    assert heater.supported_features == (
        WaterHeaterEntityFeature.OPERATION_MODE | WaterHeaterEntityFeature.ON_OFF
    )
    # Without a temperature control no limits and no step; the temperature
    # unit stays where Home Assistant lists it (2026.12: a capability).
    expected = {"operation_list"}
    if TEMPERATURE_UNIT_CAPABILITY["water_heater"]:
        expected.add("temperature_unit")
    assert set(heater.capability_attributes) == expected
    coordinator.client.get_resource.assert_not_awaited()
    coordinator.client.get_resources_bulk.assert_not_awaited()


@pytest.mark.parametrize("mode", MODES)
async def test_exact_mode_write_is_guarded_and_confirmed(hass, mode):
    _, coordinator, heater, _ = setup(hass, mode="high" if mode != "high" else "low")
    display = "off" if mode == "Off" else mode
    await heater.async_set_operation_mode(display)
    coordinator.client.put_resource_value.assert_awaited_once_with(
        "gateway", MODE, mode
    )
    # C35: the preflight is one bulk read; only the read-back is a single GET.
    coordinator.client.get_resources_bulk.assert_awaited_once_with("gateway", (MODE,))
    coordinator.client.get_resource.assert_awaited_once_with("gateway", MODE)
    assert heater.current_operation == display
    assert heater.native_target_temperature is None
    assert heater.native_current_temperature == 48.5
    await coordinator.async_refresh()
    assert heater.native_target_temperature == 52
    assert coordinator.client.get_resources_bulk.await_count == 2
    await coordinator.async_shutdown()


async def test_without_an_active_level_there_is_no_temperature_control(hass):
    """P09.1: in a program without a reported level, and with a reported
    setpoint that is not writable (every known gateway), nothing is offered
    or written."""
    _, coordinator, heater, _ = setup(hass)
    assert not heater.supported_features & WaterHeaterEntityFeature.TARGET_TEMPERATURE
    with pytest.raises(ServiceValidationError) as failure:
        await heater.async_set_temperature(temperature=45)
    assert failure.value.translation_key == "pointt_dhw_temperature_read_only"
    for values in (
        {"temperature": 45, "operation_mode": "high"},
        {"temperature": float("nan")},
        {"temperature": None},
    ):
        with pytest.raises(ServiceValidationError) as failure:
            await heater.async_set_temperature(**values)
        assert failure.value.translation_key == "write_validation_failed"
    coordinator.client.put_resource_value.assert_not_awaited()
    coordinator.client.get_resource.assert_not_awaited()
    del coordinator.data[TARGET]
    assert heater.native_target_temperature is None
    del coordinator.data[ACTUAL]
    assert heater.native_current_temperature is None
    assert heater.available


@pytest.mark.parametrize("writable", [False, True])
async def test_subset_unknown_codes_and_readonly_mode(hass, writable):
    _, coordinator, heater, _ = setup(
        hass,
        mode="high",
        options=("high", "ownprogram", "newMode", "off"),
        writable=writable,
    )
    assert heater.available
    # P09.8: "off" is Off on every gateway, written as listed.
    assert heater.operation_list == (["off", "high", "ownprogram"] if writable else [])
    for mode in ("eco", "newMode", "pointt:off", "Off"):
        with pytest.raises(ServiceValidationError):
            await heater.async_set_operation_mode(mode)
    if not writable:
        with pytest.raises(ServiceValidationError):
            await heater.async_set_operation_mode("off")
    coordinator.client.put_resource_value.assert_not_awaited()
    if writable:
        await heater.async_set_operation_mode("off")
        coordinator.client.put_resource_value.assert_awaited_once_with(
            "gateway", MODE, "off"
        )


async def test_heating_program_mode_keeps_its_exact_wire_code(hass):
    _, coordinator, heater, _ = setup(hass, options=(*MODES, "HCprogram"))
    assert "follow_heating_program" in heater.operation_list
    await heater.async_set_operation_mode("follow_heating_program")
    coordinator.client.put_resource_value.assert_awaited_once_with(
        "gateway", MODE, "HCprogram"
    )


@pytest.mark.parametrize("path", [ACTUAL, TARGET])
@pytest.mark.parametrize(
    "defect",
    [
        "missing",
        "stale",
        "failed",
        "wrong_path",
        "bool",
        "nan",
        "unit",
        "error",
        "unused",
        "flags",
        "collection",
        "references",
    ],
)
def test_unusable_temperature_is_not_a_reading(hass, path, defect):
    _, coordinator, heater, _ = setup(hass)
    snapshot = coordinator.data[path]
    item = snapshot.resource
    if defect == "missing":
        del coordinator.data[path]
    elif defect == "stale":
        coordinator.data[path] = replace(snapshot, freshness=Freshness.STALE)
    elif defect == "failed":
        coordinator.data[path] = replace(snapshot, available=False)
    else:
        if defect == "wrong_path":
            item = replace(item, path="/dhwCircuits/dhw1/actualTemp")
        elif defect == "bool":
            item = replace(item, value=True)
        elif defect == "nan":
            item = replace(item, value=float("nan"))
        elif defect == "unit":
            item = replace(item, metadata=replace(item.metadata, unit="l/min"))
        elif defect == "error":
            item = replace(
                item,
                metadata=replace(item.metadata, numeric_error_values=(item.value,)),
            )
        elif defect == "unused":
            item = replace(item, metadata=replace(item.metadata, used=False))
        elif defect == "flags":
            item = replace(
                item, metadata=replace(item.metadata, availability_flags_valid=False)
            )
        elif defect == "collection":
            item = replace(item, has_values=True)
        else:
            item = replace(item, references=(ResourceReference("/other"),))
        coordinator.data[path] = replace(snapshot, resource=item)
    assert (
        heater.native_current_temperature
        if path == ACTUAL
        else heater.native_target_temperature
    ) is None


@pytest.mark.parametrize("unit,value", [("C", 48.5), ("F", 119.3), ("K", 321.65)])
def test_temperature_units_are_converted_without_changing_source(hass, unit, value):
    _, coordinator, heater, _ = setup(hass)
    for path in (ACTUAL, TARGET):
        coordinator.data[path] = replace(
            coordinator.data[path], resource=resource(path, value, unit=unit)
        )
    assert heater.native_current_temperature == pytest.approx(48.5)
    assert heater.native_target_temperature == pytest.approx(48.5)


async def test_gateway_changes_are_read_before_mode_write(hass):
    _, coordinator, heater, plant = setup(hass)
    plant[MODE] = replace(plant[MODE], value="eco")
    with pytest.raises(ServiceValidationError):
        await heater.async_set_operation_mode("high")
    coordinator.client.put_resource_value.assert_not_awaited()
    assert heater.current_operation == "eco"


@pytest.mark.parametrize(
    "error", [RateLimited(120), RequestTimeout(), ServiceUnavailable()]
)
async def test_failed_preflight_never_writes(hass, error):
    _, coordinator, heater, _ = setup(hass)
    coordinator.client.get_resources_bulk.side_effect = error
    coordinator.client.get_resource.side_effect = error
    with pytest.raises(HomeAssistantError):
        await heater.async_set_operation_mode("high")
    coordinator.client.put_resource_value.assert_not_awaited()
    # C33: nothing was written; a failed read keeps the reading, as in a poll.
    assert heater.available


async def test_unconfirmed_mode_never_retries_put_and_recovers_by_polling(hass):
    _, coordinator, heater, _plant = setup(hass)
    before = heater.current_operation
    assert before != "eco"
    # Every read-back after the PUT is lost; the preflight was a bulk read.
    coordinator.client.get_resource.side_effect = RequestTimeout()
    with pytest.raises(HomeAssistantError) as failure:
        await heater.async_set_operation_mode("eco")
    assert failure.value.translation_key == "write_not_confirmed"
    coordinator.client.put_resource_value.assert_awaited_once()
    # I194: the last mode stays shown, awaiting confirmation (before:
    # unavailable); the stored reading is not current (C33).
    assert heater.available and heater.current_operation == before
    assert heater.extra_state_attributes["awaiting_confirmation"] is True
    assert coordinator.data[MODE].freshness is Freshness.STALE
    await coordinator.async_refresh()
    assert heater.available and heater.current_operation == "eco"
    assert "awaiting_confirmation" not in heater.extra_state_attributes
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("code", "shown"), [("newMode", None), ("OWNPROGRAM", "ownprogram")]
)
async def test_an_unknown_mode_keeps_the_water_heater_and_offers_nothing(
    hass, code, shown
):
    """S15: the water heater stays with its temperatures; a code not known
    here shows no operation (another case of a known one shows it) and no
    operation can be set."""
    _, coordinator, heater, plant = setup(hass, mode=code, options=(*MODES, code))
    assert heater.available
    assert heater.current_operation == shown
    assert heater.native_current_temperature == 48.5
    assert heater.operation_list == []
    assert not heater.supported_features
    with pytest.raises(ServiceValidationError):
        await heater.async_set_operation_mode("high")
    coordinator.client.put_resource_value.assert_not_awaited()
    assert plant[MODE].value == code


async def test_a_mode_read_as_off_is_off_on_every_gateway(hass):
    """P09.8: "off" is a known code; the listed modes are offered, a change
    is written once and Off is written as listed ("Off")."""
    _, coordinator, heater, plant = setup(hass, mode="off")
    assert heater.current_operation == "off"
    assert heater.operation_list == ["off", "low", "high", "ownprogram", "eco"]
    await heater.async_set_operation_mode("high")
    coordinator.client.put_resource_value.assert_awaited_once_with(
        "gateway", MODE, "high"
    )
    await heater.async_set_operation_mode("off")
    assert coordinator.client.put_resource_value.await_args.args == (
        "gateway",
        MODE,
        "Off",
    )
    assert plant[MODE].value == "Off"


async def test_discovery_adds_late_circuits_once_and_recovers_existing_identity(hass):
    entry, coordinator, _, _ = setup(hass, mode="")
    add = Mock()
    track_pointt_water_heaters(entry, coordinator, add)
    add.assert_not_called()
    mode = coordinator.data[MODE]
    updated = {
        **coordinator.data,
        MODE: replace(mode, resource=replace(mode.resource, value="high")),
    }
    coordinator.async_set_updated_data(updated)
    heater = add.call_args.args[0][0]
    assert heater.available
    identity = heater.unique_id
    coordinator.async_set_updated_data(
        {**updated, MODE: replace(updated[MODE], available=False)}
    )
    assert not heater.available
    coordinator.async_set_updated_data(updated)
    assert heater.available and heater.unique_id == identity
    add.assert_called_once()
    root3 = "/dhwCircuits/dhw3"
    coordinator.async_set_updated_data(
        {
            **updated,
            root3 + "/operationMode": ResourceSnapshot(
                resource(
                    root3 + "/operationMode", "low", writable=True, options=("low",)
                ),
                True,
                datetime.now(UTC),
            ),
        }
    )
    assert add.call_count == 2
    assert add.call_args.args[0][0].unique_id != identity
    await coordinator.async_shutdown()


def test_target_requires_a_reading_after_a_confirmed_mode_write(hass):
    from custom_components.bosch_buderus_heating.coordinator import SnapshotSource

    _, coordinator, heater, _ = setup(hass)
    timestamp = datetime.now(UTC)
    coordinator.data[MODE] = replace(
        coordinator.data[MODE], source=SnapshotSource.WRITE, last_success=timestamp
    )
    assert heater.native_target_temperature is None
    heater.async_write_ha_state = Mock()
    heater._handle_coordinator_update()
    coordinator.data[MODE] = replace(
        coordinator.data[MODE],
        source=SnapshotSource.BATCH,
        last_success=timestamp + timedelta(seconds=1),
    )
    heater._handle_coordinator_update()
    assert heater.native_target_temperature is None
    coordinator.data[TARGET] = replace(
        coordinator.data[TARGET], last_success=timestamp + timedelta(seconds=2)
    )
    assert heater.native_target_temperature == 52


# P09.1: the temperature control.
LEVEL = ROOT + "/temperatureLevels/"
CURRENT_LEVEL = ROOT + "/currentTemperatureLevel"


def bounded(path, value, minimum=40, maximum=55, *, writable=True, unit="C"):
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit=unit,
            writable=writable,
            minimum=minimum,
            maximum=maximum,
        ),
    )


def with_readings(coordinator, plant, *resources):
    for item in resources:
        plant[item.path] = item
        coordinator.resources[item.path] = item
        coordinator.data[item.path] = ResourceSnapshot(item, True, datetime.now(UTC))


def control_setup(hass, mode="high", *extra, **kwargs):
    entry, coordinator, heater, plant = setup(hass, mode=mode, **kwargs)
    with_readings(coordinator, plant, *extra)
    return entry, coordinator, heater, plant


def has_control(heater) -> bool:
    return bool(heater.supported_features & WaterHeaterEntityFeature.TARGET_TEMPERATURE)


async def test_the_active_level_is_the_temperature_control(hass):
    """Comfort (mode high) writable 40-55: a control from 40 to 55 in steps of
    1; 50 is written once on that level and confirmed by reading it back."""
    _, coordinator, heater, plant = control_setup(
        hass, "high", bounded(LEVEL + "high", 48)
    )
    assert has_control(heater)
    assert heater.supported_features & WaterHeaterEntityFeature.OPERATION_MODE
    assert (heater.min_temp, heater.max_temp) == (40, 55)
    assert heater.target_temperature_step == 1.0
    assert heater.capability_attributes["target_temp_step"] == 1.0
    assert heater.capability_attributes["min_temp"] == 40
    assert heater.capability_attributes["max_temp"] == 55
    # X71: the temperature shown is the level the control writes, not the
    # reported setpoint (52).
    assert heater.native_target_temperature == 48
    await heater.async_set_temperature(temperature=50)
    coordinator.client.put_resource_value.assert_awaited_once_with(
        "gateway", LEVEL + "high", 50.0
    )
    assert plant[LEVEL + "high"].value == 50
    assert coordinator.data[LEVEL + "high"].resource.value == 50
    # The confirmed level is shown at once.
    assert heater.native_target_temperature == 50


def _from_fahrenheit(value: float) -> float:
    """The °C value Home Assistant hands to the entity for a °F target."""
    return TemperatureConverter.convert(
        value, UnitOfTemperature.FAHRENHEIT, UnitOfTemperature.CELSIUS
    )


@pytest.mark.parametrize(
    ("path", "minimum", "fahrenheit", "written"),
    [
        (LEVEL + "high", 30, 125, 52.0),
        (LEVEL + "high", 30, 120, 49.0),
        # Whole degrees, not counted from a minimum between two degrees.
        (LEVEL + "high", 30.5, 125, 52.0),
        # A writable current setpoint takes the same whole-degree grid.
        (TARGET, 30, 125, 52.0),
        (TARGET, 30, 116, 47.0),
    ],
)
async def test_a_fahrenheit_target_takes_the_nearest_whole_degree(
    hass, path, minimum, fahrenheit, written
):
    hass.config.units = US_CUSTOMARY_SYSTEM
    _, coordinator, heater, plant = control_setup(
        hass, "high", bounded(path, 48, minimum, 60)
    )
    assert heater.capability_attributes["target_temp_step"] == 1.8
    await heater.async_set_temperature(temperature=_from_fahrenheit(fahrenheit))
    coordinator.client.put_resource_value.assert_awaited_once_with(
        "gateway", path, written
    )
    assert plant[path].value == written


async def test_a_celsius_target_is_written_as_set_or_refused(hass):
    """In °C nothing is rounded to the grid: a value between two degrees is
    refused unsent; float noise of an exact degree is not sent along."""
    _, coordinator, heater, _ = control_setup(hass, "high", bounded(LEVEL + "high", 48))
    assert heater.capability_attributes["target_temp_step"] == 1.0
    with pytest.raises(ServiceValidationError):
        await heater.async_set_temperature(temperature=51.67)
    coordinator.client.put_resource_value.assert_not_awaited()
    await heater.async_set_temperature(temperature=49.999999999999996)
    coordinator.client.put_resource_value.assert_awaited_once_with(
        "gateway", LEVEL + "high", 50.0
    )


@pytest.mark.parametrize(
    ("mode", "level", "written"),
    [
        ("low", None, "low"),
        ("eco", None, "eco"),
        ("ownprogram", "low", "low"),
        ("ownprogram", "eco", "eco"),
        ("HCprogram", "high", "high"),
    ],
)
async def test_the_level_of_the_mode_or_the_schedule_point(hass, mode, level, written):
    readings = [bounded(LEVEL + name, 45) for name in ("high", "low", "eco")]
    if level is not None:
        readings.append(resource(CURRENT_LEVEL, level))
    options = (*MODES, "HCprogram")
    _, coordinator, heater, _ = control_setup(hass, mode, *readings, options=options)
    assert has_control(heater)
    await heater.async_set_temperature(temperature=47)
    assert coordinator.client.put_resource_value.await_args_list == [
        (("gateway", LEVEL + written, 47.0),)
    ]


@pytest.mark.parametrize(
    ("mode", "level", "high"),
    [
        # Hot water off: a level shows only "Off" (W-102).
        ("Off", None, bounded(LEVEL + "high", 45)),
        ("off", None, bounded(LEVEL + "high", 45)),
        ("ownprogram", "off", bounded(LEVEL + "high", 45)),
        ("ownprogram", "comfort", bounded(LEVEL + "high", 45)),
        ("ownprogram", None, bounded(LEVEL + "high", 45)),
        # The level is not writable, has no limits or is in another unit.
        ("high", None, bounded(LEVEL + "high", 45, writable=False)),
        ("high", None, bounded(LEVEL + "high", 45, minimum=None)),
        ("high", None, bounded(LEVEL + "high", 45, maximum=None)),
        ("high", None, bounded(LEVEL + "high", 113, 104, 131, unit="F")),
        ("high", None, None),
    ],
)
async def test_no_control_without_a_writable_active_level(hass, mode, level, high):
    readings = [] if high is None else [high]
    if level is not None:
        readings.append(resource(CURRENT_LEVEL, level))
    _, coordinator, heater, _ = control_setup(hass, mode, *readings)
    assert not has_control(heater)
    assert "target_temp_step" not in (heater.capability_attributes or {})
    with pytest.raises(ServiceValidationError) as failure:
        await heater.async_set_temperature(temperature=47)
    assert failure.value.translation_key == "pointt_dhw_temperature_read_only"
    coordinator.client.put_resource_value.assert_not_awaited()


@pytest.mark.parametrize("value", [39, 56, 52.5, 47.3])
async def test_a_value_off_the_limits_or_the_whole_degrees_is_refused(hass, value):
    _, coordinator, heater, _ = control_setup(hass, "high", bounded(LEVEL + "high", 48))
    with pytest.raises(ServiceValidationError) as failure:
        await heater.async_set_temperature(temperature=value)
    assert failure.value.translation_key == "write_validation_failed"
    coordinator.client.put_resource_value.assert_not_awaited()


async def test_a_writable_current_setpoint_is_written_itself(hass):
    """A gateway that reports the current setpoint as writable (floatValue,
    °C, both limits): the control writes it, from its own limits; reported
    not writable (every known gateway), the level is written."""
    setpoint = bounded(TARGET, 52, 30, 60)
    _, coordinator, heater, plant = control_setup(
        hass, "high", bounded(LEVEL + "high", 48), setpoint
    )
    assert (heater.min_temp, heater.max_temp) == (30, 60)
    await heater.async_set_temperature(temperature=58)
    coordinator.client.put_resource_value.assert_awaited_once_with(
        "gateway", TARGET, 58.0
    )
    assert heater.native_target_temperature == 58
    with_readings(coordinator, plant, bounded(TARGET, 58, 30, 60, writable=False))
    assert (heater.min_temp, heater.max_temp) == (40, 55)
    await heater.async_set_temperature(temperature=49)
    assert coordinator.client.put_resource_value.await_args.args == (
        "gateway",
        LEVEL + "high",
        49.0,
    )


async def test_hot_water_off_offers_no_setpoint_control_either(hass):
    _, _coordinator, heater, _ = control_setup(
        hass, "Off", bounded(TARGET, 52, 30, 60), bounded(LEVEL + "high", 48)
    )
    assert not has_control(heater)


async def test_a_hmi800_hp_light_has_the_control_as_well(hass):
    """U-24 q2: with the HMI800 HP Light (component type 240) the control
    stays; it writes the hot water levels."""
    from custom_components.bosch_buderus_heating.writes import ControlContext

    _, coordinator, heater, _ = control_setup(hass, "high", bounded(LEVEL + "high", 48))
    coordinator.control_context = lambda: ControlContext(
        icom=True, hmi800_hp_light=True
    )
    assert has_control(heater)
    await heater.async_set_temperature(temperature=50)
    coordinator.client.put_resource_value.assert_awaited_once_with(
        "gateway", LEVEL + "high", 50.0
    )


async def test_a_room_controller_keeps_its_own_temperature_number(hass):
    from custom_components.bosch_buderus_heating.writes import RRC_CONTEXT

    _, coordinator, heater, _ = control_setup(hass, "high", bounded(LEVEL + "high", 48))
    coordinator.control_context = lambda: RRC_CONTEXT
    assert not has_control(heater)


async def test_the_mode_is_checked_again_before_the_level_is_written(hass):
    """The mode chose the level: a mode changed on the gateway since it was
    shown sends nothing."""
    _, coordinator, heater, plant = control_setup(
        hass, "high", bounded(LEVEL + "high", 48)
    )
    plant[MODE] = replace(plant[MODE], value="low")
    with pytest.raises(ServiceValidationError):
        await heater.async_set_temperature(temperature=50)
    coordinator.client.put_resource_value.assert_not_awaited()


@pytest.mark.parametrize(
    ("value", "icom", "shown"),
    [
        (48.5, True, 48.5),
        (250.0, True, None),
        (-120.0, True, None),
        (250.0, False, 250.0),
        (3276.8, False, None),
        (-3276.8, True, None),
    ],
)
def test_the_current_temperature_follows_the_placeholder_rules(
    hass, value, icom, shown
):
    """K8: a placeholder is no reading on any gateway; on an iCom gateway a
    value outside -100 to 200 °C is none either."""
    from custom_components.bosch_buderus_heating.writes import ControlContext

    _, coordinator, heater, _ = setup(hass)
    reading = resource(ACTUAL, value)
    coordinator.data[ACTUAL] = ResourceSnapshot(reading, True, datetime.now(UTC))
    coordinator.control_context = lambda: ControlContext(icom=icom)
    assert heater.native_current_temperature == shown


# The kind of hot water: fresh water station and combination boiler.


def typed_setup(hass, root, *extra):
    entry = MockConfigEntry(
        domain=DOMAIN, data={"brand": "buderus", "gateway_ids": ["gateway"]}
    )
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("gateway"), entry
    )
    resources = (
        resource(root + "/operationMode", "ownprogram", writable=True, options=MODES),
        resource(root + "/actualTemp", 48.5),
        resource(root + "/currentSetpoint", 52),
        resource(root + "/temperatureLevels/low", 41, writable=True),
        *extra,
    )
    plant = {item.path: item for item in resources}
    coordinator.resources = dict(plant)
    coordinator.data = {
        path: ResourceSnapshot(item, True, datetime.now(UTC))
        for path, item in plant.items()
    }
    coordinator.last_update_success = True
    heater = PointTWaterHeater(coordinator, root)
    heater.hass = hass
    return coordinator, heater


def system_info(*places):
    return Resource(
        "/system/info",
        values=tuple({"Id": 100 + place, "Tok": place} for place in places),
        has_values=True,
        metadata=ResourceMetadata(resource_type="arrayData"),
    )


DHW1 = "/dhwCircuits/dhw1"


def test_a_fresh_water_station_shows_its_outlet_temperature(hass):
    _, heater = typed_setup(
        hass, DHW1, system_info(8, 42), resource(DHW1 + "/outTemp", 46.0)
    )
    assert heater.extra_state_attributes == {"hot_water_type": "friwa"}
    assert heater.native_current_temperature == 46.0
    assert heater.native_target_temperature == 52


@pytest.mark.parametrize("outlet", [None, -3276.8, "warm"])
def test_a_fresh_water_station_without_an_outlet_reading_shows_the_usual_one(
    hass, outlet
):
    extra = [system_info(42)]
    if outlet is not None:
        extra.append(resource(DHW1 + "/outTemp", outlet))
    _, heater = typed_setup(hass, DHW1, *extra)
    assert heater.extra_state_attributes == {"hot_water_type": "friwa"}
    assert heater.native_current_temperature == 48.5


def test_a_second_circuit_with_the_station_place_follows_its_type(hass):
    root = "/dhwCircuits/dhw2"
    _, heater = typed_setup(
        hass, root, system_info(42), resource(root + "/outTemp", 46.0)
    )
    assert heater.extra_state_attributes == {"hot_water_type": "cylinder"}
    assert heater.native_current_temperature == 48.5


@pytest.mark.parametrize("dhw_type", ["COMBI", "combi"])
def test_a_combination_boiler_targets_its_comfort_level(hass, dhw_type):
    _, heater = typed_setup(
        hass,
        DHW1,
        resource(DHW1 + "/dhwType", dhw_type),
        resource(DHW1 + "/temperatureLevels/high", 58, writable=True),
    )
    assert heater.extra_state_attributes == {"hot_water_type": "combi"}
    assert heater.native_target_temperature == 58
    assert heater.native_current_temperature == 48.5


def test_a_combination_boiler_without_a_comfort_level_shows_the_setpoint(hass):
    _, heater = typed_setup(hass, DHW1, resource(DHW1 + "/dhwType", "COMBI"))
    assert heater.native_target_temperature == 52


@pytest.mark.parametrize("dhw_type", [None, "CYL", "SLS", "STORAGE_COMBI", "other"])
def test_other_hot_water_types_keep_their_readings(hass, dhw_type):
    extra = [
        resource(DHW1 + "/outTemp", 46.0),
        resource(DHW1 + "/temperatureLevels/high", 58, writable=True),
    ]
    if dhw_type is not None:
        extra.append(resource(DHW1 + "/dhwType", dhw_type))
    _, heater = typed_setup(hass, DHW1, *extra)
    assert heater.extra_state_attributes == {"hot_water_type": "cylinder"}
    assert heater.native_current_temperature == 48.5
    assert heater.native_target_temperature == 52
    assert heater.operation_list == ["off", "low", "high", "ownprogram", "eco"]


async def test_a_combination_boiler_writes_its_mode_as_before(hass):
    _entry, coordinator, heater, _plant = setup(hass, mode="high")
    combi = resource(ROOT + "/dhwType", "COMBI")
    coordinator.resources[combi.path] = combi
    await heater.async_set_operation_mode("low")
    coordinator.client.put_resource_value.assert_awaited_once_with(
        "gateway", MODE, "low"
    )
    assert heater.extra_state_attributes == {"hot_water_type": "combi"}


@pytest.mark.parametrize("mode", ["Off", "off"])
async def test_a_combination_boiler_with_hot_water_off_has_no_control(hass, mode):
    """W-102: hot water off offers no temperature, also on a combination
    boiler, whose control otherwise always writes its comfort level."""
    _entry, coordinator, heater, plant = setup(hass, mode=mode)
    combi = resource(ROOT + "/dhwType", "COMBI")
    coordinator.resources[combi.path] = combi
    with_readings(coordinator, plant, bounded(LEVEL + "high", 55, 40, 60))
    assert not has_control(heater)
    with pytest.raises(ServiceValidationError) as failure:
        await heater.async_set_temperature(temperature=57)
    assert failure.value.translation_key == "pointt_dhw_temperature_read_only"
    coordinator.client.put_resource_value.assert_not_awaited()


async def test_a_combination_boiler_controls_its_comfort_level(hass):
    """P09.1 (W-010): a combination boiler writes its comfort level in every
    mode with hot water on, also in a program without a reported level."""
    _entry, coordinator, heater, plant = setup(hass, mode="ownprogram")
    combi = resource(ROOT + "/dhwType", "COMBI")
    coordinator.resources[combi.path] = combi
    with_readings(coordinator, plant, bounded(LEVEL + "high", 55, 40, 60))
    assert has_control(heater)
    await heater.async_set_temperature(temperature=57)
    coordinator.client.put_resource_value.assert_awaited_once_with(
        "gateway", LEVEL + "high", 57.0
    )
    assert heater.native_target_temperature == 57
