"""Write paths and availability agree (X66, X72, X93), on real cycles.

The cycles run through the coordinator's own refresh on the anonymized cloud
inventory of a K40 heat pump with a simulated clock (the harness of
``test_cloud_outages_plant``). The changes go through the entities and the
real write transaction; only the cloud's answers are scripted.
"""

from __future__ import annotations

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from homeassistant.components.climate import ClimateEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating.cloud_hold import GRACE_CYCLES
from custom_components.bosch_buderus_heating.coordinator import Freshness
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.number import (
    BoschBuderusNumber,
    build_number_descriptions,
)
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ServiceUnavailable,
    SignInUnavailable,
)
from custom_components.bosch_buderus_heating.select import (
    BoschBuderusSelect,
    build_select_descriptions,
)
from custom_components.bosch_buderus_heating.switch import (
    BoschBuderusSwitch,
    build_switch_descriptions,
)
from custom_components.bosch_buderus_heating.writes import WriteService, context_of
from tests.test_cloud_outages_plant import INTERVAL, Cloud, _plant, _refresh
from tests.test_cloud_polling_plan import Clock

DHW_MODE = "/dhwCircuits/dhw1/operationMode"
DHW_LEVEL = "/dhwCircuits/dhw1/temperatureLevels/high"
BOOST = "/heatingCircuits/hc1/boostMode"
CONTROL_TYPE = "/heatingCircuits/hc1/controlType"


class Gateway:
    """The PUT side of the scripted cloud: applies a value now, later or
    never, or fails the request."""

    def __init__(self, coordinator, cloud: Cloud) -> None:
        self.cloud = cloud
        self.puts: list[tuple[str, object]] = []
        self.apply = True
        self.error: Exception | None = None
        self.answer: Resource | None = None
        coordinator.client.put_resource_value.side_effect = self.put
        # The read-back without real waiting; three reads as on the cloud.
        coordinator._write_service = WriteService(
            coordinator.client, sleep=AsyncMock(), read_back_delay=0
        )
        coordinator.room_controller_checked = True

    async def put(self, gateway: str, path: str, value: object) -> Resource | None:
        self.puts.append((path, value))
        if self.apply:
            self.cloud.resources[path] = replace(
                self.cloud.resources[path], value=value
            )
        if self.error is not None:
            raise self.error
        return self.answer

    def apply_late(self, path: str, value: object) -> None:
        self.cloud.resources[path] = replace(self.cloud.resources[path], value=value)


def _all_due(coordinator, clock: Clock) -> None:
    for group in coordinator._poll_intervals:
        coordinator._next_update[group] = clock.now


async def _cycle(coordinator, clock: Clock, *, all_due: bool = False) -> float:
    """The next cycle one interval later; returns its start."""
    clock.now += INTERVAL
    start = clock.now
    if all_due:
        _all_due(coordinator, clock)
    await _refresh(coordinator)
    assert coordinator.last_update_success
    return start


def _select(hass, coordinator, path: str) -> BoschBuderusSelect:
    description = next(
        item
        for item in build_select_descriptions(
            coordinator.resources, context_of(coordinator)
        )
        if item.resource_path == path
    )
    entity = BoschBuderusSelect(coordinator, description)
    entity.hass = hass
    return entity


def _number(hass, coordinator, path: str) -> BoschBuderusNumber:
    description = next(
        item
        for item in build_number_descriptions(
            coordinator.resources, context_of(coordinator)
        )
        if item.resource_path == path
    )
    entity = BoschBuderusNumber(coordinator, description)
    entity.hass = hass
    return entity


def _switch(hass, coordinator, path: str) -> BoschBuderusSwitch:
    description = next(
        item
        for item in build_switch_descriptions(
            coordinator.resources, context_of(coordinator)
        )
        if item.resource_path == path
    )
    entity = BoschBuderusSwitch(coordinator, description)
    entity.hass = hass
    return entity


def _other_option(entity: BoschBuderusSelect) -> str:
    return next(option for option in entity.options if option != entity.current_option)


