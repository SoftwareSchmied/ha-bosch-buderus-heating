"""R-07: the newly active hot water program of a CAN system is read at once.

After a confirmed switch of ``/dhwCircuits/dhwN/activeDhwTimeProgram`` the
program now active (``dhwTimePrograms/<name>``) is read once with the
switch's follow-up, in one request with the name again, instead of only at
the next search of the system. A failed switch reads nothing; a failed
reading is not repeated in the same cycle and follows with the programs'
group. Every value is synthetic.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import legacy_bus_controls as legacy
from custom_components.bosch_buderus_heating.coordinator import SnapshotSource
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    RequestTimeout,
    Resource,
    ResourceError,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.models import ResourceMetadata
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.write_follow_up import (
    SecondPass,
    after_write_paths,
    is_program_switch,
    program_after_switch,
)
from tests.ha_test_helpers import async_fire_time_changed
from tests.test_icom_legacy_bus_readings import DHW_PROGRAM, GATEWAY, PROGRAM, Run
from tests.test_icom_legacy_bus_readings import plant as can_plant

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

PROGRAM_B = "/dhwCircuits/dhw1/dhwTimePrograms/B"
OUTDOOR = "/system/sensors/outdoorTemperatures/t1"
SENSOR_A = "dhwCircuits:dhw1:dhwTimePrograms:A"
SENSOR_B = "dhwCircuits:dhw1:dhwTimePrograms:B"
DAYS = ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")


# --- the pure rules ---------------------------------------------------------------


def _active(value: Any = "B", options: tuple[Any, ...] = ("A", "B")) -> Resource:
    return Resource(
        PROGRAM,
        value=value,
        has_value=value is not None,
        metadata=ResourceMetadata(
            resource_type="stringValue", writable=True, allowed_values=options
        ),
    )


def test_a_switch_reads_the_name_again_with_the_program() -> None:
    assert after_write_paths(PROGRAM) == (PROGRAM,)
    assert after_write_paths("/dhwCircuits/dhw12/activeDhwTimeProgram") == (
        "/dhwCircuits/dhw12/activeDhwTimeProgram",
    )
    assert after_write_paths("/dhwCircuits/dhw0/activeDhwTimeProgram") == ()
    assert is_program_switch(PROGRAM)
    assert not is_program_switch("/dhwCircuits/dhw1/activeSwitchProgram")
    assert program_after_switch(PROGRAM, _active(), _active("A")) == PROGRAM_B
    assert (
        program_after_switch(
            "/dhwCircuits/dhw2/activeDhwTimeProgram",
            _active("Eco_2", ("A", "Eco_2")),
            None,
        )
        == "/dhwCircuits/dhw2/dhwTimePrograms/Eco_2"
    )


def test_the_name_must_be_one_the_gateway_lists() -> None:
    # The answer's own list decides; without one the list from before.
    assert program_after_switch(PROGRAM, _active(options=()), _active("A")) == PROGRAM_B
    assert program_after_switch(PROGRAM, _active(options=("A", "C")), None) is None
    assert program_after_switch(PROGRAM, _active(options=()), None) is None
    assert (
        program_after_switch(PROGRAM, _active(options=()), _active("A", ("A",))) is None
    )
    # Never a guessed or unsafe name, nor another value.
    for value in ("../x", "", "b c", "x" * 33, 2, None):
        listed = (value, "A")
        assert program_after_switch(PROGRAM, _active(value, listed), None) is None
    assert program_after_switch(PROGRAM, _active("b", ("A", "B")), None) is None


def test_only_the_active_hot_water_program_of_a_can_circuit() -> None:
    for path in (
        "/dhwCircuits/dhw1/activeSwitchProgram",
        "/heatingCircuits/hc1/activeDhwTimeProgram",
        "/dhwCircuits/dhw1/activeDhwTimeProgram/x",
        # A program no sensor could show (the program kinds end at dhw99).
        "/dhwCircuits/dhw100/activeDhwTimeProgram",
    ):
        assert program_after_switch(path, replace(_active(), path=path), None) is None
    assert legacy.active_program_path(PROGRAM, "B") == PROGRAM_B
    assert legacy.active_program_path(PROGRAM, "../B") is None
    assert legacy.active_program_path("/dhwCircuits/dhw1/x", "B") is None


# --- real cycles ------------------------------------------------------------------


def _program(path: str, on: int, off: int) -> Resource:
    return parse_resource(
        {
            "id": path,
            "type": "switchProgram",
            "writeable": 1,
            "switchPoints": [
                {"dayOfWeek": day, "setpoint": setpoint, "time": time}
                for day in DAYS
                for setpoint, time in (("on", on), ("off", off))
            ],
        },
        path=path,
    )


def plant(bus: str = "CAN") -> tuple[dict[str, Resource], set[str]]:
    """A CAN system with the writable selection of programs A and B; A is
    active and read, B only exists on the gateway (no discovery reads it)."""
    tree, forbidden = can_plant(bus)
    tree[PROGRAM] = parse_resource(
        {
            "id": PROGRAM,
            "type": "stringValue",
            "value": "A",
            "writeable": 1,
            "allowedValues": ["A", "B"],
        },
        path=PROGRAM,
    )
    tree[PROGRAM_B] = _program(PROGRAM_B, 1080, 1200)
    return tree, forbidden


def _select_id(run: Run) -> str:
    registry = er.async_get(run.hass)
    (entry,) = [
        item
        for item in er.async_entries_for_config_entry(registry, run.entry.entry_id)
        if item.domain == "select"
        and item.translation_key == "legacy_bus_active_dhw_program"
    ]
    return entry.entity_id


async def _switch(run: Run, option: str = "B") -> None:
    await run.hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": _select_id(run), "option": option},
        blocking=True,
    )
    await run.hass.async_block_till_done()


async def _follow_up(run: Run) -> list[tuple[str, ...]]:
    """Let the follow-up timer run; the bulk requests it made."""
    before = len(run.cloud.requests)
    async_fire_time_changed(run.hass, dt_util.utcnow() + timedelta(seconds=6))
    await run.hass.async_block_till_done()
    return run.cloud.requests[before:]


def _one_request(requests: list[tuple[str, ...]], program: str) -> None:
    """The follow-up is one request with the program and the name again
    (another reading due early may share it, another targeted read may come
    on its own), each once."""
    (paths,) = [item for item in requests if program in item]
    assert paths.count(PROGRAM) == 1 and paths.count(program) == 1


def _available(run: Run) -> None:
    """No entity became unavailable: readings, the selection, program A."""
    for unique_id, platform in (
        ("system:sensors:outdoorTemperatures:t1", "sensor"),
        (SENSOR_A, "sensor"),
    ):
        assert run.state(unique_id, platform).state != "unavailable", unique_id
    select = run.hass.states.get(_select_id(run))
    assert select is not None and select.state not in ("unavailable", "unknown")


def _points_b(run: Run) -> list[str]:
    return run.state(SENSOR_B).attributes["switch_points"]["Mo"]


async def test_a_switch_reads_the_new_program_at_once(hass: HomeAssistant) -> None:
    async with Run(hass, *plant()) as run:
        assert not run.cloud.requested(PROGRAM_B)
        assert not run.has(SENSOR_B)
        await _switch(run)
        assert run.cloud.written("PUT") == [("PUT", PROGRAM, "B")]
        assert hass.states.get(_select_id(run)).state == "B"
        # Not read before the follow-up is due.
        assert not run.cloud.requested(PROGRAM_B)
        requests = await _follow_up(run)
        # One request: the program with the name again, each once.
        _one_request(requests, PROGRAM_B)
        assert run.cloud.requested(PROGRAM_B) == 1
        assert run.cloud.calls["GET", PROGRAM_B] == 0
        # Program B is shown with its own switch points, program A keeps its.
        assert _points_b(run) == ["00:00 off", "18:00 on", "20:00 off"]
        assert run.state(SENSOR_A).attributes["switch_points"]["Mo"] == [
            "00:00 off",
            "06:00 on",
            "08:00 off",
        ]
        coordinator = run.coordinator
        assert coordinator.resources[PROGRAM_B].metadata.resource_type == (
            "switchProgram"
        )
        # From now on a program like A: read with the programs' group.
        assert PROGRAM_B in coordinator._paths_by_group[PollGroup.SLOW]
        assert coordinator._programs_to_find() == ()
        _available(run)
        run.cloud.requests.clear()
        await run.cycle()
        assert run.cloud.requested(PROGRAM_B) == 1


async def test_switching_back_reads_the_known_program(hass: HomeAssistant) -> None:
    async with Run(hass, *plant()) as run:
        await _switch(run)
        await _follow_up(run)
        await _switch(run, "A")
        requests = await _follow_up(run)
        _one_request(requests, DHW_PROGRAM)
        assert run.coordinator._programs_after_switch == {}


async def test_switching_back_stops_looking_for_the_other_program(
    hass: HomeAssistant,
) -> None:
    async with Run(hass, *plant()) as run:
        await _switch(run)
        run.cloud.down[PROGRAM_B] = 500
        await _follow_up(run)
        assert run.coordinator._programs_to_find() == (PROGRAM_B,)
        await _switch(run, "A")
        await _follow_up(run)
        del run.cloud.down[PROGRAM_B]
        assert run.coordinator._programs_after_switch == {}
        run.clock.now += 2 * 86400
        await run.coordinator.async_refresh()
        await hass.async_block_till_done()
        # Only the active program is read; B is left to a later switch.
        assert run.cloud.requested(PROGRAM_B) == 1
        assert not run.has(SENSOR_B)


async def test_a_new_switch_reads_a_program_refused_before(
    hass: HomeAssistant,
) -> None:
    """A refusal (403) of the program pauses its reading; a later switch to
    it reads it at once all the same."""
    async with Run(hass, *plant()) as run:
        await _switch(run)
        run.cloud.down[PROGRAM_B] = 403
        await _follow_up(run)
        del run.cloud.down[PROGRAM_B]
        await _switch(run, "A")
        await _follow_up(run)
        await _switch(run)
        requests = await _follow_up(run)
        _one_request(requests, PROGRAM_B)
        assert run.cloud.requested(PROGRAM_B) == 2
        assert run.has(SENSOR_B)


async def test_a_refused_program_waits_for_its_pause(hass: HomeAssistant) -> None:
    async with Run(hass, *plant()) as run:
        await _switch(run)
        run.cloud.down[PROGRAM_B] = 403
        await _follow_up(run)
        del run.cloud.down[PROGRAM_B]
        _available(run)
        run.clock.now += 3600
        await run.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert run.cloud.requested(PROGRAM_B) == 1
        run.clock.now += 2 * 86400
        await run.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert run.cloud.requested(PROGRAM_B) == 2
        assert run.has(SENSOR_B)


async def test_a_rate_limit_of_the_reading_pauses_and_it_comes_after(
    hass: HomeAssistant,
) -> None:
    async with Run(hass, *plant()) as run:
        await _switch(run)
        run.cloud.down[PROGRAM_B] = 429
        await _follow_up(run)
        assert run.cloud.requested(PROGRAM_B) == 1
        assert run.coordinator._cloud_backoff_until > run.clock.now
        del run.cloud.down[PROGRAM_B]
        run.clock.now += 3600
        await run.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert run.cloud.requested(PROGRAM_B) == 2
        assert _points_b(run) == ["00:00 off", "18:00 on", "20:00 off"]
        _available(run)


async def test_a_search_that_finds_the_program_ends_the_lookup(
    hass: HomeAssistant,
) -> None:
    async with Run(hass, *plant()) as run:
        await _switch(run)
        run.cloud.down[PROGRAM_B] = 500
        await _follow_up(run)
        del run.cloud.down[PROGRAM_B]
        coordinator = run.coordinator
        assert coordinator.request_rescan() is not None
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        # Read by the search (no group was due).
        assert run.cloud.requested(PROGRAM_B) == 2
        assert PROGRAM_B in coordinator.resources
        assert coordinator._programs_to_find() == ()
        assert _points_b(run) == ["00:00 off", "18:00 on", "20:00 off"]
        _available(run)


async def test_a_switch_keeps_the_second_reading_of_an_earlier_change(
    hass: HomeAssistant,
) -> None:
    """The second reading a mode change with a variable tariff may need is
    not dropped by a switch of the program."""
    async with Run(hass, *plant()) as run:
        coordinator = run.coordinator
        earlier = SecondPass((OUTDOOR,))
        coordinator._second_pass = earlier
        await _switch(run)
        assert coordinator._second_pass is earlier
        assert {PROGRAM, PROGRAM_B} <= coordinator._zone_follow_up


@pytest.mark.parametrize(
    "failure",
    [500, 503, 408, RequestTimeout("slow"), ServiceUnavailable(None), 404],
    ids=["500", "503", "408", "timeout", "no answer", "404"],
)
async def test_a_failed_reading_is_not_repeated_and_comes_later(
    hass: HomeAssistant, failure: int | Exception
) -> None:
    async with Run(hass, *plant()) as run:
        await _switch(run)
        run.cloud.down[PROGRAM_B] = failure
        requests = await _follow_up(run)
        _one_request(requests, PROGRAM_B)
        # Not again in the same cycle, neither in a single read.
        assert run.cloud.requested(PROGRAM_B) == 1
        assert run.cloud.calls["GET", PROGRAM_B] == 0
        assert run.coordinator.last_update_success
        assert not run.has(SENSOR_B)
        _available(run)
        assert run.coordinator._programs_to_find() == (PROGRAM_B,)
        # The gateway answers again: read with the programs' group, also
        # after a "not found" (no pause of a day).
        del run.cloud.down[PROGRAM_B]
        run.clock.now += 3600
        await run.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert run.cloud.requested(PROGRAM_B) == 2
        assert _points_b(run) == ["00:00 off", "18:00 on", "20:00 off"]
        assert run.coordinator._programs_to_find() == ()
        _available(run)


async def test_a_lone_slow_reading_waits_for_its_group(hass: HomeAssistant) -> None:
    """Failed in the follow-up, the program is read again only when the
    programs' group is due, not with each faster cycle."""
    async with Run(hass, *plant()) as run:
        await _switch(run)
        run.cloud.down[PROGRAM_B] = 500
        await _follow_up(run)
        del run.cloud.down[PROGRAM_B]
        run.cloud.requests.clear()
        run.clock.now += 121
        await run.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert run.cloud.requests, "the fast group was due"
        assert not run.cloud.requested(PROGRAM_B)
        run.clock.now += 3600
        await run.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert run.cloud.requested(PROGRAM_B) == 1
        assert run.has(SENSOR_B)


