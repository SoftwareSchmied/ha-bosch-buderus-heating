"""Hybrid plants: the control strategy and the energy prices as controls.

The shapes follow what the plants report (strategy with ``allowedValues``,
prices with limits, step and an empty unit). The entities, the policy
decisions, the dialog rows and the diagnostics are checked here; the write
transactions are in ``test_hybrid_writes.py``.
"""

import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from homeassistant.const import EntityCategory

from custom_components.bosch_buderus_heating import hybrid_controls as hybrid
from custom_components.bosch_buderus_heating.controls_flow import (
    control_group,
    controls,
)
from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
from custom_components.bosch_buderus_heating.device import device_info_for_resource
from custom_components.bosch_buderus_heating.diagnostics import _control_diagnostics
from custom_components.bosch_buderus_heating.number import (
    async_setup_entry as setup_numbers,
)
from custom_components.bosch_buderus_heating.number import (
    build_number_descriptions,
)
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.select import (
    async_setup_entry as setup_selects,
)
from custom_components.bosch_buderus_heating.select import (
    build_select_descriptions,
)
from custom_components.bosch_buderus_heating.writes import (
    GENERIC_CONTEXT,
    RRC_CONTEXT,
    ControlLocked,
    ControlUnused,
    assess_control,
    validate_control_value,
)
from tests.test_dynamic_controls import environment, snapshots  # noqa: F401
from tests.test_heating_controls import flow

STRATEGY = hybrid.STRATEGY_PATH
ELECTRICITY = hybrid.ELECTRICITY_PATH
GAS = hybrid.GAS_PATH
OIL = hybrid.OIL_PATH
PV = hybrid.FEED_IN_PATH
INTEGRATION = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"


def strategy(value="cost", options=("cost", "maxRenewableShare"), **meta):
    fields = {
        "resource_type": "stringValue",
        "writable": True,
        "allowed_values": options,
        "used": True,
        "available": True,
    }
    fields.update(meta)
    return Resource(
        path=STRATEGY,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(**fields),
    )


def price(path=ELECTRICITY, value=0.55, **meta):
    fields = {
        "resource_type": "floatValue",
        "writable": True,
        "unit": "",
        "minimum": 0.0,
        "maximum": 100.0,
        "step_size": 0.01,
        "used": True,
        "available": True,
    }
    fields.update(meta)
    return Resource(
        path=path, value=value, has_value=True, metadata=ResourceMetadata(**fields)
    )


def plant(**overrides):
    """A hybrid plant with every path (the strategy, the four prices)."""
    resources = {
        STRATEGY: strategy(),
        ELECTRICITY: price(ELECTRICITY, 0.55),
        GAS: price(GAS, 0.09),
        OIL: price(OIL, 0.10),
        PV: price(PV, 0.08),
    }
    for path, resource in overrides.items():
        if resource is None:
            resources.pop(path)
        else:
            resources[path] = resource
    return resources


def numbers(resources, context=GENERIC_CONTEXT):
    return {d.resource_path: d for d in build_number_descriptions(resources, context)}


def selects(resources, context=GENERIC_CONTEXT):
    return {d.resource_path: d for d in build_select_descriptions(resources, context)}


# --- 1: the entities of a plant ---------------------------------------------


def test_a_plant_with_every_path_gets_one_select_and_three_numbers():
    chosen = selects(plant())
    assert list(chosen) == [STRATEGY]
    select = chosen[STRATEGY]
    assert select.translation_key == "hybrid_control_strategy"
    assert select.options == ["cost", "max_renewable_share"]
    assert select.entity_category is EntityCategory.CONFIG
    # X67: the strategy is enabled by default, the prices not.
    assert select.entity_registry_enabled_default is True

    # P11.7: gas and oil both, as each is reported (K30/K40).
    chosen_numbers = numbers(plant())
    assert set(chosen_numbers) == {ELECTRICITY, GAS, OIL, PV}
    for number in chosen_numbers.values():
        assert number.entity_category is EntityCategory.CONFIG
        assert number.entity_registry_enabled_default is False
        assert number.device_class is None
    assert {n.translation_key for n in chosen_numbers.values()} == {
        "hybrid_electricity_price",
        "hybrid_gas_price",
        "hybrid_oil_price",
        "hybrid_feed_in_price",
    }


