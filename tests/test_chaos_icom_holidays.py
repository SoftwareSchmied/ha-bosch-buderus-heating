"""Stateful chaos runs over the holidays of an iCom gateway.

A Hypothesis state machine drives the golden iCom plant (real config entry,
real setup, real platforms) whose five holiday slots behave like a chosen
gateway (``tests/helpers/chaos_icom_holidays.py``): a KM200 with iCom
(circuits only once a slot has its dates, no delete resource, a delete
command refused or taken, its own empty value), a gateway with a delete
resource, one without or with a fixed temperature. Holidays are created,
changed and deleted through the calendar (Home Assistant's action and its
calendar entity) and the options dialog, also with input that is not valid;
reads and writes of the slots fail once or until the cloud heals (each HTTP
status, no answer, an answer that could not be read, a write applied
anyway); the app changes a slot between two steps and between two requests
of a change; days pass, so holidays end; Home Assistant restarts and the
entry reloads. After every change it checks:

- each step of a change sends at most one request; only a new holiday of a
  KM200 sends its circuits a second time, and only after its dates;
- a deletion sends the delete command at most once, and the empty value of
  a free slot only after the gateway refused it (HTTP 4xx, also earlier
  while Home Assistant runs), only a value the gateway showed; a refused
  delete command is not sent again;
- nothing sent restores an earlier value (no rollback), and input that is
  not valid sends nothing;
- a gateway with a delete resource deletes and creates exactly as before
  (each field once, in the usual order, the delete command and nothing
  else);
- a change that sent nothing (refused, a rate limit) leaves the holiday
  shown as read just before;
- the calendar and the dialog raise nothing but Home Assistant's own
  errors, and nothing logs an error or a traceback;
- the private file with the empty value exists only for a gateway without
  delete resources, holds only a known empty value and is gone once the
  entry is removed;
- once the cloud answers again, the calendar shows the gateway's holidays
  with their last day as the inclusive end, and the readings of the slots
  are the gateway's.

The profile "ci" runs a few short sequences in a fixed order; the profile
"chaos" (BBH_HYPOTHESIS_PROFILE=chaos) runs long random ones,
``BBH_CHAOS_EXAMPLES`` limits how many.
"""

from __future__ import annotations

import asyncio
import os
import time
from collections import Counter
from contextlib import ExitStack
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from homeassistant.components.calendar import DATA_COMPONENT as CALENDARS
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    initialize,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.legacy_holidays import (
    ICOM_EMPTY_PERIODS,
)
from tests.ha_test_helpers import async_fire_time_changed
from tests.helpers.chaos_coordinator import (
    Leftovers,
    LogWatch,
    LoopBridge,
    chaos_patches,
    run_machine,
)
from tests.helpers.chaos_icom_holidays import (
    BEHAVIOURS,
    CIRCUITS,
    DHW_MODES,
    FAILURES,
    FIX_MODE,
    HC_MODES,
    SLOTS,
    Behaviour,
    Failure,
    HolidayCloud,
    Slot,
    calendar_days,
    holiday_patches,
    period,
    slot_of,
)

pytestmark = [pytest.mark.chaos, pytest.mark.usefixtures("enable_custom_integrations")]

CHAOS = os.environ.get("BBH_HYPOTHESIS_PROFILE") == "chaos"
PLANT = "icom_gateway"
# The day of the golden master (its clock); holidays are drawn around it.
FIRST_DAY = date(2026, 11, 20)
# Longer than every pause after a failure (rate limit, circuit breaker).
RECOVERY_SECONDS = 6 * 3600
# Home Assistant's error lines of a cloud that does not answer for long.
OUTAGE_LASTS = "No usable cloud data for"
SIGN_IN_REQUIRED = "Connection requires sign-in"
# The usual order of the fields of a change (each at most once).
ORDER = ("dhwMode", "hcMode", "fixTemperature", "assignedTo", "startStop")
CIRCUIT_CHOICES = (("hc1",), ("dhw1",), ("hc1", "dhw1"), ())
# Input that is not valid and must send nothing.
INVALID = (
    "end_before_start",
    "empty_value",
    "year_2101",
    "no_circuit",
    "mode_not_offered",
    "recurring",
)


def _golden() -> Any:
    from tests import test_x40_golden as golden

    return golden


def _slot_strategy() -> st.SearchStrategy[dict[int, Slot]]:
    """The holidays a gateway starts with: some ended (P08.1), some ahead."""
    one = st.tuples(
        st.integers(-60, 90),
        st.integers(0, 20),
        st.sampled_from(CIRCUIT_CHOICES),
        st.sampled_from(HC_MODES),
    )
    return st.dictionaries(st.sampled_from(SLOTS), one, max_size=5).map(
        lambda drawn: {
            number: Slot(
                period(
                    FIRST_DAY + timedelta(days=first),
                    FIRST_DAY + timedelta(days=first + length),
                ),
                list(circuits),
                hc_mode,
            )
            for number, (first, length, circuits, hc_mode) in drawn.items()
        }
    )


