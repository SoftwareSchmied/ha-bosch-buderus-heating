"""W5 (CT-G05): the energy history in Home Assistant's recorder.

A real setup of an RRC 2.0 room controller (``ct200-shapes.json``) with a
recorder: the history days become hourly rows at local midnight, energy as
running sums in kWh, the outdoor temperature as a mean. Expected, untested
on real hardware. The recorder is set up before Home Assistant, so this
module has no module-wide fixtures.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import rrc_energy_statistics
from custom_components.bosch_buderus_heating.pointt import ServiceUnavailable
from custom_components.bosch_buderus_heating.rrc_energy import (
    HOURLY_PATH,
    HistoryState,
    merge,
    parse_records,
    start_rebuild,
)
from custom_components.bosch_buderus_heating.rrc_energy_statistics import (
    CADENCE,
    START_DELAY,
    day_start,
    history_of,
)
from tests.helpers.rrc_cloud import RrcCloud
from tests.test_entry import _entry
from tests.test_rrc_energy_history import BETA6_FIELDS
from tests.test_rrc_energy_statistics import (
    ELECTRICITY,
    GAS_PRICE,
    GAS_TYPE,
    GW,
    HISTORY,
    OFFSET,
    advance,
    day_record,
    energy_view,
    history_cloud,
    legacy_setup_path,  # noqa: F401 - fixture
    reading,
    sid,
    start,
    stop,
    store_key,
)
from tests.test_start_counters import (
    recorder_runtime_annotations,  # noqa: F401 - fixture
)


async def test_the_history_becomes_sums_and_means_in_the_recorder(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
) -> None:
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import (
        get_metadata,
        statistics_during_period,
    )

    from tests.ha_recorder_helpers import async_wait_recording_done

    await hass.config.async_update(time_zone="Europe/Berlin")
    freezer.move_to(datetime(2026, 10, 28, 7, 0, tzinfo=UTC))
    # Across the end of summer time (25 October) and a gap (27 October). The
    # environmental energy (P14.3, U-33) is the heat less the electricity:
    # +3, -2 (below zero, the sum goes down), +4.
    items = [
        day_record(date(2026, 10, 24), eCh=2.0, gCh=1.0, T=8.0, pChH=5.0),
        day_record(date(2026, 10, 25), eCh=3.0, gCh=1.5, T=6.0, pChH=1.0),
        day_record(date(2026, 10, 26), eCh=4.0, gCh=0.5, T=-1.0, pChH=8.0),
        day_record(date(2026, 10, 28), eCh=9.0, gCh=9.0, T=0.0),  # today
    ]
    cloud = history_cloud(items, page=10)
    entry, stack = await start(hass, cloud)
    try:
        await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
        # The cycle is a background task; it reads the recorder first.
        await hass.async_block_till_done(wait_background_tasks=True)
        await async_wait_recording_done(hass)
        heating = await sid(hass, "heat_pump_electricity_heating")
        gas = await sid(hass, "gas_heating")
        temperature = await sid(hass, "outdoor_temperature")
        environmental = await sid(hass, "environmental_energy_total")
        rows = await get_instance(hass).async_add_executor_job(
            statistics_during_period,
            hass,
            datetime(2026, 10, 20, tzinfo=UTC),
            None,
            {heating, gas, temperature, environmental},
            "hour",
            None,
            {"sum", "mean", "state"},
        )
        starts = [dt_util.utc_from_timestamp(row["start"]) for row in rows[heating]]
        assert starts == [
            datetime(2026, 10, 23, 22, 0, tzinfo=UTC),
            datetime(2026, 10, 24, 22, 0, tzinfo=UTC),
            datetime(2026, 10, 25, 23, 0, tzinfo=UTC),
        ]
        assert [row["sum"] for row in rows[heating]] == [2.0, 5.0, 9.0]
        assert [row["sum"] for row in rows[gas]] == [1.0, 2.5, 3.0]
        assert [row["mean"] for row in rows[temperature]] == [8.0, 6.0, -1.0]
        assert [row["sum"] for row in rows[environmental]] == [3.0, 1.0, 5.0]
        metadata = await get_instance(hass).async_add_executor_job(get_metadata, hass)
        assert metadata[environmental][1]["has_sum"] is True
        assert metadata[environmental][1]["name"] == (
            "Environmental energy total (calculated, kWh expected)"
        )
        assert metadata[gas][1]["name"] == "Gas heating (kWh expected)"
        assert metadata[heating][1]["unit_of_measurement"] == "kWh"
        assert metadata[heating][1]["has_sum"] is True
        assert "expected" in metadata[heating][1]["name"]
        assert metadata[temperature][1]["unit_of_measurement"] == "°C"
        assert GW not in json.dumps(
            {key: value[1] for key, value in metadata.items()}, default=str
        )
        # Today is never imported: it is not complete yet.
        assert history_of(entry.runtime_data.coordinators[0]).state.last_day == (
            date(2026, 10, 26)
        )
    finally:
        await stop(hass, entry, stack)


async def recorded_rows(
    hass: HomeAssistant, ids: set[str], since: datetime
) -> dict[str, list[dict[str, Any]]]:
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import statistics_during_period

    from tests.ha_recorder_helpers import async_wait_recording_done

    # The cycle is a background task; it reads the recorder first.
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    return await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        since,
        None,
        ids,
        "hour",
        None,
        {"sum", "mean"},
    )


async def record_sums(
    hass: HomeAssistant, slug: str, sums: list[tuple[date, float]]
) -> str:
    """Rows of an earlier import of one statistic, at local midnight."""
    from homeassistant.components.recorder.models import (
        StatisticData,
        StatisticMeanType,
        StatisticMetaData,
    )
    from homeassistant.components.recorder.statistics import (
        async_add_external_statistics,
    )

    from tests.ha_recorder_helpers import async_wait_recording_done

    zone = dt_util.get_default_time_zone()
    statistic = await sid(hass, slug)
    async_add_external_statistics(
        hass,
        StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name="Heat pump electricity heating (kWh expected)",
            source="bosch_buderus_heating",
            statistic_id=statistic,
            unit_class="energy",
            unit_of_measurement="kWh",
        ),
        [StatisticData(start=day_start(day, zone), sum=total) for day, total in sums],
    )
    await async_wait_recording_done(hass)
    return statistic


def first_reading_fails_once(cloud: RrcCloud, error: Exception) -> None:
    """The first read of the history without a query (the start of a second
    reading) fails once; the reads by date answer as before."""
    plain = cloud.get_resource
    failures = [error]

    async def get(gateway_id, path, **kwargs):
        if path == HISTORY and failures:
            cloud.calls["GET", path] += 1
            raise failures.pop()
        return await plain(gateway_id, path, **kwargs)

    cloud.get_resource = get  # type: ignore[method-assign]


async def test_an_empty_import_state_continues_then_rewrites_the_sums(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
) -> None:
    """SYSTEM-05 and U-32: rows of an earlier import whose state is gone are
    continued at once; the second reading of the whole history then writes
    every sum anew from the recorded row before the first day the controller
    keeps. A server error at its start rewrites nothing; a recorded day the
    controller no longer has keeps the sum before it. No sum runs back."""
    await hass.config.async_update(time_zone="Europe/Berlin")
    freezer.move_to(datetime(2026, 10, 28, 7, 0, tzinfo=UTC))
    heating = await record_sums(
        hass,
        "heat_pump_electricity_heating",
        [
            (date(2026, 10, 23), 478.0),
            (date(2026, 10, 24), 480.0),
            (date(2026, 10, 25), 500.0),  # no longer in the history
        ],
    )
    temperature = await sid(hass, "outdoor_temperature")
    items = [
        day_record(date(2026, 10, 24), eCh=2.0, T=8.0),
        day_record(date(2026, 10, 26), eCh=4.0, T=-1.0),
        day_record(date(2026, 10, 27), eCh=5.0, T=2.0),
        day_record(date(2026, 10, 28), eCh=9.0, T=0.0),  # today
    ]
    cloud = history_cloud(items, page=10)
    first_reading_fails_once(cloud, ServiceUnavailable(503))
    since = datetime(2026, 10, 20, tzinfo=UTC)
    entry, stack = await start(hass, cloud)
    try:
        await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
        rows = await recorded_rows(hass, {heating, temperature}, since)
        # The recorded days stay as they were; the sum goes on from 500.
        assert [row["sum"] for row in rows[heating]] == [478, 480, 500, 504, 509]
        assert [row["mean"] for row in rows[temperature]] == [-1.0, 2.0]
        history = history_of(entry.runtime_data.coordinators[0])
        state = history.state
        assert state.reason == "reload_http_503"
        assert state.mode == "date" and state.server_errors == 0
        assert state.floor == date(2026, 10, 25)
        assert state.last_day == date(2026, 10, 27)
        assert state.rebuild is not None and not state.reloaded
        # The next cycle the second reading runs and rewrites every sum.
        await advance(hass, freezer, CADENCE + timedelta(minutes=1))
        rows = await recorded_rows(hass, {heating, temperature}, since)
        assert [row["sum"] for row in rows[heating]] == [478, 480, 480, 484, 489]
        assert [row["mean"] for row in rows[temperature]] == [8.0, -1.0, 2.0]
        state = history.state
        assert state.reloaded and state.rebuild is None and state.floor is None
        assert state.reason is None
        report = rrc_energy_statistics.diagnostics(entry.runtime_data.coordinators[0])
        assert report["reload"]["completed"] == 1
        # The next day goes on from the rewritten sums.
        cloud.history = [  # type: ignore[attr-defined]
            *items[:3],
            day_record(date(2026, 10, 28), eCh=1.0),
            day_record(date(2026, 10, 29), eCh=9.0),
        ]
        await advance(hass, freezer, timedelta(days=1))
        rows = await recorded_rows(hass, {heating}, since)
        assert [row["sum"] for row in rows[heating]][-1] == 490.0
    finally:
        await stop(hass, entry, stack)


async def test_a_beta6_store_reads_the_whole_history_once_gas_in_m3(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
    hass_storage,
) -> None:
    """U-32: an import stored by beta.6 (its last days, gas left out with the
    unit m³) gets every day of the history once, gas included, under the
    same statistic IDs; a restart afterwards reads nothing again."""
    await hass.config.async_update(time_zone="Europe/Berlin")
    freezer.move_to(datetime(2026, 10, 28, 7, 0, tzinfo=UTC))
    today = date(2026, 10, 28)
    days = [date(2026, 10, 20) + timedelta(days=n) for n in range(8)]
    items = [day_record(day, eCh=1.0, gCh=2.0) for day in days]
    # beta.6 imported the last four days without gas.
    stored = HistoryState(mode="date", firmware="05.04.00", gas_unit_confirmed=False)
    merge(stored, parse_records([day_record(day) for day in days[4:]])[0], today)
    stored.cursor = stored.last_day
    stored.statistics_checked = True
    data = {
        key: value for key, value in stored.to_dict().items() if key in BETA6_FIELDS
    }
    heating = await record_sums(
        hass,
        "heat_pump_electricity_heating",
        [(day, float(n + 1)) for n, day in enumerate(days[4:])],
    )
    entry = _entry(hass)
    key = await store_key(hass, entry.entry_id)
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key, "data": data}
    cloud = history_cloud([*items, day_record(today)], page=10, gas_unit="m3")
    since = datetime(2026, 10, 1, tzinfo=UTC)
    entry, stack = await start(hass, cloud, entry)
    # The set-up saves some stores without delay, due at the frozen time
    # itself; the event loop never reaches it (below the clock's resolution
    # at this time) and spins until the time moves, while the recorder below
    # works in its thread. That made the test take many times as long; in CI
    # it ran into the 120 s limit.
    freezer.tick(timedelta(milliseconds=1))
    gas = await sid(hass, "gas_heating")
    try:
        before = await recorded_rows(hass, {heating, gas}, since)
        assert [row["sum"] for row in before[heating]] == [1.0, 2.0, 3.0, 4.0]
        assert gas not in before
        await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
        rows = await recorded_rows(hass, {heating, gas}, since)
        assert [row["sum"] for row in rows[heating]] == [float(n) for n in range(1, 9)]
        assert [row["sum"] for row in rows[gas]] == [2.0 * n for n in range(1, 9)]
        zone = dt_util.get_default_time_zone()
        assert [dt_util.utc_from_timestamp(row["start"]) for row in rows[gas]] == [
            day_start(day, zone) for day in days
        ]
        history = history_of(entry.runtime_data.coordinators[0])
        assert history.state.reloaded and history.state.rebuilds == 1
        assert history.state.gas_unit == "m3"
        assert cloud.history_queries.count({}) == 1  # type: ignore[attr-defined]
    finally:
        await stop(hass, entry, stack)
    cloud.history_queries.clear()  # type: ignore[attr-defined]
    entry, stack = await start(hass, cloud, entry)
    try:
        await advance(hass, freezer, timedelta(hours=4))
        assert cloud.history_queries  # type: ignore[attr-defined]
        assert {} not in cloud.history_queries  # type: ignore[attr-defined]
        rows = await recorded_rows(hass, {gas}, since)
        assert [row["sum"] for row in rows[gas]][-1] == 16.0
    finally:
        await stop(hass, entry, stack)


async def test_a_beta6_store_prices_the_rewritten_gas_in_the_unit_of_the_controller(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
    hass_storage,
) -> None:
    """U-32 with P14.8: beta.6 stored when it last checked the gas unit (two
    hours before the update), but not the unit. The first cycle after the
    start reads the unit m³ before any price, and the rewritten gas costs
    are the gas in m³ times the price per m³."""
    await hass.config.async_update(time_zone="Europe/Berlin")
    now = datetime(2026, 10, 28, 7, 0, tzinfo=UTC)
    freezer.move_to(now)
    today = date(2026, 10, 28)
    days = [date(2026, 10, 20) + timedelta(days=n) for n in range(8)]
    items = [day_record(day, eCh=1.0, gCh=2.0) for day in days]
    stored = HistoryState(mode="date", firmware="05.04.00", gas_unit_confirmed=False)
    merge(stored, parse_records([day_record(day) for day in days[4:]])[0], today)
    stored.cursor = stored.last_day
    stored.statistics_checked = True
    stored.gas_checked_at = now - timedelta(hours=2)
    data = {
        key: value
        for key, value in json.loads(json.dumps(stored.to_dict())).items()
        if key in BETA6_FIELDS
    }
    assert data["gas_checked_at"] is not None
    entry = _entry(hass)
    key = await store_key(hass, entry.entry_id)
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key, "data": data}
    cloud = history_cloud(
        [*items, day_record(today)], page=10, gas_unit="m3", heat_source="Boiler"
    )
    readings = {
        GAS_PRICE: reading(GAS_PRICE, 1.20),
        GAS_TYPE: reading(GAS_TYPE, "natural"),
    }
    since = datetime(2026, 10, 1, tzinfo=UTC)
    with energy_view(readings) as units:
        entry, stack = await start(hass, cloud, entry)
        try:
            await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
            cost = await sid(hass, "gas_heating_cost")
            rows = await recorded_rows(hass, {cost}, since)
            history = history_of(entry.runtime_data.coordinators[0])
            assert history.state.reloaded, history.state.reason
            assert units and units[0] == "m3"
            # 2 kWh a day of natural gas at 1.20 per m³.
            per_day = 2.0 * 0.12307692 * 1.20
            assert [row["sum"] for row in rows[cost]] == pytest.approx(
                [per_day * n for n in range(1, 9)], abs=1e-6
            )
        finally:
            await stop(hass, entry, stack)


@pytest.mark.parametrize(
    ("heat_source", "prices", "held"),
    [
        ("Heatpump", {}, False),
        ("Hybrid", {rrc_energy_statistics.HYBRID_GAS_PATH: 0.12}, False),
        ("Boiler", {GAS_PRICE: 1.20}, True),
    ],
    ids=["heat_pump_without_gas_price", "hybrid_gas_tariff", "gas_price_per_unit"],
)
async def test_a_beta6_store_waits_for_an_unanswered_gas_unit_only_for_its_price(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
    hass_storage,
    heat_source,
    prices,
    held,
) -> None:
    """After the update from beta.6 the gas unit is read again, and the
    controller answers it with HTTP 500. Where no price follows the unit (a
    heat pump without a gas price, the per-kWh gas tariff of a hybrid
    system), the first cycle after the start reads the whole history as
    before; only a gas price per unit of the selected gas unit waits for it."""
    await hass.config.async_update(time_zone="Europe/Berlin")
    now = datetime(2026, 10, 28, 7, 0, tzinfo=UTC)
    freezer.move_to(now)
    today = date(2026, 10, 28)
    days = [date(2026, 10, 20) + timedelta(days=n) for n in range(8)]
    items = [day_record(day, eCh=1.0) for day in days]
    stored = HistoryState(mode="date", firmware="05.04.00", gas_unit_confirmed=False)
    merge(stored, parse_records([day_record(day) for day in days[4:]])[0], today)
    stored.cursor = stored.last_day
    stored.statistics_checked = True
    stored.gas_checked_at = now - timedelta(hours=2)
    data = {
        key: value
        for key, value in json.loads(json.dumps(stored.to_dict())).items()
        if key in BETA6_FIELDS
    }
    entry = _entry(hass)
    key = await store_key(hass, entry.entry_id)
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key, "data": data}
    cloud = history_cloud([*items, day_record(today)], page=10, heat_source=heat_source)
    plain_get = cloud.get_resource

    async def unit_down(gateway_id, path, **kwargs):
        if path == "/energy/gas/unit":
            raise ServiceUnavailable(500)
        return await plain_get(gateway_id, path, **kwargs)

    cloud.get_resource = unit_down  # type: ignore[method-assign]
    readings = {path: reading(path, value) for path, value in prices.items()}
    since = datetime(2026, 10, 1, tzinfo=UTC)
    with energy_view(readings):
        entry, stack = await start(hass, cloud, entry)
        try:
            await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
            heating = await sid(hass, "heat_pump_electricity_heating")
            rows = await recorded_rows(hass, {heating}, since)
            history = history_of(entry.runtime_data.coordinators[0])
            assert history.state.gas_unit is None
            if held:
                assert history.state.reason == "gas_unit_open"
                assert heating not in rows
                assert not cloud.history_queries  # type: ignore[attr-defined]
            else:
                assert history.state.reason is None, history.state.reason
                assert history.state.reloaded
                assert [row["sum"] for row in rows[heating]] == [
                    float(n) for n in range(1, 9)
                ]
        finally:
            await stop(hass, entry, stack)


async def test_a_stored_reason_of_the_second_reading_does_not_block_it_after_a_restart(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
    hass_storage,
) -> None:
    """U-32: an import stored while its second reading by entry waited for a
    usable number of entries (its reason stored with it) reads the whole
    history in the first cycle after the start and rewrites every sum."""
    await hass.config.async_update(time_zone="Europe/Berlin")
    freezer.move_to(datetime(2026, 10, 28, 7, 0, tzinfo=UTC))
    today = date(2026, 10, 28)
    days = [date(2026, 10, 20) + timedelta(days=n) for n in range(8)]
    items = [day_record(day, eCh=1.0) for day in days]
    stored = HistoryState(mode="date", firmware="05.04.00", gas_unit_confirmed=True)
    merge(stored, parse_records(items[4:])[0], today)
    stored.cursor = stored.last_day
    stored.statistics_checked = True
    shadow = start_rebuild(stored, "history")
    shadow.mode = "entry"
    shadow.switched = True
    shadow.reason = "history_entries_invalid"
    data = json.loads(json.dumps(stored.to_dict()))
    assert data["rebuild"]["reason"] == "history_entries_invalid"
    heating = await record_sums(
        hass,
        "heat_pump_electricity_heating",
        [(day, float(n + 1)) for n, day in enumerate(days[4:])],
    )
    entry = _entry(hass)
    key = await store_key(hass, entry.entry_id)
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key, "data": data}
    cloud = history_cloud([*items, day_record(today)], page=10)
    since = datetime(2026, 10, 1, tzinfo=UTC)
    entry, stack = await start(hass, cloud, entry)
    try:
        await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
        rows = await recorded_rows(hass, {heating}, since)
        assert [row["sum"] for row in rows[heating]] == [float(n) for n in range(1, 9)]
        state = history_of(entry.runtime_data.coordinators[0]).state
        assert state.reloaded and state.rebuild is None, state.reason
        assert state.reason is None and state.rebuilds == 1
        assert {"entry": 0} in cloud.history_queries  # type: ignore[attr-defined]
    finally:
        await stop(hass, entry, stack)


async def test_a_recorded_sum_the_second_reading_does_not_find_goes_on(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
    hass_storage,
) -> None:
    """U-32: cooling recorded by an earlier import whose days the controller
    no longer keeps is left as recorded by the second reading and goes on
    from its sum on the next day with cooling, never from zero."""
    await hass.config.async_update(time_zone="Europe/Berlin")
    freezer.move_to(datetime(2026, 10, 28, 7, 0, tzinfo=UTC))
    today = date(2026, 10, 28)
    days = [date(2026, 10, 20) + timedelta(days=n) for n in range(8)]
    items = [
        day_record(day, **({"eCo": 2.0} if n < 2 else {})) for n, day in enumerate(days)
    ]
    stored = HistoryState(mode="date", firmware="05.04.00", gas_unit_confirmed=True)
    merge(stored, parse_records(items)[0], today)
    stored.cursor = stored.last_day
    stored.statistics_checked = True
    data = {
        key: value for key, value in stored.to_dict().items() if key in BETA6_FIELDS
    }
    heating = await record_sums(
        hass,
        "heat_pump_electricity_heating",
        [(day, float(n + 1)) for n, day in enumerate(days)],
    )
    cooling = await record_sums(
        hass,
        "heat_pump_electricity_cooling",
        [(days[0], 2.0), (days[1], 4.0)],
    )
    entry = _entry(hass)
    key = await store_key(hass, entry.entry_id)
    hass_storage[key] = {"version": 1, "minor_version": 1, "key": key, "data": data}
    # The controller keeps its last five days only, without cooling.
    kept = [day_record(day) for day in days[3:]]
    cloud = history_cloud([*kept, day_record(today)], page=10)
    since = datetime(2026, 10, 1, tzinfo=UTC)
    entry, stack = await start(hass, cloud, entry)
    try:
        await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
        rows = await recorded_rows(hass, {heating, cooling}, since)
        history = history_of(entry.runtime_data.coordinators[0])
        assert history.state.reloaded, history.state.reason
        assert [row["sum"] for row in rows[heating]] == [float(n) for n in range(1, 9)]
        assert [row["sum"] for row in rows[cooling]] == [2.0, 4.0]
        cloud.history = [  # type: ignore[attr-defined]
            *kept,
            day_record(today, eCo=1.0),
            day_record(today + timedelta(days=1)),
        ]
        await advance(hass, freezer, timedelta(days=1))
        rows = await recorded_rows(hass, {heating, cooling}, since)
        assert [row["sum"] for row in rows[cooling]] == [2.0, 4.0, 5.0]
        assert [row["sum"] for row in rows[heating]][-1] == 9.0
    finally:
        await stop(hass, entry, stack)


@pytest.mark.parametrize(
    ("zone_name", "now", "day", "count"),
    [
        # The end of summer time: 25 hours, local 2:00 comes twice.
        (
            "Europe/Berlin",
            datetime(2026, 10, 26, 7, tzinfo=UTC),
            date(2026, 10, 25),
            24,
        ),
        # Its start: 23 hours, local 2:00 does not exist.
        ("Europe/Berlin", datetime(2026, 3, 30, 7, tzinfo=UTC), date(2026, 3, 29), 23),
        # A zone half an hour off the UTC hours.
        ("Asia/Kolkata", datetime(2026, 10, 21, 7, tzinfo=UTC), date(2026, 10, 20), 24),
    ],
)
async def test_hourly_values_become_hourly_rows_in_the_recorder(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
    zone_name,
    now,
    day,
    count,
) -> None:
    """P14.6: a completed day with its hours, read over two pages, becomes a
    row at the top of each UTC hour of its local hours; two local hours on
    one UTC hour keep the later. The day before stays one row."""
    await hass.config.async_update(time_zone=zone_name)
    freezer.move_to(now)
    zone = dt_util.get_time_zone(zone_name)
    assert zone is not None
    before = day - timedelta(days=1)
    items = [
        day_record(before, eCh=10.0),
        day_record(day, eCh=12.0),
        day_record(day + timedelta(days=1), eCh=1.0),  # today
    ]
    cloud = history_cloud(items, page=10)
    hours = [
        {"d": day.strftime("%d-%m-%Y"), "h": str(hour), "eCh": 0.5, "T": 4.0}
        for hour in range(24)
    ]

    def hourly(query: dict[str, object]) -> dict[str, object]:
        if not query:
            return {"values": hours[:12], "next": "12"}
        assert query == {"next": 12}
        return {"values": hours[12:]}

    cloud.payloads[HOURLY_PATH] = hourly
    heating = await sid(hass, "heat_pump_electricity_heating")
    entry, stack = await start(hass, cloud)
    try:
        await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
        rows = await recorded_rows(hass, {heating}, now - timedelta(days=5))
        expected: dict[datetime, float] = {}
        for hour in range(24):
            local = datetime.combine(day, time(hour), tzinfo=zone)
            start_utc = local.astimezone(UTC).replace(minute=0)
            expected[start_utc] = 10.0 + 0.5 * (hour + 1)
        found = {
            dt_util.utc_from_timestamp(row["start"]): row["sum"]
            for row in rows[heating]
        }
        assert found.pop(day_start(before, zone)) == 10.0
        assert len(found) == count
        assert found == expected
        assert max(found.values()) == 22.0
        assert cloud.calls["GET+", HOURLY_PATH] == 2
        history = history_of(entry.runtime_data.coordinators[0])
        assert history.state.hourly_days == {day}
    finally:
        await stop(hass, entry, stack)


async def test_a_new_correction_factor_rewrites_the_boiler_sums_and_their_costs(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
) -> None:
    """U-35: 100 -> 90 reads the history again once; the boiler heat, the gas
    and its costs of every day are rewritten with the factor, the heat pump
    values stay as they were; the same factor again changes nothing."""
    await hass.config.async_update(time_zone="Europe/Berlin")
    freezer.move_to(datetime(2026, 10, 28, 7, 0, tzinfo=UTC))
    days = [date(2026, 10, 24) + timedelta(days=n) for n in range(4)]
    items = [
        {
            "d": day.strftime("%d-%m-%Y"),
            "T": 5.0,
            "pChB": 10.0,
            "gCh": 20.0,
            "eCh": 3.0,
        }
        for day in (*days, date(2026, 10, 28))
    ]
    cloud = history_cloud(items, page=10, heat_source="Boiler")
    readings = {
        OFFSET: reading(OFFSET, 100, minValue=0, maxValue=200),
        ELECTRICITY: reading(ELECTRICITY, 0.30),
        GAS_PRICE: reading(GAS_PRICE, 0.10),
    }
    slugs = (
        "gas_heating",
        "boiler_heat_heating",
        "heat_pump_electricity_heating",
        "gas_heating_cost",
        "heat_pump_electricity_heating_cost",
    )
    with energy_view(readings):
        entry, stack = await start(hass, cloud)
        ids = {slug: await sid(hass, slug) for slug in slugs}
        since = datetime(2026, 10, 20, tzinfo=UTC)

        async def sums() -> dict[str, list[float]]:
            rows = await recorded_rows(hass, set(ids.values()), since)
            return {
                slug: [round(row["sum"], 6) for row in rows[ids[slug]]]
                for slug in slugs
            }

        try:
            await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
            assert await sums() == {
                "gas_heating": [20.0, 40.0, 60.0, 80.0],
                "boiler_heat_heating": [10.0, 20.0, 30.0, 40.0],
                "heat_pump_electricity_heating": [3.0, 6.0, 9.0, 12.0],
                "gas_heating_cost": [2.0, 4.0, 6.0, 8.0],
                "heat_pump_electricity_heating_cost": [0.9, 1.8, 2.7, 3.6],
            }
            readings[OFFSET] = reading(OFFSET, 90, minValue=0, maxValue=200)
            await advance(hass, freezer, CADENCE + timedelta(minutes=1))
            rewritten = {
                "gas_heating": [18.0, 36.0, 54.0, 72.0],
                "boiler_heat_heating": [9.0, 18.0, 27.0, 36.0],
                "heat_pump_electricity_heating": [3.0, 6.0, 9.0, 12.0],
                "gas_heating_cost": [1.8, 3.6, 5.4, 7.2],
                "heat_pump_electricity_heating_cost": [0.9, 1.8, 2.7, 3.6],
            }
            assert await sums() == rewritten
            history = history_of(entry.runtime_data.coordinators[0])
            assert history.state.rebuilds == 1
            assert history.state.offset_percent == 90.0
            await advance(hass, freezer, CADENCE + timedelta(minutes=1))
            assert await sums() == rewritten
            assert history.state.rebuilds == 1
        finally:
            await stop(hass, entry, stack)
