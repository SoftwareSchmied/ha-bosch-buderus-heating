"""P24 A: the local data port's exact numbers reach the recordings.

The local decoder reads every number with decimals as ``Decimal``
(``local_api.json``). 0.9.3-beta.8 took no ``Decimal`` in the recordings'
number check, so every hour with decimals counted as ``invalid_value`` and
the plant's recordings stood still. Synthetic answers in the shape of a real
K40 (``yRecordingExtended``, local times with their offset) pass the real
decoder from their bytes; the runs are the recordings manager's own (start,
hourly, a restart in between).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.gateway_identity import (
    GatewayNamespace,
    IdentityContext,
)
from custom_components.bosch_buderus_heating.local_api.catalog import make_request
from custom_components.bosch_buderus_heating.local_api.decoder import decode_resource
from custom_components.bosch_buderus_heating.local_api.models import Recording
from custom_components.bosch_buderus_heating.local_read import (
    ReadProblem,
    ReadResult,
    ReadState,
)
from custom_components.bosch_buderus_heating.numbers import (
    finite,
    finite_number,
    finite_number_or_text,
)
from custom_components.bosch_buderus_heating.recordings import Period, parse
from custom_components.bosch_buderus_heating.recordings.manager import (
    RecordingsManager,
)
from custom_components.bosch_buderus_heating.recordings.parse import (
    Rate,
    parse_local,
)
from custom_components.bosch_buderus_heating.recordings.series import (
    BY_KEY,
    BY_PATH,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_recordings_core import Z, fixed, local
from tests.test_recordings_manager import GW, Clock, key, manager

HEAT = BY_KEY["total_heat"]
# Per hour, as a real plant answers: kWh with two decimals.
PLANT = {"total_heat": 3.52, "total_compressor": 0.88}
CONTEXT = IdentityContext(GatewayNamespace.K40_LOCAL, "owner", "local", 2)


def _midnight(day: date) -> datetime:
    return datetime.combine(day, datetime.min.time(), Z)


def _group(rate: str, start: datetime, end: datetime, rows) -> dict[str, Any]:
    return {
        "sampleRate": rate,
        "startTime": fixed(start).isoformat(),
        "endTime": fixed(end).isoformat(),
        "recording": [{"y": y, "c": c} for y, c in rows],
    }


def _body(path: str, groups: list[dict[str, Any]]) -> bytes:
    body = {
        "id": path,
        "type": "yRecordingExtended",
        "writeable": 0,
        "recordable": 0,
        "recordedResource": {"id": "/heatSources/x", "uri": "https://192.0.2.1/x"},
        "recordingType": "actual",
        "unitOfMeasure": "kWh",
        "values": groups,
    }
    # As the gateway sends it: 3.52 is a number with decimals, not a text.
    return json.dumps(body).encode()


class BytesDriver:
    """A local source whose answers are bytes and go through the real
    decoder, as the local client hands them to the recordings."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.requests: list[dict[str, Any]] = []

    async def read_explicit(self, request):
        self.requests.append(dict(request.query))
        series = BY_PATH[request.path]
        if series.key not in PLANT:
            return ReadResult(request, ReadState.PATH_ERROR, 404, ReadProblem.NOT_FOUND)
        value = PLANT[series.key]
        now = self.clock().astimezone(Z)
        current = now.replace(minute=0, second=0, microsecond=0)
        query = dict(request.query)
        groups = []
        if query["sampleRate"] == "all":
            first = date(2026, 11, 1)
            count = (now.date() - first).days + 1
            groups.append(
                _group(
                    "P1D",
                    _midnight(first),
                    _midnight(now.date()),
                    [(round(value * 24, 2), 24)] * count,
                )
            )
            start = _midnight(now.date() - timedelta(days=5))
        else:
            start = _midnight(date.fromisoformat(query["startDate"]))
        elapsed = int((current - start).total_seconds() // 3600) + 1
        groups.append(_group("PT1H", start, current, [(value, 1)] * elapsed))
        observation = decode_resource(
            request,
            _body(request.path, groups),
            context=CONTEXT,
            observed_at=self.clock(),
            observed_monotonic=1.0,
        )
        return ReadResult(request, ReadState.SUCCESS, 200, observation=observation)


def _beta8_number(value: object) -> float | None:
    """The recordings' number check as 0.9.3-beta.8 shipped it: no Decimal."""
    if isinstance(value, Decimal):
        return None
    return finite_number_or_text(value)


# ------------------------------------------------------------- the helper
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (Decimal("3.52"), 3.52),
        (Decimal("0"), 0.0),
        (Decimal("0.00"), 0.0),
        (Decimal("-1.5"), -1.5),
        (Decimal("1E+2"), 100.0),
    ],
)
def test_a_finite_decimal_is_a_number(value: Decimal, expected: float) -> None:
    assert finite_number(value) == expected
    assert type(finite_number(value)) is float
    assert finite_number_or_text(value) == expected


