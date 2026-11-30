"""Stateful chaos runs over an iCom system: without a cloud, and with both.

A Hypothesis state machine drives the iCom system of the golden master,
read from its gateway (simulated: real HTTP and encryption, real time) by a
real local-only entry, through random sequences of failures of the gateway
(error statuses, no answer, answers that cannot be decrypted, slow answers,
refused writes, writes it keeps or never answers, a refused ID path), changes
through Home Assistant's actions, two changes at once, time passing, reloads
and restarts. After every step it checks:

- the gateway never gets two requests at once;
- a change sends at most one write request per path (two at once: two);
- nothing logs an error or a traceback, and no action raises anything but
  Home Assistant's own errors;
- once the gateway answers again and its regular reads came, every entity
  that was available after the start is available again and the note about
  a refused address is gone (unless answers that could not be decrypted
  stopped the access: it then waits for the passwords and says so);
- an unloaded entry leaves no task, timer or listener behind and no note.

A second machine drives an iCom system with a cloud and a local access
(X64): the real write transaction of the coordinator with its two ways, the
cloud a contract gateway that counts every request, the local way the
running local access on the simulated gateway. Random failures on each way
(refusals, no answer, rate limits, sign-in, writes kept or never answered,
read-backs that fail after an accepted write, a paused access), the choice of
"local values" and changes in between. After every change it checks:

- each way got at most one write request, both ways together at most one
  that may have arrived: a second one only after the first way refused the
  change clearly or never sent it;
- a change whose outcome on its first way is open (no answer, a server
  error, a read-back that failed or did not confirm) never reaches the other
  way;
- nothing logs an error or a traceback.

The profile "chaos" runs long sequences; ``BBH_CHAOS_EXAMPLES`` limits how
many.
"""

from __future__ import annotations

import asyncio
import os
from collections import Counter
from contextlib import ExitStack, suppress
from typing import Any

import pytest
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from hypothesis import HealthCheck, Phase, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.icom_client import IcomClient, IcomError
from custom_components.bosch_buderus_heating.icom_crypto import derive_key
from custom_components.bosch_buderus_heating.icom_plan import UUID_PATH
from custom_components.bosch_buderus_heating.icom_write import (
    FAILOVER_CONNECT,
    FAILOVER_RATE_LIMITED,
    FAILOVER_REFUSED,
    FAILOVER_SIGN_IN,
)
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from custom_components.bosch_buderus_heating.pointt import PointTError
from tests import test_icom_write_failover as failover
from tests.helpers.chaos_coordinator import (
    WRITABLE,
    Leftovers,
    LogWatch,
    LoopBridge,
    available_entities,
    call_action,
    draw_action,
    run_machine,
)
from tests.helpers.icom_gateway import SimulatedIcomGateway
from tests.helpers.write_contract import MISSING, TIMEOUT, write_error
from tests.test_icom_local_plant import ROOM, cycle, entry_for, registered, view_of
from tests.test_icom_local_write import LEVEL, local_values, set_local_values
from tests.test_icom_source import (
    GATEWAY_PASSWORD,
    PRIVATE_PASSWORD,
    fast,
    gateway,
)

__all__ = ("fast", "gateway")
pytestmark = [
    pytest.mark.chaos,
    pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled", "fast"),
]

CHAOS = os.environ.get("BBH_HYPOTHESIS_PROFILE") == "chaos"
NOTE = "icom_address_refused"
# Seconds a recovery may take: the pauses of the access (fast scale) end,
# the identity is checked again and every group is read.
RECOVERY_SECONDS = 20.0
ECO_CONTROL = "000123:heatingCircuits:hc1:temperatureLevels:eco:control"
STATUSES = (400, 403, 404, 408, 429, 500, 502, 503, 504)


