"""P14.3: the calculated values of a room controller's energy history with a
real recorder.

A real setup of an RRC 2.0 room controller (``ct200-shapes.json``, a hybrid
plant) whose history import writes real statistics; the sensors read the sums
of their periods back from the recorder, across a month boundary in a time
zone east of UTC and with a day below zero environmental energy. Values are
synthetic and expected, untested on real hardware. The recorder is set up
before Home Assistant, so this module has no module-wide fixtures.
"""

from __future__ import annotations

import gc
import weakref
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.rrc_energy_metric_sensors import (
    MetricsEngine,
    RrcEnergyMetricSensor,
    metric_name,
)
from custom_components.bosch_buderus_heating.rrc_energy_metrics import (
    MetricKey,
    metric_values,
)
from custom_components.bosch_buderus_heating.rrc_energy_statistics import (
    CADENCE,
    START_DELAY,
    history_of,
)
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches, load_tree
from tests.test_entry import _entry
from tests.test_rrc_energy_statistics import (
    GW,
    HISTORY,
    advance,
    day_record,
    history_cloud,
    legacy_setup_path,  # noqa: F401 - fixture
    start,
    stop,
)
from tests.test_start_counters import (
    recorder_runtime_annotations,  # noqa: F401 - fixture
)

MODULE = "custom_components.bosch_buderus_heating.rrc_energy_metric_sensors"
UNIQUE = f"{GW}:energy:history:"
# Days of a hybrid plant, synthetic. 1 November: the heat pump made less
# hot water than it used electricity (environmental energy below zero).
ITEMS = [
    day_record(
        date(2026, 10, 30),
        pChH=10.0,
        eCh=2.0,
        pChB=20.0,
        gCh=22.0,
        eChB=0.5,
        aCh=0.3,
        pS=1.0,
    ),
    day_record(
        date(2026, 10, 31),
        pChH=12.0,
        eCh=3.0,
        pHwH=4.0,
        eHw=1.5,
        pChB=10.0,
        gCh=11.0,
        eChB=0.2,
    ),
    day_record(
        date(2026, 11, 1),
        pChH=3.0,
        eCh=1.0,
        pHwH=1.0,
        eHw=3.0,
        pChB=5.0,
        gCh=6.0,
    ),
    day_record(
        date(2026, 11, 2),
        pChH=9.0,
        eCh=2.0,
        pCo=10.0,
        eCo=4.0,
        pChB=4.0,
        gCh=5.0,
        eChB=0.1,
    ),
    day_record(date(2026, 11, 3), pChH=99.0, eCh=1.0, pChB=99.0, gCh=1.0),  # today
]


def history_reads(cloud: RrcCloud) -> int:
    """The reads of the history itself (not of the energy settings)."""
    return cloud.calls["GET", HISTORY] + cloud.calls["GET?", HISTORY]


def _metric_ids(hass: HomeAssistant, entry) -> set[str]:
    return {
        item.unique_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if item.unique_id.startswith(UNIQUE)
    }


def _state(hass: HomeAssistant, role: str, period: str):
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{UNIQUE}{role}_{period}"
    )
    assert entity_id is not None, role
    return hass.states.get(entity_id)


@pytest.fixture
def engines(monkeypatch: pytest.MonkeyPatch) -> list[MetricsEngine]:
    """Every engine started in the test, in order."""
    started: list[MetricsEngine] = []
    original = MetricsEngine.start

    def start(self: MetricsEngine) -> None:
        started.append(self)
        original(self)

    monkeypatch.setattr(MetricsEngine, "start", start)
    return started


def engine_of(engines: list[MetricsEngine], coordinator) -> MetricsEngine | None:
    """The running engine of this coordinator."""
    found = [
        engine
        for engine in engines
        if engine._coordinator is coordinator and not engine._stopped
    ]
    return found[-1] if found else None


async def _settle(hass: HomeAssistant) -> None:
    from tests.ha_recorder_helpers import async_wait_recording_done

    for _ in range(3):
        await hass.async_block_till_done(wait_background_tasks=True)
        await async_wait_recording_done(hass)


