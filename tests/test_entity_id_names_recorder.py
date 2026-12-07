"""X129: the recorder names the entity IDs with a history of their own.

With a real recorder: an entity ID with recorded states or statistics is
taken, so the entity keeps its old entity ID (Home Assistant would not move
its history there). Every value is synthetic.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import entity_id_names
from custom_components.bosch_buderus_heating.entity_id_names import KEPT_ISSUE
from tests.test_entity_id_names import (
    ARROW,
    _added,
    _device,
    _entity_id,
    _entry,
    _issue,
    _register,
    _start,
)
from tests.test_start_counters import (
    recorder_runtime_annotations,  # noqa: F401 - fixture
)


def _statistics(hass: HomeAssistant, entity_id: str) -> None:
    from homeassistant.components.recorder.models import (
        StatisticData,
        StatisticMeanType,
        StatisticMetaData,
    )
    from homeassistant.components.recorder.statistics import async_import_statistics

    hour = dt_util.utcnow().replace(minute=0, second=0, microsecond=0)
    async_import_statistics(
        hass,
        StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name=None,
            source="recorder",
            statistic_id=entity_id,
            unit_class="energy",
            unit_of_measurement="kWh",
        ),
        [StatisticData(start=hour - timedelta(hours=2), sum=1.0, state=1.0)],
    )


async def test_the_recorder_names_entity_ids_with_states_or_statistics(
    recorder_runtime_annotations: Any,  # noqa: F811
    recorder_mock: Any,
    hass: HomeAssistant,
) -> None:
    from tests.ha_recorder_helpers import async_wait_recording_done

    hass.states.async_set("sensor.with_states", "1")
    await async_wait_recording_done(hass)
    hass.states.async_remove("sensor.with_states")
    _statistics(hass, "sensor.with_statistics")
    await async_wait_recording_done(hass)
    found = await entity_id_names._async_recorded(
        hass,
        frozenset({"sensor.with_states", "sensor.with_statistics", "sensor.never"}),
    )
    assert found == {"sensor.with_states", "sensor.with_statistics"}


async def test_statistics_under_the_new_entity_id_keep_the_old_one(
    recorder_runtime_annotations: Any,  # noqa: F811
    recorder_mock: Any,
    hass: HomeAssistant,
) -> None:
    """A removed entity left its statistics under the new entity ID."""
    from tests.ha_recorder_helpers import async_wait_recording_done

    _statistics(hass, "sensor.heat_pump_new")
    await async_wait_recording_done(hass)
    entry = _entry(hass)
    device = _device(hass, entry)
    _register(hass, entry, device, "gw:a", "Old")
    _register(hass, entry, device, "gw:b", "Old B")
    await _start(hass, entry)
    _register(hass, entry, device, "gw:a", "New")
    _register(hass, entry, device, "gw:b", "New B")
    _added(hass, "gw:a")
    _added(hass, "gw:b")
    await hass.async_block_till_done(wait_background_tasks=True)
    await async_wait_recording_done(hass)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert _entity_id(hass, "gw:a") == "sensor.heat_pump_old"
    assert _entity_id(hass, "gw:b") == "sensor.heat_pump_new_b"
    assert _issue(hass, KEPT_ISSUE, entry).translation_placeholders == {
        "count": "1",
        "entities": "sensor.heat_pump_old" + ARROW + "sensor.heat_pump_new",
    }
    await entry._async_process_on_unload(hass)
