"""X127 (rest): limits that are no number.

A limit the cloud reports as NaN or infinity becomes null (X60). A control
without both limits is not offered and no value of it is sent, the same as a
control whose answer has no limit at all. Every value is synthetic.
"""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from custom_components.bosch_buderus_heating.diagnostics import (
    _control_diagnostics,
)
from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.pointt import Resource
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.pointt.transport import _validate_json
from custom_components.bosch_buderus_heating.writes import validate_control_value


def _setpoint(maximum: str) -> Resource:
    """A writable setpoint as the cloud sends it, its maximum as raw JSON."""
    body = json.loads(
        '{"id": "/heatingCircuits/hc2/manualRoomSetpoint", "type": "floatValue",'
        ' "writeable": 1, "value": 21.5, "unitOfMeasure": "C", "minValue": 5,'
        f' "maxValue": {maximum}}}'
    )
    return parse_resource(_validate_json(body))


@pytest.mark.parametrize("maximum", ["NaN", "Infinity", "-Infinity", "1e999"])
def test_a_limit_that_is_no_number_offers_no_control(maximum: str) -> None:
    resource = _setpoint(maximum)
    assert resource.metadata.maximum is None
    assert resource.metadata.minimum == 5
    report = _control_diagnostics(resource)
    assert report["rejection_reason"] == "missing_bounds"
    assert not report["eligible"]
    assert build_number_descriptions({resource.path: resource}) == ()
    # No value is sent, however large.
    for value in (21.0, 99.0, 1e9):
        with pytest.raises(WriteValidationError):
            validate_control_value(resource, value)
    # The same reading with a real maximum is a control.
    bounded = _setpoint("30")
    assert _control_diagnostics(bounded)["eligible"]
    validate_control_value(bounded, 21.0)
    with pytest.raises(WriteValidationError):
        validate_control_value(bounded, 99.0)
    assert replace(bounded, metadata=resource.metadata) == resource
