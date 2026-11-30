"""X125: the update states run, failure and done of a gateway or system
software update show as the translated states running, failed and success.

Before, these words were no option of the sensor: it showed unknown and
logged a warning about an undeclared value. The states already have their
translations in every language.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.enum_translation import (
    enum_value_to_ha,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from custom_components.bosch_buderus_heating.system_update import STATUS_PATH
from tests.test_p19b_cloud_paths import (
    REFUSED,
    Clock,
    PlantCloud,
    _cycles,
    _plant,
    _sensor,
)

INTEGRATION = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
GATEWAY_STATUS = "/gateway/update/status"
ADVERTISED = ["idle", "start", "run", "download", "in_progress", "failure", "done"]


def _status(path: str, value: str) -> object:
    return parse_resource(
        {
            "id": path,
            "type": "updateStatus",
            "writeable": 0,
            "value": {
                "status": {"value": value, "allowedValues": ADVERTISED},
                "progress": {"nsteps": 2, "cur_step": 1, "percent": 40},
            },
        }
    )


@pytest.mark.parametrize(
    ("raw", "state"),
    [
        ("run", "running"),
        ("failure", "failed"),
        ("done", "success"),
        ("idle", "idle"),
        ("success", "success"),
        ("failed", "failed"),
        ("download", "download"),
    ],
)
def test_the_update_states_are_mapped(raw, state) -> None:
    assert enum_value_to_ha("update_status", raw) == state


@pytest.mark.parametrize("path", [STATUS_PATH, GATEWAY_STATUS])
def test_the_options_hold_the_mapped_states_only(path) -> None:
    descriptions = build_sensor_descriptions({path: _status(path, "run")})
    (status,) = [item for item in descriptions if item.value_key == "status.value"]
    assert status.translation_key == "update_status"
    assert status.options is not None
    assert {"running", "failed", "success", "idle"} <= set(status.options)
    assert not {"run", "failure", "done"} & set(status.options)


def test_every_language_names_the_mapped_states() -> None:
    files = [
        INTEGRATION / "strings.json",
        *(INTEGRATION / "translations").glob("*.json"),
    ]
    assert len(files) > 10
    for file in files:
        states = json.loads(file.read_text(encoding="utf-8"))["entity"]["sensor"][
            "update_status"
        ]["state"]
        for state in ("running", "failed", "success"):
            assert states.get(state), (file.name, state)


async def test_the_states_of_an_update_through_real_cycles(hass: HomeAssistant) -> None:
    """The system update status read by the coordinator's own refresh: run,
    failure and done show as running, failed and success; no value counts
    as undeclared."""
    answers = {STATUS_PATH: _status(STATUS_PATH, "run")}

    def factory(clock: Clock) -> PlantCloud:
        return PlantCloud(clock, answers, refused=(*REFUSED, "/system/update"))

    with _plant(hass, factory) as (coordinator, cloud, clock):
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        sensor = _sensor(coordinator, STATUS_PATH, "status.value")
        assert sensor.native_value == "running"
        for raw, state in (("failure", "failed"), ("done", "success")):
            cloud.answers[STATUS_PATH] = _status(STATUS_PATH, raw)
            # The status is read with the slow group (every 15 minutes).
            await _cycles(coordinator, clock, 16)
            assert sensor.native_value == state, raw
        assert coordinator.unknown_enum_value_count(STATUS_PATH) == 0
        await coordinator.async_shutdown()