class IcomSystem(RuleBasedStateMachine):
    """One iCom system without a cloud, on the simulated gateway."""

    hass: Any = None
    gateway: Any = None
    # The run before the run, which loads the components (no checks).
    warming_up = False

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
        # X104 (20-02): a failure of the gateway happened in this run. Until
        # then every start and reload must be ready on its own; afterwards a
        # pause of the access may still last (minutes in an installation).
        self.disturbed = False
        try:
            self.bridge.run(self._start)
            self.baseline = self._available()
            assert self.baseline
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
        gateway.noise_next = 0
        gateway.path_status.clear()
        gateway.write_status = None
        gateway.ignore_writes = False
        gateway.hang_writes = False
        gateway.fail_after = None
        gateway.max_concurrent = 0

    async def _release(self) -> None:
        """Requests that wait on the gateway end (on the loop of the test);
        otherwise each ends only at the timeout of the client."""
        self._heal()
        self.gateway._released.set()
        await asyncio.sleep(0)
        self.gateway._released.clear()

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

    async def _passwords_needed(self) -> bool:
        await self.hass.async_block_till_done()
        connections = self.entry.runtime_data.connections
        return any(
            (state := connections.local_state(key)) is not None
            and state.condition is LocalCondition.AUTH_REQUIRED
            for key in connections.snapshot.bindings
        )

    def _back(self) -> bool:
        """Back after the gateway recovered: every entity available after the
        start is available again, and no note about a refused address."""
        return (
            self._ready() and self.baseline <= self._available() and not self._notes()
        )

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
        assert self.warming_up or not left, f"An unloaded entry left behind: {left}"
        assert not self._notes(), "An unloaded entry left its note"

    async def _remove(self) -> None:
        await self.hass.config_entries.async_remove(self.entry.entry_id)
        await self.hass.async_block_till_done()
        assert not self._notes(), "A removed entry left its note"

    def _notes(self) -> set[str]:
        return {
            key
            for domain, key in ir.async_get(self.hass).issues
            if domain == DOMAIN and key.startswith(NOTE)
        }

    def _available(self) -> set[str]:
        return available_entities(self.hass, self.entry.entry_id)

    def _writable(self) -> list[str]:
        return sorted(
            entity_id
            for entity_id in self._available()
            if entity_id.split(".", 1)[0] in WRITABLE
        )

    def _written_at_most(self, since: int, times: int, what: Any) -> None:
        counts = Counter(path for _, path, _ in self.gateway.writes[since:])
        more = {path: count for path, count in counts.items() if count > times}
        assert not more, f"{what}: sent more than {times} time(s): {more}"

    # ------------------------------------------------------------- rules
    @rule(
        kind=st.sampled_from(("status", "hang", "noise", "slow", "id_path", "broken")),
        status=st.sampled_from(STATUSES),
        count=st.integers(1, 4),
    )
    def gateway_fails(self, kind: str, status: int, count: int) -> None:
        self.disturbed = True
        gateway = self.gateway
        if kind == "status":
            gateway.status = status
            gateway.retry_after = "1" if status == 429 else None
        elif kind == "hang":
            gateway.hang_next = count
        elif kind == "noise":
            gateway.noise_next = count
        elif kind == "slow":
            gateway.delay = 0.1 * count
        elif kind == "id_path":
            gateway.path_status[UUID_PATH] = status
        else:
            gateway.fail_after = len(gateway.requests) + count

    @rule(
        kind=st.sampled_from(("status", "kept", "no_answer")),
        status=st.sampled_from((403, 404, 429, 500, 503)),
    )
    def writes_fail(self, kind: str, status: int) -> None:
        # A refused write may pause the access as well.
        self.disturbed = True
        if kind == "status":
            self.gateway.write_status = status
        elif kind == "kept":
            self.gateway.ignore_writes = True
        else:
            self.gateway.hang_writes = True
            self.gateway.ignore_writes = True

    @rule()
    def gateway_heals(self) -> None:
        self._heal()

    @precondition(lambda self: self.loaded)
    @rule(data=st.data())
    def change(self, data: st.DataObject) -> None:
        action = draw_action(self.hass, self._writable(), data)
        if action is None:
            return
        since = len(self.gateway.writes)

        async def run() -> None:
            await call_action(self.hass, action)
            await self.hass.async_block_till_done()

        self.bridge.run(run)
        self._written_at_most(since, 1, action)

    @precondition(lambda self: self.loaded)
    @rule(data=st.data())
    def two_changes_at_once(self, data: st.DataObject) -> None:
        first = draw_action(self.hass, self._writable(), data)
        second = draw_action(self.hass, self._writable(), data)
        if first is None or second is None:
            return
        since = len(self.gateway.writes)

        async def run() -> None:
            await asyncio.gather(
                call_action(self.hass, first), call_action(self.hass, second)
            )
            await self.hass.async_block_till_done()

        self.bridge.run(run)
        self._written_at_most(since, 2, (first, second))

    @precondition(lambda self: self.loaded)
    @rule(seconds=st.sampled_from((0.1, 0.5, 1.5)))
    def time_passes(self, seconds: float) -> None:
        async def run() -> None:
            await asyncio.sleep(seconds)
            await self.hass.async_block_till_done()

        self.bridge.run(run)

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
    @rule(data=st.data(), wait=st.integers(0, 30))
    def reload_while_changing(self, data: st.DataObject, wait: int) -> None:
        action = draw_action(self.hass, self._writable(), data)
        if action is None:
            return
        since = len(self.gateway.writes)

        async def run() -> None:
            change = asyncio.ensure_future(call_action(self.hass, action))
            for _ in range(wait):
                await asyncio.sleep(0)
            self.loaded = False
            assert await self.hass.config_entries.async_reload(self.entry.entry_id)
            await change
            await self._ready_on_a_healthy_gateway()
            self.loaded = True

        self.bridge.run(run)
        self._written_at_most(since, 1, action)

    # -------------------------------------------------------- invariants
    @invariant()
    def one_request_at_a_time(self) -> None:
        assert self.gateway.max_concurrent <= 1

    @invariant()
    def nothing_logged_an_error(self) -> None:
        assert not self.watch.records, self.watch.lines()

    def teardown(self) -> None:
        try:
            if self.loaded:
                if self.bridge.run(self._passwords_needed):
                    # Answers that could not be decrypted stopped the access:
                    # it waits for the passwords (only the user can enter
                    # them), so nothing comes back; the system says why.
                    view = view_of(self.entry)
                    assert view.control_status()[0] == "auth_required"
                else:
                    self.bridge.run(self._release)
                    if not self.bridge.run(self._recovered):
                        missing = sorted(self.baseline - self._available())
                        raise AssertionError(
                            f"Not back after the gateway recovered: {missing}, "
                            f"notes {self._notes()}"
                        )
                self.bridge.run(self._stop)
        finally:
            try:
                self.bridge.run(self._remove)
            finally:
                self.stack.close()

    async def _recovered(self) -> bool:
        left = self.bridge.deadline(RECOVERY_SECONDS)
        while not self._back():
            if left() <= 0:
                return False
            # The regular reads come (every group due) once the pause after
            # failed cycles is over: minutes of real time in an installation,
            # not under test here.
            with suppress(Exception):
                view = view_of(self.entry)
                view._circuit_open_until = 0.0
                async with asyncio.timeout(left()):
                    await cycle(self.hass, view)
            await asyncio.sleep(0.2)
        return True


