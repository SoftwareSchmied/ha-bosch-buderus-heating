"""Every test runs with the guard against deprecated Home Assistant APIs.

Home Assistant only logs a deprecated call of a custom integration, so a test
would pass while the call stops working in a later release.
"""

from __future__ import annotations

import logging
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import ModuleType

import homeassistant
import pytest
from homeassistant.components.climate import ClimateEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers import deprecation, frame
from homeassistant.helpers import device_registry as dr

from tests.helpers import deprecation_guard
from tests.helpers.deprecation_guard import DeprecationReports, guarded_test

# Run from a file of the integration, as Home Assistant finds the caller.
_CALLER = "custom_components/bosch_buderus_heating/deprecated_call.py"
# Files of Home Assistant and of another package, for code run "from" them.
_HOME_ASSISTANT = str(Path(homeassistant.__file__).parent / "helpers" / "fake.py")
_OTHER_PACKAGE = str(Path(homeassistant.__file__).parents[1] / "other" / "fake.py")
_ROOT = Path(__file__).resolve().parents[1]
_INTEGRATION_FILE = str(
    _ROOT / "custom_components" / "bosch_buderus_heating" / "deprecated_call.py"
)
# The report of Home Assistant 2026.12 on a device info read like a
# dictionary when the frame helper is not set up (it names no integration).
_DEVICE_INFO_READ = (
    "Detected code that reads `DeviceInfo['model']`; read the attribute instead,"
    " which is deprecated as device infos are dataclasses. This will stop"
    " working in Home Assistant 2027.12"
)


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


def test_the_whole_run_is_guarded_outside_the_tests_as_well() -> None:
    """m21: pytest_configure listens for reports outside a test."""
    assert deprecation_guard.BETWEEN_TESTS in logging.getLogger().handlers
    # This test runs inside its guard: the run-wide guard leaves it alone.
    assert deprecation_guard.BETWEEN_TESTS.guards >= 1


def _outside_a_test(monkeypatch: pytest.MonkeyPatch) -> deprecation_guard.BetweenTests:
    """A run-wide guard of its own, as between two tests (no guard running)."""
    between = deprecation_guard.BetweenTests()
    monkeypatch.setattr(deprecation_guard, "BETWEEN_TESTS", between)
    return between


