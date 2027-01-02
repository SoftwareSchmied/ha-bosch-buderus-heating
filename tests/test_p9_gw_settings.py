"""Gateway settings of package P9 gateway: the LED switch-off time and the
time zone (R-35, R-34).

Every value is synthetic. The writes run through the real coordinator and
the real write paths on the fake gateway of the write contract
(``tests/helpers/write_contract``): read fresh, sent once, read back; a
refusal sends nothing more, an open outcome is decided by reading.
"""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import patch

import pytest
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating import gateway_settings, time_zone_names
from custom_components.bosch_buderus_heating import gateway_time_zone as module
from custom_components.bosch_buderus_heating.gateway_time_zone import (
    GatewayTimeZoneSelect,
)
from custom_components.bosch_buderus_heating.number import (
    BoschBuderusNumber,
    build_number_descriptions,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from custom_components.bosch_buderus_heating.writes import assess_control
from tests.helpers.write_contract import (
    DEVIATING,
    MISSING,
    TIMEOUT,
    ContractGateway,
    contract_coordinator,
)

LED = gateway_settings.LED_TIMEOUT_PATH
ZONE = module.PATH


def led(value=180, *, writable=True, minimum=0.0, maximum=600.0, step=None, **meta):
    fields = {
        "resource_type": "integerValue",
        "writable": writable,
        "unit": None,
        "minimum": minimum,
        "maximum": maximum,
        "step_size": step,
    }
    fields.update(meta)
    return Resource(
        path=LED, value=value, has_value=True, metadata=ResourceMetadata(**fields)
    )


def zone(value="Europe/Berlin", *, writable=True, options=(), kind="stringValue"):
    return Resource(
        path=ZONE,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type=kind, writable=writable, allowed_values=options
        ),
    )


def numbers(resources):
    return {item.resource_path: item for item in build_number_descriptions(resources)}


FAILURES = [
    # (failure, applied, read-back, error key or None for success)
    (403, False, None, "write_refused"),
    (404, False, None, "write_refused"),
    (429, False, None, "write_rate_limited"),
    (500, False, None, "write_not_confirmed"),
    (500, True, None, None),
    (TIMEOUT, True, None, None),
    (TIMEOUT, False, None, "write_not_confirmed"),
    (None, False, DEVIATING, "write_not_confirmed"),
    (None, False, MISSING, "write_not_confirmed"),
]
FAILURE_IDS = [
    "403",
    "404",
    "429",
    "500",
    "500_applied",
    "timeout_applied",
    "timeout",
    "deviating",
    "read_back_fails",
]


def _plan(gateway, failure, applied, read_back):
    if failure is not None:
        gateway.fail_next_write(failure, applied=applied)
    if read_back is not None:
        gateway.read_back(read_back)


def _sent_once(gateway, failure):
    assert gateway.write_count() == 1
    if failure in (403, 404, 429):
        assert gateway.read_backs == []  # refused: nothing read back


# --- R-35: the LED switch-off time ---------------------------------------------


def test_the_led_time_is_a_disabled_setting_within_the_device_limits():
    item = numbers({LED: led(step=30.0)})[LED]
    assert item.translation_key == "gateway_led_switch_off_time"
    assert item.entity_registry_enabled_default is False
    assert item.entity_category is EntityCategory.CONFIG
    assert (item.native_min_value, item.native_max_value) == (0.0, 600.0)
    assert item.native_step == 30.0
    # No unit is invented where the gateway reports none.
    assert item.native_unit_of_measurement is None
    assert item.device_class is None
    # The reading stays.
    assert any(
        description.resource_path == LED
        for description in build_sensor_descriptions({LED: led()})
    )


def test_the_led_time_shows_a_reported_unit_and_falls_back_to_the_app_range():
    item = numbers({LED: led(unit="s", minimum=None, maximum=None)})[LED]
    assert item.native_unit_of_measurement == "s"
    assert (item.native_min_value, item.native_max_value) == (
        gateway_settings.APP_LED_BOUNDS
    )
    assert item.native_step == 1.0


