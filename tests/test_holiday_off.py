"""L-24: "Off during holiday (calculated)" of an iCom circuit.

A circuit that reports the holiday it follows (``…/holidayMode/activated``,
the slot ``hmN``) is off during it when that slot's mode for it
(``hcMode`` for a heating circuit, ``dhwMode`` for hot water) reads
"off". Outside a holiday it is not off; without a slot or a mode it is
unknown. Cooling is always off during a holiday. One disabled diagnostic
binary sensor per circuit, calculated, followed over real cycles.
Synthetic values; expected, untested on a real installation.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.holiday_off import (
    HolidayOffBinarySensor,
    circuit_of,
    holiday_off,
    slot_field,
    track_holiday_off_sensors,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    RequestMetrics,
    Resource,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from tests.ha_test_helpers import MockConfigEntry

HC = "/heatingCircuits/hc1"
DHW = "/dhwCircuits/dhw1"
HC_ACTIVE = f"{HC}/holidayMode/activated"
DHW_ACTIVE = f"{DHW}/holidayMode/activated"
HC_MODE = "/system/holidayModes/hm2/hcMode"
DHW_MODE = "/system/holidayModes/hm2/dhwMode"


def _text(path: str, value: object) -> Resource:
    return parse_resource(
        {"id": path, "type": "stringValue", "writeable": 0, "value": value},
        path=path,
    )


def _reader(*resources: Resource):
    found = {item.path: item for item in resources}
    return found.get


@pytest.mark.parametrize(
    ("active", "mode", "expected"),
    [
        ("hm2", "off", True),
        ("HM2", "OFF", True),
        ("hm2", "Off", True),
        ("hm2", "fix", False),
        ("hm2", "eco", False),
        ("", "off", False),
        ("off", "off", False),
        ("hm2", None, None),
        ("hm2", "", None),
        ("on", "off", None),
        ("unknown", "off", None),
        (None, "off", None),
    ],
)
def test_the_heating_circuit(active, mode, expected) -> None:
    resources = []
    if active is not None:
        resources.append(_text(HC_ACTIVE, active))
    if mode is not None:
        resources.append(_text(HC_MODE, mode))
    assert holiday_off(HC, _reader(*resources)) is expected


def test_hot_water_follows_its_own_mode() -> None:
    read = _reader(
        _text(DHW_ACTIVE, "hm2"), _text(HC_MODE, "fix"), _text(DHW_MODE, "off")
    )
    assert holiday_off(DHW, read) is True
    assert holiday_off(
        HC, _reader(_text(HC_ACTIVE, "hm2"), _text(DHW_MODE, "off"))
    ) is (None)
    assert slot_field(DHW) == "dhwMode"
    assert slot_field(HC) == "hcMode"


def test_a_value_that_is_no_text_is_unknown() -> None:
    number = parse_resource(
        {"id": HC_MODE, "type": "floatValue", "writeable": 0, "value": 1.0},
        path=HC_MODE,
    )
    assert holiday_off(HC, _reader(_text(HC_ACTIVE, "hm2"), number)) is None


def test_only_reported_holidays_are_circuits() -> None:
    assert circuit_of(HC_ACTIVE) == HC
    assert circuit_of(DHW_ACTIVE) == DHW
    assert circuit_of("/heatingCircuits/hc0/holidayMode/activated") is None
    assert circuit_of(HC_MODE) is None


def _polling(hass: HomeAssistant, *resources: Resource):
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.metrics = RequestMetrics()
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("gateway-one", device_type="icom"), entry
    )
    coordinator.update_interval = None
    now = datetime.now(UTC)
    coordinator.resources = {item.path: item for item in resources}
    coordinator.data = {
        item.path: ResourceSnapshot(item, True, now) for item in resources
    }
    coordinator.last_update_success = True
    coordinator._paths_by_group = {
        PollGroup.FAST: tuple(item.path for item in resources)
    }
    return coordinator, client


async def _cycle(coordinator, client, *items: Resource) -> None:
    client.get_resources_bulk.side_effect = None
    client.get_resources_bulk.return_value = tuple(
        BatchItemResult("gateway-one", item.path, 200, resource=item) for item in items
    )
    coordinator._next_update = {}
    await coordinator.async_refresh()


async def test_the_sensor_over_cycles(hass: HomeAssistant) -> None:
    coordinator, client = _polling(
        hass, _text(HC_ACTIVE, ""), _text(HC_MODE, "off"), _text(DHW_ACTIVE, "")
    )
    added: list[HolidayOffBinarySensor] = []
    unloads: list = []
    track_holiday_off_sensors(
        SimpleNamespace(async_on_unload=unloads.append), coordinator, added.extend
    )
    by_circuit = {entity._circuit: entity for entity in added}
    assert set(by_circuit) == {HC, DHW}
    heating = by_circuit[HC]
    heating.hass = hass
    assert heating.unique_id == "gateway-one:heatingCircuits:hc1:holiday_off"
    assert heating.entity_category is EntityCategory.DIAGNOSTIC
    assert heating.entity_registry_enabled_default is False
    assert heating.name.endswith("Off during holiday (calculated)")
    assert heating.available and heating.is_on is False
    assert heating.extra_state_attributes == {"cooling_off": False}
    assert by_circuit[DHW].extra_state_attributes is None
    # The holiday starts: its slot switches the heating off.
    await _cycle(coordinator, client, _text(HC_ACTIVE, "hm2"), _text(HC_MODE, "off"))
    assert heating.is_on is True
    assert heating.extra_state_attributes == {"cooling_off": True}
    # The slot keeps the heating at a fixed temperature instead.
    await _cycle(coordinator, client, _text(HC_ACTIVE, "hm2"), _text(HC_MODE, "fix"))
    assert heating.is_on is False
    # The holiday ends.
    await _cycle(coordinator, client, _text(HC_ACTIVE, ""), _text(HC_MODE, "off"))
    assert heating.is_on is False
    # Added once only.
    coordinator.async_update_listeners()
    assert len(added) == 2
    for unload in unloads:
        unload()
    await coordinator.async_shutdown()


async def test_without_the_report_it_is_unavailable(hass: HomeAssistant) -> None:
    coordinator, _client = _polling(hass, _text(HC_ACTIVE, "hm2"))
    entity = HolidayOffBinarySensor(coordinator, HC)
    entity.hass = hass
    assert entity.available and entity.is_on is None  # the slot is not read
    coordinator.data.pop(HC_ACTIVE)
    assert not entity.available
    await coordinator.async_shutdown()


async def test_the_german_name(hass: HomeAssistant) -> None:
    hass.config.language = "de"
    coordinator, _client = _polling(hass, _text(DHW_ACTIVE, ""))
    entity = HolidayOffBinarySensor(coordinator, DHW)
    assert entity.name.endswith("Im Urlaub aus (berechnet)")
    # It follows the circuit's report and sits on the circuit's device.
    assert entity.resource_path == DHW_ACTIVE
    assert entity.device_info is not None
    await coordinator.async_shutdown()
