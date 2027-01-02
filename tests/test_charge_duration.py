"""The extra hot water duration: unclear scales and full hours.

A KM200 may report limits in 1/15 minutes: 225 to 960 "mins" (15 minutes =
225, one hour = 900). The scale is not confirmed, so the control is created
disabled and no conversion is guessed.

P09.2: from a shortest duration of one hour on, and with the controller
HMI800 HP Light, the duration is set in full hours, from the first to the
last full hour within the limits.
"""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating.charge_duration import (
    FULL_HOURS,
    duration_grid_check,
    full_hours,
    hour_bounds,
    scale_is_unclear,
)
from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.writes import (
    CHARGE_DURATION_POLICY,
    ControlContext,
    assess_control,
)

PATH = "/dhwCircuits/dhw1/chargeDuration"


def _duration(minimum: float, maximum: float, unit: str = "mins") -> Resource:
    return Resource(
        PATH,
        value=minimum,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit=unit,
            minimum=minimum,
            maximum=maximum,
            writable=True,
        ),
    )


HMI800 = ControlContext(icom=True, hmi800_hp_light=True)


def _token(item: str) -> str:
    """S-21: the HMI800 HP Light (type 240) carries the token 9."""
    return "9" if item == "240" else "1"


def _info(*ids: str) -> Resource:
    return parse_resource(
        {
            "id": "/system/info",
            "type": "systeminfo",
            "values": [{"Id": item, "Tok": _token(item)} for item in ids],
        }
    )


def _enabled(resource: Resource) -> bool:
    (description,) = build_number_descriptions({resource.path: resource})
    assert description.translation_key == "extra_hot_water_duration"
    # The limits are the ones the gateway reports, nothing is converted; in
    # full hours the first and the last full hour within them.
    bounds = hour_bounds(resource.metadata)
    if full_hours(resource.path, resource.metadata):
        assert bounds is not None
        assert description.native_min_value == bounds[0]
        assert description.native_max_value == bounds[1]
        assert description.native_step == 60
    else:
        assert description.native_min_value == resource.metadata.minimum
        assert description.native_max_value == resource.metadata.maximum
    return bool(description.entity_registry_enabled_default)


@pytest.mark.parametrize(("minimum", "maximum"), [(225, 960), (120, 960), (900, 960)])
def test_a_scale_in_fifteenths_creates_the_control_disabled(
    minimum: float, maximum: float
) -> None:
    resource = _duration(minimum, maximum)
    assert scale_is_unclear(PATH, resource.metadata)
    assert _enabled(resource) is False


@pytest.mark.parametrize(
    ("minimum", "maximum", "unit"),
    [(15, 2880, "mins"), (60, 2880, "mins"), (1, 48, "h"), (119, 960, "mins")],
)
def test_ordinary_limits_keep_the_control_enabled(
    minimum: float, maximum: float, unit: str
) -> None:
    resource = _duration(minimum, maximum, unit)
    assert not scale_is_unclear(PATH, resource.metadata)
    assert _enabled(resource) is True


def test_only_the_charge_duration_is_judged() -> None:
    metadata = _duration(225, 960).metadata
    assert not scale_is_unclear("/dhwCircuits/dhw1/singleChargeSetpoint", metadata)


@pytest.mark.parametrize(
    ("minimum", "maximum", "step", "low", "high"),
    [
        # The K40: 60 to 2880 minutes, in full hours.
        (60, 2880, 60, 60, 2880),
        (60, 2870, 60, 60, 2820),
        (61, 239, 60, 120, 180),
        (119, 960, 60, 120, 960),
        # An unclear scale keeps the hours (and stays disabled).
        (225, 960, 60, 240, 960),
        # Below one hour: 15-minute steps as before (K30, iCom).
        (59, 240, 15, 59, 240),
        (15, 240, 15, 15, 240),
        (15, 2880, 15, 15, 2880),
        # No full hour within the limits: the limits as reported.
        (61, 119, 15, 61, 119),
    ],
)
def test_full_hours_from_a_shortest_duration_of_one_hour(
    minimum: float, maximum: float, step: float, low: float, high: float
) -> None:
    resource = _duration(minimum, maximum)
    assessment = assess_control(resource)
    assert assessment.eligible and assessment.policy is CHARGE_DURATION_POLICY
    assert (assessment.ui_step, assessment.minimum, assessment.maximum) == (
        step,
        low,
        high,
    )
    (description,) = build_number_descriptions({PATH: resource})
    assert description.native_step == step
    assert (description.native_min_value, description.native_max_value) == (low, high)


