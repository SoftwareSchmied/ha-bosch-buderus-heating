"""P18.2: synthetic water softeners of the additional cloud, read only."""

import json
import math
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from custom_components.bosch_buderus_heating.bacon import softener
from custom_components.bosch_buderus_heating.bacon.models import Device
from custom_components.bosch_buderus_heating.bacon.softener_entities import (
    BaconSoftenerBinarySensor,
    BaconSoftenerSensor,
    track_entities,
)
from tests.test_bacon_session import emit, environment

FIXTURES = Path(__file__).parent / "fixtures/contracts/bacon-softener"


def configured(name="aq_4000i", serial="serial-A", account=None):
    account = account or environment()
    data = json.loads((FIXTURES / (name + ".json")).read_text())
    for suffix, key in (
        ("topics/info", "info"),
        ("topics/meta", "metadata"),
        ("topics/sensor", "sensor"),
        ("shadows/state/get/accepted", "shadow"),
    ):
        emit(account, suffix, data[key], serial)
    return account, BaconSoftenerSensor(account, serial, "salt_level"), data


def sample(account, data, **values):
    """A newer measurement with changed fields."""
    item = {**data["sensor"]["items"][0], **values}
    item["timestamp"] = data["sensor"]["items"][0]["timestamp"] = item["timestamp"] + 1
    emit(account, "topics/sensor", {"items": [item]})


def report(account, data, **values):
    data["shadow"]["version"] += 1
    data["shadow"]["state"]["reported"].update(values)
    emit(account, "shadows/state/get/accepted", data["shadow"])


def declare(account, data, section, field, meta):
    if section == "sensor":
        data["metadata"]["topics"]["sensor"][field] = meta
    else:
        data["metadata"]["shadows"]["state"][field] = meta
    emit(account, "topics/meta", data["metadata"])


def readings(device):
    return {key: softener.reading(device, key) for key in softener.SENSORS}


@pytest.mark.parametrize(
    "prefix", [p for prefixes in softener.FAMILIES.values() for p in prefixes]
)
def test_every_type_prefix_is_a_water_softener(prefix):
    assert len(softener.FAMILIES["water_softener"]) == 14
    assert softener.family(Device("test", model=prefix + " model")) == "water_softener"


@pytest.mark.parametrize(
    "model", [None, "", "Aqua", "Aqua 4000", "My Aqua 4000 S", "aq_4000i", "Logawater"]
)
def test_other_titles_are_no_water_softener(model):
    assert softener.family(Device("test", model=model)) is None


def test_litre_profile_readings():
    account, entity, _data = configured()
    device = account.devices["serial-A"]
    assert readings(device) == {
        "salt_level": (60, "%"),
        "available_water": (1250, "L"),
        "water_flow": (3.5, "L/min"),
        "total_water_consumption": (182340, "L"),
        "days_until_regeneration": (4, "d"),
        "regeneration_phase": ("normal", None),
        "regeneration_progress": (0, "%"),
        # 0 is no end time.
        "regeneration_end": None,
        "salt_alarm_level": (20, "%"),
        "regeneration_time_of_day": (120, "min"),
        "single_regeneration_days": (0, "d"),
        "regeneration_enabled": ("true", None),
    }
    assert softener.flag(device, "holiday") is False
    assert softener.low_salt(device) is False
    assert entity.available and entity.native_value == 60
    assert entity.unique_id.endswith(":softener_salt_level")


def test_cubic_metre_profile_readings():
    account, _entity, _data = configured("we_800i")
    device = account.devices["serial-A"]
    values = readings(device)
    assert values["available_water"] == (0.4, "m³")
    assert values["water_flow"] == (0, "L/min")
    assert values["total_water_consumption"] == (96.5, "m³")
    assert values["days_until_regeneration"] == (0, "d")
    # Phase codes are matched in any case and shown in lower case.
    assert values["regeneration_phase"] == ("brine_draw", None)
    assert softener.phase_options(device) == list(softener.PHASES)
    assert values["regeneration_end"] == (datetime(2027, 1, 1, tzinfo=UTC), None)
    assert values["regeneration_enabled"] == ("false", None)
    # Not declared by this device.
    assert values["regeneration_time_of_day"] is None
    assert values["single_regeneration_days"] is None
    assert softener.flag(device, "holiday") is True
    # 15 % at a threshold of 15 %: low.
    assert softener.low_salt(device) is True


@pytest.mark.parametrize("value", [101, -1, "50", True, [50], {"v": 50}])
def test_invalid_salt_levels_stay_unknown(value):
    account, entity, data = configured()
    sample(account, data, saltLevel=value)
    device = account.devices["serial-A"]
    assert softener.reading(device, "salt_level") is None
    assert entity.available and entity.native_value is None
    assert softener.low_salt(device) is None


def test_non_finite_values_stay_unknown():
    account, _entity, _data = configured()
    device = account.devices["serial-A"]
    for value in (math.nan, math.inf, -math.inf):
        device.sensor["saltLevel"] = value
        device.sensor["waterFlow"] = value
        assert softener.reading(device, "salt_level") is None
        assert softener.reading(device, "water_flow") is None


