"""Fail a test when Home Assistant reports a deprecated API of this integration.

Home Assistant only logs such a report for a custom integration (once per
place and run), so a test would pass while the call stops working in a later
release. ``tests/conftest.py`` runs every test with the guard
(``ha_deprecation_guard``): it forgets the earlier reports, so each test sees
its own, and fails the test when one concerns this integration. It listens
with a handler of its own and leaves the log capture of the test unchanged.

Home Assistant reports in several ways, and the guard reads each:

- the frame helper names the integration ("Detected that custom integration
  'bosch_buderus_heating' ..."); a report on another integration is left to
  it;
- a deprecated constant or alias names it too ("The deprecated constant X was
  used from bosch_buderus_heating");
- other lines say that something "will stop working in Home Assistant" and
  name no integration, for example a device info read like a dictionary
  while the frame helper is not set up (a test without Home Assistant), or
  the unit of a number entity. Such a line concerns this integration when it
  names it (the class of the entity) or when the code that called Home
  Assistant is the integration or one of its tests. Code of another package
  (a library, a test helper of Home Assistant) does not count.

Some reports come outside every test: Home Assistant 2026.11 and later
reports a climate or water heater class that provides a deprecated member
("... provides the deprecated _attr_temperature_unit ...") once, when the
class is defined, which is usually while pytest collects the test files that
import its module, or even earlier, when ``tests/conftest.py`` itself is
imported. ``tests/conftest.py`` therefore listens for the whole run as well
(``BETWEEN_TESTS``, from ``pytest_configure``) and, once the tests are
collected, looks at every class of the integration defined by then
(``defined_classes_with_deprecated_members``); a report from outside a test
fails the next test that runs, in every part of a parallel run.
"""

from __future__ import annotations

import logging
import os
import re
import sys
import sysconfig
from collections.abc import Iterator
from pathlib import Path

import homeassistant
import pytest
from homeassistant.components.climate import ClimateEntity
from homeassistant.components.water_heater import WaterHeaterEntity
from homeassistant.helpers import deprecation, frame

_DOMAIN = "bosch_buderus_heating"
_FRAME_LOGGER = "homeassistant.helpers.frame"
# The integration a report of the frame helper names.
_FRAME_REPORT = re.compile(r"\bintegration '([^']+)'")
# A deprecated constant, alias or function, and where it was used from.
_DEPRECATED_USE = re.compile(r"^The deprecated .+? was \w+(?: from (\w+))?\.")
_STOPS_WORKING = re.compile(r"stop working in Home Assistant", re.IGNORECASE)

_ROOT = Path(__file__).resolve().parents[2]
_OWN_CODE = tuple(
    f"{path}{os.sep}"
    for path in (_ROOT / "custom_components" / _DOMAIN, _ROOT / "tests")
)
# Frames passed over to reach the caller: this file, Home Assistant and the
# standard library (logging, threading, asyncio), but not the installed
# packages (in a virtual environment they lie below the standard library).
_PASSED = (
    "<",
    str(Path(__file__).resolve()),
    f"{Path(homeassistant.__file__).resolve().parent}{os.sep}",
)
_PATHS = sysconfig.get_paths()
_STANDARD_LIBRARY = tuple(
    {f"{Path(_PATHS[name]).resolve()}{os.sep}" for name in ("stdlib", "platstdlib")}
)
_INSTALLED = tuple(
    {f"{Path(_PATHS[name]).resolve()}{os.sep}" for name in ("purelib", "platlib")}
)


def _passed(name: str) -> bool:
    return name.startswith(_PASSED) or (
        name.startswith(_STANDARD_LIBRARY) and not name.startswith(_INSTALLED)
    )


def _called_by_own_code() -> bool:
    """The first caller outside Home Assistant is the integration or a test."""
    caller = sys._getframe(1)
    while caller is not None:
        name = caller.f_code.co_filename
        if not _passed(name):
            return name.startswith(_OWN_CODE)
        caller = caller.f_back
    return False