def test_a_report_outside_a_test_fails_the_next_test(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    between = _outside_a_test(monkeypatch)
    between.emit(
        _record(
            "Detected that custom integration 'bosch_buderus_heating' uses an old"
            " helper"
        )
    )
    between.emit(_record("Detected that custom integration 'other' uses it"))
    assert len(between.messages) == 1
    next_test = guarded_test()
    with pytest.raises(pytest.fail.Exception, match=r"outside a test.*an old helper"):
        next(next_test)
    # Reported once: the test after that one runs.
    assert between.messages == []
    later = guarded_test()
    next(later)
    assert between.guards == 1
    with pytest.raises(StopIteration):
        next(later)
    assert between.guards == 0


@pytest.mark.skipif(
    not hasattr(deprecation, "migrate_deprecated_entity_members"),
    reason="Home Assistant before 2026.11 has no deprecated entity members",
)
def test_a_class_that_provides_a_deprecated_member_is_noticed_while_collecting(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> None:
    """m21: Home Assistant reports such a class once, when it is defined
    (usually when a test file imports its module while pytest collects)."""
    between = _outside_a_test(monkeypatch)
    root = logging.getLogger()
    root.addHandler(between)
    try:

        class OldThermostat(ClimateEntity):
            __module__ = "custom_components.bosch_buderus_heating.old_thermostat"
            __qualname__ = "OldThermostat"
            _attr_temperature_unit = "°C"

    finally:
        root.removeHandler(between)
    # The guard of this test sees it too; it is wanted here.
    request.getfixturevalue("ha_deprecation_guard").messages.clear()
    assert len(between.messages) == 1
    expected = "OldThermostat provides the deprecated _attr_temperature_unit"
    assert expected in between.messages[0]
    # Defined before the guard listened (imported by tests/conftest.py): the
    # look at the classes after the collection finds it as well.
    module = ModuleType(OldThermostat.__module__)
    module.OldThermostat = OldThermostat  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, OldThermostat.__module__, module)
    assert deprecation_guard.defined_classes_with_deprecated_members() == [
        "custom_components.bosch_buderus_heating.old_thermostat::OldThermostat"
        " provides the deprecated _attr_temperature_unit"
    ]
    deprecation_guard.check_the_collected_classes()
    assert len(between.messages) == 2
    with pytest.raises(pytest.fail.Exception, match="OldThermostat"):
        next(guarded_test())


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


def _run_from(filename: str, source: str, **names: object) -> None:
    """Run code as if it were in the given file (Home Assistant looks at the
    files on the stack)."""
    exec(compile(source, filename, "exec"), {"logging": logging, **names})


def _report_of_home_assistant(logger: str, message: str) -> Callable[[], None]:
    """A function of Home Assistant that logs the report."""
    made: dict[str, Callable[[], None]] = {}
    _run_from(
        _HOME_ASSISTANT,
        "def report():\n    logging.getLogger(logger).warning(message)\n"
        "made['report'] = report",
        logger=logger,
        message=message,
        made=made,
    )
    return made["report"]


def _logged_by_home_assistant(logger: str, message: str) -> None:
    """Logged by Home Assistant in a thread of its own: no code of the
    integration or of a test is on the stack."""
    thread = threading.Thread(target=_report_of_home_assistant(logger, message))
    thread.start()
    thread.join()


def _reported(request: pytest.FixtureRequest, work: Callable[[], None]) -> list[str]:
    """What a guard reports for the work; the guard of this test forgets it."""
    guard = guarded_test()
    reports = next(guard)
    work()
    found = list(reports.messages)
    if found:
        with pytest.raises(pytest.fail.Exception, match="Deprecated Home Assistant"):
            next(guard)
    else:
        with pytest.raises(StopIteration):
            next(guard)
    request.getfixturevalue("ha_deprecation_guard").messages.clear()
    return found


def _use_deprecated_constant(filename: str) -> None:
    """A deprecated constant of a module, read from code in the file."""
    module = {
        "__name__": "homeassistant.fake_constants",
        "_DEPRECATED_OLD_NAME": deprecation.DeprecatedConstant(1, "NEW_NAME", "2099.1"),
    }
    _run_from(
        filename,
        "check(name, module)",
        check=deprecation.check_if_deprecated_constant,
        name="OLD_NAME",
        module=module,
    )


def test_a_deprecated_constant_read_by_the_integration_is_noticed(
    request: pytest.FixtureRequest,
) -> None:
    found = _reported(request, lambda: _use_deprecated_constant(_CALLER))
    assert len(found) == 1
    assert "OLD_NAME was used from bosch_buderus_heating" in found[0]


def test_a_deprecated_constant_read_by_another_integration_is_left_to_it(
    request: pytest.FixtureRequest,
) -> None:
    other = "custom_components/other_integration/deprecated_call.py"
    assert _reported(request, lambda: _use_deprecated_constant(other)) == []


def test_a_report_without_an_integration_counts_for_the_code_that_called(
    request: pytest.FixtureRequest,
) -> None:
    """Home Assistant reports a device info read like a dictionary without the
    frame helper (a test without Home Assistant) and names no integration."""
    logger = "homeassistant.helpers.device_registry"
    report = _report_of_home_assistant(logger, _DEVICE_INFO_READ)

    def called_from(filename: str) -> Callable[[], None]:
        return lambda: _run_from(filename, "report()", report=report)

    assert _reported(request, report) == [_DEVICE_INFO_READ]
    assert _reported(request, called_from(_INTEGRATION_FILE)) == [_DEVICE_INFO_READ]
    # Called by another package (a test helper of Home Assistant, a library):
    # not this integration.
    assert _reported(request, called_from(_OTHER_PACKAGE)) == []
    # Home Assistant on its own: nobody to blame.
    assert (
        _reported(request, lambda: _logged_by_home_assistant(logger, _DEVICE_INFO_READ))
        == []
    )


def test_a_line_that_the_integration_stops_working_names_it(
    request: pytest.FixtureRequest,
) -> None:
    """A logger line of Home Assistant itself, such as the unit of a number
    entity: it names the class of the entity."""
    line = (
        "Entity number.boost (<class '{}.number.BoostNumber'>) is using native"
        " unit of measurement 'h' which is not a valid unit for the device class"
        " ('temperature') it is using; expected one of ['°C', '°F', 'K']. This"
        " will stop working in Home Assistant 2027.5."
    )

    def log(module: str) -> Callable[[], None]:
        return lambda: _logged_by_home_assistant(
            "homeassistant.components.number", line.format(module)
        )

    found = _reported(request, log("custom_components.bosch_buderus_heating"))
    assert len(found) == 1
    assert "BoostNumber" in found[0]
    assert _reported(request, log("custom_components.other")) == []


def test_other_warnings_are_left_alone(request: pytest.FixtureRequest) -> None:
    def warn() -> None:
        logging.getLogger("custom_components.bosch_buderus_heating").warning(
            "The cloud did not answer"
        )
        logging.getLogger("homeassistant.helpers.frame").warning(
            "Detected that custom integration 'other' uses an old helper"
        )

    assert _reported(request, warn) == []


@pytest.mark.skipif(
    not hasattr(dr, "_report_deprecated_mapping_use"),
    reason="device infos are read like dictionaries without a report",
)
def test_a_device_info_read_like_a_dictionary_is_noticed(
    request: pytest.FixtureRequest,
) -> None:
    """The report of Home Assistant itself (2026.12 and later)."""
    info = dr.DeviceInfo(manufacturer="Bosch")
    found = _reported(request, lambda: info["manufacturer"])
    assert len(found) == 1
    assert "DeviceInfo['manufacturer']" in found[0]
