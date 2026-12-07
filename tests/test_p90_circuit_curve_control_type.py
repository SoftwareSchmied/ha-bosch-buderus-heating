"""P90: heating curve, room influence and control type of a heating circuit.

The heating curve points (``heatCurveMin``, ``heatCurveMax``) and the room
influence (``roomInfluence``) of a circuit become numbers where the gateway
reports them writable with limits (an iCom gateway does, see
docs/resource-inventory.md); the control type (``controlType``) becomes a
selection over the advertised values, disabled by default. All of them write
through the usual contract: the guards are read again in one request, one
PUT, read back, never repeated. The shapes follow the iCom gateway fixture;
every value is constructed. Nothing here confirms behaviour on a real
installation.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from time import monotonic
from typing import Any

import pytest
from homeassistant.components.climate.const import HVACMode
from homeassistant.components.number import NumberDeviceClass
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating import hc_controls_extra as extra
from custom_components.bosch_buderus_heating.circuit_controls import (
    GENERIC_ONLY_POLICIES,
    GUARDED_POLICIES,
    coupled_paths,
    guard_paths,
)
from custom_components.bosch_buderus_heating.controls_flow import controls
from custom_components.bosch_buderus_heating.coordinator import Freshness
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.pointt import (
    RequestTimeout,
    ResourceForbidden,
    ServiceUnavailable,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.pointt.models import BatchItemResult
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.select import build_select_descriptions
from custom_components.bosch_buderus_heating.writes import (
    RRC_CONTEXT,
    UNCHECKED_CONTEXT,
    assess_control,
)
from tests.circuit_control_helpers import (
    Cloud,
    coordinator_for,
    number_entity,
    select_entity,
)

COMPONENT = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
ROOT = "/heatingCircuits/hc1"
CURVE_MIN = ROOT + "/heatCurveMin"
CURVE_MAX = ROOT + "/heatCurveMax"
INFLUENCE = ROOT + "/roomInfluence"
CONTROL_TYPE = ROOT + "/controlType"
MODE = ROOT + "/operationMode"
MANUAL = ROOT + "/manualRoomSetpoint"


def _float(path: str, value: float, low: float, high: float, **fields: Any):
    return {
        "id": path,
        "type": "floatValue",
        "value": value,
        "writeable": 1,
        "unitOfMeasure": "C",
        "minValue": low,
        "maxValue": high,
        **fields,
    }


def _control_type(value: str = "outdoorTemperature", allowed=None, **fields: Any):
    item: dict[str, Any] = {
        "id": CONTROL_TYPE,
        "type": "stringValue",
        "value": value,
        "writeable": 1,
        **fields,
    }
    if allowed is not False:
        item["allowedValues"] = (
            ["outdoorTemperature", "roomTemperature", "constants"]
            if allowed is None
            else allowed
        )
    return item


CURVE_MIN_ITEM = _float(CURVE_MIN, 25, 10, 40)
CURVE_MAX_ITEM = _float(CURVE_MAX, 60, 25, 90)
INFLUENCE_ITEM = _float(INFLUENCE, 3, 0, 10, unitOfMeasure="K")


def _plant(*items: dict[str, Any], control_type: dict[str, Any] | None = None):
    base = [
        control_type or _control_type(),
        {
            "id": MODE,
            "type": "stringValue",
            "value": "manual",
            "writeable": 1,
            "allowedValues": ["off", "manual", "auto"],
        },
        _float(MANUAL, 20, 5, 30),
        {"id": ROOT + "/roomtemperature", "type": "floatValue", "value": 20.5},
    ]
    return {item["id"]: parse_resource(item) for item in (*base, *items)}


def _curve_plant(**kwargs: Any):
    return _plant(CURVE_MIN_ITEM, CURVE_MAX_ITEM, INFLUENCE_ITEM, **kwargs)


def _numbers(resources, context=None):
    return {
        item.resource_path: item
        for item in build_number_descriptions(resources, context)
    }


def _selects(resources, context=None):
    return {
        item.resource_path: item
        for item in build_select_descriptions(resources, context)
    }


def _setup(hass, resources=None, *, device_type: str = "icom"):
    coordinator = coordinator_for(
        hass, resources or _curve_plant(), device_type=device_type
    )
    return coordinator, Cloud(coordinator)


# Point 1: heating curve and room influence ----------------------------------


def test_curve_points_and_room_influence_are_numbers_with_the_gateway_limits():
    numbers = _numbers(_curve_plant())
    low, high, influence = numbers[CURVE_MIN], numbers[CURVE_MAX], numbers[INFLUENCE]
    assert low.write_policy is extra.HEAT_CURVE_MIN_POLICY
    assert high.write_policy is extra.HEAT_CURVE_MAX_POLICY
    assert influence.write_policy is extra.ROOM_INFLUENCE_POLICY
    assert (low.native_min_value, low.native_max_value) == (10, 40)
    assert (high.native_min_value, high.native_max_value) == (25, 90)
    assert (influence.native_min_value, influence.native_max_value) == (0, 10)
    # Without an advertised step, whole degrees.
    assert low.native_step == high.native_step == influence.native_step == 1.0
    assert low.translation_key == "heating_circuit_heat_curve_min"
    assert high.translation_key == "heating_circuit_heat_curve_max"
    assert influence.translation_key == "heating_circuit_room_influence"
    assert low.device_class is NumberDeviceClass.TEMPERATURE
    assert low.native_unit_of_measurement == "°C"
    # The room influence is a temperature difference: K, no device class.
    assert influence.device_class is None
    assert influence.native_unit_of_measurement == "K"
    for description in (low, high, influence):
        # Enabled (available controls), configuration, icon from icons.json.
        assert description.entity_registry_enabled_default is True
        assert description.entity_category is EntityCategory.CONFIG
        assert description.icon is None


def test_an_advertised_step_is_used():
    resources = _plant(_float(CURVE_MAX, 60, 25, 90, stepSize=0.5))
    assert _numbers(resources)[CURVE_MAX].native_step == 0.5


@pytest.mark.parametrize(
    ("item", "reason"),
    [
        ({**CURVE_MAX_ITEM, "writeable": 0}, "not_writable"),
        ({k: v for k, v in CURVE_MAX_ITEM.items() if k != "minValue"}, None),
        ({k: v for k, v in CURVE_MAX_ITEM.items() if k != "maxValue"}, None),
        ({**CURVE_MAX_ITEM, "unitOfMeasure": "%"}, "unsupported_unit"),
        ({**INFLUENCE_ITEM, "unitOfMeasure": "%"}, "unsupported_unit"),
        ({**CURVE_MAX_ITEM, "type": "stringValue", "value": "60"}, None),
    ],
)
def test_no_number_without_a_writable_path_with_limits(item, reason):
    resources = _plant(item)
    assert item["id"] not in _numbers(resources)
    if reason is not None:
        assert assess_control(resources[item["id"]]).rejection_reason == reason


def test_no_number_without_the_path():
    resources = _plant(CURVE_MAX_ITEM)
    assert set(_numbers(resources)) & {CURVE_MIN, INFLUENCE} == set()
    assert CURVE_MAX in _numbers(resources)


@pytest.mark.parametrize("unit", ["", "other", "C", "°C"])
def test_room_influence_takes_the_units_the_app_shows(unit):
    resources = _plant({**INFLUENCE_ITEM, "unitOfMeasure": unit})
    description = _numbers(resources)[INFLUENCE]
    assert description.device_class is None
    # A temperature difference: K also for a Celsius spelling.
    assert description.native_unit_of_measurement == (
        None if unit in ("", "other") else "K"
    )


def test_a_room_controller_keeps_its_own_curve_and_nothing_before_the_check():
    resources = _curve_plant()
    for path in (CURVE_MIN, CURVE_MAX, INFLUENCE):
        policy = assess_control(resources[path], RRC_CONTEXT).policy
        assert policy not in GENERIC_ONLY_POLICIES
        assert (
            assess_control(resources[path], UNCHECKED_CONTEXT).rejection_reason
            == "room_controller_check_pending"
        )
    assert (
        set(_numbers(resources, UNCHECKED_CONTEXT))
        & {
            CURVE_MIN,
            CURVE_MAX,
            INFLUENCE,
        }
        == set()
    )


def test_the_points_guard_each_other_and_the_control_type():
    assert {
        extra.HEAT_CURVE_MIN_POLICY,
        extra.HEAT_CURVE_MAX_POLICY,
        extra.ROOM_INFLUENCE_POLICY,
        extra.CONTROL_TYPE_POLICY,
    } <= GUARDED_POLICIES
    assert coupled_paths(CURVE_MIN, extra.HEAT_CURVE_MIN_POLICY) == (CURVE_MAX,)
    assert coupled_paths(CURVE_MAX, extra.HEAT_CURVE_MAX_POLICY) == (CURVE_MIN,)
    assert coupled_paths(INFLUENCE, extra.ROOM_INFLUENCE_POLICY) == ()
    assert guard_paths(CURVE_MIN, extra.HEAT_CURVE_MIN_POLICY) == (
        CURVE_MIN,
        CONTROL_TYPE,
        CURVE_MAX,
    )
    # The control type is its own guard once.
    assert guard_paths(CONTROL_TYPE, extra.CONTROL_TYPE_POLICY) == (CONTROL_TYPE,)


async def test_a_curve_point_writes_once_after_reading_its_guards(hass):
    coordinator, cloud = _setup(hass)
    entity = number_entity(hass, coordinator, CURVE_MAX)
    await entity.async_set_native_value(55)
    assert cloud.puts == [(CURVE_MAX, 55.0)]
    # The setting, the control type and the other point in one request.
    assert set(cloud.bulk_calls[0]) == {CURVE_MAX, CONTROL_TYPE, CURVE_MIN}
    assert entity.native_value == 55


async def test_the_room_influence_writes_once(hass):
    coordinator, cloud = _setup(hass)
    entity = number_entity(hass, coordinator, INFLUENCE)
    await entity.async_set_native_value(5)
    assert cloud.puts == [(INFLUENCE, 5.0)]
    assert set(cloud.bulk_calls[0]) == {INFLUENCE, CONTROL_TYPE}


@pytest.mark.parametrize(
    ("path", "value"),
    [(CURVE_MIN, 40), (CURVE_MAX, 24)],
)
async def test_the_base_point_never_goes_above_the_end_point(hass, path, value):
    """Base point 25 and end point 30: a base point above 30 or an end point
    below 25 is refused unsent."""
    resources = _plant(CURVE_MIN_ITEM, _float(CURVE_MAX, 30, 20, 90))
    coordinator, cloud = _setup(hass, resources)
    with pytest.raises(ServiceValidationError) as error:
        await number_entity(hass, coordinator, path).async_set_native_value(
            31 if path == CURVE_MIN else value
        )
    assert error.value.translation_key == "heat_curve_order"
    assert cloud.puts == []


async def test_equal_points_are_allowed(hass):
    resources = _plant(CURVE_MIN_ITEM, _float(CURVE_MAX, 30, 20, 90))
    coordinator, cloud = _setup(hass, resources)
    await number_entity(hass, coordinator, CURVE_MIN).async_set_native_value(30)
    assert cloud.puts == [(CURVE_MIN, 30.0)]


async def test_the_other_point_is_compared_as_read_now(hass):
    """The end point moved on the gateway since it was shown: the base point
    is checked against the new end point (read in the same request); a write
    that would cross it is refused unsent, one that does not is sent."""
    coordinator, cloud = _setup(hass)
    cloud.change(CURVE_MAX, value=30.0)
    entity = number_entity(hass, coordinator, CURVE_MIN)
    with pytest.raises(ServiceValidationError) as error:
        await entity.async_set_native_value(35)
    assert error.value.translation_key == "heat_curve_order"
    assert cloud.puts == []
    # The new end point is shown at once.
    assert coordinator.data[CURVE_MAX].resource.value == 30.0
    await entity.async_set_native_value(28)
    assert cloud.puts == [(CURVE_MIN, 28.0)]


async def test_another_point_without_a_number_refuses(hass):
    coordinator, cloud = _setup(hass)
    cloud.change(CURVE_MAX, value=None, has_value=False)
    with pytest.raises(ServiceValidationError) as error:
        await number_entity(hass, coordinator, CURVE_MIN).async_set_native_value(20)
    assert error.value.translation_key == "heat_curve_order"
    assert cloud.puts == []


async def test_another_point_without_a_current_reading_sends_nothing(hass):
    """The end point is known but its reading is not current, and the gateway
    does not answer it with the write either: the order cannot be checked."""
    coordinator, cloud = _setup(hass)
    snapshot = coordinator.data[CURVE_MAX]
    coordinator.data[CURVE_MAX] = replace(
        snapshot, available=False, freshness=Freshness.STALE
    )
    answer = cloud.bulk

    async def without_end_point(gateway, paths, **kwargs):
        return tuple(
            item if item.path != CURVE_MAX else BatchItemResult(gateway, CURVE_MAX, 403)
            for item in await answer(gateway, paths, **kwargs)
        )

    coordinator.client.get_resources_bulk.side_effect = without_end_point
    with pytest.raises(ServiceValidationError) as error:
        await number_entity(hass, coordinator, CURVE_MIN).async_set_native_value(39)
    assert error.value.translation_key == "write_validation_failed"
    assert cloud.puts == []


def test_the_order_rule_alone():
    resources = _curve_plant()
    low = resources[CURVE_MIN]
    check = extra.HEAT_CURVE_MIN_POLICY.value_check
    assert check is not None
    assert check(low, 60, resources) is None
    assert check(low, 61, resources) == "heat_curve_order"
    # A circuit without the end point keeps only the gateway limits.
    alone = {path: item for path, item in resources.items() if path != CURVE_MAX}
    assert check(low, 61, alone) is None
    # Another circuit's end point does not count.
    other = {**alone, "/heatingCircuits/hc2/heatCurveMax": resources[CURVE_MAX]}
    assert check(low, 61, other) is None


@pytest.mark.parametrize("value", [9, 41, 25.5])
async def test_outside_the_limits_or_off_the_grid_sends_nothing(hass, value):
    coordinator, cloud = _setup(hass)
    with pytest.raises((ServiceValidationError, WriteValidationError)):
        await number_entity(hass, coordinator, CURVE_MIN).async_set_native_value(value)
    assert cloud.puts == []


async def test_a_room_controller_circuit_refuses_the_curve(hass):
    resources = _curve_plant(control_type=_control_type("ISRC", ["ISRC", "room"]))
    coordinator, cloud = _setup(hass, resources)
    with pytest.raises(ServiceValidationError) as error:
        await number_entity(hass, coordinator, CURVE_MAX).async_set_native_value(55)
    assert error.value.translation_key == "circuit_room_controller"
    assert cloud.puts == []


async def test_a_control_type_changed_since_shown_sends_nothing(hass):
    coordinator, cloud = _setup(hass)
    cloud.change(CONTROL_TYPE, value="constants")
    with pytest.raises(ServiceValidationError) as error:
        await number_entity(hass, coordinator, CURVE_MAX).async_set_native_value(55)
    assert error.value.translation_key == "write_validation_failed"
    assert cloud.puts == []


# Failure paths with real write cycles ---------------------------------------


@pytest.mark.parametrize(
    ("failure", "key"),
    [
        (ResourceForbidden(CURVE_MAX, 403), "write_refused"),
        (ServiceUnavailable(503), "write_not_confirmed"),
        (RequestTimeout("timeout"), "write_not_confirmed"),
    ],
)
async def test_a_failed_curve_write_is_never_repeated(hass, failure, key):
    coordinator, cloud = _setup(hass)
    cloud.put_error = failure
    with pytest.raises(HomeAssistantError) as error:
        await number_entity(hass, coordinator, CURVE_MAX).async_set_native_value(55)
    assert error.value.translation_key == key
    assert cloud.puts == [(CURVE_MAX, 55.0)]


async def test_a_read_back_with_another_value_is_not_confirmed(hass):
    coordinator, cloud = _setup(hass)
    cloud.stuck[CURVE_MAX] = 60.0
    with pytest.raises(HomeAssistantError) as error:
        await number_entity(hass, coordinator, CURVE_MAX).async_set_native_value(55)
    assert error.value.translation_key == "write_not_confirmed"
    assert cloud.puts == [(CURVE_MAX, 55.0)]
    assert cloud.gets.count(CURVE_MAX) >= 3


async def test_a_read_back_timeout_is_not_confirmed(hass):
    coordinator, cloud = _setup(hass)
    cloud.readback_error = RequestTimeout("timeout")
    with pytest.raises(HomeAssistantError) as error:
        await number_entity(hass, coordinator, INFLUENCE).async_set_native_value(4)
    assert error.value.translation_key == "write_not_confirmed"
    assert cloud.puts == [(INFLUENCE, 4.0)]


async def test_a_cloud_pause_sends_nothing(hass):
    """The gateway's protection pause (its circuit breaker is open): each
    change names the pause and sends nothing, not even its read."""
    coordinator, cloud = _setup(hass)
    coordinator._circuit_open_until = monotonic() + 600
    with pytest.raises(HomeAssistantError) as error:
        await number_entity(hass, coordinator, CURVE_MIN).async_set_native_value(20)
    assert error.value.translation_key == "command_cloud_protection_pause"
    with pytest.raises(HomeAssistantError) as error:
        await select_entity(hass, coordinator, CONTROL_TYPE).async_select_option(
            "roomTemperature"
        )
    assert error.value.translation_key == "command_cloud_protection_pause"
    assert cloud.puts == []
    assert cloud.bulk_calls == []


def test_the_curve_points_are_rows_of_the_dialog_and_the_control_type_is_not(hass):
    coordinator = coordinator_for(hass, _curve_plant())
    rows = set(controls(coordinator))
    assert {CURVE_MIN, CURVE_MAX, INFLUENCE} <= rows
    assert CONTROL_TYPE not in rows


# Point 5: control type --------------------------------------------------------


def test_the_control_type_is_a_disabled_selection_of_the_advertised_values():
    description = _selects(_curve_plant())[CONTROL_TYPE]
    assert description.write_policy is extra.CONTROL_TYPE_POLICY
    assert description.translation_key == "heating_circuit_control_type"
    assert description.entity_registry_enabled_default is False
    assert description.entity_category is EntityCategory.CONFIG
    assert description.icon is None
    # Any advertised code (unknown ones as reported), translated keys for the
    # known ones ("constants" is the state "constant" of the sensor).
    assert description.options == ["outdoorTemperature", "roomTemperature", "constant"]


def test_the_k40_values_without_single_room_control():
    resources = _plant(
        control_type=_control_type(
            "wdcsimplified", ["wdcoptimized", "wdcsimplified", "ISRC", "vbh"]
        )
    )
    assert _selects(resources)[CONTROL_TYPE].options == [
        "wdcoptimized",
        "wdcsimplified",
        "vbh",
    ]


@pytest.mark.parametrize(
    "item",
    [
        _control_type(allowed=False),
        _control_type(allowed=[]),
        _control_type(allowed=["outdoorTemperature"]),
        _control_type(allowed=["outdoorTemperature", "ISRC"]),
        _control_type(writeable=0),
    ],
)
def test_no_selection_without_a_writable_list_of_two(item):
    assert CONTROL_TYPE not in _selects(_plant(control_type=item))


def test_no_generic_selection_on_a_room_controller_or_before_the_check():
    resources = _curve_plant()
    assert CONTROL_TYPE not in _selects(resources, RRC_CONTEXT)
    assert CONTROL_TYPE not in _selects(resources, UNCHECKED_CONTEXT)


async def test_single_room_control_is_never_written(hass):
    """Advertised, but never offered and never sent."""
    resources = _curve_plant(
        control_type=_control_type(
            "wdcsimplified", ["wdcoptimized", "wdcsimplified", "ISRC", "vbh"]
        )
    )
    coordinator, cloud = _setup(hass, resources)
    entity = select_entity(hass, coordinator, CONTROL_TYPE)
    assert "isrc" not in entity.options
    with pytest.raises(ServiceValidationError):
        await entity.async_select_option("isrc")
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            CONTROL_TYPE, "ISRC", extra.CONTROL_TYPE_POLICY
        )
    assert cloud.puts == []


async def test_a_circuit_on_single_room_control_keeps_it(hass):
    resources = _curve_plant(
        control_type=_control_type("ISRC", ["ISRC", "room", "outdoor"])
    )
    coordinator, cloud = _setup(hass, resources)
    entity = select_entity(hass, coordinator, CONTROL_TYPE)
    assert entity.current_option is None
    with pytest.raises(ServiceValidationError) as error:
        await entity.async_select_option("room")
    assert error.value.translation_key == "circuit_room_controller"
    assert cloud.puts == []


def _climate(hass, coordinator):
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity.hass = hass
    return entity


async def test_the_climate_locks_follow_a_switch_of_the_control_type(hass):
    """Constant values lock the climate at once after the confirmed switch;
    switching back opens it again. Every write goes out once."""
    coordinator, cloud = _setup(hass, device_type="K40")
    climate = _climate(hass, coordinator)
    select = select_entity(hass, coordinator, CONTROL_TYPE)
    assert climate.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]

    await select.async_select_option("constant")
    assert cloud.puts == [(CONTROL_TYPE, "constants")]
    assert select.current_option == "constant"
    assert climate.hvac_modes == [HVACMode.HEAT]
    with pytest.raises(ServiceValidationError):
        await climate.async_set_hvac_mode(HVACMode.AUTO)
    with pytest.raises(ServiceValidationError):
        await climate.async_set_temperature(temperature=22)
    assert len(cloud.puts) == 1

    await select.async_select_option("outdoorTemperature")
    assert cloud.puts[-1] == (CONTROL_TYPE, "outdoorTemperature")
    assert climate.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
    await climate.async_set_temperature(temperature=22)
    assert cloud.puts[-1] == (MANUAL, 22.0)
    assert len(cloud.puts) == 3


async def test_a_switch_on_the_gateway_locks_the_climate_unsent(hass):
    """The control type changed on the gateway since it was shown: the
    climate's next write reads it again and sends nothing."""
    coordinator, cloud = _setup(hass, device_type="K40")
    climate = _climate(hass, coordinator)
    cloud.change(CONTROL_TYPE, value="constants")
    with pytest.raises(HomeAssistantError):
        await climate.async_set_temperature(temperature=22)
    assert cloud.puts == []
    # The new control type was read with the refused write and is shown.
    assert coordinator.data[CONTROL_TYPE].resource.value == "constants"
    assert climate.hvac_modes == [HVACMode.HEAT]