async def test_the_devices_are_the_ones_of_the_sensors(hass, environment):  # noqa: F811
    coordinator, _, entry = environment
    coordinator.data = snapshots(*plant().values())
    added = []
    await setup_selects(hass, entry, added.extend)
    await setup_numbers(hass, entry, added.extend)
    assert len(added) == 5
    by_path = {e.entity_description.resource_path: e for e in added}
    for path in (STRATEGY, ELECTRICITY, GAS, OIL, PV):
        assert by_path[path].device_info == device_info_for_resource(coordinator, path)
    # The strategy belongs with the heat source, the prices with the plant.
    assert by_path[STRATEGY].device_info == device_info_for_resource(
        coordinator, "/heatSources/hybrid/bivalentSetpoint"
    )
    assert by_path[ELECTRICITY].device_info == device_info_for_resource(
        coordinator, "/system/energyTariff/oil"
    )
    assert by_path[PV].unique_id.endswith(":system:energyTariff:pv:control")
    assert by_path[STRATEGY].unique_id.endswith(
        ":heatSources:hybrid:controlStrategy:control"
    )


def test_the_state_of_the_selection_is_the_translated_option():
    # The sensor and the select show the same keys for the same wire values.
    assert hybrid.STRATEGY_KEYS["maxRenewableShare"] == "max_renewable_share"
    resource = strategy("maxRenewableShare")
    descriptions = selects({STRATEGY: resource})
    assert descriptions[STRATEGY].options == ["cost", "max_renewable_share"]


# --- 2: gas and oil ---------------------------------------------------------


def heat_source_type(value):
    return Resource(
        path="/heatSources/type",
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )


BOTH = {ELECTRICITY, GAS, OIL, PV}
ONLY_OIL = {ELECTRICITY, OIL, PV}
ONLY_GAS = {ELECTRICITY, GAS, PV}


@pytest.mark.parametrize(
    ("context", "kind", "removed", "expected"),
    [
        # K30/K40 and other gateways: every reported price (P11.7).
        (GENERIC_CONTEXT, None, (), BOTH),
        (GENERIC_CONTEXT, "hybridOil", (), BOTH),
        (GENERIC_CONTEXT, "Hybrid_Gas", (), BOTH),
        (GENERIC_CONTEXT, None, (GAS,), ONLY_OIL),
        (GENERIC_CONTEXT, None, (OIL,), ONLY_GAS),
        (GENERIC_CONTEXT, None, (GAS, OIL), {ELECTRICITY, PV}),
        # A room controller: the heat source type decides.
        (RRC_CONTEXT, "Hybrid_Oil", (), ONLY_OIL),
        (RRC_CONTEXT, "hybridOil", (), ONLY_OIL),
        (RRC_CONTEXT, "Hybrid_Gas", (), ONLY_GAS),
        (RRC_CONTEXT, "HYBRIDGAS", (), ONLY_GAS),
        (RRC_CONTEXT, "Hybrid", (), BOTH),
        (RRC_CONTEXT, "unknown", (), BOTH),
        (RRC_CONTEXT, None, (), BOTH),
        (RRC_CONTEXT, 3, (), BOTH),
        # Only the other price reported: it stays (as before).
        (RRC_CONTEXT, "Hybrid_Gas", (GAS,), ONLY_OIL),
        (RRC_CONTEXT, "Hybrid_Oil", (OIL,), ONLY_GAS),
        (RRC_CONTEXT, "Hybrid_Oil", (GAS, OIL), {ELECTRICITY, PV}),
    ],
)
def test_the_fossil_price_follows_the_family_and_the_fuel(
    context, kind, removed, expected
):
    resources = plant(**dict.fromkeys(removed))
    if kind is not None:
        resources["/heatSources/type"] = heat_source_type(kind)
    assert set(numbers(resources, context)) == expected


async def test_a_known_fuel_refuses_the_other_price_at_once(
    hass,
    environment,  # noqa: F811
):
    """The check of an existing entity follows the same rule: a fuel seen
    later lets the other price refuse instead of writing."""
    from custom_components.bosch_buderus_heating.circuit_control_writes import (
        offered_on,
    )

    coordinator, _, _ = environment
    coordinator.data = snapshots(*plant().values())
    assert offered_on(coordinator, GAS) and offered_on(coordinator, OIL)
    coordinator.data = snapshots(*plant().values(), heat_source_type("Hybrid_Oil"))
    assert offered_on(coordinator, GAS) and offered_on(coordinator, OIL)
    from unittest.mock import patch

    with patch(
        "custom_components.bosch_buderus_heating.circuit_control_writes.context_of",
        return_value=RRC_CONTEXT,
    ):
        assert offered_on(coordinator, OIL)
        assert not offered_on(coordinator, GAS)
        assert offered_on(coordinator, ELECTRICITY)