def _settings() -> settings:
    if CHAOS:
        # Every step runs in real time: 300 examples ran past the timeout of
        # an hour, 80 took about as long next to the other chaos tests.
        return settings(
            settings.default,
            max_examples=int(os.environ.get("BBH_CHAOS_EXAMPLES", "60")),
            stateful_step_count=40,
            suppress_health_check=(HealthCheck.too_slow,),
        )
    return settings(
        settings.default,
        max_examples=3,
        stateful_step_count=8,
        suppress_health_check=(HealthCheck.too_slow,),
    )


# --- the fixed cases: one gateway, one request at a time ---------------------

PATH = "/gateway/uuid"


def _client(hass, gateway, *, timeout: float = 0.5) -> IcomClient:
    return IcomClient(
        async_get_clientsession(hass),
        "127.0.0.1",
        derive_key(GATEWAY_PASSWORD, PRIVATE_PASSWORD),
        port=gateway.port,
        gap=0.0,
        timeout=timeout,
    )


async def _in_flight(gateway, count: int = 1) -> None:
    """Wait until the gateway handles ``count`` requests."""
    for _ in range(500):
        if gateway.concurrent >= count:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("No request reached the gateway")


async def test_two_accesses_of_one_gateway_send_one_request_at_a_time(
    hass, gateway
) -> None:
    """Two clients of the same gateway (the access of an entry being reloaded
    and the one of its new start, or a dialog checking the address): the
    second request waits until the first one ended."""
    first, second = _client(hass, gateway), _client(hass, gateway)
    gateway.hang_next = 1
    hanging = asyncio.ensure_future(first.get(PATH))
    await _in_flight(gateway)
    reply = await second.get(PATH)
    assert reply is not None
    with pytest.raises(IcomError):
        await hanging
    assert gateway.max_concurrent == 1


