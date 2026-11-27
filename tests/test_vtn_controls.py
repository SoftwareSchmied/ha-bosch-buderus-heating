"""The variable tariff of a K30/K40 as controls (P11.6).

The settings follow ``fixtures/contracts/connectkey/variable-tariff-k40.json``
(constructed limits and variants). The heating setpoints are entered as
absolute temperatures like in the app; the gateway keeps two of them as
deltas from the mid-price setpoint. Every write runs through the real
coordinator and write service on the fake gateway of
``tests/helpers/write_contract`` (one request per value, never one twice,
read-back), including a gateway that stores a delta with the other sign.
Nothing here confirms behaviour on a real installation.
"""

from __future__ import annotations

import json

import pytest
from homeassistant.const import EntityCategory
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM

from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.pointt import RequestTimeout, Resource
from custom_components.bosch_buderus_heating.select import build_select_descriptions
from custom_components.bosch_buderus_heating.switch import build_switch_descriptions
from custom_components.bosch_buderus_heating.variable_tariff_controls import (
    HIGH_DELTA_PATH,
    LOW_DELTA_PATH,
    MID_PATH,
    Setpoint,
    Setpoints,
    target,
    writes,
)
from custom_components.bosch_buderus_heating.variable_tariff_numbers import (
    MISMATCH_KEY,
    RESTORE_KEY,
    UNCHECKED_KEY,
    VariableTariffSetpointNumber,
    track_variable_tariff_numbers,
)
from custom_components.bosch_buderus_heating.writes import assess_control
from tests.circuit_control_helpers import variant
from tests.helpers.write_contract import (
    TIMEOUT,
    ContractGateway,
    contract_coordinator,
)
from tests.test_write_guards import _Lifecycle

K40 = "connectkey/variable-tariff-k40.json"
ROOT = "/system/variableTariff"


def resources(key: str = "base", **values: float) -> dict[str, Resource]:
    """The fixture variant with other values of the three setpoints."""
    from dataclasses import replace

    items = dict(variant(K40, key))
    for name, path in (
        ("mid", MID_PATH),
        ("low", LOW_DELTA_PATH),
        ("high", HIGH_DELTA_PATH),
    ):
        if name in values:
            items[path] = replace(items[path], value=values[name])
    return items


def plant(hass, key: str = "base", **values: float):
    gateway = ContractGateway(*resources(key, **values).values())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    numbers = {setpoint: _number(hass, coordinator, setpoint) for setpoint in Setpoint}
    return gateway, coordinator, numbers


def _number(hass, coordinator, setpoint):
    entity = VariableTariffSetpointNumber(coordinator, setpoint)
    entity.hass = hass
    return entity


def puts(gateway: ContractGateway) -> list[tuple[str, object]]:
    return [(item.path.rsplit("/", 1)[1], item.value) for item in gateway.sent]


def shown(numbers) -> tuple[float | None, ...]:
    return tuple(numbers[item].native_value for item in Setpoint)


# --- the conversion -----------------------------------------------------------


def test_the_absolute_setpoints_follow_the_app():
    current = Setpoints(21.0, 2.0, 2.0)
    assert (current.low, current.high) == (23.0, 19.0)
    assert writes(Setpoint.LOW, 24.0, current) == ((LOW_DELTA_PATH, 3.0),)
    assert writes(Setpoint.HIGH, 18.5, current) == ((HIGH_DELTA_PATH, 2.5),)
    assert writes(Setpoint.MID, 22.0, current) == (
        (MID_PATH, 22.0),
        (LOW_DELTA_PATH, 1.0),
        (HIGH_DELTA_PATH, 3.0),
    )
    after = target(Setpoint.MID, 22.0, current)
    assert (after.mid, after.low, after.high) == (22.0, 23.0, 19.0)
    # The same value sends nothing; float noise does not count.
    assert writes(Setpoint.LOW, 23.0, current) == ()
    assert writes(Setpoint.LOW, 22.3, Setpoints(21.0, 1.3, 0.0)) == ()


# --- the entities ---------------------------------------------------------------


