"""L-32: further reported fields of the Bacon water heaters, read only."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating.bacon import dhw_state
from custom_components.bosch_buderus_heating.bacon.dhw_state import (
    BaconDhwStateFlag,
    BaconDhwStateSensor,
    track_state,
)
from custom_components.bosch_buderus_heating.bacon.platforms import track_more
from tests.test_bacon_dhw import configured
from tests.test_bacon_session import emit

DECLARED = {
    "vacationOnTimestamp": {"ro": True},
    "vacationOffTimestamp": {"ro": True},
    "boostFunction": {"ro": True},
    "manualThermalDisinfectionEnabled": {"ro": True},
    "thermalDisinfectionTemp": {"ro": True},
}


def declare(account, data, fields=None):
    data["metadata"]["shadows"]["state"].update(fields or DECLARED)
    emit(account, "topics/meta", data["metadata"])


def report(account, data, **values):
    data["shadow"]["version"] += 1
    data["shadow"]["state"]["reported"].update(values)
    emit(account, "shadows/state/get/accepted", data["shadow"])


def scope():
    return SimpleNamespace(async_on_unload=lambda item: None)


@pytest.mark.parametrize("name", ["midea", "rwh"])
def test_no_entity_until_the_unit_declares_the_field(name):
    account, _heater, data = configured(name)
    sensors, flags = [], []
    track_state(scope(), account, sensors.extend, "sensor")
    track_state(scope(), account, flags.extend, "binary_sensor")
    assert sensors == flags == []
    declare(account, data)
    assert [e.key for e in sensors] == [
        "vacation_start",
        "vacation_end",
        "disinfection_temperature",
    ]
    assert [e.key for e in flags] == ["boost", "manual_disinfection"]
    # Declared again: nothing is added twice.
    declare(account, data)
    assert len(sensors) == 3 and len(flags) == 2
    unique = {e.unique_id.rsplit(":", 1)[1] for e in sensors + flags}
    assert unique == {
        "dhw_vacation_start",
        "dhw_vacation_end",
        "dhw_disinfection_temperature",
        "dhw_boost",
        "dhw_manual_disinfection",
    }


def test_another_family_gets_no_entity():
    from tests.test_bacon_softener import configured as softener

    account, _salt, data = softener()
    data["metadata"]["shadows"]["state"].update(DECLARED)
    emit(account, "topics/meta", data["metadata"])
    added = []
    track_state(scope(), account, added.extend, "sensor")
    assert added == []


def test_readings_and_defaults():
    account, _heater, data = configured()
    declare(account, data)
    start = BaconDhwStateSensor(account, "serial-A", "vacation_start")
    end = BaconDhwStateSensor(account, "serial-A", "vacation_end")
    boost = BaconDhwStateFlag(account, "serial-A", "boost")
    manual = BaconDhwStateFlag(account, "serial-A", "manual_disinfection")
    temperature = BaconDhwStateSensor(account, "serial-A", "disinfection_temperature")
    # 0 is no holiday.
    assert start.available and start.native_value is None and end.native_value is None
    assert start.device_class == "timestamp"
    assert boost.is_on is None  # not reported
    assert boost.device_class == "running" and boost.entity_registry_enabled_default
    assert manual.is_on is False and not manual.entity_registry_enabled_default
    assert manual.entity_category == "diagnostic"
    assert temperature.native_value == 70
    assert temperature.native_unit_of_measurement == "°C"
    assert not temperature.entity_registry_enabled_default
    report(
        account,
        data,
        vacationOnTimestamp=1_800_000_000,
        vacationOffTimestamp=1_800_086_400.0,
        boostFunction="On",
    )
    assert start.native_value == datetime.fromtimestamp(1_800_000_000, UTC)
    assert end.native_value == datetime.fromtimestamp(1_800_086_400, UTC)
    assert boost.is_on is True


@pytest.mark.parametrize(
    "value", [1_800_000_000_000, -1, 900_000_000, 4_200_000_000, "1800000000", True]
)
def test_implausible_holiday_times_are_none(value):
    account, _heater, data = configured()
    declare(account, data)
    report(account, data, vacationOnTimestamp=value)
    sensor = BaconDhwStateSensor(account, "serial-A", "vacation_start")
    assert sensor.native_value is None


@pytest.mark.parametrize(
    "value,expected",
    [
        (True, True),
        (False, False),
        (1, True),
        (0, False),
        ("true", True),
        (" OFF ", False),
        (2, None),
        (1.0, None),
        ("running", None),
        (None, None),
    ],
)
def test_flags(value, expected):
    account, _heater, data = configured()
    declare(account, data)
    report(account, data, boostFunction=value, manualThermalDisinfectionEnabled=value)
    assert dhw_state.flag(account.devices["serial-A"], "boostFunction") is expected
    assert BaconDhwStateFlag(account, "serial-A", "manual_disinfection").is_on is (
        expected
    )


@pytest.mark.parametrize(
    "meta,value,expected",
    [
        ({"ro": True}, 70, 70),
        ({"ro": True, "unit": ""}, 65.5, 65.5),
        ({"ro": True, "unit": "°C"}, 70, 70),
        ({"ro": True, "unit": "C", "min": 60, "max": 75}, 70, 70),
        ({"ro": True, "unit": "C", "min": 60, "max": 75}, 80, None),
        ({"ro": True, "unit": "F"}, 158, None),
        ({"ro": True}, 120, None),
        ({"ro": True}, -5, None),
        ({"ro": True}, "70", None),
        ({"ro": True}, None, None),
    ],
)
def test_disinfection_temperature(meta, value, expected):
    account, _heater, data = configured()
    declare(account, data, {"thermalDisinfectionTemp": meta})
    report(account, data, thermalDisinfectionTemp=value)
    sensor = BaconDhwStateSensor(account, "serial-A", "disinfection_temperature")
    assert sensor.native_value == expected


def test_an_undeclared_temperature_has_no_value():
    account, _heater, _data = configured()
    device = account.devices["serial-A"]
    assert dhw_state.temperature(device, "thermalDisinfectionTemp") is None


def test_offline_and_stale_metadata_are_unavailable():
    account, _heater, data = configured()
    declare(account, data)
    boost = BaconDhwStateFlag(account, "serial-A", "manual_disinfection")
    temperature = BaconDhwStateSensor(account, "serial-A", "disinfection_temperature")
    assert boost.available and temperature.available
    emit(account, "topics/info", {"timestamp": 9, "online": False})
    assert not boost.available and boost.is_on is None
    assert temperature.native_value is None


def test_the_entities_reach_their_platforms():
    account, _heater, data = configured()
    declare(account, data)
    entry = SimpleNamespace(async_on_unload=lambda item: None)
    found = {}
    for platform in ("sensor", "binary_sensor"):
        found[platform] = []
        track_more(entry, account, found[platform].extend, platform)
    assert {e.unique_id.rsplit(":", 1)[1] for e in found["sensor"]} >= {
        "dhw_vacation_start",
        "dhw_disinfection_temperature",
    }
    assert {e.unique_id.rsplit(":", 1)[1] for e in found["binary_sensor"]} >= {
        "dhw_boost",
        "dhw_manual_disinfection",
    }


def test_reading_never_publishes():
    account, _heater, data = configured()
    declare(account, data)
    for key in dhw_state.SENSORS:
        _ = BaconDhwStateSensor(account, "serial-A", key).native_value
    for key in dhw_state.FLAGS:
        _ = BaconDhwStateFlag(account, "serial-A", key).is_on
    account._mqtt.publish.assert_not_called()