class IcomHolidays(RuleBasedStateMachine):
    """One iCom gateway behind the cloud and its holiday slots."""

    hass: Any = None
    freezer: Any = None
    # Each run has a gateway of its own: Home Assistant's registry keeps the
    # entities of a removed entry, and a new entry with the same IDs in the
    # same test instance would get them back (not what an installation does).
    runs = 0

    def __init__(self) -> None:
        super().__init__()
        self.stack = ExitStack()
        self.started = False
        self.loaded = False

    # ------------------------------------------------------------ set-up
    @initialize(behaviour=st.sampled_from(BEHAVIOURS), slots=_slot_strategy())
    def start(self, behaviour: Behaviour, slots: dict[int, Slot]) -> None:
        golden = _golden()
        self.bridge = LoopBridge(self.hass, self.freezer)
        IcomHolidays.runs += 1
        self.gateway = replace(
            golden.PLANTS[PLANT].gateway, gateway_id=f"gateway-{IcomHolidays.runs}"
        )
        self.calendar_id = ""
        tree, forbidden = golden._icom_tree()
        self.cloud = HolidayCloud(tree, forbidden, behaviour, slots)
        self.behaviour = behaviour
        self.stack.enter_context(
            chaos_patches(self.cloud, time.monotonic, self.gateway)
        )
        self.stack.enter_context(holiday_patches(self.cloud))
        self.watch = LogWatch(OUTAGE_LASTS, SIGN_IN_REQUIRED)
        self.stack.enter_context(self.watch.watching())
        self.leftovers = Leftovers(self.hass)
        self.entry = golden.managed_entry(self.hass, self.gateway)
        # The delete command was refused while Home Assistant runs.
        self.delete_refused = False
        # Every empty value the gateway has shown.
        self.markers = {behaviour.marker}
        # How often the app changed a slot.
        self.app_moves = 0
        self.started = True
        self.bridge.run(self._start)
        assert self.source is not None, "The plant did not start"
        self.calendar_id = er.async_get(self.hass).async_get_entity_id(
            "calendar", DOMAIN, f"{self.gateway.gateway_id}:holiday_periods"
        )
        assert self.calendar_id
        self._settle()

    # ------------------------------------------------------------ helpers
    @property
    def source(self) -> Any:
        owner = getattr(self.entry, "runtime_data", None)
        connections = getattr(owner, "connections", None)
        if connections is None:
            return None
        for key in connections.snapshot.bindings:
            if (source := connections.source_data(key)) is not None:
                return source
        return None

    def _advance(self, seconds: float) -> None:
        self.freezer.tick(timedelta(seconds=seconds))

    async def _passes(self, seconds: float) -> None:
        self._advance(seconds)
        async_fire_time_changed(self.hass)
        await self.hass.async_block_till_done()

    async def _started(self) -> None:
        await self.hass.async_block_till_done()
        for _ in range(30):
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
        await self._passes(3600)
        left = self.leftovers.found()
        assert not left, f"An unloaded entry left behind: {left}"

    async def _refresh(self) -> None:
        if (source := self.source) is not None:
            await source.async_refresh()
        await self.hass.async_block_till_done()

    def _settle(self) -> None:
        for _ in range(3):

            async def run() -> None:
                await self._passes(RECOVERY_SECONDS)
                await self._refresh()

            self.bridge.run(run)

    def _today(self) -> date:
        return self.source.holiday_today()

    def _calendar(self) -> Any:
        return self.hass.data[CALENDARS].get_entity(self.calendar_id)

    async def _events(self) -> list[Any]:
        entity = self._calendar()
        if entity is None:
            return []
        return list(
            await entity.async_get_events(
                self.hass,
                datetime(2000, 1, 1, tzinfo=UTC),
                datetime(2101, 1, 1, tzinfo=UTC),
            )
        )

    def _markers_stored(self) -> dict[str, Any]:
        storage = self.hass.data.get("storage_mock", {})
        return {
            key: value for key, value in storage.items() if "icom_holiday_marker" in key
        }

    # ---------------------------------------------------- the checks
    def _check_writes(
        self, since: int, operation: str, wanted: dict[str, Any] | None
    ) -> None:
        """What a change sent: once per step, nothing rolled back."""
        sent = self.cloud.sent[since:]
        delete_refused_before = self.delete_refused
        if not sent:
            return
        slots = {slot_of(item.path) for item in sent}
        assert len(slots) == 1, f"{operation} wrote to several slots: {sent}"
        fields = [item.path.rsplit("/", 1)[-1] for item in sent]
        counts = Counter(fields)
        once = {field: count for field, count in counts.items() if count > 1}
        once.pop("assignedTo", None)
        assert not once, f"{operation} sent a step twice: {sent}"
        assert counts["assignedTo"] <= 2, f"{operation}: circuits 3 times: {sent}"
        if counts["assignedTo"] == 2:
            first = fields.index("assignedTo")
            second = fields.index("assignedTo", first + 1)
            assert operation == "create", f"{operation}: circuits twice: {sent}"
            assert "startStop" in fields[first + 1 : second], (
                f"The circuits went twice without the dates between: {sent}"
            )
        if operation == "delete":
            assert set(fields) <= {"delete", "startStop"}, sent
            for item in sent:
                if item.path.endswith("/delete"):
                    assert item.value == "TRUE", sent
                else:
                    assert item.value in ICOM_EMPTY_PERIODS, sent
                    assert item.value in self.markers, (
                        f"An empty value the gateway never showed: {sent}"
                    )
            if "startStop" in fields:
                assert self.behaviour.without_delete, sent
                refused_now = any(
                    item.path.endswith("/delete") and item.refused for item in sent
                )
                assert refused_now or (
                    delete_refused_before and "delete" not in fields
                ), f"The empty value without a refused delete command: {sent}"
            if delete_refused_before:
                assert "delete" not in fields, (
                    f"A refused delete command was sent again: {sent}"
                )
            if not self.behaviour.without_delete:
                assert fields == ["delete"], sent
        else:
            assert "delete" not in fields, sent
            for item in sent:
                field = item.path.rsplit("/", 1)[-1]
                if field == "startStop":
                    assert item.value not in ICOM_EMPTY_PERIODS, sent
                if wanted is None or wanted.get(field) is None:
                    continue
                expected = wanted[field]
                value = set(item.value) if isinstance(item.value, list) else item.value
                assert value == expected, (
                    f"{operation} sent {field}={item.value!r}, wanted "
                    f"{expected!r} (a rollback?): {sent}"
                )
            if self.behaviour.keeps_free_circuits:
                # As before: each field once, in the usual order.
                order = [ORDER.index(field) for field in fields]
                assert order == sorted(order), f"{operation} order: {sent}"
        for item in sent:
            if (
                item.path.endswith("/delete")
                and item.refused
                and self.behaviour.without_delete
            ):
                self.delete_refused = True

    def _check_shown_after_nothing_sent(self, since: int, reads_failed: int) -> None:
        """A change that sent nothing that may have changed the slot (refused,
        a rate limit, nothing at all) leaves its readings shown as read."""
        sent = self.cloud.sent[since:]
        if any(item.outcome != "refused" for item in sent):
            return
        if self.cloud.failed_reads != reads_failed or self.source is None:
            return
        slots = {slot_of(item.path) for item in sent}
        for path, snapshot in self.source.data.items():
            if slot_of(path) in slots and path.count("/") == 4:
                assert snapshot.available, (
                    f"{path} not shown after a change that changed nothing: "
                    f"{snapshot!r}"
                )

    def _check_display(self) -> None:
        """The calendar and the slot readings show the gateway."""
        source = self.source
        assert source is not None
        for path, snapshot in source.data.items():
            if slot_of(path) is None or path.count("/") != 4:
                continue
            expected = self.cloud.resource(path)
            if isinstance(expected, int):
                continue
            assert snapshot.available, f"{path} unavailable after recovery"
            assert (snapshot.resource.value, snapshot.resource.values) == (
                expected.value,
                expected.values,
            ), f"{path} shows {snapshot.resource!r}, the gateway {expected!r}"
        shown = {(event.start, event.end) for event in self.bridge.run(self._events)}
        assert shown == calendar_days(self.cloud), (
            f"The calendar shows {sorted(shown)}, the gateway "
            f"{sorted(calendar_days(self.cloud))}"
        )

    # ---------------------------------------------------- the changes
    async def _calendar_call(self, call: Any) -> str:
        try:
            await call()
        except HomeAssistantError as err:
            return getattr(err, "translation_key", None) or type(err).__name__
        except Exception as err:
            if _schema_error(err):
                return "invalid_data"  # Home Assistant's own check of the action
            raise
        finally:
            await self.hass.async_block_till_done()
        return "done"

    async def _flow(self, choose: str, values: dict[str, Any] | None) -> str:
        """Run the options dialog: open the holidays, choose ``choose``
        ("create" or the number of a listed holiday), save ``values`` (None:
        delete). Returns the end: a reason, an error or "done"."""
        options = self.hass.config_entries.options
        result = await options.async_init(self.entry.entry_id)
        flow_id = result.get("flow_id")
        try:
            return await self._flow_steps(options, result, choose, values)
        except InvalidData:
            # The form itself refuses the value (the frontend shows it at
            # the field); nothing reaches the integration.
            return "invalid_data"
        finally:
            if flow_id is not None and any(
                flow["flow_id"] == flow_id for flow in options.async_progress()
            ):
                options.async_abort(flow_id)
            await self.hass.async_block_till_done()

    async def _flow_steps(
        self,
        options: Any,
        result: Any,
        choose: str,
        values: dict[str, Any] | None,
    ) -> str:
        flow_id = result.get("flow_id")
        if True:
            if result["type"] is FlowResultType.MENU:
                result = await options.async_configure(
                    flow_id, {"next_step_id": "holidays"}
                )
            if result["type"] is not FlowResultType.FORM:
                return str(result.get("reason"))
            if result["step_id"] == "holidays":
                field = next(iter(result["data_schema"].schema.values()))
                listed = [
                    option["value"]
                    for option in field.config["options"]
                    if option["value"] != "back"
                    and not option["value"].startswith("mode:")
                ]
                if choose == "create":
                    picks = [item for item in listed if item.startswith("create")]
                else:
                    picks = [item for item in listed if not item.startswith("create")]
                    picks = picks[int(choose) % len(picks) :][:1] if picks else []
                if not picks:
                    return "nothing_to_choose"
                result = await options.async_configure(
                    flow_id, {"holiday_period": picks[0]}
                )
            if result["type"] is not FlowResultType.FORM:
                return str(result.get("reason"))
            if choose != "create" and result["step_id"].startswith("new_"):
                # An empty calendar opens the form of a new holiday at once.
                return "nothing_to_choose"
            draft = _form_input(result)
            if values is None:
                if "holiday_delete" not in draft:
                    return "no_delete"
                result = await options.async_configure(
                    flow_id, {**draft, "holiday_delete": True}
                )
                if result["type"] is FlowResultType.FORM:
                    result = await options.async_configure(
                        flow_id, {"confirm_delete": True}
                    )
            else:
                draft.update(
                    {key: value for key, value in values.items() if key in draft}
                )
                result = await options.async_configure(flow_id, draft)
            if result["type"] is FlowResultType.FORM:
                return str((result.get("errors") or {}).get("base", "form"))
            return str(result.get("reason") or result["type"])
        return "done"

    def _change(self, operation: str, wanted: dict[str, Any] | None, run: Any) -> str:
        since, reads_failed = len(self.cloud.sent), self.cloud.failed_reads
        end = self.bridge.run(run)
        self._check_writes(since, operation, wanted)
        self._check_shown_after_nothing_sent(since, reads_failed)
        return end

    # ------------------------------------------------------------- rules
    @precondition(lambda self: self.loaded)
    @rule()
    def refresh(self) -> None:
        async def run() -> None:
            await self._passes(60)
            await self._refresh()

        self.bridge.run(run)

    @precondition(lambda self: self.loaded)
    @rule(days=st.integers(1, 30))
    def days_pass(self, days: int) -> None:
        async def run() -> None:
            await self._passes(days * 86400)
            await self._refresh()

        self.bridge.run(run)

    @rule(
        method=st.sampled_from(("GET", "PUT", "BULK")),
        failure=st.sampled_from(FAILURES),
        times=st.sampled_from((1, 2, None)),
        applied=st.booleans(),
    )
    def cloud_fails(
        self, method: str, failure: int | str, times: int | None, applied: bool
    ) -> None:
        self.cloud.failures.append(Failure(method, failure, times, applied))

    @rule()
    def cloud_heals(self) -> None:
        self.cloud.heal()

    @rule(
        number=st.sampled_from(SLOTS),
        kind=st.sampled_from(("holiday", "free", "mode", "circuits")),
        first=st.integers(-10, 60),
        days=st.integers(0, 14),
        marker=st.sampled_from(sorted(ICOM_EMPTY_PERIODS)),
    )
    def app_changes(
        self, number: int, kind: str, first: int, days: int, marker: str
    ) -> None:
        _app_change(self, number, kind, first, days, marker)

    @rule(
        after=st.integers(1, 12),
        number=st.sampled_from(SLOTS),
        kind=st.sampled_from(("holiday", "free", "mode", "circuits")),
    )
    def app_changes_during_the_next_change(
        self, after: int, number: int, kind: str
    ) -> None:
        reads = 0

        def meanwhile(_path: str) -> None:
            nonlocal reads
            reads += 1
            if reads == after:
                _app_change(self, number, kind, 5, 3, self.behaviour.marker)

        self.cloud.before_read = meanwhile

    @precondition(lambda self: self.loaded)
    @rule(first=st.integers(-3, 60), days=st.integers(1, 21))
    def create_in_the_calendar(self, first: int, days: int) -> None:
        start = self._today() + timedelta(days=first)
        end = start + timedelta(days=days)  # exclusive, as Home Assistant has it
        wanted = {
            "startStop": period(start, end - timedelta(days=1)),
            "assignedTo": set(CIRCUITS),
        }

        async def run() -> str:
            return await self._calendar_call(
                lambda: self.hass.services.async_call(
                    "calendar",
                    "create_event",
                    {
                        "entity_id": self.calendar_id,
                        "start_date": start.isoformat(),
                        "end_date": end.isoformat(),
                        "summary": "Away",
                    },
                    blocking=True,
                )
            )

        self._change("create", wanted, run)

    @precondition(lambda self: self.loaded)
    @rule(
        first=st.integers(-3, 60),
        days=st.integers(0, 20),
        circuits=st.sampled_from(CIRCUIT_CHOICES[:3]),
        hc_mode=st.sampled_from((*HC_MODES, FIX_MODE)),
        dhw_mode=st.sampled_from(DHW_MODES),
        temperature=st.sampled_from((10.0, 17.5)),
    )
    def create_in_the_dialog(
        self,
        first: int,
        days: int,
        circuits: tuple[str, ...],
        hc_mode: str,
        dhw_mode: str,
        temperature: float,
    ) -> None:
        start = self._today() + timedelta(days=first)
        values = _dialog_values(
            start,
            start + timedelta(days=days),
            circuits,
            hc_mode,
            dhw_mode,
            temperature,
        )
        self._change(
            "create",
            _wanted(values),
            lambda: self._flow("create", values),
        )

    @precondition(lambda self: self.loaded)
    @rule(pick=st.integers(0, 4), shift=st.integers(-5, 30), days=st.integers(1, 15))
    def change_in_the_calendar(self, pick: int, shift: int, days: int) -> None:
        events = self.bridge.run(self._events)
        if not events:
            return
        event = events[pick % len(events)]
        start = event.start + timedelta(days=shift)
        end = start + timedelta(days=days)
        wanted = {"startStop": period(start, end - timedelta(days=1))}

        async def run() -> str:
            entity = self._calendar()
            return await self._calendar_call(
                lambda: entity.async_update_event(
                    event.uid,
                    {"dtstart": start, "dtend": end, "summary": event.summary},
                )
            )

        since = len(self.cloud.sent)
        self._change("update", wanted, run)
        # A change in the calendar keeps the modes and the circuits.
        fields = {item.path.rsplit("/", 1)[-1] for item in self.cloud.sent[since:]}
        assert fields <= {"startStop"}, self.cloud.sent[since:]

    @precondition(lambda self: self.loaded)
    @rule(
        pick=st.integers(0, 4),
        shift=st.integers(-5, 30),
        days=st.integers(0, 15),
        circuits=st.sampled_from(CIRCUIT_CHOICES[:3]),
        hc_mode=st.sampled_from((*HC_MODES, FIX_MODE)),
        dhw_mode=st.sampled_from(DHW_MODES),
        temperature=st.sampled_from((10.0, 17.5)),
    )
    def change_in_the_dialog(
        self,
        pick: int,
        shift: int,
        days: int,
        circuits: tuple[str, ...],
        hc_mode: str,
        dhw_mode: str,
        temperature: float,
    ) -> None:
        start = self._today() + timedelta(days=shift)
        values = _dialog_values(
            start,
            start + timedelta(days=days),
            circuits,
            hc_mode,
            dhw_mode,
            temperature,
        )
        self._change("update", _wanted(values), lambda: self._flow(str(pick), values))

    @precondition(lambda self: self.loaded)
    @rule(pick=st.integers(0, 4))
    def delete_in_the_calendar(self, pick: int) -> None:
        events = self.bridge.run(self._events)
        if not events:
            return
        event = events[pick % len(events)]

        async def run() -> str:
            entity = self._calendar()
            return await self._calendar_call(
                lambda: entity.async_delete_event(event.uid)
            )

        self._change("delete", None, run)

    @precondition(lambda self: self.loaded)
    @rule(
        failure=st.sampled_from(FAILURES),
        applied=st.booleans(),
        what=st.sampled_from(("create", "change", "delete")),
        first=st.integers(1, 40),
    )
    def change_after_a_failed_request(
        self, failure: int | str, applied: bool, what: str, first: int
    ) -> None:
        """The next request of a change fails: right away, so that every
        failure meets every kind of change."""
        self.cloud.failures.insert(0, Failure("PUT", failure, 1, applied))
        if what == "create":
            self.create_in_the_calendar(first, 3)
        elif what == "change":
            self.change_in_the_calendar(first, first % 7, 4)
        else:
            self.delete_in_the_calendar(first)

    @precondition(lambda self: self.loaded)
    @rule(pick=st.integers(0, 4))
    def delete_in_the_dialog(self, pick: int) -> None:
        self._change("delete", None, lambda: self._flow(str(pick), None))

    @precondition(lambda self: self.loaded)
    @rule(
        kind=st.sampled_from(INVALID),
        dialog=st.booleans(),
        pick=st.integers(0, 4),
    )
    def invalid_input(self, kind: str, dialog: bool, pick: int) -> None:
        since = len(self.cloud.sent)
        today = self._today()
        start, end = today + timedelta(days=10), today + timedelta(days=12)
        circuits: tuple[str, ...] = ("hc1",)
        hc_mode, dhw_mode = "ECO", "OFF"
        if kind == "end_before_start":
            start, end = end, start
        elif kind == "empty_value":
            start = end = date(2009, 1, 1)
        elif kind == "year_2101":
            start, end = date(2101, 1, 1), date(2101, 1, 5)
        elif kind == "no_circuit":
            circuits = ()
        elif kind == "mode_not_offered":
            hc_mode, dhw_mode = "ECO_PLUS", "HIGH"
        if kind != "recurring" and (
            dialog or kind in ("no_circuit", "mode_not_offered")
        ):
            values = _dialog_values(start, end, circuits, hc_mode, dhw_mode, 10.0)
            choose = "create" if pick % 2 else str(pick)
            self.bridge.run(lambda: self._flow(choose, values))
        else:
            data: dict[str, Any] = {
                "entity_id": self.calendar_id,
                "start_date": start.isoformat(),
                "end_date": (end + timedelta(days=1)).isoformat(),
                "summary": "Away",
            }

            async def run() -> str:
                if kind == "recurring":
                    # Home Assistant's action has no rule; its calendar
                    # entity gets one from the calendar view.
                    entity = self._calendar()
                    return await self._calendar_call(
                        lambda: entity.async_create_event(
                            dtstart=start,
                            dtend=end + timedelta(days=1),
                            summary="Away",
                            rrule="FREQ=WEEKLY",
                        )
                    )
                return await self._calendar_call(
                    lambda: self.hass.services.async_call(
                        "calendar", "create_event", data, blocking=True
                    )
                )

            self.bridge.run(run)
        assert self.cloud.sent[since:] == [], (
            f"Input that is not valid ({kind}) sent {self.cloud.sent[since:]}"
        )

    @precondition(lambda self: self.loaded)
    @rule()
    def restart(self) -> None:
        self.bridge.run(self._stop)
        self.delete_refused = False  # kept only while Home Assistant runs
        self.bridge.run(self._start)

    @precondition(lambda self: self.loaded)
    @rule()
    def reload(self) -> None:
        async def run() -> None:
            self.loaded = False
            assert await self.hass.config_entries.async_reload(self.entry.entry_id)
            await self._started()

        self.bridge.run(run)
        self.delete_refused = False

    @precondition(lambda self: self.loaded)
    @rule()
    def recovers(self) -> None:
        self.cloud.heal()
        self._settle()
        self._check_display()

    # -------------------------------------------------------- invariants
    @invariant()
    def nothing_logged_an_error(self) -> None:
        if self.started:
            assert not self.watch.records, self.watch.lines()

    @invariant()
    def the_empty_value_is_kept_only_where_it_is_needed(self) -> None:
        if not self.started:
            return
        stored = self._markers_stored()
        if not self.behaviour.without_delete:
            assert not stored, f"A file for a gateway with delete resources: {stored}"
        for value in stored.values():
            assert value["data"] == {"marker": value["data"]["marker"]}
            assert value["data"]["marker"] in self.markers, stored

    def teardown(self) -> None:
        if not self.started:
            self.stack.close()
            return
        try:
            if self.loaded:
                self.recovers()
                self.bridge.run(self._stop)
        finally:
            try:
                self.bridge.run(self._remove)
            finally:
                self.stack.close()

    async def _remove(self) -> None:
        await self.hass.config_entries.async_remove(self.entry.entry_id)
        await self.hass.async_block_till_done()
        await self._passes(3600)
        assert not self._markers_stored(), "A removed entry left its file"