def test_switches_and_no_generic_numbers_or_selection():
    items = resources()
    switches = {item.translation_key: item for item in build_switch_descriptions(items)}
    assert set(switches) == {
        "vtn_ch_optimization",
        "vtn_dhw_optimization",
        "vtn_dhw_high_price_enable",
        "vtn_dhw_low_price_enable",
    }
    for item in switches.values():
        assert item.entity_registry_enabled_default is False
        assert item.entity_category is EntityCategory.CONFIG
    high = switches["vtn_dhw_high_price_enable"]
    assert (high.on_value, high.off_value) == ("yes", "no")
    assert switches["vtn_ch_optimization"].on_value == "on"
    # The three setpoints only through their own numbers.
    assert build_number_descriptions(items) == ()
    # No list of tariffs: the tariff stays a reading.
    assert build_select_descriptions(items) == ()


def test_the_tariff_is_a_selection_only_with_a_list():
    items = resources("tariff_list")
    (selection,) = build_select_descriptions(items)
    assert selection.translation_key == "vtn_tariff_id"
    assert selection.entity_registry_enabled_default is False
    assert selection.entity_category is EntityCategory.CONFIG
    assert assess_control(items[ROOT + "/tariffId"]).options == ("tariff-a", "tariff-b")


@pytest.mark.parametrize("key", ["read_only", "other_values"])
def test_other_values_or_no_writing_give_no_switch(key):
    found = {item.resource_path for item in build_switch_descriptions(resources(key))}
    if key == "read_only":
        assert found == set()
    else:
        # Only the switch with exactly its two values stays.
        assert found == {ROOT + "/dhw/optimization"}


@pytest.mark.parametrize(
    ("key", "count"),
    [("base", 3), ("no_limits", 0), ("one_limit", 0), ("read_only", 0)],
)
async def test_the_three_numbers_need_all_three_paths(hass, key, count):
    gateway = ContractGateway(*resources(key).values())
    coordinator = contract_coordinator(hass, gateway, device_type="K40")
    added: list = []
    lifecycle = _Lifecycle()
    track_variable_tariff_numbers(lifecycle, coordinator, added.extend)
    assert len(added) == count
    lifecycle.unload()


async def test_the_numbers_show_the_absolute_setpoints_and_their_ranges(hass):
    _, _, numbers = plant(hass)
    assert shown(numbers) == (21.0, 23.0, 19.0)
    mid, low, high = (numbers[item] for item in Setpoint)
    assert (mid.native_min_value, mid.native_max_value) == (15, 25)
    assert (low.native_min_value, low.native_max_value) == (21.0, 26.0)
    assert (high.native_min_value, high.native_max_value) == (16.0, 21.0)
    assert low.native_step == 0.5
    for entity in numbers.values():
        assert entity.available
        assert entity.entity_registry_enabled_default is False
        assert entity.entity_category is EntityCategory.CONFIG
    assert (
        mid.unique_id
        == "synthetic-gateway:system:variableTariff:ch:midPriceSetpoint:control"
    )
    assert low.unique_id.endswith(":system:variableTariff:ch:lowPriceSetpoint:control")
    assert high.translation_key == "vtn_high_price_setpoint"


# --- the writes -------------------------------------------------------------------


async def test_a_low_price_setpoint_writes_one_delta_and_reads_all_three(hass):
    gateway, _coordinator, numbers = plant(hass, mid=21.0, low=1.0, high=1.0)
    await numbers[Setpoint.LOW].async_set_native_value(23.0)
    assert puts(gateway) == [("lowPriceDelta", 2.0)]
    # Read first and after, each time all three in one request.
    bulks = [call.args[1] for call in gateway.client.get_resources_bulk.await_args_list]
    assert set(bulks[0]) == {MID_PATH, LOW_DELTA_PATH, HIGH_DELTA_PATH}
    assert set(bulks[-1]) == {MID_PATH, LOW_DELTA_PATH, HIGH_DELTA_PATH}
    assert shown(numbers) == (21.0, 23.0, 20.0)


async def test_a_high_price_setpoint_writes_one_delta(hass):
    gateway, _, numbers = plant(hass, mid=21.0, low=1.0, high=1.0)
    await numbers[Setpoint.HIGH].async_set_native_value(19.0)
    assert puts(gateway) == [("highPriceDelta", 2.0)]
    assert shown(numbers) == (21.0, 22.0, 19.0)