@pytest.mark.parametrize(
    ("failure", "key"),
    [
        (ResourceForbidden(CONTROL_TYPE, 403), "write_refused"),
        (RequestTimeout("timeout"), "write_not_confirmed"),
    ],
)
async def test_a_failed_switch_keeps_the_climate_as_it_was(hass, failure, key):
    coordinator, cloud = _setup(hass, device_type="K40")
    climate = _climate(hass, coordinator)
    cloud.put_error = failure
    with pytest.raises(HomeAssistantError) as error:
        await select_entity(hass, coordinator, CONTROL_TYPE).async_select_option(
            "constant"
        )
    assert error.value.translation_key == key
    assert cloud.puts == [(CONTROL_TYPE, "constants")]
    assert coordinator.data[CONTROL_TYPE].resource.value == "outdoorTemperature"
    assert climate.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]


async def test_a_switch_the_read_back_does_not_show_is_not_confirmed(hass):
    coordinator, cloud = _setup(hass, device_type="K40")
    cloud.stuck[CONTROL_TYPE] = "outdoorTemperature"
    with pytest.raises(HomeAssistantError) as error:
        await select_entity(hass, coordinator, CONTROL_TYPE).async_select_option(
            "constant"
        )
    assert error.value.translation_key == "write_not_confirmed"
    assert cloud.puts == [(CONTROL_TYPE, "constants")]


