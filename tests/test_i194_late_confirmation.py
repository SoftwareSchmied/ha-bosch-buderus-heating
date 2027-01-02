"""I194: a change that was sent but not confirmed in time, the iCom trace,
the names of the EMS1 levels and the diagnostics counter.

The changes run through the real setup of an iCom system on the EMS1 bus
with a controller FW100 (levels high, low and frost alone) and its real
cycles; only the cloud's answers are scripted. Every value is synthetic.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import confirmation_reads
from custom_components.bosch_buderus_heating.circuit_control_writes import (
    circuit_control_diagnostics,
)
from custom_components.bosch_buderus_heating.circuit_controls import (
    unknown_level_count,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.entity_id_names import _named_reading
from custom_components.bosch_buderus_heating.held_readings import held_snapshot
from custom_components.bosch_buderus_heating.legacy_bus_controls import (
    HC_LEVEL_NAMES,
)
from custom_components.bosch_buderus_heating.name_translations import LANGUAGES
from custom_components.bosch_buderus_heating.pointt import Resource
from custom_components.bosch_buderus_heating.resource_catalog import resource_name
from custom_components.bosch_buderus_heating.write_confirmation import (
    LATE_CONFIRMED,
    NOT_READ,
    UNCHANGED,
    AwaitingConfirmations,
)
from custom_components.bosch_buderus_heating.write_trace import (
    KIND_SETTING,
    WriteTraces,
)
from tests.test_icom_ems1_permanent_levels import FW100, ems1_plant, level_id
from tests.test_icom_legacy_bus_readings import GATEWAY, Run

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

BASE = "/heatingCircuits/hc1/temperatureLevels/"
HIGH, LOW, FROST = BASE + "high", BASE + "low", BASE + "frost"
# The values of the plant: high 5.0, low 6.0, frost 7.0 (``ems1_plant``).
FROST_BEFORE = "7.0"


TRANSLATIONS = Path(__file__).parents[1] / "custom_components" / DOMAIN / "translations"


def load_translation(language: str) -> dict[str, Any]:
    return json.loads((TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8"))


def _resource(path: str, value: object) -> Resource:
    return Resource(path, value=value, has_value=True)


# --- the waits themselves (pure) ------------------------------------------------


def test_a_reading_that_shows_the_value_confirms_late() -> None:
    """I194-01: a later reading with the requested value ends the wait."""
    waits = AwaitingConfirmations()
    waits.start(FROST, lambda item: item.value == 8.0, 0.0)
    assert waits.awaiting(FROST)
    assert waits.observe(_resource(FROST, 7.0)) is None
    assert waits.awaiting(FROST)
    outcome = waits.observe(_resource(FROST, 8.0))
    assert outcome is not None and outcome[0] == LATE_CONFIRMED
    assert not waits.awaiting(FROST)
    assert waits.diagnostics()[LATE_CONFIRMED] == 1


def test_only_the_reading_after_the_last_read_ends_unchanged() -> None:
    """I194-02: another value ends the wait only from the last planned read on;
    no reading by the end ends it unread."""
    waits = AwaitingConfirmations()
    waits.start(FROST, lambda item: item.value == 8.0, 0.0, hint="frost_above_reduced")
    assert waits.due(FROST, 0) and waits.due(FROST, 1)
    assert waits.observe(_resource(FROST, 7.0)) is None
    assert waits.due(FROST, 2)
    outcome = waits.observe(_resource(FROST, 7.0))
    assert outcome is not None
    assert outcome[0] == UNCHANGED and outcome[1].hint == "frost_above_reduced"
    assert not waits.due(FROST, 2)
    waits.start(LOW, lambda item: False, 0.0)
    assert waits.give_up(LOW) is not None and waits.give_up(LOW) is None
    assert waits.diagnostics() == {
        "awaiting": 0,
        "read_delays": [5.0, 15.0, 30.0],
        LATE_CONFIRMED: 0,
        UNCHANGED: 1,
        NOT_READ: 1,
    }


def test_the_outcome_goes_on_the_trace_of_the_unconfirmed_change() -> None:
    """I194-03: the outcome is a fixed code on the last trace of the path,
    never on a confirmed one."""
    traces = WriteTraces()
    now = datetime.now(UTC)
    for path in (FROST, LOW):
        traces.add(
            kind=KIND_SETTING,
            path=path,
            route="local",
            started=now,
            seconds=1.0,
            scope=None,
            sent=True,
            error=None,
        )
    traces.note_late(FROST, UNCHANGED)
    first, second = traces.as_dict()["recent"]
    # Both changes were confirmed: nothing is noted on them.
    assert "late_check" not in first and "late_check" not in second
    from custom_components.bosch_buderus_heating.pointt import WriteNotConfirmed

    traces.add(
        kind=KIND_SETTING,
        path=FROST,
        route="local",
        started=now,
        seconds=12.0,
        scope=None,
        sent=True,
        error=WriteNotConfirmed("x"),
    )
    traces.note_late(FROST, UNCHANGED)
    assert traces.as_dict()["recent"][-1]["late_check"] == UNCHANGED
    assert "late_check" not in traces.as_dict()["recent"][1]


@pytest.mark.parametrize(
    ("value", "low", "expected"),
    [(8.0, 6.0, True), (6.0, 6.0, False), (5.5, 6.0, False), (8.0, None, False)],
)
def test_the_frost_hint_compares_with_the_reduced_temperature(
    value: float, low: float | None, expected: bool
) -> None:
    """I194-04: only a frost protection temperature above the last reading of
    the reduced temperature of its own circuit gets the hint."""
    data = {} if low is None else {LOW: MagicMock(resource=_resource(LOW, low))}
    coordinator = MagicMock(data=data)
    assert confirmation_reads.frost_above_reduced(coordinator, FROST, value) is (
        expected
    )
    assert not confirmation_reads.frost_above_reduced(coordinator, HIGH, 99.0)


# --- the counter of unknown levels ------------------------------------------------


def test_the_levels_of_an_ems1_circuit_are_no_unknown_levels(
    hass: HomeAssistant,
) -> None:
    """I194-05: high, low and frost of an EMS1 circuit get numbers and are not
    counted as unknown; another unknown level still is."""
    tree, _forbidden = ems1_plant({"hc1": FW100})
    party = BASE + "party"
    tree[party] = _resource(party, 20.0)
    coordinator = MagicMock()
    coordinator.resources = tree
    coordinator.control_context.return_value = _ems1_context()
    coordinator.gateway = MagicMock(device_type="icom")
    report = circuit_control_diagnostics(coordinator)
    assert report["unknown_temperature_levels"] == 1
    # Without a plant that operates them they stay unknown, as before.
    assert unknown_level_count(tree) == 4


def _ems1_context():
    from tests.test_icom_legacy_bus import EMS1

    return EMS1


# --- the names of the levels ------------------------------------------------------


def test_every_language_names_the_levels_like_their_numbers() -> None:
    """I194-06: the readings of the EMS1 and CAN levels carry the names of the
    numbers (``legacy_bus_level_*``) in every language, never the path."""
    for language in LANGUAGES:
        numbers = load_translation(language)["entity"]["number"]
        for level in HC_LEVEL_NAMES:
            expected = numbers[f"legacy_bus_level_{level}"]["name"]
            assert resource_name(BASE + level, language=language) == expected
    assert resource_name(HIGH, language="de") == "Komforttemperatur"
    assert resource_name(FROST, language="en") == "Frost protection temperature"
    # The other levels keep their names.
    assert resource_name(BASE + "eco", language="en") == "Setback temperature"
    assert resource_name("/dhwCircuits/dhw1/temperatureLevels/high", language="en") == (
        "Start threshold Comfort"
    )


def test_the_renamed_levels_keep_their_entity_ids() -> None:
    """I194-07: the numbers and readings of the levels leave the rename round
    (X114), so their entity IDs stay; other numbers do not."""

    def entry(domain: str, unique_id: str) -> Any:
        return SimpleNamespace(domain=domain, unique_id=unique_id)

    for level in HC_LEVEL_NAMES:
        assert _named_reading(entry("number", f"{GATEWAY}:{level_id('hc1', level)}"))
        reading = f"{GATEWAY}:heatingCircuits:hc2:temperatureLevels:{level}"
        assert _named_reading(entry("sensor", reading))
    assert not _named_reading(entry("number", f"{GATEWAY}:{level_id('hc1', 'eco')}"))
    assert not _named_reading(
        entry("number", f"{GATEWAY}:dhwCircuits:dhw1:temperatureLevels:high:control")
    )


async def test_an_fw100_circuit_names_its_levels_and_keeps_entity_ids(
    hass: HomeAssistant,
) -> None:
    """I194-08: number and reading are named "Comfort temperature" ... instead
    of "High"; registered entity IDs and unique IDs stay as they are, and the
    readings stay (not removed, not switched over)."""
    run = Run(hass, *ems1_plant({"hc1": FW100}))
    registry = er.async_get(hass)
    kept = registry.async_get_or_create(
        "number",
        DOMAIN,
        f"{GATEWAY}:{level_id('hc1', 'high')}",
        config_entry=run.entry,
        suggested_object_id="icom_heating_circuit_1_high",
    )
    reading = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{GATEWAY}:heatingCircuits:hc1:temperatureLevels:frost",
        config_entry=run.entry,
        suggested_object_id="icom_heating_circuit_1_frost",
    )
    async with run:
        names = {level: run.entity(level_id("hc1", level), "number") for level in FW100}
        expected = {
            "high": "Comfort temperature",
            "low": "Reduced temperature",
            "frost": "Frost protection temperature",
        }
        for level, item in names.items():
            assert item.original_name.endswith(expected[level]), item.original_name
            assert item.unique_id == f"{GATEWAY}:{level_id('hc1', level)}"
        assert names["high"].entity_id == kept.entity_id
        sensor = run.entity("heatingCircuits:hc1:temperatureLevels:frost")
        assert sensor.entity_id == reading.entity_id
        assert "Frost protection temperature" in sensor.original_name
        assert sensor.original_name.rsplit(" ", 1)[-1] != "Frost"


# --- an unconfirmed change on real cycles ------------------------------------------


@contextmanager
def _notices() -> Iterator[MagicMock]:
    with (
        patch.object(confirmation_reads.pn, "async_create") as created,
        patch.object(confirmation_reads.pn, "async_dismiss"),
    ):
        yield created


class PlannedReads:
    """The planned reads and the end of the waits on a clock of the test.

    The reads 5, 15 and 30 seconds after a change and the end after a minute
    are planned with ``async_call_later``; here they run in order of their
    time when the test lets the time pass (``until``), never by the wall
    clock, so a slow machine changes nothing. A request for a cycle is not
    held back by the cool-down of the coordinator: the planned reads lie at
    least ten seconds apart, longer than that cool-down."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass
        self.now = 0.0
        self._jobs: list[list[Any]] = []

    def call_later(self, _hass: HomeAssistant, delay: float, job: Any) -> Any:
        item = [self.now + float(delay), len(self._jobs), job, False]
        self._jobs.append(item)

        def cancel() -> None:
            item[3] = True

        return cancel

    @property
    def pending(self) -> int:
        return sum(not item[3] for item in self._jobs)

    async def until(self, seconds: float) -> None:
        """Let the time pass up to ``seconds`` after the start of the test."""
        while due := [
            item for item in self._jobs if not item[3] and item[0] <= seconds
        ]:
            item = min(due, key=lambda entry: (entry[0], entry[1]))
            item[3] = True
            self.now = item[0]
            self.hass.async_run_hass_job(item[2], dt_util.utcnow())
            await self.hass.async_block_till_done()
        self.now = max(self.now, seconds)