# --- 3: plants without the paths --------------------------------------------


def test_a_plant_without_the_paths_gets_nothing():
    other = {
        "/heatSources/hybrid/reminderLapsed": price(
            "/heatSources/hybrid/reminderLapsed", 2.0
        ),
    }
    assert numbers(other) == {}
    assert selects(other) == {}
    assert numbers({}) == {} and selects({}) == {}


def test_the_night_price_and_the_support_status_stay_read_only():
    # R-03/R-04: the bivalence point and the reminder are settings now
    # (``test_hybrid_settings.py``).
    for path in (
        "/heatSources/hybrid/reminderDate",
        "/system/energyTariff/night/electricity/value",
        "/system/variableTariff/supportStatus",
    ):
        assessment = assess_control(replace(price(), path=path), GENERIC_CONTEXT)
        assert not assessment.eligible
        assert assessment.rejection_reason == "no_scalar_control_policy"


# --- 4: flags ---------------------------------------------------------------


def test_a_value_that_is_not_writable_gives_no_control():
    resources = plant(
        **{
            STRATEGY: strategy(writable=False),
            ELECTRICITY: price(ELECTRICITY, writable=False),
        }
    )
    assert STRATEGY not in selects(resources)
    assert ELECTRICITY not in numbers(resources)
    assert GAS in numbers(resources)


def test_an_unavailable_setting_gives_no_control():
    resources = plant(
        **{
            STRATEGY: strategy(available=False),
            ELECTRICITY: price(ELECTRICITY, available=False),
        }
    )
    assert selects(resources) == {}
    assert ELECTRICITY not in numbers(resources)


def test_an_unused_setting_keeps_the_control_and_refuses_the_write():
    unused = price(ELECTRICITY, used=False)
    assert ELECTRICITY in numbers({ELECTRICITY: unused})
    with pytest.raises(ControlUnused):
        validate_control_value(unused, 0.30, GENERIC_CONTEXT)
    unused_strategy = strategy(used=False)
    assert STRATEGY in selects({STRATEGY: unused_strategy})
    with pytest.raises(ControlUnused):
        validate_control_value(unused_strategy, "maxRenewableShare", GENERIC_CONTEXT)
    assert issubclass(ControlUnused, ControlLocked)


@pytest.mark.parametrize("flag", ["maybe", "yes", 2])
def test_malformed_flags_give_no_control(flag):
    from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource

    payload = {
        "id": ELECTRICITY,
        "type": "floatValue",
        "writeable": 1,
        "value": 0.55,
        "minValue": 0,
        "maxValue": 100,
        "stepSize": 0.01,
        "used": flag,
        "available": "true",
    }
    resource = parse_resource(payload)
    assert ELECTRICITY not in numbers({ELECTRICITY: resource})


# --- 5: the options of the strategy -----------------------------------------


@pytest.mark.parametrize(
    "options",
    [("cost",), ("somethingNew",), ("somethingNew", "alsoNew"), ("",)],
    ids=["one", "only_unknown", "two_unknown", "blank"],
)
def test_too_few_known_options_give_no_control(options):
    assert selects({STRATEGY: strategy(options=options)}) == {}


def strategy_without_list(value="cost", *, missing=True, **meta):
    """A strategy reported without ``allowedValues`` (or with an empty list)."""
    resource = strategy(value, options=(), **meta)
    return replace(
        resource,
        metadata=replace(resource.metadata, allowed_values_missing=missing),
    )


