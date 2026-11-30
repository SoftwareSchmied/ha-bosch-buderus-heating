"""Stateful chaos runs over the holidays of an iCom system without a cloud.

A system set up without a cloud account (local access only) reads the
holiday slots of its gateway like every other reading (simulated gateway:
real HTTP and encryption, real time). Holidays are changed only through the
cloud: the calendar offers no change, and a change asked for anyway (the
calendar entity, Home Assistant's action, the options dialog) is refused
before any request. A Hypothesis state machine changes the slots in the app,
lets the gateway fail and heal, asks for changes, reloads and restarts.
After every step it checks:

- the gateway gets no write request, and a change asked for reads nothing;
- the calendar and the dialog raise nothing but Home Assistant's own
  errors, and nothing logs an error or a traceback;
- the private file with the empty value of a free slot holds only a known
  empty value and is gone once the entry is removed;
- once the gateway answers again, the calendar shows the gateway's holidays
  with their last day as the inclusive end.
"""

from __future__ import annotations

import asyncio
import os
from contextlib import ExitStack, suppress
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from homeassistant.components.calendar import DATA_COMPONENT as CALENDARS
from homeassistant.components.calendar.const import CalendarEntityFeature
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from custom_components.bosch_buderus_heating.legacy_holidays import (
    ICOM_EMPTY_PERIODS,
)
from tests.helpers.chaos_coordinator import Leftovers, LogWatch, LoopBridge, run_machine
from tests.helpers.chaos_icom_holidays import SLOTS, period, slot_path
from tests.test_icom_local_plant import (
    ROOM,
    cycle,
    entry_for,
    registered,
    started,
    view_of,
)
from tests.test_icom_source import fast, gateway

__all__ = ("fast", "gateway")
pytestmark = [
    pytest.mark.chaos,
    pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled", "fast"),
]

CHAOS = os.environ.get("BBH_HYPOTHESIS_PROFILE") == "chaos"
CALENDAR = "calendar.icom_holiday_periods"
CLOUD_ACCOUNT = "action_needs_cloud_account"
RECOVERY_SECONDS = 20.0
STATUSES = (403, 404, 429, 500, 503)
WRITES = CalendarEntityFeature.CREATE_EVENT | CalendarEntityFeature.UPDATE_EVENT
WRITES |= CalendarEntityFeature.DELETE_EVENT
SOME_DAY = date(2031, 3, 1)


def _holidays(gateway: Any) -> set[tuple[date, date]]:
    """The gateway's holidays as the calendar shows them (exclusive end)."""
    found = set()
    for number in SLOTS:
        document = gateway.documents.get(slot_path(number, "startStop"))
        value = document.get("value") if document else None
        if not isinstance(value, str) or value in ICOM_EMPTY_PERIODS:
            continue
        start, end = (date.fromisoformat(part) for part in value.split("/"))
        found.add((start, end + timedelta(days=1)))
    return found


async def _events(hass: Any) -> set[tuple[date, date]]:
    entity = hass.data[CALENDARS].get_entity(CALENDAR)
    if entity is None:
        return set()
    events = await entity.async_get_events(
        hass, datetime(2000, 1, 1, tzinfo=UTC), datetime(2101, 1, 1, tzinfo=UTC)
    )
    return {(event.start, event.end) for event in events}


async def _ask(hass: Any, call: Any) -> str:
    """One change asked for; only Home Assistant's own errors are answers."""
    try:
        await call()
    except HomeAssistantError as err:
        return getattr(err, "translation_key", None) or type(err).__name__
    finally:
        await hass.async_block_till_done()
    return "done"