@contextmanager
def _planned_reads(hass: HomeAssistant, coordinator: Any) -> Iterator[PlannedReads]:
    planned = PlannedReads(hass)
    debouncer = coordinator._debounced_refresh
    cooldown = debouncer.cooldown
    debouncer.cooldown = 0
    try:
        with patch.object(confirmation_reads, "async_call_later", planned.call_later):
            yield planned
    finally:
        debouncer.cooldown = cooldown


async def _set(hass: HomeAssistant, entity_id: str, value: float) -> None:
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity_id, "value": value}, blocking=True
    )


def _quiet_read_backs(run: Run) -> list[float]:
    sleeps: list[float] = []

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    run.coordinator._write_service._sleep = sleep
    return sleeps


async def test_a_frost_value_not_taken_over_keeps_the_reading_and_says_why(
    hass: HomeAssistant,
) -> None:
    """I194-09: a frost protection temperature above the reduced temperature
    is never taken over. Its number stays shown with the last value and the
    attribute ``awaiting_confirmation`` (before: unavailable), only it is
    read again 5, 15 and 30 seconds later, and then the reading applies with
    a notice of its own. Nothing is sent again."""
    async with Run(hass, *ems1_plant({"hc1": FW100})) as run:
        await run.cycle()
        sleeps = _quiet_read_backs(run)
        frost = run.entity(level_id("hc1", "frost"), "number").entity_id
        run.cloud.ignore_writes.add(FROST)
        with _notices() as created, _planned_reads(hass, run.coordinator) as planned:
            with pytest.raises(HomeAssistantError) as raised:
                await _set(hass, frost, 8.0)
            assert raised.value.translation_key == (
                "write_not_confirmed_frost_above_reduced"
            )
            assert sleeps == [1.0, 2.0, 3.0, 4.0]
            state = hass.states.get(frost)
            assert state.state == FROST_BEFORE
            assert state.attributes["awaiting_confirmation"] is True
            # Only the entities that mark it show the waiting reading; every
            # other one (here the held reading as the other entities ask
            # for it) keeps it unavailable as before.
            assert held_snapshot(run.coordinator, FROST).available is False
            assert held_snapshot(run.coordinator, FROST, awaiting=True).available
            reads = run.cloud.requested(FROST)
            run.cloud.requests.clear()
            run.cloud.single.clear()
            for seconds in (5.5, 15.5):
                await planned.until(seconds)
                assert hass.states.get(frost).attributes["awaiting_confirmation"]
            # Only the setting itself was read again, once per planned read.
            assert run.cloud.all_requested() == {FROST}
            assert run.cloud.requested(FROST) == 2
            created.assert_not_called()
            await planned.until(30.5)
            assert run.cloud.requested(FROST) == 3
            state = hass.states.get(frost)
            assert state.state == FROST_BEFORE
            assert "awaiting_confirmation" not in state.attributes
            created.assert_called_once()
            message, title = created.call_args.args[1:3]
            assert "must not be above the reduced temperature" in message
            assert title.endswith(": change not taken over so far")
            assert "Frost protection temperature" in title
        trace = run.coordinator.write_traces.as_dict()["recent"][-1]
        assert trace["late_check"] == UNCHANGED
        assert run.cloud.written("PUT") == [("PUT", FROST, 8.0)]
        assert reads >= 1
        report = run.coordinator.write_confirmations.diagnostics()
        assert report[UNCHANGED] == 1 and report["awaiting"] == 0