@pytest.mark.parametrize("missing", [True, False], ids=["no_list", "empty_list"])
@pytest.mark.parametrize(
    ("value", "issue"),
    [
        ("cost", None),
        ("maxRenewableShare", None),
        ("heatPumpOnly", "current_option_not_advertised"),
        ("vendorSpecial", "current_option_not_advertised"),
    ],
)
def test_basis_options_without_allowed_values(missing, value, issue):
    """P11.8: the two basic strategies like the app, whatever the current
    value is; a value that is neither shows as unknown."""
    resource = strategy_without_list(value, missing=missing)
    chosen = selects({STRATEGY: resource})
    assert chosen[STRATEGY].options == ["cost", "max_renewable_share"]
    assert chosen[STRATEGY].entity_registry_enabled_default is True
    assessment = assess_control(resource, GENERIC_CONTEXT)
    assert assessment.options == ("cost", "maxRenewableShare")
    assert assessment.current_value_issue == issue
    validate_control_value(resource, "maxRenewableShare", GENERIC_CONTEXT)
    for other in ("heatPumpOnly", "boilerOnly", "vendorSpecial"):
        with pytest.raises(Exception, match="not currently advertised"):
            validate_control_value(resource, other, GENERIC_CONTEXT)


def test_basis_options_need_a_writable_strategy():
    assert selects({STRATEGY: strategy_without_list(writable=False)}) == {}
    assert selects({STRATEGY: strategy_without_list(resource_type="floatValue")}) == {}


def test_a_reported_list_keeps_its_options():
    resource = strategy("cost", options=("cost", "heatPumpOnly"))
    assert selects({STRATEGY: resource})[STRATEGY].options == [
        "cost",
        "heat_pump_preferred",
    ]


async def test_the_selection_without_a_list_shows_an_unknown_value(
    hass,
    environment,  # noqa: F811
):
    coordinator, _, entry = environment
    added = []
    coordinator.data = snapshots(strategy_without_list("heatPumpOnly"))
    await setup_selects(hass, entry, added.extend)
    (select,) = added
    assert select.options == ["cost", "max_renewable_share"]
    assert select.current_option is None
    coordinator.data = snapshots(strategy_without_list("cost"))
    assert select.current_option == "cost"


def test_known_and_unknown_options_offer_only_the_known_ones():
    resource = strategy(options=("cost", "heatPumpOnly", "vendorSpecial"))
    chosen = selects({STRATEGY: resource})
    assert chosen[STRATEGY].options == ["cost", "heat_pump_preferred"]
    assessment = assess_control(resource, GENERIC_CONTEXT)
    assert assessment.options == ("cost", "heatPumpOnly")
    with pytest.raises(Exception, match="not currently advertised"):
        validate_control_value(resource, "vendorSpecial", GENERIC_CONTEXT)


def test_all_six_values_are_offered_in_the_documented_order():
    resource = strategy(
        options=(
            "bivalentAlternativeMode",
            "boilerOnly",
            "environment",
            "heatPumpOnly",
            "maxRenewableShare",
            "cost",
        )
    )
    assert selects({STRATEGY: resource})[STRATEGY].options == [
        "cost",
        "max_renewable_share",
        "heat_pump_preferred",
        "environment",
        "boiler_only",
        "bivalent_alternative",
    ]


@pytest.mark.parametrize(
    ("options", "wire"),
    [
        (("cost", "bivalent_alternative"), "bivalent_alternative"),
        (("cost", "bivalentAlternativeMode"), "bivalentAlternativeMode"),
        (
            ("cost", "bivalent_alternative", "bivalentAlternativeMode"),
            "bivalentAlternativeMode",
        ),
    ],
)
def test_the_second_spelling_of_bivalent_alternative_is_the_same_option(options, wire):
    """S09: both spellings are one option; the advertised one is written."""
    from custom_components.bosch_buderus_heating.select import _option_map
    from custom_components.bosch_buderus_heating.sensor import _enum_state

    resource = strategy("bivalent_alternative", options=options)
    chosen = selects({STRATEGY: resource})
    assert chosen[STRATEGY].options == ["cost", "bivalent_alternative"]
    mapping = _option_map(
        resource, hybrid.TRANSLATION_KEY, hybrid.STRATEGY_POLICY, GENERIC_CONTEXT
    )
    assert mapping == {"cost": "cost", "bivalent_alternative": wire}
    assert _enum_state(hybrid.TRANSLATION_KEY, "bivalent_alternative") == (
        "bivalent_alternative"
    )


def test_a_current_value_outside_the_options_keeps_the_control_like_the_others():
    resource = strategy("vendorSpecial", options=("cost", "maxRenewableShare"))
    assert STRATEGY in selects({STRATEGY: resource})
    assert assess_control(resource, GENERIC_CONTEXT).current_value_issue == (
        "current_option_not_advertised"
    )


# --- 6: limits and step -----------------------------------------------------