@pytest.mark.parametrize(
    ("key", "field", "unit"),
    [
        ("salt_level", "saltLevel", "kg"),
        ("regeneration_progress", "regenerationProgress", "s"),
    ],
)
def test_a_percentage_with_another_unit_stays_unknown(key, field, unit):
    account, _entity, data = configured()
    declare(account, data, "sensor", field, {"unit": unit, "min": 0, "max": 100})
    assert softener.reading(account.devices["serial-A"], key) is None


def test_unknown_units_are_shown_as_sent_without_a_device_class():
    account, _entity, data = configured()
    declare(account, data, "sensor", "availableWater", {"unit": "gal", "min": 0})
    declare(account, data, "sensor", "waterFlow", {})
    device = account.devices["serial-A"]
    water = BaconSoftenerSensor(account, "serial-A", "available_water")
    flow = BaconSoftenerSensor(account, "serial-A", "water_flow")
    assert softener.reading(device, "available_water") == (1250, "gal")
    assert water.native_unit_of_measurement == "gal" and water.device_class is None
    # No unit: a plain number, nothing guessed.
    assert softener.reading(device, "water_flow") == (3.5, None)
    assert flow.native_unit_of_measurement is None and flow.device_class is None


def test_values_outside_the_declared_limits_stay_unknown():
    account, _entity, data = configured()
    sample(account, data, availableWater=5001, daysUntilRegeneration=31)
    device = account.devices["serial-A"]
    assert softener.reading(device, "available_water") is None
    assert softener.reading(device, "days_until_regeneration") is None
    sample(account, data, availableWater=-1, daysUntilRegeneration=30)
    assert softener.reading(device, "available_water") is None
    assert softener.reading(device, "days_until_regeneration") == (30, "d")
    declare(account, data, "sensor", "waterFlow", {"unit": "L/min", "max": "100"})
    assert softener.reading(device, "water_flow") is None


@pytest.mark.parametrize("stamp", [0, 1_798_761_600_000, -5, 12, "1798761600", True])
def test_implausible_end_times_stay_unknown(stamp):
    account, _entity, data = configured()
    sample(account, data, regenerationEndTimestamp=stamp)
    assert softener.reading(account.devices["serial-A"], "regeneration_end") is None


def test_end_time_in_seconds():
    account, _entity, data = configured()
    sample(account, data, regenerationEndTimestamp=1_798_761_600.5)
    assert softener.reading(account.devices["serial-A"], "regeneration_end") == (
        datetime(2027, 1, 1, 0, 0, 0, 500000, tzinfo=UTC),
        None,
    )


def test_unknown_phase_is_unknown_and_counted():
    account, _entity, data = configured()
    sample(account, data, regenerationPhase="descaling")
    device = account.devices["serial-A"]
    assert softener.reading(device, "regeneration_phase") is None
    phases = account.diagnostics()["water_softeners"]["water_softener"]
    assert phases["unknown_phase"] == 1
    sample(account, data, regenerationPhase="Rinse")
    assert softener.reading(device, "regeneration_phase") == ("rinse", None)
    assert (
        account.diagnostics()["water_softeners"]["water_softener"]["unknown_phase"] == 0
    )
    # A known code the device does not declare is no option.
    declare(account, data, "sensor", "regenerationPhase", {"enum": ["normal", 5]})
    assert softener.phase_options(device) == ["normal"]
    assert softener.reading(device, "regeneration_phase") is None
    sensor = BaconSoftenerSensor(account, "serial-A", "regeneration_phase")
    assert sensor.options == ["normal"] and sensor.device_class == "enum"


def test_low_salt_compares_whole_percent_and_assumes_20_without_a_threshold():
    account, _entity, data = configured()
    device = account.devices["serial-A"]
    sample(account, data, saltLevel=20.9)
    assert softener.low_salt(device) is True
    sample(account, data, saltLevel=21)
    assert softener.low_salt(device) is False
    # A reported threshold wins.
    report(account, data, lowSaltAlarmLevel=30)
    assert softener.low_salt(device) is True
    # An invalid or missing threshold: 20 % is assumed.
    report(account, data, lowSaltAlarmLevel="30")
    assert softener.reading(device, "salt_alarm_level") is None
    assert softener.low_salt(device) is False
    sample(account, data, saltLevel=20)
    assert softener.low_salt(device) is True
    report(account, data, lowSaltAlarmLevel=None)
    assert softener.low_salt(device) is True
    sample(account, data, saltLevel=21)
    assert softener.low_salt(device) is False
    # Without a declared threshold as well.
    del data["metadata"]["shadows"]["state"]["lowSaltAlarmLevel"]
    report(account, data, lowSaltAlarmLevel=30)
    emit(account, "topics/meta", data["metadata"])
    assert softener.reading(device, "salt_alarm_level") is None
    assert softener.low_salt(device) is False
    sample(account, data, saltLevel=19.9)
    assert softener.low_salt(device) is True
    sensor = BaconSoftenerBinarySensor(account, "serial-A", "low_salt")
    assert sensor.available and sensor.is_on is True
    assert sensor.device_class == "problem"
    # Without a valid salt level there is no result.
    sample(account, data, saltLevel=101)
    assert softener.low_salt(device) is None
    assert sensor.is_on is None


