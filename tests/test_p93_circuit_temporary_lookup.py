"""P93: the temporary setpoint of a heating circuit follows its mode.

Some controllers (reported for a K40) answer a heating circuit's
``temporaryRoomSetpoint`` only in the mode ``auto`` and "not found" (404)
in ``manual``; the manual setpoint the other way round. A start in manual
therefore did not find the temporary setpoint, and the climate offered no
target in auto until the next start. After a change to auto (made here or in
the app) it is now read once (GET only), within a budget.

Real cycles of the real coordinator and write service on a simulated gateway
(``tests.helpers.write_contract``); every value is synthetic. Nothing here
confirms behaviour on a real device.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from time import monotonic
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.climate.const import ClimateEntityFeature, HVACMode
from homeassistant.exceptions import ServiceNotSupported

from custom_components.bosch_buderus_heating.circuit_temporary_lookup import (
    LOOKUP_DELAYS,
    LOOKUPS_PER_TARGET,
    circuit_temporary_path,
    is_circuit_temporary,
    target_mode,
)
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
    HeatingCircuitTemporaryClearButton,
    clear_button_descriptions,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    ResourceNotFound,
)
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from custom_components.bosch_buderus_heating.write_policies import context_of
from custom_components.bosch_buderus_heating.writes import RRC_CONTEXT
from tests.helpers.write_contract import (
    ContractGateway,
    contract_coordinator,
    write_error,
)
from tests.test_heating_climate_cooling import MANUAL, MODE, ROOT, TEMPORARY, readings
from tests.test_heating_controls import scalar
from tests.test_x60_value_shapes import add_climate

SLEEP = "custom_components.bosch_buderus_heating.coordinator.asyncio.sleep"
CLOCK = "custom_components.bosch_buderus_heating.coordinator.monotonic"
TARGET_FEATURE = ClimateEntityFeature.TARGET_TEMPERATURE
HEATING = {"su_wi": "forced", "heat_cool": "heat", "cooling": None}


class ModeBoundGateway(ContractGateway):
    """Answers like the reported controller: the temporary setpoint only in
    auto, the manual setpoint only outside auto (both 404 otherwise).

    ``offers_temporary`` false: a circuit without a temporary setpoint in
    any mode."""

    def __init__(self, *items, offers_temporary: bool = True) -> None:
        super().__init__(*items)
        self.offers_temporary = offers_temporary
        # Limits 5 to 30 and -1 (none active), as reported for such circuits.
        self.state[TEMPORARY] = scalar(TEMPORARY, -1, minimum=5, maximum=30)
        # Paths answered with this error status for now.
        self.failing: dict[str, int] = {}

    def set_mode(self, value: str) -> None:
        """A change in the app or on the controller."""
        self.state[MODE] = replace(self.state[MODE], value=value)

    def _shown(self, path):
        if (status := self.failing.get(path)) is not None:
            raise write_error(status, path)
        mode = self.state[MODE].value
        if path == TEMPORARY and (mode != "auto" or not self.offers_temporary):
            raise ResourceNotFound(path, 404)
        if path == MANUAL and mode == "auto":
            raise ResourceNotFound(path, 404)
        return super()._shown(path)


def plant(hass, *, mode="manual", offers_temporary=True, known=False, device_type=None):
    """A plant started in ``mode``; the temporary setpoint was not found at
    the start (not read again until the next start before P93), unless
    ``known``."""
    gateway = ModeBoundGateway(
        *readings(mode=mode, **HEATING), offers_temporary=offers_temporary
    )
    # What the start read: the setpoint of the start's mode only.
    absent = set() if known else {TEMPORARY}
    if mode == "auto":
        absent.add(MANUAL)
    polled = [item for path, item in gateway.state.items() if path not in absent]
    coordinator = contract_coordinator(hass, gateway, *polled, device_type=device_type)
    coordinator._rebuild_poll_groups()
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity.hass = hass
    return gateway, coordinator, entity


async def cycle(coordinator, count: int = 1) -> None:
    """Regular polling cycles with every group due, then the reads they started."""
    for _ in range(count):
        for group in coordinator._poll_intervals:
            coordinator._next_update[group] = 0
        coordinator.data = await coordinator._async_update_data_locked()
        await settle(coordinator)


async def settle(coordinator) -> None:
    tasks = list(coordinator._manual_setpoint_tasks.values())
    if tasks:
        await asyncio.gather(*tasks, return_exceptions=True)


def temporary_reads(gateway) -> int:
    return gateway.reads.count(TEMPORARY)


def lookups(gateway) -> int:
    """Reads of the temporary setpoint alone (not with a regular poll)."""
    return sum(
        1
        for call in gateway.client.get_resources_bulk.await_args_list
        if tuple(call.args[1]) == (TEMPORARY,)
    )


def sent(gateway):
    return [(item.path, item.value) for item in gateway.sent]


# The pure rules ---------------------------------------------------------------


def test_only_the_temporary_setpoint_of_a_heating_circuit_is_meant():
    assert is_circuit_temporary(TEMPORARY)
    assert is_circuit_temporary("/heatingCircuits/hc12/temporaryRoomSetpoint")
    for other in (
        MANUAL,
        MODE,
        ROOT + "/cooling/temporaryRoomSetpoint",
        "/zones/zone1/heating/temporaryRoomSetpoint",
        "/heatingCircuits/temporaryRoomSetpoint",
    ):
        assert not is_circuit_temporary(other)
    assert circuit_temporary_path(MODE) == TEMPORARY
    assert circuit_temporary_path(MANUAL) is None
    assert circuit_temporary_path("/zones/zone1/heating/operationMode") is None
    assert target_mode(TEMPORARY) == "auto"
    assert target_mode(MANUAL) == "manual"
    assert target_mode("/zones/zone1/heating/temporaryRoomSetpoint") == "auto"
    # One read per change, not a series.
    assert len(LOOKUP_DELAYS) == 1


# A change of the mode --------------------------------------------------------


@pytest.mark.parametrize("device_type", [None, "icom"])
async def test_a_switch_to_auto_in_the_app_finds_the_temporary_setpoint(
    hass, device_type
):
    gateway, coordinator, entity = plant(hass, device_type=device_type)
    with patch(SLEEP, new_callable=AsyncMock):
        await cycle(coordinator, 2)
        assert temporary_reads(gateway) == 0  # in manual: not asked
        gateway.set_mode("auto")
        await cycle(coordinator)
    # Exactly one read of the temporary setpoint, alone, after the change.
    assert temporary_reads(gateway) == 1
    assert ((TEMPORARY,), {"retryable": False}) in [
        (call.args[1], call.kwargs)
        for call in gateway.client.get_resources_bulk.await_args_list
    ]
    assert coordinator.data[TEMPORARY].available
    assert TEMPORARY in coordinator.resources
    assert not coordinator._resource_is_paused(TEMPORARY, monotonic())
    assert coordinator._paths_by_group[PollGroup.CONTROL].count(TEMPORARY) == 1
    # The climate takes a target in auto without a restart.
    assert entity.hvac_mode == HVACMode.AUTO
    assert entity.supported_features & TARGET_FEATURE
    await entity.async_set_temperature(temperature=22)
    assert sent(gateway) == [(TEMPORARY, 22.0)]
    diagnostics = coordinator.circuit_temporary_lookup.diagnostics()
    assert diagnostics["series_started"] == 1
    assert diagnostics["setpoints_found"] == 1


async def test_a_switch_to_auto_made_here_finds_it_and_home_assistant_takes_targets(
    hass,
):
    gateway, coordinator, entity = plant(hass)
    entity_id = await add_climate(hass, entity)
    with patch(SLEEP, new_callable=AsyncMock):
        await hass.services.async_call(
            "climate",
            "set_hvac_mode",
            {"entity_id": entity_id, "hvac_mode": "auto"},
            blocking=True,
        )
        await settle(coordinator)
        assert temporary_reads(gateway) == 1
        await hass.services.async_call(
            "climate",
            "set_temperature",
            {"entity_id": entity_id, "temperature": 21.0},
            blocking=True,
        )
    assert sent(gateway) == [(MODE, "auto"), (TEMPORARY, 21.0)]
    assert coordinator.data[TEMPORARY].resource.value == 21.0


async def test_without_a_temporary_setpoint_home_assistant_refuses_before_us(hass):
    """The HTTP 400 of the plant test: Home Assistant itself refuses a target
    for a thermostat that offers none (auto without a temporary setpoint);
    the climate is not even called, so a read before the refusal could not
    run there. One read after the change, then nothing more."""
    gateway, coordinator, entity = plant(hass, offers_temporary=False)
    entity_id = await add_climate(hass, entity)
    with patch(SLEEP, new_callable=AsyncMock):
        await hass.services.async_call(
            "climate",
            "set_hvac_mode",
            {"entity_id": entity_id, "hvac_mode": "auto"},
            blocking=True,
        )
        await settle(coordinator)
        with pytest.raises(ServiceNotSupported):
            await hass.services.async_call(
                "climate",
                "set_temperature",
                {"entity_id": entity_id, "temperature": 21.0},
                blocking=True,
            )
        await cycle(coordinator, 3)
    assert sent(gateway) == [(MODE, "auto")]
    assert temporary_reads(gateway) == 1
    assert TEMPORARY not in coordinator.resources
    # Not polled either, and no day-long pause of its own is needed.
    assert TEMPORARY not in coordinator._paths_by_group.get(PollGroup.CONTROL, ())
    assert TEMPORARY not in coordinator._manual_setpoint_candidates


async def test_one_read_per_change_and_none_while_the_mode_stays(hass):
    gateway, coordinator, _entity = plant(hass, offers_temporary=False)
    now = [monotonic()]
    with patch(SLEEP, new_callable=AsyncMock), patch(CLOCK, side_effect=lambda: now[0]):
        gateway.set_mode("auto")
        for _ in range(4):
            await cycle(coordinator)
            now[0] += 600  # beyond every gap of the budget
        assert temporary_reads(gateway) == 1
        gateway.set_mode("manual")
        await cycle(coordinator, 2)
        assert temporary_reads(gateway) == 1  # manual: not asked
        gateway.set_mode("auto")
        await cycle(coordinator, 3)
    assert temporary_reads(gateway) == 2


async def test_a_restart_in_auto_without_the_setpoint_reads_it_once(hass):
    """Started in auto, but the temporary setpoint was not found then (the
    stored inventory, or a controller slow to offer it): the first poll
    reads it once."""
    gateway, coordinator, entity = plant(hass, mode="auto")
    with patch(SLEEP, new_callable=AsyncMock):
        await cycle(coordinator)
        assert temporary_reads(gateway) == lookups(gateway) == 1
        await cycle(coordinator, 2)
    # Found: from then on read with its group, not on its own.
    assert lookups(gateway) == 1
    assert temporary_reads(gateway) == 3
    assert entity.supported_features & TARGET_FEATURE


async def test_a_404_in_manual_does_not_lose_a_known_setpoint(hass):
    """Read in auto, then the mode manual answers 404 for it: it stays in its
    group without a pause and returns with the next read in auto."""
    gateway, coordinator, entity = plant(hass, mode="auto", known=True)
    with patch(SLEEP, new_callable=AsyncMock):
        await cycle(coordinator)
        assert coordinator.data[TEMPORARY].available
        gateway.set_mode("manual")
        await cycle(coordinator, 6)
        assert not coordinator.data[TEMPORARY].available
        assert not coordinator._resource_is_paused(TEMPORARY, monotonic())
        assert TEMPORARY in coordinator._paths_by_group[PollGroup.CONTROL]
        gateway.set_mode("auto")
        await cycle(coordinator)
    assert coordinator.data[TEMPORARY].available
    assert entity.supported_features & TARGET_FEATURE


async def test_another_failure_of_a_known_setpoint_is_left_to_the_poll(hass):
    """A server error is no "not found": the regular poll reads it again."""
    gateway, coordinator, _entity = plant(hass, mode="auto", known=True)
    with patch(SLEEP, new_callable=AsyncMock):
        await cycle(coordinator)
        gateway.failing = {TEMPORARY: 503}
        await cycle(coordinator)
        assert not coordinator.data[TEMPORARY].available
        gateway.failing = {}
        await cycle(coordinator)
    assert lookups(gateway) == 0
    assert coordinator.data[TEMPORARY].available


async def test_the_clear_button_follows_the_found_setpoint(hass):
    gateway, coordinator, entity = plant(hass)
    with patch(SLEEP, new_callable=AsyncMock):
        gateway.set_mode("auto")
        await cycle(coordinator)
        await entity.async_set_temperature(temperature=22)
    resources = {
        path: item.resource for path, item in coordinator.data.items() if item.available
    }
    descriptions = clear_button_descriptions(resources, context_of(coordinator))
    assert [item.key for item in descriptions] == [ROOT]
    button = HeatingCircuitTemporaryClearButton(coordinator, ROOT)
    button.hass = hass
    assert button.available  # auto with an active temporary setpoint
    await button.async_press()
    assert sent(gateway)[-1] == (TEMPORARY, -1)
    assert not button.available  # none active any more
    with patch(SLEEP, new_callable=AsyncMock):
        await entity.async_set_temperature(temperature=22.5)
        gateway.set_mode("manual")
        await cycle(coordinator)
    assert not button.available  # not in manual


# The bounds ------------------------------------------------------------------


def _apply_mode(coordinator, value):
    from datetime import UTC, datetime

    snapshots = dict(coordinator.data)
    coordinator._apply_results(
        snapshots,
        (
            BatchItemResult(
                "synthetic-gateway",
                MODE,
                200,
                resource=replace(coordinator.resources[MODE], value=value),
            ),
        ),
        attempted_at=datetime.now(UTC),
        now_monotonic=monotonic(),
        source=coordinator.data[MODE].source,
    )
    coordinator.data = snapshots


async def test_many_changes_stay_within_the_budget(hass):
    gateway, coordinator, _entity = plant(hass, offers_temporary=False)
    now = [10_000.0]
    with patch(SLEEP, new_callable=AsyncMock), patch(CLOCK, side_effect=lambda: now[0]):
        # A change every two minutes for an hour.
        for step in range(30):
            now[0] = 10_000.0 + step * 120.0
            _apply_mode(coordinator, "auto" if step % 2 == 0 else "manual")
            await settle(coordinator)
    # Fifteen changes to auto: the first four of the hour are read.
    assert temporary_reads(gateway) == LOOKUPS_PER_TARGET
    assert coordinator.circuit_temporary_lookup.limited > 0


async def test_a_lookup_kept_waiting_by_the_budget_counts_once_per_change(hass):
    """The diagnostics count a lookup the budget refused once per change to
    auto, not once per poll of the mode while it waits."""
    gateway, coordinator, _entity = plant(hass, offers_temporary=False)
    now = [10_000.0]
    with patch(SLEEP, new_callable=AsyncMock), patch(CLOCK, side_effect=lambda: now[0]):
        for step in range(2 * LOOKUPS_PER_TARGET + 1):
            now[0] = 10_000.0 + step * 120.0
            _apply_mode(coordinator, "auto" if step % 2 == 0 else "manual")
            await settle(coordinator)
        assert temporary_reads(gateway) == LOOKUPS_PER_TARGET
        assert coordinator.circuit_temporary_lookup.limited == 1
        # The circuit stays in auto: every poll of its mode asks again.
        for _poll in range(5):
            now[0] += 60.0
            _apply_mode(coordinator, "auto")
            await settle(coordinator)
        assert coordinator.circuit_temporary_lookup.limited == 1
        # Another change to auto while the budget is spent: one more.
        for value in ("manual", "auto"):
            now[0] += 60.0
            _apply_mode(coordinator, value)
            await settle(coordinator)
    assert coordinator.circuit_temporary_lookup.limited == 2
    assert temporary_reads(gateway) == LOOKUPS_PER_TARGET
    assert (
        coordinator.circuit_temporary_lookup.diagnostics()["series_refused_by_budget"]
        == 2
    )


async def test_a_pause_of_the_cloud_moves_the_read_to_a_later_poll(hass):
    gateway, coordinator, _entity = plant(hass)
    gateway.set_mode("auto")
    now = [10_000.0]
    with patch(SLEEP, new_callable=AsyncMock), patch(CLOCK, side_effect=lambda: now[0]):
        coordinator._cloud_backoff_until = now[0] + 300
        _apply_mode(coordinator, "auto")
        await settle(coordinator)
        assert temporary_reads(gateway) == 0  # held back by the pause
        now[0] += 400
        coordinator._cloud_backoff_until = 0
        _apply_mode(coordinator, "auto")
        await settle(coordinator)
    assert temporary_reads(gateway) == 1
    assert coordinator.data[TEMPORARY].available


@pytest.mark.parametrize("status", [500, 503, 406])
async def test_a_lookup_without_an_answer_is_repeated_once_per_change(hass, status):
    """A server error or a short refusal is no answer about the setpoint: one
    more read with a later poll, then none until the next change."""
    gateway, coordinator, _entity = plant(hass, offers_temporary=False)
    gateway.failing = {TEMPORARY: status}
    now = [monotonic()]
    with patch(SLEEP, new_callable=AsyncMock), patch(CLOCK, side_effect=lambda: now[0]):
        gateway.set_mode("auto")
        for _ in range(8):
            await cycle(coordinator)
            now[0] += 900  # beyond every pause and gap
        assert lookups(gateway) == 2
        gateway.set_mode("manual")
        await cycle(coordinator)
        gateway.set_mode("auto")
        for _ in range(4):
            await cycle(coordinator)
            now[0] += 900
    assert lookups(gateway) == 4


async def test_a_not_found_pause_is_lifted_by_the_lookup(hass):
    """A day-long pause after a "not found" (as a regular read of a path not
    known before sets it) no longer keeps the setpoint from the lookup."""
    gateway, coordinator, entity = plant(hass)
    coordinator._record_capability(
        TEMPORARY, "not_found", coordinator.data[MODE].source
    )
    coordinator._negative_until[TEMPORARY] = monotonic() + 86400
    with patch(SLEEP, new_callable=AsyncMock):
        gateway.set_mode("auto")
        await cycle(coordinator)
    assert lookups(gateway) == 1
    assert not coordinator._resource_is_paused(TEMPORARY, monotonic())
    assert entity.supported_features & TARGET_FEATURE


async def test_a_refusal_pause_of_its_own_holds(hass):
    """A pause for another reason than "not found" (here a 403 refusal) is not
    lifted by the lookup."""
    gateway, coordinator, _entity = plant(hass)
    coordinator._record_capability(
        TEMPORARY, "forbidden", coordinator.data[MODE].source
    )
    coordinator._negative_until[TEMPORARY] = monotonic() + 86400
    with patch(SLEEP, new_callable=AsyncMock):
        gateway.set_mode("auto")
        await cycle(coordinator, 2)
    assert lookups(gateway) == 0
    assert coordinator._resource_is_paused(TEMPORARY, monotonic())
    assert coordinator.circuit_temporary_lookup.episodes == 0


async def test_a_known_setpoint_missing_in_auto_is_looked_up_once(hass):
    """Known, but answered "not found" in auto as well: one lookup, then the
    regular poll alone."""
    gateway, coordinator, _entity = plant(hass, mode="auto", known=True)
    gateway.offers_temporary = False
    now = [monotonic()]
    with patch(SLEEP, new_callable=AsyncMock), patch(CLOCK, side_effect=lambda: now[0]):
        for _ in range(8):
            await cycle(coordinator)
            now[0] += 900
    assert lookups(gateway) == 1
    assert not coordinator._resource_is_paused(TEMPORARY, now[0])


async def test_an_unload_cancels_a_waiting_lookup(hass):
    gateway, coordinator, _entity = plant(hass)
    entered = asyncio.Event()

    async def sleep(_delay):
        entered.set()
        await asyncio.Event().wait()

    with patch(SLEEP, side_effect=sleep):
        _apply_mode(coordinator, "auto")
        task = coordinator._manual_setpoint_tasks[TEMPORARY]
        await entered.wait()
        coordinator.cancel_manual_setpoint_recovery()
        await asyncio.gather(task, return_exceptions=True)
    assert task.cancelled()
    assert temporary_reads(gateway) == 0
    assert not coordinator._lookup_unanswered


async def test_a_long_cloud_pause_uses_no_budget_and_the_read_follows(hass):
    """Polls during a long rate-limit pause start nothing (no budget, no
    attempt without an answer); the read follows once the pause is over."""
    gateway, coordinator, _entity = plant(hass)
    gateway.set_mode("auto")
    now = [10_000.0]
    with patch(SLEEP, new_callable=AsyncMock), patch(CLOCK, side_effect=lambda: now[0]):
        coordinator._cloud_backoff_until = now[0] + 1800
        for _ in range(10):
            _apply_mode(coordinator, "auto")
            await settle(coordinator)
            now[0] += 120
        assert coordinator.circuit_temporary_lookup.episodes == 0
        assert temporary_reads(gateway) == 0
        now[0] += 600
        _apply_mode(coordinator, "auto")
        await settle(coordinator)
    assert temporary_reads(gateway) == 1
    assert coordinator.data[TEMPORARY].available


async def test_a_change_back_before_the_read_reads_nothing(hass):
    gateway, coordinator, _entity = plant(hass)
    entered = asyncio.Event()
    release = asyncio.Event()

    async def sleep(_delay):
        entered.set()
        await release.wait()

    with patch(SLEEP, side_effect=sleep):
        _apply_mode(coordinator, "auto")
        task = coordinator._manual_setpoint_tasks[TEMPORARY]
        await entered.wait()
        _apply_mode(coordinator, "manual")
        release.set()
        await asyncio.gather(task, return_exceptions=True)
    assert temporary_reads(gateway) == 0
    assert TEMPORARY not in coordinator._manual_setpoint_candidates


async def test_a_room_controller_reads_nothing(hass):
    gateway, coordinator, _entity = plant(hass)
    coordinator.control_context = lambda: RRC_CONTEXT
    with patch(SLEEP, new_callable=AsyncMock):
        gateway.set_mode("auto")
        await cycle(coordinator, 2)
    assert temporary_reads(gateway) == 0