def concerns_this_integration(record: logging.LogRecord) -> bool:
    """A report of Home Assistant on a deprecated API that this integration
    or its tests use."""
    message = record.getMessage()
    if record.name == _FRAME_LOGGER and (named := _FRAME_REPORT.search(message)):
        return named[1] == _DOMAIN
    if used := _DEPRECATED_USE.match(message):
        if used[1] is not None:
            return used[1] == _DOMAIN
    elif not _STOPS_WORKING.search(message) and not (
        record.name == _FRAME_LOGGER and message.startswith("Detected code that")
    ):
        return False
    return _DOMAIN in message or _called_by_own_code()


class DeprecationReports(logging.Handler):
    """The reports of Home Assistant that concern this integration."""

    def __init__(self) -> None:
        super().__init__(logging.WARNING)
        self.messages: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        if concerns_this_integration(record):
            self.messages.append(record.getMessage()[:300])

    def check(self) -> None:
        if self.messages:
            pytest.fail(
                "Deprecated Home Assistant API used: " + " | ".join(self.messages)
            )


def _forget_earlier_reports() -> None:
    """Home Assistant reports a place once per run; each test sees its own."""
    frame._REPORTED_INTEGRATIONS.clear()
    # Deprecated entity members (Home Assistant 2026.11 and later).
    getattr(deprecation, "_REPORTED_DEPRECATED_ENTITY_USAGE", set()).clear()


class BetweenTests(DeprecationReports):
    """The reports from outside a test (collection, a fixture of a wider
    scope); the guard of the next test fails with them."""

    def __init__(self) -> None:
        super().__init__()
        # The guards running now (one per test, more when a test runs one).
        self.guards = 0

    def emit(self, record: logging.LogRecord) -> None:
        if not self.guards:
            super().emit(record)

    def take(self) -> list[str]:
        found, self.messages = self.messages, []
        return found


BETWEEN_TESTS = BetweenTests()


def _subclasses(base: type) -> set[type]:
    found = set(base.__subclasses__())
    for cls in list(found):
        found |= _subclasses(cls)
    return found


def own_class(cls: type) -> bool:
    """A class of a module of the integration (not one a test makes up)."""
    module = sys.modules.get(cls.__module__)
    return cls.__module__.startswith(f"custom_components.{_DOMAIN}.") and (
        getattr(module, cls.__name__, None) is cls
    )


def defined_classes_with_deprecated_members() -> list[str]:
    """The climate and water heater classes of the integration defined by now
    that provide a member Home Assistant deprecates (2026.11 and later; it
    serves such a class through the deprecated name, which stays in the
    class)."""
    member = getattr(deprecation, "_DeprecatedEntityMember", None)
    if member is None:
        return []
    found = []
    for base in (ClimateEntity, WaterHeaterEntity):
        names = {
            name for name, value in vars(base).items() if isinstance(value, member)
        }
        for cls in _subclasses(base):
            if not own_class(cls):
                continue
            found += [
                f"{cls.__module__}::{cls.__qualname__} provides the deprecated {name}"
                for name in sorted(names & set(vars(cls)))
            ]
    return sorted(found)


def check_the_collected_classes() -> None:
    """After the collection (pytest_collection_finish): the classes defined
    so far, also those imported before the guard listened."""
    BETWEEN_TESTS.messages += defined_classes_with_deprecated_members()


def guard_the_whole_run() -> None:
    """Listen for reports outside the tests from now on (pytest_configure)."""
    logger = logging.getLogger()
    if BETWEEN_TESTS not in logger.handlers:
        logger.addHandler(BETWEEN_TESTS)


def guarded_test() -> Iterator[DeprecationReports]:
    """The guard around one test: fails it at once when a report came from
    outside a test since the last guard; yields its reports, then fails the
    test when one concerns this integration."""
    between = BETWEEN_TESTS
    if earlier := between.take():
        pytest.fail(
            "Deprecated Home Assistant API used outside a test (while the tests"
            " were collected, for example when a class is defined, or in a"
            " fixture of a wider scope): " + " | ".join(earlier)
        )
    _forget_earlier_reports()
    reports = DeprecationReports()
    # Every logger: Home Assistant reports through the logger of the module
    # it reports from or of the module of the entity class.
    logger = logging.getLogger()
    logger.addHandler(reports)
    between.guards += 1
    try:
        yield reports
    finally:
        between.guards -= 1
        logger.removeHandler(reports)
    reports.check()