async def test_the_periods_come_from_the_recorded_statistics(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
    engines: list[MetricsEngine],
) -> None:
    await hass.config.async_update(time_zone="Europe/Berlin")
    # 22:40 in Berlin: the first cycle runs before midnight.
    freezer.move_to(datetime(2026, 11, 3, 21, 40, tzinfo=UTC))
    cloud = history_cloud(ITEMS, page=10)
    entry, stack = await start(hass, cloud)
    try:
        coordinator = entry.runtime_data.coordinators[0]
        # Before the first import nothing is known: no calculated value yet.
        assert _metric_ids(hass, entry) == set()
        assert engine_of(engines, coordinator).sums is None
        await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
        await _settle(hass)
        engine = engine_of(engines, coordinator)
        assert engine is not None
        assert engine.today == date(2026, 11, 3)
        assert engine.sums is not None
        current = engine.sums["current_month"]
        # 1 November starts at 23:00 UTC on 31 October (Berlin): it belongs
        # to November, not to October.
        assert current["heat_pump_heat_heating"] == 12.0
        assert current["boiler_heat_heating"] == 9.0
        assert current["heat_pump_heat_hot_water"] == 1.0
        # Recorded before the month, nothing in it: zero, not missing.
        assert current["solar_electricity_produced"] == 0.0
        previous = engine.sums["previous_month"]
        assert previous["heat_pump_heat_heating"] == 22.0
        assert previous["solar_electricity_produced"] == 1.0
        assert engine.sums["previous_year"]["heat_pump_heat_heating"] is None
        assert engine.sums["current_year"]["gas_heating"] == 44.0

        cop = _state(hass, "rrc_energy_cop_total", "current_month")
        # (12 + 1 + 10) / (3 + 3 + 4)
        assert float(cop.state) == 2.3
        assert cop.name.endswith("Total \N{EN DASH} COP this month (calculated)")
        assert cop.attributes["environmental_energy_kwh"] == 13.0
        assert cop.attributes["days"] == 2
        assert cop.attributes["period_start"] == "2026-11-01"
        assert cop.attributes["unit_basis"] == "kwh_expected"
        assert GW not in str(cop.attributes)
        previous_cop = _state(hass, "rrc_energy_cop_total", "previous_month")
        # (22 + 4) / (5 + 1.5), the electric heater left out
        assert float(previous_cop.state) == 4.0
        assert previous_cop.attributes["electric_heater_kwh"] == 0.3
        assert previous_cop.attributes["missing_days"] == 29
        assert _state(hass, "rrc_energy_cop_total", "previous_year").state == (
            "unknown"
        )
        assert (
            _state(hass, "rrc_energy_cop_total", "previous_year").attributes["reason"]
            == "no_data"
        )
        efficiency = _state(hass, "rrc_energy_boiler_efficiency_total", "current_month")
        # R-02: 9 / 11 x 100, the fuel alone; the electricity is shown.
        assert float(efficiency.state) == round(9 / 11 * 100, 1) == 81.8
        assert efficiency.attributes["unit_of_measurement"] == "%"
        assert efficiency.attributes["auxiliary_electricity_kwh"] == 0.1
        assert efficiency.attributes["auxiliary_electricity_included"] is False
        year = _state(hass, "rrc_energy_boiler_efficiency_total", "current_year")
        # 39 / 44 x 100
        assert float(year.state) == round(39 / 44 * 100, 1)

        # Disabled by default: the categories and the heat split, which the
        # engine calculates all the same.
        registry = er.async_get(hass)
        for role in (
            "rrc_energy_cop_heating",
            "rrc_energy_cop_hot_water",
            "rrc_energy_cop_cooling",
            "rrc_energy_boiler_efficiency_heating",
            "rrc_energy_heat_split",
        ):
            entity_id = registry.async_get_entity_id(
                "sensor", DOMAIN, f"{UNIQUE}{role}_current_month"
            )
            assert entity_id is not None, role
            assert registry.async_get(entity_id).disabled_by is (
                er.RegistryEntryDisabler.INTEGRATION
            )
        # No boiler hot water values in the history: no such value (E-075).
        assert not any(
            "efficiency_hot_water" in key for key in _metric_ids(hass, entry)
        )
        assert len(_metric_ids(hass, entry)) == 7 * 4

        hot_water, attributes = metric_values(MetricKey("cop", "hot_water"), current)
        assert hot_water == 0.33
        assert attributes["environmental_energy_kwh"] == -2.0
        split, split_attributes = metric_values(MetricKey("heat_split"), current)
        # heat pump heat 23 over boiler 9 + 23
        assert split == round(23 / 32 * 100, 1)
        assert split_attributes["environmental_kwh"] == 13.0

        # A new day reads the periods again, without a request to the cloud.
        readings = engine.readings
        requests = history_reads(cloud)
        await advance(hass, freezer, timedelta(hours=1, minutes=5))
        await _settle(hass)
        assert engine.today == date(2026, 11, 4)
        assert engine.readings == readings + 1
        assert history_reads(cloud) == requests
    finally:
        await stop(hass, entry, stack)