# Translations and icons -------------------------------------------------------


def test_names_states_errors_and_icons_in_every_language():
    files = sorted((COMPONENT / "translations").glob("*.json"))
    assert len(files) == 19
    sensor_states = None
    for path in [COMPONENT / "strings.json", *files]:
        data = json.loads(path.read_text(encoding="utf-8"))
        numbers = data["entity"]["number"]
        for key in (
            "heating_circuit_heat_curve_min",
            "heating_circuit_heat_curve_max",
            "heating_circuit_room_influence",
        ):
            assert numbers[key]["name"], (path.name, key)
        select = data["entity"]["select"]["heating_circuit_control_type"]
        assert select["name"], path.name
        states = set(select["state"])
        assert states == set(
            data["entity"]["sensor"]["heating_circuit_control_type"]["state"]
        )
        sensor_states = sensor_states or states
        assert states == sensor_states, path.name
        assert data["exceptions"]["heat_curve_order"]["message"], path.name
    icons = json.loads((COMPONENT / "icons.json").read_text(encoding="utf-8"))
    for key in (
        "heating_circuit_heat_curve_min",
        "heating_circuit_heat_curve_max",
        "heating_circuit_room_influence",
    ):
        assert icons["entity"]["number"][key]["default"].startswith("mdi:")
    assert icons["entity"]["select"]["heating_circuit_control_type"]["default"]