@pytest.mark.parametrize(
    "value",
    [Decimal("NaN"), Decimal("sNaN"), Decimal("Infinity"), Decimal("-Infinity")],
)
def test_a_decimal_that_is_no_finite_number_stays_out(value: Decimal) -> None:
    assert finite_number(value) is None
    assert finite_number_or_text(value) is None


def test_a_decimal_beyond_a_float_and_a_boolean_stay_out() -> None:
    assert finite_number(Decimal("1E+400")) is None
    assert finite_number(True) is None
    assert finite_number_or_text(False) is None
    # ``finite`` still promises an int or a float: no Decimal arithmetic.
    assert finite(Decimal("3.52")) is False
    assert finite_number(3) == 3.0 and finite_number(2.5) == 2.5


# ------------------------------------------------------ the local parse path
def _decoded(groups: list[dict[str, Any]]) -> Recording:
    request = make_request(
        HEAT.path,
        query={
            "sampleRate": "PT1H",
            "startDate": "2026-11-29",
            "endDate": "2026-11-29",
        },
    )
    observation = decode_resource(
        request,
        _body(request.path, groups),
        context=CONTEXT,
        observed_at=datetime(2026, 11, 30, 8, tzinfo=UTC),
        observed_monotonic=1.0,
    )
    assert isinstance(observation.data, Recording)
    return observation.data


def test_hours_with_decimals_from_the_bytes_are_taken() -> None:
    """The decoder hands Decimal on; every hour of the day is a sample."""
    day = date(2026, 11, 29)
    rows = [(3.52, 1)] * 23 + [(0, 1)]
    data = _decoded([_group("PT1H", _midnight(day), local(2026, 11, 29, 23), rows)])
    assert isinstance(data.groups[0].samples[0].value, Decimal)
    parsed = parse_local(data, HEAT, Z)
    assert parsed is not None
    assert parsed.issues["invalid_value"] == 0
    assert len(parsed.samples) == 24
    assert sum(sample.y for sample in parsed.samples) == pytest.approx(3.52 * 23)
    assert parsed.complete_days == {day}


def test_days_and_months_with_decimals_from_the_bytes_are_taken() -> None:
    first = date(2026, 11, 1)
    data = _decoded(
        [
            _group(
                "P1D", _midnight(first), _midnight(date(2026, 11, 3)), [(84.48, 24)] * 3
            ),
            _group(
                "P1M",
                _midnight(date(2026, 9, 1)),
                _midnight(first),
                [(1250.5, 720)] * 3,
            ),
        ]
    )
    parsed = parse_local(data, HEAT, Z)
    assert parsed is not None
    assert parsed.issues["invalid_value"] == 0
    assert [s.y for s in parsed.samples if s.rate is Rate.DAY] == [84.48] * 3
    assert [s.y for s in parsed.samples if s.rate is Rate.MONTH] == [1250.5] * 3


# ------------------------------------------------- runs of the recordings
def _hours_of(rec: RecordingsManager, first: datetime, last: datetime) -> list:
    ledger = rec.ledgers["total_heat"]
    start, end = int(first.timestamp()), int(last.timestamp())
    return [ledger.hours.get(str(moment)) for moment in range(start, end + 1, 3600)]


async def test_decimal_answers_fill_the_recordings_on_real_runs(
    hass: HomeAssistant,
) -> None:
    clock = Clock(local(2026, 11, 30, 8) + timedelta(minutes=20))
    driver = BytesDriver(clock)
    rec = await manager(hass, clock, [driver])
    yesterday = key("total_heat", Period.YESTERDAY)
    rec.request(yesterday)
    await rec.async_run("start")
    clock.now += timedelta(hours=1)
    await rec.async_run("hourly")
    ledger = rec.ledgers["total_heat"]
    assert ledger.stats["answer_invalid_value"] == 0
    hours = _hours_of(rec, local(2026, 11, 29), local(2026, 11, 29, 23))
    assert all(cell is not None and cell[0] == pytest.approx(3.52) for cell in hours)
    specs = {spec.key: spec for spec in rec.specs()}
    shown = rec.shown(specs[yesterday])
    assert shown is not None and shown.start == date(2026, 11, 29)
    assert shown.value == pytest.approx(84.48)
    assert shown.source == "local_recording"


