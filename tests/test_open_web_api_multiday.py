"""Multi-day runs of the Open Web API simulator (OA-T0, test level 8.1).

7 and 31 days as a simulation on the test clock, only with --multiday or
BBH_MULTIDAY=1 (never in every suite). A read plan like the app's (a bulk
query of 10 values every few minutes, the recordings once an hour) plus a
foreign program at the same gateway stays inside the steady daily budget,
and the recordings roll over the days and the month end as measured.
"""

from __future__ import annotations

from datetime import UTC, datetime
from urllib.parse import quote

import aiohttp
import pytest

from tests.helpers.fake_clock import SteadyClock
from tests.helpers.open_web_api_server import DEFAULT_KEY, QUERY, SimulatedOpenWebApi

pytestmark = [pytest.mark.multiday, pytest.mark.usefixtures("socket_enabled")]
VALUES = (
    "/heatingCircuits/hc1/operationMode",
    "/heatingCircuits/hc1/manualRoomSetpoint",
    "/dhwCircuits/dhw1/operationMode",
    "/dhwCircuits/dhw1/charge",
    "/dhwCircuits/dhw1/chargeDuration",
    "/heatSources/hs1/workingTime",
    "/system/sensors/temperatures/outdoor_t1",
    "/dhwCircuits/dhw1/actualTemp",
    "/heatSources/returnTemperature",
    "/heatSources/systemPressure",
)
RECORDING = "/recordings/heatSources/emon/total/compressor"


async def _run(days: int, every: int, foreign_per_day: int) -> dict[str, int]:
    clock = SteadyClock(datetime(2026, 12, 25, 1, 0, tzinfo=UTC))
    query = "&".join(
        f"uri{i}={quote(path, safe='')}" for i, path in enumerate(VALUES, 1)
    )
    statuses: dict[int, int] = {}
    lowest = 1000
    async with (
        SimulatedOpenWebApi(clock=clock) as sim,
        aiohttp.ClientSession() as session,
    ):
        headers = {"x-api-key": DEFAULT_KEY}
        steps = days * 86400 // every
        for step in range(steps):
            url = f"{sim.gateway_url()}{QUERY}?{query}"
            if step % (3600 // every) == 0:
                url = sim.gateway_url() + RECORDING + "?sampleRate=PT1H"
                day = clock.now().date().isoformat()
                url += f"&startDate={day}&endDate={day}"
            async with session.get(
                aiohttp.client.URL(url, encoded=True), headers=headers
            ) as response:
                await response.read()
                statuses[response.status] = statuses.get(response.status, 0) + 1
            if step % (86400 // every // 24) == 0:
                sim.consume_foreign(foreign_per_day // 24)
            lowest = min(lowest, sim.default_state()[0])
            clock.advance(every)
        async with session.get(
            sim.gateway_url() + RECORDING + "?sampleRate=P1M", headers=headers
        ) as response:
            months = (await response.json())["values"][0]
        assert sim.schema_problems == []
        sim.assert_secret_only_in_header(DEFAULT_KEY)
        sim.assert_only_offered_paths()
    return {
        "statuses": statuses,
        "lowest": lowest,
        "months": months,
        "end": clock.now(),
    }


async def test_seven_days_of_app_like_reads_stay_in_the_budget() -> None:
    """OA-T0-S26: 7 days, a bulk query every 5 minutes, the hourly recording
    and 480 foreign requests a day: no 429, the bucket never runs dry."""
    result = await _run(7, 300, 480)
    assert result["statuses"] == {200: 7 * 288}
    assert result["lowest"] > 0


async def test_thirty_one_days_roll_over_the_month_end() -> None:
    """OA-T0-S27: 31 days from 25 December: no 429; after the month end the
    monthly recording holds December as a completed month (c = 1)."""
    result = await _run(31, 900, 480)
    assert set(result["statuses"]) == {200}
    assert result["end"].date().isoformat() == "2027-01-25"
    months = result["months"]
    assert months["endTime"].startswith("2026-12-01")
    assert {row["c"] for row in months["recording"]} == {1}
