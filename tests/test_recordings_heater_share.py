"""P15.3: the electric heater's share at the period electricity entities.

A period electricity that is the sum of the compressor and the electric
heater shows the heater's share, heater / (compressor + heater) x 100 with
one decimal, as the calculated attribute
``calculated_electric_heater_share_percent``: only for a value from the
recordings whose two parts have data and a sum above 0. Not for a value
from the counters, the "(calculated)" companion, a part counted as 0 for
want of data, or the boiler's own electricity. Synthetic answers.
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.recordings import Period
from custom_components.bosch_buderus_heating.recordings.measures import (
    CALCULATED,
    RECORDING,
)
from custom_components.bosch_buderus_heating.recordings.periods import PeriodValue
from custom_components.bosch_buderus_heating.recordings.sensor import (
    RecordingPeriodSensor,
)
from custom_components.bosch_buderus_heating.recordings.series import BY_KEY
from tests.test_icom_heat_pump_recordings import (
    HEAT,
    MONITORING,
    NOW,
    plant,
    recording,
    recordings,
)
from tests.test_recordings_manager import Clock

ATTRIBUTE = "calculated_electric_heater_share_percent"
COMPRESSOR = BY_KEY["total_compressor"].path
HEATER = BY_KEY["total_eheater"].path
# A running period: shown from the first read (a past one once final).
MONTH_KEY = "heatSources:emon:total:electricity:current_month"


def gaps(interval: str) -> dict[str, Any]:
    answer = recording(interval, 1.0)
    answer["recording"] = [{"y": 1.0, "c": 0} for _ in answer["recording"]]
    return answer


async def _shown(
    hass: HomeAssistant,
    answers: dict[str, Any],
    key: str = MONTH_KEY,
    case: str = "k40_own",
    counted: PeriodValue | None = None,
    share: float | None = None,
) -> dict[str, Any]:
    coordinator = await plant(hass, case)
    manager, _calls = await recordings(hass, coordinator, Clock(NOW), answers)
    await manager.async_run("start")
    spec = next(spec for spec in manager.specs() if spec.key == key)
    if share is not None:
        # A share the parts would give: the value's own source still rules
        # it out.
        manager._heater_share = lambda _spec, _today: share  # type: ignore[method-assign]
    if counted is not None:

        async def count(_now: Any, _zone: Any) -> None:
            manager._counted = {(spec.measure.key, spec.period): counted}

        manager._count = count  # type: ignore[method-assign]
    manager.request(spec.key)
    await manager.async_refresh_values()
    sensor = RecordingPeriodSensor(coordinator, manager, spec)
    attributes = dict(sensor.extra_state_attributes)
    attributes["_value"] = sensor.native_value
    await coordinator.async_shutdown()
    return attributes


@pytest.mark.parametrize(
    ("compressor", "heater", "share"),
    [(0.8, 0.2, 20.0), (1.0, 0.0, 0.0), (0.0, 0.5, 100.0), (2.0, 1.0, 33.3)],
)
async def test_the_share_of_the_heater(
    hass: HomeAssistant, compressor: float, heater: float, share: float
) -> None:
    attributes = await _shown(
        hass,
        {
            COMPRESSOR: lambda interval: recording(interval, compressor),
            HEATER: lambda interval: recording(interval, heater),
        },
    )
    assert attributes["_value"] == pytest.approx(24 * (compressor + heater))
    assert attributes[ATTRIBUTE] == share
    assert attributes["source"] == "cloud_recording"


async def test_no_share_when_the_sum_is_zero(hass: HomeAssistant) -> None:
    attributes = await _shown(
        hass,
        {
            COMPRESSOR: lambda interval: recording(interval, 0.0),
            HEATER: lambda interval: recording(interval, 0.0),
        },
    )
    assert attributes["_value"] == 0.0
    assert ATTRIBUTE not in attributes


async def test_no_share_for_a_value_from_the_counters(hass: HomeAssistant) -> None:
    """The recorded parts are gaps: the counters' value is shown."""
    day = NOW.date() - timedelta(days=1)
    counted = PeriodValue(
        day.replace(day=1),
        NOW.date(),
        7.5,
        1.0,
        False,
        "hourly",
        frozenset({"counters"}),
    )
    attributes = await _shown(
        hass, {COMPRESSOR: gaps, HEATER: gaps}, counted=counted, share=50.0
    )
    assert attributes["_value"] == 7.5 and attributes["source"] == "counters"
    assert ATTRIBUTE not in attributes


