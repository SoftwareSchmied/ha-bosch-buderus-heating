"""P53 / X145: a local answer with mostly invalid slots is logged once.

0.9.3-beta.8 rejected every number with decimals and took the whole ones,
so on a real plant its answers were mixed: some slots valid, most invalid.
Such an answer is no failed read (P41/X140 covers an answer without any
valid value) and is still taken with its valid slots; but when more than
half of its slots are invalid, a warning names the recording once per start
and the diagnostics show the share (``local_invalid_share``). Nothing
else changes. The answers are bytes through the real decoder; the runs are
the recordings manager's own.
"""

from __future__ import annotations

import logging
from datetime import date, timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.recordings import Period
from custom_components.bosch_buderus_heating.recordings.manager import (
    INVALID,
    LOCAL_FAILURES,
    MOSTLY_INVALID_SHARE,
    RecordingsManager,
    invalid_share,
)
from custom_components.bosch_buderus_heating.recordings.parse import (
    Parsed,
    Rate,
    Sample,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_p41_local_invalid_recordings import (
    COMPRESSOR,
    HEAT,
    PlantDriver,
    _hourly,
    _state,
)
from tests.test_recordings_core import local
from tests.test_recordings_manager import GW, Clock, key, manager


class MostlyDriver(PlantDriver):
    """``mostly``: two of three slots without a value (like decimals
    rejected next to whole numbers); the other modes as in P41."""

    def _y(self, name: str, value: float, index: int) -> float | None:
        if self.mode[name] == "mostly":
            return value if index % 3 == 0 else None
        return super()._y(name, value, index)


def _warnings(caplog: pytest.LogCaptureFixture) -> list[str]:
    return [
        message
        for record in caplog.records
        if record.levelno == logging.WARNING
        and "of its values not valid" in (message := record.getMessage())
    ]


def _share(rec: RecordingsManager, name: str = "total_heat") -> object:
    return rec.diagnostics()["series"][name].get("local_invalid_share")


# ------------------------------------------------------------- the share
def _samples(count: int) -> list[Sample]:
    return [Sample(Rate.HOUR, date(2026, 11, 29), 0, 1.0, 1.0)] * count


@pytest.mark.parametrize(
    ("samples", "issues", "expected"),
    [
        (0, {}, 0.0),  # an empty answer
        (4, {}, 0.0),
        (1, {"invalid_value": 3}, 0.75),
        (2, {"invalid_value": 2}, 0.5),  # half: not more than half
        (1, {"invalid_value": 2, "count_form": 1}, 0.5),  # every slot counts
        (0, {"count_form": 3}, 0.0),  # minute values: their own rule
        (3, {"unit_assumed_kwh": 1, "gap_with_value": 2}, 0.0),
    ],
)
def test_the_share_is_the_invalid_slots_of_all_slots(
    samples: int, issues: dict[str, int], expected: float
) -> None:
    parsed = Parsed(samples=_samples(samples))
    parsed.issues.update(issues)
    assert invalid_share(parsed) == pytest.approx(expected)


def test_the_bound_is_half_of_the_slots() -> None:
    assert MOSTLY_INVALID_SHARE == 0.5


# ------------------------------------------------- runs of the recordings
async def test_an_answer_with_mostly_invalid_slots_is_taken_and_logged_once(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Two of three slots invalid: the path stays ``ok``, its valid slots
    are taken, one warning per start names it and its share, and the
    diagnostics show the share while the answers stay like this."""
    clock = Clock(local(2026, 11, 30, 8) + timedelta(minutes=20))
    driver = MostlyDriver(clock)
    driver.mode["total_heat"] = "mostly"
    rec = await manager(hass, clock, [driver])
    rec.request(key("total_heat", Period.YESTERDAY))
    await rec.async_run("start")
    assert _state(rec, HEAT) == "ok"
    ledger = rec.ledgers["total_heat"]
    assert ledger.hours and ledger.stats["answer_invalid_value"] > 0
    assert rec.last_local_ok == clock.now.timestamp()
    assert "total_heat" in rec.available()
    warnings = _warnings(caplog)
    assert len(warnings) == 1
    assert "total_heat" in warnings[0] and "%" in warnings[0]
    share = _share(rec)
    assert isinstance(share, float) and MOSTLY_INVALID_SHARE < share < 1
    # The other recording answered fully: no share, no warning of its own.
    assert _state(rec, COMPRESSOR) == "ok"
    assert _share(rec, "total_compressor") is None

    for _ in range(LOCAL_FAILURES + 2):
        await _hourly(rec, clock)
    assert _state(rec, HEAT) == "ok"  # never a failed read
    assert len(_warnings(caplog)) == 1  # once, not every hour
    assert _share(rec) is not None

    # Valid again: the share leaves the diagnostics.
    driver.mode["total_heat"] = "ok"
    await _hourly(rec, clock)
    assert _share(rec) is None
    # Mostly invalid once more within the same start: no second warning.
    driver.mode["total_heat"] = "mostly"
    await _hourly(rec, clock)
    assert _share(rec) is not None
    assert len(_warnings(caplog)) == 1


async def test_an_answer_with_half_invalid_slots_or_less_is_not_logged(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """Every other slot invalid: taken and counted as before, no warning,
    no share in the diagnostics."""
    clock = Clock(local(2026, 11, 30, 8) + timedelta(minutes=20))
    driver = MostlyDriver(clock)
    driver.mode["total_heat"] = "mixed"
    rec = await manager(hass, clock, [driver])
    rec.request(key("total_heat", Period.YESTERDAY))
    await rec.async_run("start")
    for _ in range(2):
        await _hourly(rec, clock)
    assert _state(rec, HEAT) == "ok"
    assert rec.ledgers["total_heat"].stats["answer_invalid_value"] > 0
    assert not _warnings(caplog)
    assert _share(rec) is None


async def test_an_answer_without_any_valid_value_leaves_the_share(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """From mostly invalid to no valid value at all: the path fails as in
    P41 (``invalid``) and the share of the last answer taken goes."""
    clock = Clock(local(2026, 11, 30, 8) + timedelta(minutes=20))
    driver = MostlyDriver(clock)
    driver.mode["total_heat"] = "mostly"
    rec = await manager(hass, clock, [driver])
    rec.request(key("total_heat", Period.YESTERDAY))
    await rec.async_run("start")
    assert _share(rec) is not None
    driver.mode["total_heat"] = "invalid"
    for _ in range(LOCAL_FAILURES):
        await _hourly(rec, clock)
    assert _state(rec, HEAT) == INVALID
    assert _share(rec) is None
    assert len(_warnings(caplog)) == 1


@pytest.mark.parametrize(("valid", "invalid", "noted"), [(2, 2, False), (2, 3, True)])
async def test_exactly_half_invalid_is_not_noted(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    valid: int,
    invalid: int,
    noted: bool,
) -> None:
    """The bound: more than half of the slots, not half."""
    clock = Clock(local(2026, 11, 30, 8) + timedelta(minutes=20))
    rec = await manager(hass, clock, [MostlyDriver(clock)])
    parsed = Parsed(samples=_samples(valid))
    parsed.issues["invalid_value"] = invalid
    rec._note_mostly_invalid(HEAT, parsed)
    assert (HEAT.path in rec.mostly_invalid) is noted
    assert len(_warnings(caplog)) == int(noted)


async def test_the_warning_comes_again_once_after_a_start(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """The share is not stored: after a restart the start run reads the
    whole history, shows the share again and warns once more."""
    clock = Clock(local(2026, 11, 30, 8) + timedelta(minutes=20))
    entry = MockConfigEntry(domain=DOMAIN, data={})
    driver = MostlyDriver(clock)
    driver.mode["total_heat"] = "mostly"
    rec = await manager(hass, clock, [driver], entry=entry)
    coordinator = rec._test_coordinator
    rec.request(key("total_heat", Period.YESTERDAY))
    await rec.async_run("start")
    await _hourly(rec, clock)
    assert len(_warnings(caplog)) == 1

    clock.now += timedelta(minutes=15)
    await rec.async_close()
    again = RecordingsManager(hass, entry, GW, now=clock)
    again.attach(coordinator)
    await again.async_start(schedule=False)
    again.request(key("total_heat", Period.YESTERDAY))
    assert _share(again) is None  # not stored
    await again.async_run("start")
    assert _state(again, HEAT) == "ok"
    assert _share(again) is not None
    assert len(_warnings(caplog)) == 2
    await _hourly(again, clock)
    assert len(_warnings(caplog)) == 2