async def test_a_mid_price_setpoint_writes_three_values_in_the_app_order(hass):
    gateway, _, numbers = plant(hass)
    assert shown(numbers) == (21.0, 23.0, 19.0)
    await numbers[Setpoint.MID].async_set_native_value(22.0)
    assert puts(gateway) == [
        ("midPriceSetpoint", 22.0),
        ("lowPriceDelta", 1.0),
        ("highPriceDelta", 3.0),
    ]
    assert shown(numbers) == (22.0, 23.0, 19.0)


async def test_an_unchanged_value_sends_nothing(hass):
    gateway, _, numbers = plant(hass)
    await numbers[Setpoint.LOW].async_set_native_value(23.0)
    await numbers[Setpoint.MID].async_set_native_value(21.0)
    assert gateway.sent == []


@pytest.mark.parametrize(
    ("setpoint", "value"),
    [
        (Setpoint.LOW, 27.0),  # delta 6 above 5
        (Setpoint.LOW, 20.5),  # delta below 0
        (Setpoint.HIGH, 15.0),  # delta 6
        (Setpoint.MID, 26.0),  # above the mid-price limit
        (Setpoint.MID, 24.0),  # the low-price delta would be -1
        (Setpoint.MID, 17.5),  # the high-price delta would be -1.5
    ],
)
async def test_a_value_outside_any_of_the_three_limits_sends_nothing(
    hass, setpoint, value
):
    gateway, _, numbers = plant(hass)
    with pytest.raises(ServiceValidationError):
        await numbers[setpoint].async_set_native_value(value)
    assert gateway.sent == []


async def set_shown(entity: VariableTariffSetpointNumber, value: float) -> None:
    """Set a value in the unit shown, as the number service of Home Assistant
    does: converted into °C and kept within the limits."""
    native = entity.convert_to_native_value(value)
    native = min(max(native, entity.native_min_value), entity.native_max_value)
    await entity.async_set_native_value(native)


MID_22 = [("midPriceSetpoint", 22.0), ("lowPriceDelta", 1.0), ("highPriceDelta", 3.0)]
MID_23 = [("midPriceSetpoint", 23.0), ("lowPriceDelta", 0.0), ("highPriceDelta", 4.0)]


@pytest.mark.parametrize(
    ("setpoint", "fahrenheit", "expected"),
    [
        # 72 °F and 71.6 °F are 22.22 °C and 21.999999999999996 °C: 22 °C.
        (Setpoint.MID, 72.0, MID_22),
        (Setpoint.MID, 71.6, MID_22),
        # 73 °F is 22.78 °C: 23 °C.
        (Setpoint.MID, 73.0, MID_23),
        # 75 °F is 23.89 °C: 24 °C, the delta 3 from the minimum 21 (0 + 21).
        (Setpoint.LOW, 75.0, [("lowPriceDelta", 3.0)]),
        # 65 °F is 18.33 °C: 18.5 °C, the delta 2.5 from the minimum 16 (21 - 5).
        (Setpoint.HIGH, 65.0, [("highPriceDelta", 2.5)]),
    ],
)
async def test_a_fahrenheit_value_takes_the_nearest_step_in_celsius(
    hass, setpoint, fahrenheit, expected
):
    hass.config.units = US_CUSTOMARY_SYSTEM
    gateway, _, numbers = plant(hass)
    entity = numbers[setpoint]
    assert entity.unit_of_measurement == "°F"
    # The step of 0.5 °C, shown in °F.
    assert entity.step == 0.9
    await set_shown(entity, fahrenheit)
    assert puts(gateway) == expected


async def test_float_noise_of_a_value_is_never_sent(hass):
    gateway, _, numbers = plant(hass)
    await numbers[Setpoint.MID].async_set_native_value(21.999999999999996)
    assert puts(gateway) == MID_22
    # In °C a value between two steps stays refused.
    with pytest.raises(ServiceValidationError):
        await numbers[Setpoint.MID].async_set_native_value(22.2)


def _flip(gateway: ContractGateway, *, times: int | None = 1, fail_restore=None):
    """A gateway that stores a delta with the other sign (``times`` times;
    None: always); ``fail_restore``: how the write after it fails."""
    left = [times]
    original = gateway.apply

    def apply(method: str, path: str, value: object) -> None:
        flip = path.endswith("Delta") and (left[0] is None or left[0] > 0)
        if flip:
            if left[0] is not None:
                left[0] -= 1
            if fail_restore is not None:
                gateway.fail_next_write(fail_restore)
            original(method, path, -value)  # type: ignore[operator]
            return
        original(method, path, value)

    gateway.apply = apply


