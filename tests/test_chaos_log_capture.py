"""The log capture of pytest during long chaos runs.

pytest keeps every log record of a test until it ends. A stateful run sets
the plant up and removes it hundreds of times, and Home Assistant's recorder
logs every SQL statement with its parameters in tests; the runs over random
answers log every debug line with its traceback. The capture alone made a
test worker grow by gigabytes until the system ended it. A run keeps only
its last records and hands them to pytest when it fails; the checks of a run
still see every record.
"""

from __future__ import annotations

import logging

import pytest
from _pytest.logging import LogCaptureHandler

from tests.helpers.chaos_coordinator import LogWatch, run_machine
from tests.helpers.chaos_external import LOGGER as INTEGRATION
from tests.helpers.chaos_external import captured_logs
from tests.helpers.chaos_logs import KEPT_LOG_RECORDS, bounded_log_capture

pytestmark = pytest.mark.chaos

LOGGER = logging.getLogger("tests.chaos_log_capture")
RECORDS = 3 * KEPT_LOG_RECORDS


def _captured(name: str = LOGGER.name) -> list[list[str]]:
    """The messages each capture handler of pytest holds (caplog, report)."""
    return [
        [record.getMessage() for record in handler.records if record.name == name]
        for handler in logging.getLogger().handlers
        if isinstance(handler, LogCaptureHandler)
    ]


def _log_many(prefix: str = "record") -> None:
    for number in range(RECORDS):
        LOGGER.warning("%s %s", prefix, number)


def _last(prefix: str = "record") -> list[str]:
    return [
        f"{prefix} {number}" for number in range(RECORDS - KEPT_LOG_RECORDS, RECORDS)
    ]


async def test_a_long_run_leaves_no_records_in_the_capture_of_pytest(
    hass, caplog
) -> None:
    await run_machine(hass, _log_many)

    assert _captured() == [[], []]  # caplog and the report
    assert "record" not in caplog.text


async def test_a_failing_run_reports_its_last_records(hass, caplog) -> None:
    LOGGER.warning("before the run")

    def run() -> None:
        _log_many()
        raise AssertionError("the run failed")

    with pytest.raises(AssertionError, match="the run failed"):
        await run_machine(hass, run)

    assert _captured() == [["before the run", *_last()]] * 2
    assert f"record {RECORDS - 1}" in caplog.text
    assert f"record {RECORDS - KEPT_LOG_RECORDS - 1}\n" not in caplog.text


async def test_the_checks_of_a_run_still_see_every_record(hass, caplog) -> None:
    watch = LogWatch()

    def run() -> None:
        with watch.watching():
            _log_many()
            LOGGER.error("an error")

    await run_machine(hass, run)

    assert watch.lines() == [f"ERROR {LOGGER.name}: an error"]
    assert _captured() == [[], []]


async def test_the_capture_takes_records_again_after_a_run(hass, caplog) -> None:
    handlers = list(logging.getLogger().handlers)
    await run_machine(hass, _log_many)
    LOGGER.warning("after the run")

    assert _captured() == [["after the run"]] * 2
    # Nothing of the run stays on the logging of the test.
    assert logging.getLogger().handlers == handlers


def test_the_last_failing_example_replaces_the_records_of_an_earlier_one(
    caplog,
) -> None:
    """Hypothesis runs many failing examples while it shrinks one: the
    capture holds the records of the last only."""
    for example in ("first", "second"):
        with pytest.raises(AssertionError), bounded_log_capture(replace=True):
            _log_many(example)
            raise AssertionError(example)

    assert _captured() == [_last("second")] * 2


def test_an_example_that_passes_leaves_the_records_of_a_failing_one(caplog) -> None:
    with pytest.raises(AssertionError), bounded_log_capture(replace=True):
        _log_many("failed")
        raise AssertionError("failed")
    with bounded_log_capture(replace=True):
        _log_many("passed")

    assert _captured() == [_last("failed")] * 2


def test_a_failing_example_over_random_answers_shows_only_its_own_lines(
    caplog,
) -> None:
    """The runs over random answers capture one example at a time: of the
    examples that failed, the report shows the lines of the last."""
    logger = logging.getLogger(f"{INTEGRATION}.chaos_log_capture")
    for example in ("first", "second"):
        with pytest.raises(AssertionError), captured_logs():
            for number in range(RECORDS):
                logger.debug("%s %s", example, number)
            raise AssertionError(example)

    assert _captured(logger.name) == [_last("second")] * 2


def test_the_debug_lines_of_an_example_stay_out_of_the_capture(caplog) -> None:
    """The runs over random answers log the integration at debug level, one
    example at a time; they still see every line of the example."""
    logger = logging.getLogger(f"{INTEGRATION}.chaos_log_capture")
    with captured_logs() as records:
        for number in range(RECORDS):
            logger.debug("line %s", number)

    assert len(records) == RECORDS
    assert _captured(logger.name) == [[], []]