async def test_a_change_taken_over_late_is_confirmed_by_a_planned_read(
    hass: HomeAssistant,
) -> None:
    """I194-10: the gateway takes the change only after the read-back; the read
    15 seconds later confirms it, the later read is not made and no notice
    comes. A frost value below the reduced temperature has the usual
    message."""
    async with Run(hass, *ems1_plant({"hc1": FW100})) as run:
        await run.cycle()
        _quiet_read_backs(run)
        frost = run.entity(level_id("hc1", "frost"), "number").entity_id
        # Taken over with the sixth read after the request: 4 read-backs,
        # the read after 5 seconds, then the one after 15 seconds.
        run.cloud.adopt_after[FROST] = 6
        with _notices() as created, _planned_reads(hass, run.coordinator) as planned:
            with pytest.raises(HomeAssistantError) as raised:
                await _set(hass, frost, 5.5)
            assert raised.value.translation_key == "write_not_confirmed"
            await planned.until(5.5)
            state = hass.states.get(frost)
            assert state.state == FROST_BEFORE
            assert state.attributes["awaiting_confirmation"] is True
            await planned.until(15.5)
            state = hass.states.get(frost)
            assert state.state == "5.5"
            assert "awaiting_confirmation" not in state.attributes
            run.cloud.requests.clear()
            run.cloud.single.clear()
            await planned.until(61.0)
            assert run.cloud.requested(FROST) == 0
            created.assert_not_called()
        trace = run.coordinator.write_traces.as_dict()["recent"][-1]
        assert trace["late_check"] == LATE_CONFIRMED
        assert run.cloud.written("PUT") == [("PUT", FROST, 5.5)]


