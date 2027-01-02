"""The modes of operation side by side and the checks of a change between
them (plan 8.1, 8.5, 8.6, 8.10; package OA-T1c).

``mode_harness(hass, mode)`` sets up one config entry in the mode L, A,
AL, O or OL and starts, for every mode, all three servers at once:

- the local interface of the plant: the probe and a read client that
  answer every read with synthetic values (as tests/helpers/local_runtime.py);
- the app cloud: the loopback of the golden K40 plant
  (tests/helpers/rrc_cloud.py, tests/test_x40_golden.py PLANTS);
- the Open Web API: the simulator of OA-T0
  (tests/helpers/open_web_api_server.py) on 127.0.0.1, its client routed
  there.

All three, the local polling, the coordinators and Home Assistant's timers
run on one test clock (SteadyClock with LoopBridge). The request counters
per server show which access works: in every mode at most the cloud of the
mode is asked (``assert_one_cloud``); a server that serves no access of
the entry counts 0.

The plant is the AL case that v0.9.6-beta.1 made itself
(tests/fixtures/upgrade, synthetic: gateway 000123, synthetic tokens); the
other modes come from it through the commands and the save of this version
(``derive_entry``), the Open Web API access as the planned setup stores
it (tests/models/configuration_model.add_other).

A change between modes runs as named steps (``STEPS``) of the
transition table (tests/models/transitions.json, plan 4.4): the commands of
this version (add or remove an access, switch it off or on, the key entry
of OA-4b with the join of the plant and the cloud change of OA-7) run for
real; a step of a later package raises ``StepMissing`` with the package
name. ``assert_transition`` checks
the evidence of a change with P1-P11 of plan 8.5 (a two-step way: the
state in between with P1-P8, P10a the rows a reload adds); a change from
an empty register fails ("nothing to check"). After a reload or restart
the harness waits in steps of 5 s, each timer at its own test time (the
chaos model too, ON-N4), until the mode's servers were
asked again (``settle``); the hour after a change runs in steps of 60 s
(steps of 600 s let chained stages wait for the next step, RV-OA-T1c W2).
With a
local access at the end, the rows the slow local reads add one by one are
left out of P10a and checked by OA-T1c-S25.
``GoldenRequests`` turns the journal of the simulator into the
``requests`` column of a golden file per phase (plan 8.10, OA-P-11): a
request more than the fixed column is a failure.

P6 counts the requests of the replaced cloud from the step on, less the
requests in flight at the step (``IN_FLIGHT_GRACE``, RV-OA-T1c K8), and the
token refreshes of the app account (``TokenManager._refresh``); a change
whose evidence lacks the count reports "not measured", never passes
silently.

The source of an Open Web API binding (OA-5a) runs as the registry row
offers the kind since OA-ON (managed_open_web_api.source_offered); the
simulator answers the app plant's numbers (``align_open_web_api``).
``mode_harness(..., source_on=False)`` switches it dark for one harness
(B-101): in O and OL the simulator then counts 0 and the readings of the
plant come from the local access (OL) or from nowhere (O). The request gate
of the Open Web API runs on the test clock as well (FIX-TH): a wait for its
burst bucket moves the clock (SteadyClock.sleep) instead of sleeping in
real time.

The waits of the product run on the test clock (AR-12, OA-T1d): the
read-backs of a change (``writes._read_back_wait``), the new read of a
missing manual setpoint (``coordinator._recovery_wait``) and the waits of
the local reads and the recordings (``ClockedAsyncio``). The manager of the
local pauses is built per harness, its store in the test's directory
(``fresh_budget``); the recordings manager runs on the date of the test
clock, its hourly run fires when the clock passes its minute
(``clocked_time_change``), and a step waits for a run in flight
(``recordings_busy``); ``recordings_read`` lists a day's reads.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import weakref
from collections import deque
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta
from itertools import pairwise
from pathlib import Path
from time import monotonic
from types import MappingProxyType
from typing import Any, Final
from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_STATE_CHANGED, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_platform
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating import (
    local_budget,
    local_setup,
    managed_local,
    managed_open_web_api,
    open_web_api_key_entry,
    write_service,
    writes,
)
from custom_components.bosch_buderus_heating.access_commands import (
    MODULES_UNKNOWN,
    CloudChangeRequest,
    CloudCheck,
    NewAccess,
    plan_remove,
)
from custom_components.bosch_buderus_heating.access_matrix import GATEWAY_K40
from custom_components.bosch_buderus_heating.access_types import access_type
from custom_components.bosch_buderus_heating.cloud_change import async_cloud_change
from custom_components.bosch_buderus_heating.configuration import (
    ConfigurationSnapshot,
    load_configuration,
)
from custom_components.bosch_buderus_heating.configuration_management import (
    ConfigurationManagement,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.derived_defrost import (
    ACTIVE_KEY,
    COUNTER_KEYS,
    EVENT_KEY,
    LAST_KEY,
)
from custom_components.bosch_buderus_heating.derived_defrost import (
    unique_id as defrost_unique_id,
)
from custom_components.bosch_buderus_heating.entity_use import entity_paths
from custom_components.bosch_buderus_heating.flow_range import FLOW_RANGES
from custom_components.bosch_buderus_heating.heat_source_kind import HEAT_PUMP_TYPE
from custom_components.bosch_buderus_heating.local_gap_fill import fills_gap
from custom_components.bosch_buderus_heating.local_pacing import LocalPassPacer
from custom_components.bosch_buderus_heating.local_polling import (
    policy as local_policy,
)
from custom_components.bosch_buderus_heating.local_transport import (
    LocalProbeExchange,
)
from custom_components.bosch_buderus_heating.plant_inputs import SYSTEM_TYPE_PATH
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.session_manager import TokenManager

# recordings.sensor is imported before any harness patches
# recordings.manager.RecordingsManager: loaded first under the patch (the
# sensor platform of the first harness of a worker), it bound the harness's
# method to that name and kept the harness and its Home Assistant until the
# worker ended (OA-T1d-S30).
from custom_components.bosch_buderus_heating.recordings import (
    manager as recordings_manager,
)
from custom_components.bosch_buderus_heating.recordings import (
    sensor as recordings_sensor,  # noqa: F401
)
from custom_components.bosch_buderus_heating.save_rules import checked_save
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.background import until
from tests.helpers.coupled_time import coupled_time
from tests.helpers.fake_clock import LoopBridge, SteadyClock
from tests.helpers.local_answers import HOT_GAS, ReadClient, probe_exchange
from tests.helpers.old_code_process import load_fixture
from tests.helpers.open_web_api_server import (
    JournalEntry,
    SimulatedOpenWebApi,
    default_gateway,
)
from tests.helpers.privacy_markers import (
    issue_channel,
    log_channel,
    state_channels,
    storage_channel,
)
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches
from tests.helpers.runtime_rule import RealWaitError
from tests.helpers.upgrade_cases import (
    await_sources_started,
    load_registries,
    prepare_storage,
)
from tests.models.configuration_model import KEY, WEB, add_other
from tests.test_x40_golden import PLANTS

MODES: Final = ("L", "A", "AL", "O", "OL")
GATEWAY_ID: Final = "000123"
# The access whose cloud serves the plant in each mode (None: no cloud).
CLOUD_OF: Final = {
    "L": None,
    "A": "app",
    "AL": "app",
    "O": "open_web_api",
    "OL": "open_web_api",
}
SERVERS: Final = ("local", "app", "open_web_api")
# Paths the local scheduler of the harness reads among its anchors, each
# after the anchor named with it (OA-11b: the hand-over of a local single
# value of the Open Web API). In front of all anchors its first pass read that
# path alone and then the recordings: the first readings of the local plant
# came some 40 reads later (the heat demand at read 44 instead of 4, measured).
LOCAL_AFTER: Final = (("/heatSources/hs1/numberOfStarts", HOT_GAS),)


def local_anchors(anchors: tuple[str, ...]) -> tuple[str, ...]:
    """The anchors of the local scheduler with the paths of LOCAL_AFTER."""
    result = list(anchors)
    for after, path in LOCAL_AFTER:
        result.insert(result.index(after) + 1, path)
    return tuple(result)


_LOCAL_SERVICE: Final = managed_local.LocalPollingService
# The wait of the local scheduler for a wake due at once (its own minimum).
_AT_ONCE: Final = 0.01
# A loop that waits at once this many times in a row while the test clock
# stands still waits its minimum on the test clock instead (parked): on a
# running system the clock moves on in the meantime.
AT_ONCE_REPEATS: Final = 10
# A loop parked so in this many clock states in a row (bridge steps) without a
# real wait in between would spin on a running system: the test fails.
AT_ONCE_SPIN_STEPS: Final = 3
# A loop whose last WAKE_WINDOW waits ask for less than one second per
# MAX_WAKES_PER_SECOND wakes would wake that often in operation (the product
# waits at least its 0.01 s): the test fails. Waits just above 0.01 s, or 0 s
# and 0.011 s by turns, end the count of wakes at once each time, and with
# the old bridge such a loop wakes once a step (RV-OA-T1d round 6). Measured
# over the harness, the models and the deep runs: at most 21 a second (the
# reads of the local scheduler in a burst, bridge ordered), the ageing loop
# about 1 a second.
WAKE_WINDOW: Final = 50
MAX_WAKES_PER_SECOND: Final = 40
# A step lets at most this many parked wakes at once end on their way.
MAX_SHORT_WAITS_PER_STEP: Final = 100
_OPEN_WEB_API_CLIENT: Final = managed_open_web_api.OpenWebApiClient
_OPEN_WEB_API_GATE: Final = managed_open_web_api.RequestGate
_BUDGET_MANAGER: Final = local_budget.LocalBudgetManager
_RECORDINGS_MANAGER: Final = recordings_manager.RecordingsManager
# The plant of every mode: the AL case that v0.9.6-beta.1 itself made
# (tests/fixtures/upgrade, synthetic); the other modes are derived from it
# with the commands and the save of this version.
BASE_TAG: Final = "v0.9.6-beta.1"
BASE_CASE: Final = "AL"
APP_KIND: Final = "singlekey_cloud"
LOCAL_KIND: Final = "k40_local"
WEB_KIND: Final = "open_web_api"
# Let the sources of the new mode start, then measure one hour of it.
SETTLE_SECONDS: Final = 120.0
# P6 counts from the step on; a request already on its way when the step
# saves may still end in this time (RV-OA-T1c K8).
IN_FLIGHT_GRACE: Final = 10.0
# A reload or restart: wait in fine steps until the mode's servers answered.
RESTART_STEP: Final = 5.0
RESTART_LIMIT: Final = 300.0
# The two halves of P10 (a reload of the entry, a new start); a test may run
# one of them alone (the matrix keeps each row under TL-20, RV-OA-7).
RESTARTS: Final = ("reload", "restart")
# CPU seconds of the loop's thread (and at least as many real seconds) the
# closing of replaced drivers may take (quiesce); a close takes milliseconds.
QUIESCE_SECONDS: Final = 5.0
WINDOW_SECONDS: Final = 3600.0
WINDOW_STEP: Final = 60.0
# A change checked only for its register (P10, P10a: no requests counted)
# runs the hour after each step in steps of five minutes, then lets the local
# scan go on with each timer at its own test time until a step of SCAN_STEP
# reads no new path (at most SCAN_LIMIT), before the reload or new start: the
# live entry has then read what a new start reads at once (read_later of the
# reload, RV-OA-T1d round 7 KL-R7-2; with steps of a minute the hour took 4.6
# to 5.9 s of the 6 to 9 s of such a test, TL-20, OA-T1d-N7).
REGISTER_WINDOW_STEP: Final = 300.0
SCAN_STEP: Final = 30.0
SCAN_LIMIT: Final = 300.0
# Log lines of every logger that are no finding of a change (P3, P7): the
# notes Home Assistant writes for any custom integration in a test run.
NOISE: Final = (
    r"We found a custom integration .* which has not been tested by Home Assistant",
    r"zlib",
    # Home Assistant measures the update of a state in real time; under a
    # loaded test machine (parallel workers) it passes one second without
    # any change of the mode being involved.
    r"Updating state for \S+ \(.*\) took [0-9.]+ seconds",
)
TABLE: Final = Path(__file__).parents[1] / "models" / "transitions.json"
CONTROL_PLATFORMS: Final = frozenset(
    {"number", "select", "switch", "climate", "water_heater", "time", "date", "text"}
)
DEVICE_FACTS: Final = ("model", "model_id", "sw_version", "hw_version", "serial_number")
CHECKS_BETWEEN: Final = ("P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8")
# Rows the slow local reads add late besides the local single entities and
# the per-source pairs (local_scan): the heat demand of the local plant view
# comes about an hour into the view (report OA-MOD4, finding 3), and so do
# the counts of starts, since the documents of the test plant carry their
# type (a count without a unit, as a K40 sends it, OA-T1d-S32): a reload or
# new start reads them at once.
SLOW_LOCAL_ROWS: Final = (":heatSources:actualHeatDemand:values", ":numberOfStarts")
# The part of the unique ID of a calculated row (translation key
# calculated_*): made_from_reads judges only those (ON-N4).
CALCULATED: Final = ":calculated_"
# Rows calculated from local readings, by the end of their unique ID: the
# paths they follow. A row whose path the local access reads first while a
# reload or new start settles is no row the reload adds (added_rows), like a
# local single entity of such a path: since settle reads at the pace of the
# plant (ordered), a new start reads paths the live entry reads only later in
# its slow reads (OA-T1d-N6; the flow sensor of the primary circuit also needs
# the realistic unit of the local test plant, l/h, for its binary sensor). A
# path or a pattern of paths (derived_late). The rows an entity names its
# readings for come from the entity itself (made_from_reads, ON-N4).
DERIVED_LOCAL_ROWS: Final[dict[str, tuple[str | re.Pattern[str], ...]]] = {
    **{f":{flow.key}": flow.paths for flow in FLOW_RANGES},
    ":heatSources:calculated_supply_overshoot": ("/heatSources/currentSupplySetpoint",),
    # The heat generator sensor of a known plant kind (the system type a K40
    # sends as text, ON-N5 stage 2; heat_generator_sensor.plant_ready).
    ":heat_generator": (SYSTEM_TYPE_PATH,),
    # The defrost rows of an air heat pump: made once the kind of its heat
    # source is known (derived_defrost.track_defrost_entities; the heat pump
    # type decides first, heat_source_kind.classify). Since a new start
    # settles ordered (ON-N4) it reads the type the live entry reads late.
    **{
        defrost_unique_id("", key): (HEAT_PUMP_TYPE,)
        for key in (ACTIVE_KEY, EVENT_KEY, LAST_KEY, *COUNTER_KEYS)
    },
}


@dataclass(frozen=True, slots=True)
class Counts:
    """Requests per server since the start of the harness (or a mark)."""

    local: int = 0
    app: int = 0
    open_web_api: int = 0

    def __sub__(self, other: Counts) -> Counts:
        return Counts(
            self.local - other.local,
            self.app - other.app,
            self.open_web_api - other.open_web_api,
        )

    def of(self, server: str) -> int:
        return int(getattr(self, server))

    @property
    def clouds(self) -> tuple[str, ...]:
        """The cloud servers that were asked at all."""
        return tuple(name for name in ("app", "open_web_api") if self.of(name))


class SharedClock(Clock):
    """The monotonic clock of the app cloud's coordinator, read from the
    common SteadyClock (rrc_cloud.Clock keeps its own number)."""

    def __init__(self, steady: SteadyClock) -> None:
        self.steady = steady

    @property  # type: ignore[override]
    def now(self) -> float:
        return self.steady.monotonic()

    @now.setter
    def now(self, value: float) -> None:
        step = value - self.steady.monotonic()
        if step < 0:
            raise ValueError("the shared clock never goes back")
        self.steady.advance(step)

    def __call__(self) -> float:
        return self.steady.monotonic()


def base_case() -> dict[str, Any]:
    """The stored case of the plant (entry, stored files, registries)."""
    return load_fixture(BASE_TAG, BASE_CASE)


def _secrets(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for item in value.values():
            yield from _secrets(item)
    elif isinstance(value, list):
        for item in value:
            yield from _secrets(item)
    elif isinstance(value, str) and len(value) >= 8:
        yield value


def credential_markers() -> tuple[str, ...]:
    """Every secret of the plant that may live in the config entry only (P8):
    the credentials of every access of the base case (app tokens, local
    token) and the key of the Open Web API."""
    (stored,) = base_case()["entries"]
    found = {KEY}
    for connection in stored["data"]["connections"].values():
        found.update(_secrets(connection.get("credentials", {})))
    return tuple(sorted(found))


def _kind_ids(snapshot: ConfigurationSnapshot, kind: str) -> list[str]:
    return [key for key, item in snapshot.connections.items() if item.kind == kind]


def save_change(
    before: ConfigurationSnapshot, data: Any, options: Any, minor: int
) -> tuple[ConfigurationSnapshot, int]:
    """What ConfigurationManagement._save stores for this change."""
    data["revision"] = before.revision + 1
    return checked_save(before, data, options, minor)


def derive_entry(stored: dict[str, Any], mode: str) -> dict[str, Any]:
    """The stored entry (version, minor version, data, options) of the base
    plant in this mode: accesses removed with plan_remove, the access of the
    Open Web API added as the planned setup stores it (configuration model),
    each step saved through the save rules of this version."""
    if mode not in MODES:
        raise ValueError(f"unknown mode {mode!r}")
    minor = int(stored["minor_version"])
    snapshot = load_configuration(
        stored["entry_id"],
        stored["data"],
        stored["options"],
        minor_version=minor,
    )
    for kind, letter in ((LOCAL_KIND, "L"), (APP_KIND, "A")):
        if letter in mode:
            continue
        for connection_id in _kind_ids(snapshot, kind):
            change = plan_remove(snapshot, connection_id)
            snapshot, minor = save_change(snapshot, change.data, change.options, minor)
    if "O" in mode:
        data, options = snapshot.to_data(), snapshot.to_options()
        add_other(data, options)
        snapshot, minor = save_change(snapshot, data, options, minor)
    return {
        **stored,
        "minor_version": minor,
        "data": snapshot.to_data(),
        "options": snapshot.to_options(),
    }


def mode_case(mode: str) -> dict[str, Any]:
    """The base case with its entry in this mode (stored files and
    registries of the base plant unchanged)."""
    case = base_case()
    (stored,) = case["entries"]
    return {**case, "kind": mode, "entries": [derive_entry(stored, mode)]}


@dataclass(slots=True)
class LocalServer:
    """The local interface of the plant: probe and read client, counted."""

    probes: list[Any] = field(default_factory=list)
    reads: list[Any] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.probes) + len(self.reads)

    async def probe(
        self, context: Any, token: Any, binding: Any, *, is_current: Any, budget: Any
    ) -> LocalProbeExchange:
        self.probes.append(context)
        return probe_exchange(context, GATEWAY_ID)

    def client(self, clock: SteadyClock) -> type:
        """The read client class of the running access, counted here."""
        return ReadClient.counting(self.reads, clock.monotonic)


class ClockedAsyncio:
    """asyncio for a module of the integration whose waits pass on the test
    clock (AR-12): the direct read of the recordings waits for its turn
    behind the regular local reads (managed_local.read_explicit), the
    recordings ask a busy local access again after 15 s
    (recordings/manager.py), the reads of a paused local access wait for the
    pause and a failed start waits before it tries again, all with
    asyncio.sleep in real time (RealWaitError in a test with a catalog ID,
    report OA-MOD4 finding 3). Here a wait ends when the harness moves the
    test clock past it (a timer of the clock): it waits in test time and
    moves no clock itself (RV-OA-MOD4 K-1). A wait of 0 s only yields, as
    asyncio. Everything else is asyncio itself."""

    def __init__(self, clock: SteadyClock) -> None:
        self._clock = clock
        # The waits going on: a recordings run that waits here is not in
        # flight (ModeHarness.recordings_busy).
        self.waiting = 0
        # The tasks waiting here: a local read that waits for a pause is not
        # at work (ModeHarness.local_busy, RV-OA-T1d KL-6).
        self.sleepers: weakref.WeakSet[asyncio.Task[Any]] = weakref.WeakSet()

    def __getattr__(self, name: str) -> Any:
        return getattr(asyncio, name)

    async def sleep(self, delay: float, result: Any = None) -> Any:
        if delay <= 0:
            return await asyncio.sleep(0, result)
        due: asyncio.Future[None] = asyncio.get_running_loop().create_future()

        def wake() -> None:
            if not due.done():
                due.set_result(None)

        timer = self._clock.call_later(delay, wake)
        task = asyncio.current_task()
        self.waiting += 1
        if task is not None:
            self.sleepers.add(task)
        try:
            await due
        finally:
            self.waiting -= 1
            if task is not None:
                self.sleepers.discard(task)
            timer.cancel()
        return result


def clocked_service_wait(
    clock: SteadyClock,
    parked: weakref.WeakKeyDictionary[Any, list[Callable[[], bool]]] | None = None,
    spinning: list[str] | None = None,
    short: list[float] | None = None,
) -> Callable[..., Any]:
    """LocalPollingService._wait on the test clock: the scheduler of the
    local reads works out its next wake on the test clock but waited for it
    with asyncio.timeout on the loop's real time. A wake due in a fraction
    of a second then came in real time while Home Assistant finished a
    step, so how many reads a step of the harness made depended on the load
    of the machine (OA-11a-S10 went through under load). Here it waits until
    the harness moves the test clock past it or the event comes; a wake due
    at once (the product's 0.01 s) still only yields to the loop, unless it
    comes AT_ONCE_REPEATS times in a row while the test clock stands still:
    then it waits its 0.01 s on the test clock (parked), as on a running
    system, where the clock moves on meanwhile (after a long phase in L the
    ageing loop kept waking at once and held the bridge for good, RV-OA-T1d
    round 4). A loop parked so in AT_ONCE_SPIN_STEPS clock states in a row
    without a real wait in between would spin in operation: the wait raises
    an AssertionError that names the loop (its task) and adds the message to
    ``spinning`` (ModeHarness.local_busy fails the step with it, since the
    product's loops do not catch it; RV-OA-T1d round 5). So does a loop whose
    last WAKE_WINDOW waits ask for too little time (MAX_WAKES_PER_SECOND), as
    waits of 0 s and 0.011 s by turns would (RV-OA-T1d round 6). ``short``
    holds the due test times of the parked wakes at once (ShortWaitBridge).
    ``parked``
    holds the waits on the clock per service, each asked whether it still
    sleeps (ModeHarness.local_busy): one the clock or the event woke counts
    as at work at once. Counted off only when the loop ran again, a step
    could end in between and its register missed what the loop published
    then (a value that ages out at the end of a step, OA-T1d-N1)."""

    # Per event: the clock of the last wake at once, how many came at it, and
    # in how many clock states in a row the loop was parked.
    repeats: weakref.WeakKeyDictionary[asyncio.Event, tuple[float, int, int]] = (
        weakref.WeakKeyDictionary()
    )
    # Per event: the waits of the last WAKE_WINDOW calls as the product would
    # wait them (at least its 0.01 s), and their sum.
    waits_asked: weakref.WeakKeyDictionary[
        asyncio.Event, tuple[deque[float], list[float]]
    ] = weakref.WeakKeyDictionary()

    def fail(event: asyncio.Event, text: str) -> None:
        task = asyncio.current_task()
        name = task.get_name() if task is not None else repr(event)
        message = f"{name!r} {text} - would spin in operation"
        if spinning is not None:
            spinning.append(message)
        raise AssertionError(message)

    def rate(event: asyncio.Event, delay: float) -> None:
        recent, total = waits_asked.setdefault(
            event, (deque(maxlen=WAKE_WINDOW), [0.0])
        )
        if len(recent) == WAKE_WINDOW:
            total[0] -= recent[0]
        asked = max(_AT_ONCE, delay)
        recent.append(asked)
        total[0] += asked
        if len(recent) == WAKE_WINDOW and total[0] * MAX_WAKES_PER_SECOND < WAKE_WINDOW:
            fail(
                event,
                f"asks for {total[0]:.2f} s in {WAKE_WINDOW} waits"
                f" ({WAKE_WINDOW / total[0]:.0f} wakes a second)",
            )

    async def wait(service: Any, event: asyncio.Event, delay: float) -> None:
        rate(event, delay)
        if delay <= _AT_ONCE:
            now = clock.monotonic()
            at, count, streak = repeats.get(event, (now, 0, 0))
            if at != now and count < AT_ONCE_REPEATS:
                streak = 0  # the clock state before ended without parking
            count = count + 1 if at == now else 1
            if count == AT_ONCE_REPEATS:
                streak += 1
                if streak >= AT_ONCE_SPIN_STEPS:
                    fail(event, f"wakes at once in {streak} steps in a row")
            repeats[event] = (now, count, streak)
            if count < AT_ONCE_REPEATS:
                try:
                    async with asyncio.timeout(_AT_ONCE):
                        await event.wait()
                except TimeoutError:
                    pass
                return
            delay = _AT_ONCE
        else:
            repeats.pop(event, None)
        due: asyncio.Future[None] = asyncio.get_running_loop().create_future()

        def wake() -> None:
            if not due.done():
                due.set_result(None)

        timer = clock.call_later(delay, wake)
        # A parked wake at once: the bridge lets it end at its own test time
        # within a step (ShortWaitBridge).
        at_once = short if short is not None and delay <= _AT_ONCE else None
        if at_once is not None:
            at_once.append(timer.due)
        waiter = asyncio.ensure_future(event.wait())
        waits = None if parked is None else parked.setdefault(service, [])

        def asleep() -> bool:
            # Woken by the clock or the event: at work at once, before the
            # loop runs again (a step must not end in between).
            return not due.done() and not event.is_set()

        if waits is not None:
            waits.append(asleep)
        try:
            await asyncio.wait((due, waiter), return_when=asyncio.FIRST_COMPLETED)
        finally:
            if waits is not None:
                waits.remove(asleep)
            if at_once is not None:
                at_once.remove(timer.due)
            timer.cancel()
            waiter.cancel()
            due.cancel()

    return wait


class ShortWaitBridge(LoopBridge):
    """The bridge of the harness: with ordered=False a parked wake at once of
    the local scheduler (clocked_service_wait, its 0.01 s on the test clock)
    ends at its own test time within the step, as on a running system, not
    at the end of the next step. Else a value of the local plant at its
    freshness boundary (renew a rounding step before the clock) went on at
    the next step end, where the next path stood on its boundary, and the
    count of the spin guard ran on over three single wakes of different
    paths (FIX-LP). ordered=True fires every timer at its own time anyway."""

    def __init__(
        self, hass: Any, clock: SteadyClock, *, short: list[float], **kwargs: Any
    ) -> None:
        super().__init__(hass, clock, **kwargs)
        # The test times (clock.monotonic) the parked wakes at once are due.
        self.short = short

    def _short_ahead(self) -> float | None:
        if not self.short:
            return None
        return max(1e-6, min(self.short) - self.clock.monotonic())

    async def advance(self, seconds: float, *, step: float | None = None) -> None:
        if self.ordered:
            await super().advance(seconds, step=step)
            return
        remaining = seconds
        step = seconds if step is None or step <= 0 else step
        while remaining > 1e-9:
            part = min(step, remaining)
            await self.quiet()
            for _ in range(MAX_SHORT_WAITS_PER_STEP):
                ahead = self._short_ahead()
                if ahead is None or ahead >= part - 1e-9:
                    break
                await super().advance(ahead)
                part -= ahead
                remaining -= ahead
            else:
                raise AssertionError(
                    f"more than {MAX_SHORT_WAITS_PER_STEP} parked wakes at once"
                    " in one step"
                )
            await super().advance(part)
            remaining -= part


class _CountingClock:
    """The test clock as the request gate of the Open Web API gets it: the
    same clock, its sleeps counted (OA-ON T2: the waits of the gate for its
    burst bucket move the clock beyond the steps of the harness)."""

    def __init__(self, clock: SteadyClock) -> None:
        self._clock = clock
        self.slept = 0.0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._clock, name)

    async def sleep(self, seconds: float) -> None:
        self.slept += max(0.0, seconds)
        await self._clock.sleep(seconds)


# OA-ON P1b: the heat demand in the shape of the example of the Open Web API
# (tests/fixtures/open_web_api_examples.json); the capture of the test plant
# has no document of it.
HEAT_DEMAND_DOCUMENT: Final[Mapping[str, Any]] = MappingProxyType(
    {
        "id": "/heatSources/actualHeatDemand",
        "type": "arrayData",
        "writeable": 0,
        "values": ["ch", "dhw"],
        "allowedValues": [
            "",
            "ch",
            "dhw",
            "frost",
            "ch_heat",
            "ch_cool",
            "dhw_exclusive",
            "dhw_nonexclusive",
            "pool",
        ],
    }
)


# Less than any wait of a timer: what the test clock may lie off a moment it
# was moved to (float seconds, clocked_time_change).
_CLOCK_SLACK: Final = timedelta(milliseconds=1)


def clocked_time_change(clock: SteadyClock) -> Callable[..., Callable[[], None]]:
    """async_track_time_change of the recordings manager on the test clock
    and its date: the hourly run (at its minute of the hour, Home
    Assistant's time zone) fires when the harness moves the test clock past
    it. Home Assistant's own tracker plans the next run from the real date,
    so on the test clock it never fired (OA-T1d task 11). The next run is
    worked out in local time by wall-clock arithmetic: across a change of
    daylight saving time it would lie an hour off (the test date, 25
    December, has none; RV-OA-T1d KL-7)."""

    def track(
        hass: HomeAssistant,
        action: Callable[[datetime], Any],
        hour: Any = None,
        minute: Any = None,
        second: Any = None,
    ) -> Callable[[], None]:
        timers: list[Any] = []

        def arm() -> None:
            now = dt_util.as_local(clock.now())
            due = now.replace(
                minute=int(minute or 0), second=int(second or 0), microsecond=0
            )
            if hour is not None:
                due = due.replace(hour=int(hour))
            # Fired at its moment, the clock may show it a microsecond early
            # (float seconds): that moment is not due again (the ordered
            # bridge ran the hourly run twice, OA-T1d-S38).
            while due <= now + _CLOCK_SLACK:
                due += timedelta(hours=1 if hour is None else 24)
            timers.append(clock.call_later((due - now).total_seconds(), fire))

        def fire() -> None:
            arm()
            # After the time change of this step, as Home Assistant's own
            # tracker: started inside the step, the run's request got a
            # timeout of the loop the same step's time change ended at once.
            hass.loop.call_soon(action, clock.now())

        arm()

        def unsubscribe() -> None:
            for timer in timers:
                timer.cancel()

        return unsubscribe

    return track


class ModeHarness:
    """One entry in one mode with the three servers (module docstring).

    Its bridge (LoopBridge) runs with ordered=False by default: each step
    fires every timer due by its end at once, a timer set late in a step
    fires only with the next step, and a coordinator's refresh loses 0 to
    1 s to the real time per interval. A test that measures counts, rates
    or times sets ``harness.bridge.ordered = True`` before ``async with``
    (OA-T1d-S21). The local scheduler suffers most: its short waits on the
    test clock end only with the next step, so it reads about one path per
    step (measured, 30 min of L with the source on: 32 reads, against 4436
    with ordered=True), and a value with an interval of 60 s ages out
    between two reads (the heat demand turns unavailable now and then, it
    never does with ordered=True; OA-T1d-N4, RV-OA-T1d round 4 KL-R4-1)."""

    def __init__(
        self,
        hass: HomeAssistant,
        mode: str,
        *,
        hass_storage: dict[str, Any] | None = None,
        clock: SteadyClock | None = None,
        tmp_path: Any = None,
        source_on: bool = True,
    ) -> None:
        self.hass = hass
        # The source of the Open Web API as the registry row offers it since
        # OA-ON; False switches it dark (managed_open_web_api.source_offered,
        # B-101; RV-W5 W-2).
        self.source_on = source_on
        self.hass_storage = {} if hass_storage is None else hass_storage
        self.mode = mode
        self.clock = clock or SteadyClock()
        self.gate_clock = _CountingClock(self.clock)
        # The request gates of the Open Web API the entry built (INV-36) in
        # this run of Home Assistant, and the requests without a purpose of
        # the gates of earlier runs (retire_gates).
        self.gates: list[Any] = []
        self._retired_unclassified = 0
        self.tmp_path = tmp_path
        self.local = LocalServer()
        self.app: RrcCloud | None = None
        self.simulator = SimulatedOpenWebApi(
            clock=self.clock,
            gateways=[default_gateway(gateway_id=GATEWAY_ID)],
            keys={KEY: "valid"},
        )
        # OA-ON P1b: the Open Web API of the test plant offers the heat demand
        # (its spec allows it); a test that needs it refused drops it.
        self.simulator.gateway.add(HEAT_DEMAND_DOCUMENT)
        # A step of the bridge waits for the requests to the simulator in
        # flight (FIX-TH).
        # So does a run of the recordings (a background task Home Assistant
        # does not wait for): the next step otherwise ended its request with
        # a timeout of the loop (task 11).
        self.clocked = ClockedAsyncio(self.clock)
        self.recordings_managers: weakref.WeakSet[Any] = weakref.WeakSet()
        # And the local reads: the scheduler's reads and wakes are tasks of
        # its own Home Assistant does not wait for; how many of them a step
        # made depended on the load (OA-T1d-N0, OA-11a-S10).
        self.local_services: weakref.WeakSet[Any] = weakref.WeakSet()
        self.parked: weakref.WeakKeyDictionary[Any, list[Callable[[], bool]]] = (
            weakref.WeakKeyDictionary()
        )
        # The parked wakes at once of the local scheduler, by due test time.
        self.short_waits: list[float] = []
        self.bridge = ShortWaitBridge(
            hass,
            self.clock,
            short=self.short_waits,
            busy=(self.simulator.busy, self.recordings_busy, self.local_busy),
        )
        # Loops of the local scheduler that would spin (clocked_service_wait).
        self.spinning: list[str] = []
        self.entry: MockConfigEntry | None = None
        # Token refreshes of the app account (P6), by the time of the clock.
        self.refreshes: list[float] = []
        # The pacers of local update passes that ran on the clock (shown).
        self._pacers: weakref.WeakSet[LocalPassPacer] = weakref.WeakSet()
        # Per half of the last reload_and_restart: the seconds settle waited
        # for objects once the servers of the mode had answered.
        self.held: dict[str, float] = {}
        self.waited_for_objects = 0.0
        # Per half: the seconds settle waited, once the servers had
        # answered, for stand-ins of entities that were real before.
        self.back: dict[str, float] = {}
        self.waited_for_real = 0.0
        # The test time the last change with register_only let the local scan
        # go on (complete_local_scan).
        self.scan_waited = 0.0
        # The step of the hour of the last window (_window; 0: none ran).
        self.window_step = 0.0
        self._stack = ExitStack()

    # ------------------------------------------------------------ servers
    def counts(self) -> Counts:
        app = self.app
        return Counts(
            self.local.count,
            0 if app is None else sum(app.calls.values()),
            len(self.simulator.journal),
        )

    def assert_one_cloud(self, since: Counts | None = None) -> Counts:
        """At most the cloud of the mode was asked (P6); returns the counts."""
        found = self.counts() - (since or Counts())
        expected = CLOUD_OF[self.mode]
        assert set(found.clouds) <= {expected} - {None}, (self.mode, found)
        return found

    # ------------------------------------------------------------ running
    @contextmanager
    def _patches(self) -> Iterator[None]:
        plant = PLANTS["k40_cloud"]
        self.app = plant.build()
        gateway = Gateway(GATEWAY_ID, device_type="k40")
        with ExitStack() as stack:
            stack.enter_context(
                cloud_patches(self.app, SharedClock(self.clock), gateway)
            )
            for module in (local_setup, managed_local):
                stack.enter_context(
                    _attribute(module, "read_local_probe", self.local.probe)
                )
            stack.enter_context(
                _attribute(
                    managed_local, "LocalReadClient", self.local.client(self.clock)
                )
            )
            stack.enter_context(
                _attribute(managed_local, "LocalPollingService", self._local_service)
            )
            # Its waits between the reads on the test clock as well, so a
            # step makes the same reads whatever the load (OA-T1d-N0).
            stack.enter_context(
                _attribute(
                    _LOCAL_SERVICE,
                    "_wait",
                    clocked_service_wait(
                        self.clock, self.parked, self.spinning, self.short_waits
                    ),
                )
            )
            stack.enter_context(_attribute(LocalPassPacer, "_now", self._pacer_now()))
            # OA-11b: the local plant offers the hot gas temperature of hs1,
            # a local single value the Open Web API feeds in O and OL; its
            # scheduler reads it among its anchors (at about one read a step
            # its search reaches the path only after some 540 others), so the
            # hand-over of such a value to the local access is part of every
            # change.
            stack.enter_context(
                _attribute(local_policy, "ANCHORS", local_anchors(local_policy.ANCHORS))
            )
            stack.enter_context(
                _attribute(TokenManager, "_refresh", self._counted_refresh())
            )
            stack.enter_context(
                _attribute(
                    managed_open_web_api, "OpenWebApiClient", self._open_web_api_client
                )
            )
            stack.enter_context(
                _attribute(managed_open_web_api, "RequestGate", self._open_web_api_gate)
            )
            # OA-5a-N3: the waits before the read-backs of a change through
            # the Open Web API (3 s and 10 s, plan 3.10) pass on the test
            # clock, not in real time (only this wait, not asyncio).
            stack.enter_context(
                _attribute(write_service, "_read_back_wait", self.clock.sleep)
            )
            # The same wait of the write ways of the app cloud, the local
            # access and iCom (writes.WriteService, RV-OA-5a-N3 item 4).
            stack.enter_context(_attribute(writes, "_read_back_wait", self.clock.sleep))
            # The waits of the local reads and the recordings, and the new
            # read of a missing manual setpoint of the coordinator (3, 10 and
            # 20 s), wait in test time (ClockedAsyncio).
            clocked = self.clocked
            for module in (managed_local, recordings_manager):
                stack.enter_context(_attribute(module, "asyncio", clocked))
            stack.enter_context(
                _attribute(coordinator_module, "_recovery_wait", clocked.sleep)
            )
            # The manager of the local pauses (one for all of Home
            # Assistant) with its store in the test's directory, on the test
            # clock (RV-OA-MOD4 K-2): a pause stays in this harness.
            stack.enter_context(
                _attribute(local_budget, "LocalBudgetManager", self._budget_manager)
            )
            # The recordings on the test clock and its date; the hourly run
            # fires when the test clock passes its minute (task 11).
            stack.enter_context(
                _attribute(
                    recordings_manager, "RecordingsManager", self._recordings_manager
                )
            )
            stack.enter_context(
                _attribute(
                    recordings_manager,
                    "async_track_time_change",
                    clocked_time_change(self.clock),
                )
            )
            stack.enter_context(
                _attribute(
                    managed_open_web_api, "source_offered", lambda: self.source_on
                )
            )
            # Home Assistant's time and its point-in-time timers on the test
            # time of the bridge, as on a running system: a cloud reading
            # outlives its validity, a timer fires at its moment (OA-T1d-N7
            # part 2; tests/helpers/coupled_time.py). The bridge is looked up
            # at each call (a long run puts in its own before the start).
            stack.enter_context(coupled_time(lambda: self.bridge))
            yield

    def _counted_refresh(self) -> Callable[..., Any]:
        """TokenManager._refresh, counted for P6."""
        original = TokenManager._refresh
        refreshes, clock = self.refreshes, self.clock

        async def refresh(manager: TokenManager, trigger: str) -> str:
            refreshes.append(clock.monotonic())
            return await original(manager, trigger)

        return refresh

    def _pacer_now(self) -> Callable[[LocalPassPacer], float]:
        """LocalPassPacer._now on the common clock: the spacing of five
        seconds between two update passes of local readings passes in test
        time; on the loop's real time a pass ran at once or waited for the
        next step depending on the load (OA-T1c-S25)."""
        pacers, clock = self._pacers, self.clock

        def now(pacer: LocalPassPacer) -> float:
            pacers.add(pacer)
            return clock.monotonic()

        return now

    async def shown(self) -> Register:
        """The register once every local reading already answered is shown:
        a trailing update pass still waiting (LocalPassPacer) runs now,
        without moving the clock. Its timer is due on the loop's real time
        as well, so whether it had run when the register was read depended
        on the load (OA-T1c-S25: the live entry lacked a reading of the last
        step its reload showed)."""
        for pacer in tuple(self._pacers):
            if (timer := pacer._timer) is not None:
                timer()
                pacer._due()
        await self.hass.async_block_till_done()
        return self.register()

    def _open_web_api_client(self, session: Any, *args: Any, **kwargs: Any) -> Any:
        """The client of an Open Web API access: routed to the simulator, its
        exchanges counted for the bridge."""
        return _OPEN_WEB_API_CLIENT(
            self.simulator.counted_session(session),
            *args,
            **{**kwargs, "base_url": self.simulator.base_url},
        )

    def _open_web_api_gate(self, *args: Any, **kwargs: Any) -> Any:
        """The request gate of the Open Web API (and of a new key) on the
        common clock (FIX-TH): its waits for the burst bucket and the queue
        pass in test time, never in real time (the system clock of the gate
        slept for real, RealWaitError in a test with a catalog ID); they are
        counted (``gate_waited``)."""
        gate = _OPEN_WEB_API_GATE(*args, **{**kwargs, "clock": self.gate_clock})
        self.gates.append(gate)
        return gate

    def unclassified(self) -> int:
        """The requests of the Open Web API asked for without a purpose since
        the start of the harness (INV-36, OA-TOR-Z2: every producer sets one,
        so this stays 0 in every row with the Open Web API), also those of
        the gates of earlier runs of Home Assistant."""
        return self._retired_unclassified + sum(
            gate.unclassified for gate in self.gates
        )

    def retire_gates(self) -> None:
        """A new start of Home Assistant builds the request gate anew: the
        harness lets the old gates go (kept, each held its book and the
        copies of its store over the restarts of a long run, RV-OA-LL round
        20 W-2) and keeps only their count of requests without a purpose."""
        self._retired_unclassified += sum(gate.unclassified for gate in self.gates)
        self.gates.clear()

    @property
    def gate_waited(self) -> float:
        """The test time the request gates of the Open Web API slept (each
        sleep moves the common clock beyond the steps of ``advance``;
        OA-ON T2)."""
        return self.gate_clock.slept

    def _budget_manager(self, hass: HomeAssistant, **kwargs: Any) -> Any:
        """LocalBudgetManager of the harness: the test clock and, with a
        temporary directory, its store there (a factory, no private
        attribute of local_budget)."""
        if self.tmp_path is not None:
            kwargs["path"] = Path(self.tmp_path) / local_budget.BUDGET_KEY
        return _BUDGET_MANAGER(hass, **{**kwargs, "clock": self.clock.monotonic})

    async def fresh_budget(self) -> None:
        """A new start of Home Assistant builds the manager of the local
        pauses anew: the old one goes (closed, its pauses saved in its store)
        and the next one restores them from the store (RV-OA-MOD4 K-2; a
        reload keeps the manager, as Home Assistant does)."""
        manager = self.hass.data.pop(local_budget.BUDGET_KEY, None)
        if manager is not None:
            await manager.close()

    def _recordings_manager(self, *args: Any, **kwargs: Any) -> Any:
        """The recordings manager on the date of the test clock (task 11)."""
        manager = _RECORDINGS_MANAGER(*args, **{**kwargs, "now": self.clock.now})
        self.recordings_managers.add(manager)
        return manager

    def recordings_busy(self) -> bool:
        """A run of the recordings is in flight: more runs going on than
        waits on the test clock (a wait ends only when the clock moves, so
        the bridge must not wait for it)."""
        running = sum(1 for manager in self.recordings_managers if manager.running)
        return running > self.clocked.waiting

    def align_open_web_api(self) -> None:
        """The readings of the simulator as those of the app plant: every
        value both answer with the same unit (RV-OA-11a round 2 item 2: the
        app counted 304 h, the simulator 10000 h, and after O -> A the
        counters stayed unavailable, as a counter does not fall)."""
        assert self.app is not None
        for gateway in self.simulator.gateways.values():
            for path, document in gateway.documents.items():
                resource = self.app.tree.get(path)
                if resource is None:
                    continue
                if _same_parts(document.get("values"), resource.values):
                    # The counters of a list (working times, energy totals:
                    # emonValue), part by part with the app's numbers.
                    document["values"] = deepcopy(list(resource.values))
                    continue
                if not isinstance(document.get("value"), int | float):
                    continue
                value = resource.value
                unit = resource.metadata.unit if resource.metadata else None
                if (
                    isinstance(value, int | float)
                    and not isinstance(value, bool)
                    and unit == document.get("unitOfMeasure")
                ):
                    document["value"] = value

    def _local_service(self, *args: Any, **kwargs: Any) -> Any:
        """The local polling service on the common clock; its schedule file
        in the temporary directory of the test."""
        service = _LOCAL_SERVICE(*args, **{**kwargs, "clock": self.clock.monotonic})
        if self.tmp_path is not None:
            service.store._path = self.tmp_path / service.store._path.name
        self.local_services.add(service)
        return service

    def local_busy(self) -> bool:
        """The local scheduler is at work: a read of it runs (one that waits
        on the test clock, e.g. for a pause, does not), or one of its two
        loops (reads, ageing of the values) is not parked on the test clock
        (it waits only until the clock moves, so the bridge must not wait for
        it; a loop that keeps setting wakes due at once is never parked, so
        quiet() names this check when its patience is spent). A loop that
        would spin in operation (``spinning``) fails the step at once."""
        if self.spinning:
            raise AssertionError(self.spinning[0])
        for service in self.local_services:
            loops = [
                task
                for task in (
                    getattr(service, "_main", None),
                    getattr(service, "_age", None),
                )
                if task is not None and not task.done()
            ]
            if not loops:
                continue
            if any(
                not task.done() and task not in self.clocked.sleepers
                for task in service._workers.values()
            ):
                return True
            if sum(asleep() for asleep in self.parked.get(service, ())) < len(loops):
                return True
        return False

    async def __aenter__(self) -> ModeHarness:
        await self.simulator.start()
        await self.fresh_budget()
        self._stack.enter_context(self._patches())
        self.align_open_web_api()
        case = mode_case(self.mode)
        (stored,) = case["entries"]
        prepare_storage(self.hass_storage, case)
        self.entry = MockConfigEntry(
            domain=DOMAIN,
            entry_id=stored["entry_id"],
            unique_id=stored["unique_id"],
            title=stored["title"],
            version=stored["version"],
            minor_version=stored["minor_version"],
            data=stored["data"],
            options=stored["options"],
        )
        self.entry.add_to_hass(self.hass)
        await load_registries(self.hass, case)
        await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.hass.async_block_till_done()
        await self.sources_started()
        return self

    async def sources_started(self) -> None:
        """Wait, without moving the clock, until every source of the loaded
        entry started once or failed once. Their first attempts run in
        background tasks that may first load catalogs in the executor, work
        the test clock does not move: on a loaded machine the steps of the
        bridge ran before the first attempt, and the start mode had no
        entity yet when the change began (FIX-TH Laststabilität: "nothing to
        check" in T05 and T13). The limit is the Patience of the replay."""
        assert self.entry is not None
        if self.entry.state is ConfigEntryState.LOADED:
            await await_sources_started(self.hass, self.entry)

    async def __aexit__(self, *_exc: object) -> None:
        try:
            if self.entry is not None and self.entry.state is ConfigEntryState.LOADED:
                await self.hass.config_entries.async_unload(self.entry.entry_id)
                await self.hass.async_block_till_done()
        finally:
            try:
                await self.fresh_budget()
            finally:
                self._stack.close()
                await self.simulator.stop()

    async def advance(self, seconds: float, *, step: float | None = None) -> None:
        """Let time pass for everything at once (no real waiting)."""
        await self.bridge.advance(seconds, step=step)

    # ------------------------------------------------------------ modes
    def management(self) -> ConfigurationManagement:
        assert self.entry is not None
        return ConfigurationManagement(self.hass, self.entry)

    def current_mode(self) -> str:
        """The mode the stored entry is in now: the letters of its switched-on
        accesses that serve the plant (an access switched off serves nothing,
        T09b, T18b; one without a binding rests after a cloud change, T06,
        T10: its sign-in or key stays until the user removes it, INV-06)."""
        snapshot = self.management().current()
        switched = snapshot.to_options()["connections"]
        bound = {item.connection_id for item in snapshot.bindings.values()}
        kinds = {
            item.kind
            for key, item in snapshot.connections.items()
            if key in bound and switched.get(key, {}).get("enabled", True) is not False  # type: ignore[union-attr]
        }
        return "".join(
            letter
            for letter, kind in (("A", APP_KIND), ("O", WEB_KIND), ("L", LOCAL_KIND))
            if kind in kinds
        )

    async def run_step(self, step: str) -> None:
        """One step of the transition table (STEPS); a step of a later
        package raises StepMissing."""
        package = STEPS[step]
        if package is not None:
            raise StepMissing(step, package)
        management = self.management()
        before = management.current()
        if step.startswith("cloud_change_to_"):
            await self._cloud_change(management, step.removeprefix("cloud_change_to_"))
            await self.quiesce()
            return
        verb, _, kind = step.partition("_")
        kind = {"app": APP_KIND, "local": LOCAL_KIND, "open_web_api": WEB_KIND}[kind]
        if verb == "remove":
            for connection_id in _kind_ids(before, kind):
                management.remove(management.edit(connection_id))
        elif verb in ("off", "on"):
            for connection_id in _kind_ids(before, kind):
                management.set_enabled(management.edit(connection_id), verb == "on")
        elif kind == APP_KIND:
            management.connect_cloud(before, _with_base_access(before, APP_KIND))
        elif kind == WEB_KIND:
            await self._join_open_web_api(management, before)
        else:
            management.commit_local_access(before, _with_base_access(before, kind))
        await self.quiesce()

    async def _join_open_web_api(
        self, management: ConfigurationManagement, before: ConfigurationSnapshot
    ) -> None:
        """The key entry with the join of the plant (6.3, 4.5 steps 2-6): the
        key is checked with the gateway list of the simulator (OA-4b), the
        plant's gateway must be offered, its modules are compared over one
        /system/basicInfo (G2); the cloud change of OA-7 stores the new
        access with the binding of the plant. Beside an active app access
        the join is refused (two_cloud_accesses, INV-03): the way from A or
        AL is the cloud change (T06, T13)."""
        if _kind_ids(before, APP_KIND):
            data, options = before.to_data(), before.to_options()
            add_other(data, options)
            row = access_type(WEB_KIND)
            assert row is not None
            minor = max(before.minor_version, row.min_minor)
            management.connect_cloud(
                before,
                load_configuration(before.owner_id, data, options, minor_version=minor),
            )
            return
        await self._cloud_change(management, "open_web_api")

    async def _web_check(self) -> CloudCheck:
        """G2 of the Open Web API against the simulator: the key check of
        OA-4b (one gateway list) and the module check of the join (one
        /system/basicInfo)."""
        assert self.entry is not None
        with _attribute(
            open_web_api_key_entry, "OPEN_WEB_API_BASE_URL", self.simulator.base_url
        ):
            check = await open_web_api_key_entry.check_key(self.hass, KEY)
            if check.error is not None or GATEWAY_ID not in {
                entry.gateway_id for entry in check.offered
            }:
                raise AssertionError(f"key check: {check.error}, {check.offered}")
            modules = await open_web_api_key_entry.check_plant(
                self.hass, KEY, GATEWAY_ID, None
            )
        return CloudCheck(monotonic(), True, GATEWAY_K40, modules)

    async def _cloud_change(self, management: ConfigurationManagement, to: str) -> None:
        """The cloud change of OA-7 (4.5): the plant goes to the cloud ``to``
        with one save; the access of that cloud is the stored one or a new
        one (Open Web API: the checked key as the planned setup stores it;
        app: the sign-in of the base plant)."""
        before = management.current()
        (target_id,) = before.targets
        kind = {"open_web_api": WEB_KIND, "app": APP_KIND}[to]
        existing = _kind_ids(before, kind)
        new: NewAccess | None = None
        if kind == WEB_KIND:
            check = await self._web_check()
            if not existing:
                data, options = before.to_data(), before.to_options()
                add_other(data, options)
                new = NewAccess(
                    WEB,
                    data["connections"][WEB],  # type: ignore[index]
                    options["connections"][WEB],  # type: ignore[index]
                )
        else:
            check = CloudCheck(monotonic(), True, GATEWAY_K40, MODULES_UNKNOWN)
            if not existing:
                (base,) = base_case()["entries"]
                ((connection_id, record),) = (
                    (key, value)
                    for key, value in base["data"]["connections"].items()
                    if value["kind"] == APP_KIND
                )
                new = NewAccess(
                    connection_id,
                    deepcopy(record),
                    deepcopy(base["options"]["connections"][connection_id]),
                )
        connection_id = None if new is not None else existing[0]
        edit = management.cloud_change_edit(target_id, connection_id)
        await async_cloud_change(
            self.hass,
            management,
            edit,
            CloudChangeRequest(
                target_id,
                kind,
                connection_id=connection_id,
                new_access=new,
                binding_id=f"binding_{to}_{GATEWAY_ID}",
                check=check,
            ),
        )

    async def quiesce(self) -> None:
        """Let the closing of replaced drivers end before the clock moves:
        their close tasks are not tracked by Home Assistant, and a step of
        the bridge would fire their time-outs (CLOSE_TIMEOUT) while a save
        still runs in the executor. A stopped connection starts the close of
        its driver only once its sources ended, so a task still being
        cancelled counts as closing too (row T04 under load: the close of the
        local connection began after the wait and the first step of the
        window timed it out). The limit is a Patience (background.until):
        under load the closes take longer without failing the row (FIX-TH
        Laststabilität); a close that never ends still fails it."""
        await self.hass.async_block_till_done()
        await until(
            self.hass,
            lambda: not any(_closing(task) for task in asyncio.all_tasks()),
            "closing drivers did not end",
            seconds=QUIESCE_SECONDS,
        )

    def register(self) -> Register:
        assert self.entry is not None
        return capture(self.hass, self.entry.entry_id)

    def _sampling(self, before: Register) -> tuple[dict[str, list[float]], Any]:
        """Every value of a total_increasing entity while the change runs."""
        watched = {
            row["entity_id"]
            for key, row in before.entities.items()
            if before.states.get(row["entity_id"], {}).get("state_class")
            == "total_increasing"
        }
        samples: dict[str, list[float]] = {entity_id: [] for entity_id in watched}
        self._unavailable: set[str] = set()
        shown = {row["entity_id"] for row in before.entities.values()}
        for entity_id in watched:
            value = _number(before.states[entity_id]["state"])
            if value is not None:
                samples[entity_id].append(value)

        def changed(event: Event[Any]) -> None:
            entity_id = event.data["entity_id"]
            state = event.data.get("new_state")
            old = event.data.get("old_state")
            if (
                entity_id in shown
                and old is not None
                and old.state != STATE_UNAVAILABLE
                and (state is None or state.state == STATE_UNAVAILABLE)
            ):
                self._unavailable.add(entity_id)
            if entity_id in samples and state is not None:
                value = _number(state.state)
                if value is not None:
                    samples[entity_id].append(value)

        return samples, self.hass.bus.async_listen(EVENT_STATE_CHANGED, changed)

    async def _window(self, *, hour: bool = True, step: float = WINDOW_STEP) -> Counts:
        """The requests per server from the step on (less IN_FLIGHT_GRACE)
        while the new mode settles and runs for an hour (RV-OA-T1c K8;
        hour=False: only while it settles). A remaining risk with the bridge
        that fires every timer at the end of its step (ordered=False, steps
        of 60 s): a timer set late in the last step fires only after the
        window, so a request it would make is not counted (P6, MOD-04)."""
        await self.advance(IN_FLIGHT_GRACE, step=IN_FLIGHT_GRACE)
        mark = self.counts()
        await self.advance(SETTLE_SECONDS - IN_FLIGHT_GRACE, step=60)
        self.window_step = 0.0
        if hour:
            await self.advance(WINDOW_SECONDS, step=step)
            self.window_step = step
        return self.counts() - mark

    async def complete_local_scan(self) -> float:
        """Let the local scan go on with each timer at its own test time
        until a step of SCAN_STEP reads no path not read before, at most
        SCAN_LIMIT; returns the test time it took (register_only of
        change)."""
        ordered = self.bridge.ordered
        self.bridge.ordered = True
        waited = 0.0
        try:
            while waited < SCAN_LIMIT:
                seen = _paths(self.local.reads)
                await self.advance(SCAN_STEP, step=SCAN_STEP)
                waited += SCAN_STEP
                if not _paths(self.local.reads) - seen:
                    break
        finally:
            self.bridge.ordered = ordered
        return waited

    async def change(
        self,
        steps: Iterable[str],
        *,
        caplog: Any = None,
        write: bool = False,
        restart: bool | Iterable[str] = True,
        hour_between: bool = True,
        between_only: bool = False,
        register_only: bool = False,
    ) -> TransitionEvidence:
        """Run the steps of a change and gather its evidence for P1-P11:
        the register before, between two steps and after, the requests per
        server in an hour after it, the values of the counters, the log, the
        channels of P8, service calls on a control of the start and on one
        of the end (P9, ``write=True``) and the register after a reload and
        a restart once the servers of the mode were asked again (P10;
        ``restart``: True for both, or the halves of RESTARTS to run;
        hour_between=False: a state between two steps only settles, it does
        not run for an hour, for the checks of the end only; between_only:
        the steps but the last, each with its hour, for the checks of the
        states between two steps only: the evidence holds them in
        ``between``, its register before stands for the end); register_only:
        the change is checked for P10 and P10a only, its hours run in steps
        of REGISTER_WINDOW_STEP and the local scan is completed after the last
        one (complete_local_scan, ``scan_waited``)."""
        steps = tuple(steps)
        window_step = REGISTER_WINDOW_STEP if register_only else WINDOW_STEP
        self.scan_waited = 0.0
        start = self.current_mode()
        read = len(self.local.reads)
        first = len(caplog.records) if caplog is not None else 0
        before = self.register()
        start_control = self.control_write() if write else None
        controls = [start_control]
        samples, stop = self._sampling(before)
        between: list[TransitionEvidence] = []
        try:
            for index, step in enumerate(steps):
                last = index == len(steps) - 1
                if between_only and last:
                    break
                refreshed = len(self.refreshes)
                await self.run_step(step)
                window = await self._window(hour=last or hour_between, step=window_step)
                if last and register_only:
                    self.scan_waited = await self.complete_local_scan()
                evidence = self._evidence(
                    before, self.register(), window, samples, caplog, first
                )
                # A state between two steps is judged against the register
                # before the change, so against its mode too (P1, P5).
                evidence.start = start
                evidence.app_refreshes = len(self.refreshes) - refreshed
                evidence.app_has_other_bindings = self._app_serves_more()
                evidence.window_step = self.window_step
                evidence.local_on_time = self.bridge.ordered
                evidence.cloud_paths = self.cloud_paths()
                evidence.gap_reads = _paths(self.local.reads[read:]) - _paths(
                    self.local.reads[:read]
                )
                if index < len(steps) - 1:
                    between.append(evidence)
        finally:
            stop()
        if between_only:
            return TransitionEvidence(
                mode=self.current_mode(),
                before=before,
                after=before,
                start=start,
                between=tuple(between),
            )
        evidence.between = tuple(between)
        evidence.scan_waited = self.scan_waited
        evidence.read_locally = _paths(self.local.reads[read:])
        evidence.scanned = evidence.read_locally - _paths(self.local.reads[:read])
        evidence.unavailable = frozenset(self._unavailable)
        if write:
            end_control = self.control_write()
            controls.append(end_control)
            evidence.write_targets = tuple(
                dict.fromkeys(
                    item[0] for item in (start_control, end_control) if item is not None
                )
            )
            writes: dict[str, str | None] = {}
            errors: dict[str, str] = {}
            calls = {item[0]: item for item in controls if item is not None}
            for call in calls.values():
                server, error = await self.write(*call)
                writes[call[0]] = server
                if error is not None:
                    errors[call[0]] = error
            evidence.writes, evidence.write_errors = writes, errors
        if restart:
            evidence.live = await self.shown()
            first = len(self.local.reads)
            evidence.reloaded, evidence.restarted = await self.reload_and_restart(
                RESTARTS if restart is True else tuple(restart)
            )
            evidence.read_later = _paths(self.local.reads[first:]) - _paths(
                self.local.reads[:first]
            )
            evidence.held = dict(self.held)
            evidence.back = dict(self.back)
        return evidence

    def cloud_paths(self) -> frozenset[str]:
        """The paths the test clouds of the current mode offer: the documents
        of the gateway of the Open Web API (O) and the tree of the app plant
        (A); not what the product holds (RV-ON-2 round 3 K-1: a path the
        product loses although its cloud offers it stays a finding). ON-2,
        0f no. 26: a reading only the local access has is none of them."""
        mode = self.current_mode()
        found: set[str] = set()
        if "O" in mode:
            found.update(self.simulator.gateway.documents)
        if "A" in mode and self.app is not None:
            found.update(self.app.tree)
        return frozenset(found)

    def _app_serves_more(self) -> bool:
        """Whether an app access of the entry still serves a binding."""
        snapshot = self.management().current()
        apps = set(_kind_ids(snapshot, APP_KIND))
        return any(item.connection_id in apps for item in snapshot.bindings.values())

    def _evidence(
        self,
        before: Register,
        after: Register,
        window: Counts,
        samples: dict[str, list[float]],
        caplog: Any,
        first: int,
    ) -> TransitionEvidence:
        records = list(caplog.records[first:]) if caplog is not None else []
        warned = [
            record
            for record in records
            if record.levelno >= logging.WARNING
            and not any(re.search(text, record.getMessage()) for text in NOISE)
        ]
        channels = {
            **state_channels(self.hass),
            "storage": storage_channel(
                {
                    key: value
                    for key, value in self.hass_storage.items()
                    if key != "core.config_entries"
                }
            ),
            "issues": issue_channel(self.hass),
        }
        if caplog is not None:
            channels["log"] = log_channel(caplog)
        return TransitionEvidence(
            mode=self.current_mode(),
            before=before,
            after=after,
            window=window,
            unclassified=self.unclassified(),
            samples={key: tuple(values) for key, values in samples.items()},
            # Every logger (Home Assistant's recorder, entity platform and
            # blocking-call notes included), less the named noise.
            warnings=tuple(record.getMessage() for record in warned),
            # The test time of each warning, where the harness stamped it
            # (ChaosHarness: the outage line of #60, P7).
            warning_times=tuple(
                getattr(record, "test_time", None) for record in warned
            ),
            tracebacks=tuple(
                record.getMessage() for record in records if record.exc_info
            ),
            channels=channels,
            open_web_api_paths=frozenset(self.simulator.gateway.documents),
        )

    async def write(
        self, entity_id: str, service: str, data: dict[str, Any]
    ) -> tuple[str | None, str | None]:
        """Call a service of an entity as an automation does: the server
        that got the write (None: none of them) and, for a refused call, the
        type of the error and its translation key ("Type:key"; "Type:" for
        an error without a translated message, plan 4.4)."""
        app_before = len(self.app.writes) if self.app is not None else 0
        web_before = len(_puts(self.simulator.journal))
        domain, _, name = service.partition(".")
        try:
            await self.hass.services.async_call(
                domain, name, {"entity_id": entity_id, **data}, blocking=True
            )
        except RealWaitError:
            # A wait in real time is a fault of the test set-up, not a
            # refused call (RV-OA-5a-N3 K-d).
            raise
        except Exception as error:
            await self.bridge.follow()
            key = getattr(error, "translation_key", None) or ""
            return None, f"{type(error).__name__}:{key}"
        # The waits before the read-backs moved the test clock at once
        # (SteadyClock.sleep): Home Assistant's time follows (RV-OA-5a-N3 K-d).
        await self.bridge.follow()
        await self.advance(60)
        if self.app is not None and len(self.app.writes) > app_before:
            return "app", None
        if len(_puts(self.simulator.journal)) > web_before:
            return "open_web_api", None
        return None, None

    def control_write(self) -> tuple[str, str, dict[str, Any]] | None:
        """A service call an automation could make on a control of the
        plant: its first number, one step away from the value it shows
        (None: no such control)."""
        register = self.register()
        for (platform, _unique_id), row in sorted(register.entities.items()):
            state = self.hass.states.get(row["entity_id"])
            value = None if state is None else _number(state.state)
            if platform != "number" or value is None or state is None:
                continue
            step = float(state.attributes.get("step") or 1)
            high = float(state.attributes.get("max", value + step))
            changed = value + step if value + step <= high else value - step
            return row["entity_id"], "number.set_value", {"value": changed}
        return None

    async def reload_and_restart(
        self, halves: Iterable[str] = RESTARTS
    ) -> tuple[Register | None, Register | None]:
        """The register after a reload of the entry and after a new start,
        each once the servers of the mode were asked again and no switched-on
        entity is a restored placeholder (``settle``); a half not among
        ``halves`` is not run (None)."""
        assert self.entry is not None
        halves = tuple(halves)
        reloaded = restarted = None
        if "reload" in halves:
            real = self.register()
            mark = self.counts()
            await self.hass.config_entries.async_reload(self.entry.entry_id)
            await self.settle(mark, real)
            self.held["reload"] = self.waited_for_objects
            self.back["reload"] = self.waited_for_real
            reloaded = await self.shown()
        if "restart" in halves:
            real = self.register()
            await self.hass.config_entries.async_unload(self.entry.entry_id)
            await self.hass.async_block_till_done()
            self.retire_gates()  # a new start keeps no old gate (P-21)
            # A new start of Home Assistant: a new manager of the local pauses.
            await self.fresh_budget()
            mark = self.counts()
            await self.hass.config_entries.async_setup(self.entry.entry_id)
            await self.settle(mark, real)
            self.held["restart"] = self.waited_for_objects
            self.back["restart"] = self.waited_for_real
            restarted = await self.shown()
        return reloaded, restarted

    async def settle(self, since: Counts, real: Register | None = None) -> float:
        """Let a (re)started entry come up in fine steps: until every server
        of the mode was asked since ``since`` and every switched-on entity is
        a real object, at most RESTART_LIMIT seconds; returns the time it
        took; ``waited_for_objects``: the part of it after the servers had
        answered. A stand-in without a source (3.16) of an entity that was a
        real object in ``real`` (the register before the reload or new
        start) is not there yet either (RV-OA-11a W-1: since every
        registered entity is an object at once, settle ended before the
        readings of the local plant view were back); ``waited_for_real``:
        the part spent on them. (Steps of 60 s let each
        chained start stage wait for the next step: in A the values were back
        only after 300 s, with steps of 5 s after 30 s, RV-OA-T1c W2.)"""
        await self.hass.async_block_till_done()
        await self.sources_started()
        servers = _servers(self.current_mode())
        self.waited_for_objects = self.waited_for_real = 0.0
        ordered = self.bridge.ordered
        # Each timer at its own test time while the entry comes up: with the
        # old bridge the local scheduler read about one path per step, and
        # the stand-ins of the local plant view were back only after 255 to
        # 295 of the 300 s (RESTART_LIMIT), which made each half of P10 of
        # T06 and T17 take 14 to 19 s (TL-20; OA-T1d-N6). Ordered they are
        # back after 10 to 15 s, as on a running system. The chaos model
        # settles so as well (ON-N4): on the old bridge a new start of L read
        # the readings only the local plant view gives one path per step, and
        # they had no object yet after the settle (the former gap (3b)).
        self.bridge.ordered = True
        try:
            waited = await self._settle_steps(since, real, servers)
        finally:
            self.bridge.ordered = ordered
        return waited

    async def _settle_steps(
        self, since: Counts, real: Register | None, servers: Iterable[str]
    ) -> float:
        """The fine steps of settle (see there)."""
        waited = 0.0
        while waited < RESTART_LIMIT:
            asked = self.counts() - since
            if all(asked.of(name) for name in servers):
                register = self.register()
                placeholders = _placeholders(register)
                stood_in = _stood_in(register, real)
                if not placeholders and not stood_in:
                    break
                if placeholders:
                    self.waited_for_objects += RESTART_STEP
                if stood_in:
                    self.waited_for_real += RESTART_STEP
            await self.advance(RESTART_STEP, step=RESTART_STEP)
            waited += RESTART_STEP
        return waited

    def sources(self) -> dict[str, Any]:
        assert self.entry is not None
        owner = self.entry.runtime_data
        return {
            key: source
            for key in owner.connections.snapshot.bindings
            if (source := owner.connections.source_data(key)) is not None
        }


@contextmanager
def _attribute(owner: Any, name: str, value: Any) -> Iterator[None]:
    with patch.object(owner, name, value):
        yield


def mode_harness(hass: HomeAssistant, mode: str, **kwargs: Any) -> ModeHarness:
    """``async with mode_harness(hass, "OL") as harness:`` (module docstring)."""
    return ModeHarness(hass, mode, **kwargs)


# ------------------------------------------------------------------ steps
class StepMissing(NotImplementedError):
    """A step of the transition table that a later package builds."""

    def __init__(self, step: str, package: str) -> None:
        super().__init__(f"{step}: follows with {package}")
        self.step, self.package = step, package


# Every step of the transition table; None: runs with the commands of this
# version, else the package that builds it.
STEPS: Final[Mapping[str, str | None]] = {
    "add_app": None,
    "add_local": None,
    "remove_app": None,
    "remove_local": None,
    "remove_open_web_api": None,
    "off_open_web_api": None,
    "on_open_web_api": None,
    # The key entry with the join of the plant (6.3, G2): the key check of
    # OA-4b, the save of a new access.
    "add_open_web_api": None,
    # cloud_change: one save from one cloud to the other (4.5).
    "cloud_change_to_open_web_api": None,
    "cloud_change_to_app": None,
}


def _with_base_access(
    before: ConfigurationSnapshot, kind: str
) -> ConfigurationSnapshot:
    """The configuration with the access of this kind of the base plant
    added back (connection, binding, identity of the plant, options), as
    the dialog of that access proposes it."""
    (base,) = base_case()["entries"]
    data, options = before.to_data(), before.to_options()
    connections: dict[str, Any] = base["data"]["connections"]
    bindings: dict[str, Any] = base["data"]["bindings"]
    for connection_id, connection in connections.items():
        if connection["kind"] != kind:
            continue
        data["connections"][connection_id] = deepcopy(connection)  # type: ignore[index]
        options["connections"][connection_id] = deepcopy(  # type: ignore[index]
            base["options"]["connections"][connection_id]
        )
        for binding_id, binding in bindings.items():
            if binding["connection_id"] != connection_id:
                continue
            data["bindings"][binding_id] = deepcopy(binding)  # type: ignore[index]
            options["bindings"][binding_id] = deepcopy(  # type: ignore[index]
                base["options"]["bindings"][binding_id]
            )
            target = data["targets"][binding["target_id"]]  # type: ignore[index]
            for identity in base["data"]["targets"][binding["target_id"]]["identities"]:
                if identity["namespace"] == binding["locator"]["namespace"] and not any(
                    item["namespace"] == identity["namespace"]
                    for item in target["identities"]
                ):
                    target["identities"].append(deepcopy(identity))
            order = options["targets"][binding["target_id"]]["read_order"]  # type: ignore[index]
            if binding_id not in order:
                order.insert(0 if kind == LOCAL_KIND else len(order), binding_id)
    if kind == APP_KIND and "default_cloud_connection_id" in base["data"]:
        data["default_cloud_connection_id"] = base["data"][
            "default_cloud_connection_id"
        ]
    data["revision"] = before.revision + 1
    return load_configuration(
        before.owner_id, data, options, minor_version=before.minor_version
    )


# --------------------------------------------------------------- register
@dataclass(frozen=True, slots=True)
class Register:
    """What a change may not move: entity rows, their states and devices."""

    entities: Mapping[tuple[str, str], Mapping[str, Any]]
    states: Mapping[str, Mapping[str, Any]]
    devices: Mapping[tuple[tuple[str, ...], ...], Mapping[str, Any]]
    # ON-2 (0f no. 26): per entity the path of its object and the source it
    # names (``local``/``cloud``, a paired reading beside a local access).
    paths: Mapping[str, str] = field(default_factory=dict)
    sources: Mapping[str, str] = field(default_factory=dict)
    # ON-N4: per entity the readings it reads, its own and those it combines,
    # as the product names them (entity_use.entity_paths; made_from_reads).
    made_from: Mapping[str, frozenset[str]] = field(default_factory=dict)

    def entity_ids(self) -> dict[tuple[str, str], str]:
        return {key: row["entity_id"] for key, row in self.entities.items()}


def _identifiers(device: Any) -> tuple[tuple[str, ...], ...]:
    return tuple(sorted(tuple(item) for item in device.identifiers))


def capture(hass: HomeAssistant, entry_id: str) -> Register:
    """The register of one entry as P1-P3, P5 and P11 compare it."""
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    objects = {
        entity_id: entity
        for platform in entity_platform.async_get_platforms(hass, DOMAIN)
        for entity_id, entity in platform.entities.items()
    }
    by_id = {
        device.id: _identifiers(device)
        for device in dr.async_entries_for_config_entry(devices, entry_id)
    }
    rows: dict[tuple[str, str], Mapping[str, Any]] = {}
    states: dict[str, Mapping[str, Any]] = {}
    paths: dict[str, str] = {}
    sources: dict[str, str] = {}
    made_from: dict[str, frozenset[str]] = {}
    for item in er.async_entries_for_config_entry(entities, entry_id):
        entity = objects.get(item.entity_id)
        description = getattr(entity, "entity_description", None)
        if isinstance(path := getattr(description, "resource_path", None), str):
            paths[item.entity_id] = path
        if inputs := entity_paths(entity):
            made_from[item.entity_id] = inputs
        rows[(item.domain, item.unique_id)] = {
            "entity_id": item.entity_id,
            "name": item.name,
            "area_id": item.area_id,
            "labels": tuple(sorted(item.labels)),
            "disabled_by": item.disabled_by,
            "hidden_by": item.hidden_by,
            "icon": item.icon,
            "device": by_id.get(item.device_id) if item.device_id else None,
        }
        state = hass.states.get(item.entity_id)
        if state is not None:
            states[item.entity_id] = {
                "state": state.state,
                "unit": state.attributes.get("unit_of_measurement"),
                "state_class": state.attributes.get("state_class"),
                "device_class": state.attributes.get("device_class"),
                "restored": state.attributes.get("restored") is True,
                # A stand-in without a source (plan 3.16, OA-11a).
                "sourceless": getattr(entity, "sourceless", False) is True,
            }
            if isinstance(source := state.attributes.get("source"), str):
                sources[item.entity_id] = source
    facts = {
        _identifiers(device): {name: getattr(device, name) for name in DEVICE_FACTS}
        for device in dr.async_entries_for_config_entry(devices, entry_id)
    }
    return Register(rows, states, facts, paths, sources, made_from)


def _closing(task: asyncio.Task[Any]) -> bool:
    if task.done() or task is asyncio.current_task():
        return False
    if task.cancelling():
        return True
    coroutine = task.get_coro()
    name = getattr(coroutine, "__qualname__", "") or ""
    return "close" in task.get_name() or name.rsplit(".", 1)[-1] in (
        "_close",
        "close",
        "_close_driver",
    )


def _servers(mode: str) -> tuple[str, ...]:
    """The servers that serve the accesses of a mode."""
    return tuple(
        server
        for letter, server in (("L", "local"), ("A", "app"), ("O", "open_web_api"))
        if letter in mode
    )


def _placeholders(register: Register) -> list[str]:
    """Switched-on entities without a real object (no state, or the state
    Home Assistant restores for a registered entity not added yet)."""
    found = []
    for row in register.entities.values():
        if row["disabled_by"] is not None:
            continue
        state = register.states.get(row["entity_id"])
        if state is None or state["restored"]:
            found.append(row["entity_id"])
    return found


def _real(register: Register) -> set[str]:
    """The entities that are real objects (a state, not restored, no stand-in
    without a source)."""
    return {
        entity_id
        for entity_id, state in register.states.items()
        if not state["restored"] and not state.get("sourceless")
    }


def _stood_in(register: Register, real: Register | None) -> list[str]:
    """Switched-on entities that are stand-ins without a source in
    ``register`` but were real objects in ``real`` (the register before a
    reload or new start): not there yet (RV-OA-11a W-1)."""
    if real is None:
        return []
    was = _real(real)
    return [
        row["entity_id"]
        for row in register.entities.values()
        if row["disabled_by"] is None
        and row["entity_id"] in was
        and register.states.get(row["entity_id"], {}).get("sourceless")
    ]


def sourceless(register: Register) -> frozenset[str]:
    """The entities that are stand-ins without a source (reason no_source)."""
    return frozenset(
        entity_id
        for entity_id, state in register.states.items()
        if state.get("sourceless")
    )


def _paths(reads: Iterable[Any]) -> frozenset[str]:
    """The paths of the local reads (requests of the read client)."""
    return frozenset(str(getattr(request, "path", request)) for request in reads)


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except TypeError, ValueError:
        return None


def _same_parts(ours: Any, theirs: Any) -> bool:
    """Two lists of counters with the same parts in the same order (each a
    mapping of one name to a number), as emonValue answers them."""

    def names(items: Any) -> list[str] | None:
        if not isinstance(items, list | tuple) or not items:
            return None
        found: list[str] = []
        for item in items:
            if not isinstance(item, Mapping) or len(item) != 1:
                return None
            ((name, value),) = item.items()
            if not isinstance(value, int | float) or isinstance(value, bool):
                return None
            found.append(name)
        return found

    mine = names(ours)
    return mine is not None and mine == names(theirs)


def _puts(journal: Iterable[JournalEntry]) -> list[JournalEntry]:
    return [entry for entry in journal if entry.method == "PUT"]


# --------------------------------------------------------------- evidence
@dataclass(slots=True)
class TransitionEvidence:
    """What a change left behind (ModeHarness.change); checked by
    assert_transition."""

    mode: str
    before: Register
    after: Register
    window: Counts = field(default_factory=Counts)
    samples: Mapping[str, tuple[float, ...]] = field(default_factory=dict)
    warnings: tuple[str, ...] = ()
    warning_times: tuple[float | None, ...] = ()
    tracebacks: tuple[str, ...] = ()
    channels: Mapping[str, str] = field(default_factory=dict)
    writes: Mapping[str, str | None] = field(default_factory=dict)
    # A refused service call: "Type:translation_key" (P9, plan 4.4).
    write_errors: Mapping[str, str] = field(default_factory=dict)
    # The controls a service call was planned on: the one of the start and
    # the one of the end (P9: each got its call, RV-OA-7 K-R2-7).
    write_targets: tuple[str, ...] = ()
    reloaded: Register | None = None
    restarted: Register | None = None
    # The register of the live entry right before the reload, its answered
    # local readings shown (ModeHarness.shown; None: no reload ran).
    live: Register | None = None
    # Paths the local access read first after the reload began: the slow
    # local reads going on while reload and restart settle (the live entry
    # would have read them at the same time).
    read_later: frozenset[str] = frozenset()
    # The test time the local scan went on before the reload (register_only
    # of ModeHarness.change; 0: not run).
    scan_waited: float = 0.0
    # The step the hour of the change ran in (REGISTER_WINDOW_STEP for
    # register_only, else WINDOW_STEP; 0: no hour ran).
    window_step: float = 0.0
    # Whether each timer fired at its own test time (bridge.ordered). With
    # the old bridge the local access reads a path of its slow reads every
    # 20 to 30 min, and a reading only it gives is shown for the 5 min its
    # value is valid (0f no. 26), so at the end of a change it may be
    # unavailable (T09: the room temperature of a room device; ordered it is
    # shown throughout, measured ON-3).
    local_on_time: bool = True
    # INV-36: the requests of the Open Web API asked for without a purpose
    # since the start of the harness (ModeHarness.unclassified; P6).
    unclassified: int = 0
    # Paths the local access read first while the change ran (from its first
    # step to the end of its last window): its slow scan (P1).
    scanned: frozenset[str] = frozenset()
    # Every path the local access read while the change ran: what the local
    # access of the end mode feeds (may_lose_source).
    read_locally: frozenset[str] = frozenset()
    # Per half of P10: the seconds the entry waited for the objects of its
    # entities once the servers of the mode had answered (LO-3: at most the
    # first update pass, one step).
    held: Mapping[str, float] = field(default_factory=dict)
    # Per half of P10: the seconds the entry waited, once the servers had
    # answered, until no entity that was real before was a stand-in without
    # a source (its readings back, RV-OA-11a W-1; at most RESTART_LIMIT).
    back: Mapping[str, float] = field(default_factory=dict)
    # Token refreshes of the app cloud in the window (None: not measured,
    # the loopback of the app cloud has no sign-in), and whether its account
    # still serves other plants (P6).
    app_refreshes: int | None = None
    app_has_other_bindings: bool = False
    # The mode before the change.
    start: str = ""
    between: tuple[TransitionEvidence, ...] = ()
    # Entities with a value that went unavailable while the change ran
    # (INV-28, OA-T-29).
    unavailable: frozenset[str] = frozenset()
    # ON-2 (0f no. 26): the paths the clouds of the entry offered at this
    # register (their resources and values), and the paths the local access
    # read first while the change ran up to it (also for a state between two
    # steps): a reading only the local access has is no path of the cloud.
    cloud_paths: frozenset[str] = frozenset()
    gap_reads: frozenset[str] = frozenset()
    # RV-ON-3 K2: the paths the Open Web API of the test plant offers (the
    # documents of its gateway), in every mode: the rows of the app are the
    # new rows of paths outside it (NamedKind.outside_open_web_api).
    open_web_api_paths: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Named:
    """The named exceptions of one row of the table (plan 8.5): entities a
    change may add or remove (unique-ID patterns), warnings it may log,
    controls that may lose their source (no_source, 3.16)."""

    entities: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    no_source: tuple[str, ...] = ()
    # A change that adds an access may add entities (AK-01: the register
    # after it contains the one before).
    grows: bool = False
    # H-1 (RV-ON-2 rounds 3 and 5, 0f no. 31): the entities that lose their
    # value in the change, each with its reason (a path the Open Web API of
    # the test plant refuses or offers no document for, a value derived from
    # such a path or lacking such an input); in the end mode (``lost_in``)
    # exactly these are unavailable, in a state between they may be. Each
    # by its name in the lists (``list_names``), not by its entity ID.
    lost: tuple[tuple[str, str], ...] = ()
    lost_in: str = ""
    # OA-ON P12 (0f no. 28): the kinds of entities the change adds because
    # the other cloud delivers other paths (NAMED_KINDS; only new rows, a
    # gone row stays a finding).
    added: tuple[NamedKind, ...] = ()

    def entity(self, key: tuple[str, str]) -> bool:
        return any(re.fullmatch(pattern, key[1]) for pattern in self.entities)

    def adds(self, key: tuple[str, str], e: TransitionEvidence) -> bool:
        return any(kind.holds(key, e) for kind in self.added)


@dataclass(frozen=True, slots=True)
class NamedKind:
    """A kind of wanted new entities (P12): a unique-ID pattern with its
    reason. RV-ON-3 K2: a kind of what the Open Web API of the test plant
    lacks names the list of such values in "lists" of the table
    (``lacks``, the reasons of LOST_REASONS; its names, ``lacking``, as a
    row of the table reads them): it holds only for a row on that list or
    of a path outside the offer of the Open Web API (outside_open_web_api)."""

    pattern: str
    why: str
    lacks: str = ""
    lacking: frozenset[str] = frozenset()

    def holds(self, key: tuple[str, str], e: TransitionEvidence) -> bool:
        return re.fullmatch(self.pattern, key[1]) is not None and (
            not self.lacks
            or list_name(key) in self.lacking
            or outside_open_web_api(e, key)
        )


def outside_open_web_api(e: TransitionEvidence, key: tuple[str, str]) -> bool:
    """Whether a row of the register after the change shows a path the Open
    Web API of the test plant does not offer or is calculated from one: its
    own path or a reading it combines (Register.made_from) lies outside
    ``open_web_api_paths``. A row without any path is none (RV-ON-3 K2: a
    second entity of a path the Open Web API offers stays a finding)."""
    entity_id = e.after.entities.get(key, {}).get("entity_id")
    own = _row_path(e.after, key)
    paths = set(e.after.made_from.get(entity_id, ())) if entity_id else set()
    if own is not None:
        paths.add(own)
    return not paths <= e.open_web_api_paths


# OA-ON P12 (AENDERUNGEN 0f no. 28): the kinds of new entities after a change
# of the cloud that are wanted, each a unique-ID pattern with its reason (and
# for the rows of the app the offer of the Open Web API, RV-ON-3 K2); a row
# names them as "@KIND" in "named_added" (tests/models/transitions.json).
NAMED_KINDS: Final[Mapping[str, NamedKind]] = MappingProxyType(
    {
        "LOCAL_SINGLE_NEW": NamedKind(
            r"\d+:local_only:.+",
            "local single entities of paths the cloud of the end mode does not"
            " serve (BA-2, plan 7.1)",
        ),
        "BELOW_RANGE": NamedKind(
            r"\d+:primary_flow_below_range",
            "primary_flow_below_range, which only the Open Web API delivers"
            " (plan 8.10)",
        ),
        "RECORDINGS_NEW": NamedKind(
            r"\d+:recordings:.+",
            "the recordings sensors of the Open Web API once the local"
            " recordings go (BA-3; no duplicates of the local ones, ON-2)",
        ),
        "SOURCE_PAIRS": NamedKind(
            r"\d+:.+:source_(cloud|local)",
            "the source pairs of values a cloud and the local access both"
            " serve, made without the Open Web API (plan 3.9)",
        ),
        "APP_ROWS": NamedKind(
            r"(?!\d+:local_only:)(?!\d+:recordings:)(?!.+:source_(cloud|local)$).+",
            "the entities of the app the Open Web API lacks (holiday, defrost,"
            " controls, readings, its request counters; plan 7.1): rows of"
            " paths the Open Web API of the test plant does not offer or"
            " calculated from one, or on the list of the values it lacks"
            " (RV-ON-3 K2)",
            lacks="app_to_open_web_api",
        ),
        "LOCAL_COUNTERS": NamedKind(
            r"\d+:heatSources:(hs\d+:numberOfStarts:[a-z]+|numberOfStarts)",
            "the start counters of the local plant view once the cloud goes"
            " (the Open Web API refuses /heatSources/hs1/numberOfStarts, no"
            " cloud of the test plant gives those of the other heat sources;"
            " counters take no part in the gap fill of 0f no. 26, 3.9), the"
            " count of a heat source a row per part as a K40 sends it"
            " (emonValue, ON-N5)",
        ),
    }
)
# H-1 (RV-ON-2 round 5, 0f no. 31): the reasons of a lost value, by the
# offer of the test cloud (the documents of default_gateway), not by what
# the product noted as refused.
LOST_REASONS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "refused": "on the positive list of the Open Web API, but the gateway"
        " of the test plant has no document of the path (404; 0f no. 31)",
        "outside": "outside the positive list of the Open Web API (0f no. 31)",
        "holiday": "/holidayMode/* is outside the positive list: a stand-in"
        " without a source (0f no. 31)",
        "derived_starts": "calculated from /heatSources/hs1/numberOfStarts,"
        " which the gateway of the test plant refuses (0f no. 32)",
        "derived_defrost": "calculated from inputs the Open Web API of the test"
        " plant withholds (0f no. 32)",
        "derived_pressure": "calculated from /heatSources/systemPressure and its"
        " range /heatSources/systemPressureRange, which the gateway of the test"
        " plant does not offer (0f no. 32)",
    }
)


_GATEWAY: Final = re.compile(r"^\d+:")


def list_name(key: tuple[str, str]) -> str:
    """The name of an entity in the lists of the table (H-1): its platform
    and unique ID without the gateway, so the path it shows. Not its entity
    ID: that follows the device, the heat pump under the app, the heat
    generator once the local access named it (ON-N1 B3: after L -> A the
    check looked for IDs the plant did not have)."""
    return f"{key[0]}:{_GATEWAY.sub('', key[1])}"


def list_names(register: Register) -> dict[str, str]:
    """The entities of a register by their names in the lists (list_name)."""
    return {row["entity_id"]: list_name(key) for key, row in register.entities.items()}


def handed_over(before: Register, after: Register) -> dict[Any, Any]:
    """Local single entities handed over to another entity of their path
    (plan 8C-c: entity ID, name and history go along; the registry row
    gets the unique ID of the successor): the key before -> the key after,
    same platform and entity ID (RV-OA-11a round 2: P1 counted the old
    unique ID as gone)."""
    new = {
        (key[0], row["entity_id"]): key
        for key, row in after.entities.items()
        if key not in before.entities
    }
    return {
        key: successor
        for key, row in before.entities.items()
        if ":local_only:" in key[1]
        and key not in after.entities
        and (successor := new.get((key[0], row["entity_id"]))) is not None
    }


def p1(e: TransitionEvidence, named: Named) -> list[str]:
    """The same unique IDs (a local single entity handed over with its
    entity ID, 8C-c, keeps its row); every enabled entity a real object."""
    moved = handed_over(e.before, e.after)
    before = {
        key for key in e.before.entities if not named.entity(key) and key not in moved
    }
    after = {
        key
        for key in e.after.entities
        if not named.entity(key) and key not in moved.values()
    }
    found = [
        f"gone: {key}"
        for key in sorted(before - after)
        if not _gone_with_access(e, key, e.after)
    ]
    if not named.grows:
        # A local single entity of a path the local access read first while
        # the change ran is a row of its slow scan, as the live entry makes
        # it without the change (``scanned``; T05: the candidate scan goes
        # on after the start of the harness, OA-11a-S09).
        # ON-2 (0f no. 26): so is the cloud entity of a reading only the
        # local access has (``local_gap``), made once it read the path.
        # ON-N4: and a row calculated from a path the local access read first
        # in the step (made_from_reads, derived_late; the chaos model gives
        # those paths as ``gap_reads``): a new start reads in order and the
        # live entry then reads paths it had not read in its slow reads.
        found += [
            f"new: {key}"
            for key in sorted(after - before)
            if _local_path(key[1]) not in e.scanned
            and not local_gap(e, e.after, key, e.gap_reads)
            and not made_from_reads(e.after, key, e.scanned | e.gap_reads)
            and not derived_late(key, e.scanned | e.gap_reads)
            and not named.adds(key, e)
        ]
    found += [f"no object: {entity_id}" for entity_id in _placeholders(e.after)]
    lost = dict(named.lost)
    on_list = {
        entity_id
        for register in (e.before, e.after)
        for entity_id, name in list_names(register).items()
        if name in lost
    }
    found += [
        f"lost its value: {entity_id}"
        for entity_id in lost_values(e)
        if entity_id not in on_list
    ]
    found += [
        f"unavailable: {entity_id}"
        for entity_id in unavailable_values(e)
        if entity_id not in on_list
    ]
    if e.mode == named.lost_in:
        # Both ways (RV-ON-2 round 5 (d)): a value of the list still shown
        # in the end mode is frozen, not lost. An entity of the list the end
        # mode lacks is no value shown but a finding of its own (ON-N1 B3).
        ids = {name: entity_id for entity_id, name in list_names(e.after).items()}
        for name, reason in sorted(lost.items()):
            entity_id = ids.get(name)
            state = e.after.states.get(entity_id) if entity_id else None
            if entity_id is None:
                found.append(f"missing: {name} ({reason})")
            elif state is not None and state["state"] != STATE_UNAVAILABLE:
                found.append(f"still shown: {entity_id} ({reason})")
    return found


# The app's own controls: no other access has them, so they lose their source
# when the app leaves (plan 3.16; RV-OA-T1d W-4).
APP_OWN_CONTROLS: Final = (
    r"number\.heating_heating_circuit_\d+_boost_duration",
    r"switch\.heating_heating_circuit_\d+_boost",
)
_CLOUDS: Final = frozenset({"A", "O"})
# The accesses that feed local single entities (BA-2; the app does not).
_FEEDS_LOCAL_ONLY: Final = frozenset({"L", "O"})


def may_lose_source(e: TransitionEvidence, entity_id: str) -> bool:
    """Whether an entity may turn from a real object with a value into a
    stand-in without a source in the change (RV-OA-T1d W-4): the app's own
    controls once the app leaves, every entity once the last cloud goes
    (the entities of a removed cloud: their clean-up is OA-11b) but a row the
    local access of the end mode feeds (a pair with the local source, or a
    local single entity whose path it read while the change ran: it stays
    with the local access; a path the local plant does not offer has no
    source left, and its stand-in is what 3.16 asks; RV-OA-T1d rounds 2 to
    4), and
    a local single entity once the local access goes (its clean-up or
    hand-over is OA-11b as well), and one the Open Web API fed once neither
    it nor a local access is left (only they deliver such a path; under the
    app it is an entry without a source, E16, OA-11b). Whether such an
    entity still showed a value at the change depends on when the local
    scheduler last read it: device1 was read again at 136 s instead of 77 s
    in 2 of 9 runs (OA-T1d-N1, measured). Why (derived from the code, not measured): a
    scheduler that finds its track busy waits BUSY_WAIT (0.25 s) or the
    budget's start wait on the test clock, and with the bridge that fires
    every timer at the end of its step (LoopBridge, ordered=False) that wait
    ends only with the next step, so the read comes a step later. On a
    running system it is 0.25 s."""
    if (
        _CLOUDS & set(e.start)
        and not _CLOUDS & set(e.mode)
        and not _fed_locally(e, entity_id)
    ):
        return True
    if "L" in e.start and "L" not in e.mode and _local_single(e, entity_id):
        return True
    if (
        "O" in e.start
        and not _FEEDS_LOCAL_ONLY & set(e.mode)
        and _local_single(e, entity_id)
    ):
        return True
    if "L" in e.start and "L" not in e.mode and _local_gap_value(e, entity_id):
        return True
    return (
        "A" in e.start
        and "A" not in e.mode
        and any(re.fullmatch(pattern, entity_id) for pattern in APP_OWN_CONTROLS)
    )


def _local_gap_value(e: TransitionEvidence, entity_id: str) -> bool:
    """ON-2 (0f no. 26): an entity that showed the local value of a path the
    clouds of the end mode do not offer (the cloud's view fed it from the
    local access alone); once the local access goes it has no source left,
    and its stand-in is what 3.16 asks."""
    path = e.before.paths.get(entity_id)
    return (
        e.before.sources.get(entity_id) == "local"
        and path is not None
        and path not in e.cloud_paths
    )


def _row_path(register: Register, key: tuple[str, str]) -> str | None:
    """The path of the entity of a row: its object's, else the path its
    unique ID names (not a local single entity or a recording; a part of a
    reading without an object, such as the pool starts, is a row of its
    group, _part_path)."""
    if (path := _object_path(register, key)) is not None:
        return path
    _gateway, sep, rest = key[1].partition(":")
    if not sep or rest.startswith(("local_only:", "recordings:")):
        return None
    return "/" + rest.replace(":", "/")


def _object_path(register: Register, key: tuple[str, str]) -> str | None:
    """The path of the object of a row's entity (None: no object)."""
    entity_id = register.entities.get(key, {}).get("entity_id")
    return (register.paths.get(entity_id) or None) if entity_id is not None else None


def _recorded_path(unique_id: str) -> str | None:
    """The recording a recordings sensor shows (its unique ID names the
    recorded path and the span; None: another entity)."""
    _gateway, part, rest = unique_id.partition(":recordings:")
    return "/recordings/" + rest.rpartition(":")[0].replace(":", "/") if part else None


def local_gap(
    e: TransitionEvidence,
    register: Register,
    key: tuple[str, str],
    reads: frozenset[str],
) -> bool:
    """ON-2 (0f no. 26): the row is the cloud entity of a reading only the
    local access has (a paired reading, ``fills_gap``, that the clouds do
    not offer; with the local access alone, L, every reading of the local
    plant view, a counter too) or a recordings sensor of a recording only the
    local access has (ON-N5: the local test plant answers valid series and
    counters of parts), and its path is one of ``reads``: a row of the slow
    local reads, like a local single entity of such a path. ON-N4: a part of
    a reading without an object is a row of the path its unique ID names as
    its group (_part_path)."""
    recorded = _recorded_path(key[1])
    paths = (
        (recorded,)
        if recorded
        else (_row_path(register, key), _part_path(register, key))
    )
    return any(
        path is not None
        and path in reads
        and path not in e.cloud_paths
        and (
            recorded is not None or CLOUD_OF.get(e.mode, "") is None or fills_gap(path)
        )
        for path in paths
    )


def _part_path(register: Register, key: tuple[str, str]) -> str | None:
    """The path a part of a reading without an object names as its group
    (a disabled entity has none): its unique ID is the key of the path and
    the key of the part (entity_keys.semantic_key: a part of a start counter
    such as the pool starts, an energy part such as the environmental
    energy, a calculated value such as the boiler efficiency,
    managed_open_web_api.CALCULATED_FROM). A row with an object is a row of
    its object's path alone (_row_path). None for a local single entity or
    a recording."""
    if _object_path(register, key) is not None:
        return None
    _gateway, sep, rest = key[1].partition(":")
    group, part, _name = rest.rpartition(":")
    if not sep or not part or rest.startswith(("local_only:", "recordings:")):
        return None
    return "/" + group.replace(":", "/")


def _fed_locally(e: TransitionEvidence, entity_id: str) -> bool:
    """Whether the row of an entity before the change is one the local
    access of the end mode feeds: a pair with the local source once the end
    mode has a local access (a pair exists only for a value both sides give,
    and its local source is the local access; its key names a logical value,
    no local path, RV-OA-T1d round 4), or a local single entity whose path
    the local access read while the change ran."""
    for key, row in e.before.entities.items():
        if row["entity_id"] != entity_id:
            continue
        unique_id = str(key[1])
        if unique_id.endswith(":source_local") and "L" in e.mode:
            return True
        path = _local_path(unique_id)
        if path is not None and path in e.read_locally:
            return True
    return False


def _local_single(e: TransitionEvidence, entity_id: str) -> bool:
    """Whether the row of an entity before the change is a local single
    entity (its key names local_only)."""
    return any(
        ":local_only:" in str(key[1])
        for key, row in e.before.entities.items()
        if row["entity_id"] == entity_id
    )


def _shown_before(e: TransitionEvidence) -> set[str]:
    """The entities that showed a value before the change (a real object,
    not a stand-in without a source)."""
    return {
        entity_id
        for entity_id, state in e.before.states.items()
        if not state["restored"]
        and not state.get("sourceless")
        and state["state"] not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
    }


def unavailable_values(e: TransitionEvidence) -> list[str]:
    """H-1 (RV-ON-2 rounds 3 and 5): the entities that showed a value before
    the change and are unavailable with their object after it (no stand-in:
    those are lost_values; no placeholder: those have no object), but those
    that may lose their source (may_lose_source). A value the end mode no
    longer serves is lost this way since OA-LL-N12 (P10, 0f no. 31); which
    ones may go is the list of the row (``Named.lost``). Only after a change
    of the accesses (an outage or a reload keeps the mode: its unavailable
    values are no loss of the change) and not for controls (P5 checks them,
    with the list as well). Only once the hour of the change ran
    (``window_step``): within minutes a value waits for the first reads of
    the new source (a step of the chaos model checks after 7 min). With the
    old bridge (``local_on_time``) a reading only the local access gives at
    the end is not judged: it is shown only while its local value is valid
    (OA-ON-3-S01 checks it with every timer on time)."""
    if not e.window_step or not e.start or e.start == e.mode:
        return []  # no hour, or no change of the accesses (an outage, a reload)
    return sorted(
        entity_id
        for entity_id in _shown_before(e)
        if entity_id.split(".")[0] not in CONTROL_PLATFORMS  # P5 checks those
        and (state := e.after.states.get(entity_id)) is not None
        and not state["restored"]
        and not state.get("sourceless")
        and state["state"] == STATE_UNAVAILABLE
        and not may_lose_source(e, entity_id)
        and (e.local_on_time or not _only_local(e, entity_id))
    )


def _only_local(e: TransitionEvidence, entity_id: str) -> bool:
    """Whether the entity shows a reading only the local access gives at the
    end: a local access in the end mode, and its path (a local single
    entity's or its object's) no cloud of the end offers."""
    if "L" not in e.mode:
        return False
    for key, row in e.after.entities.items():
        if row.get("entity_id") == entity_id:
            path = _local_path(key[1]) or _row_path(e.after, key)
            return path is not None and path not in e.cloud_paths
    return False


def lost_values(e: TransitionEvidence) -> list[str]:
    """The entities that showed a value before the change and are stand-ins
    without a source after it (plan 3.16), but those that may lose their
    source (may_lose_source): P1 counted only placeholders, so a value that
    turned into such a stand-in went unseen (RV-OA-T1d W-4)."""
    shown = {
        entity_id
        for entity_id, state in e.before.states.items()
        if not state["restored"]
        and not state.get("sourceless")
        and state["state"] not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
    }
    return sorted(
        entity_id
        for entity_id in shown & sourceless(e.after)
        if not may_lose_source(e, entity_id)
    )


P2_FIELDS: Final = (
    "entity_id",
    "name",
    "area_id",
    "labels",
    "disabled_by",
    "hidden_by",
    "icon",
    "device",
)


def p2(e: TransitionEvidence, named: Named) -> list[str]:
    """entity_id, name, area, labels, flags, icon and device unchanged; no
    duplicates."""
    found = []
    for key, successor in _pairs(e):
        old, new = e.before.entities[key], e.after.entities[successor]
        found += [f"{key}: {name}" for name in P2_FIELDS if old[name] != new[name]]
    ids = [row["entity_id"] for row in e.after.entities.values()]
    found += [
        f"duplicate {entity_id}"
        for entity_id in sorted(set(ids))
        if ids.count(entity_id) > 1
    ]
    return found


def p3(e: TransitionEvidence, named: Named) -> list[str]:
    """Unit, state class and device class unchanged; no new statistic."""
    found: list[str] = []
    for key, successor in _pairs(e):
        entity_id = e.after.entities[successor]["entity_id"]
        old = e.before.states.get(e.before.entities[key]["entity_id"])
        new = e.after.states.get(entity_id)
        if old is None or new is None:
            continue
        for name in ("unit", "state_class", "device_class"):
            if old[name] is not None and new[name] != old[name]:
                found.append(f"{entity_id}: {name} {old[name]} -> {new[name]}")
            elif old[name] is None and new[name] is not None and name == "state_class":
                found.append(f"{entity_id}: new statistic ({new[name]})")
    found += [w for w in e.warnings if "unit" in w.lower() and "statistic" in w.lower()]
    return found


def _pairs(e: TransitionEvidence) -> list[tuple[Any, Any]]:
    """The rows of the register before and their rows after: the same key,
    or the successor of a handed-over local single entity (8C-c)."""
    same = [
        (key, key) for key in sorted(e.before.entities.keys() & e.after.entities.keys())
    ]
    return same + sorted(handed_over(e.before, e.after).items())


def p4(e: TransitionEvidence, named: Named) -> list[str]:
    """Counters never fall, never pass through 0."""
    found = []
    for entity_id, values in sorted(e.samples.items()):
        for old, new in pairwise(values):
            if new < old or (new == 0 and old > 0):
                found.append(f"{entity_id}: {old} -> {new}")
                break
    return found


# Plan 3.16, RV-OA-T1c K10: "@app" / "@open_web_api" in no_source name the
# controls of that cloud when the change ends it (the mode before has the
# cloud, the mode after does not); any other entry is a unique-ID pattern.
# Narrowed as RV-OA-7 K4 asks (OA-ON P11): a token exempts a control only if
# no source of the end mode has its path, neither a cloud of the end mode
# (``cloud_paths``, the offer of the test clouds) nor the local access
# (``read_locally``); a control whose path one of them still has is blocked,
# never unavailable (3.16), so it stays a finding.
NO_SOURCE_CLOUDS: Final = {"@app": "A", "@open_web_api": "O"}


def _control_path(e: TransitionEvidence, unique_id: str) -> str | None:
    """The path of a control: its object's, else the one its unique ID names."""
    for register in (e.after, e.before):
        for key, row in register.entities.items():
            if key[1] == unique_id and (path := register.paths.get(row["entity_id"])):
                return path
    _gateway, sep, rest = unique_id.partition(":")
    return "/" + rest.removesuffix(":control").replace(":", "/") if sep else None


def _without_source(e: TransitionEvidence, named: Named, unique_id: str) -> bool:
    for pattern in named.no_source:
        letter = NO_SOURCE_CLOUDS.get(pattern)
        if letter is not None:
            if letter in e.start and letter not in e.mode:
                path = _control_path(e, unique_id)
                if path not in e.cloud_paths and path not in e.read_locally:
                    return True
        elif re.fullmatch(pattern, unique_id):
            return True
    return False


def p5(e: TransitionEvidence, named: Named) -> list[str]:
    """A control with a value stays available unless it loses its source
    (named); a readable value is blocked, never unavailable (3.16)."""
    found = []
    lost = dict(named.lost)
    for key in sorted(e.before.entities.keys() & e.after.entities.keys()):
        if key[0] not in CONTROL_PLATFORMS or _without_source(e, named, key[1]):
            continue
        if list_name(key) in lost:
            continue  # lost with its reason (H-1, 0f no. 31): P1 checks it
        old = e.before.states.get(e.before.entities[key]["entity_id"])
        new = e.after.states.get(e.after.entities[key]["entity_id"])
        if old is None or new is None:
            continue
        if old["state"] != STATE_UNAVAILABLE and new["state"] == STATE_UNAVAILABLE:
            found.append(f"{e.after.entities[key]['entity_id']}: unavailable")
    return found


def p6(e: TransitionEvidence, named: Named) -> list[str]:
    """At most the cloud of the new mode is asked; the replaced one 0 times;
    a token refresh of the app only while its account serves other plants;
    no request of the Open Web API without a purpose (INV-36)."""
    expected = {CLOUD_OF[e.mode]} - {None} if e.mode in CLOUD_OF else set()
    found = [
        f"{name}: {e.window.of(name)} requests"
        for name in e.window.clouds
        if name not in expected
    ]
    if e.app_refreshes is None:
        if "A" in e.start and "A" not in e.mode:
            found.append("app token refresh: not measured")  # never silent
    elif e.app_refreshes and not e.app_has_other_bindings:
        found.append(f"app token refreshed {e.app_refreshes} times")
    if e.unclassified:  # INV-36: every request of the Open Web API names its purpose
        found.append(f"open_web_api: {e.unclassified} requests without a purpose")
    return found


def p7(e: TransitionEvidence, named: Named) -> list[str]:
    """No traceback, no warning but the named ones."""
    found = [f"traceback: {text}" for text in e.tracebacks]
    found += [
        f"warning: {text}"
        for text in e.warnings
        if not any(re.search(pattern, text) for pattern in named.warnings)
    ]
    return found


def p8(e: TransitionEvidence, named: Named) -> list[str]:
    """No key or token of the plant (credential_markers) in any channel
    (names only)."""
    found = []
    for name, text in e.channels.items():
        # Each channel folded once, not once per marker (MOD04-TEMPO: the
        # folding took about a tenth of MOD-04 in the profile).
        folded = text.casefold()
        if any(marker in folded for marker in FOLDED_MARKERS):
            found.append(f"marker in {name}")
    return sorted(found)


# The refusals of a service call P9 takes for a call that reached no server by
# design: the write limit of the Open Web API (ON-3: the chaos model writes the
# same control a fourth time within the hour). RV-ON-3 K1: only these keys of
# write_service; a write the server refused (write_refused) stays a finding.
WRITE_LIMIT_REFUSALS: Final = frozenset(
    {write_service.WRITE_LIMITED, write_service.WRITE_LIMITED_LATER}
)


def _write_limited(error: str | None) -> bool:
    """Whether a refused call ("Type:translation_key") is one of the write
    limit (WRITE_LIMIT_REFUSALS)."""
    return error is not None and error.partition(":")[2] in WRITE_LIMIT_REFUSALS


def p9(e: TransitionEvidence, named: Named) -> list[str]:
    """A service call on a control reaches the server of the new mode; with
    a cloud in the new mode at least one call is checked; a refused call
    names a translated message (plan 4.4)."""
    expected = CLOUD_OF.get(e.mode)
    # Only a call the write limit of the Open Web API refused reached no
    # server by design (WRITE_LIMIT_REFUSALS); any other refusal, one with a
    # translated message too, is a call that did not reach its server.
    found = [
        f"{entity_id}: reached {server}, expected {expected}"
        for entity_id, server in sorted(e.writes.items())
        if server != expected
        and not (server is None and _write_limited(e.write_errors.get(entity_id)))
    ]
    if expected is not None and not e.writes:
        found.append(f"no service call checked for {expected}")
    found += [
        f"{entity_id}: no service call made"
        for entity_id in e.write_targets
        if entity_id not in e.writes and entity_id not in e.write_errors
    ]
    found += [
        f"{entity_id}: refused without a translated message ({error})"
        for entity_id, error in sorted(e.write_errors.items())
        if error.endswith(":")
    ]
    return found


def p10(e: TransitionEvidence, named: Named) -> list[str]:
    """Reload and restart keep the register: every row of it with its fields
    and the devices, every switched-on entity a real object (the rule of P1).
    Rows a reload adds are P10a."""
    found = []
    for label, register in (("reload", e.reloaded), ("restart", e.restarted)):
        if register is None:
            found.append(f"{label}: not run")
            continue
        changed = sorted(
            str(key)
            for key, row in e.after.entities.items()
            if register.entities.get(key) != row
            and not _gone_with_access(e, key, register)
        )
        if changed:
            found.append(f"{label}: rows {changed[:3]} {_fields(register, e.after)}")
        if register.devices != e.after.devices:
            found.append(f"{label}: devices")
        # A stand-in of an entity that was real before is not there yet
        # (RV-OA-11a W-1; settle waited for it at most RESTART_LIMIT).
        reference = e.after if e.live is None else e.live
        if placeholders := _placeholders(register) + _stood_in(register, reference):
            found.append(f"{label}: no object {placeholders[:3]}")
    return found


def _gone_with_access(
    e: TransitionEvidence, key: tuple[str, str], register: Register
) -> bool:
    """Plan 3.16 (B-080, OA-11c): a request count of the app access is an
    entity of its access (a named exception of INV-01/02); once the access
    left the entry the start removes its unused row."""
    return (
        key not in register.entities
        and ":request_metrics:" in key[1]
        and "A" not in e.mode
    )


def local_scan(key: tuple[str, str], added: set[tuple[str, str]]) -> bool:
    """A row the slow local reads add: a local single entity, a sensor of
    the local plant with its per-source pair (``:source_local``/``_cloud``)
    or a row of SLOW_LOCAL_ROWS (the heat demand, a list of texts the
    stub answers typed since OA-T1d; the counts of starts)."""
    unique_id = key[1]
    return (
        ":local_only:" in unique_id
        or unique_id.endswith((":source_local", ":source_cloud", *SLOW_LOCAL_ROWS))
        or (key[0], f"{unique_id}:source_local") in added
    )


def derived_late(key: tuple[str, str], reads: frozenset[str]) -> bool:
    """The row is calculated from a path first read in ``reads`` as
    DERIVED_LOCAL_ROWS names it (the path itself or a pattern of paths)."""
    return any(
        key[1].endswith(end)
        and any(_names(path, read) for path in paths for read in reads)
        for end, paths in DERIVED_LOCAL_ROWS.items()
    )


def _names(path: str | re.Pattern[str], read: str) -> bool:
    return path == read if isinstance(path, str) else path.fullmatch(read) is not None


def made_from_reads(
    register: Register, key: tuple[str, str], reads: frozenset[str]
) -> bool:
    """ON-N4: the row is a calculated one (CALCULATED) of a reading the
    local access read first in ``reads`` (its entity names it,
    ``Register.made_from``): a row of the slow local reads like a local
    single entity of such a path. The live entry adds it once its slow reads
    reach that path; a reload or new start, which reads at the pace of the
    plant, adds it at once (the calculated spread, overshoot and boiler
    efficiency rows, MOD-04 with the chaos model settling ordered)."""
    entity_id = register.entities.get(key, {}).get("entity_id")
    return (
        CALCULATED in key[1]
        and entity_id is not None
        and not register.made_from.get(entity_id, frozenset()).isdisjoint(reads)
    )


def _local_path(unique_id: str) -> str | None:
    """The path of a local single entity (None: another entity)."""
    _gateway, part, rest = unique_id.partition(":local_only:")
    return "/" + rest.replace(":", "/") if part else None


def added_rows(e: TransitionEvidence, *, scan: bool = False) -> list[str]:
    """Rows a reload or restart adds to the register of the live entry right
    before the reload (``live``, else the one after the change), less the
    local single entities of paths first read after the reload began (the
    live entry reads them at the same time, ``read_later``) and the rows
    calculated from such paths (DERIVED_LOCAL_ROWS, made_from_reads); with a local
    access at the end, without those of the slow local reads unless
    ``scan``."""
    found = []
    for label, register in (("reload", e.reloaded), ("restart", e.restarted)):
        if register is None:
            continue
        live = e.after if e.live is None else e.live
        added = {
            key
            for key in register.entities.keys() - live.entities.keys()
            if _local_path(key[1]) not in e.read_later
            and not local_gap(e, register, key, e.read_later)
            and not derived_late(key, e.read_later)
            and not made_from_reads(register, key, e.read_later)
        }
        if "L" in e.mode and not scan:
            added = {key for key in added if not local_scan(key, added)}
        if added:
            rows = sorted(map(str, added))
            found.append(f"{label}: {len(added)} rows added {rows[:3]}")
    return found


def p10a(e: TransitionEvidence, named: Named) -> list[str]:
    """Reload and restart add no row: the register after the change already
    has every entity a new start creates (the other half of "the same
    register" of P10). With a local access at the end the live entry adds
    the rows of the slow local reads one by one (one about every seven
    minutes, still growing after four hours) while a new start reads all at
    once: those rows are left out here and checked by OA-T1c-S25."""
    return added_rows(e)


def _fields(register: Register, after: Register) -> list[str]:
    """The fields that differ in the rows of both registers (for the text)."""
    return sorted(
        {
            name
            for key in register.entities.keys() & after.entities.keys()
            for name, value in register.entities[key].items()
            if after.entities[key].get(name) != value
        }
        | ({"gone"} if after.entities.keys() - register.entities.keys() else set())
        | ({"added"} if register.entities.keys() - after.entities.keys() else set())
    )


def p11(e: TransitionEvidence, named: Named) -> list[str]:
    """Model, model ID, firmware, hardware and serial number unchanged (a
    field the new source lacks keeps its value)."""
    found = []
    for key, old in sorted(e.before.devices.items()):
        new = e.after.devices.get(key)
        if new is None:
            found.append(f"device gone: {key}")
            continue
        found += [
            f"{key}: {name}"
            for name in DEVICE_FACTS
            if old[name] is not None and new[name] != old[name]
        ]
    return found


MARKERS: Final = credential_markers()
FOLDED_MARKERS: Final = tuple(marker.casefold() for marker in MARKERS)
CHECKS: Final[Mapping[str, Callable[[TransitionEvidence, Named], list[str]]]] = {
    "P1": p1,
    "P2": p2,
    "P3": p3,
    "P4": p4,
    "P5": p5,
    "P6": p6,
    "P7": p7,
    "P8": p8,
    "P9": p9,
    "P10": p10,
    "P10a": p10a,
    "P11": p11,
}


def transition_failures(
    evidence: TransitionEvidence,
    named: Named = Named(),
    checks: Iterable[str] = CHECKS,
) -> dict[str, list[str]]:
    """The failed checks with what each found (empty: all passed); the
    state between two steps with those of P1-P8 among ``checks``. A change
    from an empty register checks nothing of P1-P3, P5 and P11: "register"
    then fails ("nothing to check", RV-OA-T1c W1)."""
    checks = tuple(checks)
    failed = {name: CHECKS[name](evidence, named) for name in checks}
    if not evidence.before.entities:
        failed["register"] = ["nothing to check: no entity before the change"]
    for index, step in enumerate(evidence.between):
        for name in CHECKS_BETWEEN:
            if name not in checks:
                continue
            if found := CHECKS[name](step, named):
                failed.setdefault(f"{name} (between, step {index + 1})", found)
    return {name: found for name, found in failed.items() if found}


def assert_transition(
    evidence: TransitionEvidence,
    named: Named = Named(),
    checks: Iterable[str] = CHECKS,
) -> None:
    """P1-P11 of plan 8.5 for a change; the state between two steps of a
    two-step way with P1-P8 (plan 8.6)."""
    failed = transition_failures(evidence, named, checks)
    assert not failed, "\n".join(
        f"{name}: {'; '.join(found[:5])}" for name, found in failed.items()
    )


# ------------------------------------------------------- transition table
@dataclass(frozen=True, slots=True)
class Transition:
    """One row of the transition table (plan 4.4, catalog OA-T-01...20)."""

    row: str
    catalog: str
    start: str
    end: str
    steps: tuple[str, ...]
    k30: bool
    priority: int
    named: Named

    @property
    def missing(self) -> tuple[str, ...]:
        """The packages whose steps this way still needs."""
        return tuple(
            dict.fromkeys(STEPS[step] for step in self.steps if STEPS[step] is not None)
        )


def _transition(
    item: Mapping[str, Any], lists: Mapping[str, Mapping[str, str]]
) -> Transition:
    return Transition(
        row=item["row"],
        catalog=item["catalog"],
        start=item["from"],
        end=item["to"],
        steps=tuple(item["steps"]),
        k30=item["k30"],
        priority=item["priority"],
        named=Named(
            entities=tuple(item.get("named_entities", ())),
            warnings=tuple(item.get("named_warnings", ())),
            no_source=tuple(item.get("no_source", ())),
            grows=any(step.startswith("add_") for step in item["steps"]),
            lost=_reasons(lists, item.get("lost")),
            lost_in=item["to"],
            added=tuple(
                _kind(NAMED_KINDS[token.removeprefix("@")], lists)
                for token in item.get("named_added", ())
            ),
        ),
    )


def _kind(kind: NamedKind, lists: Mapping[str, Mapping[str, str]]) -> NamedKind:
    """A named kind with the names of the list it names (``lacks``)."""
    return replace(kind, lacking=frozenset(lists[kind.lacks])) if kind.lacks else kind


def _reasons(
    lists: Mapping[str, Mapping[str, str]], name: str | None
) -> tuple[tuple[str, str], ...]:
    """A list of entities with the codes of their reasons (LOST_REASONS),
    by its name in "lists" of the table: name of the entity (list_names) ->
    reason."""
    if name is None:
        return ()
    return tuple(
        sorted(
            (entity_id, LOST_REASONS[code]) for entity_id, code in lists[name].items()
        )
    )


def transition_table(path: Path = TABLE) -> tuple[Transition, ...]:
    """The 20 changes between the five modes (tests/models/transitions.json)."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    lists = raw.get("lists", {})
    return tuple(_transition(item, lists) for item in raw["transitions"])


def transition_variants(path: Path = TABLE) -> tuple[Transition, ...]:
    """Further ways of a row (plan 4.4: T09 and T18 also by switching the
    access off, T09b and T18b)."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    lists = raw.get("lists", {})
    return tuple(_transition(item, lists) for item in raw.get("variants", ()))


def recordings_read(journal: Iterable[JournalEntry], day: date) -> list[JournalEntry]:
    """The reads of recordings the simulator answered on a day of the test
    date (Home Assistant's time zone): each read of a series with its sample
    rate. A long run counts a day's reads against the plan (task 11:
    reads_per_day of the access, the run at its hour and minute)."""
    return [
        entry
        for entry in journal
        if (entry.resource or entry.path).startswith("/recordings/")
        and any(name == "sampleRate" for name, _ in entry.query)
        and dt_util.as_local(dt_util.utc_from_timestamp(entry.wall)).date() == day
    ]


# ------------------------------------------------------ golden "requests"
def journal_requests(journal: Iterable[JournalEntry]) -> dict[str, Any]:
    """The requests of the simulator in the form of the golden column
    (tests/test_x40_golden.py _cloud_requests): reads per path, bulk queries
    with their paths, single reads, recordings, writes, platform lists."""
    reads: dict[str, int] = {}
    bulks: list[list[str]] = []
    single: dict[str, int] = {}
    recordings: dict[str, int] = {}
    writes = platform = 0
    for entry in journal:
        if entry.gateway_id is None:
            platform += 1
            continue
        if entry.method == "PUT":
            writes += 1
            continue
        if entry.paths:
            bulks.append(sorted(entry.paths))
            for path in entry.paths:
                reads[path] = reads.get(path, 0) + 1
            continue
        resource = entry.resource or entry.path
        if "/recordings" in resource:
            recordings[resource] = recordings.get(resource, 0) + 1
            continue
        single[resource] = single.get(resource, 0) + 1
        reads[resource] = reads.get(resource, 0) + 1
    return {
        "reads": dict(sorted(reads.items())),
        "read_count": sum(reads.values()),
        "bulk_count": len(bulks),
        "bulks": sorted(bulks),
        "single": dict(sorted(single.items())),
        "recordings": dict(sorted(recordings.items())),
        "writes": writes,
        "platform": platform,
    }


class GoldenRequests:
    """The golden column ``requests`` of the Open Web API per phase
    (plan 8.10): ``phase(name)`` closes the running phase."""

    def __init__(self, simulator: SimulatedOpenWebApi) -> None:
        self.simulator = simulator
        self.phases: dict[str, dict[str, Any]] = {}
        self._start = len(simulator.journal)

    def phase(self, name: str) -> dict[str, Any]:
        journal = self.simulator.journal[self._start :]
        self._start = len(self.simulator.journal)
        self.phases[name] = journal_requests(journal)
        return self.phases[name]

    def column(self) -> dict[str, Any]:
        return {"open_web_api": dict(self.phases)}


def surplus_requests(
    expected: Mapping[str, Any], actual: Mapping[str, Any]
) -> list[str]:
    """Every request more than the fixed column (OA-P-11: a failure);
    fewer requests are no failure of this rule."""
    found = []
    for phase, wanted in expected.get("open_web_api", {}).items():
        got = actual.get("open_web_api", {}).get(phase)
        if got is None:
            found.append(f"{phase}: phase missing")
            continue
        for path, count in got["reads"].items():
            if count > wanted["reads"].get(path, 0):
                fixed = wanted["reads"].get(path, 0)
                found.append(f"{phase} {path}: {count} reads, fixed {fixed}")
        for name in ("bulk_count", "writes", "platform"):
            if got[name] > wanted[name]:
                found.append(f"{phase} {name}: {got[name]}, fixed {wanted[name]}")
        for path, count in got["recordings"].items():
            if count > wanted["recordings"].get(path, 0):
                found.append(f"{phase} {path}: {count} recordings")
    return found