async def test_a_delta_stored_with_the_other_sign_is_written_back(hass):
    gateway, _coordinator, numbers = plant(hass, mid=21.0, low=1.0, high=1.0)
    _flip(gateway)
    with pytest.raises(HomeAssistantError) as caught:
        await numbers[Setpoint.LOW].async_set_native_value(23.0)
    assert caught.value.translation_key == MISMATCH_KEY
    # The change, then the value read before, each once.
    assert puts(gateway) == [("lowPriceDelta", 2.0), ("lowPriceDelta", 1.0)]
    assert gateway.state[LOW_DELTA_PATH].value == 1.0
    assert shown(numbers) == (21.0, 22.0, 20.0)


async def test_a_mid_change_with_the_other_sign_restores_all_three(hass):
    gateway, _, numbers = plant(hass)
    _flip(gateway)
    with pytest.raises(HomeAssistantError) as caught:
        await numbers[Setpoint.MID].async_set_native_value(22.0)
    assert caught.value.translation_key == MISMATCH_KEY
    # Stopped after the unconfirmed delta; mid and that delta written back.
    assert puts(gateway) == [
        ("midPriceSetpoint", 22.0),
        ("lowPriceDelta", 1.0),
        ("midPriceSetpoint", 21.0),
        ("lowPriceDelta", 2.0),
    ]
    assert shown(numbers) == (21.0, 23.0, 19.0)


@pytest.mark.parametrize("failure", [None, 403, TIMEOUT])
async def test_a_restore_that_is_not_confirmed_says_so_and_stops(hass, failure):
    gateway, _, numbers = plant(hass, mid=21.0, low=1.0, high=1.0)
    if failure is None:
        # The gateway keeps storing the other sign, also when written back.
        _flip(gateway, times=None)
    else:
        _flip(gateway, fail_restore=failure)
    with pytest.raises(HomeAssistantError) as caught:
        await numbers[Setpoint.LOW].async_set_native_value(23.0)
    assert caught.value.translation_key == RESTORE_KEY
    assert puts(gateway) == [("lowPriceDelta", 2.0), ("lowPriceDelta", 1.0)]


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        (
            MID_PATH,
            [("midPriceSetpoint", 22.0), ("midPriceSetpoint", 21.0)],
        ),
        (
            LOW_DELTA_PATH,
            [
                ("midPriceSetpoint", 22.0),
                ("lowPriceDelta", 1.0),
                ("midPriceSetpoint", 21.0),
                ("lowPriceDelta", 2.0),
            ],
        ),
    ],
)
async def test_a_timeout_in_the_series_ends_it_and_restores(hass, path, expected):
    """No answer in time, but the gateway took it: never sent again, the
    rest of the series is not sent, the values from before come back."""
    gateway, _, numbers = plant(hass)
    gateway.fail_next_write(TIMEOUT, applied=True, path=path)
    with pytest.raises(HomeAssistantError) as caught:
        await numbers[Setpoint.MID].async_set_native_value(22.0)
    assert caught.value.translation_key == MISMATCH_KEY
    assert puts(gateway) == expected
    assert shown(numbers) == (21.0, 23.0, 19.0)


@pytest.mark.parametrize(
    ("setpoint", "value", "path", "expected", "shown_after"),
    [
        (
            Setpoint.LOW,
            23.0,
            LOW_DELTA_PATH,
            [("lowPriceDelta", 2.0)],
            (21.0, 23.0, 20.0),
        ),
        (
            Setpoint.MID,
            22.0,
            HIGH_DELTA_PATH,
            [
                ("midPriceSetpoint", 22.0),
                ("lowPriceDelta", 1.0),
                ("highPriceDelta", 3.0),
            ],
            (22.0, 23.0, 19.0),
        ),
    ],
)
async def test_a_timeout_on_the_last_request_confirmed_by_the_reading_is_kept(
    hass, setpoint, value, path, expected, shown_after
):
    """No answer in time to the last request, but all three values read back
    as asked: the change stands, nothing is restored."""
    if setpoint is Setpoint.LOW:
        gateway, _, numbers = plant(hass, mid=21.0, low=1.0, high=1.0)
    else:
        gateway, _, numbers = plant(hass)
    gateway.fail_next_write(TIMEOUT, applied=True, path=path)
    await numbers[setpoint].async_set_native_value(value)
    assert puts(gateway) == expected
    assert shown(numbers) == shown_after


