"""ON-2 P8 (plan 3.16, _LOST_SCHEMA, AENDERUNGEN 0f no. 22): a reading of
the app that the local plant view serves alone keeps its unit, device class
and state class when the local document has none of its own (the documents
of the local test plant carry no type and no unitOfMeasure): it takes them
from the stored cloud description, so its statistics go on."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, callback

from tests.helpers.mode_harness import mode_harness

pytestmark = pytest.mark.usefixtures("socket_enabled")

SCHEMA = ("unit_of_measurement", "device_class", "state_class")
NO_VALUE = frozenset({"unavailable", "unknown"})
# Readings of the app the local test plant answers (OA-T-05/OA-T-13 P3).
SERVED = (
    "sensor.heating_system_outdoor_temperature",
    "sensor.heating_heat_pump_return_to_the_heat_source",
)
# OA-T-05 (AL -> L) and OA-T-13 (A -> AL -> L): the app goes, the local
# plant view serves its readings alone.
WAYS = {"AL-L": ("AL", ("remove_app",)), "A-L": ("A", ("add_local", "remove_app"))}


@pytest.mark.parametrize("way", list(WAYS))
async def test_oa_on_2_s11_the_local_plant_view_keeps_the_schema_of_the_app(
    hass, enable_custom_integrations, hass_storage, tmp_path, way
) -> None:
    """OA-ON-2-S11 (P8): every sensor that had a unit, device class or state
    class before the app went keeps them in each state with a value while
    and after the local plant view serves it alone (a long-term statistic
    goes on, none starts anew), and the readings of the app the local plant
    view serves show values in the hour after the step (the slow local scan
    lets a value expire between two reads with the old bridge)."""
    start, steps = WAYS[way]
    written: list[tuple[str, dict[str, Any]]] = []
    async with mode_harness(
        hass, start, hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        if steps[:-1]:
            await harness.change(steps[:-1], restart=False)
        before = {
            state.entity_id: {key: state.attributes.get(key) for key in SCHEMA}
            for state in hass.states.async_all("sensor")
            if state.state not in NO_VALUE
            and any(state.attributes.get(key) is not None for key in SCHEMA)
        }

        @callback
        def record(event: Event[Any]) -> None:
            new = event.data.get("new_state")
            if new is not None and new.state not in NO_VALUE:
                written.append((new.entity_id, dict(new.attributes)))

        stop = hass.bus.async_listen(EVENT_STATE_CHANGED, record)
        try:
            # The step the app goes with (its hour included).
            evidence = await harness.change(steps[-1:], restart=False)
        finally:
            stop()
        assert evidence.mode == "L"
    assert set(SERVED) <= before.keys(), sorted(before)
    lost = sorted(
        {
            (entity_id, key, before[entity_id][key], attributes.get(key))
            for entity_id, attributes in written
            if entity_id in before
            for key in SCHEMA
            if attributes.get(key) != before[entity_id][key]
        }
    )
    assert not lost, lost
    shown = {entity_id for entity_id, _ in written}
    assert set(SERVED) <= shown, sorted(set(SERVED) - shown)