@pytest.mark.parametrize(
    "meta",
    [
        {"minimum": 10.0, "maximum": 5.0},
        {"minimum": float("nan")},
        {"maximum": float("inf")},
        {"maximum": 1000.5},
        {"minimum": -0.5},
        {"step_size": 0},
        {"step_size": -0.01},
        {"step_size": 500.0},
    ],
    ids=[
        "inverted",
        "nan",
        "inf",
        "too_large",
        "negative_min",
        "zero_step",
        "negative_step",
        "step_wider_than_range",
    ],
)
def test_missing_or_implausible_limits_or_steps_give_no_control(meta):
    assert ELECTRICITY not in numbers({ELECTRICITY: price(**meta)})


@pytest.mark.parametrize(
    ("meta", "low", "high"),
    [
        ({"minimum": None}, 0.0, 100.0),
        ({"maximum": None}, 0.0, 1000.0),
        ({"minimum": None, "maximum": None}, 0.0, 1000.0),
        ({"minimum": 0.5, "maximum": None}, 0.5, 1000.0),
    ],
    ids=["no_min", "no_max", "no_limits", "min_only"],
)
def test_a_missing_limit_of_a_price_takes_the_documented_range(meta, low, high):
    """S-01: offered like the app; a missing limit is the end of 0 to 1000."""
    chosen = numbers({ELECTRICITY: price(**meta)})
    assert chosen[ELECTRICITY].native_min_value == low
    assert chosen[ELECTRICITY].native_max_value == high
    resource = price(**meta)
    assessment = assess_control(resource, GENERIC_CONTEXT)
    assert assessment.eligible
    assert (assessment.minimum, assessment.maximum) == (low, high)
    validate_control_value(resource, high, GENERIC_CONTEXT)
    with pytest.raises(WriteValidationError):
        validate_control_value(resource, high + 0.01, GENERIC_CONTEXT)


def test_the_limits_of_a_price_may_reach_the_documented_range():
    chosen = numbers({ELECTRICITY: price(minimum=0.0, maximum=1000.0)})
    assert chosen[ELECTRICITY].native_max_value == 1000.0


def test_a_missing_step_is_a_hundredth():
    chosen = numbers({ELECTRICITY: price(step_size=None)})
    assert chosen[ELECTRICITY].native_step == 0.01
    resource = price(step_size=None)
    validate_control_value(resource, 0.31, GENERIC_CONTEXT)
    with pytest.raises(Exception, match="step size"):
        validate_control_value(resource, 0.315, GENERIC_CONTEXT)


def test_an_advertised_step_is_the_grid():
    resource = price(step_size=0.05, minimum=0.0)
    assert numbers({ELECTRICITY: resource})[ELECTRICITY].native_step == 0.05
    validate_control_value(resource, 0.35, GENERIC_CONTEXT)
    with pytest.raises(Exception, match="step size"):
        validate_control_value(resource, 0.31, GENERIC_CONTEXT)


# --- 7: units ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("unit", "shown"),
    [
        ("", None),
        (None, None),
        ("   ", None),
        ("€/kWh", "€/kWh"),
        ("ct/kWh", "ct/kWh"),
        ("EUR/kWh", "EUR/kWh"),
        ("kr/kWh", "kr/kWh"),
        ("x" * 17, None),
        ("a\x00b", None),
        ("a\nb", None),
        ("<b>x</b>", None),
    ],
)
def test_the_unit_is_the_reported_one_or_none(unit, shown):
    assert hybrid.display_unit(unit) == shown
    description = numbers({ELECTRICITY: price(unit=unit)})[ELECTRICITY]
    assert description.native_unit_of_measurement == shown


async def test_the_entity_shows_the_reported_unit_and_follows_a_change(
    hass,
    environment,  # noqa: F811
):
    coordinator, _, entry = environment
    coordinator.data = snapshots(price(unit="€/kWh"))
    added = []
    await setup_numbers(hass, entry, added.extend)
    (number,) = added
    assert number.native_unit_of_measurement == "€/kWh"
    coordinator.async_set_updated_data(snapshots(price(unit="")))
    assert number.native_unit_of_measurement is None
    assert number.native_min_value == 0.0 and number.native_max_value == 100.0
    assert number.native_value == 0.55


# --- 8: the dialog ----------------------------------------------------------