class LocalHolidays(RuleBasedStateMachine):
    """One iCom system without a cloud, on the simulated gateway."""

    hass: Any = None
    gateway: Any = None

    def __init__(self) -> None:
        super().__init__()
        self.bridge = LoopBridge(self.hass)
        self.stack = ExitStack()
        self.watch = LogWatch()
        self.stack.enter_context(self.watch.watching())
        self.leftovers = Leftovers(self.hass)
        self._heal()
        self.gateway.writes.clear()
        self.entry = entry_for(self.hass, self.gateway)
        self.loaded = False
        # X104 (20-02): a failure of the gateway happened in this run (see
        # ``IcomSystem`` in test_chaos_icom_local.py).
        self.disturbed = False
        try:
            self.bridge.run(self._start)
        except BaseException:
            self.bridge.run(self._remove)
            self.stack.close()
            raise

    # ------------------------------------------------------------ helpers
    def _heal(self) -> None:
        gateway = self.gateway
        gateway.hang_next = 0
        gateway.delay = 0.0
        gateway.status = None
        gateway.retry_after = None
        gateway.path_status.clear()

    async def _until(self, predicate: Any, seconds: float) -> bool:
        """Whether ``predicate`` holds within ``seconds`` of real time while
        the loop runs (a loaded machine does not cut the wait short)."""
        left = self.bridge.deadline(seconds)
        while not predicate():
            if left() <= 0:
                return False
            # A wait that does not end is cut off at the deadline as well.
            with suppress(TimeoutError):
                async with asyncio.timeout(left()):
                    await self.hass.async_block_till_done()
                    await asyncio.sleep(0.05)
        return True

    def _ready(self) -> bool:
        try:
            view = view_of(self.entry)
        except Exception:
            return False
        return bool(view.last_update_success and view.data)

    async def _start(self) -> None:
        self.leftovers.mark()
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self._until(lambda: ROOM in registered(self.hass, self.entry), 20)
        await self._ready_on_a_healthy_gateway()
        self.loaded = True

    async def _ready_on_a_healthy_gateway(self) -> None:
        """Wait until the entry is ready; without a failure so far it must
        be ready within the time, without any help."""
        ready = await self._until(self._ready, 20)
        assert ready or self.disturbed, "Not ready on a healthy gateway"

    async def _stop(self) -> None:
        self.loaded = False
        assert await self.hass.config_entries.async_unload(self.entry.entry_id)
        await self.hass.async_block_till_done()
        await asyncio.sleep(0.3)
        await self.hass.async_block_till_done()
        left = self.leftovers.found()
        assert not left, f"An unloaded entry left behind: {left}"

    async def _remove(self) -> None:
        await self.hass.config_entries.async_remove(self.entry.entry_id)
        await self.hass.async_block_till_done()
        assert not self._stored(), "A removed entry left its file"

    def _stored(self) -> dict[str, Any]:
        storage = self.hass.data.get("storage_mock", {})
        return {key: value for key, value in storage.items() if "marker" in key}

    def _asked(self, run: Any) -> str:
        """A change asked for: nothing is written, nothing is read for it."""
        requests, writes = len(self.gateway.requests), len(self.gateway.writes)
        end = self.bridge.run(run)
        assert self.gateway.writes[writes:] == [], self.gateway.writes[writes:]
        holiday = [
            path for path in self.gateway.requests[requests:] if "holidayModes" in path
        ]
        assert holiday == [], f"A change asked for read {holiday}"
        return end

    # ------------------------------------------------------------- rules
    @precondition(lambda self: self.loaded)
    @rule()
    def a_cycle(self) -> None:
        self.bridge.run(lambda: cycle(self.hass, view_of(self.entry)))

    @rule(status=st.sampled_from(STATUSES), hang=st.booleans())
    def gateway_fails(self, status: int, hang: bool) -> None:
        self.disturbed = True
        if hang:
            self.gateway.hang_next = 2
        else:
            self.gateway.status = status
            self.gateway.retry_after = "1" if status == 429 else None

    @rule()
    def gateway_heals(self) -> None:
        self._heal()

    @rule(
        number=st.sampled_from(SLOTS),
        first=st.integers(-30, 400),
        days=st.integers(0, 20),
        free=st.sampled_from((None, *sorted(ICOM_EMPTY_PERIODS))),
    )
    def app_changes(self, number: int, first: int, days: int, free: str | None) -> None:
        start = SOME_DAY + timedelta(days=first)
        value = free or period(start, start + timedelta(days=days))
        self.gateway.value(slot_path(number, "startStop"), value)

    @precondition(lambda self: self.loaded)
    @rule(first=st.integers(0, 60), days=st.integers(1, 14), action=st.booleans())
    def create_asked(self, first: int, days: int, action: bool) -> None:
        start = SOME_DAY + timedelta(days=first)
        end = start + timedelta(days=days)
        entity = self.hass.data[CALENDARS].get_entity(CALENDAR)
        if entity is None and not action:
            # No calendar to ask: a start (or reload) whose first discovery
            # still waits for the gateway has not set it up yet.
            return
        state = self.hass.states.get(CALENDAR)
        # Home Assistant's action leaves out an unavailable calendar.
        skipped = state is None or state.state == "unavailable"

        async def run() -> str:
            if action:
                return await _ask(
                    self.hass,
                    lambda: self.hass.services.async_call(
                        "calendar",
                        "create_event",
                        {
                            "entity_id": CALENDAR,
                            "start_date": start.isoformat(),
                            "end_date": end.isoformat(),
                            "summary": "Away",
                        },
                        blocking=True,
                    ),
                )
            return await _ask(
                self.hass,
                lambda: entity.async_create_event(
                    dtstart=start, dtend=end, summary="Away"
                ),
            )

        # Home Assistant's action needs the calendar to offer it.
        end_of = self._asked(run)
        assert end_of in (CLOUD_ACCOUNT, "service_not_supported") or (
            action and skipped and end_of == "done"
        ), end_of

    @precondition(lambda self: self.loaded)
    @rule(pick=st.integers(0, 4), delete=st.booleans(), shift=st.integers(-3, 20))
    def change_asked(self, pick: int, delete: bool, shift: int) -> None:
        entity = self.hass.data[CALENDARS].get_entity(CALENDAR)
        if entity is None:
            return  # not set up yet (see create_asked)
        events = self.bridge.run(
            lambda: entity.async_get_events(
                self.hass,
                datetime(2000, 1, 1, tzinfo=UTC),
                datetime(2101, 1, 1, tzinfo=UTC),
            )
        )
        if not events:
            return
        event = events[pick % len(events)]

        async def run() -> str:
            if delete:
                return await _ask(
                    self.hass, lambda: entity.async_delete_event(event.uid)
                )
            start = event.start + timedelta(days=shift)
            return await _ask(
                self.hass,
                lambda: entity.async_update_event(
                    event.uid,
                    {
                        "dtstart": start,
                        "dtend": start + timedelta(days=3),
                        "summary": event.summary,
                    },
                ),
            )

        assert self._asked(run) == CLOUD_ACCOUNT

    @precondition(lambda self: self.loaded)
    @rule()
    def dialog_asked(self) -> None:
        async def run() -> str:
            options = self.hass.config_entries.options
            result = await options.async_init(self.entry.entry_id)
            if result["type"] is FlowResultType.MENU and "holidays" in result.get(
                "menu_options", ()
            ):
                result = await options.async_configure(
                    result["flow_id"], {"next_step_id": "holidays"}
                )
            if result["type"] is not FlowResultType.ABORT:
                options.async_abort(result["flow_id"])
            await self.hass.async_block_till_done()
            return str(result.get("reason"))

        self._asked(run)

    @precondition(lambda self: self.loaded)
    @rule(restart=st.booleans())
    def reload(self, restart: bool) -> None:
        async def run() -> None:
            if restart:
                await self._stop()
                await self._start()
            else:
                self.loaded = False
                assert await self.hass.config_entries.async_reload(self.entry.entry_id)
                await self._ready_on_a_healthy_gateway()
                self.loaded = True

        self.bridge.run(run)

    @precondition(lambda self: self.loaded)
    @rule()
    def recovers(self) -> None:
        self._heal()
        wanted = _holidays(self.gateway)

        async def shown() -> bool:
            async def matches() -> bool:
                view = view_of(self.entry)
                # The pause after failed cycles is over (it lasts minutes of
                # real time; not under test here).
                view._circuit_open_until = 0.0
                await cycle(self.hass, view)
                return await _events(self.hass) == wanted

            # The gateway is read in real time: cycles until the calendar
            # matches, for a limited time while the loop runs.
            left = self.bridge.deadline(RECOVERY_SECONDS)
            while left() > 0:
                if await matches():
                    return True
                await asyncio.sleep(0.2)
            return False

        assert self.bridge.run(shown), (
            f"The calendar shows {sorted(self.bridge.run(lambda: _events(self.hass)))}"
            f", the gateway {sorted(wanted)}"
        )

    # -------------------------------------------------------- invariants
    @invariant()
    def nothing_logged_an_error(self) -> None:
        assert not self.watch.records, self.watch.lines()

    @invariant()
    def the_calendar_offers_no_change(self) -> None:
        state = self.hass.states.get(CALENDAR)
        if state is not None and "supported_features" in state.attributes:
            assert not state.attributes["supported_features"] & WRITES, state

    @invariant()
    def the_empty_value_is_a_known_one(self) -> None:
        for value in self._stored().values():
            assert value["data"] == {"marker": value["data"]["marker"]}
            assert value["data"]["marker"] in ICOM_EMPTY_PERIODS

    def teardown(self) -> None:
        try:
            if self.loaded:
                self.recovers()
                self.bridge.run(self._stop)
        finally:
            try:
                self.bridge.run(self._remove)
            finally:
                self.stack.close()


