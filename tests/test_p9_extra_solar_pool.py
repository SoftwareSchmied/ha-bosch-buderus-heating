"""P9 extra (S-46, L-41, L-42): the pool controls without a list or a step,
the state of a solar circuit and the solar yield of today.

S-46: the pool heating of an iCom gateway is a switch also when the gateway
lists no values at all while the current value is "on" or "off" (a list it
reports keeps its strict rule); both pool targets move in steps of 0.5 when
the gateway reports no step of its own.

L-41: a calculated, disabled state of each solar circuit: tank maximum
reached, hot water ready and the tank heating up, heating up, hot water
ready, or no state.

L-42: the solar yield also has "today", the day still running as the plant
recorded it so far, disabled by default. Every value is synthetic.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import derived_air_solar
from custom_components.bosch_buderus_heating.derived_air_solar import (
    DHW_MODE,
    DHW_SETPOINT,
    SolarStateSensor,
    maximum_reached,
    solar_state,
)
from custom_components.bosch_buderus_heating.derived_sensors import (
    track_calculated_sensors,
)
from custom_components.bosch_buderus_heating.family_controls import (
    ICOM_POOL_STATUS_POLICY,
)
from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.recordings.ledger import LOCAL, Ledger
from custom_components.bosch_buderus_heating.recordings.measures import (
    CALCULATED,
    RECORDING,
    EntitySpec,
    entity_name,
    entity_specs,
    measures,
)
from custom_components.bosch_buderus_heating.recordings.periods import (
    STANDARD_PERIODS,
    Period,
    bounds,
    period_value,
)
from custom_components.bosch_buderus_heating.recordings.series import BY_KEY
from custom_components.bosch_buderus_heating.switch import build_switch_descriptions
from custom_components.bosch_buderus_heating.write_policies import ControlContext
from tests.helpers.write_contract import (
    CONFIRMED,
    ContractGateway,
    contract_coordinator,
)
from tests.test_derived_values import Plant, _entry
from tests.test_icom_heat_pump_recordings import NOW, plant, recording, recordings
from tests.test_p9_hkww_derived import (
    _answers_again,
    _cloud_down,
    _cycling,
    _items_fail,
    _real_cycle,
    _until_expired,
)
from tests.test_recordings_cloud_extra import SOLAR, show
from tests.test_recordings_manager import Clock

POOL = "/heatSources/poolStatus"
ICOM = ControlContext(icom=True, family="icom")
SC1 = "/solarCircuits/sc1"
PUMP = f"{SC1}/pumpModulation"
REACHED = f"{SC1}/maxTemperatureReached"
BOTTOM = f"{SC1}/dhwTankBottomTemperature"
DASH = "\N{EN DASH}"


# ------------------------------------------------------------- S-46 pool
def pool_status(
    value: str, *, missing: bool, options: tuple[str, ...] = ()
) -> Resource:
    return Resource(
        POOL,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            writable=True,
            allowed_values=options,
            allowed_values_missing=missing,
        ),
    )


def pool_switches(resource: Resource) -> list[Any]:
    return [
        item
        for item in build_switch_descriptions({POOL: resource}, ICOM)
        if item.resource_path == POOL
    ]


@pytest.mark.parametrize("value", ["on", "off"])
def test_the_pool_switch_without_a_list_when_the_value_is_on_or_off(value) -> None:
    (switch,) = pool_switches(pool_status(value, missing=True))
    assert switch.write_policy is ICOM_POOL_STATUS_POLICY
    assert (switch.on_value, switch.off_value) == ("on", "off")
    assert switch.entity_registry_enabled_default is True


@pytest.mark.parametrize(
    "resource",
    [
        pool_status("auto", missing=True),
        pool_status("on", missing=False),
        pool_status("on", missing=False, options=("on", "off", "auto")),
    ],
    ids=["other_value", "empty_list", "longer_list"],
)
def test_no_pool_switch_with_another_value_or_a_reported_list(resource) -> None:
    assert pool_switches(resource) == []


async def test_the_pool_switch_without_a_list_writes_once(hass: HomeAssistant) -> None:
    gateway = ContractGateway(pool_status("off", missing=True))
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    gateway.read_back(CONFIRMED)
    confirmed = await coordinator.async_write_control(
        POOL, "on", ICOM_POOL_STATUS_POLICY
    )
    assert confirmed.value == "on"
    assert gateway.write_count("PUT", POOL) == 1


def pool_target(path: str, step: float | None) -> Resource:
    return Resource(
        path,
        value=27.5,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            writable=True,
            minimum=10.0,
            maximum=40.0,
            unit="C",
            step_size=step,
        ),
    )


@pytest.mark.parametrize(
    "path", ["/pool/setpointTemp", "/heatSources/poolSetpointTemperature"]
)
@pytest.mark.parametrize(("step", "expected"), [(None, 0.5), (1.0, 1.0), (0.1, 0.1)])
def test_the_pool_targets_move_in_half_degrees_without_a_step(
    path: str, step: float | None, expected: float
) -> None:
    resource = pool_target(path, step)
    (number,) = [
        item
        for item in build_number_descriptions({path: resource}, ControlContext())
        if item.resource_path == path
    ]
    assert number.native_step == expected
    assert (number.native_min_value, number.native_max_value) == (10.0, 40.0)


# ------------------------------------------------------- L-41 solar state
@pytest.mark.parametrize(
    ("reached", "bottom", "setpoint", "pump", "expected"),
    [
        (True, 20.0, 50.0, 0.0, "tank_maximum_reached"),
        (True, None, None, 80.0, "tank_maximum_reached"),
        (False, 52.0, 50.0, 60.0, "hot_water_ready_heating_up"),
        (False, 50.0, 50.0, 60.0, "hot_water_ready_heating_up"),
        (False, 40.0, 50.0, 60.0, "heating_up"),
        (False, 55.0, 50.0, 0.0, "hot_water_ready"),
        (False, 40.0, 50.0, 0.0, None),
        (None, 40.0, 50.0, None, None),
        # A setpoint of 0 (hot water off): the pump alone.
        (False, 40.0, 0.0, 30.0, "heating_up"),
        (False, 40.0, 0.0, 0.0, None),
        # Without the tank temperature or the setpoint: the pump alone.
        (False, None, 50.0, 30.0, "heating_up"),
        (False, 40.0, None, 30.0, "heating_up"),
        (None, None, None, 0.0, None),
        (None, None, None, None, None),
    ],
)
def test_the_solar_state_table(reached, bottom, setpoint, pump, expected) -> None:
    assert solar_state(reached, bottom, setpoint, pump) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("yes", True),
        ("YES", True),
        (" Yes ", True),
        ("no", False),
        ("on", True),
        ("true", True),
        (True, True),
        (False, False),
        (1, True),
        (0, False),
        (2.0, False),
        (None, None),
    ],
)
def test_the_maximum_temperature_flag(value, expected) -> None:
    assert maximum_reached(value) is expected


def _solar(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> Plant:
    plant = Plant(hass, freezer)
    plant.cloud(PUMP, 60.0, unit="%")
    plant.cloud(REACHED, "no")
    plant.cloud(BOTTOM, 41.0, unit="C")
    plant.cloud(DHW_SETPOINT, 50.0, unit="C")
    plant.cloud(DHW_MODE, "manual")
    return plant


async def test_the_solar_state_is_a_disabled_calculated_enum_sensor(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = _solar(hass, freezer)
    added: list[Any] = []
    entry = _entry()
    track_calculated_sensors(entry, plant.coordinator, added.extend)
    plant.coordinator.async_update_listeners()
    (sensor,) = [e for e in added if isinstance(e, SolarStateSensor)]
    assert sensor.unique_id == "gateway-one:solarCircuits:sc1:calculated_solar_state"
    assert sensor.translation_key == "calculated_solar_state"
    assert sensor.device_class is SensorDeviceClass.ENUM
    assert sensor.options == [
        "tank_maximum_reached",
        "hot_water_ready_heating_up",
        "heating_up",
        "hot_water_ready",
    ]
    assert sensor.entity_registry_enabled_default is False
    assert sensor.name.endswith("Solar state (calculated)")
    sensor._refresh()
    assert sensor.native_value == "heating_up"
    assert sensor.extra_state_attributes == {
        "derived_from": {
            REACHED: "cloud",
            PUMP: "cloud",
            BOTTOM: "cloud",
            DHW_SETPOINT: "cloud",
            DHW_MODE: "cloud",
        }
    }
    count = len(added)
    plant.coordinator.async_update_listeners()
    assert len(added) == count
    for unsubscribe in entry.listeners:  # no refresh timer is left behind
        unsubscribe()


async def test_the_solar_state_follows_each_cycle_and_the_outage(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = _solar(hass, freezer)
    sensor = SolarStateSensor(plant.coordinator, SC1)
    sensor._refresh()
    assert (sensor.available, sensor.native_value) == (True, "heating_up")
    # The tank reaches the setpoint while the pump runs.
    plant.later(1).cloud(BOTTOM, 50.5, unit="C")
    sensor._refresh()
    assert sensor.native_value == "hot_water_ready_heating_up"
    # The pump stops.
    plant.later(1).cloud(PUMP, 0.0, unit="%")
    sensor._refresh()
    assert sensor.native_value == "hot_water_ready"
    # Hot water off: the setpoint counts as 0, the pump alone decides.
    plant.later(1).cloud(DHW_MODE, "off")
    sensor._refresh()
    assert sensor.native_value is None
    assert sensor.extra_state_attributes is None
    plant.later(1).cloud(PUMP, 20.0, unit="%")
    sensor._refresh()
    assert sensor.native_value == "heating_up"
    # The maximum temperature wins over everything else.
    plant.later(1).cloud(REACHED, "Yes")
    sensor._refresh()
    assert sensor.native_value == "tank_maximum_reached"
    # No current pump or flag reading: unavailable.
    plant.later(1).stale_cloud(PUMP).stale_cloud(REACHED)
    sensor._refresh()
    assert sensor.available is False
    assert sensor.native_value is None


async def test_the_solar_state_through_real_coordinator_cycles(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    def reading(path: str, value: Any, unit: str | None = None) -> Resource:
        return Resource(
            path,
            value=value,
            has_value=True,
            metadata=ResourceMetadata(
                resource_type="floatValue"
                if isinstance(value, float)
                else "stringValue",
                unit=unit,
            ),
        )

    gateway, coordinator = _cycling(
        hass,
        reading(PUMP, 60.0, "%"),
        reading(REACHED, "no"),
        reading(BOTTOM, 41.0, "C"),
        reading(DHW_SETPOINT, 50.0, "C"),
        reading(DHW_MODE, "manual"),
    )
    sensor = SolarStateSensor(coordinator, SC1)
    await _real_cycle(coordinator, freezer)
    sensor._refresh()
    assert (sensor.available, sensor.native_value) == (True, "heating_up")
    gateway.state[REACHED] = reading(REACHED, "yes")
    await _real_cycle(coordinator, freezer)
    sensor._refresh()
    assert sensor.native_value == "tank_maximum_reached"
    # Only the flag fails while the cycles succeed: its last "yes" stays
    # shown within its validity, then the pump decides.
    _items_fail(gateway, REACHED)
    await _real_cycle(coordinator, freezer)
    sensor._refresh()
    assert sensor.native_value == "tank_maximum_reached"
    await _until_expired(coordinator, freezer, REACHED)
    assert coordinator.last_update_success
    sensor._refresh()
    assert (sensor.available, sensor.native_value) == (True, "heating_up")
    # The pump fails as well: no current pump or flag, unavailable.
    _items_fail(gateway, REACHED, PUMP)
    await _until_expired(coordinator, freezer, PUMP)
    assert coordinator.last_update_success
    sensor._refresh()
    assert sensor.available is False
    assert sensor.native_value is None
    await _answers_again(coordinator, gateway, freezer)
    sensor._refresh()
    assert sensor.native_value == "tank_maximum_reached"
    # The cloud stops answering: unavailable.
    await _cloud_down(coordinator, gateway, freezer)
    sensor._refresh()
    assert sensor.available is False
    await coordinator.async_shutdown()


async def test_the_solar_state_from_the_pump_alone(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = Plant(hass, freezer)
    plant.cloud(PUMP, 35.0, unit="%")
    keys = [key for key, _ in derived_air_solar.candidates(plant.coordinator)]
    assert keys == [f"solar:{SC1}"]
    sensor = SolarStateSensor(plant.coordinator, SC1)
    sensor._refresh()
    assert sensor.native_value == "heating_up"
    assert sensor.extra_state_attributes == {"derived_from": {PUMP: "cloud"}}
    plant.later(1).cloud(PUMP, 0.0, unit="%")
    sensor._refresh()
    assert sensor.native_value is None


async def test_no_solar_state_without_the_pump(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    plant = Plant(hass, freezer)
    plant.cloud(REACHED, "yes").cloud(f"{SC1}/collectorTemperature", 60.0, unit="C")
    assert [key for key, _ in derived_air_solar.candidates(plant.coordinator)] == []


# ----------------------------------------------------- L-42 solar today
def _solar_specs() -> list[EntitySpec]:
    return [
        spec
        for spec in entity_specs(measures(tuple(BY_KEY)))
        if spec.period is Period.TODAY
    ]


def test_only_the_solar_yield_has_today_and_it_is_disabled() -> None:
    today = _solar_specs()
    assert today
    assert {spec.measure.kind for spec in today} == {"solar"}
    assert not any(spec.enabled_default for spec in today)
    assert all(spec.key.endswith((":today", ":today:calculated")) for spec in today)
    others = [
        spec
        for spec in entity_specs(measures(tuple(BY_KEY)))
        if spec.measure.kind != "solar"
    ]
    assert {spec.period for spec in others} <= set(STANDARD_PERIODS)


def test_the_names_of_today() -> None:
    spec = _solar_specs()[0]
    recorded = entity_name("en", EntitySpec(spec.measure, Period.TODAY, RECORDING))
    calculated = entity_name("en", EntitySpec(spec.measure, Period.TODAY, CALCULATED))
    assert recorded.endswith(" today (system recording)")
    assert calculated.endswith(" today (calculated)")
    german = entity_name("de", EntitySpec(spec.measure, Period.TODAY, RECORDING))
    assert german.endswith(" heute (Anlagenaufzeichnung)")
    assert entity_name(
        "de", EntitySpec(spec.measure, Period.TODAY, CALCULATED)
    ).endswith(" heute (berechnet)")


def test_today_is_the_running_day_as_the_plant_recorded_it() -> None:
    today = date(2026, 11, 22)
    assert bounds(Period.TODAY, today) == (today, date(2026, 11, 23))
    assert not Period.TODAY.past
    ledger = Ledger(BY_KEY["solar"])
    # Midnight: no day cell yet, no value (never a zero).
    assert period_value(ledger, Period.TODAY, today) is None
    ledger.days["2026-11-21"] = [9.0, 24.0, LOCAL, 1, True]
    ledger.days["2026-11-22"] = [3.25, 10.0, LOCAL, 1, False]
    value = period_value(ledger, Period.TODAY, today)
    assert value is not None
    assert (value.start, value.end) == (today, date(2026, 11, 23))
    assert value.y == pytest.approx(3.25)
    assert value.final is False and value.resolution == "daily"
    yesterday = period_value(ledger, Period.YESTERDAY, today)
    assert yesterday is not None and yesterday.y == pytest.approx(9.0)
    # A day without data is a gap.
    ledger.days["2026-11-22"] = [0.0, 0.0, LOCAL, 1, False]
    gap = period_value(ledger, Period.TODAY, today)
    assert gap is not None and gap.value(False) is None


async def test_the_solar_yield_of_today_through_the_manager(
    hass: HomeAssistant,
) -> None:
    coordinator = await plant(hass, "k40_own")
    show(coordinator, SOLAR)
    path = BY_KEY["solar"].path
    clock = Clock(NOW)
    manager, calls = await recordings(
        hass, coordinator, clock, {path: lambda interval: recording(interval, 0.5)}
    )
    await manager.async_run("start")
    specs = {spec.key: spec for spec in manager.specs()}
    (today,) = [
        spec for spec in specs.values() if spec.period is Period.TODAY and spec.primary
    ]
    assert today.measure.kind == "solar"
    assert not today.enabled_default
    assert "solar" not in manager.running_series()
    # An enabled entity of today: its day is read in the hourly runs.
    release = manager.request(today.key)
    assert "solar" in manager.running_series()
    clock.now += timedelta(hours=1)
    calls.clear()
    await manager.async_run("hourly")
    assert path in {asked for asked, _ in calls}
    shown = manager.shown(today)
    assert shown is not None
    assert shown.start == NOW.date()
    assert shown.value > 0
    release()
    await coordinator.async_shutdown()
