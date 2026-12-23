"""Property tests of values and units: unit spellings, placeholders and
plausible ranges, temperatures in any spelling, the grid of a converted
setpoint and the checks of a numeric write.

The invariants: every spelling of degrees Celsius (or Fahrenheit) is read
and written alike (K9); a placeholder is never a value; a value a check
accepts lies within the advertised limits and on the grid; the checks
answer with their own refusal, never with another error.
"""

from __future__ import annotations

import json
import math
from decimal import Decimal

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.entity_resources import temperature
from custom_components.bosch_buderus_heating.legacy_holidays import (
    SYSTEM_INFO_PATH,
    icom_components,
)
from custom_components.bosch_buderus_heating.local_api.errors import (
    LocalResourceError,
    Problem,
)
from custom_components.bosch_buderus_heating.local_api.json import load_json
from custom_components.bosch_buderus_heating.local_selection import local_snapshot
from custom_components.bosch_buderus_heating.number_temperature import snap_to_grid
from custom_components.bosch_buderus_heating.observations import (
    canonical_unit as local_canonical_unit,
)
from custom_components.bosch_buderus_heating.pointt import (
    InvalidPayload,
    Resource,
    ResourceMetadata,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.reading_placeholders import (
    TEMPERATURE_PLACEHOLDERS,
    is_placeholder,
    outside_icom_range,
)
from custom_components.bosch_buderus_heating.switch_programs import canonical_number
from custom_components.bosch_buderus_heating.unit_contracts import (
    TEMPERATURE_UNITS,
    canonical_unit,
    energy_kwh_scale,
)
from custom_components.bosch_buderus_heating.writes import (
    assess_control,
    validate_control_value,
)
from tests.helpers.chaos_parsers import json_scalars
from tests.test_local_selection import RETURN, TARGET, cloud, local

pytestmark = pytest.mark.chaos

CELSIUS = ("C", "°C", "ºC", "degC", "Celsius", "celsius", "CELSIUS", " °c", "DEGC ")
FAHRENHEIT = ("F", "°F", "ºF", "degF", "Fahrenheit", "fahrenheit", " FAHRENHEIT")
UNITS = st.one_of(
    st.sampled_from((*CELSIUS, *FAHRENHEIT, "K", "k", "%", "bar", "kWh", "", None)),
    st.text(max_size=8),
)
NUMBERS = st.one_of(
    st.floats(allow_nan=True, allow_infinity=True),
    st.integers(min_value=-(10**12), max_value=10**12),
    st.sampled_from(sorted(TEMPERATURE_PLACEHOLDERS)),
)
PATHS = st.sampled_from(
    (
        "/system/sensors/temperatures/outdoor_t1",
        "/system/sensors/temperatures/supply_t1",
        "/heatingCircuits/hc1/roomtemperature",
        "/heatSources/flueGasTemperature",
        "/solarCircuits/sc1/collectorTemperature",
        "/ventilation/zone1/maxIndoorAirQuality",
        "/ventilation/zone1/maxRelativeHumidity",
        "/system/appliance/systemPressure",
        "/heatSources/hs1/actualModulation",
    )
)


# --- unit spellings -----------------------------------------------------------


@given(unit=UNITS)
def test_a_unit_is_canonical_once_and_alike_for_cloud_and_local_values(unit) -> None:
    once = canonical_unit(unit)
    assert canonical_unit(once) == once
    if unit:
        assert local_canonical_unit(unit) == once


@given(celsius=st.sampled_from(CELSIUS), fahrenheit=st.sampled_from(FAHRENHEIT))
def test_every_spelling_of_celsius_and_fahrenheit_is_one_unit(
    celsius, fahrenheit
) -> None:
    assert canonical_unit(celsius) == TEMPERATURE_UNITS[celsius] == "°C"
    assert canonical_unit(fahrenheit) == TEMPERATURE_UNITS[fahrenheit] == "°F"
    # Kelvin is only "K": "k" is a prefix, never a temperature.
    assert TEMPERATURE_UNITS.get("k") is None


@given(
    unit=st.sampled_from(("Wh", "wh", "kWh", "KWh", "kBtu")), value=st.floats(0, 1e9)
)
def test_energy_scales_keep_watt_hours_a_thousandth_of_kilowatt_hours(
    unit, value
) -> None:
    scale = energy_kwh_scale(unit)
    assert scale is not None and scale > 0
    if canonical_unit(unit) == "Wh":
        assert math.isclose(value * scale * 1000, value, rel_tol=1e-12, abs_tol=1e-9)


# --- placeholders and plausible ranges -----------------------------------------


@given(path=PATHS, unit=UNITS, value=st.one_of(NUMBERS, json_scalars))
def test_placeholder_and_range_checks_answer_for_any_value(path, unit, value) -> None:
    placeholder = is_placeholder(path, unit, value)
    outside = outside_icom_range(path, unit, value)
    assert isinstance(placeholder, bool) and isinstance(outside, bool)
    if placeholder and TEMPERATURE_UNITS.get(unit or "") is not None:
        assert float(value) in TEMPERATURE_PLACEHOLDERS
    if isinstance(value, bool) or not isinstance(value, int | float):
        assert not placeholder and not outside


@given(path=PATHS, celsius=st.sampled_from(CELSIUS), value=NUMBERS)
def test_every_celsius_spelling_has_the_same_placeholders_and_range(
    path, celsius, value
) -> None:
    assert is_placeholder(path, celsius, value) == is_placeholder(path, "°C", value)
    assert outside_icom_range(path, celsius, value) == outside_icom_range(
        path, "°C", value
    )


@given(path=PATHS, value=st.floats(min_value=-500, max_value=1000))
def test_the_icom_range_is_the_same_in_fahrenheit(path, value) -> None:
    for boundary in (-100.0, 200.0):
        if abs(value - boundary) < 1e-6:
            return
    fahrenheit = value * 9 / 5 + 32
    assert outside_icom_range(path, "°F", fahrenheit) == outside_icom_range(
        path, "°C", value
    )


def _temperature_reading(path: str, unit, value, **metadata) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit=unit, **metadata),
    )


