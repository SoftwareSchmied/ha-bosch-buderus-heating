"""L-26: a circuit fitted while running is found without a restart.

The circuit lists are read once an hour; a new entry plans one bounded
search of the system (like a requested one). The cloud part runs through the
managed entry with the real PointT client against a synthetic cloud.
"""

from __future__ import annotations

import asyncio
import functools
import logging
from time import monotonic

import pytest

from custom_components.bosch_buderus_heating.circuit_watch import (
    CIRCUIT_LIST_PATHS,
    MINIMUM_SPACING,
    CircuitWatch,
    circuit_entries,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.pointt import Resource
from custom_components.bosch_buderus_heating.pointt.models import ResourceReference
from custom_components.bosch_buderus_heating.resource_catalog import (
    PollGroup,
    poll_group,
)
from tests.test_managed_pointt import TEMP, Backend, eventually, running, source_for

HEAT = "000123"
NEW = "/heatingCircuits/hc3/manualRoomSetpoint"


def bounded(test):
    """Fail within 90 s instead of hanging."""

    @functools.wraps(test)
    async def run(*args, **kwargs):
        async with asyncio.timeout(90):
            await test(*args, **kwargs)

    return run


def listing(path: str, *entries: str) -> Resource:
    return Resource(
        path, references=tuple(ResourceReference(f"{path}/{e}") for e in entries)
    )


class FittedBackend(Backend):
    """A plant that gains a heating circuit (or loses one) while running."""

    def __init__(self):
        super().__init__()
        self.circuits = ["hc2"]

    def resource(self, gateway, path):
        if path == "/heatingCircuits":
            return {
                "references": [{"id": f"/heatingCircuits/{c}"} for c in self.circuits]
            }
        if path == "/heatingCircuits/hc3" and "hc3" in self.circuits:
            return {"references": [{"id": NEW}]}
        if path == NEW and "hc3" in self.circuits:
            return {
                "id": NEW,
                "type": "floatValue",
                "value": 19.5,
                "minValue": 5,
                "maxValue": 30,
                "stepSize": 0.5,
                "unitOfMeasure": "C",
                "writeable": True,
            }
        return super().resource(gateway, path)


async def cycle(coordinator):
    coordinator._next_update = dict.fromkeys(coordinator._poll_intervals, 0)
    await coordinator.async_refresh()


def list_reads(backend, start):
    return [
        call
        for call in backend.calls[start:]
        if call[0] == "bulk" and "/heatingCircuits" in call[2]
    ]


@pytest.fixture
def loaded_integration(hass):
    hass.config.components.add(DOMAIN)


@pytest.mark.parametrize("path", CIRCUIT_LIST_PATHS)
def test_the_circuit_lists_are_read_once_an_hour(path: str) -> None:
    assert poll_group(listing(path, "x1")) is PollGroup.HOURLY
    assert poll_group(listing(path, "x1"), icom=True) is PollGroup.HOURLY


def test_an_empty_heating_list_keeps_its_group() -> None:
    assert poll_group(Resource("/heatingCircuits")) is not PollGroup.HOURLY


def test_the_entries_of_the_lists() -> None:
    resources = {
        "/heatingCircuits": listing("/heatingCircuits", "hc1", "hc2"),
        "/dhwCircuits": Resource(
            "/dhwCircuits",
            references=(
                ResourceReference("/dhwCircuits/dhw1"),
                # Deeper or foreign references are no entry of the list.
                ResourceReference("/dhwCircuits/dhw1/operationMode"),
                ResourceReference("/heatingCircuits/hc9"),
            ),
        ),
        "/solarCircuits": listing("/solarCircuits", *(f"sc{i}" for i in range(65))),
    }
    assert circuit_entries(resources) == {
        "/heatingCircuits": frozenset({"/heatingCircuits/hc1", "/heatingCircuits/hc2"}),
        "/dhwCircuits": frozenset({"/dhwCircuits/dhw1"}),
    }


def test_only_a_new_entry_of_a_known_list_plans_a_search(caplog) -> None:
    watch = CircuitWatch()
    first = {"/heatingCircuits": frozenset({"/heatingCircuits/hc1"})}
    assert watch.observe(first) is False  # the first reading only remembers
    assert watch.observe({"/dhwCircuits": frozenset({"/dhwCircuits/dhw1"})}) is False
    assert not watch.may_plan(0.0)
    # A removed entry plans nothing.
    assert watch.observe({"/heatingCircuits": frozenset()}) is False
    with caplog.at_level(logging.INFO):
        assert watch.observe(first) is True
    assert "New circuits reported while running" in caplog.text
    assert watch.changes == 1 and watch.may_plan(0.0)
    watch.planned(100.0)
    assert not watch.may_plan(100.0)
    # A further new entry waits for the spacing.
    assert watch.observe(
        {
            "/heatingCircuits": frozenset(
                {"/heatingCircuits/hc1", "/heatingCircuits/hc2"}
            )
        }
    )
    assert not watch.may_plan(100.0 + MINIMUM_SPACING - 1)
    assert watch.may_plan(100.0 + MINIMUM_SPACING)
    # What a discovery read is known, never a change.
    watch.remember({"/solarCircuits": frozenset({"/solarCircuits/sc1"})})
    assert watch.observe({"/solarCircuits": frozenset({"/solarCircuits/sc1"})}) is False


@pytest.mark.usefixtures("socket_enabled", "enable_custom_integrations")
@bounded
async def test_a_fitted_circuit_is_found_with_one_search(
    hass, loaded_integration
) -> None:
    backend = FittedBackend()
    async with running(hass, backend) as (_, _, owner, _):
        await eventually(lambda: source_for(owner, HEAT) is not None)
        coordinator = source_for(owner, HEAT)
        await eventually(lambda: TEMP in coordinator.resources)
        await cycle(coordinator)
        assert (
            coordinator._poll_group(coordinator.resources["/heatingCircuits"])
            is PollGroup.HOURLY
        )
        assert coordinator.rescan_result is None
        backend.circuits = ["hc2", "hc3"]
        start = len(backend.calls)
        await cycle(coordinator)  # the hourly read shows the new circuit
        assert list_reads(backend, start)
        assert coordinator.rescan_result == "planned"
        assert NEW not in coordinator.resources
        await cycle(coordinator)  # the one search
        assert coordinator.rescan_result == "success"
        assert NEW in coordinator.resources
        assert TEMP in coordinator.resources
        assert coordinator.circuit_watch.pending is False
        # The search read the lists itself: the next cycles poll normally.
        await cycle(coordinator)
        await cycle(coordinator)
        assert coordinator.rescan_state() == "ready"
        assert coordinator.circuit_watch.changes == 1


@pytest.mark.usefixtures("socket_enabled", "enable_custom_integrations")
@bounded
async def test_a_removed_circuit_plans_nothing(hass, loaded_integration) -> None:
    backend = FittedBackend()
    backend.circuits = ["hc2", "hc3"]
    async with running(hass, backend) as (_, _, owner, _):
        await eventually(lambda: source_for(owner, HEAT) is not None)
        coordinator = source_for(owner, HEAT)
        await eventually(lambda: NEW in coordinator.resources)
        await cycle(coordinator)
        backend.circuits = ["hc2"]
        await cycle(coordinator)
        await cycle(coordinator)
        assert coordinator.rescan_result is None
        assert coordinator.circuit_watch.pending is False


@pytest.mark.usefixtures("socket_enabled", "enable_custom_integrations")
@bounded
async def test_a_pause_holds_the_search_until_it_ends(hass, loaded_integration) -> None:
    backend = FittedBackend()
    async with running(hass, backend) as (_, _, owner, _):
        await eventually(lambda: source_for(owner, HEAT) is not None)
        coordinator = source_for(owner, HEAT)
        await eventually(lambda: TEMP in coordinator.resources)
        await cycle(coordinator)
        backend.circuits = ["hc2", "hc3"]
        # The list showed a new circuit while a protection pause holds.
        coordinator._circuit_open_until = monotonic() + 600
        coordinator._watch_circuits({}, discovery_cycle=False)
        assert coordinator.circuit_watch.pending is False  # nothing new read
        coordinator.circuit_watch.pending = True
        coordinator._watch_circuits({}, discovery_cycle=False)
        assert coordinator.rescan_result is None  # paused: kept for later
        assert coordinator.circuit_watch.pending is True
        coordinator._circuit_open_until = 0.0
        coordinator._watch_circuits({}, discovery_cycle=False)
        assert coordinator.rescan_result == "planned"
        assert coordinator.circuit_watch.pending is False
        await cycle(coordinator)
        assert NEW in coordinator.resources