async def test_the_gap_after_a_request_holds_for_every_access_of_the_gateway(
    hass, gateway
) -> None:
    waits: list[float] = []

    async def note(seconds: float) -> None:
        waits.append(seconds)

    first = IcomClient(
        async_get_clientsession(hass),
        "127.0.0.1",
        derive_key(GATEWAY_PASSWORD, PRIVATE_PASSWORD),
        port=gateway.port,
        gap=30.0,
    )
    second = IcomClient(
        async_get_clientsession(hass),
        "127.0.0.1",
        derive_key(GATEWAY_PASSWORD, PRIVATE_PASSWORD),
        port=gateway.port,
        sleep=note,
    )
    await first.get(PATH)
    await second.get(PATH)
    # The second access waited for the gap the first one left.
    assert len(waits) == 1 and 29.0 < waits[0] <= 30.0


async def test_the_accesses_of_two_gateways_do_not_wait_for_each_other(
    hass, gateway
) -> None:
    other = SimulatedIcomGateway(
        gateway_password=GATEWAY_PASSWORD, private_password=PRIVATE_PASSWORD
    )
    await other.start()
    try:
        gateway.hang_next = 1
        hanging = asyncio.ensure_future(_client(hass, gateway, timeout=2.0).get(PATH))
        await _in_flight(gateway)
        assert await _client(hass, other).get(PATH) is not None
        # Answered while the request to the first gateway still waits.
        assert not hanging.done()
        with pytest.raises(IcomError):
            await hanging
    finally:
        await other.stop()


@pytest.mark.usefixtures("quick_read_back")
async def test_a_reload_while_a_change_waits_for_the_gateway_sends_nothing_beside_it(
    hass, gateway
) -> None:
    """The change of the entry being reloaded still waits for its answer;
    the access of the new start sends only after it ended."""
    IcomSystem.hass, IcomSystem.gateway = hass, gateway
    # The first start of the test loads the components (no leftover check).
    IcomSystem.warming_up = True

    def scenario() -> None:
        machine = IcomSystem()
        try:
            entity_id = registered(hass, machine.entry)[ECO_CONTROL].entity_id

            async def run() -> None:
                gateway.hang_next = 1
                change = asyncio.ensure_future(
                    call_action(
                        hass,
                        (
                            "number",
                            "set_value",
                            {"entity_id": entity_id, "value": 18.5},
                        ),
                    )
                )
                await _in_flight(gateway)
                assert await hass.config_entries.async_reload(machine.entry.entry_id)
                await change
                # The change failed alone; the gateway is healthy again.
                assert await machine._until(machine._ready, 20)

            machine.bridge.run(run)
            machine.one_request_at_a_time()
        finally:
            machine.teardown()

    try:
        await run_machine(hass, scenario)
    finally:
        IcomSystem.hass = IcomSystem.gateway = None
        IcomSystem.warming_up = False


@pytest.fixture
def quick_read_back(monkeypatch):
    monkeypatch.setattr(coordinator_module, "ICOM_READ_BACK_DELAYS", (0.01,) * 4)


@pytest.mark.usefixtures("quick_read_back")
async def test_the_icom_system_stays_consistent_through_random_sequences(
    hass, gateway
) -> None:
    IcomSystem.hass, IcomSystem.gateway = hass, gateway
    # Once before the run: the components of Home Assistant the entry loads
    # stay loaded with their listeners, which no entry leaves behind.
    IcomSystem.warming_up = True
    await run_machine(hass, lambda: IcomSystem().teardown())
    IcomSystem.warming_up = False
    try:
        await run_machine(
            hass, lambda: run_state_machine_as_test(IcomSystem, settings=_settings())
        )
    finally:
        IcomSystem.hass = IcomSystem.gateway = None


# --- an iCom system with a cloud and a local access (X64) ---------------------