# ------------------------------------------- X66: read soon after any write


async def test_an_unconfirmed_write_is_read_again_with_the_next_cycle(
    hass: HomeAssistant,
) -> None:
    """A K40 answers the PUT with HTTP 500 and applies it only after the
    read-back: the next cycle reads its path although its group is not due.
    I194: until then the select stays available with its last option,
    marked as awaiting confirmation (before: unavailable)."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        gateway = Gateway(coordinator, cloud)
        await _cycle(coordinator, clock)
        control = await _cycle(coordinator, clock)
        # The hot water mode is not read every minute.
        assert not cloud.read_in(control, DHW_MODE)
        entity = _select(hass, coordinator, DHW_MODE)
        assert entity.available
        option = _other_option(entity)
        raw = entity._options_map[option]
        gateway.apply = False
        gateway.error = ServiceUnavailable(500)

        with pytest.raises(HomeAssistantError) as raised:
            await entity.async_select_option(option)

        assert raised.value.translation_key == "write_not_confirmed"
        assert gateway.puts == [(DHW_MODE, raw)]
        # I194: the last option stays shown, awaiting confirmation; the stored
        # reading is not current (C33).
        assert entity.available and entity.current_option != option
        assert entity.extra_state_attributes == {"awaiting_confirmation": True}
        assert coordinator.data[DHW_MODE].freshness is Freshness.STALE
        gateway.apply_late(DHW_MODE, raw)
        start = await _cycle(coordinator, clock)
        assert cloud.read_in(start, DHW_MODE)
        assert entity.available
        assert entity.current_option == option
        assert entity.extra_state_attributes is None
        trace = coordinator.write_traces.as_dict()["recent"][-1]
        assert trace["late_check"] == "late_confirmed"
        # Nothing was sent again.
        assert gateway.puts == [(DHW_MODE, raw)]
        await coordinator.async_shutdown()


async def test_a_refused_write_reads_nothing_soon(hass: HomeAssistant) -> None:
    """A write refused before sending changes nothing and asks for no read."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        gateway = Gateway(coordinator, cloud)
        await _cycle(coordinator, clock)
        entity = _select(hass, coordinator, DHW_MODE)
        option = _other_option(entity)
        cloud.get_status = 503  # the live read before the PUT fails
        cloud.all_status = 503
        with pytest.raises(HomeAssistantError):
            await entity.async_select_option(option)
        cloud.get_status = cloud.all_status = None
        assert gateway.puts == []
        assert DHW_MODE not in coordinator._urgent_reads


# ------------------------------------- X72: a request that never left