@pytest.mark.parametrize("value", [1, "true", None])
def test_holiday_is_only_a_real_flag(value):
    account, _entity, data = configured()
    report(account, data, holidayEnabled=value)
    assert softener.flag(account.devices["serial-A"], "holiday") is None


@pytest.mark.parametrize(("value", "shown"), [(True, "true"), (0, "0"), ("on", None)])
def test_the_raw_regeneration_value_is_shown_as_it_is(value, shown):
    account, _entity, data = configured()
    report(account, data, regenerationEnabled=value)
    result = softener.reading(account.devices["serial-A"], "regeneration_enabled")
    assert (result[0] if result else None) == shown


def test_entities_follow_the_declarations_without_a_restart():
    account, _entity, data = configured("we_800i")
    added = []
    entry = SimpleNamespace(async_on_unload=Mock())
    track_entities(entry, account, added.extend, "sensor")
    track_entities(entry, account, added.extend, "binary_sensor")
    keys = sorted(entity.key for entity in added)
    assert "regeneration_time_of_day" not in keys
    assert "single_regeneration_days" not in keys
    assert {"low_salt", "holiday", "salt_level"} <= set(keys)
    declare(
        account, data, "state", "regenerationTimeOfDay", {"unit": "min", "max": 1439}
    )
    assert [e.key for e in added if e.key == "regeneration_time_of_day"] == [
        "regeneration_time_of_day"
    ]
    # Each entity only once.
    emit(account, "topics/meta", data["metadata"])
    assert len([e for e in added if e.key == "regeneration_time_of_day"]) == 1


def test_no_entity_for_an_undeclared_field_or_another_family():
    account, _entity, data = configured()
    for section in ("sensor", "state"):
        part = (
            data["metadata"]["topics"]["sensor"]
            if section == "sensor"
            else data["metadata"]["shadows"]["state"]
        )
        part.clear()
    emit(account, "topics/meta", data["metadata"])
    added = []
    entry = SimpleNamespace(async_on_unload=Mock())
    track_entities(entry, account, added.extend, "sensor")
    track_entities(entry, account, added.extend, "binary_sensor")
    assert added == []
    other = environment()
    emit(
        other,
        "topics/info",
        {"online": True, "timestamp": 2, "appliance": {"type": "cl_7000i"}},
    )
    track_entities(entry, other, added.extend, "sensor")
    assert added == []


def test_a_new_model_drops_the_values_and_offline_is_unavailable():
    account, entity, data = configured()
    holiday = BaconSoftenerBinarySensor(account, "serial-A", "holiday")
    assert entity.available and holiday.available
    emit(
        account,
        "topics/info",
        {"online": False, "timestamp": 3, "appliance": data["info"]["appliance"]},
    )
    assert not entity.available and entity.native_value is None
    assert not holiday.available and holiday.is_on is None
    emit(
        account,
        "topics/info",
        {"online": True, "timestamp": 4, "appliance": {"type": "cl_7000i"}},
    )
    device = account.devices["serial-A"]
    assert softener.family(device) is None
    assert all(value is None for value in readings(device).values())
    assert not entity.available


def test_negative_amounts_without_a_declared_minimum_stay_unknown():
    account, _entity, data = configured("we_800i")
    sample(account, data, totalWaterConsumption=-5)
    device = account.devices["serial-A"]
    assert softener.reading(device, "total_water_consumption") is None


def test_another_family_with_the_same_fields_gets_no_reading():
    account, _entity, data = configured()
    emit(
        account,
        "topics/info",
        {"online": True, "timestamp": 3, "appliance": {"type": "cl_7000i"}},
    )
    # The same declarations and values arrive for the new model.
    emit(account, "topics/meta", data["metadata"])
    sample(account, data)
    report(account, data)
    device = account.devices["serial-A"]
    assert device.sensor.get("saltLevel") == 60
    assert all(value is None for value in readings(device).values())
    assert softener.flag(device, "holiday") is None


def test_diagnostics_count_without_values_or_names():
    account, _entity, _data = configured()
    configured("we_800i", "serial-B", account)
    report = account.diagnostics()["water_softeners"]
    assert report == {
        "water_softener": {
            "identified": 2,
            "metadata_current": 2,
            "sensor_current": 2,
            "unknown_phase": 0,
        }
    }
    text = json.dumps(account.diagnostics())
    assert "private synthetic title" not in text and "182340" not in text


def test_reading_never_publishes():
    account, _entity, _data = configured()
    before = account._mqtt.publish.await_count
    added = []
    entry = SimpleNamespace(async_on_unload=Mock())
    track_entities(entry, account, added.extend, "sensor")
    track_entities(entry, account, added.extend, "binary_sensor")
    for entity in added:
        _ = entity.available, getattr(entity, "native_value", None)
        _ = getattr(entity, "is_on", None)
    assert account._mqtt.publish.await_count == before
