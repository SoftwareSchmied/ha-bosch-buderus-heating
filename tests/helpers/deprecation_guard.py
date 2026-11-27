"""Fail a test when Home Assistant reports a deprecated API of this integration.

Home Assistant only logs such a report for a custom integration (once per
place and run), so a test would pass while the call stops working in a later
release. ``tests/conftest.py`` runs every test with the guard
(``ha_deprecation_guard``): it forgets the earlier reports, so each test sees
its own, and fails the test when one names this integration. It listens with a
handler of its own and leaves the log capture of the test unchanged.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest
from homeassistant.helpers import frame

_FRAME_LOGGER = "homeassistant.helpers.frame"
_INTEGRATION = "integration 'bosch_buderus_heating'"


class DeprecationReports(logging.Handler):
    """The reports of Home Assistant that name this integration."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if _INTEGRATION in message:
            self.messages.append(message[:300])

    def check(self) -> None:
        if self.messages:
            pytest.fail(
                "Deprecated Home Assistant API used: " + " | ".join(self.messages)
            )


def guarded_test() -> Iterator[DeprecationReports]:
    """The guard around one test: yields its reports, then fails the test
    when one names this integration."""
    frame._REPORTED_INTEGRATIONS.clear()
    reports = DeprecationReports()
    logger = logging.getLogger(_FRAME_LOGGER)
    logger.addHandler(reports)
    try:
        yield reports
    finally:
        logger.removeHandler(reports)
    reports.check()