async def test_a_timeout_on_the_last_request_not_taken_restores(hass):
    """No answer in time to the last request and the gateway did not take
    it: the values from before come back."""
    gateway, _, numbers = plant(hass)
    gateway.fail_next_write(TIMEOUT, applied=False, path=HIGH_DELTA_PATH)
    with pytest.raises(HomeAssistantError):
        await numbers[Setpoint.MID].async_set_native_value(22.0)
    assert shown(numbers) == (21.0, 23.0, 19.0)


async def test_a_timeout_the_gateway_did_not_take_changes_nothing(hass):
    gateway, _, numbers = plant(hass)
    gateway.fail_next_write(TIMEOUT, applied=False, path=MID_PATH)
    with pytest.raises(HomeAssistantError) as caught:
        await numbers[Setpoint.MID].async_set_native_value(22.0)
    assert caught.value.translation_key == "write_not_confirmed"
    assert puts(gateway) == [("midPriceSetpoint", 22.0)]
    assert gateway.state[MID_PATH].value == 21.0


@pytest.mark.parametrize("status", [400, 403, 409])
async def test_a_refused_first_request_ends_the_change(hass, status):
    gateway, _, numbers = plant(hass)
    gateway.fail_next_write(status)
    with pytest.raises(HomeAssistantError):
        await numbers[Setpoint.MID].async_set_native_value(22.0)
    assert puts(gateway) == [("midPriceSetpoint", 22.0)]
    assert shown(numbers) == (21.0, 23.0, 19.0)


async def test_a_refused_second_request_restores_the_first(hass):
    gateway, _, numbers = plant(hass)
    gateway.fail_next_write(403, path=LOW_DELTA_PATH)
    with pytest.raises(HomeAssistantError) as caught:
        await numbers[Setpoint.MID].async_set_native_value(22.0)
    assert caught.value.translation_key == MISMATCH_KEY
    assert puts(gateway) == [
        ("midPriceSetpoint", 22.0),
        ("lowPriceDelta", 1.0),
        ("midPriceSetpoint", 21.0),
    ]
    assert shown(numbers) == (21.0, 23.0, 19.0)


def _fail_reading_the_three(gateway: ContractGateway, *, after_write: bool) -> None:
    """The read of all three values fails (before or after the first write)."""
    three = {MID_PATH, LOW_DELTA_PATH, HIGH_DELTA_PATH}
    bulk_reader = gateway.client.get_resources_bulk.side_effect
    single_reader = gateway.client.get_resource.side_effect
    failing = [False]

    async def bulk(*args, **kwargs):
        if set(args[1]) == three and bool(gateway.sent) is after_write:
            failing[0] = True
        if failing[0]:
            raise RequestTimeout("PointT request timed out")
        return await bulk_reader(*args, **kwargs)

    async def single(*args, **kwargs):
        # A failed bulk request is read path by path; those fail too.
        if failing[0] and args[1] in three:
            raise RequestTimeout("PointT request timed out")
        return await single_reader(*args, **kwargs)

    gateway.client.get_resources_bulk.side_effect = bulk
    gateway.client.get_resource.side_effect = single


async def test_a_failed_first_reading_sends_nothing(hass):
    gateway, _, numbers = plant(hass)
    _fail_reading_the_three(gateway, after_write=False)
    with pytest.raises(HomeAssistantError) as caught:
        await numbers[Setpoint.LOW].async_set_native_value(24.0)
    assert caught.value.translation_key == "write_failed"
    assert gateway.sent == []


async def test_a_failed_reading_after_the_writes_says_so_and_restores_nothing(hass):
    gateway, _, numbers = plant(hass)
    _fail_reading_the_three(gateway, after_write=True)
    with pytest.raises(HomeAssistantError) as caught:
        await numbers[Setpoint.MID].async_set_native_value(22.0)
    assert caught.value.translation_key == UNCHECKED_KEY
    # The series itself went through; nothing is written back unchecked.
    assert puts(gateway) == [
        ("midPriceSetpoint", 22.0),
        ("lowPriceDelta", 1.0),
        ("highPriceDelta", 3.0),
    ]


