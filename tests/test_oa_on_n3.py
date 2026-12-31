"""ON-N3: the follow-ups of ON-N2 in the mode harness (synthetic plant,
simulated clouds and local interface on the test clock; nothing reaches a
real cloud or heating)."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.read_plan import RecordingForm
from tests.helpers.mode_harness import _placeholders, mode_harness, sourceless
from tests.models.ha_chaos import ChaosHarness

pytestmark = pytest.mark.usefixtures("socket_enabled")

# The local single entity of the compressor's electric power (a reading only
# the local access gives; the Open Web API of the test plant does not offer
# it) and two series of the recordings the Open Web API offers.
POWER = "000123:local_only:heatSources:compressor:powerElecActual"
HEATER = "/recordings/heatSources/emon/total/eheater"
OUTDOOR = "/recordings/system/sensors/temperatures/outdoor_t1"


def _value(hass: Any, entity_id: str) -> str | None:
    state = hass.states.get(entity_id)
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return None
    return str(state.state)


def _recordings_entities(harness: Any) -> int:
    registry = er.async_get(harness.hass)
    return sum(
        1
        for item in er.async_entries_for_config_entry(registry, harness.entry.entry_id)
        if ":recordings:" in item.unique_id
    )


async def test_oa_on_n3_a_to_o_start_run_waits_for_the_first_cycle(
    hass: Any, enable_custom_integrations: Any, hass_storage: Any, tmp_path: Any
) -> None:
    """ON-N3 point 3 (0f Nr. 27): after A→O the start run of the
    recordings comes before the first cycle of the new source and finds the
    cloud unavailable; it runs again after that cycle, so the recordings of
    the Open Web API are there within the hour of the change, not only with
    the hourly run after it (ON-N2: about 80 minutes)."""
    async with mode_harness(
        hass, "A", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    ) as harness:
        await harness.advance(600, step=60)
        assert _recordings_entities(harness) == 0  # the app plant has none
        await harness.run_step("cloud_change_to_open_web_api")
        await harness.advance(3600, step=60)
        reading = [
            (run["at"], run["reason"])
            for manager in harness.recordings_managers
            for run in manager.runs
            if run["outcomes"].get("cloud_ok")
        ]
        # The first run that read is the start run again, not the hourly one.
        runs = [r for m in harness.recordings_managers for r in m.runs]
        assert reading and min(reading)[1] == "start", runs
        assert _recordings_entities(harness) > 0


async def test_oa_on_n3_local_single_entity_keeps_its_object_over_a_new_start(
    hass: Any, enable_custom_integrations: Any, hass_storage: Any, tmp_path: Any
) -> None:
    """ON-N3 point 1 (ON-N2 point 2, RV-ON-N2N3 finding 2): a new start of
    the source while a registered local single entity has no current reading
    (in ON-N2 the first look of the Open Web API at the local readings,
    between two slow local reads). Here the timing is fixed on the test clock:
    in OL the local access reads the compressor's electric power (a reading
    only it gives), then fails until the reading has run out, and the source
    starts anew (a reload). The entity stays its object, unavailable until
    its next reading, not a stand-in without a source (P1: a lost value);
    back, it shows its value again."""
    registry = er.async_get(hass)
    harness = ChaosHarness(
        hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    async with harness:
        await harness.advance(300, step=60)
        await harness.complete_local_scan()
        entity_id = registry.async_get_entity_id("sensor", DOMAIN, POWER)
        assert entity_id is not None, "no local single entity of the power"
        assert _value(hass, entity_id) is not None
        harness.outage("local", True)
        await harness.advance(600, step=60)
        assert _value(hass, entity_id) is None
        assert harness.entry is not None
        await hass.config_entries.async_reload(harness.entry.entry_id)
        await harness.advance(120, step=60)
        down = harness.register()
        harness.outage("local", False)
        await harness.advance(300, step=60)
        await harness.complete_local_scan()
        back = _value(hass, entity_id)
    assert harness.current_mode() == "OL"
    assert entity_id in down.states and entity_id not in _placeholders(down)
    assert entity_id not in sourceless(down), down.states[entity_id]
    assert down.states[entity_id]["state"] == STATE_UNAVAILABLE
    assert back is not None


def _recordings_store(hass_storage: dict[str, Any]) -> dict[str, Any]:
    (key,) = [key for key in hass_storage if key.startswith(f"{DOMAIN}.recordings.")]
    data: dict[str, Any] = hass_storage[key]["data"]
    return data


def _recordings_asked(harness: Any, since: int = 0) -> set[str]:
    return {
        entry.resource
        for entry in harness.simulator.journal[since:]
        if (entry.resource or "").startswith("/recordings/")
    }


async def test_oa_on_n3_o_keeps_the_refusals_of_the_open_web_api_over_a_new_start(
    hass: Any, enable_custom_integrations: Any, hass_storage: Any, tmp_path: Any
) -> None:
    """RV-ON-N2N3 finding 4 (ON-N2, 0f Nr. 27, P7): under O the recordings
    store keeps the form of the cloud's answers (span) with them. A series
    the Open Web API answers in a unit the recordings do not take is left
    out and stays so over a new start of Home Assistant, while the start run
    after it asks again what only failed (not stored). Read as the app's
    form (a store without the field), every new start would drop the
    refusals and ask the Open Web API again (its quota)."""
    harness = mode_harness(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    async with harness:
        harness.simulator.gateway.recordings[HEATER]["unit"] = "furlong"
        harness.simulator.gateway.fail(OUTDOOR, 503, 1)
        await harness.advance(3600, step=60)
        before = _recordings_asked(harness)
        await harness.reload_and_restart(("restart",))
        stored = _recordings_store(hass_storage)
        mark = len(harness.simulator.journal)
        await harness.advance(3600, step=60)
        again = _recordings_asked(harness, mark)
    assert {HEATER, OUTDOOR} <= before, sorted(before)
    assert stored["cloud_form"] == RecordingForm.SPAN.value
    assert stored["cloud"].get(HEATER, ["?"])[0] == "unit", stored["cloud"]
    assert OUTDOOR not in stored["cloud"], stored["cloud"][OUTDOOR]
    assert OUTDOOR in again, sorted(again)
    assert HEATER not in again, sorted(again)