@pytest.mark.parametrize(
    "failure",
    [
        ResourceError(PROGRAM, 403),
        ResourceError(PROGRAM, 404),
        ServiceUnavailable(500),
        "not_confirmed",
    ],
    ids=["403", "404", "500", "not confirmed"],
)
async def test_a_failed_switch_reads_no_program(
    hass: HomeAssistant, failure: Exception | str
) -> None:
    async with Run(hass, *plant()) as run:
        if failure == "not_confirmed":
            run.cloud.ignore_writes.add(PROGRAM)
        else:
            run.cloud.write_errors[PROGRAM] = failure
        with pytest.raises(HomeAssistantError):
            await _switch(run)
        assert run.cloud.written("PUT") == [("PUT", PROGRAM, "B")]
        await _follow_up(run)
        run.clock.now += 2 * 86400
        await run.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert not run.cloud.requested(PROGRAM_B)
        assert run.coordinator._programs_after_switch == {}
        assert not run.has(SENSOR_B)


async def test_a_cloud_outage_at_the_follow_up_and_the_recovery(
    hass: HomeAssistant,
) -> None:
    async with Run(hass, *plant()) as run:
        await _switch(run)
        run.cloud.bulk_error = ServiceUnavailable(503)
        run.cloud.requests.clear()
        await _follow_up(run)
        # The request went out once and failed with the cloud. A follow-up
        # alone is no outage; the next regular cycle finds it.
        assert run.cloud.requested(PROGRAM_B) == 1
        assert run.coordinator.last_update_success
        assert not run.has(SENSOR_B)
        _available(run)
        run.clock.now += 3600
        await run.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert not run.coordinator.last_update_success
        failed = run.cloud.requested(PROGRAM_B)
        # The cloud answers again: the next cycle with the programs reads it.
        run.cloud.bulk_error = None
        run.clock.now += 2 * 86400
        await run.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert run.coordinator.last_update_success
        assert run.cloud.requested(PROGRAM_B) == failed + 1
        assert _points_b(run) == ["00:00 off", "18:00 on", "20:00 off"]
        _available(run)


