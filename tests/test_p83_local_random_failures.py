"""P83: ten hours of random failures of a K30/K40 local access, with a restart.

Real polling cycles (HTTPS loopback gateway, synthetic clock, see
test_p80_local_server_errors) through a random but reproducible series of
the failures a busy gateway gives: an outage (every path 503), server errors,
404 and rate limits (429 with Retry-After) of single paths that gave a value,
and an HA restart in the middle. Checked throughout: no request storm; at
the end, after the gateway is healthy again: no pause, every value current.
"""

from __future__ import annotations

import random
from collections import Counter

import pytest

from custom_components.bosch_buderus_heating.local_polling.service import (
    ACCESS_BACKOFF,
)
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from tests.test_local_keepalive import KEEP
from tests.test_local_keepalive import keepalive_gateway as keepalive_gateway
from tests.test_local_probe import CONTEXT
from tests.test_local_read import clock as clock
from tests.test_local_transport import certificates as certificates
from tests.test_local_transport import gateways as gateways
from tests.test_local_transport import wire_reply
from tests.test_p80_local_server_errors import (
    HOUR,
    LIVE,
    NOTIFICATIONS,
    RADIO,
    Gateway,
    Run,
    _service,
)

pytestmark = pytest.mark.usefixtures("socket_enabled")
PATHS = (*LIVE, NOTIFICATIONS)


KNOWN = frozenset(request.path for request in (*PATHS, *RADIO))


class RandomGateway(Gateway):
    """The gateway of P80 with only the paths of the test (any other path
    answers 404, as on a real gateway); ``missing`` paths answer 404 for
    now."""

    def __init__(self, clock):
        super().__init__(clock)
        self.missing: set[str] = set()

    async def __call__(self, raw, writer, number):
        path = raw.split(b" ", 2)[1].decode()
        absent = path in self.missing or path not in KNOWN
        if absent and not self.down and path not in self.failing:
            self.reads[path].append(self.clock())
            writer.write(wire_reply(b"{}", status=404, headers=dict(KEEP)))
            return
        await super().__call__(raw, writer, number)

    def heal(self) -> None:
        self.down = False
        self.failing.clear()
        self.limited.clear()
        self.missing.clear()


def _requests_per_hour(gateway, start, end) -> Counter[int]:
    hours: Counter[int] = Counter()
    for times in gateway.reads.values():
        for moment in times:
            if start <= moment < end:
                hours[int((moment - start) // HOUR)] += 1
    return hours


@pytest.mark.parametrize("seed", [8301, 8302])
async def test_random_failures_end_current_and_without_storms(
    hass, keepalive_gateway, clock, tmp_path, monkeypatch, seed
) -> None:
    rng = random.Random(seed)
    gateway = RandomGateway(clock)
    service, _ = await _service(
        hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway
    )
    run = Run(service, clock, gateway)
    start = clock()
    restart_at = rng.uniform(3, 7) * HOUR
    restarted = False
    log: list[tuple[float, str]] = []
    try:
        service.planner.hints((*PATHS, *RADIO), clock())
        await service.start()
        service.confirm_identity(CONTEXT.identity)
        await run.run(60)
        while clock() - start < 10 * HOUR:
            event = rng.choice(
                ("outage", "server_error", "missing", "limited", "quiet", "quiet")
            )
            path = rng.choice(PATHS).path
            log.append((round(clock() - start), f"{event} {path}"))
            if event == "outage":
                gateway.down = True
            elif event == "server_error":
                gateway.failing.add(path)
            elif event == "missing":
                gateway.missing.add(path)
            elif event == "limited":
                gateway.limited.add(path)
            await run.run(rng.uniform(1, 25) * 60)
            if not restarted and clock() - start >= restart_at:
                # HA restarts in the middle of whatever is going on.
                restarted = True
                log.append((round(clock() - start), "restart"))
                await service.close()
                service, _ = await _service(
                    hass, keepalive_gateway, clock, tmp_path, monkeypatch, gateway
                )
                run = Run(service, clock, gateway)
                await service.start()
                service.confirm_identity(CONTEXT.identity)
            gateway.heal()
            await run.run(rng.uniform(1, 40) * 60)
        assert restarted
        hours = _requests_per_hour(gateway, start, clock())
        # A few live values a minute and the search: never a storm, also
        # not with the retries of failing paths.
        worst = max(hours, key=hours.__getitem__)
        lo, hi = start + worst * HOUR, start + (worst + 1) * HOUR
        per_path = {
            p: sum(lo <= t < hi for t in times) for p, times in gateway.reads.items()
        }
        assert max(hours.values()) <= 400, (
            worst,
            hours[worst],
            per_path,
            [e for e in log if lo - 7200 <= e[0] + start < hi],
            service.condition,
            service.budget.start_spacing(),
        )
        # Healthy again: within the longest pause (a Retry-After of 30
        # minutes) and an hour every value is current, and nothing pauses.
        gateway.heal()
        await run.run(1800 + ACCESS_BACKOFF[-1] + HOUR)
        run.reset()
        healthy_from = clock()
        await run.run(HOUR)
        assert run.pauses == 0, (run.reasons, log)
        assert service.condition is LocalCondition.READY, log
        records = service.inventory.records
        for request in PATHS:
            record = records[request.target]
            assert record.confirmed, (request.path, log)
            view = service.inventory.view(record, clock(), source_ready=True)
            assert view.available, (request.path, record, log)
        reads = [t for t in gateway.reads[LIVE[0].path] if t >= healthy_from]
        assert len(reads) >= 50, (
            len(reads),
            log[-6:],
            service.budget.start_spacing(),
            {r.path: records[r.target] for r in PATHS},
        )
    finally:
        await service.close()
