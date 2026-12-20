"""F-06, S-41 and L-36: the information message of the additional cloud.

The fault comes from ``errorInfo`` with its codes and class, every field of
the message is read on its own, and versions and the radio signal are kept.
All messages are synthetic.
"""

import asyncio
import json
from unittest.mock import patch

import pytest
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.bacon import info
from custom_components.bosch_buderus_heating.bacon.dry_entities import (
    BaconDrySensor,
    BaconDryStatus,
)
from custom_components.bosch_buderus_heating.bacon.info_entities import (
    BaconDetailSensor,
    BaconFault,
    fault_family,
    track_details,
    track_faults,
)
from custom_components.bosch_buderus_heating.bacon.models import Device
from custom_components.bosch_buderus_heating.const import DOMAIN
from tests import test_bacon_dhw, test_bacon_dry, test_bacon_purifier, test_bacon_rac
from tests.ha_test_helpers import device_info_dict
from tests.test_bacon_ha import entry
from tests.test_bacon_session import emit, environment
from tests.test_bacon_softener import configured as softener

ROOT = "custom_components.bosch_buderus_heating"
FAULT = {"displayCode": "E25", "causeCode": 1031, "errorClass": 8}
DETAILS = {
    "gateway": {
        "serialNumber": "private-gateway-serial",
        "hardwareVersion": "HW 2.1",
        "firmwareVersion": "1.4.7",
        "commitHash": "private-hash",
    },
    "network": {
        "mac": "private-mac",
        "ssid": "private-ssid",
        "signalStrength": -61,
        "signalQuality": 78,
    },
}


def information(data, stamp=10, **fields):
    return {
        "timestamp": stamp,
        "online": True,
        "appliance": {**data["info"]["appliance"], "firmwareVersion": "3.2.0"},
        **fields,
    }


# ------------------------------------------------------------ the contract


@pytest.mark.parametrize(
    "error_class,severity",
    [
        (1, "locking"),
        (6, "locking"),
        (7, "blocking"),
        (12, "blocking"),
        (13, "warning"),
        (16, "warning"),
        (17, "maintenance"),
        (20, "maintenance"),
        (21, "general"),
        (0, "general"),
        (-3, "general"),
        (None, "general"),
    ],
)
def test_the_error_class_gives_the_severity(error_class, severity):
    assert info.severity(error_class) == severity


@pytest.mark.parametrize(
    "data,expected",
    [
        ({}, (False, None)),
        ({"errorInfo": None}, (False, None)),
        ({"errorInfo": FAULT}, (True, info.Fault("E25", 1031, 8))),
        # Codes as sent: a float without fraction is a whole number, digits
        # in a class are a class.
        (
            {"errorInfo": {"displayCode": 25.0, "errorClass": "14"}},
            (True, info.Fault(25, None, 14)),
        ),
        # Malformed parts are no value; the fault stays.
        (
            {
                "errorInfo": {
                    "displayCode": True,
                    "causeCode": "x" * 65,
                    "errorClass": [],
                }
            },
            (True, info.Fault(None, None, None)),
        ),
        ({"errorInfo": "E25"}, (None, None)),
        ({"errorInfo": []}, (None, None)),
        # The earlier key only where errorInfo is not in the message.
        ({"error": {"displayCode": "A1"}}, (True, info.Fault("A1", None, None))),
        ({"errorInfo": None, "error": {"displayCode": "A1"}}, (False, None)),
    ],
)
def test_the_fault_comes_from_error_info(data, expected):
    assert info.fault(data) == expected


def test_details_are_read_without_private_identifiers():
    details = info.details({**DETAILS, "appliance": {"firmwareVersion": " 3.2.0 "}})
    assert details == {
        "firmware_version": "3.2.0",
        "hardware_version": "HW 2.1",
        "gateway_firmware": "1.4.7",
        "signal_strength": -61,
        "signal_quality": 78,
    }
    assert "private" not in json.dumps(details)
    # A null or malformed value clears the detail; a missing one is kept.
    assert info.details({"network": {"signalStrength": None}}) == {
        "signal_strength": None
    }
    assert info.details({"network": {"signalQuality": float("inf")}}) == {
        "signal_quality": None
    }
    assert info.details({"network": {"signalQuality": "good"}}) == {
        "signal_quality": "good"
    }
    assert info.details({"network": {"signalQuality": False}}) == {
        "signal_quality": None
    }
    assert info.details({"gateway": "x", "network": []}) == {}


# ------------------------------------------------------------ S-41