async def test_a_pause_holds_the_reading_back_until_it_ends(
    hass: HomeAssistant,
) -> None:
    async with Run(hass, *plant()) as run:
        await _switch(run)
        coordinator = run.coordinator
        coordinator._cloud_backoff_until = run.clock.now + 600
        run.cloud.requests.clear()
        await _follow_up(run)
        assert not run.cloud.requested(PROGRAM_B)
        # After the pause the first cycle reads it, once.
        run.clock.now += 601
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert run.cloud.requested(PROGRAM_B) == 1
        assert _points_b(run) == ["00:00 off", "18:00 on", "20:00 off"]


async def test_switching_back_during_a_pause_drops_the_waiting_read(
    hass: HomeAssistant,
) -> None:
    async with Run(hass, *plant()) as run:
        coordinator = run.coordinator
        await _switch(run)
        coordinator._cloud_backoff_until = run.clock.now + 600
        await _follow_up(run)
        assert PROGRAM_B in coordinator._urgent_reads
        coordinator._cloud_backoff_until = 0.0
        await _switch(run, "A")
        assert PROGRAM_B not in coordinator._urgent_reads
        assert coordinator._programs_after_switch == {}


async def test_no_double_read_when_the_programs_group_is_due_too(
    hass: HomeAssistant,
) -> None:
    async with Run(hass, *plant()) as run:
        await _switch(run)
        run.cloud.down[PROGRAM_B] = 500
        await _follow_up(run)
        del run.cloud.down[PROGRAM_B]
        # A second switch to the same program while it is still looked for:
        # the follow-up and the programs' group meet in one cycle.
        await _switch(run, "A")
        await _switch(run, "B")
        run.clock.now += 2 * 86400
        run.cloud.requests.clear()
        await _follow_up(run)
        assert run.cloud.requested(PROGRAM_B) == 1
        assert run.has(SENSOR_B)