def test_the_hybrid_paths_have_their_own_tab():
    for path in hybrid.CONTROL_PATHS:
        assert control_group(path) == "hybrid"
    assert control_group("/system/awayMode/enabled") == "system"
    assert control_group("/heatSources/hybrid/bivalentSetpoint") == "system"


async def test_the_dialog_offers_the_hybrid_group_only_with_controls(
    hass, enable_custom_integrations
):
    options, coordinator, _, _ = await flow(hass)
    assert not any(path in controls(coordinator) for path in hybrid.CONTROL_PATHS)

    for resource in plant().values():
        coordinator.resources[resource.path] = resource
        coordinator.data[resource.path] = ResourceSnapshot(
            resource, True, datetime.now(UTC)
        )
    current = controls(coordinator)
    assert {path for path in current if path in hybrid.CONTROL_PATHS} == {
        STRATEGY,
        ELECTRICITY,
        GAS,
        OIL,
        PV,
    }
    rows = await options._control_rows(current, current=current)
    hybrid_rows = {row["key"]: row for row in rows if row["group"] == "hybrid"}
    assert set(hybrid_rows) == {STRATEGY, ELECTRICITY, GAS, OIL, PV}
    # The group comes after the circuits and the rest of the system.
    groups = list(dict.fromkeys(row["group"] for row in rows))
    assert groups[-1] == "hybrid"
    row = hybrid_rows[STRATEGY]
    assert row["kind"] == "select" and row["advanced"] is False
    assert [item["value"] for item in row["options"]] == ["cost", "maxRenewableShare"]
    assert row["options"][0]["label"]["en"] == "Cost optimized"
    assert row["options"][1]["label"]["de"] == "Wärmepumpe optimiert"
    assert row["label"]["de"] == "Hybrid-Regelungsstrategie"
    price_row = hybrid_rows[ELECTRICITY]
    assert price_row["kind"] == "number" and price_row["advanced"] is False
    assert (price_row["minimum"], price_row["maximum"], price_row["step"]) == (
        0.0,
        100.0,
        0.01,
    )
    assert price_row["unit"] == ""
    assert hybrid_rows[PV]["label"]["en"] == "Feed-in tariff"
    assert hybrid_rows[PV]["label"]["cs"]
    # P11.7: the oil price beside the gas price (no room controller here).
    assert OIL in current

    # Without the gas price the oil price stays.
    del coordinator.data[GAS]
    assert OIL in controls(coordinator) and GAS not in controls(coordinator)


async def test_a_dialog_write_goes_through_the_one_transaction(hass):
    options, coordinator, _, _ = await flow(hass)
    for resource in plant().values():
        coordinator.resources[resource.path] = resource
        coordinator.data[resource.path] = ResourceSnapshot(
            resource, True, datetime.now(UTC)
        )
    coordinator._write_service.async_write_enum.reset_mock()
    options._control_displayed = None
    result = await options.async_step_operate()
    assert result["type"] == "form"
    result = await options.async_step_operate(
        {
            "controls": {
                "changes": {STRATEGY: "maxRenewableShare", ELECTRICITY: 0.31},
                "active": "hybrid",
            }
        }
    )
    assert not result.get("errors")
    assert coordinator._write_service.async_write_enum.await_count == 1
    assert coordinator._write_service.async_write_number.await_count == 1
    assert coordinator.data[STRATEGY].resource.value == "maxRenewableShare"
    assert coordinator.data[ELECTRICITY].resource.value == 0.31
    # A value off the grid is refused in the dialog, nothing is written.
    coordinator._write_service.async_write_number.reset_mock()
    result = await options.async_step_operate(
        {"controls": {"changes": {ELECTRICITY: 0.315}, "active": "hybrid"}}
    )
    assert result["errors"]
    coordinator._write_service.async_write_number.assert_not_awaited()


# --- 9: the translations ----------------------------------------------------


def test_every_language_translates_the_strategy_states_and_names():
    keys = set(hybrid.STRATEGY_KEYS.values())
    for path in sorted((INTEGRATION / "translations").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))["entity"]
        for platform in ("select", "sensor"):
            entry = data[platform]["hybrid_control_strategy"]
            assert entry["name"]
            assert set(entry["state"]) == keys
            assert all(entry["state"].values())
        for key in hybrid.PRICE_KEYS.values():
            assert data["number"][key]["name"]
        dialog = json.loads(
            (INTEGRATION / "i18n" / path.name).read_text(encoding="utf-8")
        )["dialogs"]["controls"]
        assert dialog["hybrid"]


