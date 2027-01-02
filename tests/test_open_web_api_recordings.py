"""OA-5b: the recordings over the Open Web API (plan 3.11, the span form),
against the simulated Open Web API (tests/helpers/open_web_api_server.py,
values synthetic, real HTTP on 127.0.0.1) through the provider, its request
gate and the real discovery. Nothing reaches the Open Web API, the
manufacturer cloud or a heating; time comes from the injected SteadyClock.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp
import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.discovery_inventory import (
    ORIGIN_OPEN_WEB_API,
    discovery_inventory,
)
from custom_components.bosch_buderus_heating.local_api.decoder import (
    _recording as local_recording,
)
from custom_components.bosch_buderus_heating.open_web_api._spec_catalog import (
    K40_WEB,
    load_web_catalog,
)
from custom_components.bosch_buderus_heating.open_web_api.discovery import (
    OpenWebApiDiscovery,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    RequestDeferred,
    ResourceNotFound,
)
from custom_components.bosch_buderus_heating.read_plan import (
    APP_READ_PLAN,
    OPEN_WEB_API_HOUR_DAYS,
    OPEN_WEB_API_RECORDINGS,
    RecordingAccess,
    RecordingForm,
    RecordingResolution,
)
from custom_components.bosch_buderus_heating.recordings import recordings_view
from custom_components.bosch_buderus_heating.recordings.ledger import CLOUD
from custom_components.bosch_buderus_heating.recordings.manager import (
    _MANAGERS,
    RUN_MINUTE,
    RecordingsManager,
    statistic_id,
)
from custom_components.bosch_buderus_heating.recordings.parse import parse_local
from custom_components.bosch_buderus_heating.recordings.series import (
    ALL_SERIES,
    BY_KEY,
)
from custom_components.bosch_buderus_heating.recordings.span import (
    coarse_fill,
    daily_run_at,
    span_days,
    span_recording,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.open_web_api_server import SimulatedOpenWebApi
from tests.test_open_web_api_discovery import MemoryProgress, finish
from tests.test_open_web_api_provider import build
from tests.test_recordings_core import hours, recording

pytestmark = pytest.mark.usefixtures("socket_enabled")

Z = ZoneInfo("Europe/Berlin")
CATALOG = load_web_catalog(K40_WEB)
OWA_PLAN = replace(APP_READ_PLAN, recordings=OPEN_WEB_API_RECORDINGS)
ELECTRICITY = "/recordings/heatSources/emon/total/electricity"
COMPRESSOR = "total_compressor"
HEATER = "/recordings/heatSources/emon/total/eheater"


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


class Coordinator:
    """What the recordings ask of a coordinator, with the Open Web API's
    resource client and read plan."""

    def __init__(self, hass, entry, client, gateway_id, drivers=()) -> None:
        self.hass, self.config_entry = hass, entry
        self.gateway = SimpleNamespace(gateway_id=gateway_id)
        self.local_selection = SimpleNamespace(running_sources=lambda: tuple(drivers))
        self.client = client
        self.read_plan = OWA_PLAN
        self.resources = {"/heatSources/emon/totalConsumption": object()}

    def cloud_unavailable(self) -> bool:
        return False


async def plant(
    hass: HomeAssistant,
    sim: SimulatedOpenWebApi,
    session: aiohttp.ClientSession,
    *,
    discover: bool = True,
    client: Any = None,
    drivers: tuple[Any, ...] = (),
) -> RecordingsManager:
    """A recordings manager behind the Open Web API; with "discover" the
    real discovery has filled the inventory first."""
    await hass.config.async_update(time_zone="Europe/Berlin")
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    gateway_id = sim.gateway.gateway_id
    provider = build(sim, session)
    if discover:
        inventory = discovery_inventory(hass, entry.entry_id)
        item = OpenWebApiDiscovery(
            provider,
            CATALOG,
            gateway_id,
            MemoryProgress(),
            series_paths=[series.path for series in ALL_SERIES],
            on_found=lambda found: inventory.record(
                Gateway(gateway_id), found, origin=ORIGIN_OPEN_WEB_API
            ),
            wall_clock=sim.clock.time,
        )
        await finish(item, sim)
    coordinator = Coordinator(
        hass,
        entry,
        client or provider.resource_client(gateway_id),
        gateway_id,
        drivers,
    )
    rec = RecordingsManager(hass, entry, gateway_id, now=sim.clock.now)
    rec.attach(coordinator)
    rec._test_coordinator = coordinator  # type: ignore[attr-defined]
    hass.data.setdefault(_MANAGERS, {})[(entry.entry_id, gateway_id)] = rec
    await rec.async_start(schedule=False)
    return rec


def recordings_asked(sim: SimulatedOpenWebApi) -> list[Any]:
    return [
        entry
        for entry in sim.requests(sim.gateway.gateway_id)
        if (entry.resource or "") in sim.gateway.recordings
    ]


def at_local(sim: SimulatedOpenWebApi, day: date, hour: int, minute: int = 0) -> None:
    """Moves the clock of the simulation forward to a local time."""
    target = datetime(day.year, day.month, day.day, hour, minute, tzinfo=Z)
    seconds = target.timestamp() - sim.clock.time()
    assert seconds >= 0
    sim.clock.advance(seconds)


def local_today(sim: SimulatedOpenWebApi) -> date:
    return sim.clock.now().astimezone(Z).date()


async def test_oa_i15_recordings_single_few_a_day_same_statistic_ids(
    hass: HomeAssistant, open_web_api, session
) -> None:
    """OA-I-15 (M-44): over the Open Web API each recording is its own
    request, a series is read once as days over its whole history and then
    as hours of at most seven days; only series the folders list (never the
    electricity of the heat pump); a few reads a day; the series keep the
    keys of the app, so the statistic IDs stay the same."""
    sim = open_web_api
    rec = await plant(hass, sim, session)
    release = recordings_view(hass, sim.gateway.gateway_id).acquire()
    sim.journal.clear()
    await rec.async_run("start")
    asked = recordings_asked(sim)
    assert asked and all(not entry.paths for entry in asked)
    # Only series a folder listed (offered), nothing guessed.
    every = [
        entry
        for entry in sim.requests(sim.gateway.gateway_id)
        if (entry.resource or "").startswith("/recordings/")
    ]
    assert every == asked
    assert sim.count(ELECTRICITY) == 0
    history = [e for e in asked if dict(e.query)["sampleRate"] == "P1D"]
    spans = [e for e in asked if dict(e.query)["sampleRate"] == "PT1H"]
    assert history and all("startDate" not in dict(e.query) for e in history)
    for entry in spans:
        query = dict(entry.query)
        first = date.fromisoformat(query["startDate"])
        last = date.fromisoformat(query["endDate"])
        assert 0 <= (last - first).days < OPEN_WEB_API_HOUR_DAYS
        assert last == local_today(sim) - timedelta(days=1)
    assert len(asked) <= OPEN_WEB_API_RECORDINGS.reads_per_day
    read = {e.resource for e in history}
    assert {BY_KEY[key].path for key in rec.ledgers} <= read
    assert COMPRESSOR in rec.ledgers and rec.ledgers[COMPRESSOR].first_day()
    # The same series keys as the app: the same statistic IDs.
    for key in rec.ledgers:
        assert statistic_id(rec.digest, BY_KEY[key]) == statistic_id(
            rec.digest, next(s for s in ALL_SERIES if s.key == key)
        )
    # Later the same day: nothing again; the next day only the hours.
    sim.journal.clear()
    sim.clock.advance(3600)
    await rec.async_run("hourly")
    assert recordings_asked(sim) == []
    at_local(sim, local_today(sim) + timedelta(days=1), 1, 25)
    await rec.async_run("hourly")
    again = recordings_asked(sim)
    assert again and all(dict(e.query)["sampleRate"] == "PT1H" for e in again)
    # Once a day: the next hourly runs of the day read nothing.
    sim.journal.clear()
    for _hour in range(3):
        sim.clock.advance(3600)
        await rec.async_run("hourly")
    assert recordings_asked(sim) == []
    release()


async def test_oa_p15_a_day_of_recordings_stays_in_the_budget(
    hass: HomeAssistant, open_web_api, session
) -> None:
    """OA-P-15: 24 hourly runs under the Open Web API: each recording its
    own request, the hours of at most seven days, at most the number of
    needed series plus 10 a day, and no answer 429 (within the budget)."""
    sim = open_web_api
    rec = await plant(hass, sim, session)
    release = recordings_view(hass, sim.gateway.gateway_id).acquire()
    await rec.async_run("start")
    at_local(sim, local_today(sim) + timedelta(days=1), 0, RUN_MINUTE)
    sim.journal.clear()
    for _hour in range(24):
        await rec.async_run("hourly")
        sim.clock.advance(3600)
    asked = recordings_asked(sim)
    needed = {
        series.path
        for series in rec._cloud_candidates(sim.clock.now())
        if series.path in sim.gateway.recordings
    }
    assert 0 < len(asked) <= len(needed) + 10
    assert all(entry.status == 200 for entry in sim.requests())
    for entry in asked:
        query = dict(entry.query)
        assert query["sampleRate"] == "PT1H"
        first = date.fromisoformat(query["startDate"])
        last = date.fromisoformat(query["endDate"])
        assert (last - first).days + 1 <= OPEN_WEB_API_HOUR_DAYS
    # Not before the access's run time (01:20 local).
    assert all(
        datetime.fromtimestamp(entry.wall, UTC).astimezone(Z).hour >= 1
        for entry in asked
    )
    release()


async def test_oa_t31_a_coarser_source_fills_only_gaps(
    hass: HomeAssistant, open_web_api, session
) -> None:
    """OA-T-31 (M-44): A→O→A: the days the app read as hours keep their
    values when the Open Web API reads the whole history as days; only the
    gaps (a day without a count, older days) are filled; back on the app
    nothing was lost."""
    sim = open_web_api
    rec = await plant(hass, sim, session)
    release = recordings_view(hass, sim.gateway.gateway_id).acquire()
    series = BY_KEY[COMPRESSOR]
    ledger = rec._ledger(series)
    today = local_today(sim)
    kept, gap = today - timedelta(days=20), today - timedelta(days=19)
    for day, value, count in ((kept, 5.0, 1), (gap, 0.0, 0)):
        start = datetime(day.year, day.month, day.day, tzinfo=Z)
        parsed = parse_local(recording(hours(start, [(value, count)] * 24)), series, Z)
        assert parsed is not None
        ledger.merge(parsed, CLOUD, read_at=sim.clock.now(), zone=Z)
    before = list(ledger.day(kept) or [])
    assert before[:3] == [120.0, 24, CLOUD]
    assert (ledger.day(gap) or [0, 0])[1] == 0
    await rec.async_run("start")
    assert ledger.day(kept)[:3] == before[:3]
    filled = ledger.day(gap)
    assert filled is not None and filled[1] > 0 and filled[0] != 0.0
    assert ledger.first_day() == sim.gateway.history_start
    # Back on the app: the ledger is the same one, nothing reset.
    rec._test_coordinator.read_plan = APP_READ_PLAN  # type: ignore[attr-defined]
    assert rec.ledgers[COMPRESSOR] is ledger
    assert ledger.day(kept)[:3] == before[:3]
    release()


def test_oa_5b_s11_coarse_fill_keeps_finer_hours() -> None:
    """OA-5b-S11 (M-44): an hour without a count never clears a known hour;
    an hour with a count is always taken (the finer form); a day only fills
    a gap."""
    from custom_components.bosch_buderus_heating.recordings.ledger import Ledger
    from tests.test_recordings_core import days

    series = BY_KEY[COMPRESSOR]
    ledger = Ledger(series)
    start = datetime(2026, 11, 10, tzinfo=Z)
    first = parse_local(recording(hours(start, [(0.5, 1)] * 24)), series, Z)
    assert first is not None
    ledger.merge(first, CLOUD, read_at=start + timedelta(days=5), zone=Z)
    empty = parse_local(recording(hours(start, [(1.0, 0)] * 24)), series, Z)
    assert empty is not None and coarse_fill(ledger, empty).samples == []
    other = parse_local(recording(hours(start, [(0.7, 1)] * 24)), series, Z)
    assert other is not None and len(coarse_fill(ledger, other).samples) == 24
    day = parse_local(recording(days(date(2026, 11, 9), [(9.0, 24)] * 2)), series, Z)
    assert day is not None
    assert [s.day for s in coarse_fill(ledger, day).samples] == [date(2026, 11, 9)]
    assert coarse_fill(None, day) is day


def test_oa_f24_gaps_and_invalid_values_as_the_local_answers() -> None:
    """OA-F-24 (NFR-KO-06): an answer with gaps and invalid values is read
    as the local data port's answer of the same form; a group without a
    readable time is left out instead of dropping the answer; an answer that
    is no recording is a failed read."""
    raw = {
        "id": "/recordings/heatSources/emon/total/compressor?sampleRate=PT1H",
        "type": "yRecordingExtended",
        "writeable": 0,
        "recordingType": "actual",
        "unitOfMeasure": "kWh",
        "recordedResource": {
            "id": "/heatSources/emon/total/compressor",
            "uri": "{baseUrl}/heatSources/emon/total/compressor",
        },
        "values": [
            {
                "sampleRate": "PT1H",
                "startTime": "2026-11-10T00:00:00+01:00",
                "endTime": "2026-11-10T05:00:00+01:00",
                "recording": [
                    {"y": 0.4, "c": 1},
                    {"y": 1.0, "c": 0},
                    {"y": "x", "c": 1},
                    {"y": -3.0, "c": 1},
                    {"y": 0.3},
                    {"y": 0.5, "c": 1},
                ],
            }
        ],
    }
    series = BY_KEY[COMPRESSOR]
    ours = span_recording(raw)
    theirs = local_recording(raw)
    assert ours is not None
    assert ours.groups == theirs.groups and ours.unit == theirs.unit
    mine = parse_local(ours, series, Z)
    local = parse_local(theirs, series, Z)
    assert mine is not None and local is not None
    assert mine.samples == local.samples and mine.issues == local.issues
    broken = {**raw, "values": [*raw["values"], {"sampleRate": "PT1H"}, "x"]}
    tolerant = span_recording(broken)
    assert tolerant is not None and tolerant.groups == ours.groups
    assert span_recording({"type": "yRecording", "recording": []}) is None
    assert span_recording({"type": "yRecordingExtended"}) is None
    assert span_recording(None) is None


async def test_oa_5b_s12_nothing_guessed_nothing_early_nothing_local(
    hass: HomeAssistant, open_web_api, session
) -> None:
    """OA-5b-S12 (plan 3.11, Phase 0): before the discovery no recording is
    read (no series guessed); not before the access's run time; with a local
    access the local recordings stay the only source (OL)."""
    sim = open_web_api
    rec = await plant(hass, sim, session, discover=False)
    report: dict[str, Any] = {"cloud_reads": 0, "outcomes": {}}
    now = sim.clock.now()
    assert not await rec._run_cloud(now, Z, report)
    assert report["cloud"] == "series_unknown" and recordings_asked(sim) == []
    rec2 = await plant(hass, sim, session)
    sim.journal.clear()
    at_local(sim, local_today(sim) + timedelta(days=1), 1, 0)
    report = {"cloud_reads": 0, "outcomes": {}}
    assert not await rec2._run_cloud(sim.clock.now(), Z, report)
    assert report["cloud"] == "not_due"

    async def read_explicit(_request: Any) -> None:
        return None

    driver = SimpleNamespace(read_explicit=read_explicit)
    rec3 = await plant(hass, sim, session, drivers=(driver,))
    report = {"cloud_reads": 0, "outcomes": {}}
    at_local(sim, local_today(sim), 2, 0)
    assert not await rec3._run_cloud(sim.clock.now(), Z, report)
    assert report["cloud"] == "local_source"
    assert recordings_asked(sim) == []


async def test_oa_5b_s13_held_back_and_the_daily_limit(
    hass: HomeAssistant, open_web_api, session
) -> None:
    """OA-5b-S13 (plan 3.12, RV-R5): a recording the gate holds back ends the
    run without a read; the reads of a day stop at ``reads_per_day``."""

    class Held:
        def __init__(self) -> None:
            self.calls = 0

        async def get_recording(self, *_args: Any, **_options: Any) -> Any:
            self.calls += 1
            raise RequestDeferred("held back")

    sim = open_web_api
    held = Held()
    rec = await plant(hass, sim, session, client=held)
    at_local(sim, local_today(sim) + timedelta(days=1), 2, 0)
    report: dict[str, Any] = {"cloud_reads": 0, "outcomes": {}}
    assert not await rec._run_cloud(sim.clock.now(), Z, report)
    assert held.calls == 1 and report.get("cloud") == "deferred"
    assert report["cloud_reads"] == 0 and rec._span_reads == 0
    assert rec._cloud_deferred == {}
    limited = await plant(hass, sim, session)
    limited._test_coordinator.read_plan = replace(  # type: ignore[attr-defined]
        OWA_PLAN,
        recordings=replace(OPEN_WEB_API_RECORDINGS, reads_per_day=3),
    )
    sim.journal.clear()
    for _run in range(4):
        report = {"cloud_reads": 0, "outcomes": {}}
        await limited._run_cloud(sim.clock.now(), Z, report)
        sim.clock.advance(3600)
    assert len(recordings_asked(sim)) == 3


async def test_oa_5b_s14_the_run_minute_comes_from_the_access(
    hass: HomeAssistant, open_web_api, session
) -> None:
    """OA-5b-S14 (RV-R5): the minute of the hourly run is the access's
    (``RUN_MINUTE`` for the app); the span form reads after its hour."""
    sim = open_web_api
    rec = await plant(hass, sim, session, discover=False)
    assert APP_READ_PLAN.recordings.run_minute == RUN_MINUTE
    assert rec._run_minute() == OPEN_WEB_API_RECORDINGS.run_minute
    rec._test_coordinator.read_plan = replace(  # type: ignore[attr-defined]
        OWA_PLAN, recordings=replace(OPEN_WEB_API_RECORDINGS, run_minute=35)
    )
    assert rec._run_minute() == 35
    assert rec._next_hourly().minute == 35
    due = daily_run_at(date(2026, 3, 29), Z, OPEN_WEB_API_RECORDINGS)
    assert (due.hour, due.minute) == (1, 20) and due.tzinfo is Z


def test_oa_5b_s15_the_recording_access_is_checked() -> None:
    """OA-5b-S15 (RV-R5): the span form needs the hours, a daily limit and a
    run hour; at most seven days of hours; minute and hour in range; the app
    keeps its access unchanged."""
    app = APP_READ_PLAN.recordings
    assert app.form is not RecordingForm.SPAN
    assert app.resolutions == frozenset(RecordingResolution)
    assert app.reads_per_day is None and app.run_hour is None
    owa = OPEN_WEB_API_RECORDINGS
    assert owa.form is RecordingForm.SPAN and owa.hour_days == 7
    assert owa.resolutions == {RecordingResolution.HOUR, RecordingResolution.DAY}
    for wrong in (
        {"resolutions": frozenset({RecordingResolution.DAY})},
        {"reads_per_day": None},
        {"run_hour": None},
        {"hour_days": 8},
        {"run_minute": 60},
        {"run_hour": 24},
        {"reads_per_day": 0},
        {"resolutions": frozenset()},
    ):
        with pytest.raises(ValueError):
            replace(owa, **wrong)
    assert isinstance(replace(owa, run_minute=0), RecordingAccess)


def test_oa_5b_s16_the_days_of_the_hours() -> None:
    """OA-5b-S16 (plan 3.11): the hours are read from the first day not final
    within the last seven days up to yesterday; none when all are done."""
    from custom_components.bosch_buderus_heating.recordings.ledger import Ledger

    today = date(2026, 11, 20)
    assert span_days(None, today, 7, Z) == (date(2026, 11, 13), date(2026, 11, 19))
    ledger = Ledger(BY_KEY[COMPRESSOR])
    for back in range(1, 8):
        day = today - timedelta(days=back)
        ledger.days[day.isoformat()] = [1.0, 24, CLOUD, 2, back > 2]
    assert span_days(ledger, today, 7, Z) == (date(2026, 11, 18), date(2026, 11, 19))
    for back in (1, 2):
        ledger.days[(today - timedelta(days=back)).isoformat()][4] = True
    assert span_days(ledger, today, 7, Z) is None
    # Hours wanted (the import): a final day without hours is read again.
    assert span_days(ledger, today, 7, Z, hours=True) == (
        date(2026, 11, 13),
        date(2026, 11, 19),
    )


async def test_oa_p15_failing_recordings_stay_in_the_budget(
    hass: HomeAssistant, open_web_api, session
) -> None:
    """OA-P-15 (failure case, RV-OA-5b W1): every recording answers 500 for
    24 hourly runs: a failed series waits for the next day's run also when
    nothing answered, so a day asks each needed series at most once (at most
    the needed series plus 10)."""
    sim = open_web_api
    rec = await plant(hass, sim, session)
    release = recordings_view(hass, sim.gateway.gateway_id).acquire()
    needed = {
        series.path
        for series in rec._cloud_candidates(sim.clock.now())
        if series.path in sim.gateway.recordings
    }
    assert needed
    for path in sim.gateway.recordings:
        sim.gateway.fail(path, 500, times=None)
    await rec.async_run("start")
    at_local(sim, local_today(sim) + timedelta(days=1), 0, RUN_MINUTE)
    sim.journal.clear()
    for _hour in range(24):
        await rec.async_run("hourly")
        sim.clock.advance(3600)
    asked = recordings_asked(sim)
    assert asked and {entry.status for entry in asked} == {500}
    assert len(asked) <= len(needed) + 10
    # Each failing series once a day, not again in the next hourly runs.
    assert len(asked) <= len(needed)
    assert len({entry.resource for entry in asked}) == len(asked)
    release()


async def test_oa_t31_no_history_after_a_full_one(
    hass: HomeAssistant, open_web_api, session
) -> None:
    """OA-T-31 (RV-OA-5b K2): A→O after a full history (of the app or the
    local access, ``floor`` set): the Open Web API reads no history as days
    for that series, only the hours of the last days."""
    from tests.test_recordings_core import days

    sim = open_web_api
    rec = await plant(hass, sim, session)
    release = recordings_view(hass, sim.gateway.gateway_id).acquire()
    series = BY_KEY[COMPRESSOR]
    ledger = rec._ledger(series)
    first = local_today(sim) - timedelta(days=60)
    parsed = parse_local(recording(days(first, [(9.0, 24)] * 50)), series, Z)
    assert parsed is not None
    ledger.merge(parsed, CLOUD, read_at=sim.clock.now(), zone=Z, full_history=True)
    assert ledger.floor == first.isoformat()
    sim.journal.clear()
    await rec.async_run("start")
    mine = [e for e in recordings_asked(sim) if e.resource == series.path]
    assert [dict(e.query)["sampleRate"] for e in mine] == ["PT1H"]
    others = [e for e in recordings_asked(sim) if e.resource != series.path]
    assert "P1D" in {dict(e.query)["sampleRate"] for e in others}
    release()


class NoAppRecordings:
    """The app's resource client of a plant without recordings (as the app's
    test plant of the harness): 404 for each recording."""

    def __init__(self) -> None:
        self.asked: list[str] = []

    async def get_recording(self, gateway_id: str, path: str, interval: str) -> Any:
        self.asked.append(path)
        raise ResourceNotFound(path, 404)


async def test_oa_on_n2_a_to_o_asks_the_series_the_app_refused(
    hass: HomeAssistant, open_web_api, session
) -> None:
    """ON-N2 (0f Nr. 27, cloud change without a gap): the app answered
    404 for every recording; after A→O and a new start the Open Web API's
    first run due asks the series its folders list at once, not only a day
    after the app's 404 (RECHECK_MISSING), and keeps them. Back on the app,
    what the Open Web API read stays, and a series the Open Web API refused
    is asked of the app at once."""
    sim = open_web_api
    gateway_id = sim.gateway.gateway_id
    rec = await plant(hass, sim, session)
    coordinator = rec._test_coordinator  # type: ignore[attr-defined]
    web_client, app_client = coordinator.client, NoAppRecordings()
    coordinator.read_plan, coordinator.client = APP_READ_PLAN, app_client
    release = recordings_view(hass, gateway_id).acquire()
    await rec.async_run("start")
    assert app_client.asked and rec.available() == ()
    release()
    await rec.async_close()
    # The cloud change and a new start: the stored state goes on.
    coordinator.read_plan, coordinator.client = OWA_PLAN, web_client
    web = RecordingsManager(hass, rec.entry, gateway_id, now=sim.clock.now)
    web.attach(coordinator)
    hass.data.setdefault(_MANAGERS, {})[(rec.entry.entry_id, gateway_id)] = web
    await web.async_start(schedule=False)
    release = recordings_view(hass, gateway_id).acquire()
    sim.journal.clear()
    # One series the Open Web API refuses in turn.
    sim.gateway.fail(HEATER, 404, None)
    await web.async_run("hourly")
    asked = {entry.resource for entry in recordings_asked(sim)}
    assert HEATER in asked and len(asked) > 1
    assert COMPRESSOR in web.available() and web.ledgers[COMPRESSOR].first_day()
    # O→A: what the Open Web API read stays; the app is asked at once for
    # the series the Open Web API refused.
    app_client.asked.clear()
    coordinator.read_plan, coordinator.client = APP_READ_PLAN, app_client
    sim.clock.advance(3600)
    await web.async_run("hourly")
    assert HEATER in app_client.asked
    assert COMPRESSOR in web.available()
    release()


class FirstCycleCoordinator(Coordinator):
    """A new source before its first cycle: without the cloud until its
    first update with it (``cycle``), which it tells its listeners."""

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.unavailable = True
        self.listeners: list[Any] = []

    def cloud_unavailable(self) -> bool:
        return self.unavailable

    def async_add_listener(self, update: Any) -> Any:
        self.listeners.append(update)
        return lambda: self.listeners.remove(update)

    def cycle(self) -> None:
        self.unavailable = False
        for update in tuple(self.listeners):
            update()


async def test_oa_on_n3_a_start_run_without_the_cloud_runs_after_the_first_cycle(
    hass: HomeAssistant, open_web_api, session
) -> None:
    """ON-N3 point 3 (RV-ON-N2N3, fixed order): the start run of a running
    manager comes before the first cycle of a new source and finds the cloud
    unavailable; it runs again after the first update of that source with
    the cloud and reads, not only with the hourly run up to an hour later.
    Its listener goes with that run. (Which of the two comes first in the
    mode harness depends on the Home Assistant release.)"""
    sim = open_web_api
    gateway_id = sim.gateway.gateway_id
    rec = await plant(hass, sim, session)
    first = rec._test_coordinator  # type: ignore[attr-defined]
    await rec.async_close()
    new = FirstCycleCoordinator(hass, rec.entry, first.client, gateway_id)
    manager = RecordingsManager(hass, rec.entry, gateway_id, now=sim.clock.now)
    manager.attach(new)
    hass.data.setdefault(_MANAGERS, {})[(rec.entry.entry_id, gateway_id)] = manager
    await manager.async_start()
    release = recordings_view(hass, gateway_id).acquire()
    sim.journal.clear()
    await manager.async_run("start")
    assert manager.runs[-1].get("cloud") == "unavailable", manager.runs
    assert not recordings_asked(sim) and new.listeners
    new.cycle()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert [run["reason"] for run in manager.runs] == ["start", "start"]
    assert manager.runs[-1]["outcomes"].get("cloud_ok"), manager.runs[-1]
    assert recordings_asked(sim) and not new.listeners
    release()
    await manager.async_close()


async def test_oa_on_n2_a_store_without_the_form_holds_the_apps_refusals(
    hass: HomeAssistant, hass_storage: dict[str, Any], open_web_api, session
) -> None:
    """RV-ON-N2N3 finding 4 (ON-N2): a store of a version before the field
    (no "cloud_form") holds the app's answers, as only the app read
    recordings then. After a new start on the app the series it refused
    (404) are not asked again before RECHECK_MISSING."""
    sim = open_web_api
    gateway_id = sim.gateway.gateway_id
    rec = await plant(hass, sim, session)
    coordinator = rec._test_coordinator  # type: ignore[attr-defined]
    app_client = NoAppRecordings()
    coordinator.read_plan, coordinator.client = APP_READ_PLAN, app_client
    await rec.async_run("start")
    assert app_client.asked
    await rec.async_close()
    (key,) = [key for key in hass_storage if key.startswith(f"{DOMAIN}.recordings.")]
    stored = hass_storage[key]["data"]
    assert stored.pop("cloud_form") == "interval"
    # The new start reads the store without the field.
    app_client.asked.clear()
    again = RecordingsManager(hass, rec.entry, gateway_id, now=sim.clock.now)
    again.attach(coordinator)
    hass.data.setdefault(_MANAGERS, {})[(rec.entry.entry_id, gateway_id)] = again
    await again.async_start(schedule=False)
    sim.clock.advance(3600)
    await again.async_run("hourly")
    assert again.cloud_form == "interval"
    assert app_client.asked == [], app_client.asked


@pytest.mark.parametrize(
    ("day", "slots", "end"),
    [
        (date(2026, 3, 29), 23, "2026-03-29T23:00:00+02:00"),
        (date(2026, 10, 25), 25, "2026-10-25T23:00:00+01:00"),
    ],
)
def test_oa_5b_s17_span_answers_on_days_of_23_and_25_hours(
    day: date, slots: int, end: str
) -> None:
    """OA-5b-S17 (RV-OA-5b K6, plan 3.11 day boundaries in local time): an
    hourly answer over the change of summer time holds 23 or 25 slots; it is
    read as the local answer of the same form and makes one complete day."""
    raw = {
        "id": "/recordings/heatSources/emon/total/compressor?sampleRate=PT1H",
        "type": "yRecordingExtended",
        "writeable": 0,
        "recordingType": "actual",
        "unitOfMeasure": "kWh",
        "recordedResource": {
            "id": "/heatSources/emon/total/compressor",
            "uri": "{baseUrl}/heatSources/emon/total/compressor",
        },
        "values": [
            {
                "sampleRate": "PT1H",
                "startTime": datetime(
                    day.year, day.month, day.day, tzinfo=Z
                ).isoformat(),
                "endTime": end,
                "recording": [{"y": 0.5, "c": 1}] * slots,
            }
        ],
    }
    series = BY_KEY[COMPRESSOR]
    ours = span_recording(raw)
    assert ours is not None and ours.groups == local_recording(raw).groups
    parsed = parse_local(ours, series, Z)
    local = parse_local(local_recording(raw), series, Z)
    assert parsed is not None and local is not None
    assert parsed.samples == local.samples
    assert len(parsed.samples) == slots
    assert {sample.day for sample in parsed.samples} == {day}
    assert len({sample.hour for sample in parsed.samples}) == slots
    assert parsed.complete_days == {day}
    assert not parsed.unplaced_days