@pytest.mark.parametrize(
    "error", [ServiceUnavailable(request_sent=False), SignInUnavailable()]
)
async def test_a_request_that_never_left_is_reported_as_not_sent(
    hass: HomeAssistant, error: Exception
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        gateway = Gateway(coordinator, cloud)
        await _cycle(coordinator, clock)
        entity = _select(hass, coordinator, DHW_MODE)
        option = _other_option(entity)
        before = entity.current_option
        gateway.apply = False
        gateway.error = error
        gets = len(cloud.gets)

        with pytest.raises(HomeAssistantError) as raised:
            await entity.async_select_option(option)

        assert raised.value.translation_key == "write_not_sent"
        assert len(gateway.puts) == 1
        # Nothing is read back; the reading stays current and operable.
        assert len(cloud.gets) == gets
        snapshot = coordinator.data[DHW_MODE]
        assert snapshot.available and snapshot.freshness is Freshness.FRESH
        assert entity.available and entity.current_option == before
        assert DHW_MODE not in coordinator._urgent_reads


# ------------------------------- X72: a held reading is written as shown


async def _hold_once(coordinator, cloud: Cloud, clock: Clock, path: str) -> None:
    """A cycle in which only ``path`` gets no answer (a gateway timeout in
    the batch and in its single read)."""
    cloud.failing[path] = 504
    cloud.get_status = 504
    await _cycle(coordinator, clock, all_due=True)
    del cloud.failing[path]
    cloud.get_status = None


async def _hold(coordinator, cloud: Cloud, clock: Clock, path: str) -> None:
    await _hold_once(coordinator, cloud, clock, path)
    snapshot = coordinator.data[path]
    assert not snapshot.available and snapshot.consecutive_failures == 1


async def test_a_number_held_over_a_missed_reading_writes(hass: HomeAssistant) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        gateway = Gateway(coordinator, cloud)
        await _cycle(coordinator, clock)
        entity = _number(hass, coordinator, DHW_LEVEL)
        await _hold(coordinator, cloud, clock, DHW_LEVEL)
        assert entity.available
        shown = entity.native_value
        assert shown is not None
        target = shown - 1 if shown - 1 >= entity.native_min_value else shown + 1

        await entity.async_set_native_value(target)

        assert gateway.puts == [(DHW_LEVEL, target)]
        assert entity.available and entity.native_value == target


async def test_a_reading_missed_longer_than_the_hold_refuses_like_its_entity(
    hass: HomeAssistant,
) -> None:
    """After more than ``GRACE_CYCLES`` missed readings in a row the number
    is unavailable, and a change sends nothing either."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        gateway = Gateway(coordinator, cloud)
        await _cycle(coordinator, clock)
        entity = _number(hass, coordinator, DHW_LEVEL)
        shown = entity.native_value
        assert shown is not None
        for _ in range(GRACE_CYCLES + 1):
            # Past the pause of a reading without an answer (15 minutes).
            clock.now += 15 * 60
            await _hold_once(coordinator, cloud, clock, DHW_LEVEL)
        assert coordinator.data[DHW_LEVEL].consecutive_failures > GRACE_CYCLES
        assert not entity.available
        with pytest.raises(ServiceValidationError):
            await entity.async_set_native_value(shown + 1)
        assert gateway.puts == []


async def test_a_held_number_whose_live_read_fails_sends_nothing(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        gateway = Gateway(coordinator, cloud)
        await _cycle(coordinator, clock)
        entity = _number(hass, coordinator, DHW_LEVEL)
        await _hold(coordinator, cloud, clock, DHW_LEVEL)
        shown = entity.native_value
        assert shown is not None
        cloud.failing[DHW_LEVEL] = 504
        cloud.get_status = 504

        with pytest.raises(HomeAssistantError):
            await entity.async_set_native_value(shown + 1)

        assert gateway.puts == []


async def test_a_reading_answered_with_an_error_still_refuses(
    hass: HomeAssistant,
) -> None:
    """An explicit answer for the reading (403) is no blip: the number is
    unavailable and a change sends nothing."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        gateway = Gateway(coordinator, cloud)
        await _cycle(coordinator, clock)
        entity = _number(hass, coordinator, DHW_LEVEL)
        shown = entity.native_value
        assert shown is not None
        cloud.failing[DHW_LEVEL] = 403
        await _cycle(coordinator, clock, all_due=True)
        del cloud.failing[DHW_LEVEL]
        assert not entity.available
        with pytest.raises(ServiceValidationError):
            await entity.async_set_native_value(shown + 1)
        assert gateway.puts == []


# ------------------------- X72: the circuit switches read their guards again


async def test_the_boost_switch_refuses_without_a_current_control_type(
    hass: HomeAssistant,
) -> None:
    """The control type of the circuit was answered with an error: the boost
    switch sends nothing, as the number, the select and the dialog."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        gateway = Gateway(coordinator, cloud)
        await _cycle(coordinator, clock)
        entity = _switch(hass, coordinator, BOOST)
        cloud.failing[CONTROL_TYPE] = 403
        await _cycle(coordinator, clock, all_due=True)
        del cloud.failing[CONTROL_TYPE]
        # The switch shows that it cannot be changed now, as its write.
        assert not entity.available
        with pytest.raises(ServiceValidationError):
            await (entity.async_turn_off() if entity.is_on else entity.async_turn_on())
        assert gateway.puts == []


async def test_the_boost_switch_refuses_a_control_type_changed_on_the_gateway(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        gateway = Gateway(coordinator, cloud)
        await _cycle(coordinator, clock)
        entity = _switch(hass, coordinator, BOOST)
        resource = cloud.resources[CONTROL_TYPE]
        other = next(
            value
            for value in resource.metadata.allowed_values
            if value != resource.value
        )
        cloud.resources[CONTROL_TYPE] = replace(resource, value=other)
        with pytest.raises(ServiceValidationError):
            await (entity.async_turn_off() if entity.is_on else entity.async_turn_on())
        assert gateway.puts == []
        # The changed control type is shown at once.
        assert coordinator.data[CONTROL_TYPE].resource.value == other


async def test_the_boost_switch_writes_with_a_held_control_type(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        gateway = Gateway(coordinator, cloud)
        await _cycle(coordinator, clock)
        entity = _switch(hass, coordinator, BOOST)
        await _hold(coordinator, cloud, clock, CONTROL_TYPE)
        assert entity.available
        value = (
            entity.entity_description.off_value
            if entity.is_on
            else entity.entity_description.on_value
        )
        await (entity.async_turn_off() if entity.is_on else entity.async_turn_on())
        assert gateway.puts == [(BOOST, value)]
        # The guard and the switch were read live in one request first.
        assert set(cloud.batches[-1][1]) == {CONTROL_TYPE, BOOST}


async def test_the_boost_preset_follows_the_boost_switch_without_a_control_type(
    hass: HomeAssistant,
) -> None:
    """X94.3 with X72: while the boost switch cannot be changed for want of a
    current control type, the climate offers no boost preset either; once the
    control type answers again, it does."""
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        gateway = Gateway(coordinator, cloud)
        await _cycle(coordinator, clock)
        climate = HeatingCircuitClimate(coordinator, "/heatingCircuits/hc1")
        climate.hass = hass
        switch = _switch(hass, coordinator, BOOST)
        assert switch.available
        assert climate.preset_modes == ["none", "boost"]
        cloud.failing[CONTROL_TYPE] = 403
        await _cycle(coordinator, clock, all_due=True)
        assert not switch.available
        assert climate.preset_modes is None and climate.preset_mode is None
        assert not climate.supported_features & ClimateEntityFeature.PRESET_MODE
        del cloud.failing[CONTROL_TYPE]
        await _cycle(coordinator, clock, all_due=True)
        assert switch.available
        assert climate.preset_modes == ["none", "boost"]
        assert gateway.puts == []


# ---------------------------------------------- X72: the number's policy


async def test_a_number_whose_policy_changed_is_unavailable(
    hass: HomeAssistant,
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        Gateway(coordinator, cloud)
        await _cycle(coordinator, clock)
        entity = _number(hass, coordinator, DHW_LEVEL)
        assert entity.available
        # The path assesses to another policy now (a room controller's
        # contract, for example): every write would be refused.
        policy = entity.entity_description.write_policy
        entity.entity_description = replace(
            entity.entity_description, write_policy=replace(policy, step=0.5)
        )
        assert not entity.available


# ---------------------------------- X93: the answer of the PUT decides nothing


@pytest.mark.parametrize("answer", ["empty", "old"])
async def test_a_success_answer_without_the_value_is_read_back(
    hass: HomeAssistant, answer: str
) -> None:
    clock = Clock()
    with _plant(hass, clock) as (coordinator, cloud):
        gateway = Gateway(coordinator, cloud)
        await _cycle(coordinator, clock)
        entity = _select(hass, coordinator, DHW_MODE)
        option = _other_option(entity)
        raw = entity._options_map[option]
        current = cloud.resources[DHW_MODE]
        gateway.answer = Resource(DHW_MODE) if answer == "empty" else current

        await entity.async_select_option(option)

        assert gateway.puts == [(DHW_MODE, raw)]
        assert entity.available and entity.current_option == option
