"""HTTP 200 with a null value is no new reading (a K40 answered the hot water
operation mode with null for 88 minutes): the last good value stays."""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.null_reading import (
    carries_no_value,
    holds_value,
    is_null_reading,
)
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
    ResourceReference,
)
from tests.helpers.rrc_cloud import Clock, RrcCloud
from tests.test_rrc_dhw import (
    DHW1,
    MODE,
    PACKAGE,
    _entity_id,
    _setup,
    _teardown,
    _uid,
    tree,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def legacy_setup_path():
    with patch(f"{PACKAGE}.async_migrate_entry", AsyncMock(return_value=True)):
        yield


def _scalar(resource_type: str, value: object) -> Resource:
    return Resource(
        "/x",
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type=resource_type),
    )


def test_only_a_scalar_with_a_null_value_is_a_null_reading() -> None:
    for resource_type in ("stringValue", "floatValue", "integerValue"):
        assert is_null_reading(_scalar(resource_type, None))
        assert not is_null_reading(_scalar(resource_type, 1))
    assert not is_null_reading(_scalar("refEnum", None))
    assert not is_null_reading(Resource("/x", metadata=ResourceMetadata("stringValue")))
    assert holds_value(_scalar("stringValue", "off"))
    assert not holds_value(_scalar("stringValue", None))


def test_an_answer_carries_no_value_without_value_and_values() -> None:
    assert carries_no_value(Resource("/x"))
    assert carries_no_value(Resource("/x", references=(ResourceReference("/on"),)))
    assert carries_no_value(Resource("/x", metadata=ResourceMetadata("stringValue")))
    # A null value is a value of its own (see above); values are a reading.
    assert not carries_no_value(_scalar("stringValue", None))
    assert not carries_no_value(Resource("/x", values=(), has_values=True))
    assert not carries_no_value(Resource("/x", values=(1,), has_values=True))


async def test_a_null_mode_keeps_the_last_value_in_real_cycles(
    hass: HomeAssistant,
) -> None:
    cloud, clock_ = RrcCloud(tree()), Clock()
    entry, coordinator, _sleeps, stack = await _setup(hass, cloud, clock_)
    heater = _entity_id(hass, "water_heater", _uid(DHW1, "water_heater"))
    try:
        before = hass.states.get(heater).state
        assert before != STATE_UNAVAILABLE
        good = cloud.tree[MODE]
        cloud.tree[MODE] = replace(good, value=None)
        for _ in range(3):
            clock_.now += 1200
            await coordinator.async_refresh()
            await hass.async_block_till_done()
            # The stored reading is the last good one, the entity keeps it.
            assert coordinator.data[MODE].resource.value == good.value
            assert hass.states.get(heater).state == before
        # The cloud answers again: the new value is taken.
        cloud.tree[MODE] = replace(good, value="off")
        clock_.now += 1200
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert coordinator.data[MODE].resource.value == "off"
        assert coordinator.data[MODE].available
        assert hass.states.get(heater).state == "off"
        # A path that is always null keeps today's behaviour (no last value).
    finally:
        await _teardown(hass, entry, stack)


@pytest.mark.parametrize(
    "shape",
    [
        pytest.param(lambda path: Resource(path), id="empty_object"),
        pytest.param(
            lambda path: Resource(path, references=(ResourceReference("/on"),)),
            id="references",
        ),
    ],
)
async def test_an_answer_without_any_value_keeps_the_reading_polled(
    hass: HomeAssistant, shape
) -> None:
    """Found by the chaos run: a reading answered as an object without a
    value (no value, no values, for example only references) replaced the
    stored reading, which then fell out of the polling; its entity stayed
    unavailable after the cloud answered normally again. Like a null value,
    such an answer is no new reading."""
    cloud, clock_ = RrcCloud(tree()), Clock()
    entry, coordinator, _sleeps, stack = await _setup(hass, cloud, clock_)
    heater = _entity_id(hass, "water_heater", _uid(DHW1, "water_heater"))
    try:
        before = hass.states.get(heater).state
        assert before != STATE_UNAVAILABLE
        good = cloud.tree[MODE]
        cloud.tree[MODE] = shape(MODE)
        for _ in range(2):
            clock_.now += 1200
            await coordinator.async_refresh()
            await hass.async_block_till_done()
            assert coordinator.data[MODE].resource == good
            assert hass.states.get(heater).state == before
        # The cloud answers normally again: the reading is read and shown.
        cloud.tree[MODE] = replace(good, value="off")
        clock_.now += 1200
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert coordinator.data[MODE].resource.value == "off"
        assert coordinator.data[MODE].available
        assert hass.states.get(heater).state == "off"
    finally:
        await _teardown(hass, entry, stack)


@pytest.mark.parametrize(
    ("used", "available", "expected"),
    [
        (None, None, True),
        (False, None, False),
        (None, False, False),
        (True, True, False),
    ],
)
def test_an_answer_with_the_use_flags_is_a_new_reading(used, available, expected):
    """An answer without a value that says whether the value is used and
    available (a room controller setting no longer used) is a new reading;
    only an answer with neither a value nor these flags keeps the last one."""
    resource = Resource(
        path="/devices/device1/wth/offset",
        metadata=ResourceMetadata(used=used, available=available),
    )
    assert carries_no_value(resource) is expected