async def test_the_first_answer_joins_the_programs_group(hass: HomeAssistant) -> None:
    """Also without a new set-up of the groups (an entity that registers
    rebuilds them), its first answer puts the program into its group."""
    async with Run(hass, *plant()) as run:
        coordinator = run.coordinator
        coordinator._programs_after_switch[PROGRAM] = PROGRAM_B
        assert PROGRAM_B not in coordinator._paths_by_group[PollGroup.SLOW]
        snapshots = dict(coordinator.data)
        found = coordinator._apply_results(
            snapshots,
            (BatchItemResult(GATEWAY, PROGRAM_B, 200, resource=plant()[0][PROGRAM_B]),),
            attempted_at=dt_util.utcnow(),
            now_monotonic=run.clock.now,
            source=SnapshotSource.BATCH,
        )
        assert found == 1
        assert PROGRAM_B in coordinator._paths_by_group[PollGroup.SLOW]
        assert coordinator._paths_by_group[PollGroup.SLOW].count(PROGRAM_B) == 1


async def test_another_bus_reads_no_program_after_a_write(
    hass: HomeAssistant,
) -> None:
    async with Run(hass, *plant("EMS2_0")) as run:
        coordinator = run.coordinator
        assert coordinator.control_context().bus != legacy.BUS_CAN
        confirmed = replace(coordinator.resources.get(PROGRAM) or _active(), value="B")
        assert coordinator._program_after_switch(PROGRAM, confirmed, _active("A")) == ()
        assert coordinator._programs_after_switch == {}