async def test_a_gateway_that_moves_another_setpoint_is_written_back(hass):
    """Each request is confirmed, but the gateway moved the mid-price
    setpoint on its own: the absolute low-price setpoint worked out from
    the three values read after it does not match, so the values from
    before come back."""
    gateway, _coordinator, numbers = plant(hass, mid=21.0, low=1.0, high=1.0)
    original = gateway.apply
    moved = [False]

    def apply(method: str, path: str, value: object) -> None:
        original(method, path, value)
        if path == LOW_DELTA_PATH and not moved[0]:
            moved[0] = True
            original(method, MID_PATH, 22.0)

    gateway.apply = apply
    with pytest.raises(HomeAssistantError) as caught:
        await numbers[Setpoint.LOW].async_set_native_value(23.0)
    assert caught.value.translation_key == MISMATCH_KEY
    assert puts(gateway) == [
        ("lowPriceDelta", 2.0),
        ("midPriceSetpoint", 21.0),
        ("lowPriceDelta", 1.0),
    ]
    assert shown(numbers) == (21.0, 22.0, 20.0)


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    ("language", "heating", "hot_water", "ids"),
    [
        (
            "en",
            "Tariff optimization heating",
            "Tariff optimization hot water",
            (
                "switch.heating_system_tariff_optimization_heating",
                "switch.heating_system_tariff_optimization_hot_water",
            ),
        ),
        (
            "de",
            "Tarifoptimierung Heizen",
            "Tarifoptimierung Warmwasser",
            (
                "switch.heating_anlage_tarifoptimierung_heizen",
                "switch.heating_anlage_tarifoptimierung_warmwasser",
            ),
        ),
    ],
)
async def test_the_two_optimisation_switches_have_their_own_names_and_ids(
    hass, freezer, language, heating, hot_water, ids
):
    """Heating and hot water each have an optimisation switch; both say which
    one they are, and neither gets an entity ID with a number appended."""
    from tests import test_x40_golden as golden

    hass.config.language = language
    freezer.move_to(golden.FROZEN)
    snapshot = await golden.build_snapshot(
        hass, golden.PLANTS["connectkey_variable_tariff"]
    )
    switches = {
        row["unique_id"].split(":", 1)[1]: row
        for row in snapshot["entities"]
        if row["platform"] == "switch"
    }
    rows = (
        switches["system:variableTariff:ch:optimization:control"],
        switches["system:variableTariff:dhw:optimization:control"],
    )
    assert [row["original_name"].split(" \N{EN DASH} ", 1)[1] for row in rows] == [
        heating,
        hot_water,
    ]
    # A new installation makes the entity ID from the name.
    assert tuple(row["entity_id"] for row in rows) == ids
    assert not [row for row in switches.values() if row["entity_id"].endswith("_2")]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_readings_of_heating_and_hot_water_have_their_own_names(
    hass, freezer
):
    """The optimisation and the status are reported for heating and for hot
    water; each reading says which one it is (no two readings of one name)."""
    from collections import Counter

    from tests import test_x40_golden as golden

    freezer.move_to(golden.FROZEN)
    snapshot = await golden.build_snapshot(
        hass, golden.PLANTS["connectkey_variable_tariff"]
    )
    readings = {
        row["unique_id"].split(":", 1)[1]: row
        for row in snapshot["entities"]
        if row["platform"] == "sensor" and ":variableTariff:" in row["unique_id"]
    }
    names = {key: row["original_name"] for key, row in readings.items()}
    dash = " \N{EN DASH} "
    assert names["system:variableTariff:ch:optimization"] == (
        f"System{dash}Tariff optimization heating (state)"
    )
    assert names["system:variableTariff:dhw:optimization"] == (
        f"System{dash}Tariff optimization hot water (state)"
    )
    assert (
        names["system:variableTariff:ch:status"] == f"System{dash}Tariff status heating"
    )
    assert names["system:variableTariff:dhw:status"] == (
        f"System{dash}Tariff status hot water"
    )
    assert [name for name, count in Counter(names.values()).items() if count > 1] == []
    # Only the names: the entity IDs of before stay.
    recorded = {
        row["unique_id"].split(":", 1)[1]: row["entity_id"]
        for row in json.loads(
            golden._path("connectkey_variable_tariff").read_text("utf-8")
        )["entities"]
    }
    for key, row in readings.items():
        if key in recorded:
            assert row["entity_id"] == recorded[key]