def _app_change(
    machine: IcomHolidays, number: int, kind: str, first: int, days: int, marker: str
) -> None:
    """The app changes a slot on the gateway."""
    machine.app_moves += 1
    slot = machine.cloud.slots[number]
    if kind == "holiday":
        start = FIRST_DAY + timedelta(days=first)
        slot.dates = period(start, start + timedelta(days=days))
        slot.circuits = slot.circuits or ["hc1"]
    elif kind == "free":
        slot.dates = marker
        slot.circuits = []
        machine.markers.add(marker)
    elif kind == "mode":
        slot.hc_mode = "OFF" if slot.hc_mode != "OFF" else "ECO"
    else:
        slot.circuits = ["dhw1"] if slot.circuits != ["dhw1"] else ["hc1"]


def _dialog_values(
    start: date,
    end: date,
    circuits: tuple[str, ...],
    hc_mode: str,
    dhw_mode: str,
    temperature: float,
) -> dict[str, Any]:
    """The fields of the dialog (the end is the last day of the holiday)."""
    return {
        "holiday_start": start.isoformat(),
        "holiday_end": end.isoformat(),
        "holiday_assigned_to": list(circuits),
        "holiday_heating_mode": hc_mode.lower(),
        "holiday_dhw_mode": dhw_mode.lower(),
        "holiday_fix_temperature": temperature,
    }


