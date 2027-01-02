"""HA 2026.12: a device info is built once from its fields, never used as a
dictionary.

Home Assistant 2026.12 turns the device info into a dataclass and warns on
every use as a dictionary (reading, setting, ``update``, ``in``, ``**``); from
2027.12 on it fails. Here every builder of the integration gets a device
info that fails on such a use, in every supported release.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from custom_components.bosch_buderus_heating import (
    _consolidate_logical_devices,
    aircon_entity,
    device,
    wallbox_sensor,
)
from custom_components.bosch_buderus_heating.bacon import entity as bacon_entity
from custom_components.bosch_buderus_heating.capabilities import ViewSource
from custom_components.bosch_buderus_heating.const import DEFAULT_MANUFACTURER, DOMAIN
from custom_components.bosch_buderus_heating.ha_compat import (
    device_by_identifier,
    device_info_fields,
)
from custom_components.bosch_buderus_heating.pointt import Gateway, Resource
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches
from tests.test_bacon_rac import configured
from tests.test_device import _coordinator
from tests.test_entry import _entry
from tests.test_rrc_ct200_setup import ct200_tree

PACKAGE = "custom_components.bosch_buderus_heating"
BUILDERS = (device, bacon_entity, wallbox_sensor, aircon_entity)


class StrictDeviceInfo:
    """A device info that fails on every use as a dictionary."""

    def __init__(self, **fields: object) -> None:
        unknown = set(fields) - device_info_fields()
        assert not unknown, f"not a device info field: {unknown}"
        self.fields = fields

    def _as_dictionary(self, *args: object, **kwargs: object) -> None:
        raise AssertionError("a device info was used as a dictionary")

    __getitem__ = __setitem__ = __contains__ = _as_dictionary
    get = update = keys = items = _as_dictionary
    __iter__ = None


pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@contextmanager
def strict_builders() -> Iterator[None]:
    """Every builder of the integration constructs a StrictDeviceInfo."""
    with ExitStack() as stack:
        for module in BUILDERS:
            stack.enter_context(patch.object(module, "DeviceInfo", StrictDeviceInfo))
        yield


@pytest.fixture
def strict() -> Iterator[None]:
    with strict_builders():
        yield


def _fields(info: object) -> dict[str, object]:
    assert isinstance(info, StrictDeviceInfo)
    return info.fields


@pytest.mark.usefixtures("strict")
def test_a_heating_device_is_built_once_from_its_fields(hass: HomeAssistant) -> None:
    coordinator = _coordinator(
        hass,
        gateway=Gateway("gateway-one", device_type="k40", firmware_version="1.2.3"),
        resources=(
            Resource("/gateway/serialId", "serial-123", True),
            Resource("/gateway/versionHardware", "3.0", True),
        ),
    )
    new = _fields(device.device_info_for_resource(coordinator, "/system/brand"))
    assert new == device.device_fields_for_resource(coordinator, "/system/brand")
    assert new["identifiers"] == {(DOMAIN, "gateway-one")}
    assert new["name"] == "Heating"
    assert new["sw_version"] == "1.2.3"
    assert new["hw_version"] == "3.0"
    assert new["serial_number"] == "serial-123"

    entry = coordinator.config_entry
    assert entry is not None
    registered = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        **device.device_fields_for_resource(coordinator, "/gateway"),
    )
    assert registered.name == "Heating"
    assert registered.serial_number == "serial-123"
    known = _fields(device.device_info_for_resource(coordinator, "/system/brand"))
    assert "name" not in known  # an existing device keeps its name
    coordinator.view_capabilities = replace(
        coordinator.view_capabilities, source=ViewSource.LOCAL_READINGS
    )
    assert _fields(device.device_info_for_resource(coordinator, "/gateway")) == {
        "identifiers": {(DOMAIN, "gateway-one")}
    }


async def test_a_room_controller_and_its_radio_devices_are_built_once(
    hass: HomeAssistant,
) -> None:
    """E07 through the real setup: the controller, its radio devices (new
    and known) and the consolidation of the devices at the start."""
    entry = _entry(hass)
    with (
        # The format 3 setup without migrating, as in test_rrc_ct200_setup.
        patch(f"{PACKAGE}.async_migrate_entry", AsyncMock(return_value=True)),
        cloud_patches(RrcCloud(ct200_tree()), Clock()),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        try:
            coordinator = entry.runtime_data.coordinators[0]
            registry = dr.async_get(hass)
            gateway = device_by_identifier(
                registry, (DOMAIN, "gateway-one"), entry.entry_id
            )
            path = "/devices/device2/versionFirmware"
            with strict_builders():
                _consolidate_logical_devices(hass, entry, (coordinator,))
                known = _fields(device.device_info_for_resource(coordinator, path))
                controller = _fields(
                    device.device_info_for_resource(coordinator, "/gateway")
                )
                with patch(f"{PACKAGE}.device.device_by_identifier", return_value=None):
                    new = _fields(device.device_info_for_resource(coordinator, path))
            assert controller["identifiers"] == {(DOMAIN, "gateway-one")}
            assert "name" not in controller
            assert known["identifiers"] == {(DOMAIN, "gateway-one:devices:device2")}
            assert known["model"] == "Radiator thermostat"
            assert known["sw_version"] == "1.6.0"
            assert "name" not in known and "suggested_area" not in known
            parent = (
                {"via_device_id": gateway.id}
                if "via_device_id" in device_info_fields()
                else {"via_device": (DOMAIN, "gateway-one")}
            )
            assert parent.items() <= known.items()
            assert new == {
                **known,
                "name": "Geraet 2",
                "suggested_area": "Raum 1",
            }
        finally:
            await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()


@pytest.mark.usefixtures("strict")
def test_an_appliance_is_built_once_from_its_fields() -> None:
    _account, entity, _ = configured()
    fields = _fields(entity.device_info)
    assert fields["manufacturer"] == DEFAULT_MANUFACTURER
    assert fields["model"] == entity.device.model
    assert fields["name"].startswith("Appliance (")
    entity.device.model = None
    assert "model" not in _fields(entity.device_info)


@pytest.mark.usefixtures("strict")
def test_a_wallbox_is_built_once_from_its_fields(hass: HomeAssistant) -> None:
    readings = {"product": "Synthetic wallbox", "software": "4.5.6"}
    coordinator = SimpleNamespace(
        hass=hass,
        gateway=Gateway("wallbox-one", model="fallback", firmware_version="1.0"),
        reading=lambda section, key: readings.get(key),
    )
    assert _fields(wallbox_sensor.wallbox_device_info(coordinator)) == {
        "identifiers": {(DOMAIN, "wallbox-one")},
        "manufacturer": DEFAULT_MANUFACTURER,
        "model": "Synthetic wallbox",
        "sw_version": "4.5.6",
        "name": "Wallbox",
    }
    readings.clear()
    fields = _fields(wallbox_sensor.wallbox_device_info(coordinator))
    assert (fields["model"], fields["sw_version"]) == ("fallback", "1.0")


@pytest.mark.usefixtures("strict")
def test_an_air_conditioner_is_built_once_from_its_fields(hass: HomeAssistant) -> None:
    coordinator = SimpleNamespace(
        hass=hass,
        gateway=Gateway("aircon-one", model="Synthetic unit", firmware_version="2.0"),
    )
    entity = aircon_entity.AirconEntity(coordinator, "airConditioning:power")
    assert _fields(entity.device_info) == {
        "identifiers": {(DOMAIN, "aircon-one")},
        "manufacturer": DEFAULT_MANUFACTURER,
        "model": "Synthetic unit",
        "sw_version": "2.0",
        "name": "Air conditioner",
    }
