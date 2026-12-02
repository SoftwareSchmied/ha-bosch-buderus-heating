"""P41 / X140: a local answer without any valid value is a failed read.

Before, a local recording whose every slot was invalid (``invalid_value``,
for example 0.9.3-beta.8 rejecting every number with decimals) counted as a
successful read: the path stayed ``ok``, no failure was counted and nothing
showed but values that stood still. Now such an answer counts as a failed
read (state ``invalid``, after ``LOCAL_FAILURES`` in a row when the path
answered before), keeps what was read, is logged once and is read again once
a day and once after every start. The answers are bytes through the real
decoder; the runs are the recordings manager's own.
"""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_api.decoder import decode_resource
from custom_components.bosch_buderus_heating.local_read import (
    ReadProblem,
    ReadResult,
    ReadState,
)
from custom_components.bosch_buderus_heating.recordings import Period
from custom_components.bosch_buderus_heating.recordings.manager import (
    INVALID,
    LOCAL_FAILURES,
    RECHECK_MISSING,
    RecordingsManager,
    without_value,
)
from custom_components.bosch_buderus_heating.recordings.parse import (
    Parsed,
    Rate,
    Sample,
)
from custom_components.bosch_buderus_heating.recordings.series import (
    BY_KEY,
    BY_PATH,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_p24_local_decimal_recordings import CONTEXT, _group, _midnight
from tests.test_recordings_core import Z, local
from tests.test_recordings_manager import GW, Clock, key, manager

HEAT = BY_KEY["total_heat"]
COMPRESSOR = BY_KEY["total_compressor"]
VALUE = {"total_heat": 3.52, "total_compressor": 0.88}


def _body(path: str, groups: list[dict[str, Any]]) -> bytes:
    return json.dumps(
        {
            "id": path,
            "type": "yRecordingExtended",
            "writeable": 0,
            "recordable": 0,
            "recordedResource": {"id": "/heatSources/x", "uri": "https://192.0.2.1/x"},
            "recordingType": "actual",
            "unitOfMeasure": "kWh",
            "values": groups,
        }
    ).encode()


class PlantDriver:
    """The local source: per series ``ok`` (every slot a number),
    ``invalid`` (every slot without a value, ``y`` null) or ``mixed``
    (every other hour without a value); other paths answer 404."""

    def __init__(self, clock: Clock) -> None:
        self.clock = clock
        self.mode = dict.fromkeys(VALUE, "ok")
        self.requests: list[tuple[str, dict[str, str]]] = []

    def asked(self, series: Any) -> list[dict[str, str]]:
        return [query for path, query in self.requests if path == series.path]

    def _y(self, name: str, value: float, index: int) -> float | None:
        mode = self.mode[name]
        if mode == "invalid" or (mode == "mixed" and index % 2):
            return None
        return value

    async def read_explicit(self, request):
        self.requests.append((request.path, dict(request.query)))
        series = BY_PATH[request.path]
        if series.key not in VALUE:
            return ReadResult(request, ReadState.PATH_ERROR, 404, ReadProblem.NOT_FOUND)
        name, value = series.key, VALUE[series.key]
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
                    [
                        (self._y(name, round(value * 24, 2), index), 24)
                        for index in range(count)
                    ],
                )
            )
            start = _midnight(now.date() - timedelta(days=5))
        else:
            start = _midnight(date.fromisoformat(query["startDate"]))
        elapsed = int((current - start).total_seconds() // 3600) + 1
        groups.append(
            _group(
                "PT1H",
                start,
                current,
                [(self._y(name, value, index), 1) for index in range(elapsed)],
            )
        )
        observation = decode_resource(
            request,
            _body(request.path, groups),
            context=CONTEXT,
            observed_at=self.clock(),
            observed_monotonic=1.0,
        )
        return ReadResult(request, ReadState.SUCCESS, 200, observation=observation)


def _state(rec: RecordingsManager, series: Any) -> str | None:
    known = rec.local_paths.get(series.path)
    return known[0] if known else None


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        message
        for record in caplog.records
        if record.levelno == logging.WARNING
        and "without a valid value" in (message := record.getMessage())
    ]


async def _hourly(rec: RecordingsManager, clock: Clock) -> None:
    clock.now = clock.now.replace(minute=20) + timedelta(hours=1)
    await rec.async_run("hourly")


# ------------------------------------------------------------- the check
def _sample(c: float = 1.0) -> Sample:
    return Sample(Rate.HOUR, date(2026, 11, 29), 0, 1.0, c)