def _wanted(values: dict[str, Any]) -> dict[str, Any]:
    """What a saved dialog may send, field by field. The mode of a circuit
    not chosen stays as it is (X4P), so it is not compared."""
    circuits = set(values["holiday_assigned_to"])
    return {
        "startStop": f"{values['holiday_start']}/{values['holiday_end']}",
        "assignedTo": circuits,
        "hcMode": values["holiday_heating_mode"].upper() if "hc1" in circuits else None,
        "dhwMode": values["holiday_dhw_mode"].upper() if "dhw1" in circuits else None,
        "fixTemperature": values["holiday_fix_temperature"]
        if values["holiday_heating_mode"].upper() == FIX_MODE
        else None,
    }


def _schema_error(error: Exception) -> bool:
    """An error of the schema of an action (Home Assistant's own check)."""
    return any(kind.__name__ == "Invalid" for kind in type(error).__mro__)


def _form_input(result: dict[str, Any]) -> dict[str, Any]:
    from tests.test_config_flow import _holiday_form_input

    return dict(_holiday_form_input(result))


def _settings() -> settings:
    if CHAOS:
        return settings(
            settings.default,
            max_examples=int(os.environ.get("BBH_CHAOS_EXAMPLES", "300")),
            stateful_step_count=40,
            suppress_health_check=(HealthCheck.too_slow,),
        )
    return settings(
        settings.default,
        max_examples=6,
        stateful_step_count=14,
        suppress_health_check=(HealthCheck.too_slow,),
    )


