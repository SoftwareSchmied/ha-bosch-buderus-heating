"""Tests for safe string-backed switches."""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    Freshness,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.switch import (
    BoschBuderusSwitch,
    async_setup_entry,
    build_switch_descriptions,
)
from tests.ha_test_helpers import MockConfigEntry, device_info_dict
from tests.helpers.write_contract import (
    DEVIATING,
    REFUSED_STATUSES,
    ContractGateway,
    contract_coordinator,
)
from tests.test_heating_controls import flow

PATH = "/dhwCircuits/dhw1/charge"


def _resource(
    path: str = PATH,
    value: str = "stop",
    allowed_values: tuple[str, ...] = ("start", "stop"),
    *,
    writable: bool = True,
) -> Resource:
    return Resource(
        path=path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=allowed_values,
            writable=writable,
        ),
    )


def _switch(hass: HomeAssistant) -> BoschBuderusSwitch:
    resource = _resource()
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("gateway-one", device_type="K40"), entry
    )
    coordinator.resources = {PATH: resource}
    coordinator.data = {PATH: ResourceSnapshot(resource, True, datetime.now(UTC))}
    coordinator.last_update_success = True
    return BoschBuderusSwitch(
        coordinator, build_switch_descriptions(coordinator.resources)[0]
    )


def test_all_released_switches_are_discovered() -> None:
    resources = {
        item.path: item
        for item in (
            _resource(),
            _resource(
                "/dhwCircuits/dhw1/reduceTempOnAlarm",
                "off",
                ("off", "on"),
            ),
            _resource("/system/awayMode/enabled", "off", ("off", "on")),
        )
    }

    descriptions = build_switch_descriptions(resources)

    assert len(descriptions) == 3
    assert {item.translation_key for item in descriptions} == {
        "extra_hot_water",
        "reduce_temperature_on_alarm",
        "away_mode",
    }


def test_switch_state_identity_and_device(hass: HomeAssistant) -> None:
    entity = _switch(hass)

    assert entity.available
    assert not entity.is_on
    assert entity.entity_description.entity_registry_enabled_default
    assert entity.name == "Hot water 1 \N{EN DASH} Extra hot water"
    assert entity.suggested_object_id == entity.name
    assert entity.unique_id == "gateway-one:dhwCircuits:dhw1:charge:control"
    assert device_info_dict(entity.device_info)["identifiers"] == {
        (DOMAIN, "gateway-one")
    }


def test_unreleased_or_incomplete_switch_is_not_exposed() -> None:
    invalid = (
        _resource(path="/gateway/tosAccepted"),
        _resource(writable=False),
        _resource(allowed_values=("start",)),
    )

    assert all(build_switch_descriptions({item.path: item}) == () for item in invalid)


def test_switch_becomes_unavailable_when_stale(hass: HomeAssistant) -> None:
    entity = _switch(hass)
    current = entity.coordinator.data[PATH]
    entity.coordinator.data[PATH] = ResourceSnapshot(
        current.resource,
        True,
        current.last_success,
        freshness=Freshness.STALE,
    )

    assert not entity.available


async def test_switch_calls_confirmed_coordinator_write(hass: HomeAssistant) -> None:
    entity = _switch(hass)
    writer = AsyncMock()
    entity.coordinator.async_write_control = writer

    await entity.async_turn_on()
    await entity.async_turn_off()

    assert [call.args[:2] for call in writer.await_args_list] == [
        (PATH, "start"),
        (PATH, "stop"),
    ]
    assert all(
        call.args[2] is entity.entity_description.write_policy
        for call in writer.await_args_list
    )


async def test_platform_adds_switches(hass: HomeAssistant) -> None:
    entity = _switch(hass)
    entry = SimpleNamespace(
        async_on_unload=Mock(),
        runtime_data=SimpleNamespace(bacon=None, coordinators=(entity.coordinator,)),
    )
    added: list[BoschBuderusSwitch] = []

    await async_setup_entry(hass, entry, added.extend)
    # Every unload callback, as a config entry runs them: removing the
    # listeners also stops the coordinator's refresh timer.
    for call in entry.async_on_unload.call_args_list:
        call.args[0]()

    assert len(added) == 1
    assert entity.coordinator._unsub_refresh is None


# P09.3: a combination boiler starts extra hot water with one hour.
DURATION = "/dhwCircuits/dhw1/chargeDuration"
KIND = "/dhwCircuits/dhw1/dhwType"


def _duration(
    value: float = 30, minimum: float = 15, maximum: float = 240, *, writable=True
) -> Resource:
    return Resource(
        path=DURATION,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit="mins",
            minimum=minimum,
            maximum=maximum,
            writable=writable,
        ),
    )


def _kind(value: str) -> Resource:
    return Resource(
        path=KIND,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )


def _charge_switch(hass: HomeAssistant, *extra: Resource):
    gateway = ContractGateway(_resource(), *extra)
    coordinator = contract_coordinator(hass, gateway)
    (description,) = (
        item
        for item in build_switch_descriptions(gateway.state)
        if item.resource_path == PATH
    )
    switch = BoschBuderusSwitch(coordinator, description)
    switch.hass = hass
    return gateway, coordinator, switch


def _sent(gateway: ContractGateway) -> list[tuple[str, object]]:
    return [(item.path, item.value) for item in gateway.sent]


