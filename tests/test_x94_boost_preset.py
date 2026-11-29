"""X94.3 (P04-F1, decision A): the boost of a heating circuit as a preset.

The climate of a heating circuit offers the presets "none" and "boost" while
it shows its heating side and the boost switch can change ``boostMode``
(exactly "on" and "off"). A preset is written like the boost switch: its
guards read again, one request, read back. No "away" preset: the away mode
is plant-wide. Every value is synthetic; writes run through the real
coordinator and write service on a fake gateway.
"""

from __future__ import annotations

import pytest
from homeassistant.components.climate.const import ClimateEntityFeature
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from tests.helpers.write_contract import DEVIATING, TIMEOUT
from tests.test_heating_climate_cooling import ROOT, climate, readings
from tests.test_heating_controls import scalar
from tests.test_x60_value_shapes import add_climate

FEATURE = ClimateEntityFeature
BOOST = ROOT + "/boostMode"
HEATING = {"su_wi": "forced", "heat_cool": "heat", "cooling": None}


def boost(value="off", *, options=("on", "off"), writable=True):
    return scalar(BOOST, value, options=options, writable=writable)


def plant(*extra, mode="manual", season=HEATING):
    return (*readings(mode=mode, **season), *extra)


def sent(gateway):
    return [(item.method, item.path, item.value) for item in gateway.sent]


async def preset(hass, entity_id, value):
    await hass.services.async_call(
        "climate",
        "set_preset_mode",
        {"entity_id": entity_id, "preset_mode": value},
        blocking=True,
    )


async def test_the_boost_is_a_preset_of_the_heating_side(hass):
    _gateway, _coordinator, entity = climate(hass, *plant(boost()))
    entity_id = await add_climate(hass, entity)
    assert entity.supported_features & FEATURE.PRESET_MODE
    state = hass.states.get(entity_id)
    assert state.attributes["preset_modes"] == ["none", "boost"]
    assert state.attributes["preset_mode"] == "none"
    # The climate reads the boost itself, also while the switch is disabled.
    assert BOOST in entity.extra_resource_paths


@pytest.mark.parametrize("mode", ["manual", "auto"])
async def test_the_preset_writes_the_boost_once_and_reads_it_back(hass, mode):
    gateway, _coordinator, entity = climate(hass, *plant(boost(), mode=mode))
    entity_id = await add_climate(hass, entity)
    await preset(hass, entity_id, "boost")
    assert sent(gateway) == [("PUT", BOOST, "on")]
    assert gateway.read_back_count(BOOST) >= 1
    assert hass.states.get(entity_id).attributes["preset_mode"] == "boost"
    await preset(hass, entity_id, "none")
    assert sent(gateway) == [("PUT", BOOST, "on"), ("PUT", BOOST, "off")]
    assert hass.states.get(entity_id).attributes["preset_mode"] == "none"


@pytest.mark.parametrize(
    "items",
    [
        (),
        (boost(writable=False),),
        (boost(options=("on", "off", "auto")),),
        (boost(options=("on",)),),
        (boost("auto", options=()),),
    ],
    ids=["no_boost", "read_only", "other_value_listed", "one_value", "unknown_value"],
)
async def test_no_preset_without_a_boost_the_switch_can_change(hass, items):
    _gateway, _coordinator, entity = climate(hass, *plant(*items))
    entity_id = await add_climate(hass, entity)
    assert not entity.supported_features & FEATURE.PRESET_MODE
    assert entity.preset_modes is None and entity.preset_mode is None
    assert "preset_modes" not in hass.states.get(entity_id).attributes


async def test_no_preset_while_the_cooling_side_is_shown(hass):
    # The default readings cool: the climate shows the cooling side.
    _gateway, _coordinator, entity = climate(hass, *readings(), boost())
    await add_climate(hass, entity)
    assert entity.preset_modes is None
    assert not entity.supported_features & FEATURE.PRESET_MODE


async def test_no_preset_while_the_climate_is_only_shown(hass):
    items = [
        scalar(item.path, item.value, writable=False, options=("off", "manual", "auto"))
        if item.path == ROOT + "/operationMode"
        else item
        for item in plant(boost())
    ]
    _gateway, _coordinator, entity = climate(hass, *items)
    await add_climate(hass, entity)
    assert entity.supported_features == FEATURE(0)


@pytest.mark.parametrize("value", ["away", "eco", "comfort"])
async def test_another_preset_is_refused_unsent(hass, value):
    gateway, _coordinator, entity = climate(hass, *plant(boost()))
    entity_id = await add_climate(hass, entity)
    with pytest.raises(ServiceValidationError):
        await preset(hass, entity_id, value)
    # Also called directly (an automation through another integration).
    with pytest.raises(ServiceValidationError):
        await entity.async_set_preset_mode(value)
    assert gateway.sent == []


async def test_a_preset_of_a_climate_that_is_only_shown_is_refused_unsent(hass):
    items = [
        scalar(item.path, item.value, writable=False, options=("off", "manual", "auto"))
        if item.path == ROOT + "/operationMode"
        else item
        for item in plant(boost())
    ]
    gateway, _coordinator, entity = climate(hass, *items)
    await add_climate(hass, entity)
    with pytest.raises(ServiceValidationError):
        await entity.async_set_preset_mode("boost")
    assert gateway.sent == []


async def test_a_refused_boost_is_sent_once_and_not_read_back(hass):
    gateway, _coordinator, entity = climate(hass, *plant(boost()))
    entity_id = await add_climate(hass, entity)
    gateway.fail_next_write(409)
    with pytest.raises(HomeAssistantError):
        await preset(hass, entity_id, "boost")
    assert sent(gateway) == [("PUT", BOOST, "on")]
    assert gateway.read_back_count(BOOST) == 0
    assert hass.states.get(entity_id).attributes["preset_mode"] == "none"


async def test_an_unconfirmed_boost_is_not_sent_again(hass):
    gateway, _coordinator, entity = climate(hass, *plant(boost()))
    entity_id = await add_climate(hass, entity)
    gateway.fail_next_write(TIMEOUT)
    gateway.read_back(DEVIATING)
    with pytest.raises(HomeAssistantError):
        await preset(hass, entity_id, "boost")
    assert sent(gateway) == [("PUT", BOOST, "on")]
    assert gateway.read_back_count(BOOST) >= 1
    # The unconfirmed reading is not taken for the boost.
    assert hass.states.get(entity_id).attributes.get("preset_mode") != "boost"
