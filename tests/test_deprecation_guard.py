"""Every test runs with the guard against deprecated Home Assistant APIs.

Home Assistant only logs a deprecated call of a custom integration, so a test
would pass while the call stops working in a later release.
"""

from __future__ import annotations

import logging

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import frame

from tests.helpers.deprecation_guard import DeprecationReports, guarded_test

# Run from a file of the integration, as Home Assistant finds the caller.
_CALLER = "custom_components/bosch_buderus_heating/deprecated_call.py"


def _call_from_the_integration(what: str) -> None:
    code = compile(
        f"report_usage({what!r}, breaks_in_ha_version='2099.1')", _CALLER, "exec"
    )
    exec(code, {"report_usage": frame.report_usage})


def test_a_test_that_does_not_ask_for_it_has_the_guard(
    request: pytest.FixtureRequest,
) -> None:
    assert "ha_deprecation_guard" in request.fixturenames


async def test_a_deprecated_call_in_any_test_module_is_noticed(
    hass: HomeAssistant, request: pytest.FixtureRequest
) -> None:
    reports = request.getfixturevalue("ha_deprecation_guard")
    assert isinstance(reports, DeprecationReports)
    _call_from_the_integration("uses an old helper")
    assert len(reports.messages) == 1
    assert "uses an old helper" in reports.messages[0]
    # Home Assistant reports a place once per run; the guard of the next
    # test forgets the earlier reports, notices the same call again and
    # fails that test.
    next_test = guarded_test()
    again = next(next_test)
    _call_from_the_integration("uses an old helper")
    assert len(again.messages) == 1
    with pytest.raises(pytest.fail.Exception, match="uses an old helper"):
        next(next_test)
    # The reports were wanted here; the guard ends this test without them.
    reports.messages.clear()


def test_reports_of_other_integrations_are_left_to_them() -> None:
    reports = DeprecationReports()
    reports.emit(_record("Detected that custom integration 'other' uses an old helper"))
    reports.check()
    assert reports.messages == []
    reports.emit(
        _record(
            "Detected that custom integration 'bosch_buderus_heating' uses an old"
            " helper"
        )
    )
    with pytest.raises(pytest.fail.Exception, match="Deprecated Home Assistant API"):
        reports.check()


def _record(message: str) -> logging.LogRecord:
    return logging.LogRecord(
        "homeassistant.helpers.frame", logging.WARNING, __file__, 1, message, (), None
    )
