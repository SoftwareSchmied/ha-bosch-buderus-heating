"""The reading right after a confirmed change of an air conditioner: without
an answer it is no outage, the next regular cycle reads the values."""

from time import monotonic

import pytest

from custom_components.bosch_buderus_heating.aircon import FOLLOW_UP_WINDOW_SECONDS
from custom_components.bosch_buderus_heating.aircon_policies import (
    POLL_PATHS,
    SETPOINT_POLICY,
    TEMPERATURE_SETPOINT,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    RateLimited,
    RequestTimeout,
    ResourceForbidden,
    ServiceUnavailable,
)
from tests.aircon_helpers import (  # noqa: F401
    FakeUnit,
    aircon_cleanup,
    make_coordinator,
)


class AfterWrite(FakeUnit):
    """A unit that stops answering its cycles once a change was sent; the
    read-back of the change itself still answers."""

    def __init__(self, failure):
        super().__init__()
        self.failure = failure
        self.armed = False
        self.cycles = 0

    async def put_resource_value(self, gateway_id, path, value):
        await super().put_resource_value(gateway_id, path, value)
        self.armed = True

    async def get_resources_bulk(self, gateway_id, paths, **kwargs):
        if self.armed and set(POLL_PATHS) <= set(paths):
            self.cycles += 1
            if isinstance(self.failure, BaseException):
                self.bulk_error = self.failure
            else:
                for path in paths:
                    self.status[path] = self.failure
        return await super().get_resources_bulk(gateway_id, paths, **kwargs)


NO_ANSWER = [
    pytest.param(ServiceUnavailable(503), id="503"),
    pytest.param(RequestTimeout("synthetic"), id="timeout"),
    pytest.param(503, id="every reading 503"),
    pytest.param(500, id="every reading 500"),
]


@pytest.mark.parametrize("failure", NO_ANSWER)
async def test_a_failed_reading_after_a_change_is_no_outage(hass, failure):
    unit = AfterWrite(failure)
    coordinator, _, _ = await make_coordinator(hass, unit)
    error = coordinator.error
    result = await coordinator.async_write(TEMPERATURE_SETPOINT, 24, SETPOINT_POLICY)
    assert result.value == 24.0
    # The change asked for one cycle; it got no answer.
    assert unit.cycles == 1
    assert coordinator.last_update_success
    assert coordinator.current()
    assert coordinator.value(TEMPERATURE_SETPOINT) == 24.0
    assert coordinator.error == error
    assert coordinator._follow_up_due is None
    # Counter-check: the next regular cycle without an answer is an outage.
    await coordinator.async_refresh()
    assert unit.cycles == 2
    assert not coordinator.last_update_success


@pytest.mark.parametrize("failure", NO_ANSWER)
async def test_the_next_cycle_reads_the_values_again(hass, failure):
    unit = AfterWrite(failure)
    coordinator, _, _ = await make_coordinator(hass, unit)
    await coordinator.async_write(TEMPERATURE_SETPOINT, 24, SETPOINT_POLICY)
    assert coordinator.last_update_success
    unit.armed = False
    unit.bulk_error = None
    unit.status.clear()
    unit.set(TEMPERATURE_SETPOINT, value=23.0)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert coordinator.value(TEMPERATURE_SETPOINT) == 23.0


@pytest.mark.parametrize(
    "failure",
    [
        pytest.param(ResourceForbidden("/airConditioning", 403), id="refused"),
        pytest.param(RateLimited(30), id="rate limit"),
        pytest.param(403, id="every reading 403"),
        pytest.param(429, id="every reading 429"),
    ],
)
async def test_a_refusal_after_a_change_keeps_its_rules(hass, failure):
    unit = AfterWrite(failure)
    coordinator, _, _ = await make_coordinator(hass, unit)
    await coordinator.async_write(TEMPERATURE_SETPOINT, 24, SETPOINT_POLICY)
    assert unit.cycles == 1
    assert not coordinator.last_update_success


async def test_a_late_cycle_after_a_change_is_a_regular_one(hass):
    """The rule holds only for the cycle the change asked for; a request
    left over from long ago makes no later cycle a follow-up."""
    coordinator, unit, _ = await make_coordinator(hass)
    coordinator._follow_up_due = monotonic() - FOLLOW_UP_WINDOW_SECONDS - 1
    unit.bulk_error = ServiceUnavailable(503)
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator._follow_up_due is None


async def test_a_regular_cycle_without_an_answer_stays_an_outage(hass):
    coordinator, unit, _ = await make_coordinator(hass)
    unit.bulk_error = ServiceUnavailable(503)
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