# Controls dialog ---------------------------------------------------------------


async def _dialog(hass, coordinator):
    from custom_components.bosch_buderus_heating.config_flow import (
        BoschBuderusOptionsFlow,
    )

    options = BoschBuderusOptionsFlow(coordinator.config_entry)
    options.hass = hass
    result = await options.async_step_controls()
    if result.get("step_id") != "operate":
        result = await options.async_step_operate()
    return options, result


async def test_a_dialog_draft_that_crosses_the_points_sends_nothing(
    hass, enable_custom_integrations
):
    """Base point 25 to 70 with the end point 60 to 65: the draft as a whole
    breaks the order, so nothing is written."""
    coordinator, cloud = _setup(hass)
    options, _ = await _dialog(hass, coordinator)
    result = await options.async_step_operate(
        {"controls": {"changes": {CURVE_MIN: 40, CURVE_MAX: 30}}}
    )
    assert result["errors"] == {"base": "controls_heat_curve_order"}
    assert cloud.puts == []


async def test_a_dialog_draft_moves_both_points_in_order(
    hass, enable_custom_integrations
):
    """Both points move up past the old end point: the end point goes first,
    so each write keeps the order; both are confirmed."""
    resources = _plant(_float(CURVE_MIN, 25, 10, 90), _float(CURVE_MAX, 30, 10, 90))
    coordinator, cloud = _setup(hass, resources)
    options, _ = await _dialog(hass, coordinator)
    result = await options.async_step_operate(
        {"controls": {"changes": {CURVE_MIN: 40, CURVE_MAX: 50}}}
    )
    assert not result["errors"]
    assert cloud.puts == [(CURVE_MAX, 50.0), (CURVE_MIN, 40.0)]
    # And down again: the base point goes first.
    options, _ = await _dialog(hass, coordinator)
    result = await options.async_step_operate(
        {"controls": {"changes": {CURVE_MIN: 20, CURVE_MAX: 30}}}
    )
    assert not result["errors"]
    assert cloud.puts[2:] == [(CURVE_MIN, 20.0), (CURVE_MAX, 30.0)]