@pytest.mark.parametrize(
    ("samples", "issues", "expected"),
    [
        ([], {"invalid_value": 3}, True),
        ([], {"invalid_value": 1, "count_form": 2}, True),
        ([_sample()], {"invalid_value": 3}, False),  # some values are valid
        ([_sample(0.0)], {"invalid_value": 3}, False),  # a gap is a valid slot
        ([], {}, False),  # an empty answer: nothing recorded yet
        ([], {"count_form": 4}, False),  # minute values: their own rule
        ([], {"unit_assumed_kwh": 1}, False),
    ],
)
def test_an_answer_without_value_is_one_with_only_invalid_slots(
    samples: list[Sample], issues: dict[str, int], expected: bool
) -> None:
    parsed = Parsed(samples=list(samples))
    parsed.issues.update(issues)
    assert without_value(parsed) is expected


# ------------------------------------------------- runs of the recordings
async def test_a_path_that_answered_fails_after_answers_without_value(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """The path answered; then its answers hold no valid value: after
    ``LOCAL_FAILURES`` such answers it is failing (``invalid``), logged
    once, keeps its values and entities and is read once a day only."""
    clock = Clock(local(2026, 11, 30, 8) + timedelta(minutes=20))
    driver = PlantDriver(clock)
    rec = await manager(hass, clock, [driver])
    yesterday = key("total_heat", Period.YESTERDAY)
    rec.request(yesterday)
    await rec.async_run("start")
    await _hourly(rec, clock)  # yesterday needs a second read (rule 5)
    assert _state(rec, HEAT) == "ok"
    spec = next(spec for spec in rec.specs() if spec.key == yesterday)
    before = rec.shown(spec)
    assert before is not None and before.value == pytest.approx(84.48)
    kept_ok = rec.last_local_ok
    hours_known = len(rec.ledgers["total_heat"].hours)

    driver.mode["total_heat"] = "invalid"
    for _ in range(LOCAL_FAILURES - 1):
        await _hourly(rec, clock)
        assert _state(rec, HEAT) == "ok"  # one failure is no failing path yet
    assert not _warnings(caplog)
    await _hourly(rec, clock)
    assert _state(rec, HEAT) == INVALID
    assert len(_warnings(caplog)) == 1
    assert "total_heat" in _warnings(caplog)[0]
    # Nothing was taken from these answers, nothing counts as a local read.
    ledger = rec.ledgers["total_heat"]
    assert len(ledger.hours) == hours_known
    assert ledger.stats["answer_invalid_value"] > 0
    assert rec.last_local_ok == kept_ok
    assert "total_heat" in rec.available()
    assert rec.shown(spec).value == pytest.approx(before.value)
    diagnostics = rec.diagnostics()["series"]["total_heat"]
    assert diagnostics["local"] == INVALID
    assert diagnostics["events"]["answer_invalid_value"] > 0
    # The run itself was the local access's (no fallback to the cloud).
    assert rec.runs[-1]["source"] == "local"

    # Read again once a day only, not in every hourly run.
    asked = len(driver.asked(HEAT))
    for _ in range(3):
        await _hourly(rec, clock)
    assert len(driver.asked(HEAT)) == asked
    clock.now += RECHECK_MISSING
    await _hourly(rec, clock)
    assert len(driver.asked(HEAT)) == asked + 1
    assert driver.asked(HEAT)[-1] == {"sampleRate": "all"}  # its history again
    assert _state(rec, HEAT) == INVALID
    assert len(_warnings(caplog)) == 1  # logged once, not every day

    # Valid again: the path answers and is read every hour once more.
    driver.mode["total_heat"] = "ok"
    clock.now += RECHECK_MISSING
    await _hourly(rec, clock)
    assert _state(rec, HEAT) == "ok"
    assert rec.last_local_ok == clock.now.timestamp()
    asked = len(driver.asked(HEAT))
    await _hourly(rec, clock)
    assert len(driver.asked(HEAT)) == asked + 1


async def test_a_path_that_never_answered_fails_at_once_without_entities(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """A path whose first answer holds no valid value: failing at once,
    no series and so no entities from it, the other paths as usual."""
    clock = Clock(local(2026, 11, 30, 8) + timedelta(minutes=20))
    driver = PlantDriver(clock)
    driver.mode["total_compressor"] = "invalid"
    rec = await manager(hass, clock, [driver])
    await rec.async_run("start")
    assert _state(rec, COMPRESSOR) == INVALID
    assert "total_compressor" not in rec.ledgers
    assert "total_compressor" not in rec.available()
    assert _state(rec, HEAT) == "ok" and "total_heat" in rec.available()
    assert rec.last_local_ok == clock.now.timestamp()  # another path answered
    assert len(_warnings(caplog)) == 1
    assert rec.diagnostics()["series"]["total_compressor"]["local"] == INVALID


async def test_an_answer_with_some_valid_values_stays_a_recording(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Some slots invalid, others valid: taken as before, the invalid ones
    counted (``answer_invalid_value``), no failure."""
    clock = Clock(local(2026, 11, 30, 8) + timedelta(minutes=20))
    driver = PlantDriver(clock)
    driver.mode["total_heat"] = "mixed"
    rec = await manager(hass, clock, [driver])
    rec.request(key("total_heat", Period.YESTERDAY))
    await rec.async_run("start")
    for _ in range(LOCAL_FAILURES + 1):
        await _hourly(rec, clock)
    assert _state(rec, HEAT) == "ok"
    ledger = rec.ledgers["total_heat"]
    assert ledger.stats["answer_invalid_value"] > 0
    assert ledger.hours
    assert not _warnings(caplog)


@pytest.mark.parametrize("fixed", [True, False], ids=["fixed", "still_invalid"])
async def test_a_failing_path_without_value_is_read_again_after_a_start(
    hass: HomeAssistant, fixed: bool
) -> None:
    """The state is kept over a restart; the start run reads the path once
    with its whole history (an update may have fixed the reading), and
    afterwards, still without a value, once a day again."""
    clock = Clock(local(2026, 11, 29, 17) + timedelta(minutes=20))
    entry = MockConfigEntry(domain=DOMAIN, data={})
    driver = PlantDriver(clock)
    rec = await manager(hass, clock, [driver], entry=entry)
    coordinator = rec._test_coordinator
    yesterday = key("total_heat", Period.YESTERDAY)
    rec.request(yesterday)
    await rec.async_run("start")
    driver.mode["total_heat"] = "invalid"
    for _ in range(LOCAL_FAILURES):
        await _hourly(rec, clock)
    assert _state(rec, HEAT) == INVALID
    for _ in range(12):
        await _hourly(rec, clock)
    missed_from = local(2026, 11, 29, 19)

    if fixed:
        driver.mode["total_heat"] = "ok"
    clock.now += timedelta(minutes=15)
    await rec.async_close()
    again = RecordingsManager(hass, entry, GW, now=clock)
    again.attach(coordinator)
    await again.async_start(schedule=False)
    again.request(yesterday)
    assert _state(again, HEAT) == INVALID  # stored
    asked = len(driver.asked(HEAT))
    await again.async_run("start")
    assert driver.asked(HEAT)[asked:] == [{"sampleRate": "all"}]
    if fixed:
        assert _state(again, HEAT) == "ok"
        ledger = again.ledgers["total_heat"]
        start = int(missed_from.timestamp())
        end = int(clock.now.replace(minute=0).timestamp()) - 3600
        cells = [ledger.hours.get(str(moment)) for moment in range(start, end, 3600)]
        assert cells and all(
            cell is not None and cell[0] == pytest.approx(3.52) for cell in cells
        )
        return
    assert _state(again, HEAT) == INVALID
    asked = len(driver.asked(HEAT))
    for _ in range(3):
        await _hourly(again, clock)
    assert len(driver.asked(HEAT)) == asked
    clock.now += RECHECK_MISSING
    await _hourly(again, clock)
    assert len(driver.asked(HEAT)) == asked + 1


@pytest.mark.parametrize("stop", ["busy", "unreachable"])
async def test_a_failing_path_is_read_after_a_start_run_that_did_not_reach_it(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch, stop: str
) -> None:
    """Frage 25: the start run does not read the failing path (the local
    access is busy for it, or the run ends at another path the gateway does
    not answer): the next run reads it, not only a day later."""
    from custom_components.bosch_buderus_heating.recordings import (
        manager as module,
    )

    monkeypatch.setattr(module, "BUSY_RETRY_SECONDS", 0)
    clock = Clock(local(2026, 11, 29, 17) + timedelta(minutes=20))
    entry = MockConfigEntry(domain=DOMAIN, data={})
    driver = PlantDriver(clock)
    rec = await manager(hass, clock, [driver], entry=entry)
    coordinator = rec._test_coordinator
    yesterday = key("total_heat", Period.YESTERDAY)
    rec.request(yesterday)
    await rec.async_run("start")
    driver.mode["total_heat"] = "invalid"
    for _ in range(LOCAL_FAILURES):
        await _hourly(rec, clock)
    assert _state(rec, HEAT) == INVALID
    await rec.async_close()

    # After the restart the gateway does not answer the path in the start run.
    read = driver.read_explicit
    blocked = {"on": True}

    async def held(request):
        if blocked["on"] and request.path == HEAT.path:
            driver.requests.append((request.path, dict(request.query)))
            if stop == "busy":
                return ReadResult(request, ReadState.DEFERRED, problem=ReadProblem.BUSY)
            return None  # no answer: the run ends here
        return await read(request)

    driver.read_explicit = held
    clock.now += timedelta(minutes=15)
    again = RecordingsManager(hass, entry, GW, now=clock)
    again.attach(coordinator)
    await again.async_start(schedule=False)
    again.request(yesterday)
    await again.async_run("start")
    assert _state(again, HEAT) == INVALID
    blocked["on"] = False
    driver.mode["total_heat"] = "ok"
    asked = len(driver.asked(HEAT))
    await _hourly(again, clock)
    assert driver.asked(HEAT)[asked:] == [{"sampleRate": "all"}]
    assert _state(again, HEAT) == "ok"
