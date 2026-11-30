"""X127: a refused resume page of the hourly values is no refusal of them.

The hourly pages of a room controller go on where the budget of the last
cycle ended (X96). A controller whose pages moved on since (fewer pages, a
page number it no longer has) refuses that stored page with HTTP 404. That
answer only ends the resume point: the pages start again at the first in the
same cycle. Only a refusal of a page the cycle was led to (the first page, or
the ``next`` of an answer) stops the hourly values until the firmware
changes, as before.

The pages are synthetic; the cycles run through ``run_cycle`` and through
the real setup of an RRC 2.0 controller (``ct200-shapes.json``).
"""

from __future__ import annotations

from datetime import date, timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import rrc_energy_statistics
from custom_components.bosch_buderus_heating.pointt import ResourceError
from custom_components.bosch_buderus_heating.rrc_energy import (
    HOURLY_PATH,
    HistoryRefused,
    HistoryState,
)
from custom_components.bosch_buderus_heating.rrc_energy_statistics import (
    CADENCE,
    START_DELAY,
    history_of,
)
from tests.test_rrc_energy_history import (
    NEW_FIRMWARE,
    TODAY,
    Sink,
    Source,
    cycle,
    day_record,
    hours_of,
)
from tests.test_rrc_energy_statistics import (
    START,
    advance,
    history_cloud,
    last_rows,  # noqa: F401 - fixture
    legacy_setup_path,  # noqa: F401 - fixture
    recorder_loaded,  # noqa: F401 - fixture
    start,
    stop,
)


class PagedSource(Source):
    """The hourly pages as a controller numbers them: ``next`` N asks for
    page N; a page number beyond the last answers HTTP 404."""

    def __init__(self, days: list[date], *, per_day: int) -> None:
        super().__init__([day_record(day, eCh=6.0) for day in days], page=10)
        self.pages: list[list[object]] = []
        for day in days:
            hours = hours_of(day, 0.25)
            size = 24 // per_day
            self.pages += [hours[n : n + size] for n in range(0, 24, size)]
        self.limit = len(self.pages)
        self.refuse_first = False

    async def hourly(self, after: int | None) -> tuple[list[object], int | None]:
        self._call("hourly", after)
        index = 0 if after is None else after
        if index >= self.limit or (after is None and self.refuse_first):
            raise HistoryRefused("HTTP 404")
        following = index + 1 if index + 1 < self.limit else None
        return list(self.pages[index]), following

    def hourly_asked(self) -> list[object]:
        return [detail for name, detail in self.calls if name == "hourly"]


def eight_days() -> list[date]:
    return [TODAY - timedelta(days=n) for n in range(8, 0, -1)]


async def resumed_state(source: PagedSource) -> tuple[HistoryState, Sink]:
    """A first cycle whose budget ends between two hourly pages (X96)."""
    state, sink = HistoryState(), Sink()
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert state.hourly_resume is not None
    assert state.hourly_resume[0] > 0
    source.calls.clear()
    return state, sink


async def test_a_refused_resume_page_starts_again_at_the_first_page() -> None:
    days = eight_days()
    source = PagedSource(days, per_day=2)
    state, sink = await resumed_state(source)
    page, _day = state.hourly_resume  # type: ignore[misc]
    # The controller has only the pages of the first two days now.
    source.limit = 4
    assert page >= source.limit
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert source.hourly_asked() == [page, None, 1, 2, 3]
    assert state.hourly_refused is None
    assert state.hourly_resume is None
    # The next cycle asks for the hourly values again, from the first page.
    source.limit = len(source.pages)
    source.calls.clear()
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert source.hourly_asked()[0] is None
    assert state.hourly_refused is None


async def test_the_first_page_refused_after_the_resume_page_still_stops_them() -> None:
    """Both refused: the controller refuses its hourly values (HTTP 404 on
    the first page), as without a resume point."""
    source = PagedSource(eight_days(), per_day=2)
    state, sink = await resumed_state(source)
    page, _day = state.hourly_resume  # type: ignore[misc]
    source.limit = 0
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert source.hourly_asked() == [page, None]
    assert state.hourly_refused == NEW_FIRMWARE
    assert state.hourly_resume is None
    source.calls.clear()
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert source.hourly_asked() == []