def test_the_sensor_shows_the_translated_state_of_each_strategy():
    from custom_components.bosch_buderus_heating.sensor import (
        _enum_options,
        _enum_state,
        _enum_translation_key,
    )

    resource = strategy("maxRenewableShare")
    key = _enum_translation_key(resource, None)
    assert key == "hybrid_control_strategy"
    assert _enum_state(key, "maxRenewableShare") == "max_renewable_share"
    assert _enum_state(key, "heatPumpOnly") == "heat_pump_preferred"
    assert _enum_state(key, "cost") == "cost"
    options = _enum_options(resource, key)
    assert set(hybrid.STRATEGY_KEYS.values()) <= set(options)
    # An unknown value stays visible as it is.
    assert "vendorSpecial" in _enum_options(strategy("vendorSpecial"), key)


def test_the_feed_in_tariff_has_the_app_name_in_every_language():
    from custom_components.bosch_buderus_heating.i18n import LANGUAGES
    from custom_components.bosch_buderus_heating.resource_catalog import resource_name

    assert resource_name(PV, language="de") == "Einspeisevergütung"
    assert resource_name(PV, language="en") == "Feed-in tariff"
    assert resource_name(PV, language="cs") != "Feed-in tariff"
    for language in LANGUAGES:
        assert resource_name(PV, language=language)


# --- 10 (RRC): the same controls on a room controller (#122 shape) ----------


def test_a_room_controller_gets_the_same_controls():
    resources = plant()
    # Without a heat source type every reported price (P11.7).
    assert set(numbers(resources, RRC_CONTEXT)) == {ELECTRICITY, GAS, OIL, PV}
    resources["/heatSources/type"] = heat_source_type("Hybrid_Gas")
    assert set(numbers(resources, RRC_CONTEXT)) == {ELECTRICITY, GAS, PV}
    assert set(selects(resources, RRC_CONTEXT)) == {STRATEGY}
    assert assess_control(resources[STRATEGY], RRC_CONTEXT).eligible


# --- diagnostics ------------------------------------------------------------


def test_the_diagnostics_show_limits_step_unit_class_and_options_but_no_value():
    report = _control_diagnostics(price(ELECTRICITY, 0.5512, unit="€/kWh"))
    assert report["eligible"] is True
    assert report["enabled_by_default"] is False
    assert report["hybrid"] == {
        "unit_class": "text",
        "step_size": 0.01,
        "step_size_valid": True,
        "minimum": 0.0,
        "maximum": 100.0,
    }
    for unit, unit_class in (("", "empty"), (None, "none"), ("a\x00", "other")):
        shown = _control_diagnostics(price(unit=unit))["hybrid"]
        assert shown["unit_class"] == unit_class
    report = _control_diagnostics(
        strategy(
            "cost", options=("cost", "maxRenewableShare", "vendorSpecial", "bad value!")
        )
    )
    assert report["eligible"] is True
    assert report["hybrid"] == {
        "advertised_options": ["cost", "maxRenewableShare", "vendorSpecial"],
        "advertised_option_count": 4,
        "known_strategies": sorted(hybrid.STRATEGIES),
    }
    dump = json.dumps(
        [
            _control_diagnostics(price(ELECTRICITY, 0.5512)),
            _control_diagnostics(
                strategy("currentOnlyValue", options=("cost", "heatPumpOnly"))
            ),
        ]
    )
    assert "0.5512" not in dump and "currentOnlyValue" not in dump
    # Other paths get no hybrid block.
    assert "hybrid" not in _control_diagnostics(
        price("/system/energyTariff/night/electricity/value")
    )


def test_the_hybrid_blocks_use_the_current_diagnostics_schema():
    from custom_components.bosch_buderus_heating.diagnostics import (
        DIAGNOSTICS_SCHEMA_VERSION,
    )

    assert DIAGNOSTICS_SCHEMA_VERSION == 57


async def test_nothing_is_written_by_building_the_entities(
    hass,
    environment,  # noqa: F811
):
    coordinator, client, entry = environment
    client.put_resource_value = AsyncMock()
    coordinator.data = snapshots(*plant().values())
    added = []
    await setup_selects(hass, entry, added.extend)
    await setup_numbers(hass, entry, added.extend)
    client.put_resource_value.assert_not_awaited()
