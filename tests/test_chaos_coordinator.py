"""Stateful chaos runs over the real coordinator of a set-up cloud entry.

A Hypothesis state machine drives the K40 plant of the golden master (real
config entry, real setup, real platforms) through random sequences of
polling cycles, time passing, changes through Home Assistant's own actions
(numbers, selections, switches, the heating circuit, the hot water, holidays),
failures of the cloud (each HTTP status, no answer in time, answers that
could not be read, slow answers), restarts, reloads and option changes, and
through work that overlaps: a change while a cycle reads, two changes of the
same control at once, a reload or restart while a change is on its way.
After every step it checks what must always hold:

- a change is sent at most once per path (two changes at once: at most
  twice), and every change ends;
- nothing logs an error or a traceback, and no action raises anything but
  Home Assistant's own errors;
- a polling cycle never reads with the deadline or the send window of a
  change (they belong to the task of the change);
- once the cloud answers again and every pause is over, every entity that
  was available after the first start is available again, the fault
  readings show what they showed then, and no new repair note is left;
- an unloaded entry leaves no task, timer or event listener behind, and a
  removed one no repair note.

The profile "ci" runs a few short sequences in a fixed order; the profile
"chaos" (BBH_HYPOTHESIS_PROFILE=chaos) runs long random ones,
``BBH_CHAOS_EXAMPLES`` limits how many.
"""

from __future__ import annotations

import asyncio
import os
import time
from contextlib import ExitStack, suppress
from datetime import date, timedelta
from typing import Any

import pytest
from homeassistant.components.calendar import DATA_COMPONENT as CALENDARS
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from custom_components.bosch_buderus_heating.const import (
    DOMAIN,
    RATE_LIMIT_ISSUE_PREFIX,
)
from tests.ha_test_helpers import async_fire_time_changed
from tests.helpers.chaos_coordinator import (
    FAILURES,
    STATUSES,
    WRITABLE,
    Action,
    ChaosCloud,
    Leftovers,
    LogWatch,
    LoopBridge,
    available_entities,
    call_action,
    chaos_patches,
    draw_action,
    run_machine,
    writes_per_path,
)
from tests.helpers.managed_runtime import wait_for_sources

pytestmark = [pytest.mark.chaos, pytest.mark.usefixtures("enable_custom_integrations")]

CHAOS = os.environ.get("BBH_HYPOTHESIS_PROFILE") == "chaos"
PLANT = "k40_cloud"
# Longer than every pause after a failure (rate limit, circuit breaker,
# gateway timeout, refused paths): afterwards everything is due again.
RECOVERY_SECONDS = 6 * 3600
CALENDAR = "calendar.heating_holiday_periods"
FIRST_DAY = date(2026, 12, 1)
# Home Assistant's error line when the cloud rejects the sign-in.
SIGN_IN_REQUIRED = "Connection requires sign-in"
# The one error line of an outage that lasts (refresh_outage.py).
OUTAGE_LASTS = "No usable cloud data for"
# How long a start may wait for its source (seconds on the clock of the
# test): a start right after another one waits a little.
STARTUP_SECONDS = 900
# How slowly the cloud answers: the loop runs this often before an answer.
DELAYS = (0, 0, 3, 30)


def _golden() -> Any:
    from tests import test_x40_golden as golden

    return golden