async def test_a_page_refused_after_an_answered_resume_page_stops_them() -> None:
    """The resume page answered: a refusal of the page its answer leads to
    is a refusal of the hourly values, as without a resume point."""
    source = PagedSource(eight_days(), per_day=2)
    state, sink = await resumed_state(source)
    page, _day = state.hourly_resume  # type: ignore[misc]
    source.limit = page + 1
    original = source.hourly

    async def refusing(after: int | None) -> tuple[list[object], int | None]:
        if after == page + 1:
            source._call("hourly", after)
            raise HistoryRefused("HTTP 404")
        items, _following = await original(after)
        return items, page + 1

    source.hourly = refusing  # type: ignore[method-assign]
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert source.hourly_asked() == [page, page + 1]
    assert state.hourly_refused == NEW_FIRMWARE


async def test_a_refused_page_this_cycle_was_led_to_still_stops_them() -> None:
    """Without a resume point a refusal of a later page keeps its meaning."""
    source = PagedSource(
        [TODAY - timedelta(days=2), TODAY - timedelta(days=1)], per_day=2
    )
    source.limit = 2
    source.pages = source.pages[:2]
    state, sink = HistoryState(), Sink()

    async def refusing(after: int | None) -> tuple[list[object], int | None]:
        source._call("hourly", after)
        if after == 1:
            raise HistoryRefused("HTTP 404")
        return list(source.pages[0]), 1

    source.hourly = refusing  # type: ignore[method-assign]
    await cycle(state, source, sink, firmware=NEW_FIRMWARE)
    assert source.hourly_asked() == [None, 1]
    assert state.hourly_refused == NEW_FIRMWARE


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_resume_point_refused_through_real_cycles(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    recorder_loaded,  # noqa: F811
) -> None:
    """The real setup: a controller whose hourly pages moved on answers the
    stored page with HTTP 404; the import starts again at the first page in
    that cycle, the hourly values stay on, the diagnostics say so."""
    freezer.move_to(START)
    today = START.date()
    days = [today - timedelta(days=n) for n in range(8, 0, -1)]
    cloud = history_cloud([day_record(day, eCh=6.0) for day in days], page=10)
    pages: list[list[object]] = []
    for day in days:
        hours = [
            {"d": day.strftime("%d-%m-%Y"), "h": str(hour), "eCh": 0.25, "T": 5.0}
            for hour in range(24)
        ]
        pages += [hours[:12], hours[12:]]
    limit = {"pages": len(pages)}
    asked: list[dict[str, object]] = []

    def hourly(query: dict[str, object]) -> dict[str, object]:
        asked.append(query)
        index = int(str(query.get("next", 0)))
        if index >= limit["pages"]:
            raise ResourceError(HOURLY_PATH, 404)
        answer: dict[str, object] = {"values": pages[index]}
        if index + 1 < limit["pages"]:
            answer["next"] = index + 1
        return answer

    cloud.payloads[HOURLY_PATH] = hourly
    entry, stack = await start(hass, cloud)
    try:
        coordinator = entry.runtime_data.coordinators[0]
        history = history_of(coordinator)
        assert history is not None
        await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
        await hass.async_block_till_done(wait_background_tasks=True)
        assert history.state.hourly_resume is not None
        page = history.state.hourly_resume[0]
        assert page > 2
        report = rrc_energy_statistics.diagnostics(coordinator)
        assert report["hourly_resume_pending"] is True
        # The controller has only the pages of the first day now.
        limit["pages"] = 2
        asked.clear()
        await advance(hass, freezer, CADENCE + timedelta(minutes=1))
        await hass.async_block_till_done(wait_background_tasks=True)
        assert asked == [{"next": page}, {}, {"next": 1}]
        report = rrc_energy_statistics.diagnostics(coordinator)
        assert report["hourly_refused"] is False
        assert report["hourly_resume_pending"] is False
        assert history.state.hourly_refused is None
        # The pages come back: the next cycle reads them from the first.
        limit["pages"] = len(pages)
        asked.clear()
        await advance(hass, freezer, CADENCE + timedelta(minutes=1))
        await hass.async_block_till_done(wait_background_tasks=True)
        assert asked and asked[0] == {}
        assert history.state.hourly_refused is None
    finally:
        await stop(hass, entry, stack)