@pytest.mark.parametrize(
    "resource",
    [
        led(writable=False),
        led(resource_type="stringValue"),
        Resource(path=LED, value="180", has_value=True),
    ],
    ids=["read_only", "text", "no_metadata"],
)
def test_the_led_time_without_a_writable_number_stays_a_reading(resource):
    assert LED not in numbers({LED: resource})
    assert not assess_control(resource).eligible


async def _led_entity(hass, gateway):
    coordinator = contract_coordinator(hass, gateway)
    entity = BoschBuderusNumber(coordinator, numbers(coordinator.resources)[LED])
    entity.hass = hass
    return entity


async def test_the_led_time_is_written_once_as_a_whole_number_and_read_back(hass):
    gateway = ContractGateway(led())
    entity = await _led_entity(hass, gateway)
    assert entity.unique_id.endswith(":gateway:leds:inactivityTimeout:control")
    await entity.async_set_native_value(0.0)
    assert [(item.path, item.value) for item in gateway.sent] == [(LED, 0)]
    assert isinstance(gateway.sent[0].value, int)
    assert gateway.read_back_count(LED) >= 1
    with pytest.raises(ServiceValidationError):
        await entity.async_set_native_value(601.0)  # beyond the limit
    assert gateway.write_count() == 1


@pytest.mark.parametrize(
    ("failure", "applied", "read_back", "key"), FAILURES, ids=FAILURE_IDS
)
async def test_the_led_time_failure_paths(hass, failure, applied, read_back, key):
    gateway = ContractGateway(led())
    entity = await _led_entity(hass, gateway)
    _plan(gateway, failure, applied, read_back)
    if key is None:
        await entity.async_set_native_value(60.0)
    else:
        with pytest.raises(HomeAssistantError) as caught:
            await entity.async_set_native_value(60.0)
        assert caught.value.translation_key == key
    _sent_once(gateway, failure)


# --- R-34: the time zone -------------------------------------------------------


@pytest.fixture(autouse=True)
def zone_names():
    with patch.object(
        time_zone_names, "_ZONE_NAMES", [("Europe/Berlin", "Europe/Vienna", "UTC")]
    ):
        yield


def test_the_time_zone_is_a_disabled_selection_only_where_writable():
    (description,) = module.descriptions({ZONE: zone()})
    assert description.translation_key == "gateway_time_zone"
    assert description.entity_registry_enabled_default is False
    assert description.entity_category is EntityCategory.CONFIG
    for resource in (None, zone(writable=False), zone(kind="floatValue")):
        resources = {} if resource is None else {ZONE: resource}
        assert module.descriptions(resources) == ()


def test_the_options_are_the_listed_values_else_the_zone_names():
    listed = zone(options=("Europe/Berlin", "Europe/Paris", "Europe/Berlin", " x"))
    assert module.offered_options(listed, ("UTC",)) == [
        "Europe/Berlin",
        "Europe/Paris",
    ]
    assert module.offered_options(zone(), ("UTC", "Europe/Berlin")) == [
        "UTC",
        "Europe/Berlin",
    ]


def test_the_zone_names_are_read_from_the_database():
    names = time_zone_names._read_zone_names()
    assert "Europe/Berlin" in names
    assert list(names) == sorted(names)
    with patch.object(
        time_zone_names.zoneinfo, "available_timezones", side_effect=OSError
    ):
        assert time_zone_names._read_zone_names() == ()


async def test_the_zone_names_are_loaded_once_outside_the_loop(hass):
    with patch.object(time_zone_names, "_ZONE_NAMES", []):
        assert time_zone_names.loaded_zone_names() == ()
        with patch.object(
            time_zone_names, "_read_zone_names", return_value=("UTC",)
        ) as reader:
            assert await time_zone_names.async_load_zone_names(hass) == ("UTC",)
            assert await time_zone_names.async_load_zone_names(hass) == ("UTC",)
        assert reader.call_count == 1
        assert time_zone_names.loaded_zone_names() == ("UTC",)