def _settings() -> settings:
    if CHAOS:
        return settings(
            settings.default,
            # Real time on the simulated gateway: a third of the examples.
            max_examples=max(1, int(os.environ.get("BBH_CHAOS_EXAMPLES", "300")) // 3),
            stateful_step_count=25,
            suppress_health_check=(HealthCheck.too_slow,),
        )
    return settings(
        settings.default,
        max_examples=2,
        stateful_step_count=8,
        suppress_health_check=(HealthCheck.too_slow,),
    )


async def test_the_holidays_of_a_system_without_a_cloud_stay_consistent(
    hass, gateway, hass_storage
) -> None:
    # The components loaded by the first start stay loaded (no checks).
    entry, _view = await started(hass, gateway)
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    hass.data["storage_mock"] = hass_storage
    LocalHolidays.hass, LocalHolidays.gateway = hass, gateway
    try:
        await run_machine(
            hass,
            lambda: run_state_machine_as_test(LocalHolidays, settings=_settings()),
        )
    finally:
        LocalHolidays.hass = LocalHolidays.gateway = None


# --- the fixed case found by the run above -----------------------------------


async def test_a_system_without_a_cloud_changes_no_holiday_in_the_calendar(
    hass, gateway
) -> None:
    """Holidays are changed only through the cloud: the calendar of a system
    without a cloud account offers no change and refuses one asked for
    anyway, before any request, with that reason; the holidays stay shown."""
    entry, view = await started(hass, gateway)
    await cycle(hass, view)
    state = hass.states.get(CALENDAR)
    assert not state.attributes["supported_features"] & WRITES
    entity = hass.data[CALENDARS].get_entity(CALENDAR)
    (event,) = await entity.async_get_events(
        hass, datetime(2000, 1, 1, tzinfo=UTC), datetime(2101, 1, 1, tzinfo=UTC)
    )
    requests = len(gateway.requests)
    for call in (
        lambda: entity.async_create_event(
            dtstart=date(2031, 12, 1), dtend=date(2031, 12, 4), summary="Away"
        ),
        lambda: entity.async_update_event(
            event.uid,
            {
                "dtstart": date(2031, 12, 1),
                "dtend": date(2031, 12, 4),
                "summary": event.summary,
            },
        ),
        lambda: entity.async_delete_event(event.uid),
    ):
        with pytest.raises(ServiceValidationError) as refused:
            await call()
        assert refused.value.translation_key == CLOUD_ACCOUNT
    assert gateway.requests[requests:] == [] and gateway.writes == []
    assert all(
        snapshot.available
        for path, snapshot in view.data.items()
        if path.startswith("/system/holidayModes/hm")
    )
    assert await _events(hass) == {(event.start, event.end)}
    await hass.config_entries.async_unload(entry.entry_id)
