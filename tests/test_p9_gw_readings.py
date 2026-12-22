"""Gateway readings of package P9 gateway: never read, energy unit names,
general messages, network and setup readings (N-23, S-49, R-33, R-39, L-46).

Every value is synthetic.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.const import EntityCategory

from custom_components.bosch_buderus_heating import gateway_admin
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.discovery_inventory import (
    stored_resource,
)
from custom_components.bosch_buderus_heating.faults import (
    GENERAL_MESSAGE_CLASS,
    FaultFamily,
    FaultSeverity,
    FaultTracker,
    _serialize_fault,
    _source_key,
    fault_store_key,
    fault_summary,
    parse_fault_resource,
)
from custom_components.bosch_buderus_heating.i18n import localize
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    PollGroup,
    is_never_read,
    is_opt_in_diagnostic_resource,
    is_private_resource,
    poll_group,
    resource_name,
    supports_entity,
)
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    build_sensor_descriptions,
)
from custom_components.bosch_buderus_heating.startup_data import (
    safe_technical_value,
)
from custom_components.bosch_buderus_heating.unit_contracts import (
    ENERGY_UNITS,
    canonical_unit,
    energy_kwh_scale,
)
from custom_components.bosch_buderus_heating.writes import assess_control
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.write_contract import ContractGateway, contract_coordinator

NOW = datetime(2030, 1, 1, 12, 0, tzinfo=UTC)
LANGUAGES = (
    "bg", "cs", "da", "el", "es", "fi", "fr", "ga", "hr", "it", "nb", "nl",
    "pl", "pt", "sk", "sl", "sv",
)  # fmt: skip


def _value(path, value, *, kind="stringValue", unit=None, writable=False):
    return Resource(
        path=path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type=kind, unit=unit, writable=writable),
    )


def _sensor(hass, resource):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("gateway-one", device_type="K40"), entry
    )
    coordinator.resources = {resource.path: resource}
    coordinator.update_interval = None
    coordinator.data = {resource.path: ResourceSnapshot(resource, True, NOW)}
    coordinator.last_update_success = True
    (description,) = build_sensor_descriptions(coordinator.resources)
    return BoschBuderusSensor(coordinator, description)


# --- N-23: the test resource is never read ---------------------------------


@pytest.mark.parametrize(
    ("path", "never"),
    [
        ("/gateway/test", True),
        ("/gateway/test/", True),
        ("/gateway/test/anything", True),
        ("/gateway/testing", False),
        ("/gateway/tosAccepted", False),
    ],
)
def test_the_test_resource_is_never_read(path, never):
    assert is_never_read(path) is never


# --- S-49: energy units written out ------------------------------------------


@pytest.mark.parametrize(
    ("unit", "canonical", "scale"),
    [
        ("KilowattHour", "kWh", 1.0),
        ("kilowatthour", "kWh", 1.0),
        (" KilowattHour ", "kWh", 1.0),
        ("WattHour", "Wh", 0.001),
        ("watthour", "Wh", 0.001),
    ],
)
def test_energy_unit_names_written_out_are_known(unit, canonical, scale):
    assert ENERGY_UNITS[unit][0] == canonical
    assert canonical_unit(unit) == canonical
    assert energy_kwh_scale(unit) == pytest.approx(scale)


@pytest.mark.parametrize(
    "unit", ["MegawattHour", "Kilowatt", "KilowattHours", "Joule", "kWh/day"]
)
def test_other_unknown_energy_units_stay_rejected(unit):
    assert unit not in ENERGY_UNITS
    assert energy_kwh_scale(unit) is None


def test_a_counter_in_kilowatt_hours_written_out_is_shown_like_kwh():
    path = "/heatSources/hs1/energyConsumption"

    def described(unit):
        resource = _value(path, 12.5, kind="floatValue", unit=unit)
        (item,) = build_sensor_descriptions({path: resource})
        return (
            item.native_unit_of_measurement,
            item.device_class,
            item.state_class,
        )

    assert described("KilowattHour") == described("kWh")
    assert described("KilowattHour")[0] == "kWh"
    assert described("KilowattHour")[1] is SensorDeviceClass.ENERGY
    assert described("WattHour") == described("Wh")


# --- R-33: a general message is a warning -----------------------------------


def _notifications(*values):
    return Resource(path="/notifications", values=values, has_values=True)


@pytest.mark.parametrize("fc", ["21", 21, "21.0", "30", 250, "GENERIC_ERROR"])
@pytest.mark.parametrize(
    "family",
    [None, FaultFamily.ICOM, FaultFamily.WATER_HEATER, FaultFamily.AIR_CONDITIONER],
)
def test_a_general_message_is_a_warning_and_no_fault(fc, family):
    (fault,) = parse_fault_resource(
        _notifications({"ccd": "A11", "fc": fc}), observed_at=NOW, family=family
    ).faults
    assert fault.pointt_class == GENERAL_MESSAGE_CLASS
    assert fault.severity is FaultSeverity.WARNING
    assert not fault.class_unknown


@pytest.mark.parametrize(
    ("fc", "severity"),
    [
        ("12", FaultSeverity.FAULT),
        ("16", FaultSeverity.WARNING),
        ("20", FaultSeverity.MAINTENANCE),
    ],
)
def test_the_classes_below_a_general_message_stay(fc, severity):
    (fault,) = parse_fault_resource(
        _notifications({"ccd": "A11", "fc": fc}), observed_at=NOW
    ).faults
    assert fault.severity is severity


@pytest.mark.parametrize("fc", ["19", "20"])
def test_an_air_conditioner_wifi_fault_stays_a_fault(fc):
    (fault,) = parse_fault_resource(
        _notifications({"ccd": "1", "fc": fc}),
        observed_at=NOW,
        family=FaultFamily.AIR_CONDITIONER,
    ).faults
    assert fault.severity is FaultSeverity.FAULT
    assert fault.pointt_class == GENERAL_MESSAGE_CLASS


def test_a_general_message_is_named_as_one():
    with_code, without_code = parse_fault_resource(
        _notifications({"ccd": "Q9", "fc": "25"}, {"fc": "GENERIC_ERROR"}),
        observed_at=NOW,
    ).faults
    assert fault_summary(with_code, "de") == "Allgemeine Meldung (Code Q9)"
    assert fault_summary(with_code, "en") == "General message (code Q9)"
    assert fault_summary(without_code, "de") == "Allgemeine Meldung"
    assert fault_summary(without_code, None) == "General message"
    # Another warning keeps its own words.
    (warning,) = parse_fault_resource(
        _notifications({"ccd": "Q9", "fc": "WARNING"}), observed_at=NOW
    ).faults
    assert fault_summary(warning, "en") == "Warning (code Q9)"


async def test_a_general_message_stored_as_a_fault_becomes_a_warning_quietly(
    hass, hass_storage
):
    item = {"ccd": "4711", "fc": "25"}
    (parsed,) = parse_fault_resource(_notifications(item), observed_at=NOW).faults
    stored = _serialize_fault(replace(parsed, severity=FaultSeverity.FAULT))
    key = fault_store_key("entry", "gateway")
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {
            "active": [stored],
            "required_source_keys": [_source_key("/notifications")],
            "unverified_faults": [],
        },
    }
    tracker = FaultTracker(hass, "entry", "gateway")
    await tracker.async_load()
    (restored,) = tracker.active_faults
    observed: list = []
    tracker.async_add_event_observer(observed.append)
    events = tracker.process_resources(
        {"/notifications": _notifications(item)}, observed_at=NOW
    )
    assert events == () and observed == []
    (fault,) = tracker.active
    assert fault.fingerprint == restored.fingerprint
    assert fault.severity is FaultSeverity.WARNING
    assert not tracker.active_faults  # System fault is off


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_general_message_is_translated(language):
    for english in ("General message (code {code})", "General message"):
        text = localize(language, "x", english)
        assert text not in ("x", english)
    assert "{code}" in localize(language, "x", "General message (code {code})")


# --- R-39: network and terms readings -----------------------------------------

READINGS = {
    "/gateway/wifi/rssi": _value(
        "/gateway/wifi/rssi", -61.0, kind="floatValue", unit="dB"
    ),
    "/gateway/wifi/ip/ipv4": _value("/gateway/wifi/ip/ipv4", "192.0.2.10"),
    "/gateway/wifi/ip/ipv6": _value("/gateway/wifi/ip/ipv6", "2001:db8::10"),
    "/gateway/wifi/mac": _value("/gateway/wifi/mac", "02:00:00:00:00:01"),
    "/gateway/tosAccepted": _value("/gateway/tosAccepted", "true", writable=True),
    "/system/dateTime": _value(
        "/system/dateTime", "2030-01-01T12:00:00", writable=True
    ),
}


@pytest.mark.parametrize("path", sorted(READINGS))
def test_network_and_terms_readings_are_private_disabled_diagnostics(path):
    resource = READINGS[path]
    assert is_opt_in_diagnostic_resource(path)
    assert is_private_resource(path)
    assert not supports_entity(resource)
    # The signal and the system time change all the time: read every 15
    # minutes; the addresses and the terms only at the start.
    assert poll_group(resource) is (
        PollGroup.SLOW
        if path in ("/gateway/wifi/rssi", "/system/dateTime")
        else PollGroup.STATIC
    )
    (item,) = build_sensor_descriptions({path: resource})
    assert item.entity_registry_enabled_default is False
    assert item.entity_category is EntityCategory.DIAGNOSTIC
    # Never a control, also where the gateway reports it writable.
    assert assess_control(resource).policy is None
    # The value is kept out of the stored inventory and the diagnostics.
    assert not stored_resource(resource).has_value
    assert stored_resource(resource).value is None
    assert safe_technical_value(resource) is None
    assert resource_name(path, language="en") == gateway_admin_name(path)


@pytest.mark.parametrize("writable", [False, True])
def test_the_signal_and_the_system_time_are_read_with_the_slow_readings(writable):
    for path in ("/gateway/wifi/rssi", "/system/dateTime"):
        resource = replace(
            READINGS[path],
            metadata=replace(READINGS[path].metadata, writable=writable),
        )
        assert poll_group(resource) is PollGroup.SLOW, path
        assert poll_group(resource, icom=True) is PollGroup.SLOW, path
    for path in ("/gateway/wifi/ip/ipv4", "/gateway/wifi/mac"):
        assert poll_group(READINGS[path]) is PollGroup.STATIC, path


async def test_the_signal_and_the_system_time_follow_real_cycles(hass, freezer):
    signal, clock, mac = "/gateway/wifi/rssi", "/system/dateTime", "/gateway/wifi/mac"
    gateway = ContractGateway(READINGS[signal], READINGS[clock], READINGS[mac])
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    coordinator._rebuild_poll_groups()
    gateway.state[signal] = replace(READINGS[signal], value=-70.0)
    gateway.state[clock] = replace(READINGS[clock], value="2030-01-01T12:20:00")
    for _ in range(20):
        freezer.tick(timedelta(minutes=1))
        await coordinator.async_refresh()
    assert coordinator.data[signal].resource.value == -70.0
    assert coordinator.data[clock].resource.value == "2030-01-01T12:20:00"
    # About every 15 minutes; the address is not read again.
    for _ in range(40):
        freezer.tick(timedelta(minutes=1))
        await coordinator.async_refresh()
    assert 3 <= gateway.reads.count(signal) <= 5
    assert gateway.reads.count(clock) == gateway.reads.count(signal)
    assert gateway.reads.count(mac) == 0
    await coordinator.async_shutdown()


def gateway_admin_name(path):
    return {
        "/gateway/wifi/rssi": "Wi-Fi signal strength",
        "/gateway/wifi/ip/ipv4": "Wi-Fi IPv4 address",
        "/gateway/wifi/ip/ipv6": "Wi-Fi IPv6 address",
        "/gateway/wifi/mac": "Wi-Fi MAC address",
        "/gateway/tosAccepted": "Terms of use accepted",
        "/system/dateTime": "System time",
    }[path]


@pytest.mark.parametrize("language", LANGUAGES)
def test_the_new_reading_names_are_translated(language):
    for path in (*READINGS, gateway_admin.WIZARD_STEPS_PATH):
        english = resource_name(path, language="en")
        assert localize(language, "x", english) not in ("x", english), path


def test_the_wifi_signal_is_a_signal_strength_in_its_unit(hass):
    sensor = _sensor(hass, READINGS["/gateway/wifi/rssi"])
    description = sensor.entity_description
    assert description.device_class is SensorDeviceClass.SIGNAL_STRENGTH
    assert description.state_class is SensorStateClass.MEASUREMENT
    assert description.native_unit_of_measurement == "dB"
    assert sensor.native_value == -61.0
    # Without a known unit no unit is invented.
    other = _value("/gateway/wifi/rssi", 40.0, kind="floatValue", unit="%")
    (item,) = build_sensor_descriptions({other.path: other})
    assert item.device_class is not SensorDeviceClass.SIGNAL_STRENGTH


def test_the_network_list_and_private_values_stay_excluded():
    for path, kind in (
        ("/gateway/wifi/ssid", "stringValue"),
        ("/gateway/wifi/apList", "stringValue"),
        ("/gateway/sgtin", "stringValue"),
        ("/gateway/license", "licenseInformation"),
    ):
        resource = _value(path, "secret", kind=kind)
        assert not any(
            item.resource_path == path
            for item in build_sensor_descriptions({path: resource})
        ), path


# --- L-46: the completed setup steps -----------------------------------------

WIZARD = gateway_admin.WIZARD_STEPS_PATH


def _steps(values, *, writable=True):
    return Resource(
        path=WIZARD,
        values=tuple(values),
        value=list(values),
        has_value=True,
        has_values=True,
        metadata=ResourceMetadata(resource_type="stringArray", writable=writable),
    )


@pytest.mark.parametrize(
    ("values", "shown"),
    [
        (["network", " account ", "heating"], "network, account, heating"),
        ([], ""),
        (["x" * 300], "x" * 255),
        (["ok", 4], None),
        (["ok", "bad\nline"], None),
    ],
)
def test_the_setup_steps_are_one_text(values, shown):
    assert gateway_admin.wizard_steps_text(_steps(values)) == shown


def test_the_setup_steps_without_a_list_are_unknown():
    assert gateway_admin.wizard_steps_text(None) is None
    assert gateway_admin.wizard_steps_text(Resource(path=WIZARD)) is None
    assert gateway_admin.wizard_steps_text(_value(WIZARD, "network")) is None
    assert gateway_admin.wizard_steps_text(_steps(["a", " ", "b"])) == "a, b"
    assert gateway_admin.wizard_steps_text(_steps(["a" * 200, "b" * 100])) == (
        "a" * 200
    )


def test_the_setup_steps_are_a_disabled_diagnostic_text_never_written(hass):
    resource = _steps(["network", "account"])
    (item,) = build_sensor_descriptions({WIZARD: resource})
    assert item.value_kind == "wizard_steps"
    assert item.entity_registry_enabled_default is False
    assert item.entity_category is EntityCategory.DIAGNOSTIC
    assert item.device_class is None
    assert poll_group(resource) is PollGroup.SLOW
    assert assess_control(resource).policy is None
    assert _sensor(hass, resource).native_value == "network, account"
    assert resource_name(WIZARD) == "Abgeschlossene Einrichtungsschritte"
