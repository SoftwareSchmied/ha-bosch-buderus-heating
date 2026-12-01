"""Shared parts of the stateful chaos runs over the real coordinator.

A Hypothesis state machine runs in a worker thread; each step hands its
coroutine to Home Assistant's event loop and waits for it (``LoopBridge``),
so the set-up entry, its timers and its tasks live on the one loop of the
test, as in a running installation. ``ChaosCloud`` is the fake PointT cloud
of the golden plants with failures for every request: an HTTP status as the
real transport turns it into an error, no answer in time, an answer that
could not be read and slow answers. It notes for every request whether it
ran in a polling cycle and whether a write deadline applied to it.
``Leftovers`` finds tasks, timers and event listeners an unloaded entry
left behind. Every value is synthetic.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import logging
import os
import threading
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field, replace
from datetime import timedelta
from functools import partial
from typing import Any, Final

from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import write_window
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    InvalidPayload,
    PointTError,
    ResourceError,
)
from custom_components.bosch_buderus_heating.pointt.transport import (
    current_write_deadline,
)
from tests.helpers.chaos_logs import bounded_log_capture
from tests.helpers.rrc_cloud import RrcCloud
from tests.helpers.write_contract import TIMEOUT, write_error

PACKAGE: Final = "custom_components.bosch_buderus_heating"
HOLIDAY_LIST: Final = "/holidayMode/list"
# Answers that could not be read: an empty body, broken and cut-off JSON.
EMPTY: Final = "empty"
BROKEN: Final = "broken"
TRUNCATED: Final = "truncated"
UNREADABLE_ANSWERS: Final = (EMPTY, BROKEN, TRUNCATED)
STATUSES: Final = (400, 401, 403, 404, 408, 409, 410, 429, 499, 500, 502, 503, 504)
FAILURES: Final[tuple[int | str, ...]] = (*STATUSES, TIMEOUT, *UNREADABLE_ANSWERS)
# How long one step may take (real time while the loop runs, and on the clock
# of the test) before it counts as hanging.
STEP_SECONDS: Final = 60.0
STEP_VIRTUAL_SECONDS: Final = 6 * 3600.0
MAX_JUMP_SECONDS: Final = 600.0
# The loop stands still when it runs no callback for longer than this (a
# loaded machine pauses the whole process); that time is not the step's.
STALL_SECONDS: Final = 1.0
# A step whose loop stands still for longer than this hangs all the same (a
# callback that blocks the loop).
STALL_LIMIT_SECONDS: Final = 300.0
# How long a run whose test ended (its time limit) may take to stop its
# machine and the task of its last step, in real time.
STOP_SECONDS: Final = 60.0
_HEARTBEAT: Final = "_heartbeat"

_IN_CYCLE: ContextVar[bool] = ContextVar("chaos_in_cycle", default=False)


class MachineStopped(BaseException):
    """The test of a state machine ended (pytest's time limit) while the
    machine still ran: its step ends at once, and so does every later one.
    Not an ``Exception``, so Hypothesis neither counts it as a failure of
    the machine nor shrinks it; the machine's teardown still runs."""


@dataclass(slots=True)
class _Run:
    """A state machine that runs on a loop (``run_machine``)."""

    stop: threading.Event = field(default_factory=threading.Event)
    # The tasks of the steps that run on the loop.
    steps: set[asyncio.Task[Any]] = field(default_factory=set)


# The state machine that runs on each loop.
_RUNS: dict[asyncio.AbstractEventLoop, _Run] = {}


def failure_error(failure: int | str, path: str = "/") -> PointTError:
    """The error the real client raises for a request that failed this way."""
    if failure in UNREADABLE_ANSWERS:
        return InvalidPayload(f"PointT answer could not be read ({failure})")
    return write_error(failure, path)  # type: ignore[arg-type]


class LoopBridge:
    """Run coroutines of a state machine (worker thread) on the HA loop.

    The clock of the test stands still unless the test moves it. While a
    step waits only for timers (a read-back wait, a retry pause, a delayed
    call), the bridge moves the clock to the next timer, as time would pass
    in a running installation; everything due by then runs. A step that
    neither ends nor waits for a timer within ``STEP_SECONDS`` (real time
    while the loop runs), or needs more than ``STEP_VIRTUAL_SECONDS`` of
    passing time, hangs. Time in which the loop stands still (it runs no
    callback, the machine is loaded) does not count, up to
    ``STALL_LIMIT_SECONDS`` per step (a loop that no longer runs ends the
    step at once); ``stalled`` adds it up, so waits of
    a step in real time (``deadline``) are not cut short by it either.
    """

    def __init__(self, hass: HomeAssistant, freezer: Any = None) -> None:
        self.hass = hass
        self.loop = hass.loop
        self.freezer = freezer
        self._was_idle = False
        self._beat = 0.0
        self.stalled = 0.0

    def _heartbeat(self) -> None:
        """Runs on the loop: the loop runs callbacks."""
        self._beat = os.times().elapsed

    def deadline(self, seconds: float) -> Callable[[], float]:
        """The seconds left of ``seconds`` on the loop's clock; time the loop
        stood still meanwhile (see ``run``) moves the end on."""
        clock = self.loop.time
        end, stalled = clock() + seconds, self.stalled
        return lambda: end + (self.stalled - stalled) - clock()

    def _jump(self) -> float:
        """Move the clock to the next timer once nothing else was ready at
        two checks in a row (loop): what another thread hands over (an
        executor's result) comes first."""
        loop: Any = self.loop
        idle = not self._executors_busy() and not any(
            not handle.cancelled()
            and getattr(handle._callback, "__name__", "")
            not in ("_read_from_self", _HEARTBEAT)
            for handle in loop._ready
        )
        was_idle, self._was_idle = self._was_idle, idle
        if not (idle and was_idle):
            return 0.0
        due = [handle.when() for handle in loop._scheduled if not handle.cancelled()]
        if not due:
            return 0.0
        # At least a second: a timer that keeps moving itself just ahead
        # (a delayed save) does not hold the clock back. At most ten minutes:
        # a step that waits only briefly does not skip hours.
        delta = min(max(min(due) - loop.time(), 1.0), MAX_JUMP_SECONDS)
        self.freezer.tick(timedelta(seconds=delta))
        return delta

    def _executors_busy(self) -> bool:
        """Whether a job runs in an executor (a file, an import): its end
        comes in real time, not with the clock of the test."""
        for executor in (
            getattr(self.loop, "_default_executor", None),
            getattr(self.hass, "import_executor", None),
        ):
            if executor is None:
                continue
            if executor._work_queue.qsize() or len(executor._threads) > (
                executor._idle_semaphore._value
            ):
                return True
        return False

    def _call(self, function: Callable[[], float]) -> float:
        done = threading.Event()
        result: list[float] = []

        def call() -> None:
            try:
                result.append(function())
            finally:
                done.set()

        self.loop.call_soon_threadsafe(call)
        done.wait(STEP_SECONDS)
        return result[0] if result else 0.0

    def run[T](self, factory: Callable[[], Awaitable[T]]) -> T:
        machine = _RUNS.get(self.loop)
        if machine is not None and machine.stop.is_set():
            raise MachineStopped("The test ended: no further step")

        async def step() -> T:
            task = asyncio.current_task()
            if machine is None or task is None:
                return await factory()
            machine.steps.add(task)
            try:
                return await factory()
            finally:
                machine.steps.discard(task)

        future = asyncio.run_coroutine_threadsafe(step(), self.loop)
        last = self._beat = os.times().elapsed
        running = stalled = passed = 0.0
        while True:
            try:
                return future.result(0.02)
            except concurrent.futures.TimeoutError:
                if future.done():
                    raise  # the step itself ended with a timeout
            if machine is not None and machine.stop.is_set():
                future.cancel()
                raise MachineStopped("The test ended while a step ran")
            if not self.loop.is_running():
                # The test ended the loop (for example its time limit): the
                # step will never end.
                future.cancel()
                raise AssertionError("A step did not end: the loop stopped")
            now = os.times().elapsed
            interval, last = now - last, now
            if now - self._beat > STALL_SECONDS:
                stalled += interval
                self.stalled += interval
            else:
                running += interval
            self.loop.call_soon_threadsafe(self._heartbeat)
            if (
                running > STEP_SECONDS
                or stalled > STALL_LIMIT_SECONDS
                or passed > STEP_VIRTUAL_SECONDS
            ):
                stacks: list[str] = []
                self._call(partial(self._stacks, stacks))
                future.cancel()
                raise AssertionError(
                    f"A step did not end ({running:.0f} s with the loop running, "
                    f"{stalled:.0f} s with the loop standing still, {passed:.0f} s "
                    "passed on the clock of the test): " + "\n".join(stacks)
                )
            if self.freezer is not None:
                passed += self._call(self._jump)

    def _stacks(self, lines: list[str]) -> float:
        """Where every task of the loop waits (for the hang report)."""
        for task in asyncio.all_tasks(self.loop):
            lines.append(f"task {task.get_name()}:")
            coro: Any = task.get_coro()
            while coro is not None:
                frame = getattr(coro, "cr_frame", None) or getattr(
                    coro, "ag_frame", None
                )
                if frame is not None:
                    name = frame.f_code.co_filename.rsplit("/", 1)[-1]
                    lines.append(f"  {name}:{frame.f_lineno} {frame.f_code.co_name}")
                coro = getattr(coro, "cr_await", None) or getattr(
                    coro, "ag_await", None
                )
        return 0.0


async def run_machine(hass: HomeAssistant, run: Callable[[], None]) -> None:
    """Run a state machine (``run``) in a thread of its own while the loop
    goes on; not in Home Assistant's executor, whose threads the entry
    needs for its own jobs (loading translations, files). pytest's log
    capture stays bounded meanwhile (``bounded_log_capture``).

    When the test ends while the machine runs (pytest's time limit cancels
    it), the machine stops at once (``MachineStopped``) and the task of its
    last step ends before the test's checks for leftover tasks."""
    loop = hass.loop
    finished: asyncio.Future[None] = loop.create_future()
    machine = _RUNS[loop] = _Run()

    def settle(outcome: Callable[..., None], *args: Any) -> None:
        # A test that ended no longer waits for the outcome.
        if not finished.done():
            outcome(*args)

    def work() -> None:
        try:
            run()
        except BaseException as err:
            loop.call_soon_threadsafe(settle, finished.set_exception, err)
        else:
            loop.call_soon_threadsafe(settle, finished.set_result, None)

    with bounded_log_capture():
        thread = threading.Thread(target=work, name="chaos-state-machine", daemon=True)
        thread.start()
        try:
            await finished
        finally:
            try:
                if thread.is_alive():
                    await _stop(machine, thread)
                if not thread.is_alive():
                    thread.join()
            finally:
                del _RUNS[loop]


async def _stop(machine: _Run, thread: threading.Thread) -> None:
    """Stop a machine whose test ended; the loop runs meanwhile, so the step
    it waits for ends as well (no blocking join: a step needs the loop)."""
    machine.stop.set()
    end = os.times().elapsed + STOP_SECONDS
    cancelled = False
    while (thread.is_alive() or machine.steps) and os.times().elapsed < end:
        if not thread.is_alive() and not cancelled:
            # The machine cancels the step it stops; one it left is cancelled
            # here.
            cancelled = True
            for task in machine.steps:
                task.cancel()
        thread.join(0.01)
        await asyncio.sleep(0)


@dataclass(slots=True)
class Request:
    """One request the fake cloud received."""

    method: str
    path: str
    in_cycle: bool
    deadline: bool
    window: bool


@contextmanager
def cycles_marked() -> Iterator[None]:
    """Mark every polling cycle of the coordinator (its own task context)."""
    original = BoschBuderusDataUpdateCoordinator._async_update_data

    async def marked(self: Any) -> Any:
        token = _IN_CYCLE.set(True)
        try:
            return await original(self)
        finally:
            _IN_CYCLE.reset(token)

    BoschBuderusDataUpdateCoordinator._async_update_data = marked  # type: ignore[method-assign]
    try:
        yield
    finally:
        BoschBuderusDataUpdateCoordinator._async_update_data = original  # type: ignore[method-assign]


class ChaosCloud(RrcCloud):
    """The fake PointT cloud with chosen failures for reads and writes."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.log: list[Request] = []
        # A whole request fails (bulk and single reads).
        self.read_failure: int | str | None = None
        # Items of an answered bulk request fail with a gateway status.
        self.item_failures: dict[str, int] = {}
        # Every write request fails (applied or not).
        self.write_failure: int | str | None = None
        self.write_applied = False
        # How slowly every answer comes: the loop runs this many times
        # before it (the wall clock of the test stands still, so a slow
        # answer is one other work overtakes).
        self.delay = 0

    def heal(self) -> None:
        self.read_failure = None
        self.item_failures.clear()
        self.write_failure = None
        self.write_applied = False
        self.delay = 0

    def _note(self, method: str, path: str) -> None:
        self.log.append(
            Request(
                method,
                path,
                _IN_CYCLE.get(),
                current_write_deadline() is not None,
                write_window.current_window() is not None,
            )
        )

    async def _answer(self) -> None:
        for _ in range(self.delay):
            await asyncio.sleep(0)

    async def get_resources_bulk(self, gateway_id, paths, **kwargs):
        self._note("BULK", ",".join(paths))
        await self._answer()
        if self.read_failure is not None:
            raise failure_error(self.read_failure)
        results = list(await super().get_resources_bulk(gateway_id, paths, **kwargs))
        for index, item in enumerate(results):
            status = self.item_failures.get(item.path)
            if status is not None:
                results[index] = BatchItemResult(
                    gateway_id,
                    item.path,
                    status,
                    error=ResourceError(item.path, status),
                    server_status=200,
                    gateway_status=status,
                )
        return tuple(results)

    async def get_resource(self, gateway_id, path, **kwargs):
        self._note("GET", path)
        await self._answer()
        if self.read_failure is not None:
            raise failure_error(self.read_failure, path)
        if (status := self.item_failures.get(path)) is not None:
            raise failure_error(status, path)
        return await super().get_resource(gateway_id, path, **kwargs)

    def _write(self, method: str, path: str, value: Any) -> None:
        self._note(method, path)
        super()._write(method, path, value)
        if self.write_failure is not None and not self.write_applied:
            raise failure_error(self.write_failure, path)

    # ------------------------------------------------------------ holidays
    def _holiday_rows(self) -> list[dict[str, Any]]:
        current = self.tree.get(HOLIDAY_LIST)
        return list(current.values or []) if current is not None else []

    def _set_holiday_rows(self, rows: list[dict[str, Any]]) -> None:
        current = self.tree.get(HOLIDAY_LIST)
        if current is not None:
            self.tree[HOLIDAY_LIST] = replace(current, values=rows, has_values=True)

    async def create_holiday_period(self, gateway_id, values, **_kwargs):
        await self._answer()
        self._write("POST", "/holidayMode", values)
        rows = self._holiday_rows()
        number = max((int(row.get("id", 0)) for row in rows), default=0) + 1
        self._set_holiday_rows([*rows, {"id": number, **values}])
        if self.write_failure is not None:
            raise failure_error(self.write_failure, "/holidayMode")

    async def update_holiday_period(self, gateway_id, holiday_id, values, **_kwargs):
        await self._answer()
        path = f"/holidayMode/{holiday_id}"
        self._write("PUT", path, values)
        self._set_holiday_rows(
            [
                {"id": holiday_id, **values} if row.get("id") == holiday_id else row
                for row in self._holiday_rows()
            ]
        )
        if self.write_failure is not None:
            raise failure_error(self.write_failure, path)

    async def delete_holiday_period(self, gateway_id, holiday_id, **_kwargs):
        await self._answer()
        path = f"/holidayMode/{holiday_id}"
        self._write("DELETE", path, None)
        self._set_holiday_rows(
            [row for row in self._holiday_rows() if row.get("id") != holiday_id]
        )
        if self.write_failure is not None:
            raise failure_error(self.write_failure, path)

    async def put_resource_value(self, gateway_id, path, value, **kwargs):
        await self._answer()
        await super().put_resource_value(gateway_id, path, value, **kwargs)
        if self.write_failure is not None:
            # Applied, but the answer failed (the outcome is open).
            raise failure_error(self.write_failure, path)


@contextmanager
def chaos_patches(cloud: ChaosCloud, clock: Any, gateway: Any) -> Iterator[None]:
    """The golden plant's cloud patches, the holiday requests and the marked
    polling cycles."""
    from unittest.mock import AsyncMock, patch

    from custom_components.bosch_buderus_heating.pointt import PointTClient
    from tests.helpers.rrc_cloud import cloud_patches

    with cloud_patches(cloud, clock, gateway) as stack:
        for name in (
            "create_holiday_period",
            "update_holiday_period",
            "delete_holiday_period",
        ):
            stack.enter_context(
                patch.object(
                    PointTClient, name, AsyncMock(side_effect=getattr(cloud, name))
                )
            )
        with cycles_marked():
            yield


WRITABLE: Final = ("number", "select", "switch", "climate", "water_heater")
type Action = tuple[str, str, dict[str, Any]]


def choices(data: Any, label: str = "action") -> tuple[int, ...]:
    """Four free numbers for one action. Every action draws the same, whatever
    the entities offer at that moment: the draws of a sequence do not depend
    on the state they meet (a replay draws exactly as the first run)."""
    from hypothesis import strategies as st

    number = st.integers(0, 10**6)
    return data.draw(st.tuples(number, number, number, number), label=label)


def _pick[T](items: list[T] | tuple[T, ...], number: int) -> T:
    return items[number % len(items)]


def draw_action(hass: HomeAssistant, entities: list[str], data: Any) -> Action | None:
    """One action of Home Assistant on one of ``entities`` (the ones a user
    can change), with a value its state offers."""
    which, kind, value, extra = choices(data)
    if not entities:
        return None
    entity_id = _pick(entities, which)
    state = hass.states.get(entity_id)
    attributes = state.attributes if state is not None else {}
    domain = entity_id.split(".", 1)[0]
    target = {"entity_id": entity_id}
    if domain == "number":
        low, high = attributes.get("min", 0), attributes.get("max", 100)
        step = attributes.get("step", 1) or 1
        count = max(int((high - low) / step), 0)
        return (
            "number",
            "set_value",
            {**target, "value": low + step * (value % (count + 1))},
        )
    if domain == "select":
        options = list(attributes.get("options") or [state.state if state else ""])
        return "select", "select_option", {**target, "option": _pick(options, value)}
    if domain == "switch":
        return "switch", _pick(("turn_on", "turn_off"), value), target
    if domain == "climate":
        modes = list(attributes.get("hvac_modes") or ())
        presets = list(attributes.get("preset_modes") or ())
        if kind % 3 == 1 and modes:
            return (
                "climate",
                "set_hvac_mode",
                {**target, "hvac_mode": _pick(modes, value)},
            )
        if kind % 3 == 2 and presets:
            return (
                "climate",
                "set_preset_mode",
                {
                    **target,
                    "preset_mode": _pick(presets, value),
                },
            )
        low = attributes.get("min_temp", 5)
        high = attributes.get("max_temp", 30)
        halves = value % (int((high - low) * 2) + 1)
        return "climate", "set_temperature", {**target, "temperature": low + halves / 2}
    modes = list(attributes.get("operation_list") or ())
    if kind % 2 and modes:
        return (
            "water_heater",
            "set_operation_mode",
            {
                **target,
                "operation_mode": _pick(modes, value),
            },
        )
    low = int(attributes.get("min_temp", 30))
    high = int(attributes.get("max_temp", 60))
    return (
        "water_heater",
        "set_temperature",
        {
            **target,
            "temperature": low + extra % (high - low + 1),
        },
    )


async def call_action(hass: HomeAssistant, action: Action) -> None:
    """One action as Home Assistant runs it; its own errors are answers."""
    from homeassistant.exceptions import HomeAssistantError

    domain, service, service_data = action
    with suppress(HomeAssistantError):
        await hass.services.async_call(domain, service, service_data, blocking=True)


def available_entities(hass: HomeAssistant, entry_id: str) -> set[str]:
    """The enabled entities of an entry that are not unavailable."""
    from homeassistant.const import STATE_UNAVAILABLE
    from homeassistant.helpers import entity_registry as er

    return {
        item.entity_id
        for item in er.async_entries_for_config_entry(er.async_get(hass), entry_id)
        if item.disabled_by is None
        and (state := hass.states.get(item.entity_id)) is not None
        and state.state != STATE_UNAVAILABLE
    }


async def with_time_passing(
    hass: HomeAssistant,
    freezer: Any,
    awaitable: Awaitable[Any],
    *,
    budget: float = 3600,
) -> Any:
    """Await ``awaitable`` on the loop of the test; whenever it only waits
    for a timer, the clock moves on to it (at least a second)."""
    task = asyncio.ensure_future(awaitable)
    loop: Any = asyncio.get_running_loop()
    passed = 0.0
    while not task.done():
        for _ in range(50):
            await asyncio.sleep(0)
            if task.done():
                break
        if task.done():
            break
        due = [handle.when() for handle in loop._scheduled if not handle.cancelled()]
        if not due or passed > budget:
            task.cancel()
            raise AssertionError(f"Did not end ({passed:.0f} s passed)")
        delta = max(min(due) - loop.time(), 1.0)
        freezer.tick(timedelta(seconds=delta))
        passed += delta
    return task.result()


def writes_per_path(cloud: RrcCloud, since: int) -> Counter[tuple[str, str]]:
    return Counter((method, path) for method, path, _ in cloud.writes[since:])


@dataclass(slots=True)
class Leftovers:
    """What an entry leaves on the loop: compare before setup, after unload."""

    hass: HomeAssistant
    tasks: set[asyncio.Task[Any]] = field(default_factory=set)
    listeners: dict[str, int] = field(default_factory=dict)

    def mark(self) -> None:
        self.tasks = set(asyncio.all_tasks(self.hass.loop))
        self.listeners = dict(self.hass.bus.async_listeners())

    def found(self) -> list[str]:
        """Tasks and timers of the integration and listeners still there."""
        current = asyncio.current_task()
        found = [
            f"task {task!r}"
            for task in asyncio.all_tasks(self.hass.loop) - self.tasks
            if task is not current and not task.done() and PACKAGE in repr(task)
        ]
        found += [
            f"timer {handle!r}"
            for handle in getattr(self.hass.loop, "_scheduled", ())
            if not handle.cancelled() and PACKAGE in repr(handle)
        ]
        now = self.hass.bus.async_listeners()
        found += [
            f"listener {event}: {count} instead of {self.listeners.get(event, 0)}"
            for event, count in now.items()
            # A store with a save still due waits for the final write of
            # Home Assistant; it lets go once it saved.
            if count > self.listeners.get(event, 0)
            and event != EVENT_HOMEASSISTANT_FINAL_WRITE
        ]
        return found


class LogWatch(logging.Handler):
    """Errors, and warnings with a traceback, logged while a run goes on."""

    def __init__(self, *expected: str) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []
        # Errors a run expects (parts of their message), without a traceback.
        self.expected = expected

    def emit(self, record: logging.LogRecord) -> None:
        if (record.exc_info and record.levelno >= logging.WARNING) or (
            record.levelno >= logging.ERROR
            and not any(part in record.getMessage() for part in self.expected)
        ):
            self.records.append(record)

    @contextmanager
    def watching(self) -> Iterator[LogWatch]:
        root = logging.getLogger()
        root.addHandler(self)
        try:
            yield self
        finally:
            root.removeHandler(self)

    def lines(self) -> list[str]:
        return [
            f"{record.levelname} {record.name}: {record.getMessage()}"
            + (" (traceback)" if record.exc_info else "")
            for record in self.records
        ]
