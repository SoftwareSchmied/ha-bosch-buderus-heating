"""P44: the official examples are checked against their meaning, not only syntax.

A schema can accept an example that still contradicts what the value means: an
error marker in a temperature, a misspelled unit or a value outside its own
allowed values. Each such deviation of the pinned specification is listed here
with how the integration handles it. The comparison tool reports deviations a
new specification adds; this test keeps the list exact once the pin moves.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from custom_components.bosch_buderus_heating.observations import ValueStatus
from scripts.compare_local_api_spec import example_deviations
from tests.test_observations import local

EXAMPLES = json.loads(
    (Path(__file__).parent / "fixtures/local_api_examples.json").read_text(
        encoding="utf-8"
    )
)["examples"]

# Deviations of the pinned specification (commit 9b27821, v16.00.01) and their
# handling. v16 corrected the misspelled unit of the supply fan speed and
# declares the markers of the ventilation temperatures, so they are no longer
# listed here (tests/test_local_api.py keeps a misspelled unit unused).
KNOWN = {
    # Example value outside its own allowedValues; text is shown as reported.
    ("allowed_value", "/devices/{deviceId}/type", "XLOW_RF"),
    # A tenth of the declared marker -32768: recognized as a marker.
    ("temperature", "/heatSources/returnTemperature", "tenth_of_marker"),
    ("temperature", "/heatSources/{heatSourceId}/returnFlowTemp", "tenth_of_marker"),
}


def test_official_examples_deviate_only_as_listed() -> None:
    assert example_deviations(EXAMPLES) == KNOWN


@pytest.mark.parametrize(
    "template",
    sorted(t for _, t, detail in KNOWN if detail == "tenth_of_marker"),
)
def test_tenth_of_marker_examples_are_never_shown_as_temperatures(template) -> None:
    (row,) = [r for r in EXAMPLES if r["template"] == template]
    assert local(row["response"]).status is ValueStatus.STATE_MARKER


@pytest.mark.parametrize(
    ("name", "marker"),
    [
        ("sensors/exhaustTemp", -32768),
        ("sensors/extractTemp", 32767),
        ("sensors/outdoorTemp", -32768),
        ("sensors/supplyTemp", 32767),
        ("sensors/internalHumidity", 255),
        ("sensors/externalHumidity", 255),
        ("maxRelativeHumidity", 255),
        ("sensors/internalAirQuality", 65535),
        ("sensors/externalAirQuality", 65535),
        ("maxIndoorAirQuality", 65535),
    ],
)
def test_declared_ventilation_markers_are_error_values(name, marker) -> None:
    """v16 declares the markers of the ventilation readings (open/short,
    invalid): a reading of the marker is an error value, never a number."""
    (row,) = [
        r
        for r in EXAMPLES
        if r["template"] == "/ventilation/{ventilationZoneId}/" + name
    ]
    assert marker in [v for state in row["response"]["state"] for v in state.values()]
    assert local(row["response"]).status is ValueStatus.VALID
    reading = {**row["response"], "value": marker}
    assert local(reading).status is ValueStatus.STATE_MARKER
