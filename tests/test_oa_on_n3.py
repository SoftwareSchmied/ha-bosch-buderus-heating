"""ON-N3: the follow-ups of ON-N2 in the mode harness (synthetic plant,
simulated clouds and local interface on the test clock; nothing reaches a
real cloud or heating)."""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.helpers import entity_registry as er

from tests.helpers.mode_harness import mode_harness
from tests.models.ha_chaos import HaChaos, run_in_thread
from tests.models.test_ha_chaos import _clear, _setup

pytestmark = pytest.mark.usefixtures("socket_enabled")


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
    hass: Any,
    enable_custom_integrations: Any,
    hass_storage: Any,
    tmp_path: Any,
    caplog: Any,
) -> None:
    """ON-N3 point 1 (ON-N2 point 2, deterministic): AL, remove_local,
    restart, add_local, restart, A→O. About half an hour after the change the
    source of the Open Web API starts anew (its first look at the local
    readings). The registered local single entity of the compressor's
    electric power, a reading only the local access has, had no current
    reading then; it stays its object (unavailable until the next reading)
    instead of a stand-in without a source, which the final hour of P1
    named a lost value."""
    runner = _setup(hass, hass_storage, tmp_path, caplog)
    try:
        await run_in_thread(
            runner,
            lambda: HaChaos().replay(
                "AL",
                (
                    "remove_local",
                    "restart",
                    "add_local",
                    "restart",
                    "cloud_change_to_open_web_api",
                ),
            ),
        )
    finally:
        _clear()