@pytest.mark.parametrize("restart", [True, False], ids=["install", "same_run"])
async def test_the_hours_missed_with_beta8_are_read_again(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, restart: bool
) -> None:
    """The night of 29 to 30 November: beta.8 is installed at 18:29 and
    takes no hour with decimals (``invalid_value``); yesterday stays at
    the 28th. With the fix the start run reads the whole history again
    (``sampleRate=all``: the hours of the last days). Without a restart
    the path, failing since its answers had no valid value (X140, state
    ``invalid``), is read again a day later with its whole history: no
    hour is missing."""
    clock = Clock(local(2026, 11, 29, 17) + timedelta(minutes=20))
    entry = MockConfigEntry(domain=DOMAIN, data={})
    driver = BytesDriver(clock)
    rec = await manager(hass, clock, [driver], entry=entry)
    coordinator = rec._test_coordinator
    yesterday = key("total_heat", Period.YESTERDAY)
    month = key("total_heat", Period.CURRENT_MONTH)

    def ask(manager_: RecordingsManager) -> Callable[[str], Any]:
        manager_.request(yesterday)
        manager_.request(month)

        def shown(name: str) -> Any:
            spec = next(spec for spec in manager_.specs() if spec.key == name)
            return manager_.shown(spec)

        return shown

    async def restarted() -> RecordingsManager:
        await current.async_close()
        again = RecordingsManager(hass, entry, GW, now=clock)
        again.attach(coordinator)
        await again.async_start(schedule=False)
        await again.async_run("start")
        return again

    shown = ask(rec)
    await rec.async_run("start")
    clock.now += timedelta(hours=1)
    await rec.async_run("hourly")
    assert shown(yesterday).start == date(2026, 11, 28)
    # beta.8: installed (a restart), then the hourly runs of the night.
    monkeypatch.setattr(parse, "_number", _beta8_number)
    clock.now += timedelta(minutes=15)
    current = rec
    current = await restarted()
    shown = ask(current)
    frozen = shown(month).value
    for _ in range(13):
        clock.now = clock.now.replace(minute=20) + timedelta(hours=1)
        await current.async_run("hourly")
    ledger = current.ledgers["total_heat"]
    invalid = ledger.stats["answer_invalid_value"]
    assert invalid > 0
    assert shown(yesterday).start == date(2026, 11, 28)  # as observed at 06:00
    # Observed with beta.8: the month stood still at its known days. A path
    # that no longer answers with values (SUM16) has none for a period it
    # no longer covers; the counters stand in (none here).
    assert current.local_paths[HEAT.path][0] == "invalid"
    assert shown(month) is None
    missed = _hours_of(current, local(2026, 11, 29, 19), local(2026, 11, 30, 6))
    assert all(cell is None for cell in missed)
    # The fix.
    monkeypatch.undo()
    clock.now += timedelta(minutes=15)
    if restart:
        current = await restarted()
        shown = ask(current)
        assert any(query == {"sampleRate": "all"} for query in driver.requests)
    else:
        assert current.local_paths[HEAT.path][0] == "invalid"
        clock.now = clock.now.replace(minute=20) + timedelta(hours=1)
        await current.async_run("hourly")
        assert current.local_paths[HEAT.path][0] == "invalid"  # not read yet
        # A day after it failed (the first hourly run of beta.8, 19:20).
        clock.now = local(2026, 11, 30, 19) + timedelta(minutes=50)
        asked = len(driver.requests)
        await current.async_run("hourly")
        assert current.local_paths[HEAT.path][0] == "ok"
        assert {"sampleRate": "all"} in driver.requests[asked:]
    clock.now = clock.now.replace(minute=20) + timedelta(hours=1)
    await current.async_run("hourly")
    ledger = current.ledgers["total_heat"]
    assert ledger.stats["answer_invalid_value"] == invalid  # no new ones
    caught = _hours_of(current, local(2026, 11, 29), local(2026, 11, 30, 8))
    assert all(cell is not None and cell[0] == pytest.approx(3.52) for cell in caught)
    assert ledger.days["2026-11-29"][:2] == pytest.approx([84.48, 24])
    value = shown(yesterday)
    assert value.start == date(2026, 11, 29)
    assert value.value == pytest.approx(84.48)
    # Every day of November up to yesterday in full, and today's hours.
    assert shown(month).value > 29 * 84.48 > frozen
