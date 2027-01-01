"""OA-2a: the request gate without HTTP (gcra.py, request_gate.py,
open_web_api/policy.py).

Answers are the header lines of the Open Web API in the measured form
(synthetic values); the daily rule of the server is the GCRA bucket of the
simulator (tests/helpers/open_web_api_server.Bucket). Time comes from the
injected SteadyClock; nothing waits for real. Every gate of these tests
must end with ``unclassified == 0`` (INV-36), except the one test that
counts the unclassified requests on purpose.
"""

from __future__ import annotations

import ast
import asyncio
import itertools
import json
import random
from collections.abc import Awaitable, Callable, Iterator, Mapping
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.bosch_buderus_heating import connection_status
from custom_components.bosch_buderus_heating.gcra import (
    BOOK_SLOTS,
    DAY_SECONDS,
    SLOT_SECONDS,
    SLOTS,
    GcraBucket,
    RequestBook,
)
from custom_components.bosch_buderus_heating.open_web_api.policy import (
    ADMISSION,
    open_web_api_policy,
    read_answer,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    GatewayRateLimited,
    PathNotOffered,
    RequestDeferred,
    RequestTimeout,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.request_gate import (
    ACCESS_PAUSE_SECONDS,
    HELD_BY_LEVEL,
    LEVELS,
    QUEUE_LIMIT,
    READ_WAIT_SECONDS,
    READING_WINDOW_SECONDS,
    RECONCILED,
    SNAPSHOT_VERSION,
    HeldBack,
    Level,
    Purpose,
    RequestGate,
    Subset,
    TicketMissing,
    current_purpose,
    request_purpose,
)
from tests.helpers.fake_clock import SteadyClock
from tests.helpers.open_web_api_server import BASIC_INFO, Bucket, default_gateway
from tests.helpers.open_web_api_spec import load_contract
from tests.test_open_web_api_architecture import PACKAGE, run_alone

CONTRACT = load_contract("k40-web")
GW = "100000001"
OTHER = "100000002"
ACCESS = "access-synthetic-1"
OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
SETPOINT = "/heatingCircuits/hc1/manualRoomSetpoint"
QUERY = "/gateway/query"
GATEWAYS = "/gateways"
MAIN = 900.0
WAKE = 60.0


def allowed(method: str, path: str) -> bool:
    """The positive list of the pinned k40-web specification."""
    return CONTRACT.match(path, method.lower()) is not None


POLICY = open_web_api_policy(allowed, [SETPOINT])
READABLE = [
    path
    for path, document in default_gateway().documents.items()
    if path != BASIC_INFO
    and not path.startswith("/recordings")
    and document.get("type") != "refEnum"
    and allowed("GET", path)
]
TEN = READABLE[:10]


def rate(
    a: int, *, q: int = 1000, w: int = 87, burst: int = 9, write: str = ""
) -> dict[str, str]:
    """The rate limit headers of a gateway answer (measured form)."""
    rules = f'"default";a={a};w={w}, "burst";a={burst};w=1'
    policies = f'"default";q={q};w=86400, "burst";q=10;w=1'
    if write:
        rules += ", " + write
        policies += ', "write";q=10;w=600'
    return {"ratelimit": rules, "ratelimit-policy": policies}


class Server:
    """The daily rule of one gateway as the simulator keeps it."""

    def __init__(self, clock: SteadyClock, quota: int = 1000) -> None:
        self.clock = clock
        self.bucket = Bucket("default", quota, 86400, clock.monotonic())
        self.refused = 0
        self.sent: list[float] = []

    def answer(self) -> dict[str, str]:
        now = self.clock.monotonic()
        self.sent.append(now)
        if self.bucket.can_take(now):
            self.bucket.take(now)
        else:
            self.refused += 1
        available, wait = self.bucket.state(now)
        return rate(available, q=self.bucket.quota, w=wait)


type Headers = Mapping[str, str] | Callable[[], Mapping[str, str]]


async def exchange(
    gate: RequestGate,
    *,
    scope: str = GW,
    purpose: Purpose = Purpose.POLL_CORE,
    path: str = OUTDOOR,
    method: str = "GET",
    status: int | None = 200,
    headers: Headers | None = None,
    error: BaseException | None = None,
    paths: tuple[str, ...] | list[str] = (),
    subset: Subset = Subset.ALL,
    reading: str | None = None,
) -> str:
    """One request through the gate with this answer: "admitted" or the
    reason it was held back (status None: no answer came)."""
    try:
        async with gate.admit(
            scope, path, method, purpose, paths=paths, subset=subset, reading=reading
        ):
            if status is not None:
                found = headers() if callable(headers) else headers
                gate.observe(scope, found or {}, status)
            if error is not None:
                raise error
    except HeldBack as err:
        return err.reason
    except Exception as err:
        return "admitted" if err is error else type(err).__name__
    return "admitted"


async def finished(clock: SteadyClock, work: Awaitable[str]) -> str:
    """The outcome of work that may have to wait in the queue: if it is still
    waiting after the loop went round, the clock passes the longest wait of a
    read (a request that never gets its turn is held back then, not hung)."""
    task = asyncio.ensure_future(work)
    for step in range(2):
        for _ in range(20):
            if task.done():
                return task.result()
            await asyncio.sleep(0)
        if step == 0:
            clock.advance(READ_WAIT_SECONDS + 1)
    task.cancel()
    return "stuck"


@pytest.fixture
def clock() -> SteadyClock:
    return SteadyClock()


@pytest.fixture
def gates() -> Iterator[Callable[..., RequestGate]]:
    """Gates with the policy of the Open Web API; none may count a request
    without a purpose (INV-36)."""
    made: list[RequestGate] = []

    def factory(clock: SteadyClock, **options: Any) -> RequestGate:
        gate = RequestGate(POLICY, clock=clock, **options)
        made.append(gate)
        return gate

    yield factory
    assert [gate.unclassified for gate in made] == [0] * len(made)


def known(gate: RequestGate, available: int, scope: str = GW) -> None:
    """Settle the state "unknown" with a full bucket (no deficit), then let
    the header show ``available`` (the level of a test). An answer without
    a ticket only aligns a scope the gate knows (level() makes it known)."""
    gate.level(scope)
    gate.observe(scope, rate(1000), 200)
    gate.observe(scope, rate(available), 200)


def scope_view(gate: RequestGate, number: int = 1) -> dict[str, Any]:
    scopes = gate.diagnostics()["scopes"]
    assert isinstance(scopes, list)
    found = [item for item in scopes if item["scope"] == number]
    assert found, scopes
    return dict(found[0])


def windows(times: list[float], span: float = 86400.0) -> int:
    """The most requests in any sliding window of ``span`` seconds."""
    best, start = 0, 0
    ordered = sorted(times)
    for end, moment in enumerate(ordered):
        while ordered[start] <= moment - span:
            start += 1
        best = max(best, end - start + 1)
    return best


# ------------------------------------------------------------ OA-U-07
async def test_oa_u07_mirror_bulk_refill_and_planning_from_a(gates, clock) -> None:
    """OA-U-07: a bulk query of ten paths is one own request and one token
    (M-04); the mirror refills steadily by one token per 86.4 s up to q; the
    level follows a of the header (foreign use, M-23)."""
    gate = gates(clock)
    assert await exchange(gate, path=QUERY, paths=TEN, headers=rate(999)) == "admitted"
    view = scope_view(gate)
    assert view["own_24h"] == {"poll_core": 1.0}
    assert view["available"] == 999.0
    assert await exchange(gate, path=QUERY, paths=TEN, headers=rate(998)) == "admitted"
    assert scope_view(gate)["own_24h"] == {"poll_core": 2.0}
    clock.advance(10)
    assert await exchange(gate, headers=rate(500)) == "admitted"
    assert scope_view(gate)["available"] == 500.0
    clock.advance(864)
    assert scope_view(gate)["available"] == pytest.approx(510.0, abs=0.1)
    clock.advance(2 * 86400)
    assert scope_view(gate)["available"] == 1000.0
    # Another program uses the gateway: the level follows a at once.
    assert await exchange(gate, headers=rate(200)) == "admitted"
    assert gate.level(GW) is Level.LOW
    # The earlier requests aged out: only the last one is own.
    assert scope_view(gate)["others_24h"] == 800 - 1


async def test_oa_u07_reads_end_at_three_quarters_writes_keep_the_reserve(
    gates, clock
) -> None:
    """OA-U-07 (M-59): with 0.75 q of own reads in 24 h the reads end; write
    and probe_user use the reserve up to 0.8 q, probe_recovery never."""
    gate = gates(clock)
    server = Server(clock)
    for _ in range(750):
        assert await exchange(gate, headers=server.answer) == "admitted"
        clock.advance(60)
    assert gate.level(GW) is Level.NORMAL
    assert await exchange(gate, headers=server.answer) == "read_cap"
    assert (
        await exchange(gate, purpose=Purpose.PROBE_RECOVERY, headers=server.answer)
        == "read_cap"
    )
    assert (
        await exchange(gate, purpose=Purpose.PROBE_USER, headers=server.answer)
        == "admitted"
    )
    assert (
        await exchange(
            gate,
            purpose=Purpose.WRITE,
            method="PUT",
            path=SETPOINT,
            status=204,
            headers=server.answer,
        )
        == "admitted"
    )
    for _ in range(48):
        await exchange(
            gate,
            purpose=Purpose.WRITE,
            method="PUT",
            path=SETPOINT,
            status=204,
            headers=server.answer,
        )
    assert scope_view(gate)["own_24h"]["write"] + 751 == 800
    assert (
        await exchange(gate, purpose=Purpose.WRITE, method="PUT", path=SETPOINT)
        == "total_cap"
    )
    assert server.refused == 0


async def test_oa_u07_a_day_of_reads_stays_below_the_target(gates, clock) -> None:
    """OA-U-07: one read per minute for 26 h (far more than the budget): the
    own requests of any 24 h stay at 0.75 q, the server never refuses, the
    reads go on as the oldest entries age out."""
    gate = gates(clock)
    server = Server(clock)
    outcomes: list[str] = []
    for _ in range(26 * 60):
        outcomes.append(await exchange(gate, headers=server.answer))
        clock.advance(60)
    assert windows(server.sent) == 750
    assert server.refused == 0
    assert outcomes.count("admitted") > 750
    assert set(outcomes) == {"admitted", "read_cap"}


async def test_oa_2a_s07_levels_with_hysteresis(gates, clock) -> None:
    """OA-2a-S07 (Plan 3.7): levels from a_est (normal >= 0.30 q, low
    0.15-0.30 q, critical 0.05-0.15 q, exhausted below); a worse level at
    once, a better one only 0.05 q above its threshold."""
    gate = gates(clock)
    gate.level(GW)

    def header(available: int) -> str:
        gate.observe(GW, rate(available), 200)
        return gate.level(GW).value

    def refill_to(target: float) -> str:
        now = float(scope_view(gate)["available"])
        clock.advance((target - now) * 86.4 + 10)
        return gate.level(GW).value

    seen = [
        header(290),
        refill_to(320),
        refill_to(350),
        header(140),
        refill_to(160),
        refill_to(200),
        header(40),
        refill_to(99),
        refill_to(100),
        header(30),
    ]
    assert seen == [
        "low",
        "low",
        "normal",
        "critical",
        "critical",
        "low",
        "exhausted",
        "exhausted",
        "critical",
        "exhausted",
    ]


# ------------------------------------------------------------ OA-U-17
async def test_oa_u17_wall_clock_jumps_and_restarts_change_nothing(
    gates, clock
) -> None:
    """OA-U-17 (M-24): a jump of the wall clock by +-1 h (summer time), the
    day change at midnight and a restart change neither the estimate, the
    book nor the pause; the mirror has no reset at midnight."""
    gate = gates(clock)
    server = Server(clock)
    for _ in range(300):
        await exchange(gate, headers=server.answer)
        clock.advance(30)
    gate.observe(GW, rate(400), 200)
    before = scope_view(gate)

    def same(view: dict[str, Any], seconds: float) -> None:
        assert view["own_24h"] == before["own_24h"]
        assert view["available"] == pytest.approx(
            before["available"] + seconds / 86.4, abs=0.2
        )
        assert view["level"] == before["level"]

    clock.jump(3600)
    same(scope_view(gate), 0)
    clock.jump(-7200)
    same(scope_view(gate), 0)
    # Across midnight (UTC and local time): only the steady refill counts.
    clock.set_wall(clock.now().replace(hour=23, minute=59, second=30))
    clock.advance(60)
    same(scope_view(gate), 60)
    # A pause of the gateway keeps its steady length through a jump.
    gate.observe(GW, {**rate(0), "Retry-After": "1200"}, 429)
    left = gate.paused_until(GW)
    assert left is not None
    clock.jump(-3600)
    paused = gate.paused_until(GW)
    assert paused is not None
    assert paused - clock.time() == pytest.approx(left - clock.time() - 3600, abs=1)
    # A restart: another steady clock, the same wall time.
    snapshot = json.loads(json.dumps(gate.snapshot()))
    later = SteadyClock(start=clock.now(), monotonic=5.0)
    again = gates(later, restored=snapshot)
    view = scope_view(again)
    assert view["mode"] == "unknown"
    assert view["own_24h"] == scope_view(gate)["own_24h"]
    assert view["available"] == pytest.approx(scope_view(gate)["available"], abs=0.2)
    restarted = again.paused_until(GW)
    assert restarted is not None
    assert restarted == pytest.approx(gate.paused_until(GW), abs=1)


# ------------------------------------------------------------ OA-U-27, AR-13
async def test_oa_u27_ar13_every_producer_sets_its_purpose(clock) -> None:
    """OA-U-27, AR-13 (INV-36): the gate takes the purpose a producer set;
    a request without one counts as unclassified (a runtime counter that
    must stay 0 in every suite) and passes only in level normal."""
    gate = RequestGate(POLICY, clock=clock)
    assert current_purpose() is Purpose.UNCLASSIFIED
    with request_purpose(Purpose.DISCOVERY):
        assert current_purpose() is Purpose.DISCOVERY
        async with gate.admit(GW, OUTDOOR) as ticket:
            assert ticket.purpose is Purpose.DISCOVERY
            gate.observe(GW, rate(900), 200)
    assert current_purpose() is Purpose.UNCLASSIFIED
    assert gate.unclassified == 0
    async with gate.admit(GW, OUTDOOR) as ticket:
        assert ticket.purpose is Purpose.UNCLASSIFIED
        gate.observe(GW, rate(200), 200)
    assert gate.unclassified == 1
    assert gate.diagnostics()["unclassified"] == 1
    assert await exchange(gate, purpose=Purpose.UNCLASSIFIED) == "stage"
    assert gate.unclassified == 1


# ------------------------------------------------------------ OA-U-30
async def test_oa_u30_every_start_is_unknown_one_at_a_time_then_reconciled(
    gates, clock
) -> None:
    """OA-U-30 (M-56, M-61): after every start the state is unknown (the
    stored TAT only estimates the level), at most one request at a time; the
    first usable header reconciles: the deficit (q - a) - own book is spread
    over the 96 slots and ages like real entries."""
    first = gates(clock)
    server = Server(clock)
    for _ in range(100):
        await exchange(first, headers=server.answer)
        clock.advance(60)
    snapshot = first.snapshot()
    gate = gates(clock, restored=snapshot)
    view = scope_view(gate)
    assert view["mode"] == "unknown"
    assert view["own_24h"] == {"poll_core": 100.0}
    assert view["available"] == pytest.approx(scope_view(first)["available"], abs=0.1)
    # One at a time, also while unknown: the second waits for the answer.
    entered = asyncio.Event()
    leave = asyncio.Event()

    async def held() -> None:
        async with gate.admit(GW, OUTDOOR, "GET", Purpose.POLL_CORE):
            entered.set()
            await leave.wait()
            gate.observe(GW, rate(500), 200)

    holder = asyncio.ensure_future(held())
    await entered.wait()
    second = asyncio.ensure_future(exchange(gate, headers=rate(499)))
    for _ in range(10):
        await asyncio.sleep(0)
    assert not second.done()
    leave.set()
    await holder
    assert await second == "admitted"
    view = scope_view(gate)
    assert view["mode"] == "mirror"
    deficit = 500 - 101
    assert view["own_24h"] == {"poll_core": 102.0, RECONCILED: float(deficit)}
    # Six hours later the slots of the oldest 6 h have gone (the book keeps
    # the running slot besides the 96 of the day).
    clock.advance(6 * 3600)
    base, rest = divmod(deficit, SLOTS)
    kept = sum(base + (age < rest) for age in range(BOOK_SLOTS - 24))
    assert scope_view(gate)["own_24h"][RECONCILED] == float(kept)
    clock.advance(18 * 3600 + SLOT_SECONDS)
    assert RECONCILED not in scope_view(gate)["own_24h"]


# ------------------------------------------------------------ OA-F-29
@pytest.mark.parametrize(
    "stored",
    [None, {"version": 1, "scopes": "garbage"}, {"version": 99}, {"scopes": {GW: 1}}],
)
async def test_oa_f29_a_missing_store_never_stops_the_reads(
    gates, clock, stored
) -> None:
    """OA-F-29 (M-56): without a store (missing, unreadable, unknown
    version) nothing is booked in advance: the first read goes out, the
    state is unknown until the first header, then the mirror counts."""
    gate = gates(clock, restored=stored)
    assert gate.level(GW) is Level.NORMAL
    assert await exchange(gate, status=504) == "admitted"
    assert scope_view(gate)["mode"] == "unknown"
    assert await exchange(gate, headers=rate(700)) == "admitted"
    view = scope_view(gate)
    assert view["mode"] == "mirror"
    assert view["own_24h"] == {"poll_core": 2.0, RECONCILED: 298.0}
    assert await exchange(gate, headers=rate(699)) == "admitted"


# ------------------------------------------------------------ OA-F-30
async def test_oa_f30_a_restored_backup_spreads_the_deficit(gates, clock) -> None:
    """OA-F-30 (M-61): a backup of the store from 5 h ago is restored: the
    first header reconciles the requests the backup does not know, spread
    over the day (an estimate: it never holds back a read the level lets
    through); the own requests never pass 0.8 q, the reads (one every 2 min,
    below 0.75 q a day) do not stop and the server never refuses."""
    gate = gates(clock)
    server = Server(clock)
    backup: dict[str, object] = {}
    for step in range(6 * 180):
        if step == 180:
            backup = json.loads(json.dumps(gate.snapshot()))
        await exchange(gate, headers=server.answer)
        clock.advance(20)
    restored = gates(clock, restored=backup)
    restored.set_cadence(GW, MAIN, local_readings=False, wake_interval=WAKE)
    assert scope_view(restored)["own_24h"] == {"poll_core": 180.0}
    outcomes: list[str] = []
    for _ in range(26 * 30):
        outcomes.append(await exchange(restored, headers=server.answer))
        own = scope_view(restored)["own_24h"]
        assert sum(own.values()) - own.get(RECONCILED, 0) <= 800
        if len(outcomes) == 1:
            assert scope_view(restored)["own_24h"][RECONCILED] > 200
        clock.advance(120)
    assert outcomes[0] == "admitted"
    # No lock: reads in every six hours after the restore.
    for start in range(0, 24 * 30, 6 * 30):
        assert outcomes[start : start + 6 * 30].count("admitted") >= 5, start
    assert server.refused == 0


# ------------------------------------------------------------ OA-U-32
async def test_oa_u32_without_usable_headers_one_at_a_time_then_own_book(
    gates, clock
) -> None:
    """OA-U-32 (M-69): without a usable header the gate lets one request out
    at a time; its answer or its time-out ends the wait (also while the
    state is unknown); three 2xx in a row without a usable header (others
    neither count nor reset) switch to the own book with q of the pin; the
    next usable header brings the mirror back."""
    gate = gates(clock)
    assert await finished(clock, exchange(gate, status=504)) == "admitted"
    timeout = RequestTimeout("synthetic")
    assert await finished(clock, exchange(gate, status=None, error=timeout)) == (
        "admitted"
    )
    assert await finished(clock, exchange(gate)) == "admitted"
    assert await finished(clock, exchange(gate, status=503)) == "admitted"
    assert await finished(clock, exchange(gate)) == "admitted"
    assert scope_view(gate)["rate_headers_unusable"] is False
    assert await finished(clock, exchange(gate)) == "admitted"
    view = scope_view(gate)
    assert view["mode"] == "own_book"
    assert view["rate_headers_unusable"] is True
    assert view["quota"] == 1000
    assert view["available"] == 1000 - 6
    # One at a time while the headers are unusable.
    entered, leave = asyncio.Event(), asyncio.Event()

    async def held() -> None:
        async with gate.admit(GW, OUTDOOR, "GET", Purpose.POLL_CORE):
            entered.set()
            await leave.wait()
            gate.observe(GW, {}, 200)

    holder = asyncio.ensure_future(held())
    await entered.wait()
    second = asyncio.ensure_future(exchange(gate))
    for _ in range(10):
        await asyncio.sleep(0)
    assert not second.done()
    leave.set()
    await holder
    assert await second == "admitted"
    clock.advance(86400)
    assert scope_view(gate)["rate_headers_unusable_seconds"] == 86400
    assert await exchange(gate, headers=rate(400, q=500)) == "admitted"
    view = scope_view(gate)
    assert (view["mode"], view["quota"]) == ("mirror", 500)


# ------------------------------------------------------------ OA-U-36
SPACING_CASES = [
    # purpose, subset, level header a, local readings, spacing or the reason
    (Purpose.EXPLICIT, Subset.ALL, 900, False, MAIN),
    (Purpose.EXPLICIT, Subset.SETTINGS, 900, False, 0.0),
    (Purpose.EXPLICIT, Subset.SETTINGS, 220, False, 0.0),
    (Purpose.EXPLICIT, Subset.ALL, 220, False, "stage"),
    (Purpose.EXPLICIT, Subset.SETTINGS, 100, False, "stage"),
    (Purpose.POLL_CORE, Subset.ALL, 900, False, 0.0),
    (Purpose.POLL_CORE, Subset.ALL, 220, False, 2 * MAIN),
    (Purpose.POLL_CORE, Subset.ALL, 100, False, 3 * MAIN),
    (Purpose.POLL_CORE, Subset.ALL, 100, True, "stage"),
    (Purpose.POLL_CORE, Subset.ALL, 20, False, "stage"),
    (Purpose.POLL_SETTINGS, Subset.ALL, 220, False, 0.0),
    (Purpose.POLL_SETTINGS, Subset.ALL, 100, False, 3600.0),
    (Purpose.DISCOVERY, Subset.CORE, 220, False, 0.0),
    (Purpose.DISCOVERY, Subset.ALL, 220, False, "stage"),
    (Purpose.DISCOVERY, Subset.CORE, 100, False, "stage"),
    (Purpose.RECORDING, Subset.ALL, 900, False, 0.0),
    (Purpose.RECORDING, Subset.ALL, 220, False, "stage"),
    (Purpose.PROBE_USER, Subset.ALL, 100, False, 1800.0),
    (Purpose.PROBE_RECOVERY, Subset.ALL, 100, False, 1800.0),
    (Purpose.PROBE_RECOVERY, Subset.ALL, 20, False, "stage"),
    (Purpose.WRITE, Subset.ALL, 100, False, 0.0),
    (Purpose.WRITE, Subset.ALL, 20, False, "stage"),
]


@pytest.mark.parametrize(
    ("purpose", "subset", "available", "local", "expected"), SPACING_CASES
)
async def test_oa_u36_minimum_spacing_per_purpose_and_level(
    gates, clock, purpose, subset, available, local, expected
) -> None:
    """OA-U-36: the thinning is by time: a minimum spacing per purpose and
    level since the last admitted reading, due from "spacing - half the wake
    interval" (jitter); unmarked requests within 30 s of the reading that
    just began belong to it, a probe never (it is one request); no "every
    n-th cycle"."""
    gate = gates(clock)
    gate.set_cadence(GW, MAIN, local_readings=local, wake_interval=WAKE)
    known(gate, available)
    method, path = ("PUT", SETPOINT) if purpose is Purpose.WRITE else ("GET", OUTDOOR)

    async def ask() -> str:
        gate.observe(GW, rate(available), 200)
        return await exchange(
            gate,
            purpose=purpose,
            subset=subset,
            method=method,
            path=path,
            headers=rate(available),
            status=204 if method == "PUT" else 200,
        )

    if isinstance(expected, str):
        assert await ask() == expected
        return
    assert await ask() == "admitted"
    clock.advance(5)
    probe = purpose in {Purpose.PROBE_USER, Purpose.PROBE_RECOVERY}
    # The same reading; a probe is a reading of its own.
    assert await ask() == ("spacing" if probe else "admitted")
    if not expected:
        clock.advance(WAKE)
        assert await ask() == "admitted"
        return
    clock.advance(expected - WAKE / 2 - 5 - 1)
    assert await ask() == "spacing"
    clock.advance(1)
    assert await ask() == "admitted"


async def test_oa_u36_wakes_with_jitter_read_by_time(gates, clock) -> None:
    """OA-U-36: the cycle wakes every minute with up to 20 s jitter; in low
    the core readings come every 2 x main interval by time (each reading
    due from spacing - half the wake interval), not every n-th wake."""
    gate = gates(clock)
    gate.set_cadence(GW, MAIN, local_readings=False, wake_interval=WAKE)
    known(gate, 220)
    jitter = random.Random(20261225)
    admitted: list[float] = []
    for _ in range(12 * 60):
        if await exchange(gate, headers=rate(220)) == "admitted":
            admitted.append(clock.monotonic())
        clock.advance(WAKE + jitter.uniform(-20, 20))
    gaps = [later - earlier for earlier, later in itertools.pairwise(admitted)]
    assert len(admitted) >= 20
    assert all(2 * MAIN - WAKE / 2 <= gap <= 2 * MAIN + WAKE + 20 for gap in gaps)


async def test_oa_u36_writes_above_their_target_stretch_the_core_reads(
    gates, clock
) -> None:
    """OA-U-36 (Plan 3.7, B-014): with more than 0.15 q of writes in 24 h
    the core reads are thinned as in low although the level is normal."""
    gate = gates(clock)
    gate.set_cadence(GW, MAIN, local_readings=False, wake_interval=WAKE)
    server = Server(clock)
    for count in range(151):
        assert gate.write_target_exceeded(GW) is (count > 150)
        await exchange(
            gate,
            purpose=Purpose.WRITE,
            method="PUT",
            path=SETPOINT,
            status=204,
            headers=server.answer,
        )
        clock.advance(120)
    assert gate.level(GW) is Level.NORMAL
    assert gate.write_target_exceeded(GW)
    assert await exchange(gate, headers=server.answer) == "admitted"
    clock.advance(MAIN)
    assert await exchange(gate, headers=server.answer) == "spacing"
    clock.advance(MAIN - WAKE / 2)
    assert await exchange(gate, headers=server.answer) == "admitted"


# ------------------------------------------------------------ OA-F-11
@pytest.mark.parametrize(
    ("headers", "scope_pause"),
    [
        ({**rate(0), "Retry-After": "999999"}, 86400.0),
        ({**rate(0, w=87), "Retry-After": "soon"}, 87.0),
        ({**rate(0, w=87), "Retry-After": "-5"}, 87.0),
        # Without a header: the access pause, never shorter than Retry-After
        # but at most 1 h (Plan 3.7, OA-F-08).
        ({"Retry-After": "1800"}, 1800.0),
        ({"Retry-After": "999999"}, 3600.0),
    ],
)
async def test_oa_f11_a_server_pause_lasts_at_most_a_day(
    gates, clock, headers, scope_pause
) -> None:
    """OA-F-11: ``Retry-After`` over a day or nonsense: at most 86 400 s;
    nonsense takes w of the broken rule."""
    gate = gates(clock)
    assert await exchange(gate, headers=headers, status=429) == "admitted"
    paused = gate.paused_until(GW)
    assert paused is not None
    assert paused - clock.time() == pytest.approx(scope_pause, abs=0.01)


# ------------------------------------------------------------ Plan 3.7 rest
async def test_oa_2a_s01_single_flight_serves_writes_first(gates, clock) -> None:
    """OA-2a-S01 (Plan 3.7 step 4): one request per scope at a time; the
    waiting ones by the rank of their purpose (write first), first come
    first served within a rank; at most 16 waiting; a read waits at most
    30 s, a write longer; another scope does not wait."""
    gate = gates(clock)
    known(gate, 900)
    entered, leave = asyncio.Event(), asyncio.Event()

    async def held() -> None:
        async with gate.admit(GW, OUTDOOR, "GET", Purpose.POLL_CORE):
            entered.set()
            await leave.wait()
            gate.observe(GW, rate(900), 200)

    order: list[tuple[str, str]] = []

    async def queued(name: str, purpose: Purpose) -> None:
        method, path = (
            ("PUT", SETPOINT) if purpose is Purpose.WRITE else ("GET", OUTDOOR)
        )
        outcome = await exchange(
            gate,
            purpose=purpose,
            method=method,
            path=path,
            headers=rate(900),
            status=204 if method == "PUT" else 200,
        )
        order.append((name, outcome))

    holder = asyncio.ensure_future(held())
    await entered.wait()
    names = [
        ("d1", Purpose.DISCOVERY),
        ("p1", Purpose.POLL_CORE),
        ("w1", Purpose.WRITE),
        ("p2", Purpose.POLL_CORE),
        ("w2", Purpose.WRITE),
    ]
    waiting = [asyncio.ensure_future(queued(name, purpose)) for name, purpose in names]
    for _ in range(10):
        await asyncio.sleep(0)
    assert order == []
    assert await exchange(gate, scope=OTHER, headers=rate(900)) == "admitted"
    leave.set()
    await holder
    await asyncio.gather(*waiting)
    assert order == [(name, "admitted") for name in ("w1", "w2", "p1", "p2", "d1")]

    # At most 16 waiting; reads give up after 30 s, a write waits on.
    entered.clear()
    leave.clear()
    holder = asyncio.ensure_future(held())
    await entered.wait()
    reads = [
        asyncio.ensure_future(exchange(gate, purpose=Purpose.POLL_SETTINGS))
        for _ in range(QUEUE_LIMIT - 1)
    ]
    write = asyncio.ensure_future(
        exchange(gate, purpose=Purpose.WRITE, method="PUT", path=SETPOINT, status=204)
    )
    for _ in range(10):
        await asyncio.sleep(0)
    assert await exchange(gate, purpose=Purpose.POLL_SETTINGS) == "queue_full"
    clock.advance(READ_WAIT_SECONDS + 1)
    assert await asyncio.gather(*reads) == ["queue_timeout"] * (QUEUE_LIMIT - 1)
    assert not write.done()
    leave.set()
    await holder
    assert await write == "admitted"


async def test_oa_2a_s02_a_429_without_header_pauses_every_access(gates, clock) -> None:
    """OA-2a-S02 (Plan 3.7, B-092): a 429 without a rate limit header (the
    edge of the network) pauses every scope of the gate, the platform too:
    300 s, doubled up to 1 h; backoff_step falls to 0 after a good answer or
    after 24 h without a 429 (the diagnostics show it at once)."""
    gate = gates(clock)
    lengths = []
    for _ in range(6):
        assert await exchange(gate, status=429, headers={}) == "admitted"
        paused = gate.paused_until(GW)
        assert paused is not None
        lengths.append(round(paused - clock.time()))
        assert gate.paused_until(OTHER) == paused
        assert await exchange(gate, scope=OTHER) == "paused_access"
        assert (
            await exchange(
                gate, scope=ACCESS, path=GATEWAYS, purpose=Purpose.PROBE_USER
            )
            == "paused_access"
        )
        clock.advance(paused - clock.time() + 1)
    assert lengths == [300, 600, 1200, 2400, 3600, 3600]
    assert await exchange(gate, headers=rate(900)) == "admitted"
    assert gate.diagnostics()["backoff_step"] == 0
    await exchange(gate, status=429, headers={})
    assert gate.diagnostics()["backoff_step"] == 1
    clock.advance(86400 + 1)
    assert gate.diagnostics()["backoff_step"] == 0
    await exchange(gate, status=429, headers={})
    paused = gate.paused_until(GW)
    assert paused is not None
    assert round(paused - clock.time()) == 300


async def test_oa_2a_s03_the_platform_gate_and_the_positive_list(gates, clock) -> None:
    """OA-2a-S03 (Plan 3.7 step 1, F-05): GET /gateways goes through the
    gate of the access: not in a gateway book, at most one per 10 s; a path
    or method outside the positive list, the PUT list or the platform list
    is refused before anything is sent."""
    gate = gates(clock)
    platform = {"scope": ACCESS, "path": GATEWAYS, "purpose": Purpose.PROBE_USER}
    assert await exchange(gate, **platform, headers={}) == "admitted"
    assert await exchange(gate, **platform, headers={}) == "spacing"
    clock.advance(10)
    assert await exchange(gate, **platform, headers={}) == "admitted"
    assert gate.diagnostics()["scopes"] == []
    assert await exchange(gate, **platform, method="POST") == "PathNotOffered"
    assert await exchange(gate, path="/not/offered") == "PathNotOffered"
    assert await exchange(gate, method="PUT", purpose=Purpose.WRITE) == "PathNotOffered"
    assert (
        await exchange(gate, path=QUERY, paths=[*TEN[:9], "/not/offered"])
        == "PathNotOffered"
    )
    assert await exchange(gate, path=QUERY, paths=TEN, headers=rate(900)) == "admitted"


async def test_oa_2a_s04_counters_and_the_last_twenty_decisions(gates, clock) -> None:
    """OA-2a-S04 (B-110): counters deferred[purpose][reason] and a ring of
    the last 20 decisions (time, purpose, level, result), without an ID."""
    gate = gates(clock)
    known(gate, 220)
    known(gate, 900, OTHER)
    for _ in range(12):
        await exchange(gate, purpose=Purpose.RECORDING)
        await exchange(gate, scope=OTHER, headers=rate(900))
    diagnostics = gate.diagnostics()
    assert diagnostics["deferred"] == {"recording": {"stage": 12}}
    decisions = diagnostics["decisions"]
    assert isinstance(decisions, list) and len(decisions) == 20
    assert set(decisions[-1]) == {"time", "purpose", "level", "result"}
    assert decisions[-1]["result"] == "admitted"
    assert isinstance(decisions[-2]["time"], float)
    assert {**decisions[-2], "time": 0} == {
        "time": 0,
        "purpose": "recording",
        "level": "low",
        "result": "stage",
    }
    text = json.dumps(diagnostics)
    assert GW not in text and OTHER not in text
    assert [item["scope"] for item in diagnostics["scopes"]] == [1, 2]


async def test_oa_2a_s05_cooldowns_and_gateway_pauses_after_a_429(gates, clock) -> None:
    """OA-2a-S05 (Plan 3.10, 3.12, M-73): a PUT that broke its write rule
    cools down only that path, until the time the server names (also after
    a 2xx with nothing left); a 429 with a header but no recognisable broken
    rule pauses the gateway; a burst 429 pauses nothing."""
    gate = gates(clock)
    write = {"purpose": Purpose.WRITE, "method": "PUT", "path": SETPOINT}
    broken = rate(500, write='"write";a=0;w=600')
    assert await exchange(gate, **write, status=429, headers=broken) == "admitted"
    assert await exchange(gate, **write, status=204) == "cooldown"
    assert await exchange(gate, path=SETPOINT, headers=rate(499)) == "admitted"
    clock.advance(600)
    assert await exchange(gate, **write, status=204, headers=broken) == "admitted"
    assert await exchange(gate, **write, status=204) == "cooldown"
    clock.advance(600)
    assert await exchange(gate, **write, status=204, headers=rate(497)) == "admitted"
    # Only burst broken: the client sends once more; no pause.
    assert await exchange(gate, status=429, headers=rate(490, burst=0)) == "admitted"
    assert gate.paused_until(GW) is None
    assert await exchange(gate, headers=rate(489)) == "admitted"
    # A header without a recognisable broken rule: the gateway pauses.
    assert await exchange(gate, status=429, headers=rate(480)) == "admitted"
    assert await exchange(gate, headers=rate(479)) == "paused_gateway"
    assert await exchange(gate, scope=OTHER, headers=rate(900)) == "admitted"
    facts = read_answer("GET", OUTDOOR, 429, {"ratelimit": "default;a=x"}, 0.0)
    assert (facts.pause, facts.budget) == ("gateway", None)


@pytest.mark.parametrize(
    ("between", "after"),
    [(rate(480), DAY_SECONDS + 1), (rate(490, burst=0), DAY_SECONDS - 1)],
    ids=["gateway", "burst"],
)
async def test_oa_tor_z5_only_a_429_that_pauses_counts_for_the_step(
    gates, clock, between: dict[str, str], after: float
) -> None:
    """RV-Z4 F-1, F-1b: the step of the access pause counts only a 429 that
    pauses. After 24 h without one the step is 0, and a gateway 429 then never
    revives the old step; a burst 429 pauses nothing and does not keep the
    step for another day. Each time the next 429 without header pauses the
    access for the first step."""
    gate = gates(clock)
    await exchange(gate, status=429, headers={})
    clock.advance(after)
    assert await exchange(gate, status=429, headers=between) == "admitted"
    # Past the pause of the gateway (if any) and past one day since the first.
    clock.advance((gate.paused_until(GW) or clock.time()) - clock.time() + 2)
    await exchange(gate, status=429, headers={})
    paused = gate.paused_until(GW)
    assert paused is not None
    assert paused - clock.time() == pytest.approx(ACCESS_PAUSE_SECONDS)


async def test_oa_2a_s06_only_sent_requests_are_booked(gates, clock) -> None:
    """OA-2a-S06 (Plan 3.7): a request stopped before sending frees its
    ticket without booking; one sent without an answer (a time-out after
    sending) books one request and one token; a gateway pause the client
    raises (second burst 429) is taken."""
    gate = gates(clock)
    known(gate, 900)
    for error in (
        RequestTimeout("synthetic", request_sent=False),
        ServiceUnavailable(request_sent=False),
        PathNotOffered(OUTDOOR, 0),
        RequestDeferred("synthetic"),
    ):
        assert await exchange(gate, status=None, error=error) == "admitted"
    assert scope_view(gate)["own_24h"] == {}
    assert scope_view(gate)["available"] == 900.0
    assert await exchange(gate, status=None, error=RequestTimeout("x")) == "admitted"
    view = scope_view(gate)
    assert (view["own_24h"], view["available"]) == ({"poll_core": 1.0}, 899.0)
    assert (
        await exchange(gate, headers=rate(898), error=GatewayRateLimited(120.0))
        == "admitted"
    )
    paused = gate.paused_until(GW)
    assert paused is not None
    assert paused - clock.time() == pytest.approx(120.0)


async def test_oa_2a_s08_pauses_are_saved_at_once_the_book_later(clock) -> None:
    """OA-2a-S08 (Plan 3.7 persistence): the store adapter hears every
    change: pauses and cooldowns at once (urgent), the book later."""
    saves: list[bool] = []
    gate = RequestGate(POLICY, clock=clock, on_change=saves.append)
    await exchange(gate, headers=rate(900))
    assert saves and not any(saves)
    saves.clear()
    await exchange(gate, status=429, headers={**rate(0, w=10), "Retry-After": "60"})
    assert True in saves
    assert gate.snapshot()["scopes"][GW]["pause_until"] == pytest.approx(  # type: ignore[index]
        clock.time() + 60, abs=0.01
    )


def test_oa_2a_s09_the_pure_parts() -> None:
    """OA-2a-S09: the GCRA bucket never holds less than none and never more
    than q; the book keeps 96 + 1 slots; the policy has a row per purpose
    and keeps the write reserve for write and probe_user only."""
    bucket = GcraBucket(10, 1.0)
    bucket.take(0.0, 25)
    assert bucket.available(0.0) == 0.0
    assert bucket.available(0.5) == pytest.approx(5.0)
    assert bucket.wait_for(0.5, 10) == pytest.approx(0.5)
    bucket.observe(0.5, 9)
    assert bucket.available(0.5) == pytest.approx(5.0)
    bucket.observe(0.5, 9, replace=True)
    assert bucket.available(0.5) == pytest.approx(9.0)
    book = RequestBook()
    for slot in range(300):
        book.add(slot * SLOT_SECONDS, "poll_core")
    assert len(book) == BOOK_SLOTS
    assert book.total(299 * SLOT_SECONDS) == BOOK_SLOTS
    assert set(ADMISSION) == set(Purpose)
    assert POLICY.reserve_purposes == {Purpose.WRITE, Purpose.PROBE_USER}


async def test_oa_2a_s10_decide_has_no_effect_and_matches_admit(gates, clock) -> None:
    """OA-2a-S10 (Plan 3.7, MOD-02): decide gives what admit would give and
    changes nothing (no counter, no decision, no spacing); "busy" while a
    request is out; an explicit refresh of the settings is no reading that
    starts a spacing; with a reading window of 0 every request is a reading
    of its own; a slot of a snapshot comes back in its own slot."""
    gate = gates(clock)
    known(gate, 900)
    with pytest.raises(ValueError, match="window"):
        gate.set_cadence(GW, MAIN, local_readings=False, reading_seconds=-1)
    gate.set_cadence(
        GW, MAIN, local_readings=False, wake_interval=WAKE, reading_seconds=0
    )
    before = gate.diagnostics()
    assert gate.decide(GW, OUTDOOR, "GET", Purpose.EXPLICIT) is None
    assert gate.diagnostics() == before
    settings = {"purpose": Purpose.EXPLICIT, "subset": Subset.SETTINGS}
    assert await exchange(gate, headers=rate(899), **settings) == "admitted"
    assert gate.decide(GW, OUTDOOR, "GET", Purpose.EXPLICIT) is None
    assert await exchange(gate, purpose=Purpose.EXPLICIT, headers=rate(898)) == (
        "admitted"
    )
    clock.advance(1)
    assert gate.decide(GW, OUTDOOR, "GET", Purpose.EXPLICIT) == "spacing"
    held = gate.diagnostics()
    assert await exchange(gate, purpose=Purpose.EXPLICIT) == "spacing"
    assert gate.diagnostics() != held
    assert gate.view(OTHER) is None
    async with gate.admit(GW, OUTDOOR, "GET", Purpose.WRITE):
        assert gate.decide(GW, OUTDOOR, "GET", Purpose.WRITE) == "busy"
        gate.observe(GW, rate(897), 200)
    book = RequestBook()
    book.restore(SLOT_SECONDS * 4, [(SLOT_SECONDS * 2 - 0.004, "write", 1.0)])
    assert [start for start, _, _ in book.entries(SLOT_SECONDS * 4)] == [
        SLOT_SECONDS * 2
    ]


async def test_oa_2a_s11_a_reading_is_one_cycle_marked_by_its_producer(
    gates, clock
) -> None:
    """OA-2a-S11 (RV-OA-2a W2, Plan 3.7): a full explicit refresh pressed at
    0, 100 and 140 s goes once per main interval (the window is 30 s, not
    half the wake interval); the requests of one cycle marked by the
    producer share its spacing however long the cycle takes, the next cycle
    waits for it."""
    gate = gates(clock)
    gate.set_cadence(GW, 300.0, local_readings=False, wake_interval=300.0)
    known(gate, 900)
    explicit = {"purpose": Purpose.EXPLICIT, "headers": rate(900)}
    assert await exchange(gate, **explicit) == "admitted"
    clock.advance(100)
    assert await exchange(gate, **explicit) == "spacing"
    clock.advance(40)
    assert await exchange(gate, **explicit) == "spacing"
    gate.set_cadence(GW, MAIN, local_readings=False, wake_interval=WAKE)
    known(gate, 220)
    assert gate.level(GW) is Level.LOW
    for _ in range(3):
        assert await exchange(gate, headers=rate(220), reading="cycle-1") == (
            "admitted"
        )
        clock.advance(45)
    assert await exchange(gate, headers=rate(220), reading="cycle-2") == "spacing"
    clock.advance(2 * MAIN - WAKE / 2 - 3 * 45)
    assert await exchange(gate, headers=rate(220), reading="cycle-2") == "admitted"


async def test_oa_2a_s12_a_reconciled_shortfall_never_stops_a_read(
    gates, clock
) -> None:
    """OA-2a-S12 (RV-OA-2a K7): the first header after a start with a = 100
    of q = 1000 books the shortfall (an estimate for the diagnostics), but
    the limits count own requests only: poll_core goes in critical (O) every
    3 main intervals; the diagnostics never fix a level (hysteresis) while a
    request is out."""
    gate = gates(clock)
    gate.set_cadence(GW, MAIN, local_readings=False, wake_interval=WAKE)
    assert await exchange(gate, headers=rate(100)) == "admitted"
    view = scope_view(gate)
    assert view["own_24h"][RECONCILED] == 899
    assert view["level"] == "critical"
    clock.advance(3 * MAIN - WAKE / 2)
    assert await exchange(gate, headers=rate(130)) == "admitted"
    other = gates(clock)
    known(other, 300)
    assert other.level(GW) is Level.NORMAL
    with pytest.raises(HeldBack):
        async with other.admit(GW, OUTDOOR, "GET", Purpose.POLL_CORE):
            assert scope_view(other)["level"] == "low"
            raise HeldBack("synthetic", None)
    assert other.level(GW) is Level.NORMAL


# ------------------------------------------------------------ AR-03
GATE_MODULES = (
    PACKAGE / "gcra.py",
    PACKAGE / "request_gate.py",
    PACKAGE / "open_web_api" / "policy.py",
)


def test_ar03_the_gate_imports_neither_home_assistant_nor_http() -> None:
    """AR-03, AR-15 (R-3, R-15): the core of the gate and the policy import
    neither Home Assistant nor an HTTP library (also not inside functions)
    and load with Home Assistant refused; the transport refuses a request
    without a ticket (TicketMissing, see OA-U-21)."""
    for path in GATE_MODULES:
        tree = ast.parse(path.read_text("utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import | ast.ImportFrom):
                names = [getattr(node, "module", None) or ""]
                names.extend(alias.name for alias in node.names)
                assert not any(
                    name.startswith(("homeassistant", "aiohttp")) for name in names
                ), path
    result = run_alone(
        "import custom_components.bosch_buderus_heating.gcra\n"
        "import custom_components.bosch_buderus_heating.request_gate\n"
        "import custom_components.bosch_buderus_heating.open_web_api.policy\n"
    )
    assert result.returncode == 0, result.stderr[-2000:]
    assert issubclass(TicketMissing, Exception)
    assert not issubclass(TicketMissing, RequestDeferred)


# ------------------------------------- foreign use (RV-OA-UX2 KL-R2-1)
async def test_oa_ux2_s25_no_foreign_use_at_a_start_or_from_own_requests(
    gates, clock
) -> None:
    """OA-UX2-S25 (RV-OA-UX2 KL-R2-1, M-RV2-3, M-RV2-4): the first header
    after a start books nothing for other programs, even far below the
    quota (that shortfall is the reconciled share of the own book); a bucket
    below its cap with only own requests books nothing either (whole tokens
    rounded down: a part token of the refill is never foreign)."""
    gate = gates(clock)
    gate.level(GW)
    gate.observe(GW, rate(500), 200)
    started = gate.view(GW)
    assert started is not None and not started.unknown
    assert started.foreign == 0
    assert started.book.get(RECONCILED) == 500
    server = Server(clock)
    server.bucket.consume_foreign(clock.monotonic(), 400)
    own = gates(clock)
    for _ in range(20):
        assert await exchange(own, headers=server.answer) == "admitted"
        clock.advance(900)
    seen = own.view(GW)
    assert seen is not None
    assert seen.available < seen.quota - 100, seen
    assert seen.foreign == 0, seen


# ------------------------------------------- saved books (TOR-KL, KL-B1/B4)
def _saved(book: list[list[Any]], foreign: list[list[float]]) -> dict[str, Any]:
    """A snapshot of an earlier run with one gateway and these books."""
    scope: dict[str, Any] = {
        "quota": 1000,
        "window": 86400.0,
        "tat": None,
        "book": book,
        "pause_until": None,
        "cooldowns": {},
    }
    if foreign:
        scope["foreign"] = foreign
    return {"version": SNAPSHOT_VERSION, "scopes": {GW: scope}}


async def test_oa_ux2_s26_entries_ahead_count_now_in_both_books(gates, clock) -> None:
    """OA-UX2-S26 (TOR-KL KL-B1, KL-T1, KL-T2): a saved entry ahead of the
    start counts now, in the current slot, in the own book and in the book of
    other programs alike: just below and just above one slot ahead, a little
    further and days ahead; from there it ages like a new one and is gone a
    day later."""
    wall = clock.time()
    ahead = (899.0, 901.0, 1200.0, 3 * 86400.0)
    gate = gates(
        clock,
        restored=_saved(
            [[wall + lead, "poll_core", 2.0**n] for n, lead in enumerate(ahead)],
            [[wall + lead, 16 * 2.0**n] for n, lead in enumerate(ahead)],
        ),
    )
    view = gate.view(GW)
    assert view is not None
    assert sum(view.book.values()) == 15.0, view
    assert view.foreign == 240.0, view
    assert view.book_slots == 1
    clock.advance(SLOTS * SLOT_SECONDS - 1)
    kept = gate.view(GW)
    assert kept is not None
    assert (sum(kept.book.values()), kept.foreign) == (15.0, 240.0), kept
    clock.advance(2 * SLOT_SECONDS)
    gone = gate.view(GW)
    assert gone is not None
    assert (sum(gone.book.values()), gone.foreign, gone.book_slots) == (0, 0, 0), gone


def _shown_budgets(monkeypatch, gate: RequestGate) -> list[Any]:
    """What the status line reads of a gate with one binding of GW."""
    binding = SimpleNamespace(
        connection_id="web", to_data=lambda: {"locator": {"value": GW}}
    )
    runtime = SimpleNamespace(
        connection_driver=lambda key: SimpleNamespace(gate=gate),
        snapshot=SimpleNamespace(bindings={"b": binding}),
    )
    monkeypatch.setattr(connection_status, "_runtime", lambda entry: runtime)
    return connection_status.gateway_budgets(SimpleNamespace(), "web")


async def test_oa_ux2_s27_the_saved_use_of_other_programs_is_not_counted_twice(
    gates, clock, monkeypatch
) -> None:
    """OA-UX2-S27 (TOR-KL KL-B4): over a restart the whole shortfall of the
    first header stays in the own book as reconciled (plan 3.7, MOD-02: the
    cautious direction); the part of it that the saved book of other programs
    explains is marked as explained (at most the reconciled shortfall) and left
    out of the shown own requests; use of other programs seen later is not;
    without the saved book nothing is explained (true lack of knowledge)."""
    wall = clock.time()
    own = [[wall - 1800, "poll_core", 100.0]]
    for foreign, explained in (
        ([[wall - 1800, 300.0]], 300.0),
        ([[wall - 1800, 500.0]], 350.0),
        ([], 0.0),
    ):
        gate = gates(clock, restored=_saved(own, foreign))
        before = gate.view(GW)
        assert before is not None and before.unknown
        assert before.explained == 0.0
        gate.observe(GW, rate(550), 200)
        view = gate.view(GW)
        assert view is not None and not view.unknown
        assert view.book.get(RECONCILED) == 350.0, view
        assert view.foreign == sum(row[1] for row in foreign)
        assert view.explained == explained, view
        assert sum(view.book.values()) - view.explained == 450.0 - explained
        (shown,) = _shown_budgets(monkeypatch, gate)
        assert (shown.own, shown.foreign) == (450 - explained, view.foreign)
        gate.observe(GW, rate(500), 200)
        later = gate.view(GW)
        assert later is not None
        assert later.foreign == sum(row[1] for row in foreign) + 50.0, later
        assert later.explained == explained, later


async def test_oa_ux2_s30_the_explained_part_ages_with_the_saved_rows(
    gates, clock
) -> None:
    """OA-UX2-S30 (TOR-KL KL-T3): the explained part ages with the saved rows
    of other programs it comes from, not with the reconciled shortfall spread
    over the day: an old row falls out after its 24 hours and takes its share
    along while the reconciled shortfall is still there; a day later both are
    gone."""
    wall = clock.time()
    gate = gates(
        clock,
        restored=_saved(
            [[wall - 1800, "poll_core", 100.0]], [[wall - 23 * 3600, 300.0]]
        ),
    )
    gate.observe(GW, rate(550), 200)
    view = gate.view(GW)
    assert view is not None
    assert (view.foreign, view.explained) == (300.0, 300.0), view
    clock.advance(1.5 * 3600)
    later = gate.view(GW)
    assert later is not None
    assert later.book.get(RECONCILED, 0) > 300, later
    assert (later.foreign, later.explained) == (0, 0), later
    clock.advance(86400)
    gone = gate.view(GW)
    assert gone is not None
    assert (gone.book.get(RECONCILED, 0), gone.explained) == (0, 0), gone


# ------------------------------------------------------------ TOR-Z4
# The available tokens of a header that put the gate in each level.
Z4_BUDGETS = {
    Level.NORMAL: 1000,
    Level.LOW: 220,
    Level.CRITICAL: 100,
    Level.EXHAUSTED: 0,
}
# The spacing of the settings in critical (the table of the policy) and when
# their next reading is due (half a wake earlier, against jitter).
SETTINGS_SPACING = ADMISSION[Purpose.POLL_SETTINGS][
    LEVELS.index(Level.CRITICAL)
].spacing(MAIN, Subset.ALL)
SETTINGS_DUE = SETTINGS_SPACING - WAKE / 2
# The probe of RV-Z3: the next cycle 10 s after the side reading.
CYCLE_AFTER_SIDE = 10.0


async def _settings(gate: RequestGate, level: Level, reading: str | None = None) -> str:
    """One reading of the settings: marked like a cycle, or a side reading
    without a mark (the setpoint search, the read of the fault sources)."""
    return await exchange(
        gate,
        purpose=Purpose.POLL_SETTINGS,
        headers=rate(Z4_BUDGETS[level]),
        reading=reading,
    )


@pytest.mark.parametrize("level", [Level.NORMAL, Level.LOW, Level.CRITICAL])
async def test_oa_tor_z4_a_side_reading_takes_not_the_slot_of_the_cycle(
    gates, clock, level
) -> None:
    """TOR-Z4 (W-1 of RV-Z3, P4, P7, P8), the probe of RV-Z3: cycle 1 at
    0 s, a side reading without a mark at 3600 s (the slot is due), cycle 2
    at 3610 s is let through (before: held back up to an hour by the slot
    the side reading took). The side reading counts in the book; one within
    the window of cycle 2 belongs to it, one after the window waits for the
    slot in critical; the spacing runs from cycle 2 (3610 + 3570 s)."""
    gate = gates(clock)
    gate.set_cadence(GW, MAIN, local_readings=False, wake_interval=WAKE)
    known(gate, Z4_BUDGETS[level])
    assert gate.level(GW) is level
    spaced = level is Level.CRITICAL
    assert await _settings(gate, level, "cycle-1") == "admitted"
    clock.advance(SETTINGS_SPACING)
    assert await _settings(gate, level) == "admitted"
    clock.advance(CYCLE_AFTER_SIDE)
    assert await _settings(gate, level, "cycle-2") == "admitted"
    clock.advance(READING_WINDOW_SECONDS / 2)
    assert await _settings(gate, level) == "admitted"
    clock.advance(READING_WINDOW_SECONDS)
    assert await _settings(gate, level) == ("spacing" if spaced else "admitted")
    clock.advance(SETTINGS_SPACING / 2 - 3 * READING_WINDOW_SECONDS / 2)
    assert await _settings(gate, level, "cycle-3") == (
        "spacing" if spaced else "admitted"
    )
    clock.advance(SETTINGS_DUE - SETTINGS_SPACING / 2)
    assert await _settings(gate, level, "cycle-4") == "admitted"
    view = gate.view(GW)
    assert view is not None
    assert view.book[Purpose.POLL_SETTINGS] == (5 if spaced else 7), view.book
    assert gate.unclassified == 0


async def test_oa_tor_z5_a_request_is_checked_after_its_burst_wait(
    gates, clock
) -> None:
    """TOR-Z5 F-3 (P4, P7, P8): a side reading without a mark near the end
    of the reading window waits for the burst bucket (after a burst 429) and
    goes out only after the window; the gate checks it at that time, so it is
    a new reading that waits for its spacing (before: let through as part of
    the old reading, then stamped as a new one without its spacing)."""
    gate = gates(clock)
    gate.set_cadence(GW, MAIN, local_readings=False, wake_interval=WAKE)
    known(gate, Z4_BUDGETS[Level.CRITICAL])
    assert await _settings(gate, Level.CRITICAL) == "admitted"
    # One second before the end of the window: a burst 429 of the same reading.
    clock.advance(READING_WINDOW_SECONDS - 1)
    burst = rate(Z4_BUDGETS[Level.CRITICAL], burst=0)
    assert (
        await exchange(gate, purpose=Purpose.POLL_SETTINGS, status=429, headers=burst)
        == "admitted"
    )
    asked = clock.monotonic()
    # The burst wait (w = 1 s and the window of the burst rule) ends after the
    # reading window.
    assert await _settings(gate, Level.CRITICAL) == "spacing"
    assert clock.monotonic() > asked + 1
    assert gate.level(GW) is Level.CRITICAL


async def test_oa_tor_z4_exhausted_holds_a_side_reading_back(gates, clock) -> None:
    """TOR-Z4: in exhausted no setting is read, a side reading neither
    (the cell of the level, DENY), also after a reading of the cycle."""
    gate = gates(clock)
    gate.set_cadence(GW, MAIN, local_readings=False, wake_interval=WAKE)
    known(gate, Z4_BUDGETS[Level.CRITICAL])
    assert await _settings(gate, Level.CRITICAL, "cycle-1") == "admitted"
    known(gate, Z4_BUDGETS[Level.EXHAUSTED])
    assert gate.level(GW) is Level.EXHAUSTED
    for _ in range(2):
        assert await _settings(gate, Level.EXHAUSTED) == HELD_BY_LEVEL
        clock.advance(SETTINGS_SPACING)
    assert await _settings(gate, Level.EXHAUSTED, "cycle-2") == HELD_BY_LEVEL


async def test_oa_tor_z4_side_readings_cost_at_most_one_request_an_hour(
    gates, clock
) -> None:
    """TOR-Z4 (P7): a day in critical, the cycle asks for the settings at
    every wake (each its own mark), a side reading half a wake before each
    wake (the worst case: it meets the due slot every hour). The cycle reads
    once an hour and is never put off; the side readings add at most one
    request an hour."""
    gate = gates(clock)
    gate.set_cadence(GW, MAIN, local_readings=False, wake_interval=WAKE)
    known(gate, Z4_BUDGETS[Level.CRITICAL])
    hours = round(DAY_SECONDS / SETTINGS_SPACING)
    cycles: list[float] = []
    sides: list[float] = []
    for wake in range(round(DAY_SECONDS / WAKE)):
        if await _settings(gate, Level.CRITICAL, f"cycle-{wake}") == "admitted":
            cycles.append(clock.monotonic())
        clock.advance(WAKE / 2)
        if await _settings(gate, Level.CRITICAL) == "admitted":
            sides.append(clock.monotonic())
        clock.advance(WAKE / 2)
    assert gate.level(GW) is Level.CRITICAL
    gaps = {later - earlier for earlier, later in itertools.pairwise(cycles)}
    assert len(cycles) == hours and gaps == {SETTINGS_SPACING}, (len(cycles), gaps)
    assert len(sides) <= hours, len(sides)
    view = gate.view(GW)
    assert view is not None
    assert view.book[Purpose.POLL_SETTINGS] == len(cycles) + len(sides)