async def test_after_a_restart_the_values_come_back_without_an_import(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
    engines: list[MetricsEngine],
) -> None:
    await hass.config.async_update(time_zone="Europe/Berlin")
    freezer.move_to(datetime(2026, 11, 3, 7, 0, tzinfo=UTC))
    cloud = history_cloud(ITEMS, page=10)
    entry, stack = await start(hass, cloud)
    try:
        await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
        await _settle(hass)
        assert engine_of(engines, entry.runtime_data.coordinators[0]).readings >= 1
    finally:
        await stop(hass, entry, stack)
    requests = history_reads(cloud)
    entry, stack = await start(hass, cloud, entry=entry)
    try:
        await _settle(hass)
        coordinator = entry.runtime_data.coordinators[0]
        engine = engine_of(engines, coordinator)
        assert engine is not None and engine.readings == 1
        assert float(_state(hass, "rrc_energy_cop_total", "current_month").state) == 2.3
        # No import cycle ran: the values come from the recorder alone.
        assert history_reads(cloud) == requests
        assert history_of(coordinator).state.cycles == 1
    finally:
        await stop(hass, entry, stack)


async def test_an_unloaded_controller_is_not_kept_in_memory(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
) -> None:
    """A reload leaves nothing of the old coordinator behind: neither its
    engine nor anything else of the calculated values holds it."""
    await hass.config.async_update(time_zone="Europe/Berlin")
    freezer.move_to(datetime(2026, 11, 3, 7, 0, tzinfo=UTC))
    cloud = history_cloud(ITEMS, page=10)
    entry, stack = await start(hass, cloud)
    try:
        await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
        await _settle(hass)
        assert _metric_ids(hass, entry)
        old = weakref.ref(entry.runtime_data.coordinators[0])
    finally:
        await stop(hass, entry, stack)
    entry, stack = await start(hass, cloud, entry=entry)
    try:
        await _settle(hass)
        assert entry.runtime_data.coordinators[0] is not old()
        gc.collect()
        assert old() is None
    finally:
        await stop(hass, entry, stack)


async def test_a_failed_reading_keeps_the_last_values(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
    caplog,
    engines: list[MetricsEngine],
) -> None:
    """The recorder cannot be read after a later import cycle: the values of
    the last reading stay; the next cycle reads again."""
    await hass.config.async_update(time_zone="Europe/Berlin")
    freezer.move_to(datetime(2026, 11, 3, 7, 0, tzinfo=UTC))
    cloud = history_cloud(ITEMS, page=10)
    entry, stack = await start(hass, cloud)
    try:
        await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
        await _settle(hass)
        coordinator = entry.runtime_data.coordinators[0]
        engine = engine_of(engines, coordinator)
        assert engine is not None
        readings = engine.readings
        sums = engine.sums
        assert sums is not None
        cycles = history_of(coordinator).state.cycles
        with patch(f"{MODULE}._read_sums", side_effect=OSError("database locked")):
            await advance(hass, freezer, CADENCE)
            await _settle(hass)
        assert history_of(coordinator).state.cycles == cycles + 1
        assert engine.readings == readings
        assert engine.sums == sums
        assert "could not be read" in caplog.text
        assert float(_state(hass, "rrc_energy_cop_total", "current_month").state) == 2.3
        await advance(hass, freezer, CADENCE)
        await _settle(hass)
        assert history_of(coordinator).state.cycles == cycles + 2
        assert engine.readings == readings + 1
    finally:
        await stop(hass, entry, stack)


