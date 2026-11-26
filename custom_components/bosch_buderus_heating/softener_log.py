"""P17.4: the regeneration log of a water softener (``regeneration/log``).

The softener lists its recent regenerations under
``/swCircuits/<circuit>/regeneration/log``. Only a list of texts is read; the
form of an entry is known from demonstration data only (ten local times such
as ``2026-01-15T02:00:00``, without a time zone), so the parser is tolerant
and defensive:

* an entry is a date (``YYYY-MM-DD``) or a date with a time
  (``YYYY-MM-DDThh:mm`` or ``...:ss``, a fraction is ignored), with or without
  a time zone (``Z`` or ``+hh:mm``);
* a time without a zone is read in the time zone of the gateway
  (``/gateway/tzInfo/timeZone``, where read), else in the one of Home
  Assistant; a date alone counts as midnight there;
* entries more than a day in the future and entries that cannot be read are
  dropped; nothing usable leaves no time.

Diagnostics get only the form (counts and the kind of entries), never a time.
Pure logic without Home Assistant imports. Expected, untested on a real
softener.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone, tzinfo
from typing import Final

from .pointt import Resource

SOFTENER_LOG_SUFFIX: Final = "regeneration/log"
_LOG_PATH: Final = re.compile(r"/swCircuits/(?!list/)[^/]+/regeneration/log")
# The attribute keeps at most a month of daily regenerations.
MAX_ENTRIES: Final = 31
FUTURE_TOLERANCE: Final = timedelta(days=1)
_ENTRY: Final = re.compile(
    r"(?P<year>\d{4})-(?P<month>\d{2})-(?P<day>\d{2})"
    r"(?:[T ](?P<hour>\d{2}):(?P<minute>\d{2})(?::(?P<second>\d{2})(?:\.\d{1,9})?)?"
    r"(?P<zone>Z|[+-]\d{2}:?\d{2})?)?"
)

# The forms of the entries, as diagnostics name them.
FORM_NONE: Final = "none"
FORM_DATE: Final = "date"
FORM_LOCAL_TIME: Final = "local_time"
FORM_ZONED_TIME: Final = "zoned_time"
FORM_MIXED: Final = "mixed"
FORM_UNSUPPORTED: Final = "unsupported"


@dataclass(frozen=True, slots=True)
class RegenerationLog:
    """The usable entries (newest first) and the form of the list."""

    entries: tuple[datetime, ...]
    read: int
    discarded: int
    form: str

    @property
    def last(self) -> datetime | None:
        return self.entries[0] if self.entries else None


def is_softener_log_path(path: str) -> bool:
    """Whether a path is the regeneration log of a softener circuit."""
    return _LOG_PATH.fullmatch(path) is not None


def _zone(text: str) -> tzinfo:
    if text == "Z":
        return UTC
    sign = -1 if text[0] == "-" else 1
    digits = text[1:].replace(":", "")
    return timezone(sign * timedelta(hours=int(digits[:2]), minutes=int(digits[2:])))


def parse_entry(text: object, local: tzinfo) -> tuple[datetime, str] | None:
    """One entry as an aware time and its form, or None."""
    if not isinstance(text, str):
        return None
    match = _ENTRY.fullmatch(text.strip())
    if match is None:
        return None
    parts = match.groupdict()
    try:
        if parts["hour"] is None:
            return (
                datetime(
                    int(parts["year"]),
                    int(parts["month"]),
                    int(parts["day"]),
                    tzinfo=local,
                ),
                FORM_DATE,
            )
        zone = parts["zone"]
        return (
            datetime(
                int(parts["year"]),
                int(parts["month"]),
                int(parts["day"]),
                int(parts["hour"]),
                int(parts["minute"]),
                int(parts["second"] or 0),
                tzinfo=_zone(zone) if zone else local,
            ),
            FORM_ZONED_TIME if zone else FORM_LOCAL_TIME,
        )
    except ValueError:
        # A day or an hour out of range.
        return None


def parse_log(
    resource: Resource | None, local: tzinfo, now: datetime
) -> RegenerationLog:
    """The regeneration log of a reading: only a list of texts counts."""
    if resource is None or not resource.has_values:
        form = FORM_UNSUPPORTED if resource is not None else FORM_NONE
        return RegenerationLog((), 0, 0, form)
    found: set[datetime] = set()
    forms: set[str] = set()
    discarded = 0
    latest = now + FUTURE_TOLERANCE
    for item in resource.values:
        parsed = parse_entry(item, local)
        if parsed is None or parsed[0] > latest:
            discarded += 1
            continue
        found.add(parsed[0])
        forms.add(parsed[1])
    entries = tuple(sorted(found, reverse=True))[:MAX_ENTRIES]
    form = (
        FORM_NONE if not forms else next(iter(forms)) if len(forms) == 1 else FORM_MIXED
    )
    return RegenerationLog(entries, len(resource.values), discarded, form)


def log_diagnostics(resource: Resource) -> dict[str, object]:
    """The form of a log without any time: counts and the kind of entries."""
    log = parse_log(resource, UTC, datetime.now(UTC))
    return {
        "entries_read": log.read,
        "entries_usable": len(log.entries),
        "entries_discarded": log.discarded,
        "form": log.form,
        "physical_device_verified": False,
    }