@example(celsius="Celsius", value=3276.7, icom=False)
@given(
    celsius=st.sampled_from(CELSIUS),
    value=NUMBERS,
    icom=st.booleans(),
)
def test_a_temperature_reads_alike_in_every_celsius_spelling(
    celsius, value, icom
) -> None:
    path = "/system/sensors/temperatures/outdoor_t1"
    read = temperature(_temperature_reading(path, celsius, value), icom=icom)
    assert read == temperature(_temperature_reading(path, "°C", value), icom=icom)
    if read is not None:
        assert math.isfinite(read)
        assert float(value) not in TEMPERATURE_PLACEHOLDERS
        assert read == float(value)


@given(
    fahrenheit=st.sampled_from(FAHRENHEIT),
    value=st.floats(min_value=-200, max_value=500),
)
def test_a_fahrenheit_temperature_is_read_in_celsius(fahrenheit, value) -> None:
    path = "/system/sensors/temperatures/outdoor_t1"
    read = temperature(_temperature_reading(path, fahrenheit, value))
    assume_reading = read is not None
    if assume_reading:
        assert math.isclose(read, (value - 32) * 5 / 9, abs_tol=1e-9)


@given(
    value=st.floats(min_value=-50, max_value=150),
    minimum=st.floats(min_value=-50, max_value=150),
    span=st.floats(min_value=0, max_value=100),
)
def test_a_temperature_outside_its_advertised_limits_is_no_reading(
    value, minimum, span
) -> None:
    maximum = minimum + span
    read = temperature(
        _temperature_reading(
            "/heatingCircuits/hc1/roomtemperature",
            "C",
            value,
            minimum=minimum,
            maximum=maximum,
        )
    )
    assert (read is not None) == (minimum <= value <= maximum)


# --- a setpoint converted from another unit ------------------------------------


@given(
    minimum=st.sampled_from((-20.0, 0.0, 5.0, 10.0, 19.5, 30.0)),
    ticks=st.integers(min_value=1, max_value=200),
    step=st.sampled_from((0.1, 0.2, 0.5, 1.0, 2.0, 5.0)),
    shown_fraction=st.floats(min_value=0, max_value=1),
)
def test_a_converted_setpoint_moves_to_the_nearest_step_within_the_limits(
    minimum, ticks, step, shown_fraction
) -> None:
    """With limits on the grid (as every gateway reports them), a value
    chosen in °F between the limits is written on the grid between them."""
    maximum = round(minimum + ticks * step, 6)
    low_f, high_f = minimum * 9 / 5 + 32, maximum * 9 / 5 + 32
    shown = min(max(round(low_f + shown_fraction * (high_f - low_f), 1), low_f), high_f)
    native = (shown - 32) * 5 / 9
    snapped = snap_to_grid(native, minimum, step)
    assert minimum - 1e-9 <= snapped <= maximum + 1e-9
    grid = (snapped - minimum) / step
    assert math.isclose(grid, round(grid), abs_tol=1e-7)
    assert abs(snapped - native) <= step / 2 + 1e-6
    assert snap_to_grid(snapped, minimum, step) == snapped


