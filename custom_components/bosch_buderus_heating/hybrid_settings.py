"""Hybrid plants: the bivalence point and the energy price reminder (R-03, R-04).

Pure data without Home Assistant imports, like ``hybrid_controls``.

- The bivalence point (``/heatSources/hybrid/bivalentSetpoint``) is a
  number, a configuration entity disabled by default, only where the plant
  reports it as writable with both limits; the step is the reported one,
  else 0.5. The apps only show it.
- The energy price reminder: a switch for ``reminderEnable`` (exactly
  ``on``/``off`` advertised) and a date for ``reminderDate`` (text
  ``yyyy-MM-dd``), both disabled by default, only where the plant reports
  them as writable. Like the apps, the date is at the earliest tomorrow, the
  reminder is switched on only with such a date set (set the date first,
  then switch it on), and switching it off is always possible. After either
  change both are read again. The display rule of the date as a reading
  stays (``hybrid_controls.reminder_date_shown``).

Expected, untested on a real installation.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import date
from typing import Final

from .hybrid_controls import REMINDER_DATE_PATH, REMINDER_ENABLE_PATH
from .pointt import Resource
from .pointt.models import JsonScalar
from .write_policies import EnumWritePolicy, NumberWritePolicy

BIVALENCE_PATH: Final = "/heatSources/hybrid/bivalentSetpoint"
BIVALENCE_KEY: Final = "hybrid_bivalence_point"
REMINDER_SWITCH_KEY: Final = "hybrid_price_reminder"
REMINDER_DATE_KEY: Final = "hybrid_price_reminder_date"
# The refusals (translation keys of the message).
DATE_REQUIRED: Final = "hybrid_reminder_date_required"
DATE_TOO_EARLY: Final = "hybrid_reminder_date_too_early"
_DATE: Final = re.compile(r"^(\d{4})-(\d{2})-(\d{2})$")

BIVALENCE_POLICY: Final = NumberWritePolicy(
    r"^/heatSources/hybrid/bivalentSetpoint$",
    "C",
    0.5,
    enabled_by_default=False,
    live_step=True,
)


def reminder_date(value: object) -> date | None:
    """A date written as ``yyyy-MM-dd``; None for no date (empty,
    0000-00-00) or anything else."""
    if not isinstance(value, str):
        return None
    match = _DATE.fullmatch(value.strip())
    if match is None:
        return None
    try:
        return date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return None


def date_refusal(value: date, today: date) -> str | None:
    """Why a reminder date may not be written: before tomorrow."""
    return DATE_TOO_EARLY if value <= today else None


def switch_on_refusal(date_reading: Resource | None, today: date) -> str | None:
    """Why the reminder may not be switched on: no date of tomorrow or later
    set."""
    found = reminder_date(date_reading.value) if date_reading is not None else None
    if found is None or found <= today:
        return DATE_REQUIRED
    return None


def _today() -> date:
    from homeassistant.util import dt as dt_util

    return dt_util.now().date()


def _check(
    resource: Resource, value: JsonScalar, related: Mapping[str, Resource]
) -> str | None:
    """The rule of a write of the switch: off always; on only with a date of
    tomorrow or later among the current readings."""
    if value != "on":
        return None
    return switch_on_refusal(related.get(REMINDER_DATE_PATH), _today())


REMINDER_SWITCH_POLICY: Final = EnumWritePolicy(
    r"^/heatSources/hybrid/reminderEnable$",
    frozenset({"stringValue"}),
    frozenset({"on", "off"}),
    known_only=True,
    options_rule="exact",
    on_value="on",
    off_value="off",
    enabled_by_default=False,
    value_check=_check,
)
ENUM_POLICIES: Final = (REMINDER_SWITCH_POLICY,)
NUMBER_POLICIES: Final = (BIVALENCE_POLICY,)
# R-04: after a change of one, the other is read again.
FOLLOW_UP: Final[Mapping[str, tuple[str, ...]]] = {
    REMINDER_ENABLE_PATH: (REMINDER_DATE_PATH,),
    REMINDER_DATE_PATH: (REMINDER_ENABLE_PATH,),
}


def switch_key(policy: object) -> str | None:
    """The translation key of the reminder switch, else None."""
    return REMINDER_SWITCH_KEY if policy is REMINDER_SWITCH_POLICY else None


def date_offered(resource: Resource | None) -> bool:
    """The reminder date as a control: a writable text."""
    return (
        resource is not None
        and resource.path == REMINDER_DATE_PATH
        and resource.metadata.writable
        and resource.metadata.resource_type == "stringValue"
    )