def _select(hass, coordinator):
    (description,) = module.descriptions(coordinator.resources)
    entity = GatewayTimeZoneSelect(coordinator, description)
    entity.hass = hass
    return entity


async def test_choosing_a_zone_writes_it_once_and_resolves_it_again(hass):
    gateway = ContractGateway(zone())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    entity = _select(hass, coordinator)
    assert entity.unique_id == f"{gateway.gateway_id}:gateway:tzInfo:timeZone:control"
    assert entity.available
    assert entity.options == ["Europe/Berlin", "Europe/Vienna", "UTC"]
    assert entity.current_option == "Europe/Berlin"
    await entity.async_select_option("Europe/Vienna")
    assert [(item.path, item.value) for item in gateway.sent] == [
        (ZONE, "Europe/Vienna")
    ]
    assert gateway.read_back_count(ZONE) >= 1
    assert coordinator.resources[ZONE].value == "Europe/Vienna"
    assert "Europe/Vienna" in coordinator.holiday_timezones
    assert coordinator.holiday_timezones["Europe/Vienna"] is not None
    # The zone already shown sends nothing.
    await entity.async_select_option("Europe/Vienna")
    assert gateway.write_count() == 1


async def test_the_selection_loads_the_zone_names_when_added(hass):
    gateway = ContractGateway(zone())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    entity = _select(hass, coordinator)
    entity.entity_id = "select.synthetic_time_zone"
    with (
        patch.object(time_zone_names, "_ZONE_NAMES", []),
        patch.object(time_zone_names, "_read_zone_names", return_value=("UTC",)),
        patch.object(entity, "async_write_ha_state") as written,
    ):
        await entity.async_added_to_hass()
        assert entity.options == ["UTC"]
        written.assert_called_once()
    assert entity.device_info is not None


async def test_an_option_not_offered_sends_nothing(hass):
    gateway = ContractGateway(zone(options=("Europe/Berlin", "Europe/Vienna")))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    entity = _select(hass, coordinator)
    with pytest.raises(ServiceValidationError):
        await entity.async_select_option("UTC")
    assert gateway.sent == []


async def test_a_zone_outside_the_options_is_shown_as_unknown(hass):
    gateway = ContractGateway(zone("Mars/Base"))
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    entity = _select(hass, coordinator)
    assert entity.current_option is None
    coordinator.resources[ZONE] = zone(4)  # type: ignore[arg-type]
    coordinator.data[ZONE] = replace(coordinator.data[ZONE], resource=zone(4))
    assert entity.current_option is None


async def test_a_read_only_zone_is_unavailable_and_sends_nothing(hass):
    gateway = ContractGateway(zone())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    entity = _select(hass, coordinator)
    read_only = zone(writable=False)
    coordinator.resources[ZONE] = read_only
    coordinator.data[ZONE] = replace(coordinator.data[ZONE], resource=read_only)
    assert not entity.available
    with pytest.raises(ServiceValidationError):
        await entity.async_select_option("Europe/Vienna")
    assert gateway.sent == []
    del coordinator.data[ZONE]
    assert entity.options == []
    assert entity.current_option is None


@pytest.mark.parametrize(
    ("failure", "applied", "read_back", "key"), FAILURES, ids=FAILURE_IDS
)
async def test_the_time_zone_failure_paths(hass, failure, applied, read_back, key):
    gateway = ContractGateway(zone())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    entity = _select(hass, coordinator)
    _plan(gateway, failure, applied, read_back)
    if key is None:
        await entity.async_select_option("Europe/Vienna")
        assert "Europe/Vienna" in coordinator.holiday_timezones
    else:
        with pytest.raises(HomeAssistantError) as caught:
            await entity.async_select_option("Europe/Vienna")
        assert caught.value.translation_key == key
        assert "Europe/Vienna" not in coordinator.holiday_timezones
    _sent_once(gateway, failure)