@given(
    value=st.floats(allow_nan=True, allow_infinity=True),
    minimum=st.floats(allow_nan=True, allow_infinity=True),
    step=st.one_of(st.none(), st.floats(allow_nan=True, allow_infinity=True)),
)
def test_a_value_without_a_usable_grid_stays_as_it_is(value, minimum, step) -> None:
    usable = (
        step is not None
        and math.isfinite(step)
        and step > 0
        and math.isfinite(value)
        and math.isfinite(minimum)
    )
    if not usable:
        snapped = snap_to_grid(value, minimum, step)
        assert snapped is value or (math.isnan(value) and math.isnan(snapped))


# --- the checks of a numeric write --------------------------------------------

_WRITE_PATHS = (
    # (path, step of the write grid counted from 0, or None)
    ("/heatingCircuits/hc1/temperatureLevels/eco", 0.5),
    ("/dhwCircuits/dhw1/temperatureLevels/high", 1.0),
    ("/heatingCircuits/hc1/manualRoomSetpoint", 0.5),
    ("/system/variableTariff/ch/highPriceDelta", None),
    # A zone of a room controller (the advertised step counts there).
    ("/zones/zn1/manualTemperatureHeating", None),
)


@given(
    target=st.sampled_from(_WRITE_PATHS),
    unit=st.sampled_from(CELSIUS),
    minimum=st.one_of(st.none(), st.floats(min_value=-60, max_value=120)),
    span=st.floats(min_value=0, max_value=80),
    step=st.one_of(st.none(), st.sampled_from((0.1, 0.5, 1.0, 0.0, -1.0))),
    value=st.one_of(
        st.floats(allow_nan=True, allow_infinity=True),
        st.integers(min_value=-1000, max_value=1000),
        st.integers(min_value=-200, max_value=240).map(lambda half: half / 2),
    ),
)
def test_a_numeric_write_is_accepted_within_its_limits_or_refused(
    target, unit, minimum, span, step, value
) -> None:
    path, grid = target
    maximum = None if minimum is None else minimum + span

    def resource(spelling: str) -> Resource:
        return Resource(
            path,
            value=minimum if minimum is not None else 20.0,
            has_value=True,
            metadata=ResourceMetadata(
                resource_type="floatValue",
                unit=spelling,
                minimum=minimum,
                maximum=maximum,
                writable=True,
                step_size=step,
            ),
        )

    def outcome(spelling: str) -> str | None:
        try:
            validate_control_value(resource(spelling), value)
        except WriteValidationError as err:
            return type(err).__name__ + str(err)
        return None

    refused = outcome(unit)
    # K9: every spelling of degrees Celsius decides alike.
    assert refused == outcome("C")
    if refused is not None:
        return
    # S-01: limits the gateway does not report count as the fallback of the
    # write policy (the app's limits); a policy without one refuses.
    low, high = (
        (minimum, maximum)
        if minimum is not None
        else assess_control(resource("C")).policy.fallback_bounds or (None, None)
    )
    assert low is not None and high is not None
    assert math.isfinite(value) and low <= value <= high
    if grid is not None:
        assert math.isclose(value / grid, round(value / grid), abs_tol=1e-7)


@given(value=st.floats(min_value=-999.99, max_value=999.99))
def test_a_program_setpoint_text_reads_back_as_the_same_number(value) -> None:
    text = canonical_number(value)
    assert "." in text
    assert float(text) == round(value, 2)
    assert canonical_number(float(text)) == text


# --- numbers no float can hold ----------------------------------------------

OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
HUGE = 10**400


def _cloud_body(**changes) -> dict:
    return {
        "id": OUTDOOR,
        "type": "floatValue",
        "unitOfMeasure": "C",
        "value": 4.5,
        **changes,
    }


def test_a_whole_number_no_float_can_hold_is_no_cloud_reading() -> None:
    """A value of 400 digits is refused like NaN; as a limit or a state it
    counts as not reported, the reading stays."""
    for value in (HUGE, -HUGE, [1, HUGE], {"a": HUGE}):
        with pytest.raises(InvalidPayload):
            parse_resource(_cloud_body(value=value), path=OUTDOOR)
    resource = parse_resource(
        _cloud_body(
            minValue=-HUGE,
            maxValue=HUGE,
            stepSize=HUGE,
            state=[{"off": HUGE}, {"lowflow": HUGE}],
        ),
        path=OUTDOOR,
    )
    assert resource.value == 4.5
    assert (resource.metadata.minimum, resource.metadata.maximum) == (None, None)
    assert {"minValue", "maxValue"} <= set(resource.metadata.metadata_issues)
    assert resource.metadata.step_size is None
    assert not resource.metadata.step_size_valid
    assert resource.metadata.off_values == ()
    assert resource.metadata.below_range_values == ()
    # X91: an error marker no number can match is left out; the other
    # markers and the reading stay.
    errors = parse_resource(_cloud_body(state=[{"open": HUGE}]), path=OUTDOOR)
    assert errors.metadata.numeric_error_states_valid
    assert errors.metadata.numeric_error_values == ()
    assert temperature(resource) == 4.5