def test_a_hmi800_hp_light_sets_full_hours_from_its_context() -> None:
    """F-20: with the controller HMI800 HP Light (its context), 15 to 2880
    minutes become 60 to 2880 in full hours; without it 15-minute steps."""
    resource = _duration(15, 2880)
    hours = assess_control(resource, HMI800)
    assert (hours.ui_step, hours.minimum, hours.maximum) == (60, 60, 2880)
    (description,) = build_number_descriptions({PATH: resource}, HMI800)
    assert (description.native_step, description.native_min_value) == (60, 60)
    plain = assess_control(resource, ControlContext(icom=True))
    assert (plain.ui_step, plain.minimum) == (15, 15)


@pytest.mark.parametrize("unit", ["h", "s"])
def test_full_hours_only_for_a_duration_in_minutes(unit: str) -> None:
    resource = _duration(1, 48, unit)
    assert not full_hours(PATH, resource.metadata, hmi800_hp_light=True)
    assert assess_control(resource, HMI800).ui_step == 15


def test_the_write_check_refuses_a_value_off_the_full_hours() -> None:
    k40 = _duration(60, 2880)
    assert CHARGE_DURATION_POLICY.value_check is duration_grid_check
    assert duration_grid_check(k40, 120, {}) is None
    assert duration_grid_check(k40, 75, {}) == FULL_HOURS
    assert duration_grid_check(k40, 90.0, {}) == FULL_HOURS
    icom = _duration(15, 2880)
    assert duration_grid_check(icom, 75, {}) is None
    # The component list of the write names a HMI800 HP Light.
    assert duration_grid_check(icom, 90, {"/system/info": _info("189", "240")}) == (
        FULL_HOURS
    )
    assert duration_grid_check(icom, 60, {"/system/info": _info("189", "240")}) is None
    # Another controller, or no component list: only the limits decide.
    assert duration_grid_check(icom, 90, {"/system/info": _info("189")}) is None
    assert duration_grid_check(icom, 90, {}) is None
    # Not a number: left to the other checks.
    assert duration_grid_check(k40, "75", {}) is None
    assert duration_grid_check(k40, True, {}) is None


def test_the_write_check_refuses_a_value_off_the_quarter_hours() -> None:
    """X93: where full hours do not apply, the duration is set in steps of
    15 minutes (counted from 0 or from the shortest duration); a scale that
    is not clear and another unit are left to the limits."""
    plain = _duration(15, 240)
    assert duration_grid_check(plain, 45, {}) is None
    assert duration_grid_check(plain, 30.0, {}) is None
    assert duration_grid_check(plain, 20, {}) == "write_validation_failed"
    assert duration_grid_check(plain, 52.5, {}) == "write_validation_failed"
    # Counted from a shortest duration off the quarter hours as well.
    odd = _duration(10, 240)
    assert duration_grid_check(odd, 25, {}) is None
    assert duration_grid_check(odd, 30, {}) is None
    # S-13: the minute grid of the shortest duration (h·60 + k·10) as well.
    assert duration_grid_check(odd, 20, {}) is None
    assert duration_grid_check(odd, 52, {}) == "write_validation_failed"
    # An unclear scale without a full hour within the limits, other units.
    assert duration_grid_check(_duration(125, 170), 130, {}) is None
    assert duration_grid_check(_duration(1, 48, "h"), 2, {}) is None


async def test_a_duration_off_the_quarter_hours_is_never_sent() -> None:
    from unittest.mock import AsyncMock

    from custom_components.bosch_buderus_heating.pointt import WriteValidationError
    from custom_components.bosch_buderus_heating.writes import WriteService

    current = _duration(15, 240)
    client = AsyncMock()
    with pytest.raises(WriteValidationError):
        await WriteService(client, sleep=AsyncMock()).async_write_number(
            "gw", current, 20, CHARGE_DURATION_POLICY
        )
    client.put_resource_value.assert_not_awaited()


def test_only_the_charge_duration_has_full_hours() -> None:
    metadata = _duration(60, 2880).metadata
    assert full_hours(PATH, metadata)
    assert not full_hours("/dhwCircuits/dhw1/singleChargeSetpoint", metadata)
    assert hour_bounds(ResourceMetadata(minimum=None, maximum=60)) is None
