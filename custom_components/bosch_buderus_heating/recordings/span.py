"""The recordings of the Open Web API: the span form (plan 3.11, OA-5b).

The Open Web API answers a recording only to the sample rate with a span of
days (``PT1H`` at most seven days, both days included, the day boundaries in
the plant's local time) or without a date the whole history (``P1D``). Each
recording is its own request (never in a bulk query), at most a few a day: a
series not known yet is read once as days over its whole history, then once a
day the hours from the first day not final within the last seven days up to
yesterday.

Its answer has the form of the local data port (``yRecordingExtended`` with
groups per sample rate), so it is read as the local answers are; a slot or
group that is no number stays out as there (tolerant like the apps).

Only the series the folders under ``/recordings`` list are read (the
discovery keeps them in the inventory): nothing is guessed (the electricity
of a heat pump answers 404, Phase 0, PA6).

A coarser answer only fills gaps (M-44): a day or month the ledger holds with
a count already keeps its finer value, and an hour without a count never
clears a known hour.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any

from ..local_api.models import (
    DataIssue,
    Recording,
    RecordingGroup,
    RecordingSample,
    ResourceReference,
)
from ..local_api.schema import iso_datetime
from ..open_web_api.discovery import recording_series
from ..pointt.models import Resource
from ..read_plan import RecordingAccess
from .ledger import Ledger
from .parse import Parsed, Rate

SPAN_TYPE = "yRecordingExtended"
# The day form without a date: the whole history.
HISTORY_RATE = "P1D"
HOUR_RATE = "PT1H"
# The mark of a series whose whole history was read (``cloud_done``).
HISTORY_DONE = "history"


def offered_series(
    resources: Mapping[str, Resource], paths: Iterable[str]
) -> frozenset[str]:
    """The known series the plant's folders under /recordings list."""
    return recording_series(resources, frozenset(paths))


def daily_run_at(today: date, zone: tzinfo, access: RecordingAccess) -> datetime:
    """When the recordings of a day are read: the access's hour and minute
    in the plant's local time (the run hour of an hourly access: midnight)."""
    clock = time(access.run_hour or 0, access.run_minute)
    return datetime.combine(today, clock, zone)


def span_days(
    ledger: Ledger | None,
    today: date,
    hour_days: int,
    zone: tzinfo,
    *,
    hours: bool = False,
) -> tuple[date, date] | None:
    """The days whose hours are read: from the first day within the last
    ``hour_days`` that is not final (or, with ``hours``, has no hour) up to
    yesterday; None when every one is done."""
    yesterday = today - timedelta(days=1)
    for back in range(hour_days, 0, -1):
        day = today - timedelta(days=back)
        cell = ledger.day(day) if ledger is not None else None
        if cell is None or not cell[4] or (hours and not _has_hours(ledger, day, zone)):
            return (day, yesterday)
    return None


def _has_hours(ledger: Ledger | None, day: date, zone: tzinfo) -> bool:
    if ledger is None:
        return False
    start = int(datetime.combine(day, time(), zone).timestamp())
    end = int(datetime.combine(day + timedelta(days=1), time(), zone).timestamp())
    return any(start <= int(key) < end for key in ledger.hours)


def span_recording(payload: object) -> Recording | None:
    """The recording of an answer of the Open Web API; None for an answer
    that is no recording at all (a failed read)."""
    if not isinstance(payload, dict) or payload.get("type") != SPAN_TYPE:
        return None
    rows = payload.get("values")
    if not isinstance(rows, list):
        return None
    groups: list[RecordingGroup] = []
    issues: list[DataIssue] = []
    for row in rows:
        group = _group(row)
        if group is None:
            continue
        if group.end < group.start:
            issues.append(DataIssue.REVERSED_GROUP)
            continue
        groups.append(group)
    unit = payload.get("unitOfMeasure")
    recorded = payload.get("recordedResource")
    identifier = recorded.get("id") if isinstance(recorded, dict) else None
    identifier = identifier if isinstance(identifier, str) else ""
    kind = payload.get("recordingType")
    return Recording(
        ResourceReference(identifier, identifier),
        kind if isinstance(kind, str) else "actual",
        unit if isinstance(unit, str) else None,
        tuple(groups),
        tuple(issues),
    )


def _group(row: object) -> RecordingGroup | None:
    if not isinstance(row, dict):
        return None
    rate, samples = row.get("sampleRate"), row.get("recording")
    start, end = row.get("startTime"), row.get("endTime")
    if not isinstance(rate, str) or not isinstance(samples, list):
        return None
    if not isinstance(start, str) or not isinstance(end, str):
        return None
    try:
        begins, ends = iso_datetime(start), iso_datetime(end)
    except ValueError:
        return None
    return RecordingGroup(rate, begins, ends, tuple(_sample(item) for item in samples))


def _sample(item: Any) -> RecordingSample:
    if not isinstance(item, dict):
        return RecordingSample(None, None)
    return RecordingSample(item.get("y"), item.get("c"))


def coarse_fill(ledger: Ledger | None, parsed: Parsed) -> Parsed:
    """The samples a coarser answer may write: a day or a month only where
    the ledger has none with a count (a gap), an hour without a count only
    where no hour with a count is known (M-44)."""
    if ledger is None:
        return parsed
    kept = []
    for sample in parsed.samples:
        if sample.rate is Rate.HOUR:
            hour = sample.hour
            cell = ledger.hours.get(str(hour)) if hour is not None else None
            if sample.c <= 0 and cell is not None and cell[1] > 0:
                continue
        else:
            table = ledger.days if sample.rate is Rate.DAY else ledger.months
            cell = table.get(sample.day.isoformat())
            if cell is not None and cell[1] > 0:
                continue
        kept.append(sample)
    return Parsed(
        kept,
        parsed.issues,
        parsed.complete_days,
        parsed.unplaced_days,
        parsed.offset,
    )