def test_the_write_order_also_for_other_circuit_names():
    from custom_components.bosch_buderus_heating.controls_flow import _write_order

    low = parse_resource(_float("/heatingCircuits/hcA/heatCurveMin", 25, 10, 90))
    high = parse_resource(_float("/heatingCircuits/hcA/heatCurveMax", 30, 10, 90))
    up = sorted(
        [(low.path, 40, low), (high.path, 50, high)],
        key=lambda item: _write_order(*item),
    )
    assert [path for path, _, _ in up] == [high.path, low.path]
    down = sorted(
        [(low.path, 15, low), (high.path, 20, high)],
        key=lambda item: _write_order(*item),
    )
    assert [path for path, _, _ in down] == [low.path, high.path]


async def test_a_crossing_draft_of_another_circuit_name_sends_nothing(
    hass, enable_custom_integrations
):
    """The whole draft is checked also for a circuit outside the numbering
    of the room controllers (here ``hc0``)."""
    other = "/heatingCircuits/hc0"
    resources = {
        path.replace(ROOT, other): replace(
            resource, path=resource.path.replace(ROOT, other)
        )
        for path, resource in _curve_plant().items()
    }
    coordinator, cloud = _setup(hass, resources)
    options, _ = await _dialog(hass, coordinator)
    result = await options.async_step_operate(
        {
            "controls": {
                "changes": {
                    other + "/heatCurveMin": 40,
                    other + "/heatCurveMax": 30,
                }
            }
        }
    )
    assert result["errors"] == {"base": "controls_heat_curve_order"}
    assert cloud.puts == []
