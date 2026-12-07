"""Performance factors from the counters' long-term statistics.

P77: the heat and the electricity of a day come from the same source: the
counters' daily change where it has both, else the plant's recordings where
they have both. The counter's first day of statistics is incomplete and never
counts. After a start during the day, today starts at the counters'
statistic in the hour before midnight. The recorder is set up before Home
Assistant, so this module has no module-wide fixtures.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.performance_history import (
    PerformanceHistory,
    Period,
)
from tests.test_derived_values import TOTAL, Plant
from tests.test_performance import View, counters
from tests.test_start_counters import (
    recorder_runtime_annotations,  # noqa: F401 - fixture
)

Z = ZoneInfo("Europe/Berlin")
CH = "/heatSources/emon/chConsumption"
FIRST = date(2026, 11, 10)
# kWh per hour of each counter.
RATES = {
    "gateway:heating_heat_produced": 1.0,
    "gateway:heating_electricity": 0.25,
    "gateway:total_heat_produced": 2.0,
    "gateway:total_electricity": 0.5,
}
START = {
    "gateway:heating_heat_produced": 1000.0,
    "gateway:heating_electricity": 300.0,
    "gateway:total_heat_produced": 1600.0,
    "gateway:total_electricity": 400.0,
}


async def _counter_statistics(
    hass: HomeAssistant,
    plant: Plant,
    skip: date | None = None,
    rates: dict[str, float] | None = None,
    initial: dict[str, float] | None = None,
) -> dict[str, str]:
    """Hourly statistics of four counter entities (or those of ``rates``)
    from ``FIRST`` to the hour before midnight of 14 November; none on
    ``skip`` (Home Assistant was off that day, the counters went on)."""
    from homeassistant.components.recorder.models import (
        StatisticData,
        StatisticMeanType,
        StatisticMetaData,
    )
    from homeassistant.components.recorder.statistics import async_import_statistics

    from tests.ha_recorder_helpers import async_wait_recording_done

    rates = rates or RATES
    initial = initial or START
    registry = er.async_get(hass)
    entity_ids = {}
    hours = int(
        (
            datetime.combine(date(2026, 11, 15), datetime.min.time(), Z)
            - datetime.combine(FIRST, datetime.min.time(), Z)
        ).total_seconds()
        // 3600
    )
    for suffix, rate in rates.items():
        entity = registry.async_get_or_create(
            "sensor",
            DOMAIN,
            f"gateway-one:{suffix}",
            config_entry=plant.coordinator.config_entry,
        )
        entity_ids[suffix] = entity.entity_id
        first = initial[suffix]
        rows = []
        for hour in range(hours):
            start = datetime.combine(FIRST, datetime.min.time(), Z) + timedelta(
                hours=hour
            )
            total = rate * (hour + 1)
            if skip is not None and start.date() == skip:
                continue
            rows.append(
                StatisticData(
                    start=start.astimezone(UTC), sum=total, state=first + total
                )
            )
        async_import_statistics(
            hass,
            StatisticMetaData(
                mean_type=StatisticMeanType.NONE,
                has_sum=True,
                name=None,
                source="recorder",
                statistic_id=entity.entity_id,
                unit_class="energy",
                unit_of_measurement="kWh",
            ),
            rows,
        )
    await hass.async_block_till_done()
    await async_wait_recording_done(hass)
    return entity_ids


def _span(first: date, last: date, value: float) -> dict[date, float]:
    return {
        first + timedelta(days=offset): value
        for offset in range((last - first).days + 1)
    }


async def _engine(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch, view
) -> tuple[Plant, PerformanceHistory]:
    await hass.config.async_update(time_zone="Europe/Berlin")
    plant = Plant(hass, freezer)
    plant.at = datetime(2026, 11, 15, 10, 0, tzinfo=Z).astimezone(UTC)
    freezer.move_to(plant.at)
    monkeypatch.setattr(
        "custom_components.bosch_buderus_heating.recordings.recordings_view",
        lambda _hass, _gateway: view,
    )
    engine = PerformanceHistory(hass, plant.coordinator)
    await engine.async_start(schedule=False)
    return plant, engine


async def test_heat_and_electricity_of_a_day_come_from_one_source(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch,
) -> None:
    """P77: the counters where they have both quantities of a day, else the
    recordings with both; never the counters' heat over the recorded
    electricity (a recorded day with gaps then raised the factor). The
    factor does not change when the recording of yesterday is confirmed."""
    view = View(
        {
            "ch_heat": _span(FIRST, date(2026, 11, 14), 30.0),
            "ch_electricity": _span(FIRST, date(2026, 11, 14), 7.0),
            "total_heat": _span(FIRST, date(2026, 11, 14), 40.0),
            "total_electricity": _span(FIRST, date(2026, 11, 14), 10.0),
        },
        open_days=frozenset({date(2026, 11, 14)}),
    )
    plant, engine = await _engine(hass, freezer, monkeypatch, view)
    entity_ids = await _counter_statistics(hass, plant)
    await engine.async_refresh(full=True)
    assert (
        engine.counter_entities[("ch", "heat")]
        == entity_ids["gateway:heating_heat_produced"]
    )
    heating = engine.value(Period.YESTERDAY, "ch")
    assert heating is not None
    assert heating.heat == pytest.approx(24.0)  # counters, not the 30 recorded
    assert heating.electricity == pytest.approx(6.0)  # counters, not the 7
    assert heating.heat_sources == heating.electricity_sources == {"counters"}
    # Yesterday's recording is confirmed: the factor stays (no jump).
    view.open_days = frozenset()
    engine._recordings_updated()
    assert engine.value(Period.YESTERDAY, "ch") == heating
    total = engine.value(Period.YESTERDAY, "total")
    assert total is not None and total.heat == pytest.approx(48.0)
    assert total.electricity == pytest.approx(12.0)
    assert total.heat_sources == total.electricity_sources == {"counters"}
    # The counter's first day is incomplete: the recording stands in, with
    # both quantities.
    assert FIRST not in engine._counted[("ch", "heat")]
    month = engine.value(Period.CURRENT_MONTH, "ch")
    assert month is not None
    assert month.heat_sources == month.electricity_sources
    assert month.heat_sources == {"counters", "local_recording"}
    assert month.heat == pytest.approx(30.0 + 4 * 24.0)
    assert month.electricity == pytest.approx(7.0 + 4 * 6.0)
    assert month.missing_days == 1  # today, without a start of the day


async def test_without_recordings_the_counters_stand_in(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch,
) -> None:
    plant, engine = await _engine(hass, freezer, monkeypatch, None)
    await _counter_statistics(hass, plant)
    await engine.async_refresh(full=True)
    total = engine.value(Period.YESTERDAY, "total")
    assert total is not None
    assert total.heat == pytest.approx(48.0) and total.electricity == pytest.approx(
        12.0
    )
    assert total.heat_sources == total.electricity_sources == {"counters"}
    assert engine.report["statistics"] == "ok"
    # An hourly run reads the last days again and keeps the older ones.
    await engine.async_refresh()
    assert engine.value(Period.YESTERDAY, "total") == total
    assert date(2026, 11, 11) in engine._counted[("total", "heat")]


async def test_a_start_during_the_day_takes_the_statistic_at_midnight(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch,
) -> None:
    plant, engine = await _engine(hass, freezer, monkeypatch, None)
    await _counter_statistics(hass, plant)
    hours = 5 * 24
    heat_midnight = START["gateway:total_heat_produced"] + 2.0 * hours
    power_midnight = START["gateway:total_electricity"] + 0.5 * hours
    # Ten hours later the counters stand higher.
    counters(plant, heat_midnight + 30.0, power_midnight + 7.5, TOTAL)
    counters(plant, 1000.0 + hours + 15.0, 300.0 + hours * 0.25 + 3.0, CH)
    engine.sync()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert engine._baseline_method == "statistics", engine._lookup
    today = engine.value(Period.TODAY, "total")
    assert today is not None
    assert today.heat == pytest.approx(30.0)
    assert today.electricity == pytest.approx(7.5)
    assert today.ratio == 4.0
    assert engine.diagnostics()["today_start"] == "statistics"


class _InstantRecorder:
    """The recorder of a test whose statistic answers before the lookup
    awaits it: the lookup started at midnight then runs to its end at once
    (it is an eager task)."""

    def __init__(self, hass: HomeAssistant, inner) -> None:
        self.hass = hass
        self.inner = inner

    def async_add_executor_job(self, target, *args):
        result = self.inner._db_executor.submit(target, *args).result()
        future = self.hass.loop.create_future()
        future.set_result(result)
        return future


@pytest.mark.parametrize("instant", [False, True], ids=["recorder", "instant"])
async def test_a_mode_not_read_before_midnight_takes_the_statistic(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch,
    instant: bool,
) -> None:
    """X98 (review 10-03): the heating collection was last read at 21:00, the
    total up to midnight. The total starts the day from its last reading,
    the heating from its statistic in the hour before midnight. Also when
    the statistic answers at once: the lookup starts only after the midnight
    reading of every mode is noted, so it sees the heating read today."""
    plant, engine = await _engine(hass, freezer, monkeypatch, None)
    await _counter_statistics(hass, plant)
    if instant:
        from homeassistant.components import recorder

        real = recorder.get_instance
        monkeypatch.setattr(
            recorder, "get_instance", lambda h: _InstantRecorder(h, real(h))
        )
    hours = 5 * 24
    plant.at = datetime(2026, 11, 14, 21, 0, tzinfo=Z).astimezone(UTC)
    freezer.move_to(plant.at)
    counters(plant, 1700.0, 450.0, TOTAL)
    counters(plant, 1100.0, 320.0, CH)
    engine.sync(plant.at)
    await hass.async_block_till_done(wait_background_tasks=True)
    for _ in range(35):  # 21:05 .. 23:55: only the total is read
        plant.later(5)
        counters(plant, 1700.0, 450.0, TOTAL)
        engine.sync(plant.at)
    plant.later(5)  # 00:00
    counters(plant, 1700.5, 450.1, TOTAL)
    counters(plant, 1121.0, 330.5, CH)
    engine.sync(plant.at)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert engine._baseline_method == "midnight_and_statistics", engine._lookup
    assert engine._baseline["total"] == pytest.approx((1700.0, 450.0))
    assert engine._baseline["ch"] == pytest.approx(
        (1000.0 + hours * 1.0, 300.0 + hours * 0.25)
    )
    today = engine.value(Period.TODAY, "ch", plant.at)
    assert today is not None
    assert today.heat == pytest.approx(1.0)
    assert today.electricity == pytest.approx(0.5)
    assert engine.diagnostics()["today_start"] == "midnight_and_statistics"


async def test_a_day_without_counter_statistics_is_not_counted_twice(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch,
) -> None:
    """Home Assistant off for a whole day: the counters' change of the next
    day carries that day's heat while the recordings fill the day itself.
    Next to a filled day only the recordings count, so nothing twice."""
    gap = date(2026, 11, 12)
    view = View(
        {
            "ch_heat": _span(FIRST, date(2026, 11, 14), 24.0),
            "ch_electricity": _span(FIRST, date(2026, 11, 14), 6.0),
        }
    )
    plant, engine = await _engine(hass, freezer, monkeypatch, view)
    await _counter_statistics(hass, plant, skip=gap)
    await engine.async_refresh(full=True)
    counted = engine._counted[("ch", "heat")]
    assert gap not in counted
    assert counted[date(2026, 11, 13)] == pytest.approx(48.0)  # two days
    month = engine.value(Period.CURRENT_MONTH, "ch")
    assert month is not None
    assert month.heat == pytest.approx(5 * 24.0)
    assert month.ratio == pytest.approx(4.0)
    # Away from the gap the counters still count first.
    yesterday = engine.value(Period.YESTERDAY, "ch")
    assert yesterday is not None and yesterday.heat_sources == {"counters"}
    before = engine.value(Period.YESTERDAY, "ch", datetime(2026, 11, 14, 9, tzinfo=Z))
    assert before is not None and before.heat_sources == {"local_recording"}


async def test_without_recordings_a_day_without_statistics_moves_to_the_next(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch,
) -> None:
    """Nothing fills the day: the next day's change keeps both days' heat
    (shifted, not lost)."""
    plant, engine = await _engine(hass, freezer, monkeypatch, None)
    await _counter_statistics(hass, plant, skip=date(2026, 11, 12))
    await engine.async_refresh(full=True)
    month = engine.value(Period.CURRENT_MONTH, "total")
    assert month is not None
    # 11 to 14 November from the counters (the first day is partial).
    assert month.heat == pytest.approx(4 * 48.0)
    assert month.electricity == pytest.approx(4 * 12.0)


# ------------------------------------------------------------ boiler (P14.4)
BOILER_RATES = {
    "gateway:total_heat_produced": 3.0,
    "heatSources:emon:totalConsumption:burner": 3.5,
    "gateway:total_electricity": 0.05,
}
# The counters at the start of ``FIRST``: at midnight of 15 November they
# stand 9, 10 and 0.2 kWh below the readings of the boiler's collections.
BOILER_START = {
    "gateway:total_heat_produced": 900.0 - 9.0 - 3.0 * 120,
    "heatSources:emon:totalConsumption:burner": 1000.0 - 10.0 - 3.5 * 120,
    "gateway:total_electricity": 20.0 - 0.2 - 0.05 * 120,
}


async def test_a_boilers_burner_statistics_without_recordings(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch,
) -> None:
    """P14.4: without recordings, the counters' statistics of the heat, the
    burner and the boiler's electricity give the days; after a start during
    the day, today starts at their statistic in the hour before midnight."""
    from tests.test_boiler_efficiency import counters as boiler_counters

    plant, engine = await _engine(hass, freezer, monkeypatch, None)
    boiler_counters(plant)
    entity_ids = await _counter_statistics(
        hass, plant, rates=BOILER_RATES, initial=BOILER_START
    )
    engine.track_boiler()
    await engine.async_refresh(full=True)
    assert (
        engine.counter_entities[("total", "fuel")]
        == entity_ids["heatSources:emon:totalConsumption:burner"]
    )
    yesterday = engine.boiler_value(Period.YESTERDAY, "total")
    assert yesterday is not None
    assert yesterday.amounts["boiler_heat"] == pytest.approx(72.0)
    assert yesterday.amounts["fuel"] == pytest.approx(84.0)
    assert yesterday.amounts["auxiliary"] == pytest.approx(1.2)
    assert yesterday.sources["fuel"] == {"counters"}
    # The first day of the statistics is incomplete and never counts.
    month = engine.boiler_value(Period.CURRENT_MONTH, "total")
    assert month is not None and month.days == 4
    assert month.amounts["fuel"] == pytest.approx(4 * 84.0)
    # A start during the day: today from the statistic before midnight.
    engine.sync()
    await hass.async_block_till_done(wait_background_tasks=True)
    assert engine._baseline_method == "statistics", engine._lookup
    today = engine.boiler_value(Period.TODAY, "total")
    assert today is not None
    assert today.amounts["boiler_heat"] == pytest.approx(9.0)
    assert today.amounts["fuel"] == pytest.approx(10.0)
    assert today.amounts["auxiliary"] == pytest.approx(0.2)