async def test_no_reading_after_the_change_ends_the_wait_unavailable(
    hass: HomeAssistant,
) -> None:
    """I194-11: the gateway answers none of the planned reads (a server error
    for the setting): after 60 seconds the wait ends, the number is
    unavailable as before (C33) and nothing is sent again."""
    from custom_components.bosch_buderus_heating.pointt import ServiceUnavailable

    async with Run(hass, *ems1_plant({"hc1": FW100})) as run:
        await run.cycle()
        _quiet_read_backs(run)
        low = run.entity(level_id("hc1", "low"), "number").entity_id
        run.cloud.ignore_writes.add(LOW)
        with _notices() as created, _planned_reads(hass, run.coordinator) as planned:
            with pytest.raises(HomeAssistantError):
                await _set(hass, low, 7.5)
            run.cloud.down[LOW] = 503
            run.cloud.get_errors[LOW] = ServiceUnavailable(503)
            for seconds in (5.5, 15.5, 30.5):
                await planned.until(seconds)
                state = hass.states.get(low)
                assert state.state == "6.0", seconds
                assert state.attributes["awaiting_confirmation"] is True
            await planned.until(61.0)
            assert hass.states.get(low).state == "unavailable"
            created.assert_not_called()
        trace = run.coordinator.write_traces.as_dict()["recent"][-1]
        assert trace["late_check"] == NOT_READ
        assert run.cloud.written("PUT") == [("PUT", LOW, 7.5)]


