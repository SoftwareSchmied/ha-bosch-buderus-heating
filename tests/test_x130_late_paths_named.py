"""X130: the readings the discovery reads below /heatSources although the
cloud does not list them (P19) keep their names in the diagnostics.

On my plant the diagnostics showed the electric power of the auxiliary heater
and the fallback operation as ``/heatSources/{hs}/...``, hidden like an
unknown heat source, so they looked as if they were never asked. They are
fixed names, read like every other path; since X146 an unknown name below
/heatSources is shown as well unless it looks like an identifier. The cycle
is real, on the anonymized cloud inventory of my plant: the power answers
with a value, the fallback operation with 404.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.diagnostics import (
    _discovery_diagnostics,
    _path_template,
)
from custom_components.bosch_buderus_heating.discovery import LATE_CONTAINER_CHILDREN
from custom_components.bosch_buderus_heating.pointt import BatchItemResult
from custom_components.bosch_buderus_heating.pointt.parsers import resource_error
from custom_components.bosch_buderus_heating.pointt.redaction import (
    diagnostic_resource_path,
    resource_path_template,
)
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from tests.test_p19_refused_sections import FALLBACK, HEATER_POWER, _plant, _power

LATE = LATE_CONTAINER_CHILDREN["/heatSources"]


@pytest.mark.parametrize("path", LATE)
def test_the_late_readings_keep_their_names(path: str) -> None:
    assert diagnostic_resource_path(path) == path
    assert resource_path_template(path) == path
    assert _path_template(path) == path


@pytest.mark.parametrize(
    "path",
    [
        "/heatSources/private-id/powerElecActual",
        "/heatSources/123456789/x",
        "/heatSources/0016d3cca427/x",
    ],
)
def test_an_identifier_below_heat_sources_stays_hidden(path: str) -> None:
    assert diagnostic_resource_path(path).startswith("/heatSources/{hs}/")


def test_an_unknown_name_below_heat_sources_is_shown_but_not_logged() -> None:
    """X146: a name that is no identifier stays visible in the diagnostics."""
    assert diagnostic_resource_path("/heatSources/eHeater2/x") == (
        "/heatSources/eHeater2/x"
    )
    assert resource_path_template("/heatSources/eHeater2/x") == "/heatSources/{hs}/x"


async def test_the_diagnostics_name_both_readings_after_a_discovery(
    hass: HomeAssistant,
) -> None:
    with _plant(hass, "404") as (coordinator, cloud, _clock):
        answer = cloud.answer

        def answering(gateway: str, path: str) -> BatchItemResult:
            if path == HEATER_POWER:
                return BatchItemResult(
                    gateway, path, 200, resource=_power(path, 1500.0)
                )
            if path == FALLBACK:
                return BatchItemResult(
                    gateway, path, 404, error=resource_error(path, 404)
                )
            return answer(gateway, path)

        cloud.answer = answering
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        requested = {path for _, batch in cloud.batches for path in batch}
        assert set(LATE) <= requested
        # The power answered: its reading has a value and an entity.
        assert coordinator.data[HEATER_POWER].resource.value == 1500.0
        assert any(
            item.resource_path == HEATER_POWER
            for item in build_sensor_descriptions(coordinator.resources)
        )
        # The 404 leaves nothing.
        assert FALLBACK not in coordinator.resources
        report = _discovery_diagnostics(coordinator)
        entries = {item["path"]: item for item in report["paths"]}
        assert entries[HEATER_POWER]["bulk_result"] == "success"
        assert entries[HEATER_POWER]["discovered"] is True
        assert entries[FALLBACK]["bulk_result"] == "http_404"
        assert entries[FALLBACK]["discovered"] is False
        assert "/heatSources/{hs}/powerElecActual" not in entries
        assert "/heatSources/{hs}/status" not in entries
        await coordinator.async_shutdown()
