"""P12.5: the temperature offset of an RRC 2.0 room controller as a number.

The fake cloud answers with ``ct200-shapes.json`` and the system leaves of
``system.json`` laid over it (synthetic). The offset is a configuration
number, disabled by default, only while the controller reports it writable
with limits; writes run through real coordinator cycles. Expected, untested
on a real controller.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import (
    rrc_contract_system,
    rrc_contracts,
    rrc_system_entities,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.pointt import Gateway, Resource
from custom_components.bosch_buderus_heating.writes import (
    GENERIC_CONTEXT,
    RRC_CONTEXT,
    assess_control,
)
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches, load_tree
from tests.test_entry import _entry

PACKAGE = "custom_components.bosch_buderus_heating"
GW = "gateway-one"
OFFSET = "/system/sensors/temperatures/offset"
NUMBER_ID = f"{GW}:system:sensors:temperatures:offset:control"
DEVICE_OFFSET = "/devices/device2/etrv/offset"

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def legacy_setup_path():
    with patch(f"{PACKAGE}.async_migrate_entry", AsyncMock(return_value=True)):
        yield


def _offset(**metadata: Any) -> Resource:
    resource = load_tree("rrc/system.json")[OFFSET]
    value = metadata.pop("value", resource.value)
    return replace(
        resource, value=value, metadata=replace(resource.metadata, **metadata)
    )


def system_tree(**metadata: Any) -> dict[str, Resource]:
    tree = {**load_tree("rrc/ct200-shapes.json"), **load_tree("rrc/system.json")}
    tree[OFFSET] = _offset(**{"minimum": -3.0, "maximum": 3.0, **metadata})
    return tree


async def _setup(hass: HomeAssistant, cloud: RrcCloud, *, enabled: bool = False):
    entry = _entry(hass)
    if enabled:
        er.async_get(hass).async_get_or_create(
            "number", DOMAIN, NUMBER_ID, config_entry=entry, disabled_by=None
        )
    clock = Clock()
    stack = cloud_patches(cloud, clock, Gateway(GW))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.coordinators[0]
    sleeps: list[float] = []

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    coordinator._write_service._sleep = sleep
    return entry, coordinator, sleeps, stack, clock


async def _teardown(hass: HomeAssistant, entry, stack) -> None:
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    stack.close()


async def _set(hass: HomeAssistant, entity_id: str, value: float) -> None:
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity_id, "value": value}, blocking=True
    )


def _mirror(hass: HomeAssistant, entry) -> er.RegistryEntry:
    """The generic reading of the offset (its ID from before P12.5)."""
    found = [
        item
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if item.domain == "sensor"
        and item.unique_id.startswith(f"{GW}:system:sensors:temperatures:offset")
    ]
    assert len(found) == 1, found
    return found[0]


# ----------------------------------------------------------------- contract


@pytest.mark.parametrize(
    "unit", ["C", "°C", "Celsius", "K", "ºC", "degC", "celsius", "DEGC", "°c"]
)
def test_the_offset_is_a_disabled_configuration_number(unit: str) -> None:
    resource = _offset(unit=unit, minimum=-3.0, maximum=3.0)
    assessment = assess_control(resource, RRC_CONTEXT)
    assert assessment.eligible, assessment.rejection_reason
    assert assessment.policy is rrc_contract_system.SYSTEM_OFFSET_POLICY
    assert assessment.enabled_by_default is False
    assert assessment.ui_step == 0.5
    assert rrc_contracts.category(OFFSET) == "config"
    assert rrc_contracts.entity_key(OFFSET, "number") == (
        "rrc_controller_temperature_offset"
    )
    assert rrc_contracts.is_mirror(OFFSET)
    # S11: nothing of it on another gateway.
    assert assess_control(resource, GENERIC_CONTEXT).policy is None


@pytest.mark.parametrize(
    ("metadata", "reason"),
    [
        ({"writable": False}, "not_writable"),
        ({"minimum": None}, "missing_bounds"),
        ({"maximum": None}, "missing_bounds"),
        ({"unit": "F"}, "unsupported_unit"),
        ({"unit": "fahrenheit"}, "unsupported_unit"),
        ({"unit": "k"}, "unsupported_unit"),
        ({"unit": "%"}, "unsupported_unit"),
        ({"minimum": -50.0, "maximum": 50.0}, "implausible_bounds"),
    ],
)
def test_no_offset_number_without_write_access_limits_or_unit(
    metadata: dict[str, Any], reason: str
) -> None:
    resource = _offset(**{"minimum": -3.0, "maximum": 3.0, **metadata})
    assessment = assess_control(resource, RRC_CONTEXT)
    assert assessment.rejection_reason == reason
    assert (
        rrc_system_entities.build_offset_numbers({OFFSET: resource}, RRC_CONTEXT) == ()
    )


def test_the_device_offset_keeps_its_own_rule_and_name() -> None:
    """Criterion 4: both offsets can exist side by side."""
    assert rrc_contracts.name(OFFSET, "en") == "Controller temperature offset"
    assert rrc_contracts.name(OFFSET, "de") == "Temperatur-Offset des Reglers"
    assert rrc_contracts.name(DEVICE_OFFSET, "en") == "Temperature offset"
    assert rrc_contracts.entity_key(DEVICE_OFFSET, "number") == (
        "rrc_temperature_offset"
    )


# --------------------------------------------------------------- real setup


async def test_the_offset_number_through_the_setup(hass: HomeAssistant) -> None:
    """Disabled by default; the reading stays a disabled diagnostic sensor."""
    cloud = RrcCloud(system_tree())
    entry, _coordinator, _sleeps, stack, _clock = await _setup(hass, cloud)
    try:
        registry = er.async_get(hass)
        entity_id = registry.async_get_entity_id("number", DOMAIN, NUMBER_ID)
        assert entity_id is not None
        item = registry.async_get(entity_id)
        assert item.disabled_by is not None
        assert item.entity_category is EntityCategory.CONFIG
        assert item.translation_key == "rrc_controller_temperature_offset"
        mirror = _mirror(hass, entry)
        assert mirror.disabled_by is not None
        assert mirror.entity_category is EntityCategory.DIAGNOSTIC
        assert cloud.written() == []
    finally:
        await _teardown(hass, entry, stack)


@pytest.mark.parametrize(
    "metadata", [{"writable": False}, {"minimum": None, "maximum": None}]
)
async def test_no_offset_number_keeps_the_disabled_reading(
    hass: HomeAssistant, metadata: dict[str, Any]
) -> None:
    cloud = RrcCloud(system_tree(**metadata))
    entry, _coordinator, _sleeps, stack, _clock = await _setup(hass, cloud)
    try:
        registry = er.async_get(hass)
        assert registry.async_get_entity_id("number", DOMAIN, NUMBER_ID) is None
        mirror = _mirror(hass, entry)
        assert mirror.disabled_by is not None
        assert mirror.entity_category is EntityCategory.DIAGNOSTIC
    finally:
        await _teardown(hass, entry, stack)


async def test_an_offset_write_is_read_fresh_sent_once_and_read_back(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(system_tree())
    entry, coordinator, sleeps, stack, clock = await _setup(hass, cloud, enabled=True)
    entity_id = er.async_get(hass).async_get_entity_id("number", DOMAIN, NUMBER_ID)
    try:
        state = hass.states.get(entity_id)
        assert float(state.state) == 0.0
        assert state.attributes["min"] == -3.0
        assert state.attributes["max"] == 3.0
        assert state.attributes["step"] == 0.5
        assert state.attributes["unit_of_measurement"] == "°C"
        assert state.attributes["device_class"] == "temperature_delta"

        before = cloud.requested(OFFSET)
        await _set(hass, entity_id, 1.5)
        assert cloud.requested(OFFSET) > before  # S5 and the read-back
        assert cloud.written() == [("PUT", OFFSET, 1.5)]
        assert sleeps == [1.0]
        assert float(hass.states.get(entity_id).state) == 1.5

        # Off the step or outside the limits: refused unsent.
        for value in (0.3, 3.5, -3.5):
            with pytest.raises(ServiceValidationError):
                await _set(hass, entity_id, value)
        assert len(cloud.written()) == 1

        # A read-back with the old value: not confirmed, not sent again.
        cloud.ignore_writes.add(OFFSET)
        with pytest.raises(HomeAssistantError) as ignored:
            await _set(hass, entity_id, -1.0)
        assert ignored.value.translation_key == "rrc_write_pending_confirmation"
        assert cloud.written()[-1] == ("PUT", OFFSET, -1.0)
        assert len(cloud.written()) == 2
        cloud.ignore_writes.clear()
        clock.now += 3600
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert float(hass.states.get(entity_id).state) == 1.5

        # A 4xx refusal: refused, never repeated.
        cloud.forbidden.add(OFFSET)
        with pytest.raises(HomeAssistantError) as forbidden:
            await _set(hass, entity_id, 2.0)
        assert forbidden.value.translation_key == "write_refused"
        assert len(cloud.written()) == 3
    finally:
        await _teardown(hass, entry, stack)