async def test_a_further_change_while_waiting_is_read_live_and_ends_the_wait(
    hass: HomeAssistant,
) -> None:
    """I194-12: a change of the same setting while the first one awaits
    confirmation reads the setting live first (never the shown value as
    current), is confirmed and ends the wait; no planned read follows."""
    async with Run(hass, *ems1_plant({"hc1": FW100})) as run:
        await run.cycle()
        _quiet_read_backs(run)
        high = run.entity(level_id("hc1", "high"), "number").entity_id
        run.cloud.ignore_writes.add(HIGH)
        with _notices() as created, _planned_reads(hass, run.coordinator) as planned:
            with pytest.raises(HomeAssistantError):
                await _set(hass, high, 21.0)
            assert run.coordinator.awaiting(HIGH)
            run.cloud.ignore_writes.discard(HIGH)
            run.cloud.requests.clear()
            run.cloud.single.clear()
            await _set(hass, high, 21.5)
            assert run.cloud.requested(HIGH) >= 2  # live read and read-back
            assert not run.coordinator.awaiting(HIGH)
            state = hass.states.get(high)
            assert state.state == "21.5"
            assert "awaiting_confirmation" not in state.attributes
            run.cloud.requests.clear()
            run.cloud.single.clear()
            await planned.until(61.0)
            # At most the read of the next cycle after the first change
            # (X66); none of the three planned reads.
            assert run.cloud.requested(HIGH) <= 1
            created.assert_not_called()
        assert run.cloud.written("PUT") == [("PUT", HIGH, 21.0), ("PUT", HIGH, 21.5)]


async def test_a_change_taken_over_after_the_last_read_removes_its_notice(
    hass: HomeAssistant,
) -> None:
    """I194-14: the gateway takes the change over only after the read 30
    seconds later. The notice says that it has not been taken over so far; the
    next regular reading with the requested value counts it as confirmed late
    and removes the notice."""
    async with Run(hass, *ems1_plant({"hc1": FW100})) as run:
        await run.cycle()
        _quiet_read_backs(run)
        frost = run.entity(level_id("hc1", "frost"), "number").entity_id
        run.cloud.ignore_writes.add(FROST)
        with (
            patch.object(confirmation_reads.pn, "async_create") as created,
            patch.object(confirmation_reads.pn, "async_dismiss") as dismissed,
            _planned_reads(hass, run.coordinator) as planned,
        ):
            with pytest.raises(HomeAssistantError):
                await _set(hass, frost, 6.5)
            for seconds in (5.5, 15.5, 30.5):
                await planned.until(seconds)
            created.assert_called_once()
            assert created.call_args.args[2].endswith(": change not taken over so far")
            notice = created.call_args.args[3]
            dismissed.assert_not_called()
            report = run.coordinator.write_confirmations.diagnostics()
            assert (report[UNCHANGED], report[LATE_CONFIRMED]) == (1, 0)
            # Taken over late: the next regular cycle reads it.
            run.cloud.tree[FROST] = replace(run.cloud.tree[FROST], value=6.5)
            await run.cycle()
            assert hass.states.get(frost).state == "6.5"
            dismissed.assert_called_once_with(hass, notice)
            # A later reading changes nothing more.
            await run.cycle()
            dismissed.assert_called_once()
        trace = run.coordinator.write_traces.as_dict()["recent"][-1]
        assert trace["late_check"] == LATE_CONFIRMED
        report = run.coordinator.write_confirmations.diagnostics()
        assert (report[UNCHANGED], report[LATE_CONFIRMED]) == (0, 1)
        assert run.cloud.written("PUT") == [("PUT", FROST, 6.5)]


