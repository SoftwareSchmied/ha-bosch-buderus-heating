"""P24 C: a heat counter's change over a period is never a negative heat.

The hot water heat counter of a heat pump falls in every defrost by the heat
the defrost takes from the cylinder (statistics class ``total``). On a day
without a hot water charge its change is only that withdrawal (-0.18 kWh on
a real installation), while the plant's own recording has 0 for that day.
The counter's statistics are written to the real recorder.
"""

from __future__ import annotations

from datetime import UTC, date, timedelta

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.recordings import Period
from custom_components.bosch_buderus_heating.recordings.measures import (
    CALCULATED,
    measures,
)
from tests import test_recordings_manager
from tests.ha_test_helpers import MockConfigEntry
from tests.test_recordings_core import local
from tests.test_recordings_manager import GW, Clock, Driver, key, manager
from tests.test_recordings_recorder import _rows
from tests.test_start_counters import (
    recorder_runtime_annotations,  # noqa: F401 - fixture
)


async def _shown(
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
    measure: str,
    sums: tuple[float, float],
    period: Period = Period.YESTERDAY,
):
    from homeassistant.components.recorder.models import (
        StatisticData,
        StatisticMeanType,
        StatisticMetaData,
    )
    from homeassistant.components.recorder.statistics import async_import_statistics

    # The plant's own recording of the mode: 0 kWh in every hour.
    monkeypatch.setitem(test_recordings_manager.PLANT, measure, 0.0)
    found = next(
        item for item in measures(test_recordings_manager.PLANT) if item.key == measure
    )
    assert found.counter is not None
    suffix = found.counter.suffixes[0]
    clock = Clock(local(2026, 11, 30, 10) + timedelta(minutes=20))
    entry = MockConfigEntry(domain=DOMAIN, data={})
    entry.add_to_hass(hass)
    counter = er.async_get(hass).async_get_or_create(
        "sensor", DOMAIN, f"{GW}:{suffix}", config_entry=entry
    )
    async_import_statistics(
        hass,
        StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=None,
            source="recorder",
            statistic_id=counter.entity_id,
            unit_class="energy",
            unit_of_measurement="kWh",
        ),
        [
            StatisticData(
                start=local(2026, 11, 28, 23).astimezone(UTC),
                sum=sums[0],
                state=sums[0],
            ),
            StatisticData(
                start=local(2026, 11, 29, 23).astimezone(UTC),
                sum=sums[1],
                state=sums[1],
            ),
        ],
    )
    await _rows(hass, counter.entity_id)
    rec = await manager(hass, clock, [Driver(clock)], entry=entry)
    calculated = key(measure, period, CALCULATED)
    recorded = key(measure, period)
    rec.request(calculated)
    rec.request(recorded)
    await rec.async_run("start")
    clock.now += timedelta(hours=2)
    await rec.async_run("hourly")
    specs = {spec.key: spec for spec in rec.specs()}
    return rec.shown(specs[calculated]), rec.shown(specs[recorded])


async def test_hot_water_heat_of_a_day_with_defrosts_only_is_zero(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    shown, recorded = await _shown(
        hass,
        monkeypatch,
        "dhw_heat",
        (380.29, 380.11),
    )
    assert shown is not None and shown.source == "counters"
    assert shown.start == date(2026, 11, 29)
    assert shown.value == 0.0
    # As the plant's own recording of that day.
    assert recorded is not None and recorded.value == 0.0


async def test_hot_water_heat_of_a_day_with_a_charge_stays_as_counted(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A charge and the defrosts' dips: the counter's change, unchanged."""
    shown, _ = await _shown(
        hass,
        monkeypatch,
        "dhw_heat",
        (380.29, 388.45),
    )
    assert shown is not None and shown.value == pytest.approx(8.16)


async def test_a_negative_electricity_change_is_not_hidden(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass: HomeAssistant,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only heat is taken back by a defrost; an electricity counter that
    falls is no defrost and is shown as counted."""
    shown, _ = await _shown(
        hass,
        monkeypatch,
        "dhw_compressor",
        (400.0, 399.5),
    )
    assert shown is not None and shown.source == "counters"
    assert shown.value == pytest.approx(-0.5)