def test_no_share_when_a_part_has_no_data(monkeypatch: pytest.MonkeyPatch) -> None:
    """A part whose period is a gap: no share (0 % would be a guess)."""
    from custom_components.bosch_buderus_heating.recordings import manager as module
    from custom_components.bosch_buderus_heating.recordings.measures import (
        EntitySpec,
        measures,
    )

    measure = next(
        item
        for item in measures(("total_compressor", "total_eheater"))
        if item.kind == "electricity"
    )
    spec = EntitySpec(measure, Period.CURRENT_MONTH, RECORDING)
    day = NOW.date()

    def value(y: float, c: float) -> PeriodValue:
        return PeriodValue(day, day, y, c, False, "daily", frozenset({"cloud"}))

    values = {"total_compressor": value(8.0, 24.0), "total_eheater": value(0.0, 0.0)}
    monkeypatch.setattr(module, "period_value", lambda ledger, _p, _t: values[ledger])
    fake = SimpleNamespace(ledgers={key: key for key in values})
    assert module.RecordingsManager._heater_share(fake, spec, day) is None  # type: ignore[arg-type]
    values["total_eheater"] = value(2.0, 24.0)
    assert module.RecordingsManager._heater_share(fake, spec, day) == 20.0  # type: ignore[arg-type]


async def test_no_share_for_the_calculated_companion(hass: HomeAssistant) -> None:
    day = NOW.date() - timedelta(days=1)
    counted = PeriodValue(
        day.replace(day=1),
        NOW.date(),
        7.5,
        1.0,
        False,
        "hourly",
        frozenset({"counters"}),
    )
    attributes = await _shown(
        hass,
        {
            COMPRESSOR: lambda interval: recording(interval, 0.8),
            HEATER: lambda interval: recording(interval, 0.2),
        },
        key=f"{MONTH_KEY}:{CALCULATED}",
        counted=counted,
    )
    assert attributes["method"] == CALCULATED
    assert ATTRIBUTE not in attributes


async def test_no_share_for_a_heater_counted_as_zero(hass: HomeAssistant) -> None:
    """An iCom heat pump whose heater has no data: counted as 0 (missing)."""
    attributes = await _shown(
        hass,
        {
            HEAT: lambda interval: recording(interval, 3.0),
            MONITORING["monitoring_total_compressor"]: lambda i: recording(i, 0.75),
            MONITORING["monitoring_total_eheater"]: gaps,
        },
        key="heatSources:total:energyMonitoring:electricity:current_month",
        case="issue_467_icom_heat_pump",
        share=50.0,
    )
    assert attributes["parts_missing"] == ["eheater"]
    assert ATTRIBUTE not in attributes


async def test_an_icom_heat_pump_with_both_parts_shows_it(hass: HomeAssistant) -> None:
    attributes = await _shown(
        hass,
        {
            HEAT: lambda interval: recording(interval, 3.0),
            MONITORING["monitoring_total_compressor"]: lambda i: recording(i, 0.75),
            MONITORING["monitoring_total_eheater"]: lambda i: recording(i, 0.25),
        },
        key="heatSources:total:energyMonitoring:electricity:current_month",
        case="issue_467_icom_heat_pump",
    )
    assert attributes[ATTRIBUTE] == 25.0


async def test_no_share_for_the_boilers_own_electricity(hass: HomeAssistant) -> None:
    from custom_components.bosch_buderus_heating.recordings.measures import (
        EntitySpec,
        measures,
    )

    measure = measures(("total_electricity",))[0]
    assert measure.parts == ("total_electricity",)
    coordinator = await plant(hass, "k40_own")
    manager, _calls = await recordings(hass, coordinator, Clock(NOW), {})
    spec = EntitySpec(measure, Period.CURRENT_MONTH, RECORDING)
    assert manager._heater_share(spec, NOW.date()) is None
    await coordinator.async_shutdown()


def test_the_share_is_kept_out_of_the_recorder() -> None:
    assert ATTRIBUTE in RecordingPeriodSensor._unrecorded_attributes