class CloudPlant(RuleBasedStateMachine):
    """One installation of the K40 plant on the fake cloud."""

    hass: Any = None
    freezer: Any = None

    def __init__(self) -> None:
        super().__init__()
        golden = _golden()
        self.bridge = LoopBridge(self.hass, self.freezer)
        self.gateway = golden.PLANTS[PLANT].gateway
        self.cloud = ChaosCloud(TREE, forbidden=set(), missing_as_500=False)
        self.stack = ExitStack()
        self.stack.enter_context(
            chaos_patches(self.cloud, time.monotonic, self.gateway)
        )
        # Expected errors without a traceback: the one error line of an
        # outage that lasts, and the end of the polling after a rejected
        # sign-in (Home Assistant's own line).
        self.watch = LogWatch(OUTAGE_LASTS, SIGN_IN_REQUIRED)
        self.stack.enter_context(self.watch.watching())
        self.leftovers = Leftovers(self.hass)
        self.entry = golden.managed_entry(self.hass, self.gateway)
        self.loaded = False
        try:
            self.bridge.run(self._start)
            assert self.source is not None, f"The plant did not start: {self._phases()}"
        except BaseException:
            self.stack.close()
            raise
        # The plant as it settles with an answering cloud (the fault sources
        # and the start-up readings follow the first cycles).
        self._settle()
        self.baseline = self._available()
        self.issues = self._issues()
        self.faults = self._faults()

    # ------------------------------------------------------------ helpers
    @property
    def source(self) -> Any:
        """The coordinator of the plant; None while its source is not up
        (the cloud refused the start, the sign-in is rejected)."""
        owner = getattr(self.entry, "runtime_data", None)
        connections = getattr(owner, "connections", None)
        if connections is None:
            return None
        for key in connections.snapshot.bindings:
            if (source := connections.source_data(key)) is not None:
                return source
        return None

    def _phases(self) -> Any:
        owner = getattr(self.entry, "runtime_data", None)
        connections = getattr(owner, "connections", None)
        if connections is None:
            return self.entry.state
        return (
            self.entry.state,
            {
                key: connections.connection_phase(key)
                for key in connections.snapshot.connections
            },
            {
                key: connections.source_phase(key)
                for key in connections.snapshot.bindings
            },
        )

    def _diagnosis(self) -> str:
        source = self.source
        if source is None:
            return f"no source: {self._phases()}"
        now = time.monotonic()
        recent = [(r.method, r.path[:60]) for r in self.cloud.log[-6:]]
        return (
            f"phases {self._phases()} success {source.last_update_success} "
            f"error {source.last_exception!r} down {source.cloud_down_reason()} "
            f"circuit {source._circuit_open_until - now:.0f} "
            f"backoff {source._cloud_backoff_until - now:.0f} "
            f"requests {len(self.cloud.log)} recent {recent}"
        )

    def _advance(self, seconds: float) -> None:
        """The clock of the test moves on (wall clock, loop time and the
        monotonic clock together); what is due by then runs."""
        self.freezer.tick(timedelta(seconds=seconds))

    async def _passes(self, seconds: float) -> None:
        self._advance(seconds)
        async_fire_time_changed(self.hass)
        await self.hass.async_block_till_done()

    async def _started(self) -> None:
        """The entry is loaded; its source comes up as the cloud allows (the
        bridge lets the clock move on while the start waits)."""
        await self.hass.async_block_till_done()
        for _ in range(STARTUP_SECONDS // 30):
            if self.source is not None:
                break
            await asyncio.sleep(30)
        self.loaded = True

    async def _start(self) -> None:
        self.leftovers.mark()
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self._started()

    async def _stop(self) -> None:
        self.loaded = False
        assert await self.hass.config_entries.async_unload(self.entry.entry_id)
        await self.hass.async_block_till_done()
        # What the entry saved with a delay is written now.
        await self._passes(3600)
        left = self.leftovers.found()
        assert not left, f"An unloaded entry left behind: {left}"

    async def _reload(self) -> None:
        self.loaded = False
        assert await self.hass.config_entries.async_reload(self.entry.entry_id)
        await self._started()

    def _entities(self) -> list[er.RegistryEntry]:
        return [
            item
            for item in er.async_entries_for_config_entry(
                er.async_get(self.hass), self.entry.entry_id
            )
            if item.disabled_by is None
        ]

    def _available(self) -> set[str]:
        return available_entities(self.hass, self.entry.entry_id)

    def _issues(self) -> set[str]:
        return {
            issue_id
            for domain, issue_id in ir.async_get(self.hass).issues
            if domain == DOMAIN
        }

    def _faults(self) -> dict[str, Any]:
        result = {}
        for item in self._entities():
            if "fault" not in item.unique_id and "notification" not in item.unique_id:
                continue
            state = self.hass.states.get(item.entity_id)
            if state is not None:
                result[item.entity_id] = (state.state, dict(state.attributes))
        return result

    def _writable(self) -> list[str]:
        return sorted(
            entity_id
            for entity_id in self._available()
            if entity_id.split(".", 1)[0] in WRITABLE
        )

    def _cycle_requests_free(self, since: int) -> None:
        bad = [
            request
            for request in self.cloud.log[since:]
            if request.in_cycle and (request.deadline or request.window)
        ]
        assert not bad, f"A polling cycle read with a change's deadline: {bad}"

    def _sent_at_most(self, since: int, times: int, what: str) -> None:
        more = {
            key: count
            for key, count in writes_per_path(self.cloud, since).items()
            if count > times
        }
        assert not more, f"{what}: sent more than {times} time(s): {more}"

    def _action(self, data: st.DataObject) -> Action | None:
        return draw_action(self.hass, self._writable(), data)

    async def _call(self, action: Action) -> None:
        await call_action(self.hass, action)

    async def _refresh(self) -> None:
        if (source := self.source) is not None:
            await source.async_refresh()

    # ------------------------------------------------------------- rules
    @precondition(lambda self: self.loaded)
    @rule()
    def refresh(self) -> None:
        since = len(self.cloud.log)

        async def run() -> None:
            self._advance(60)
            await self._refresh()
            await self.hass.async_block_till_done()

        self.bridge.run(run)
        self._cycle_requests_free(since)

    @precondition(lambda self: self.loaded)
    @rule(seconds=st.sampled_from((5, 30, 61, 300, 900, 3600)))
    def time_passes(self, seconds: int) -> None:
        since = len(self.cloud.log)

        async def run() -> None:
            await self._passes(seconds)

        self.bridge.run(run)
        self._cycle_requests_free(since)

    @rule(failure=st.sampled_from(FAILURES), delay=st.sampled_from(DELAYS))
    def cloud_fails(self, failure: int | str, delay: int) -> None:
        self.cloud.read_failure = failure
        self.cloud.delay = delay

    @rule(status=st.sampled_from(STATUSES), data=st.data())
    def readings_fail(self, status: int, data: st.DataObject) -> None:
        chosen = data.draw(
            st.lists(st.sampled_from(PATHS), min_size=1, max_size=8), label="paths"
        )
        for path in chosen:
            self.cloud.item_failures[path] = status

    @rule(failure=st.sampled_from(FAILURES), applied=st.booleans())
    def writes_fail(self, failure: int | str, applied: bool) -> None:
        self.cloud.write_failure = failure
        self.cloud.write_applied = applied

    @rule(delay=st.sampled_from(DELAYS))
    def cloud_heals(self, delay: int) -> None:
        self.cloud.heal()
        self.cloud.delay = delay

    @precondition(lambda self: self.loaded)
    @rule(data=st.data())
    def change(self, data: st.DataObject) -> None:
        action = self._action(data)
        if action is None:
            return
        since_writes, since = len(self.cloud.writes), len(self.cloud.log)

        async def run() -> None:
            await self._call(action)
            await self.hass.async_block_till_done()

        self.bridge.run(run)
        self._sent_at_most(since_writes, 1, f"{action}")
        self._cycle_requests_free(since)

    @precondition(lambda self: self.loaded)
    @rule(
        first=st.integers(0, 60),
        days=st.integers(0, 20),
        summary=st.sampled_from(("Trip", "", "Ferien ä", "x" * 60)),
    )
    def holiday(self, first: int, days: int, summary: str) -> None:
        start = FIRST_DAY + timedelta(days=first)
        since_writes = len(self.cloud.writes)

        async def run() -> None:
            await self._call(
                (
                    "calendar",
                    "create_event",
                    {
                        "entity_id": CALENDAR,
                        "start_date": start.isoformat(),
                        "end_date": (start + timedelta(days=days + 1)).isoformat(),
                        "summary": summary,
                    },
                )
            )
            await self.hass.async_block_till_done()

        if self.hass.states.get(CALENDAR) is None:
            return
        self.bridge.run(run)
        self._sent_at_most(since_writes, 1, "holiday")

    @precondition(lambda self: self.loaded)
    @rule(data=st.data())
    def holiday_removed(self, data: st.DataObject) -> None:
        async def events() -> list[str]:
            entity = self.hass.data[CALENDARS].get_entity(CALENDAR)
            if entity is None:
                return []
            found = await entity.async_get_events(
                self.hass,
                dt_util.as_utc(dt_util.start_of_local_day(FIRST_DAY)),
                dt_util.as_utc(
                    dt_util.start_of_local_day(FIRST_DAY + timedelta(days=120))
                ),
            )
            return [event.uid for event in found if event.uid]

        uids = self.bridge.run(events)
        if not uids:
            return
        uid = data.draw(st.sampled_from(uids), label="holiday")
        since_writes = len(self.cloud.writes)

        async def run() -> None:
            entity = self.hass.data[CALENDARS].get_entity(CALENDAR)
            if entity is not None:
                with suppress(HomeAssistantError):
                    await entity.async_delete_event(uid)
            await self.hass.async_block_till_done()

        self.bridge.run(run)
        self._sent_at_most(since_writes, 1, "holiday removed")

    @precondition(lambda self: self.loaded)
    @rule(data=st.data(), delay=st.sampled_from((3, 30)))
    def change_while_a_cycle_reads(self, data: st.DataObject, delay: int) -> None:
        action = self._action(data)
        if action is None:
            return
        self.cloud.delay = max(self.cloud.delay, delay)
        since_writes, since = len(self.cloud.writes), len(self.cloud.log)

        async def run() -> None:
            self._advance(60)
            await asyncio.gather(self._refresh(), self._call(action))
            await self.hass.async_block_till_done()

        self.bridge.run(run)
        self._sent_at_most(since_writes, 1, f"{action} during a cycle")
        self._cycle_requests_free(since)

    @precondition(lambda self: self.loaded)
    @rule(data=st.data(), delay=st.sampled_from((0, 3, 30)))
    def two_changes_at_once(self, data: st.DataObject, delay: int) -> None:
        first = self._action(data)
        # The same control, with the same or another value.
        second = self._action(data)
        if first is None or second is None:
            return
        if data.draw(st.booleans(), label="same value"):
            second = first
        elif second[2]["entity_id"] != first[2]["entity_id"]:
            second = self._action_on(first[2]["entity_id"], data)
        self.cloud.delay = max(self.cloud.delay, delay)
        since_writes, since = len(self.cloud.writes), len(self.cloud.log)

        async def run() -> None:
            await asyncio.gather(self._call(first), self._call(second))
            await self.hass.async_block_till_done()

        self.bridge.run(run)
        self._sent_at_most(since_writes, 2, f"{first} and {second}")
        self._cycle_requests_free(since)

    def _action_on(self, entity_id: str, data: st.DataObject) -> Action:
        action = draw_action(self.hass, [entity_id], data)
        assert action is not None
        return action

    @precondition(lambda self: self.loaded)
    @rule(data=st.data(), restart=st.booleans(), wait=st.integers(0, 40))
    def reload_while_changing(
        self, data: st.DataObject, restart: bool, wait: int
    ) -> None:
        action = self._action(data)
        if action is None:
            return
        self.cloud.delay = max(self.cloud.delay, 3)
        since_writes = len(self.cloud.writes)

        async def run() -> None:
            change = asyncio.ensure_future(self._call(action))
            for _ in range(wait):
                await asyncio.sleep(0)
            if restart:
                await self._stop()
                await self._start()
            else:
                await self._reload()
            await change
            await self.hass.async_block_till_done()

        self.bridge.run(run)
        self._sent_at_most(since_writes, 1, f"{action} during a reload")

    @precondition(lambda self: self.loaded)
    @rule()
    def restart(self) -> None:
        self.bridge.run(self._stop)
        self.bridge.run(self._start)

    @precondition(lambda self: self.loaded)
    @rule()
    def reload(self) -> None:
        self.bridge.run(self._reload)

    @precondition(lambda self: self.loaded)
    @rule(profile=st.sampled_from(("standard", "cloud_friendly")))
    def options_change(self, profile: str) -> None:
        async def run() -> None:
            self.hass.config_entries.async_update_entry(
                self.entry, options={**self.entry.options, "polling_profile": profile}
            )
            await self.hass.async_block_till_done()
            await self._started()

        self.bridge.run(run)

    # -------------------------------------------------------- invariants
    @invariant()
    def nothing_logged_an_error(self) -> None:
        assert not self.watch.records, self.watch.lines()

    def teardown(self) -> None:
        try:
            if self.loaded:
                self._recover()
                self.bridge.run(self._stop)
        finally:
            try:
                self.bridge.run(self._remove)
            finally:
                self.stack.close()

    def _settle(self) -> None:
        """Time passes with an answering cloud: every pause ends, every
        reading is due and read again."""
        for _ in range(4):

            async def run() -> None:
                await self._passes(RECOVERY_SECONDS)
                await self._refresh()
                await self.hass.async_block_till_done()

            self.bridge.run(run)

    def _sign_in_rejected(self) -> bool:
        owner = getattr(self.entry, "runtime_data", None)
        connections = getattr(owner, "connections", None)
        return connections is not None and bool(connections.pending_reauthentication)

    def _recover(self) -> None:
        """All of the cloud answers, the pauses are over: everything is back."""
        self.cloud.heal()
        self._settle()
        # A start still under way (slow answers) needs turns of the loop, not
        # only a later clock: wait for the source as after a start or reload.
        self.bridge.run(self._started)
        if self._sign_in_rejected():
            # Only the user can sign in again: Home Assistant asks for it.
            flows = [
                flow
                for flow in self.hass.config_entries.flow.async_progress_by_handler(
                    DOMAIN
                )
                if flow["context"].get("source") == SOURCE_REAUTH
                and flow["context"].get("entry_id") == self.entry.entry_id
            ]
            assert flows, "A rejected sign-in asks for no new sign-in"
            # Signed in again, the entry starts anew.
            self.bridge.run(self._stop)
            self.bridge.run(self._start)
            self._settle()
        missing = sorted(self.baseline - self._available())
        assert not missing, (
            f"Still unavailable after the cloud recovered: {len(missing)} "
            f"{missing[:5]} {self._diagnosis()}"
        )
        assert self._faults() == self.faults
        # The note about repeated rate limits stays until it is dealt with: it
        # offers the cloud-friendly polling profile.
        left = {
            issue_id
            for issue_id in self._issues() - self.issues
            if not issue_id.startswith(RATE_LIMIT_ISSUE_PREFIX)
        }
        assert not left, f"Repair notes left after the cloud recovered: {left}"

    async def _remove(self) -> None:
        await self.hass.config_entries.async_remove(self.entry.entry_id)
        await self.hass.async_block_till_done()
        left = {
            issue_id for issue_id in self._issues() if self.entry.entry_id in issue_id
        }
        assert not left, f"A removed entry left its repair notes: {left}"


def _tree() -> dict[str, Any]:
    return dict(_golden().k40_tree())


TREE = _tree()
PATHS = sorted(TREE)


async def _warm_up(hass, freezer) -> None:
    """Start and remove the plant once: the components of Home Assistant it
    loads stay loaded with their listeners, which no entry leaves behind."""
    golden = _golden()
    gateway = golden.PLANTS[PLANT].gateway
    cloud = ChaosCloud(TREE, forbidden=set(), missing_as_500=False)
    entry = golden.managed_entry(hass, gateway)
    with chaos_patches(cloud, time.monotonic, gateway):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        await hass.config_entries.async_remove(entry.entry_id)
        freezer.tick(timedelta(hours=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


def _settings() -> settings:
    if CHAOS:
        # An example takes about 15 seconds alone (100 took 24 minutes) and
        # longer next to the other chaos tests: 500 ran past the timeout of
        # an hour (seed 22), 60 leave room for twice as long.
        return settings(
            settings.default,
            max_examples=int(os.environ.get("BBH_CHAOS_EXAMPLES", "60")),
            stateful_step_count=60,
            suppress_health_check=(HealthCheck.too_slow,),
        )
    return settings(
        settings.default,
        max_examples=8,
        stateful_step_count=12,
        suppress_health_check=(HealthCheck.too_slow,),
    )


async def test_the_cloud_plant_stays_consistent_through_random_sequences(
    hass, freezer
) -> None:
    golden = _golden()
    freezer.move_to(golden.FROZEN)
    await _warm_up(hass, freezer)
    CloudPlant.hass, CloudPlant.freezer = hass, freezer
    try:
        await run_machine(
            hass, lambda: run_state_machine_as_test(CloudPlant, settings=_settings())
        )
    finally:
        CloudPlant.hass = CloudPlant.freezer = None
