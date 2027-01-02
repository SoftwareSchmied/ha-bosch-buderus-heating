"""Reading again after a write fails no cycle; CAN hot water programs are
named and tell whether they run (P9 follow-up, user decision 2026-12-23).

A reading read again shortly after a confirmed write (the follow-up reads of
``write_follow_up``, the zones, the radio devices and the targets of a
mode), or after a write whose outcome is open, is often the only reading of
its request. Its failure (a server error, no answer in time) is no outage of
the gateway: no entity becomes unavailable, it is not read again in the same
cycle and comes with its next regular reading. An outage of the cloud is
still one for the regular cycle. The reading after a change of an air
conditioner follows the same rule.

The hot water programs of a CAN system carry their program name in their
names and the attribute ``active``. Every value is synthetic.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import switch_program_sensor
from custom_components.bosch_buderus_heating.entity_id_names import (
    RENAMED_ISSUE,
    STORAGE_PREFIX,
)
from custom_components.bosch_buderus_heating.name_translations import LANGUAGES
from custom_components.bosch_buderus_heating.pointt import (
    RequestTimeout,
    Resource,
    ResourceMetadata,
    ServiceUnavailable,
    WriteNotConfirmed,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ResourceForbidden,
    ResourceNotFound,
    ResourcePreconditionRequired,
    UnexpectedHttpStatus,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.resource_catalog import (
    can_dhw_program_name,
    resource_name,
)
from custom_components.bosch_buderus_heating.writes import _policy_for_path
from tests.test_entity_id_names import (
    _added,
    _device,
    _entity_id,
    _entry,
    _issue,
    _register,
    _round_of_0_9_3_waits,
    _start,
)
from tests.test_icom_legacy_bus_readings import PROGRAM, Run
from tests.test_p9_r07_program_follow_up import (
    PROGRAM_B,
    SENSOR_A,
    SENSOR_B,
    _follow_up,
    _program,
    _switch,
)
from tests.test_p9_r07_program_follow_up import plant as can_plant

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

DASH = " \N{EN DASH} "
RELEASE = "/heatingCircuits/hc1/switchPrograms/enableB"
ACTIVE = "/heatingCircuits/hc1/activeSwitchProgram"
HC_MODE = "/heatingCircuits/hc1/operationMode"
DHW_CHARGE = "/dhwCircuits/dhw1/charge"
FAILURES = {
    "500": 500,
    "503": 503,
    "408": 408,
    "timeout": RequestTimeout("slow"),
    "no answer": ServiceUnavailable(None),
}
REQUEST_FAILURES = {
    "503": ServiceUnavailable(503),
    "timeout": RequestTimeout("slow"),
}


# --- the names of the CAN hot water programs -------------------------------------


@pytest.mark.parametrize("program", ["A", "B", "Eco_2"])
def test_a_can_program_carries_its_name(program: str) -> None:
    path = f"/dhwCircuits/dhw1/dhwTimePrograms/{program}"
    assert can_dhw_program_name(path) == program
    assert resource_name(path, language="en") == (
        f"Hot-water time program {program} (CAN bus)"
    )
    assert resource_name(path, language="de") == (
        f"Warmwasser-Zeitprogramm {program} (CAN-Bus)"
    )
    for language in LANGUAGES:
        name = resource_name(path, language=language)
        assert program in name and "{" not in name and "CAN" in name, language


def test_the_programs_of_a_circuit_have_different_names() -> None:
    for language in LANGUAGES:
        names = {
            resource_name(
                f"/dhwCircuits/dhw1/dhwTimePrograms/{program}", language=language
            )
            for program in ("A", "B")
        }
        assert len(names) == 2, language


@pytest.mark.parametrize(
    ("path", "english"),
    [
        ("/dhwCircuits/dhw1/switchPrograms/A", "Time program A"),
        ("/heatingCircuits/hc1/switchPrograms/B", "Time program B"),
        ("/dhwCircuits/dhw1/switchPrograms/program1", "Hot water time program"),
    ],
)
def test_other_programs_keep_their_names(path: str, english: str) -> None:
    assert can_dhw_program_name(path) is None
    assert resource_name(path, language="en") == english


@pytest.mark.parametrize(
    "path",
    [
        "/dhwCircuits/dhw1/dhwTimePrograms/a-b",
        "/dhwCircuits/dhw1/dhwTimePrograms/" + "x" * 33,
        "/dhwCircuits/dhw100/dhwTimePrograms/A",
        "/heatingCircuits/hc1/dhwTimePrograms/A",
        "/dhwCircuits/dhw1/dhwTimePrograms",
    ],
)
def test_no_program_name_for_another_path(path: str) -> None:
    assert can_dhw_program_name(path) is None


async def test_the_sensors_carry_the_program_names(hass: HomeAssistant) -> None:
    async with Run(hass, *can_plant()) as run:
        await _switch(run)
        await _follow_up(run)
        for unique_id, program in ((SENSOR_A, "A"), (SENSOR_B, "B")):
            entry = run.entity(unique_id)
            assert entry.original_name == (
                f"Hot water 1{DASH}Hot-water time program {program} (CAN bus)"
            )
        # The entity ID of a new installation follows the name.
        assert run.entity(SENSOR_B).entity_id.endswith(
            "hot_water_1_hot_water_time_program_b_can_bus"
        )


async def test_the_sensors_carry_the_german_names(hass: HomeAssistant) -> None:
    hass.config.language = "de"
    async with Run(hass, *can_plant()) as run:
        assert run.entity(SENSOR_A).original_name.endswith(
            "Warmwasser-Zeitprogramm A (CAN-Bus)"
        )


@pytest.mark.parametrize("round_of", ["this_version", "0_9_3"])
async def test_the_can_programs_keep_their_entity_ids(
    hass: HomeAssistant, hass_storage: dict[str, Any], round_of: str
) -> None:
    """The new names do not move the entity IDs, also on an update from a
    version before 0.9.3 while the round of entity IDs waits; another renamed
    entity still moves."""
    entry = _entry(hass)
    device = _device(hass, entry)
    readings = {
        f"gw:dhwCircuits:dhw1:dhwTimePrograms:{program}": (
            f"Hot water 1{DASH}{program}",
            f"Hot water 1{DASH}Hot-water time program {program} (CAN bus)",
        )
        for program in ("A", "B")
    }
    for unique_id, (old, _new) in readings.items():
        _register(hass, entry, device, unique_id, old)
    _register(hass, entry, device, "gw:boost", "HC 1: Boost")
    before = {unique_id: _entity_id(hass, unique_id) for unique_id in readings}
    assert before["gw:dhwCircuits:dhw1:dhwTimePrograms:A"] == (
        "sensor.heat_pump_hot_water_1_a"
    )
    if round_of == "0_9_3":
        _round_of_0_9_3_waits(hass, hass_storage, entry)
    await _start(hass, entry)
    stored = hass_storage[STORAGE_PREFIX + entry.entry_id]["data"]
    assert [item["entity_id"] for item in stored["pending"]] == [
        "sensor.heat_pump_hc_1_boost"
    ]
    for unique_id, (_old, new) in readings.items():
        _register(hass, entry, device, unique_id, new)
    _register(hass, entry, device, "gw:boost", f"Heating circuit 1{DASH}Boost")
    for unique_id in (*readings, "gw:boost"):
        _added(hass, unique_id)
    await hass.async_block_till_done()
    assert {unique_id: _entity_id(hass, unique_id) for unique_id in readings} == before
    assert _entity_id(hass, "gw:boost") == "sensor.heat_pump_heating_circuit_1_boost"
    assert _issue(hass, RENAMED_ISSUE, entry).translation_placeholders["count"] == "1"
    entity = er.async_get(hass).async_get(
        before["gw:dhwCircuits:dhw1:dhwTimePrograms:B"]
    )
    assert entity is not None
    assert entity.original_name == readings["gw:dhwCircuits:dhw1:dhwTimePrograms:B"][1]
    await entry._async_process_on_unload(hass)


# --- whether a CAN program runs ---------------------------------------------------


def _name(value: Any, *, has_value: bool = True) -> Resource:
    return Resource(
        PROGRAM,
        value=value,
        has_value=has_value,
        metadata=ResourceMetadata(
            resource_type="stringValue", writable=True, allowed_values=("A", "B")
        ),
    )


def _attributes(path: str, active: Resource | None) -> dict[str, object]:
    result = switch_program_sensor.attributes(
        _program(path, 360, 480), {}, False, 0, 420, active=active
    )
    assert result is not None
    return result


def test_the_program_the_gateway_names_runs() -> None:
    a, b = "/dhwCircuits/dhw1/dhwTimePrograms/A", PROGRAM_B
    assert _attributes(a, _name("A"))["active"] is True
    assert _attributes(b, _name("A"))["active"] is False
    assert _attributes(a, _name("B"))["active"] is False
    assert _attributes(b, _name("B"))["active"] is True


@pytest.mark.parametrize(
    "active",
    [None, _name(None, has_value=False), _name(""), _name(2), _name(["A"])],
    ids=["no reading", "no value", "empty", "number", "list"],
)
def test_without_a_named_program_there_is_no_attribute(active) -> None:
    assert "active" not in _attributes(PROGRAM_B, active)


def test_an_unknown_name_makes_no_program_run() -> None:
    for value in ("C", "a", " A", "../A"):
        for path in ("/dhwCircuits/dhw1/dhwTimePrograms/A", PROGRAM_B):
            assert _attributes(path, _name(value))["active"] is False, (value, path)


def test_the_reading_that_names_the_running_program() -> None:
    assert switch_program_sensor.active_path(PROGRAM_B) == PROGRAM
    assert (
        switch_program_sensor.active_path("/dhwCircuits/dhw2/dhwTimePrograms/Eco_2")
        == "/dhwCircuits/dhw2/activeDhwTimeProgram"
    )
    assert switch_program_sensor.active_path(
        "/heatingCircuits/hc1/switchPrograms/B"
    ) == (ACTIVE)
    assert switch_program_sensor.active_path("/dhwCircuits/dhw1/switchPrograms/A") == (
        "/dhwCircuits/dhw1/activeSwitchProgram"
    )
    for path in (
        "/heatingCircuits/hc1/cooling/switchPrograms/A",
        "/zones/zone1/switchPrograms/heating",
        "/dhwCircuits/dhw1/switchPrograms/program1",
        "/dhwCircuits/dhw1/dhwTimePrograms/a-b",
    ):
        assert switch_program_sensor.active_path(path) is None, path


def test_a_heating_program_keeps_its_rule() -> None:
    """P06.1 unchanged: only a further value marks programs A and B."""
    path = "/heatingCircuits/hc1/switchPrograms/A"
    resource = parse_resource(
        {
            "id": path,
            "type": "switchProgram",
            "writeable": 1,
            "switchPoints": [
                {"dayOfWeek": "Mo", "setpoint": "comfort2", "time": 360},
                {"dayOfWeek": "Mo", "setpoint": "eco", "time": 1320},
            ],
        },
        path=path,
    )
    running = Resource(ACTIVE, value="A", has_value=True)
    other = Resource(ACTIVE, value="HP_OPTIMIZED", has_value=True)
    shown = switch_program_sensor.attributes(
        resource, {}, False, 0, 420, active=running
    )
    assert shown is not None and "active" not in shown
    shown = switch_program_sensor.attributes(resource, {}, False, 0, 420, active=other)
    assert shown is not None and shown["active"] is False


def _running(run: Run, unique_id: str) -> object:
    return run.state(unique_id).attributes.get("active", "none")


async def test_a_switch_moves_the_attribute_at_once(hass: HomeAssistant) -> None:
    async with Run(hass, *can_plant()) as run:
        assert _running(run, SENSOR_A) is True
        await _switch(run)
        # The confirmed switch alone: program A no longer runs.
        assert _running(run, SENSOR_A) is False
        await _follow_up(run)
        assert _running(run, SENSOR_B) is True
        assert _running(run, SENSOR_A) is False
        await _switch(run, "A")
        assert _running(run, SENSOR_A) is True
        assert _running(run, SENSOR_B) is False


async def test_the_attribute_follows_the_current_name(hass: HomeAssistant) -> None:
    async with Run(hass, *can_plant()) as run:
        # Without an answer the last name stays within its validity.
        run.cloud.down[PROGRAM] = 500
        await run.cycle()
        assert _running(run, SENSOR_A) is True
        del run.cloud.down[PROGRAM]
        # A reading without a name: no attribute.
        tree = run.cloud.tree
        tree[PROGRAM] = replace(tree[PROGRAM], value="")
        await run.cycle()
        assert _running(run, SENSOR_A) == "none"
        tree[PROGRAM] = replace(tree[PROGRAM], value="A")
        await run.cycle()
        assert _running(run, SENSOR_A) is True


async def test_a_name_without_a_program_marks_none_running(hass: HomeAssistant) -> None:
    async with Run(hass, *can_plant()) as run:
        tree = run.cloud.tree
        tree[PROGRAM] = replace(
            tree[PROGRAM],
            value="C",
            metadata=replace(tree[PROGRAM].metadata, allowed_values=("A", "B", "C")),
        )
        await run.cycle()
        assert _running(run, SENSOR_A) is False


# --- reading again after a write fails no cycle ----------------------------------


def ems_plant() -> tuple[dict[str, Resource], set[str]]:
    """An iCom system on an EMS bus whose first circuit offers the release
    of time program B."""
    from custom_components.bosch_buderus_heating.pointt.models import (
        ResourceReference,
    )

    tree, forbidden = can_plant("EMS2_0")
    tree[RELEASE] = parse_resource(
        {
            "id": RELEASE,
            "type": "stringValue",
            "value": "off",
            "writeable": 1,
            "allowedValues": ["on", "off"],
        },
        path=RELEASE,
    )
    container = "/heatingCircuits/hc1/switchPrograms"
    tree[container] = replace(
        tree[container],
        references=(*tree[container].references, ResourceReference(RELEASE)),
    )
    return tree, forbidden


def _shown(hass: HomeAssistant) -> set[str]:
    return {
        state.entity_id
        for state in hass.states.async_all()
        if state.state != "unavailable"
    }


def _no_outage(run: Run, before: set[str]) -> None:
    """The cycle of the follow-up read counts as answered: no entity became
    unavailable, nothing counts for an outage or for the hold."""
    coordinator = run.coordinator
    assert coordinator.last_update_success
    assert not coordinator._main_cycle_failed
    assert coordinator.cloud_hold.failures == 0
    assert not coordinator.cloud_holding()
    lost = sorted(before - _shown(run.hass))
    assert not lost, lost


async def _write(run: Run, path: str, value: Any) -> None:
    policy = _policy_for_path(path)
    assert policy is not None
    await run.coordinator.async_write_control(path, value, policy)
    await run.hass.async_block_till_done()


async def _regular(run: Run) -> None:
    """A regular cycle in which every group is due."""
    run.clock.now += 3600
    await run.coordinator.async_refresh()
    await run.hass.async_block_till_done()


async def _release_b(run: Run, fail: Any = None) -> list[tuple[str, ...]]:
    """L-12: release program B; the gateway runs it from then on. ``fail``
    sets the failure of the follow-up read (after the write); the request of
    the follow-up read with ``ACTIVE``."""
    await _write(run, RELEASE, "on")
    assert run.cloud.written("PUT") == [("PUT", RELEASE, "on")]
    tree = run.cloud.tree
    tree[ACTIVE] = replace(tree[ACTIVE], value="B")
    if fail is not None:
        fail()
    return [item for item in await _follow_up(run) if ACTIVE in item]


@pytest.mark.parametrize("failure", list(FAILURES.values()), ids=list(FAILURES))
async def test_a_lone_follow_up_read_that_fails_is_no_outage(
    hass: HomeAssistant, failure: int | Exception
) -> None:
    """L-12: the active program, read alone after the release of program B."""
    async with Run(hass, *ems_plant()) as run:
        before = _shown(hass)
        assert run.coordinator.data[ACTIVE].resource.value == "A"
        read = run.cloud.requested(ACTIVE)
        requests = await _release_b(
            run, lambda: run.cloud.down.__setitem__(ACTIVE, failure)
        )
        assert requests == [(ACTIVE,)]
        _no_outage(run, before)
        # Not read again in this cycle, neither on its own, nor paused.
        assert run.cloud.requested(ACTIVE) == read + 1
        assert run.cloud.calls["GET", ACTIVE] == 0
        assert ACTIVE not in run.coordinator._negative_until
        assert ACTIVE not in run.coordinator._urgent_reads
        # Nothing answered: the cycle ends no outage (like one without
        # requests), and the server error is no outage warning either.
        assert run.coordinator._cycle_idle
        assert ACTIVE not in run.coordinator._bulk_server_error_paths
        # The last value stays until the next regular reading brings the new.
        assert run.coordinator.data[ACTIVE].resource.value == "A"
        del run.cloud.down[ACTIVE]
        await _regular(run)
        assert run.cloud.requested(ACTIVE) == read + 2
        assert run.coordinator.data[ACTIVE].resource.value == "B"
        _no_outage(run, before)


@pytest.mark.parametrize(
    "failure", list(REQUEST_FAILURES.values()), ids=list(REQUEST_FAILURES)
)
async def test_a_failed_request_of_follow_up_reads_is_no_outage(
    hass: HomeAssistant, failure: Exception
) -> None:
    """The whole request of the follow-up read fails (a server error, no
    answer in time): no outage, no single read in its place."""
    async with Run(hass, *ems_plant()) as run:
        before = _shown(hass)
        requests = await _release_b(
            run, lambda: run.cloud.request_errors.__setitem__(ACTIVE, failure)
        )
        assert requests == [(ACTIVE,)]
        _no_outage(run, before)
        assert run.cloud.calls["GET", ACTIVE] == 0
        assert run.coordinator._failing_batch_paths == frozenset()
        del run.cloud.request_errors[ACTIVE]
        await _regular(run)
        assert run.coordinator.data[ACTIVE].resource.value == "B"
        _no_outage(run, before)


@pytest.mark.parametrize(
    "failure",
    [*REQUEST_FAILURES.values(), 500, 408],
    ids=[*REQUEST_FAILURES, "500", "408"],
)
async def test_the_readings_after_a_mode_change_fail_no_cycle(
    hass: HomeAssistant, failure: int | Exception
) -> None:
    """P03.4: the readings of a circuit after a new mode, in one request."""
    async with Run(hass, *ems_plant()) as run:
        before = _shown(hass)
        follow = ("/heatingCircuits/hc1/currentRoomSetpoint", ACTIVE, HC_MODE)
        await _write(run, HC_MODE, "manual")
        for path in follow:
            if isinstance(failure, int):
                run.cloud.down[path] = failure
            else:
                run.cloud.request_errors[path] = failure
        gets = dict(run.cloud.calls)
        requests = await _follow_up(run)
        (request,) = [item for item in requests if ACTIVE in item]
        assert set(follow) <= set(request)
        _no_outage(run, before)
        # No single read in the place of a failed one.
        assert all(
            run.cloud.calls["GET", path] == gets.get(("GET", path), 0)
            for path in request
        )
        run.cloud.down.clear()
        run.cloud.request_errors.clear()
        await _regular(run)
        assert run.coordinator.data[HC_MODE].resource.value == "manual"
        _no_outage(run, before)


@pytest.mark.parametrize(
    "failure", [ServiceUnavailable(500), RequestTimeout("slow")], ids=["500", "timeout"]
)
async def test_the_readings_after_a_hot_water_boost_fail_no_cycle(
    hass: HomeAssistant, failure: Exception
) -> None:
    """L-15, L-33: the readings of a hot water circuit after a boost."""
    async with Run(hass, *ems_plant()) as run:
        before = _shown(hass)
        await _write(run, DHW_CHARGE, "start")
        run.cloud.request_errors["/dhwCircuits/dhw1/tdMode"] = failure
        requests = await _follow_up(run)
        (request,) = [item for item in requests if "/dhwCircuits/dhw1/tdMode" in item]
        assert DHW_CHARGE not in request
        _no_outage(run, before)


async def test_a_failed_program_read_with_its_name_is_no_outage(
    hass: HomeAssistant,
) -> None:
    """R-07: the newly active program and its name both without an answer."""
    async with Run(hass, *can_plant()) as run:
        before = _shown(hass)
        await _switch(run)
        run.cloud.down[PROGRAM] = 503
        run.cloud.down[PROGRAM_B] = 503
        requests = await _follow_up(run)
        assert [item for item in requests if PROGRAM_B in item] == [
            (PROGRAM, PROGRAM_B)
        ] or [item for item in requests if PROGRAM_B in item] == [(PROGRAM_B, PROGRAM)]
        _no_outage(run, before)
        assert run.coordinator._programs_to_find() == (PROGRAM_B,)
        # The switch named the new program: the old one keeps "not running"
        # over the failed reading of the name.
        assert _running(run, SENSOR_A) is False


REFUSED_REQUESTS = {
    "403": ResourceForbidden(ACTIVE, 403),
    "404": ResourceNotFound(ACTIVE, 404),
    "428": ResourcePreconditionRequired(ACTIVE, 428),
    "400": UnexpectedHttpStatus(400),
}


@pytest.mark.parametrize(
    "failure", list(REFUSED_REQUESTS.values()), ids=list(REFUSED_REQUESTS)
)
async def test_a_refused_request_of_follow_up_reads_keeps_its_rules(
    hass: HomeAssistant, failure: Exception
) -> None:
    """An explicit answer to the whole request (a refusal, a missing path,
    a precondition, another client error) is no "no answer": the request
    fails as before."""
    async with Run(hass, *ems_plant()) as run:
        requests = await _release_b(
            run, lambda: run.cloud.request_errors.__setitem__(ACTIVE, failure)
        )
        assert requests == [(ACTIVE,)]
        assert not run.coordinator.last_update_success
        assert not run.coordinator._cycle_idle


async def test_the_read_after_an_open_write_is_no_outage(hass: HomeAssistant) -> None:
    """X66: a write whose outcome stays open reads the setting with the next
    cycle; without an answer that cycle is no outage either."""
    async with Run(hass, *ems_plant()) as run:
        run.cloud.ignore_writes.add(RELEASE)
        with pytest.raises(WriteNotConfirmed):
            await _write(run, RELEASE, "on")
        assert RELEASE in run.coordinator._urgent_reads
        before = _shown(hass)
        run.cloud.down[RELEASE] = 503
        run.cloud.requests.clear()
        gets = run.cloud.calls["GET", RELEASE]
        await run.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert [item for item in run.cloud.requests if RELEASE in item] == [(RELEASE,)]
        _no_outage(run, before)
        # No single read in the place of the failed one.
        assert run.cloud.calls["GET", RELEASE] == gets
        assert RELEASE not in run.coordinator._urgent_reads


async def test_a_read_follow_up_leaves_the_rule_with_it(hass: HomeAssistant) -> None:
    """Once its follow-up read answered, a reading read urgently for another
    reason (such as a reading missing after an outage) keeps the usual rule:
    its failure in a request of its own fails the cycle."""
    async with Run(hass, *ems_plant()) as run:
        assert await _release_b(run) == [(ACTIVE,)]
        assert run.coordinator.last_update_success
        assert not run.coordinator._cycle_idle
        run.cloud.down[ACTIVE] = 503
        run.coordinator._urgent_reads.add(ACTIVE)
        run.cloud.requests.clear()
        await run.coordinator.async_refresh()
        await hass.async_block_till_done()
        assert [item for item in run.cloud.requests if ACTIVE in item] == [(ACTIVE,)]
        assert not run.coordinator.last_update_success


async def test_a_follow_up_read_beside_others_is_read_once(hass: HomeAssistant) -> None:
    """In a request with readings due anyway, a failed follow-up read is not
    read again on its own and not paused for being slow."""
    async with Run(hass, *ems_plant()) as run:
        before = _shown(hass)
        coordinator = run.coordinator
        await _write(run, RELEASE, "on")
        run.cloud.down[ACTIVE] = 500
        # The fast group is due when the follow-up timer fires.
        run.clock.now += 121
        requests = await _follow_up(run)
        (request,) = [item for item in requests if ACTIVE in item]
        assert len(request) > 1
        # Not a reading of the fast group: the follow-up alone reads it.
        assert ACTIVE not in coordinator._paths_by_group[PollGroup.FAST]
        assert run.cloud.calls["GET", ACTIVE] == 0
        assert ACTIVE not in coordinator._negative_until
        assert coordinator._server_error_streak.get(ACTIVE) is None
        _no_outage(run, before)


async def test_a_reading_its_group_reads_keeps_the_usual_rules(
    hass: HomeAssistant,
) -> None:
    """A follow-up of a reading whose group is due in the same cycle is a
    regular reading: a slow answer pauses it as before."""
    async with Run(hass, *ems_plant()) as run:
        coordinator = run.coordinator
        run.cloud.down[ACTIVE] = 408
        coordinator._follow_up_pending.add(ACTIVE)
        coordinator._urgent_reads.add(ACTIVE)
        await _regular(run)
        assert ACTIVE in coordinator._negative_until


# --- the outage is still one ------------------------------------------------------


async def test_an_outage_is_found_by_the_next_regular_cycle(
    hass: HomeAssistant,
) -> None:
    async with Run(hass, *ems_plant()) as run:
        before = _shown(hass)
        await _release_b(
            run, lambda: setattr(run.cloud, "bulk_error", ServiceUnavailable(503))
        )
        _no_outage(run, before)
        await _regular(run)
        coordinator = run.coordinator
        assert not coordinator.last_update_success
        assert coordinator.cloud_hold.failures == 1
        run.cloud.bulk_error = None
        await _regular(run)
        assert coordinator.last_update_success
        assert coordinator.data[ACTIVE].resource.value == "B"


async def test_an_outage_with_readings_due_fails_the_cycle(
    hass: HomeAssistant,
) -> None:
    async with Run(hass, *ems_plant()) as run:
        coordinator = run.coordinator
        await _write(run, RELEASE, "on")
        run.cloud.bulk_error = RequestTimeout("slow")
        run.clock.now += 3600
        await _follow_up(run)
        assert not coordinator.last_update_success
        assert coordinator.cloud_hold.failures == 1


async def test_after_an_outage_a_failed_follow_up_read_ends_nothing(
    hass: HomeAssistant,
) -> None:
    """A cycle of follow-up reads alone that got no answer after a failed
    cycle neither ends the outage nor counts as a further failure."""
    async with Run(hass, *ems_plant()) as run:
        coordinator = run.coordinator
        run.cloud.bulk_error = ServiceUnavailable(503)
        await _regular(run)
        assert not coordinator.last_update_success
        failures = coordinator.cloud_hold.failures
        # No group is due now and the fault sources wait (as after a failed
        # cycle without them): only the follow-up read goes out.
        coordinator._advance_groups(tuple(coordinator._poll_intervals), run.clock.now)
        coordinator._fault_reread_due = False
        coordinator._follow_up_reads((ACTIVE,))
        await _follow_up(run)
        run.cloud.requests.clear()
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert run.cloud.requests == [(ACTIVE,)]
        assert not coordinator.last_update_success
        assert coordinator.cloud_hold.failures == failures