async def test_a_heat_pump_alone_has_no_boiler_values(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
) -> None:
    await hass.config.async_update(time_zone="UTC")
    freezer.move_to(datetime(2026, 11, 3, 7, 0, tzinfo=UTC))
    items = [
        day_record(date(2026, 11, 1), pChH=8.0, eCh=2.0),
        day_record(date(2026, 11, 2), pChH=6.0, eCh=2.0, pS=3.0),
    ]
    cloud = history_cloud(items, page=10, heat_source="HeatPump")
    entry, stack = await start(hass, cloud)
    try:
        await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
        await _settle(hass)
        assert float(_state(hass, "rrc_energy_cop_total", "current_month").state) == 3.5
        unique_ids = _metric_ids(hass, entry)
        assert len(unique_ids) == 8  # COP total and heating, four periods
        assert not any("efficiency" in key or "split" in key for key in unique_ids)
    finally:
        await stop(hass, entry, stack)


async def test_a_pointt_gateway_gets_no_room_controller_values(
    hass: HomeAssistant,
    enable_custom_integrations,
    freezer,
    engines: list[MetricsEngine],
) -> None:
    """S11: a K40 heat pump gateway has no history import and none of these
    values; its own performance factors are not touched."""
    freezer.move_to(datetime(2026, 11, 3, 7, 0, tzinfo=UTC))
    cloud = RrcCloud(
        load_tree("captures/k40-cloud-2026-11-05.json"),
        forbidden=set(),
        missing_as_500=False,
    )
    entry = _entry(hass)
    stack = cloud_patches(cloud, Clock(), Gateway(GW))
    try:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
        coordinator = entry.runtime_data.coordinators[0]
        assert history_of(coordinator) is None
        assert engine_of(engines, coordinator) is None
        unique_ids = [
            item.unique_id
            for item in er.async_entries_for_config_entry(
                er.async_get(hass), entry.entry_id
            )
        ]
        assert unique_ids
        assert not any(":energy:history:" in key for key in unique_ids)
        assert not any("rrc_energy" in key for key in unique_ids)
        assert not any(path.startswith("/energy") for path in cloud.all_requested())
    finally:
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        stack.close()


def test_before_the_first_reading_the_reason_is_history_loading() -> None:
    coordinator = SimpleNamespace(
        gateway=SimpleNamespace(gateway_id=GW),
        hass=SimpleNamespace(config=SimpleNamespace(language="de")),
    )
    engine = MetricsEngine.__new__(MetricsEngine)
    engine.sums = None
    engine.today = None
    sensor = RrcEnergyMetricSensor(
        coordinator,  # type: ignore[arg-type]
        engine,
        MetricKey("boiler_efficiency", "heating"),
        "previous_year",
    )
    assert sensor.native_value is None
    assert sensor.extra_state_attributes == {"reason": "history_loading"}
    assert sensor.unique_id == (
        f"{GW}:energy:history:rrc_energy_boiler_efficiency_heating_previous_year"
    )
    assert sensor.translation_key == "rrc_energy_boiler_efficiency"
    assert sensor.name == "Heizung \N{EN DASH} Kesselwirkungsgrad Vorjahr (berechnet)"
    assert sensor.entity_registry_enabled_default is False
    assert sensor.native_unit_of_measurement == "%"


def test_the_names_end_with_calculated() -> None:
    for language, ending in (("en", "(calculated)"), ("de", "(berechnet)")):
        for metric in (
            MetricKey("cop", "cooling"),
            MetricKey("boiler_efficiency", "total"),
            MetricKey("heat_split"),
        ):
            for period in (
                "current_month",
                "previous_month",
                "current_year",
                "previous_year",
            ):
                assert metric_name(language, metric, period).endswith(ending)
    assert metric_name("en", MetricKey("heat_split"), "current_year") == (
        "Heat pump share of heat this year (calculated)"
    )
    assert metric_name("en", MetricKey("cop", "cooling"), "previous_month") == (
        "Cooling \N{EN DASH} COP previous month (calculated)"
    )