# A write the first way certainly refused or never sent: the other way may
# take the change (icom_write.failover_reason).
CLEAR_FAILOVERS = frozenset(
    {FAILOVER_REFUSED, FAILOVER_RATE_LIMITED, FAILOVER_SIGN_IN, FAILOVER_CONNECT}
)
# Cloud write failures whose outcome is open: only the read-back decides.
CLOUD_OPEN = (408, 499, 500, 503, TIMEOUT)
CLOUD_FAILURES = (400, 401, 403, 404, 409, 412, 429, *CLOUD_OPEN)
# Local write answers whose outcome is open.
LOCAL_OPEN = (408, 499, 500, 503)
LOCAL_FAILURES = (403, 404, 405, 412, 429, *LOCAL_OPEN)
READ_BACK_FAILURES = (404, 403, 429, 401, TIMEOUT)
VALUES = (58, 60, 62, 64)


class IcomCloudAndLocal(RuleBasedStateMachine):
    """One iCom system with both ways, on the simulated gateway."""

    hass: Any = None
    gateway: Any = None
    access: Any = None

    def __init__(self) -> None:
        super().__init__()
        self.bridge = LoopBridge(self.hass)
        self.stack = ExitStack()
        self.watch = LogWatch()
        self.stack.enter_context(self.watch.watching())
        self.coordinator: Any = None
        try:
            self.bridge.run(self._start)
        except BaseException:
            self.stack.close()
            raise
        # What the next change meets on each way (for the open outcomes).
        self.cloud_failures: list[Any] = []
        self.cloud_read_back_fails = False
        self.local_write: Any = None
        self.local_read_back_fails = False

    # ------------------------------------------------------------ helpers
    def _heal(self) -> None:
        gateway = self.gateway
        gateway.hang = False
        gateway.hang_next = 0
        gateway.status = None
        gateway.retry_after = None
        gateway.write_status = None
        gateway.ignore_writes = False
        gateway.hang_writes = False
        gateway.hang_after_write = False
        gateway.status_after_write = None

    async def _release(self) -> None:
        """Requests that wait on the gateway end (on the loop of the test)."""
        self._heal()
        self.gateway._released.set()
        await asyncio.sleep(0)
        self.gateway._released.clear()

    async def _start(self) -> None:
        await self._release()
        hass, access = self.hass, self.access
        await failover.until(
            hass, lambda: failover.source(access).write_ready() is not None, seconds=20
        )
        self.coordinator, self.cloud = await failover.routed(hass, access, self.gateway)
        # A refused sign-in would start the sign-in dialog of the entry.
        self.coordinator._request_reauthentication = lambda: None
        # Only this machine's coordinator; the shared list is for the tests.
        failover._MADE.remove(self.coordinator)

    async def _stop(self) -> None:
        coordinator = self.coordinator
        if coordinator is None:
            return
        await failover.until(
            self.hass, lambda: coordinator._local_controls_task is None, seconds=20
        )
        await coordinator.async_shutdown()

    # ------------------------------------------------------------- rules
    @rule(failure=st.sampled_from(CLOUD_FAILURES), applied=st.booleans())
    def cloud_write_fails(self, failure: Any, applied: bool) -> None:
        # Planned failures are used in order, one per cloud write request.
        self.cloud.fail_next_write(failure, applied=applied, retry_after="1")
        self.cloud_failures.append(failure)

    @rule(failure=st.sampled_from(READ_BACK_FAILURES))
    def cloud_read_back_fails(self, failure: Any) -> None:
        self.cloud.read_back(MISSING, error=write_error(failure, LEVEL))
        self.cloud_read_back_fails = True

    @rule(kind=st.sampled_from((*LOCAL_FAILURES, "kept", "no_answer")))
    def local_write_fails(self, kind: Any) -> None:
        gateway = self.gateway
        gateway.write_status = None
        gateway.ignore_writes = gateway.hang_writes = False
        if kind == "kept":
            gateway.ignore_writes = True
        elif kind == "no_answer":
            gateway.hang_writes = True
        else:
            gateway.write_status = kind
        self.local_write = kind

    @rule(kind=st.sampled_from((404, 403, 429, 401, "paused")))
    def local_read_back_fails(self, kind: Any) -> None:
        self.gateway.hang_after_write = False
        self.gateway.status_after_write = None
        if kind == "paused":
            self.gateway.hang_after_write = True
        else:
            self.gateway.status_after_write = kind
        self.local_read_back_fails = True

    @rule()
    def gateway_hangs_briefly(self) -> None:
        self.gateway.hang_next = 2

    @rule(enabled=st.booleans())
    def local_values(self, enabled: bool) -> None:
        async def run() -> None:
            set_local_values(self.hass, self.access, enabled)
            await failover.until(
                self.hass, lambda: local_values(self.access) is enabled
            )

        self.bridge.run(run)

    @rule(seconds=st.sampled_from((0.1, 0.5, 1.5)))
    def time_passes(self, seconds: float) -> None:
        self.bridge.run(lambda: asyncio.sleep(seconds))

    @rule()
    def both_heal(self) -> None:
        self.bridge.run(self._release)
        self.cloud.read_back("shown")
        self.local_write = None
        self.cloud_read_back_fails = self.local_read_back_fails = False

    @rule(value=st.sampled_from(VALUES))
    def change(self, value: int) -> None:
        coordinator, cloud, gateway = self.coordinator, self.cloud, self.gateway
        local_before = len(failover.posts(gateway))
        cloud_before = cloud.write_count()
        recent_before = len(failover.stats(self.access)["recent"])

        async def run() -> None:
            # The coordinator reads the setting again (a failed change may
            # have left it unconfirmed).
            coordinator._next_update = {}
            await coordinator.async_refresh()
            with suppress(PointTError):
                await failover.write_level(coordinator, gateway, value)
            await self.hass.async_block_till_done()

        self.bridge.run(run)
        local = len(failover.posts(gateway)) - local_before
        remote = cloud.write_count() - cloud_before
        assert local <= 1 and remote <= 1, (local, remote)
        report = failover.stats(self.access)
        if len(report["recent"]) == recent_before or not (local or remote):
            return
        last = report["recent"][-1]
        if local and remote:
            # The second request only after the first way refused clearly.
            assert last["failover"] in CLEAR_FAILOVERS, last
        first_local = last["first"] == "local"
        first_sent = local if first_local else remote
        open_first = (
            (
                self.local_write in (*LOCAL_OPEN, "kept", "no_answer")
                or (self.local_write is None and self.local_read_back_fails)
            )
            if first_local
            else (
                (self.cloud_failures[0] if self.cloud_failures else None) in CLOUD_OPEN
                or (not self.cloud_failures and self.cloud_read_back_fails)
            )
        )
        if first_sent and open_first:
            # An open outcome is never sent on the other way.
            assert (remote if first_local else local) == 0, last
            assert last["kept"] is not None or last["result"] == "confirmed", last
        # A planned cloud failure is used by the cloud's write request.
        if remote and self.cloud_failures:
            self.cloud_failures.pop(0)

    # -------------------------------------------------------- invariants
    @invariant()
    def one_request_at_a_time(self) -> None:
        assert self.gateway.max_concurrent <= 1

    @invariant()
    def nothing_logged_an_error(self) -> None:
        assert not self.watch.records, "\n".join(self.watch.lines())

    def teardown(self) -> None:
        try:
            self.bridge.run(self._release)
            self.bridge.run(self._stop)
        finally:
            self.stack.close()


def _both_settings() -> settings:
    """Like the other machine; a long run reports its first failure without
    shrinking it (every step runs in real time)."""
    if CHAOS:
        return settings(
            _settings(),
            # Its 300 examples take about half an hour.
            max_examples=int(os.environ.get("BBH_CHAOS_EXAMPLES", "300")),
            phases=(Phase.explicit, Phase.reuse, Phase.generate),
        )
    return _settings()


@pytest.mark.usefixtures("quick_read_back")
async def test_an_icom_system_with_both_ways_never_sends_a_change_twice(
    hass, gateway
) -> None:
    from tests.test_icom_source import build, state, until

    p = build(hass, gateway)
    p.runtime.start()
    await until(
        hass,
        lambda: state(p) is not None and state(p).condition is LocalCondition.READY,
    )
    IcomCloudAndLocal.hass, IcomCloudAndLocal.gateway = hass, gateway
    IcomCloudAndLocal.access = p
    try:
        await run_machine(
            hass,
            lambda: run_state_machine_as_test(
                IcomCloudAndLocal, settings=_both_settings()
            ),
        )
    finally:
        IcomCloudAndLocal.hass = IcomCloudAndLocal.gateway = None
        IcomCloudAndLocal.access = None
        await p.runtime.close()