async def _warm_up(hass: Any, freezer: Any) -> None:
    """Start and remove the plant once: the components it loads stay loaded
    with their listeners, which no entry leaves behind."""
    from tests.helpers.managed_runtime import wait_for_sources

    golden = _golden()
    gateway = golden.PLANTS[PLANT].gateway
    tree, forbidden = golden._icom_tree()
    cloud = HolidayCloud(tree, forbidden, BEHAVIOURS[0])
    entry = golden.managed_entry(hass, gateway)
    with chaos_patches(cloud, time.monotonic, gateway), holiday_patches(cloud):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        await hass.config_entries.async_remove(entry.entry_id)
        freezer.tick(timedelta(hours=1))
        async_fire_time_changed(hass)
        await hass.async_block_till_done()


async def test_the_holidays_of_an_icom_gateway_stay_consistent(
    hass, freezer, hass_storage
) -> None:
    golden = _golden()
    freezer.move_to(golden.FROZEN)
    await _warm_up(hass, freezer)
    hass.data["storage_mock"] = hass_storage
    IcomHolidays.hass, IcomHolidays.freezer = hass, freezer
    try:
        await run_machine(
            hass,
            lambda: run_state_machine_as_test(IcomHolidays, settings=_settings()),
        )
    finally:
        IcomHolidays.hass = IcomHolidays.freezer = None