@example(value=HUGE, unit="C", icom=False)
@example(value=10**308, unit="Celsius", icom=True)
@example(value=-(10**309), unit="°C", icom=True)
@given(
    value=st.one_of(
        st.integers(min_value=-(10**400), max_value=10**400),
        st.floats(),
        st.sampled_from(sorted(TEMPERATURE_PLACEHOLDERS)),
    ),
    unit=st.sampled_from(CELSIUS),
    icom=st.booleans(),
)
def test_any_cloud_number_is_refused_by_the_parser_or_read_without_error(
    value, unit, icom
) -> None:
    body = json.loads(json.dumps(_cloud_body(value=value, unitOfMeasure=unit)))
    try:
        resource = parse_resource(body, path=OUTDOOR)
    except InvalidPayload:
        assert isinstance(value, float) or abs(value) > 1e308
        return
    is_placeholder(OUTDOOR, unit, resource.value)
    outside_icom_range(OUTDOOR, unit, resource.value)
    read = temperature(resource, icom=icom)
    assert read is None or math.isfinite(read)


@pytest.mark.parametrize("value", [HUGE, -HUGE], ids=["above", "below"])
def test_a_whole_number_no_float_can_hold_is_no_local_reading(value) -> None:
    with pytest.raises(LocalResourceError) as raised:
        local(RETURN, value)
    assert raised.value.problem is Problem.INVALID_JSON


@pytest.mark.parametrize(
    "number",
    ["9e308", "-1.7976931348623159e308", "1" + "0" * 309],
    ids=["decimal", "negative", "whole"],
)
def test_a_local_number_beyond_the_range_of_a_float_is_refused(number) -> None:
    with pytest.raises(LocalResourceError) as raised:
        load_json(f'{{"value": {number}}}'.encode())
    assert raised.value.problem is Problem.INVALID_JSON
    assert load_json(b'{"value": 1.7976931348623157e308}') == {
        "value": Decimal("1.7976931348623157e308")
    }


@example(local_unit="C", cloud_unit="Celsius", value=Decimal("31.5"))
@given(
    local_unit=st.sampled_from(("C", "°C", "degC", "Celsius", "celsius")),
    cloud_unit=st.sampled_from(CELSIUS),
    value=st.one_of(
        st.integers(min_value=-60, max_value=150),
        st.decimals(min_value=-60, max_value=150, places=2),
        st.integers(min_value=-(10**308), max_value=10**308),
    ),
)
def test_a_local_reading_replaces_the_cloud_value_exactly_in_any_celsius_spelling(
    local_unit, cloud_unit, value
) -> None:
    observation = local(RETURN, json.loads(str(value)), unitOfMeasure=local_unit)
    shown = local_snapshot(cloud(RETURN, 30.0, unit=cloud_unit), observation, TARGET)
    assert shown is not None
    assert shown.resource.value == float(value)
    assert isinstance(shown.resource.value, float)


_COMPONENT = st.one_of(
    st.integers(min_value=-10, max_value=2_000_000),
    st.sampled_from(("240", "16", " 24 ", "0", "1234567", "", "x")),
    json_scalars,
)


@given(
    rows=st.lists(
        st.one_of(
            st.fixed_dictionaries(
                {"Id": _COMPONENT},
                optional={"Tok": _COMPONENT, "Ver": json_scalars},
            ),
            json_scalars,
        ),
        max_size=80,
    )
)
def test_the_component_list_reads_only_bounded_component_numbers(rows) -> None:
    components = icom_components(
        Resource(
            SYSTEM_INFO_PATH,
            values=tuple(rows),
            has_values=True,
            metadata=ResourceMetadata(resource_type="systeminfo"),
        )
    )
    assert len(components.items) <= 64
    for identifier, token in components.items:
        assert identifier.isdecimal() and len(identifier) <= 6
        assert token is None or (token.isdecimal() and len(token) <= 6)
    # S-21: type 240 with token 9, or type 240 without a token.
    assert components.hmi800_hp_light == any(
        identifier == "240" and token in (None, "9")
        for identifier, token in components.items
    )
    assert components.hidden_circuits <= {"hc1", "hc2", "hc3", "hc4"}