async def test_a_room_controller_change_gets_no_notice_of_its_own(
    hass: HomeAssistant,
) -> None:
    """I194-15: a room controller contract says itself that the controller may
    take a change over late (up to an hour). Its setting is read again and
    marked like every other, but no notice says "not taken over" after 30
    seconds; a later regular reading still confirms it, counted once by
    each counter."""
    from tests.helpers.rrc_cloud import Clock
    from tests.test_rrc_w0_setup import (
        MANUAL,
        PACKAGE,
        RRC_GATEWAY,
        _entity_id,
        _set_number,
        _setup,
        _teardown,
        ct200,
    )

    cloud, clock = ct200(), Clock()
    with patch(f"{PACKAGE}.async_migrate_entry", AsyncMock(return_value=True)):
        entry, coordinator, _sleeps, stack = await _setup(
            hass, cloud, RRC_GATEWAY, clock
        )
    try:
        number = _entity_id(
            hass, "number", "gateway-one:zones:zn1:manualTemperatureHeating:control"
        )
        before = hass.states.get(number).state
        cloud.ignore_writes.add(MANUAL)
        with _notices() as created, _planned_reads(hass, coordinator) as planned:
            with pytest.raises(HomeAssistantError) as raised:
                await _set_number(hass, number, 22.5)
            assert raised.value.translation_key == "rrc_write_pending_confirmation"
            state = hass.states.get(number)
            assert state.state == before
            assert state.attributes["awaiting_confirmation"] is True
            cloud.requests.clear()
            cloud.single.clear()
            for seconds in (5.5, 15.5, 30.5):
                await planned.until(seconds)
            assert cloud.requested(MANUAL) == 3
            assert "awaiting_confirmation" not in hass.states.get(number).attributes
            created.assert_not_called()
            report = coordinator.write_confirmations.diagnostics()
            assert report[UNCHANGED] == 1
            # Taken over within the hour of the controller.
            cloud.tree[MANUAL] = replace(cloud.tree[MANUAL], value=22.5)
            clock.now += 1200
            await coordinator.async_refresh()
            await hass.async_block_till_done()
            assert hass.states.get(number).state == "22.5"
            created.assert_not_called()
        report = coordinator.write_confirmations.diagnostics()
        assert (report[UNCHANGED], report[LATE_CONFIRMED]) == (0, 1)
        assert coordinator.rrc_write_stats.snapshot("core")["late_confirmed"] == 1
        assert cloud.written("PUT") == [("PUT", MANUAL, 22.5)]
    finally:
        await coordinator.async_shutdown()
        await _teardown(hass, entry, stack)


def test_only_the_marking_entities_show_a_waiting_reading() -> None:
    """I194-16: the last reading of a change awaiting confirmation is shown
    only by the entities that carry the attribute awaiting_confirmation
    (number, select, switch, water heater); every other entity asks without
    it and keeps the setting unavailable until a reading decides."""
    package = Path(__file__).parents[1] / "custom_components" / DOMAIN
    asking = {
        path.name
        for path in package.glob("*.py")
        if "awaiting=True" in path.read_text(encoding="utf-8")
    }
    assert asking == {
        "number.py",
        "select.py",
        "switch.py",
        "pointt_water_heater.py",
    }
    marking = {
        path.name
        for path in package.glob("*.py")
        if "awaiting_attributes(" in path.read_text(encoding="utf-8")
    }
    assert asking <= marking