def test_information_without_a_timestamp_still_brings_model_and_fault():
    account = environment()
    device = account.devices["serial-A"]
    emit(
        account,
        "topics/info",
        {"appliance": {"type": "Air 6001i x"}, "errorInfo": FAULT},
    )
    assert device.model == "Air 6001i x"
    assert device.error_present is True and device.fault.display_code == "E25"
    # Ordering stays for stamped messages: an older one is ignored.
    assert device.info_timestamp == 1
    emit(account, "topics/info", {"timestamp": 0, "online": False})
    assert device.online is True
    emit(account, "topics/info", {"timestamp": 2, "online": False})
    assert device.online is False
    # Without an online state an offline unit stays offline.
    emit(account, "topics/info", {"errorInfo": None})
    assert device.online is False and device.error_present is False
    assert account.invalid_messages == 0


def test_information_without_a_timestamp_is_a_sign_of_life_unless_stored():
    account = environment()
    device = account.devices["serial-A"]
    device.alive_at = None
    emit(account, "topics/info", {"online": True}, retained=True)
    assert device.alive_at is None
    emit(account, "topics/info", {"online": True})
    assert device.alive_at is not None


# ------------------------------------------------------------ F-06


def test_a_stored_message_never_clears_a_known_fault():
    account = environment()
    device = account.devices["serial-A"]
    emit(account, "topics/info", {"timestamp": 2, "online": True, "errorInfo": FAULT})
    for message in ({"timestamp": 3}, {"timestamp": 4, "errorInfo": None}):
        emit(account, "topics/info", message, retained=True)
        assert device.error_present is True and device.fault.cause_code == 1031
    emit(account, "topics/info", {"timestamp": 5})
    assert device.error_present is False and device.fault is None


@pytest.mark.parametrize(
    "setup",
    [
        test_bacon_dhw.configured,
        test_bacon_purifier.configured,
        test_bacon_rac.configured,
        softener,
    ],
    ids=["water_heater", "purifier", "air_conditioner", "softener"],
)
def test_every_family_gets_the_fault_with_codes_and_severity(setup):
    account, _entity, data = setup()
    fault = BaconFault(account, "serial-A")
    assert fault.unique_id.endswith(":fault")
    assert fault.translation_key == "bacon_fault"
    assert fault.device_class == "problem"
    assert fault.entity_registry_enabled_default
    # No fault field in the fixture: no fault.
    assert fault.available and fault.is_on is False
    assert fault.extra_state_attributes is None
    emit(account, "topics/info", information(data, errorInfo=FAULT))
    assert fault.is_on is True
    assert fault.extra_state_attributes == {
        "display_code": "E25",
        "cause_code": 1031,
        "severity": "blocking",
    }
    emit(account, "topics/info", information(data, 11, errorInfo="broken"))
    assert not fault.available and fault.is_on is None
    assert fault.extra_state_attributes is None
    emit(account, "topics/info", information(data, 12, online=False))
    assert not fault.available


def test_the_dehumidifier_keeps_its_own_fault_with_the_same_attributes():
    account, _unit, data = test_bacon_dry.configured()
    assert not fault_family(account.devices["serial-A"])
    status = BaconDrySensor(account, "serial-A", "operating_status")
    error = BaconDryStatus(account, "serial-A", "device_error")
    # F-06: without a fault field the unit reports no fault, so the
    # operating status is known (it needed an explicit clearance).
    assert error.is_on is False and status.native_value in ("running", "idle")
    emit(account, "topics/info", information(data, errorInfo={"errorClass": 18}))
    assert error.is_on is True and status.native_value == "device_error"
    assert error.extra_state_attributes == {
        "display_code": None,
        "cause_code": None,
        "severity": "maintenance",
    }
    assert BaconDryStatus(account, "serial-A", "idle").extra_state_attributes is None


def test_the_fault_is_added_once_and_only_for_identified_units():
    account, _entity, data = softener()
    added = []
    unloads = []
    scope = type(
        "Scope", (), {"async_on_unload": lambda self, item: unloads.append(item)}
    )()
    track_faults(scope, account, added.extend)
    assert [entity.serial for entity in added] == ["serial-A"]
    emit(account, "topics/info", information(data, 20))
    emit(
        account,
        "topics/info",
        {"timestamp": 5, "appliance": {"type": "unknown"}},
        "serial-B",
    )
    assert len(added) == 1
    assert not fault_family(Device("x", model="unknown"))


# ------------------------------------------------------------ L-36