async def test_a_combination_boiler_sets_one_hour_before_the_start(
    hass: HomeAssistant,
) -> None:
    gateway, coordinator, switch = _charge_switch(hass, _kind("COMBI"), _duration())
    await switch.async_turn_on()
    assert _sent(gateway) == [(DURATION, 60.0), (PATH, "start")]
    # Each write read back on its own.
    assert gateway.read_back_count(DURATION) >= 1
    assert gateway.read_back_count(PATH) >= 1
    assert coordinator.data[DURATION].resource.value == 60
    assert coordinator.data[PATH].resource.value == "start"
    # Switching off is unchanged.
    await switch.async_turn_off()
    assert _sent(gateway)[-1] == (PATH, "stop")
    assert gateway.write_count("PUT", DURATION) == 1


@pytest.mark.parametrize(
    "extra",
    [
        # No duration, one not writable, 60 outside its limits.
        (_kind("COMBI"),),
        (_kind("COMBI"), _duration(writable=False)),
        (_kind("COMBI"), _duration(90, minimum=90, maximum=240)),
        (_kind("COMBI"), _duration(15, minimum=15, maximum=45)),
        # A cylinder, a layered cylinder, a storage combination boiler and
        # no type.
        (_kind("CYL"), _duration()),
        (_kind("SLS"), _duration()),
        (_kind("STORAGE_COMBI"), _duration()),
        (_duration(),),
    ],
)
async def test_otherwise_only_the_start_is_written(hass: HomeAssistant, extra) -> None:
    gateway, _coordinator, switch = _charge_switch(hass, *extra)
    await switch.async_turn_on()
    assert _sent(gateway) == [(PATH, "start")]


@pytest.mark.parametrize("spelling", ["combi", "Combi", " COMBI "])
async def test_the_combination_boiler_of_the_water_heater_in_any_spelling(
    hass: HomeAssistant, spelling
) -> None:
    """X94: the same kind the water heater shows (``hot_water_type``)."""
    gateway, _coordinator, switch = _charge_switch(hass, _kind(spelling), _duration())
    await switch.async_turn_on()
    assert _sent(gateway) == [(DURATION, 60.0), (PATH, "start")]


async def test_a_fresh_water_station_is_no_combination_boiler(
    hass: HomeAssistant,
) -> None:
    """The first circuit with a component at place 42 is a fresh water
    station for the water heater, whatever its type says; so here."""
    from tests.test_pointt_water_heater import system_info

    gateway, _coordinator, switch = _charge_switch(
        hass, _kind("COMBI"), _duration(), system_info(42)
    )
    await switch.async_turn_on()
    assert _sent(gateway) == [(PATH, "start")]


async def test_a_duration_already_at_one_hour_is_not_written_again(
    hass: HomeAssistant,
) -> None:
    gateway, _coordinator, switch = _charge_switch(hass, _kind("COMBI"), _duration(60))
    await switch.async_turn_on()
    assert _sent(gateway) == [(PATH, "start")]


@pytest.mark.parametrize("status", REFUSED_STATUSES)
async def test_a_refused_duration_starts_nothing(hass: HomeAssistant, status) -> None:
    gateway, coordinator, switch = _charge_switch(hass, _kind("COMBI"), _duration())
    gateway.fail_next_write(status, path=DURATION)
    with pytest.raises(HomeAssistantError):
        await switch.async_turn_on()
    assert _sent(gateway) == [(DURATION, 60.0)]
    assert gateway.read_back_count() == 0
    assert coordinator.data[PATH].resource.value == "stop"


async def test_an_unconfirmed_duration_starts_nothing(hass: HomeAssistant) -> None:
    gateway, _coordinator, switch = _charge_switch(hass, _kind("COMBI"), _duration())
    # The gateway keeps showing the duration from before.
    gateway.read_back(DEVIATING)
    with pytest.raises(HomeAssistantError) as failure:
        await switch.async_turn_on()
    assert failure.value.translation_key == "write_not_confirmed"
    assert _sent(gateway) == [(DURATION, 60.0)]
    assert gateway.write_count("PUT", PATH) == 0


async def test_the_dialog_sets_one_hour_before_the_start(hass: HomeAssistant) -> None:
    options, coordinator, _, _ = await flow(hass)
    for resource in (_resource(), _kind("COMBI"), _duration()):
        coordinator.resources[resource.path] = resource
        coordinator.data[resource.path] = ResourceSnapshot(
            resource, True, datetime.now(UTC)
        )
    service = coordinator._write_service
    order: list[tuple[str, object]] = []
    service.async_write_number.side_effect = _recorded(
        order, service.async_write_number.side_effect
    )
    service.async_write_enum.side_effect = _recorded(
        order, service.async_write_enum.side_effect
    )
    options._control_displayed = None
    await options.async_step_operate()
    result = await options.async_step_operate(
        {"controls": {"changes": {PATH: "start"}, "active": "hot_water"}}
    )
    assert not result.get("errors")
    assert order == [(DURATION, 60.0), (PATH, "start")]
    # A duration entered with the switch is written as entered.
    order.clear()
    coordinator.data[PATH] = ResourceSnapshot(_resource(), True, datetime.now(UTC))
    coordinator.data[DURATION] = ResourceSnapshot(_duration(), True, datetime.now(UTC))
    options._control_displayed = None
    await options.async_step_operate()
    result = await options.async_step_operate(
        {
            "controls": {
                "changes": {PATH: "start", DURATION: 45},
                "active": "hot_water",
            }
        }
    )
    assert not result.get("errors")
    assert order == [(DURATION, 45), (PATH, "start")]


def _recorded(order: list[tuple[str, object]], write):
    async def recorded(gateway, resource, value, policy, **kwargs):
        order.append((resource.path, value))
        return await write(gateway, resource, value, policy, **kwargs)

    return recorded
