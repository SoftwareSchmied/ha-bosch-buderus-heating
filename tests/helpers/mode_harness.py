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
transition table (tests/models/transitions.json, plan 4.4): today's
commands (add or remove an access, switch it off or on) run for real; a
step of a later package (the cloud change of OA-7) raises
``StepMissing`` with the package name. ``assert_transition`` checks
the evidence of a change with P1-P11 of plan 8.5 (a two-step way: the
state in between with P1-P8). ``GoldenRequests`` turns the journal of
the simulator into the ``requests`` column of a golden file per phase
(plan 8.10, OA-P-11): a request more than the fixed column is a failure.

Until package OA-5a the source of an Open Web API binding does not start
(managed_open_web_api.OpenWebApiConnection.source): in O and OL the
simulator counts 0 and the readings of the plant come from the local access
(OL) or from nowhere (O).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from dataclasses import dataclass, field, replace
from functools import partial
from itertools import pairwise
from pathlib import Path
from typing import Any, Final

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_STATE_CHANGED, STATE_UNAVAILABLE
from homeassistant.core import Event, HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import (
    local_setup,
    managed_local,
    managed_open_web_api,
    open_web_api_key_entry,
)
from custom_components.bosch_buderus_heating.access_commands import plan_remove
from custom_components.bosch_buderus_heating.configuration import (
    ConfigurationSnapshot,
    load_configuration,
)
from custom_components.bosch_buderus_heating.configuration_management import (
    ConfigurationManagement,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_probe import ProbePath
from custom_components.bosch_buderus_heating.local_transport import (
    LocalProbeExchange,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.save_rules import checked_save
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.fake_clock import LoopBridge, SteadyClock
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
from tests.helpers.upgrade_cases import load_registries, prepare_storage
from tests.models.configuration_model import KEY, add_other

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
_LOCAL_SERVICE: Final = managed_local.LocalPollingService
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
WINDOW_SECONDS: Final = 3600.0
WINDOW_STEP: Final = 600.0
# Secrets of the plant that may live in the config entry only (P8).
MARKERS: Final = (KEY, "synthetic-new-local-token", "synthetic-refresh")
TABLE: Final = Path(__file__).parents[1] / "models" / "transitions.json"
CONTROL_PLATFORMS: Final = frozenset(
    {"number", "select", "switch", "climate", "water_heater", "time", "date", "text"}
)
DEVICE_FACTS: Final = ("model", "model_id", "sw_version", "hw_version", "serial_number")
CHECKS_BETWEEN: Final = ("P1", "P2", "P3", "P4", "P5", "P6", "P7", "P8")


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


def _kind_ids(snapshot: ConfigurationSnapshot, kind: str) -> list[str]:
    return [key for key, item in snapshot.connections.items() if item.kind == kind]


def _save(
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
            snapshot, minor = _save(snapshot, change.data, change.options, minor)
    if "O" in mode:
        data, options = snapshot.to_data(), snapshot.to_options()
        add_other(data, options)
        snapshot, minor = _save(snapshot, data, options, minor)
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
        from tests.test_local_identity import cloud_system
        from tests.test_local_probe import response

        self.probes.append(context)
        system = {
            **cloud_system(),
            "id": ProbePath.SYSTEM.value,
            "timeStamp": "",
            "writeable": 0,
        }
        system["values"][0]["Ver"] = "1.0"
        return LocalProbeExchange(
            tuple(
                replace(
                    response(path, context=context, gatewayId=GATEWAY_ID),
                    body=json.dumps(system).encode(),
                )
                if path is ProbePath.SYSTEM
                else response(path, context=context)
                for path in ProbePath
            )
        )

    def client(self, clock: SteadyClock) -> type:
        from custom_components.bosch_buderus_heating.local_read import ReadMetrics
        from tests.test_local_polling import success

        server = self

        class Client:
            metrics = ReadMetrics()

            def __init__(self, context: Any, token: Any, pin: Any, **_kw: Any) -> None:
                self.context = context

            async def read(self, request: Any, **_options: Any) -> Any:
                server.reads.append(request)
                return success(
                    request, clock.monotonic(), context=self.context.identity
                )

            async def close(self) -> None:
                return None

        return Client


class ModeHarness:
    """One entry in one mode with the three servers (module docstring)."""

    def __init__(
        self,
        hass: HomeAssistant,
        mode: str,
        *,
        hass_storage: dict[str, Any] | None = None,
        clock: SteadyClock | None = None,
        tmp_path: Any = None,
    ) -> None:
        self.hass = hass
        self.hass_storage = {} if hass_storage is None else hass_storage
        self.mode = mode
        self.clock = clock or SteadyClock()
        self.bridge = LoopBridge(hass, self.clock)
        self.tmp_path = tmp_path
        self.local = LocalServer()
        self.app: RrcCloud | None = None
        self.simulator = SimulatedOpenWebApi(
            clock=self.clock,
            gateways=[default_gateway(gateway_id=GATEWAY_ID)],
            keys={KEY: "valid"},
        )
        self.entry: MockConfigEntry | None = None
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
        from tests.test_x40_golden import PLANTS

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
            stack.enter_context(
                _attribute(
                    managed_open_web_api,
                    "OpenWebApiClient",
                    partial(
                        managed_open_web_api.OpenWebApiClient,
                        base_url=self.simulator.base_url,
                    ),
                )
            )
            yield

    def _local_service(self, *args: Any, **kwargs: Any) -> Any:
        """The local polling service on the common clock; its schedule file
        in the temporary directory of the test."""
        service = _LOCAL_SERVICE(*args, **{**kwargs, "clock": self.clock.monotonic})
        if self.tmp_path is not None:
            service.store._path = self.tmp_path / service.store._path.name
        return service

    async def __aenter__(self) -> ModeHarness:
        await self.simulator.start()
        self._stack.enter_context(self._patches())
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
        return self

    async def __aexit__(self, *_exc: object) -> None:
        try:
            if self.entry is not None and self.entry.state is ConfigEntryState.LOADED:
                await self.hass.config_entries.async_unload(self.entry.entry_id)
                await self.hass.async_block_till_done()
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
        """The mode the stored entry is in now (letters of its accesses)."""
        kinds = {item.kind for item in self.management().current().connections.values()}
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
        """The key entry with the join of the plant (6.3, G2): the key is
        checked with the gateway list of the simulator (OA-4b), the plant's
        gateway must be offered; the access is stored as the planned setup
        stores it (configuration model) with the save of a new access."""
        with _attribute(
            open_web_api_key_entry, "OPEN_WEB_API_BASE_URL", self.simulator.base_url
        ):
            check = await open_web_api_key_entry.check_key(self.hass, KEY)
        if check.error is not None or GATEWAY_ID not in {
            entry.gateway_id for entry in check.offered
        }:
            raise AssertionError(f"key check: {check.error}, {check.offered}")
        data, options = before.to_data(), before.to_options()
        add_other(data, options)
        proposed = load_configuration(before.owner_id, data, options, minor_version=3)
        management.connect_cloud(before, proposed)

    async def quiesce(self) -> None:
        """Let the closing of replaced drivers end before the clock moves:
        their close tasks are not tracked by Home Assistant, and a step of
        the bridge would fire their time-outs (CLOSE_TIMEOUT) while a save
        still runs in the executor. Waits in steps of 10 ms, at most 1 s."""
        for _attempt in range(100):
            await self.hass.async_block_till_done()
            if not any(_closing(task) for task in asyncio.all_tasks()):
                return
            await asyncio.sleep(0.01)
        raise AssertionError("closing drivers did not end")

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

    async def _window(self) -> Counts:
        await self.advance(SETTLE_SECONDS, step=60)
        mark = self.counts()
        await self.advance(WINDOW_SECONDS, step=WINDOW_STEP)
        return self.counts() - mark

    async def change(
        self,
        steps: Iterable[str],
        *,
        caplog: Any = None,
        write: tuple[str, str, dict[str, Any]] | None = None,
        restart: bool = True,
    ) -> TransitionEvidence:
        """Run the steps of a change and gather its evidence for P1-P11:
        the register before, between two steps and after, the requests per
        server in an hour after it, the values of the counters, the log, the
        channels of P8, a service call (P9) and the register after a reload
        and a restart (P10)."""
        steps = tuple(steps)
        first = len(caplog.records) if caplog is not None else 0
        before = self.register()
        samples, stop = self._sampling(before)
        between: list[TransitionEvidence] = []
        try:
            for index, step in enumerate(steps):
                await self.run_step(step)
                window = await self._window()
                if index < len(steps) - 1:
                    between.append(
                        self._evidence(
                            before, self.register(), window, samples, caplog, first
                        )
                    )
        finally:
            stop()
        evidence = self._evidence(
            before, self.register(), window, samples, caplog, first
        )
        evidence.between = tuple(between)
        evidence.unavailable = frozenset(self._unavailable)
        if write is not None:
            evidence.writes = {write[0]: await self.write(*write)}
        if restart:
            evidence.reloaded, evidence.restarted = await self.reload_and_restart()
        return evidence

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
            samples={key: tuple(values) for key, values in samples.items()},
            warnings=tuple(
                record.getMessage()
                for record in records
                if record.levelno >= logging.WARNING
                and record.name.startswith("custom_components." + DOMAIN)
            ),
            tracebacks=tuple(
                record.getMessage() for record in records if record.exc_info
            ),
            channels=channels,
        )

    async def write(
        self, entity_id: str, service: str, data: dict[str, Any]
    ) -> str | None:
        """Call a service of an entity as an automation does; the server
        that got the write (None: none of them)."""
        app_before = len(self.app.writes) if self.app is not None else 0
        web_before = len(_puts(self.simulator.journal))
        domain, _, name = service.partition(".")
        try:
            await self.hass.services.async_call(
                domain, name, {"entity_id": entity_id, **data}, blocking=True
            )
        except Exception:
            return None
        await self.advance(60)
        if self.app is not None and len(self.app.writes) > app_before:
            return "app"
        if len(_puts(self.simulator.journal)) > web_before:
            return "open_web_api"
        return None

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

    async def reload_and_restart(self) -> tuple[Register, Register]:
        """The register after a reload of the entry and after a new start."""
        assert self.entry is not None
        await self.hass.config_entries.async_reload(self.entry.entry_id)
        await self.advance(SETTLE_SECONDS, step=60)
        reloaded = self.register()
        await self.hass.config_entries.async_unload(self.entry.entry_id)
        await self.hass.async_block_till_done()
        await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.advance(SETTLE_SECONDS, step=60)
        return reloaded, self.register()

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
    from unittest.mock import patch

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


# Every step of the transition table; None: runs today with the commands of
# this version, else the package that builds it.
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
    "cloud_change_to_open_web_api": "OA-7",
    "cloud_change_to_app": "OA-7",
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

    def entity_ids(self) -> dict[tuple[str, str], str]:
        return {key: row["entity_id"] for key, row in self.entities.items()}


def _identifiers(device: Any) -> tuple[tuple[str, ...], ...]:
    return tuple(sorted(tuple(item) for item in device.identifiers))


def capture(hass: HomeAssistant, entry_id: str) -> Register:
    """The register of one entry as P1-P3, P5 and P11 compare it."""
    entities = er.async_get(hass)
    devices = dr.async_get(hass)
    by_id = {
        device.id: _identifiers(device)
        for device in dr.async_entries_for_config_entry(devices, entry_id)
    }
    rows: dict[tuple[str, str], Mapping[str, Any]] = {}
    states: dict[str, Mapping[str, Any]] = {}
    for item in er.async_entries_for_config_entry(entities, entry_id):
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
            }
    facts = {
        _identifiers(device): {name: getattr(device, name) for name in DEVICE_FACTS}
        for device in dr.async_entries_for_config_entry(devices, entry_id)
    }
    return Register(rows, states, facts)


def _closing(task: asyncio.Task[Any]) -> bool:
    if task.done() or task is asyncio.current_task():
        return False
    coroutine = task.get_coro()
    name = getattr(coroutine, "__qualname__", "") or ""
    return "close" in task.get_name() or name.rsplit(".", 1)[-1] in (
        "_close",
        "close",
        "_close_driver",
    )


def _number(value: Any) -> float | None:
    try:
        return float(value)
    except TypeError, ValueError:
        return None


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
    tracebacks: tuple[str, ...] = ()
    channels: Mapping[str, str] = field(default_factory=dict)
    writes: Mapping[str, str | None] = field(default_factory=dict)
    reloaded: Register | None = None
    restarted: Register | None = None
    # Token refreshes of the app cloud in the window, and whether its
    # account still serves other plants (P6).
    app_refreshes: int = 0
    app_has_other_bindings: bool = False
    between: tuple[TransitionEvidence, ...] = ()
    # Entities with a value that went unavailable while the change ran
    # (INV-28, OA-T-29).
    unavailable: frozenset[str] = frozenset()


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

    def entity(self, key: tuple[str, str]) -> bool:
        return any(re.fullmatch(pattern, key[1]) for pattern in self.entities)


def _enabled(register: Register) -> dict[tuple[str, str], Mapping[str, Any]]:
    return {
        key: row for key, row in register.entities.items() if row["disabled_by"] is None
    }


def p1(e: TransitionEvidence, named: Named) -> list[str]:
    """The same unique IDs; every enabled entity a real object."""
    before = {key for key in e.before.entities if not named.entity(key)}
    after = {key for key in e.after.entities if not named.entity(key)}
    found = [f"gone: {key}" for key in sorted(before - after)]
    if not named.grows:
        found += [f"new: {key}" for key in sorted(after - before)]
    for row in _enabled(e.after).values():
        state = e.after.states.get(row["entity_id"])
        if state is None or state["restored"]:
            found.append(f"no object: {row['entity_id']}")
    return found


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
    for key in sorted(e.before.entities.keys() & e.after.entities.keys()):
        old, new = e.before.entities[key], e.after.entities[key]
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
    found = []
    for key in sorted(e.before.entities.keys() & e.after.entities.keys()):
        entity_id = e.after.entities[key]["entity_id"]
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


def p4(e: TransitionEvidence, named: Named) -> list[str]:
    """Counters never fall, never pass through 0."""
    found = []
    for entity_id, values in sorted(e.samples.items()):
        for old, new in pairwise(values):
            if new < old or (new == 0 and old > 0):
                found.append(f"{entity_id}: {old} -> {new}")
                break
    return found


def p5(e: TransitionEvidence, named: Named) -> list[str]:
    """A control with a value stays available unless it loses its source
    (named); a readable value is blocked, never unavailable (3.16)."""
    found = []
    for key in sorted(e.before.entities.keys() & e.after.entities.keys()):
        if key[0] not in CONTROL_PLATFORMS or any(
            re.fullmatch(pattern, key[1]) for pattern in named.no_source
        ):
            continue
        old = e.before.states.get(e.before.entities[key]["entity_id"])
        new = e.after.states.get(e.after.entities[key]["entity_id"])
        if old is None or new is None:
            continue
        if old["state"] != STATE_UNAVAILABLE and new["state"] == STATE_UNAVAILABLE:
            found.append(f"{e.after.entities[key]['entity_id']}: unavailable")
    return found


def p6(e: TransitionEvidence, named: Named) -> list[str]:
    """At most the cloud of the new mode is asked; the replaced one 0 times;
    a token refresh of the app only while its account serves other plants."""
    expected = {CLOUD_OF[e.mode]} - {None} if e.mode in CLOUD_OF else set()
    found = [
        f"{name}: {e.window.of(name)} requests"
        for name in e.window.clouds
        if name not in expected
    ]
    if e.app_refreshes and not e.app_has_other_bindings:
        found.append(f"app token refreshed {e.app_refreshes} times")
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
    """No key or token marker in any channel (names only)."""
    return sorted(
        f"marker in {name}"
        for name, text in e.channels.items()
        if any(marker.casefold() in text.casefold() for marker in MARKERS)
    )


def p9(e: TransitionEvidence, named: Named) -> list[str]:
    """A service call on a control reaches the server of the new mode."""
    expected = CLOUD_OF.get(e.mode)
    return [
        f"{entity_id}: reached {server}, expected {expected}"
        for entity_id, server in sorted(e.writes.items())
        if server != expected
    ]


def p10(e: TransitionEvidence, named: Named) -> list[str]:
    """Reload and restart give the same register."""
    found = []
    for label, register in (("reload", e.reloaded), ("restart", e.restarted)):
        if register is None:
            found.append(f"{label}: not run")
        elif register.entity_ids() != e.after.entity_ids():
            changed = set(register.entity_ids().items()) ^ set(
                e.after.entity_ids().items()
            )
            found.append(f"{label}: {sorted(changed)[:3]}")
    return found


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
    "P11": p11,
}


def transition_failures(
    evidence: TransitionEvidence,
    named: Named = Named(),
    checks: Iterable[str] = CHECKS,
) -> dict[str, list[str]]:
    """The failed checks with what each found (empty: all passed)."""
    failed = {name: CHECKS[name](evidence, named) for name in checks}
    for index, step in enumerate(evidence.between):
        for name in CHECKS_BETWEEN:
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


def transition_table(path: Path = TABLE) -> tuple[Transition, ...]:
    """The 20 changes between the five modes (tests/models/transitions.json)."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return tuple(
        Transition(
            row=item["row"],
            catalog=item["catalog"],
            start=item["from"],
            end=item["to"],
            steps=tuple(item["steps"]),
            k30=item["k30"],
            priority=item["priority"],
            named=Named(
                tuple(item.get("named_entities", ())),
                tuple(item.get("named_warnings", ())),
                tuple(item.get("no_source", ())),
                any(step.startswith("add_") for step in item["steps"]),
            ),
        )
        for item in raw["transitions"]
    )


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