def test_versions_and_signal_are_kept_and_cleared_with_a_new_model():
    account, entity, data = softener()
    device = account.devices["serial-A"]
    emit(account, "topics/info", information(data, **DETAILS))
    assert (device.firmware_version, device.hardware_version) == ("3.2.0", "HW 2.1")
    assert (device.gateway_firmware, device.signal_strength) == ("1.4.7", -61)
    info_fields = device_info_dict(entity.device_info)
    assert info_fields["sw_version"] == "3.2.0"
    assert info_fields["hw_version"] == "HW 2.1"
    # Never an identifier of the unit, the module or the network.
    for private in ("private-gateway-serial", "private-mac", "private-ssid"):
        assert private not in repr(device)
        assert private not in json.dumps(account.diagnostics())
    # A message without the sections keeps them.
    emit(account, "topics/info", information(data, 11))
    assert device.signal_quality == 78
    # A replacement model never shows its predecessor's versions.
    emit(
        account, "topics/info", {"timestamp": 12, "appliance": {"type": "aq_5000i_v2"}}
    )
    assert device.firmware_version is None and device.signal_strength is None


def test_detail_sensors_appear_once_sent_and_start_disabled():
    account, _entity, data = softener()
    added = []
    scope = type("Scope", (), {"async_on_unload": lambda self, item: None})()
    track_details(scope, account, added.extend)
    assert added == []
    emit(account, "topics/info", information(data, **DETAILS))
    assert sorted(entity.key for entity in added) == [
        "gateway_firmware",
        "signal_quality",
        "signal_strength",
    ]
    strength = next(entity for entity in added if entity.key == "signal_strength")
    assert strength.translation_key == "bacon_signal_strength"
    assert not strength.entity_registry_enabled_default
    assert strength.entity_category == "diagnostic"
    assert strength.native_unit_of_measurement is None
    assert strength.device_class is None
    assert strength.available and strength.native_value == -61
    emit(account, "topics/info", information(data, 11, online=False))
    assert not strength.available
    emit(account, "topics/info", information(data, 12, **DETAILS))
    assert len(added) == 3
    sensor = BaconDetailSensor(account, "serial-A", "gateway_firmware")
    assert sensor.native_value == "1.4.7"


# ------------------------------------------------------------ Home Assistant


@pytest.mark.usefixtures("enable_custom_integrations", "legacy_platform_runtime")
async def test_fault_and_versions_in_home_assistant(hass):
    config = entry(hass)
    account, salt, data = softener("we_800i")

    async def wait():
        await asyncio.Event().wait()

    with (
        patch(ROOT + ".BaconAccount", return_value=account),
        patch.object(account, "run", side_effect=wait),
    ):
        emit(account, "topics/info", information(data, 9, **DETAILS))
        assert await hass.config_entries.async_setup(config.entry_id)
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        identity = salt.unique_id.rsplit(":", 1)[0]
        fault_id = registry.async_get_entity_id(
            "binary_sensor", DOMAIN, identity + ":fault"
        )
        assert hass.states.get(fault_id).state == "off"
        device = dr.async_get(hass).async_get(registry.async_get(fault_id).device_id)
        assert (device.sw_version, device.hw_version) == ("3.2.0", "HW 2.1")
        strength = registry.async_get(
            registry.async_get_entity_id(
                "sensor", DOMAIN, identity + ":signal_strength"
            )
        )
        assert strength.disabled_by == er.RegistryEntryDisabler.INTEGRATION
        # A live fault and a new firmware, without a restart.
        details = {
            **DETAILS,
            "gateway": {**DETAILS["gateway"], "hardwareVersion": "HW 3"},
        }
        message = information(data, 10, errorInfo=FAULT, **details)
        message["appliance"]["firmwareVersion"] = "3.3.0"
        emit(account, "topics/info", message)
        await hass.async_block_till_done()
        state = hass.states.get(fault_id)
        assert state.state == "on"
        assert state.attributes["display_code"] == "E25"
        assert state.attributes["severity"] == "blocking"
        device = dr.async_get(hass).async_get(device.id)
        assert (device.sw_version, device.hw_version) == ("3.3.0", "HW 3")
        # A message without versions keeps them.
        emit(account, "topics/info", {"timestamp": 11, "online": True})
        await hass.async_block_till_done()
        assert dr.async_get(hass).async_get(device.id).sw_version == "3.3.0"
        assert hass.states.get(fault_id).state == "off"
        assert await hass.config_entries.async_unload(config.entry_id)
        await hass.async_block_till_done()
