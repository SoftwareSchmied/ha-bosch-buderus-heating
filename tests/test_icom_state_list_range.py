"""S-30: no iCom temperature range for a reading that lists its states.

An iCom gateway shows a temperature outside -100 to 200 °C as unknown
(L-28). A reading whose answer lists its states (``state``: open or short
circuit of a sensor, an "off" value) has no range: only those states and the
placeholders are no reading. Pressures and percentages keep their ranges,
other gateways are unchanged. Synthetic values.
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import icom_supplements
from custom_components.bosch_buderus_heating.entity_resources import temperature
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.reading_placeholders import (
    has_state_list,
    outside_icom_range,
)
from tests.test_validity import _cycle, _family_polling

RETURN = "/heatSources/returnTemperature"
OPEN, SHORT = -3276.8, 3276.7


def _reading(value: float, *, states: bool, unit: str = "C") -> Resource:
    return Resource(
        RETURN,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit=unit,
            numeric_error_values=(OPEN, SHORT) if states else (),
        ),
    )


def test_a_state_list_is_the_numeric_states_of_the_answer() -> None:
    body = {
        "id": RETURN,
        "type": "floatValue",
        "value": 250.0,
        "unitOfMeasure": "C",
        "state": [{"open": OPEN}, {"short": SHORT}],
    }
    assert has_state_list(parse_resource(body, path=RETURN).metadata)
    body.pop("state")
    assert not has_state_list(parse_resource(body, path=RETURN).metadata)
    # An "off" entry is a state as well.
    assert has_state_list(ResourceMetadata(off_values=(0.0,)))
    assert not has_state_list(ResourceMetadata())
    assert not has_state_list(None)


@pytest.mark.parametrize("value", [250.0, -150.0, 1000.0])
def test_a_temperature_with_states_has_no_range(value: float) -> None:
    assert outside_icom_range(RETURN, "°C", value)
    assert not outside_icom_range(RETURN, "°C", value, states=True)
    assert not outside_icom_range(RETURN, "°F", value * 9 / 5 + 32, states=True)


def test_pressure_and_percentage_keep_their_range_with_states() -> None:
    assert outside_icom_range("/heatSources/systemPressure", "bar", 25, states=True)
    assert outside_icom_range("/heatSources/actualModulation", "%", -1, states=True)


def test_the_converted_temperature_follows_the_state_list() -> None:
    assert temperature(_reading(250.0, states=True), icom=True) == 250.0
    assert temperature(_reading(250.0, states=False), icom=True) is None
    # The states themselves stay no reading.
    assert temperature(_reading(OPEN, states=True), icom=True) is None
    assert temperature(_reading(SHORT, states=True), icom=True) is None


def test_the_supplement_display_follows_the_state_list() -> None:
    assert icom_supplements.display(_reading(250.0, states=True)) == (
        icom_supplements.SHOWN
    )
    assert icom_supplements.display(_reading(250.0, states=False)) == (
        icom_supplements.OUT_OF_RANGE
    )
    assert icom_supplements.display(_reading(OPEN, states=True)) == (
        icom_supplements.ERROR_MARKER
    )


@pytest.mark.parametrize(
    ("device_type", "states", "shown"),
    [
        ("icom", True, 250.0),
        ("icom", False, None),
        ("MX400", False, 250.0),
        ("MX400", True, 250.0),
    ],
)
async def test_the_sensor_over_cycles(
    hass: HomeAssistant, device_type: str, states: bool, shown: float | None
) -> None:
    coordinator, client, sensor = _family_polling(
        hass, device_type, _reading(30.0, states=states)
    )
    await _cycle(coordinator, client, _reading(250.0, states=states))
    assert sensor.available
    assert sensor.native_value == shown
    # A state of the list stays unknown, the next reading shows again.
    await _cycle(coordinator, client, _reading(OPEN, states=True))
    assert sensor.native_value is None
    await _cycle(coordinator, client, _reading(40.0, states=states))
    assert sensor.native_value == 40.0
    await coordinator.async_shutdown()