# --- fixed cases found by the runs above -----------------------------------


async def _plant(hass: Any, behaviour: Behaviour, slots: dict[int, Slot]) -> Any:
    """The golden iCom plant with ``behaviour``, set up and read once."""
    from tests.helpers.managed_runtime import wait_for_sources

    golden = _golden()
    gateway = golden.PLANTS[PLANT].gateway
    tree, forbidden = golden._icom_tree()
    cloud = HolidayCloud(tree, forbidden, behaviour, slots)
    stack = ExitStack()
    stack.enter_context(chaos_patches(cloud, time.monotonic, gateway))
    stack.enter_context(holiday_patches(cloud))
    entry = golden.managed_entry(hass, gateway)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await wait_for_sources(hass, entry, 1)
    await hass.async_block_till_done()
    calendar = hass.data[CALENDARS].get_entity(
        er.async_get(hass).async_get_entity_id(
            "calendar", DOMAIN, f"{gateway.gateway_id}:holiday_periods"
        )
    )
    return cloud, entry, golden.source_of(entry), calendar, stack


def _shown(source: Any, number: int) -> dict[str, bool]:
    return {
        path: snapshot.available
        for path, snapshot in source.data.items()
        if slot_of(path) == number and path.count("/") == 4
    }


@pytest.mark.parametrize(
    "behaviour", [BEHAVIOURS[0], BEHAVIOURS[3]], ids=lambda b: b.name
)
async def test_a_rate_limited_deletion_keeps_the_holiday_shown(
    hass, freezer, behaviour
) -> None:
    """The cloud answers the delete command with HTTP 429: nothing was sent
    to the gateway, so the holiday stays shown as read just before, also
    while the rate limit holds the next readings back."""
    from tests.helpers.chaos_coordinator import with_time_passing

    freezer.move_to(_golden().FROZEN)
    holiday = Slot("2026-12-21/2027-01-04", ["hc1"])
    cloud, entry, source, calendar, stack = await _plant(hass, behaviour, {1: holiday})
    with stack:
        cloud.failures.append(Failure("PUT", 429))
        (event,) = await calendar.async_get_events(
            hass, datetime(2026, 1, 1, tzinfo=UTC), datetime(2028, 1, 1, tzinfo=UTC)
        )
        with pytest.raises(HomeAssistantError):
            await with_time_passing(
                hass, freezer, calendar.async_delete_event(event.uid)
            )
        assert [item.outcome for item in cloud.sent] == ["refused"]
        assert all(_shown(source, 1).values()), _shown(source, 1)
        events = await calendar.async_get_events(
            hass, datetime(2026, 1, 1, tzinfo=UTC), datetime(2028, 1, 1, tzinfo=UTC)
        )
        assert [(item.start, item.end) for item in events] == [
            (date(2026, 12, 21), date(2027, 1, 5))
        ]
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_a_rate_limited_new_holiday_keeps_the_free_slot_shown(
    hass, freezer
) -> None:
    from tests.helpers.chaos_coordinator import with_time_passing

    freezer.move_to(_golden().FROZEN)
    cloud, entry, source, calendar, stack = await _plant(hass, BEHAVIOURS[3], {})
    with stack:
        cloud.failures.append(Failure("PUT", 429))
        with pytest.raises(HomeAssistantError):
            await with_time_passing(
                hass,
                freezer,
                calendar.async_create_event(
                    dtstart=date(2026, 12, 1), dtend=date(2026, 12, 4), summary="Away"
                ),
            )
        assert [item.outcome for item in cloud.sent] == ["refused"]
        assert all(_shown(source, 1).values()), _shown(source, 1)
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_a_change_that_cannot_start_in_time_keeps_the_holiday_shown(
    hass, freezer
) -> None:
    """No time is left for the request (another change held the gateway):
    nothing is sent, the holiday stays shown as read just before."""
    from unittest.mock import patch

    from custom_components.bosch_buderus_heating import legacy_holiday_writes
    from custom_components.bosch_buderus_heating.writes import WriteBusy

    freezer.move_to(_golden().FROZEN)
    holiday = Slot("2026-12-21/2027-01-04", ["hc1"])
    cloud, entry, source, calendar, stack = await _plant(
        hass, BEHAVIOURS[3], {1: holiday}
    )
    with (
        stack,
        patch.object(
            legacy_holiday_writes,
            "ensure_send_window",
            side_effect=WriteBusy("The change could not start in time"),
        ),
    ):
        (event,) = await calendar.async_get_events(
            hass, datetime(2026, 1, 1, tzinfo=UTC), datetime(2028, 1, 1, tzinfo=UTC)
        )
        with pytest.raises(HomeAssistantError):
            await calendar.async_delete_event(event.uid)
        assert cloud.sent == []
        assert all(_shown(source, 1).values()), _shown(source, 1)
        assert await hass.config_entries.async_unload(entry.entry_id)


async def test_a_deletion_with_an_open_outcome_shows_no_old_value(
    hass, freezer
) -> None:
    """The gateway took the delete command, but its answer leaves the outcome
    open: the holiday is not shown as it was before, only what is read."""
    freezer.move_to(_golden().FROZEN)
    holiday = Slot("2026-12-21/2027-01-04", ["hc1"])
    cloud, entry, source, calendar, stack = await _plant(
        hass, BEHAVIOURS[3], {1: holiday}
    )
    with stack:
        cloud.failures.append(Failure("PUT", "broken", applied=True))
        (event,) = await calendar.async_get_events(
            hass, datetime(2026, 1, 1, tzinfo=UTC), datetime(2028, 1, 1, tzinfo=UTC)
        )
        with pytest.raises(HomeAssistantError):
            await calendar.async_delete_event(event.uid)
        assert cloud.slots[1].dates == BEHAVIOURS[3].marker
        shown = {
            path: snapshot.resource.value
            for path, snapshot in source.data.items()
            if slot_of(path) == 1 and snapshot.available
        }
        assert holiday.dates not in shown.values(), shown
        assert await hass.config_entries.async_unload(entry.entry_id)
