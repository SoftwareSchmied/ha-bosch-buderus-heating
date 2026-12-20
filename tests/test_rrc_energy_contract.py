"""U1, P14.5, P14.7 and P14.9: the energy view of an RRC 2.0 room controller.

The settings below ``/energy`` and the night tariff below
``/system/energyTariff`` are read by the discovery on a room controller only,
never the energy history or its export. The fake cloud answers with
``ct200-shapes.json`` and synthetic energy leaves; writes and failures run
through real coordinator cycles. Expected, untested on a real controller.
"""

from __future__ import annotations

import base64
import json
from dataclasses import replace
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import (
    hybrid_controls,
    rrc_contracts,
    rrc_energy,
    rrc_energy_statistics,
)
from custom_components.bosch_buderus_heating import (
    rrc_contract_energy as energy,
)
from custom_components.bosch_buderus_heating import (
    rrc_energy_entities as entities,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.discovery import _optional_children
from custom_components.bosch_buderus_heating.discovery_inventory import _not_kept
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    PointTClient,
    Resource,
    ResourceReference,
    ServiceUnavailable,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.select import build_select_descriptions
from custom_components.bosch_buderus_heating.switch import build_switch_descriptions
from custom_components.bosch_buderus_heating.write_policies import ContractRejected
from custom_components.bosch_buderus_heating.writes import (
    GENERIC_CONTEXT,
    RRC_CONTEXT,
    assess_control,
    validate_control_value,
)
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches, load_tree
from tests.test_entry import _entry

PACKAGE = "custom_components.bosch_buderus_heating"
GW = "gateway-one"
RRC_GATEWAY = Gateway(GW, device_type="rrc2")
EUR = base64.b64encode(b"EUR").decode()
CHF = base64.b64encode(b"CHF").decode()
CZK = base64.b64encode("Kč".encode()).decode()
HISTORY_PATHS = (
    "/energy/history",
    "/energy/historyEntries",
    "/energy/historyHourly",
    "/energy/export",
    "/energy/exportStart",
)
# R-13: the two EcoDesign export values are read, nothing else of the export.
EXPORT_PATHS = (energy.EXPORT_STATUS, energy.EXPORT_COEFFICIENT)
MISSING_GOAL = "/energy/gas/annualGoal"

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def legacy_setup_path():
    with patch(f"{PACKAGE}.async_migrate_entry", AsyncMock(return_value=True)):
        yield


def wire(path: str, kind: str = "floatValue", **fields: Any) -> Resource:
    """A wire resource; a field given as None is left out."""
    raw = {
        "id": path,
        "type": kind,
        "writeable": 1,
        "recordable": 0,
        "used": "true",
        "available": "true",
        **fields,
    }
    return parse_resource(
        {key: value for key, value in raw.items() if value is not None}
    )


def reading(path: str, kind: str = "floatValue", **fields: Any) -> Resource:
    return wire(path, kind, writeable=0, **fields)


def container(path: str, *children: str) -> Resource:
    return parse_resource(
        {
            "id": path,
            "type": "refEnum",
            "references": [{"id": f"{path}/{child}"} for child in children],
        }
    )


def price(
    path: str = energy.ELECTRICITY_PRICE, value: float = 0.3, **fields: Any
) -> Resource:
    return wire(
        path,
        **{
            "unitOfMeasure": "EUR/kWh",
            "minValue": 0.0,
            "maxValue": 10.0,
            "stepSize": 0.01,
            "value": value,
            **fields,
        },
    )


def gas_unit(**fields: Any) -> Resource:
    return wire(
        energy.GAS_UNIT,
        "stringValue",
        **{"allowedValues": ["m3", "kWh", "L"], "value": "kWh", **fields},
    )


def currency(**fields: Any) -> Resource:
    return wire(
        energy.CURRENCY,
        "stringValue",
        **{"allowedValues": [EUR, CHF, CZK], "value": EUR, **fields},
    )


def night_time(path: str = energy.NIGHT_START, **fields: Any) -> Resource:
    return wire(
        path,
        **{
            "unitOfMeasure": "mins",
            "minValue": 0,
            "maxValue": 1439,
            "stepSize": 15,
            "value": 1320,
            **fields,
        },
    )


def night_enable(**fields: Any) -> Resource:
    return wire(
        energy.NIGHT_ENABLE,
        "stringValue",
        **{"allowedValues": ["on", "off"], "value": "off", **fields},
    )


def energy_leaves() -> dict[str, Resource]:
    leaves = (
        reading(
            energy.OFFSET, unitOfMeasure="%", minValue=-100, maxValue=100, value=90
        ),
        reading(energy.DAY_AVERAGE, unitOfMeasure="kWh", value=12.4),
        reading(energy.MONTH_AVERAGE, unitOfMeasure="kWh", value=9.6),
        price(),
        price(energy.GAS_PRICE, 0.12),
        gas_unit(),
        wire(
            energy.GAS_TYPE,
            "stringValue",
            allowedValues=["natural", "lpg"],
            value="natural",
        ),
        currency(),
        reading(energy.EXPORT_STATUS, "stringValue", value="ready"),
        reading(energy.EXPORT_COEFFICIENT, value=1.25),
        wire(
            "/energy/electricity/annualGoal",
            unitOfMeasure="kWh",
            minValue=0,
            maxValue=100000,
            stepSize=1,
            value=3500,
        ),
    )
    return {leaf.path: leaf for leaf in leaves}


def tree(*, tariff: bool = False, **changes: Resource | None) -> dict[str, Resource]:
    """The CT200 shapes with the energy view; ``/energy`` names the history
    and the export as well, ``/energy/gas/annualGoal`` is missing."""
    result = load_tree("rrc/ct200-shapes.json")
    result["/energy"] = container(
        "/energy",
        "offset",
        "electricity",
        "gas",
        "currency",
        *(path.removeprefix("/energy/") for path in (*HISTORY_PATHS, *EXPORT_PATHS)),
    )
    result["/energy/electricity"] = container(
        "/energy/electricity", "dayAverage", "monthAverage", "price", "annualGoal"
    )
    result["/energy/gas"] = container("/energy/gas", "price", "unit", "type")
    result.update(energy_leaves())
    if tariff:
        system = result["/system"]
        result["/system"] = replace(
            system, references=(*system.references, ResourceReference(energy.TARIFF))
        )
        # The container names the hybrid prices only, not the night tariff.
        result[energy.TARIFF] = container(energy.TARIFF, "electricity")
        result[hybrid_controls.ELECTRICITY_PATH] = price(
            hybrid_controls.ELECTRICITY_PATH
        )
        for leaf in (
            night_enable(),
            price(energy.NIGHT_PRICE, 0.2),
            night_time(),
            night_time(energy.NIGHT_END, value=360),
        ):
            result[leaf.path] = leaf
    for path, resource in changes.items():
        if resource is None:
            result.pop(path, None)
        else:
            result[path] = resource
    return result


def uid(path: str, role: str = "control") -> str:
    return f"{GW}:{path.strip('/').replace('/', ':')}:{role}"


CONTROLS = (
    ("select", uid(energy.GAS_UNIT)),
    ("select", uid(energy.GAS_TYPE)),
    ("select", uid(energy.CURRENCY)),
    ("number", uid(energy.ELECTRICITY_PRICE)),
    ("number", uid(energy.GAS_PRICE)),
    ("number", uid("/energy/electricity/annualGoal")),
)
NIGHT_CONTROLS = (
    ("switch", uid(energy.NIGHT_ENABLE)),
    ("number", uid(energy.NIGHT_PRICE)),
    ("time", uid(energy.NIGHT_START)),
    ("time", uid(energy.NIGHT_END)),
)
SENSORS = (
    uid(energy.DAY_AVERAGE, "sensor"),
    uid(energy.MONTH_AVERAGE, "sensor"),
    uid(energy.OFFSET, "sensor"),
    uid(energy.CURRENCY, "sensor"),
    uid(energy.EXPORT_STATUS, "sensor"),
    uid(energy.EXPORT_COEFFICIENT, "sensor"),
)


async def _setup(
    hass: HomeAssistant,
    cloud: RrcCloud,
    clock: Clock,
    gateway: Gateway = RRC_GATEWAY,
    enable: tuple[tuple[str, str], ...] = (),
):
    entry = _entry(hass)
    registry = er.async_get(hass)
    for domain, unique_id in enable:
        # Disabled by default, enabled for the test.
        registry.async_get_or_create(domain, DOMAIN, unique_id, config_entry=entry)
    stack = cloud_patches(cloud, clock, gateway)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.coordinators[0]
    sleeps: list[float] = []

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    coordinator._write_service._sleep = sleep
    return entry, coordinator, sleeps, stack


async def _teardown(hass: HomeAssistant, entry, stack) -> None:
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    stack.close()


async def _cycle(hass: HomeAssistant, coordinator, clock: Clock, seconds=1800):
    clock.now += seconds
    await coordinator.async_refresh()
    await hass.async_block_till_done()


async def _call(hass, domain: str, service: str, entity_id: str, **data) -> None:
    await hass.services.async_call(
        domain, service, {"entity_id": entity_id, **data}, blocking=True
    )


def _entity_id(hass: HomeAssistant, domain: str, unique_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(domain, DOMAIN, unique_id)


def _entries(hass: HomeAssistant, entry) -> list[er.RegistryEntry]:
    return er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)


# ----------------------------------------------------------------- contract


def test_the_contract_declares_the_energy_view() -> None:
    registry = rrc_contracts.registry()
    assert "energy" in [contract.name for contract in registry.contracts]
    assert "/energy" in rrc_contracts.extra_roots()
    assert rrc_contracts.optional_children("/energy") == tuple(
        f"/energy/{child}" for child in energy.ENERGY_CHILDREN
    )
    assert rrc_contracts.optional_children(energy.TARIFF) == (
        energy.NIGHT_ENABLE,
        energy.NIGHT_PRICE,
        energy.NIGHT_START,
        energy.NIGHT_END,
    )
    paths = (
        *(f"/energy/{child}" for child in energy.ENERGY_CHILDREN),
        *rrc_contracts.optional_children(energy.TARIFF),
    )
    registry.check_paths((*paths, "/energy", energy.TARIFF, *HISTORY_PATHS))
    for path in paths:
        assert rrc_contracts.poll_group(path) is PollGroup.SLOW, path
        assert rrc_contracts.is_mirror(path), path
        assert rrc_contracts.default_enabled(path) is False, path
        assert rrc_contracts.name(path, "en"), path
    # The history and the hybrid prices are not this contract's.
    for path in (*HISTORY_PATHS, *hybrid_controls.PRICE_PATHS, "/energy"):
        assert rrc_contracts.poll_group(path) is None, path
        assert not rrc_contracts.is_mirror(path), path


@pytest.mark.parametrize(
    ("path", "unread"),
    [
        *((path, True) for path in HISTORY_PATHS),
        ("/energy/history?entry=0", True),
        ("/energy/historyHourly?next=2", True),
        ("/energy/history/1", True),
        ("/energy/exportStatus?entry=0", True),
        ("/energy/exportStatus/1", True),
        *((path, False) for path in EXPORT_PATHS),
        ("/energy", False),
        ("/energy/offset", False),
        ("/energy/gas/unit", False),
        ("/energy/electricity/dayAverage", False),
        ("/events/history", False),
        ("/system/energyTariff/night/electricity/enable", False),
    ],
)
def test_the_discovery_never_reads_the_history(path: str, unread: bool) -> None:
    assert energy.is_unread_energy_entry(path) is unread


def test_no_conflict_with_the_hybrid_prices() -> None:
    """The hybrid prices keep their own policy; the night tariff gets this
    contract's; the old night path stays read-only (P11)."""
    for path in hybrid_controls.PRICE_PATHS:
        assessment = assess_control(price(path), RRC_CONTEXT)
        assert assessment.policy is hybrid_controls.PRICE_POLICY, path
        assert rrc_contracts.contract_for(path) is None
    assert assess_control(price(energy.NIGHT_PRICE), RRC_CONTEXT).policy is (
        energy.NIGHT_PRICE_POLICY
    )
    for context in (GENERIC_CONTEXT, RRC_CONTEXT):
        old = assess_control(
            price("/system/energyTariff/night/electricity/value"), context
        )
        assert old.rejection_reason == "no_scalar_control_policy"
    # S11: nothing of the energy view on another gateway.
    for resource in (*energy_leaves().values(), night_enable(), night_time()):
        assert assess_control(resource, GENERIC_CONTEXT).policy is None, resource.path


def test_the_gas_unit_and_type_are_disabled_configuration_selects() -> None:
    selects = {
        item.resource_path: item
        for item in build_select_descriptions(energy_leaves(), RRC_CONTEXT)
    }
    unit = selects[energy.GAS_UNIT]
    assert unit.options == ["m3", "kwh", "l"]
    assert unit.translation_key == "rrc_energy_gas_unit"
    assert unit.entity_registry_enabled_default is False
    assert unit.entity_category is EntityCategory.CONFIG
    assert selects[energy.GAS_TYPE].options == ["natural", "lpg"]
    # The currency is a select of its own (decoded), never a generic one.
    assert energy.CURRENCY not in selects
    assert set(selects) == {energy.GAS_UNIT, energy.GAS_TYPE}


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"writeable": 0}, "not_writable"),
        ({"allowedValues": ["m3", "kWh", "cubicFeet"]}, "unsupported_options"),
        ({"allowedValues": ["kWh"]}, "too_few_options"),
        ({"allowedValues": []}, "missing_options"),
        ({"available": "false"}, "rrc_unavailable"),
    ],
)
def test_no_gas_unit_control_without_a_known_list(
    fields: dict[str, Any], reason: str
) -> None:
    resource = gas_unit(**fields)
    assert assess_control(resource, RRC_CONTEXT).rejection_reason == reason
    assert not build_select_descriptions({resource.path: resource}, RRC_CONTEXT)


def test_a_gas_unit_without_a_list_is_no_control() -> None:
    resource = parse_resource(
        {
            "id": energy.GAS_UNIT,
            "type": "stringValue",
            "writeable": 1,
            "value": "kWh",
        }
    )
    assert assess_control(resource, RRC_CONTEXT).rejection_reason == "missing_options"


def test_the_currency_is_base64_both_ways() -> None:
    assert energy.decode_currency(EUR) == "EUR"
    assert energy.decode_currency(CZK) == "Kč"
    assert energy.encode_currency("Kč") == CZK
    for text in ("EUR", "CHF", "Kč", "€", "zł"):
        assert energy.decode_currency(energy.encode_currency(text)) == text
    control = base64.b64encode(b"EU\x07R").decode()
    long_text = base64.b64encode(b"X" * 40).decode()
    not_utf8 = base64.b64encode(b"\xff\xfe").decode()
    for value in ("EUR", "", "  ", None, 3, control, long_text, not_utf8, "RVVS="):
        assert energy.decode_currency(value) is None, value


def test_only_listed_currencies_that_decode_losslessly_are_offered() -> None:
    padded = " " + EUR
    options = energy.currency_options([EUR, CHF, "EUR", padded, EUR, 5, CZK])
    assert options == {"EUR": EUR, "CHF": CHF, "Kč": CZK}
    assert energy.currency_options([]) == {}
    # Written as listed: a value that would not encode back is left out.
    assert energy.currency_options([padded, EUR + "\n"]) == {}


@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (("on", "off"), ("on", "off")),
        (("off", "on"), ("on", "off")),
        (("true", "false"), ("true", "false")),
        (("On", "Off"), ("On", "Off")),
        (("TRUE", "false"), ("TRUE", "false")),
        (("on", "false"), None),
        (("on", "off", "auto"), None),
        (("on",), None),
        (("on", "on"), None),
        ((), None),
        ((1, 0), None),
    ],
)
def test_the_night_tariff_switch_needs_exactly_two_values(
    values: tuple[object, ...], expected: tuple[str, str] | None
) -> None:
    assert energy.night_switch_values(values) == expected


def test_the_night_tariff_is_no_generic_switch_or_select() -> None:
    resources = {energy.NIGHT_ENABLE: night_enable()}
    assert assess_control(night_enable(), RRC_CONTEXT).eligible
    assert not build_select_descriptions(resources, RRC_CONTEXT)
    assert not build_switch_descriptions(resources, RRC_CONTEXT)
    assert entities.build_night_switch(resources, RRC_CONTEXT)
    three = night_enable(allowedValues=["on", "off", "auto"])
    assert not entities.build_night_switch({three.path: three}, RRC_CONTEXT)
    missing = parse_resource(
        {"id": energy.NIGHT_ENABLE, "type": "stringValue", "writeable": 1}
    )
    assert not entities.build_night_switch({missing.path: missing}, RRC_CONTEXT)


@pytest.mark.parametrize(
    ("resource", "reason"),
    [
        (price(writeable=0), "not_writable"),
        (price(minValue=None), "missing_bounds"),
        (price(maxValue=5000.0), "implausible_bounds"),
        (price(minValue=-1.0), "implausible_bounds"),
        (price(energy.NIGHT_PRICE, maxValue=1001.0), "implausible_bounds"),
        (price(available="false"), "rrc_unavailable"),
    ],
)
def test_no_price_number_without_write_access_or_sane_limits(
    resource: Resource, reason: str
) -> None:
    assert assess_control(resource, RRC_CONTEXT).rejection_reason == reason


def test_a_price_is_written_on_its_grid_within_its_limits() -> None:
    resource = price()
    assessment = assess_control(resource, RRC_CONTEXT)
    assert assessment.policy is energy.PRICE_POLICY
    assert assessment.enabled_by_default is False
    assert assessment.ui_step == 0.01
    validate_control_value(resource, 0.35, RRC_CONTEXT)
    for value in (0.355, 10.5, -0.01):
        with pytest.raises(WriteValidationError):
            validate_control_value(resource, value, RRC_CONTEXT)
    goal = energy_leaves()["/energy/electricity/annualGoal"]
    assert assess_control(goal, RRC_CONTEXT).policy is energy.ANNUAL_GOAL_POLICY
    validate_control_value(goal, 4200.0, RRC_CONTEXT)
    with pytest.raises(WriteValidationError, match="step size"):
        validate_control_value(goal, 4200.5, RRC_CONTEXT)


@pytest.mark.parametrize(
    ("fields", "eligible"),
    [
        ({}, True),
        ({"unitOfMeasure": None}, True),
        ({"unitOfMeasure": "min"}, True),
        ({"type": "integerValue"}, True),
        ({"unitOfMeasure": "h", "maxValue": 23}, False),
        ({"maxValue": 2880}, False),
        ({"type": "stringValue", "value": "22:00"}, False),
        ({"writeable": 0}, False),
    ],
)
def test_the_night_times_need_whole_minutes(
    fields: dict[str, Any], eligible: bool
) -> None:
    kind = fields.pop("type", "floatValue")
    raw: dict[str, Any] = {
        "unitOfMeasure": "mins",
        "minValue": 0,
        "maxValue": 1439,
        "stepSize": 15,
        "value": 1320,
        **fields,
    }
    resource = wire(energy.NIGHT_START, kind, **raw)
    built = entities.build_night_times({resource.path: resource}, RRC_CONTEXT)
    assert bool(built) is eligible


def test_a_night_time_outside_the_day_is_refused() -> None:
    resource = night_time(stepSize=None, maxValue=1440)
    assert assess_control(resource, RRC_CONTEXT).eligible
    validate_control_value(resource, 1439, RRC_CONTEXT)
    with pytest.raises(ContractRejected) as refused:
        validate_control_value(resource, 1440, RRC_CONTEXT)
    assert refused.value.reason == "rrc_time_of_day_invalid"


@pytest.mark.parametrize(
    ("resource", "value", "unit"),
    [
        (reading(energy.DAY_AVERAGE, unitOfMeasure="kWh", value=12.4), 12.4, "kWh"),
        (reading(energy.DAY_AVERAGE, value=7), 7.0, "kWh"),
        (reading(energy.DAY_AVERAGE, unitOfMeasure="kwh", value=7), 7.0, "kWh"),
        (reading(energy.MONTH_AVERAGE, unitOfMeasure="Wh", value=900), 900.0, "Wh"),
        (reading(energy.DAY_AVERAGE, unitOfMeasure="C", value=7), None, None),
        (reading(energy.DAY_AVERAGE, value="7"), None, None),
        (reading(energy.DAY_AVERAGE, value=7, available="false"), None, None),
        (reading(energy.DAY_AVERAGE, value=7, used="false"), None, None),
        (reading(energy.DAY_AVERAGE, value=7, used="maybe"), None, None),
    ],
)
def test_the_electricity_sensors(
    resource: Resource, value: float | None, unit: str | None
) -> None:
    built = entities.build_sensors({resource.path: resource}, RRC_CONTEXT)
    if value is None:
        assert built == ()
        return
    (description,) = built
    assert description.key == uid(resource.path, "sensor").removeprefix(f"{GW}:")
    assert description.device_class == "energy"
    assert description.state_class is None
    assert description.entity_registry_enabled_default is False
    assert entities.sensor_value(description, resource) == value
    assert entities.energy_unit(resource) == unit


def test_the_offset_and_currency_sensors() -> None:
    resources = {
        **energy_leaves(),
        energy.DAY_AVERAGE: reading(energy.DAY_AVERAGE, value=None),
    }
    built = {
        item.resource_path: item
        for item in entities.build_sensors(resources, RRC_CONTEXT)
    }
    assert set(built) == {
        energy.MONTH_AVERAGE,
        energy.OFFSET,
        energy.CURRENCY,
        *EXPORT_PATHS,
    }
    offset = built[energy.OFFSET]
    assert offset.translation_key == "rrc_energy_correction_factor"
    assert offset.native_unit_of_measurement == "%"
    assert offset.state_class == "measurement"
    assert offset.entity_category is EntityCategory.DIAGNOSTIC
    assert offset.entity_registry_enabled_default is False
    assert entities.sensor_value(offset, resources[energy.OFFSET]) == 90.0
    # No factor set (0) is applied as 100 %, and shown so.
    unset = reading(energy.OFFSET, value=0)
    assert entities.sensor_value(offset, unset) == 100.0
    assert rrc_energy.applied_offset(0) == (100.0, False)
    assert entities.sensor_value(built[energy.CURRENCY], currency()) == "EUR"
    assert entities.sensor_value(built[energy.CURRENCY], currency(value="x")) is None


@pytest.mark.parametrize(
    ("resource", "expected"),
    [
        (reading(energy.EXPORT_STATUS, "stringValue", value="ready"), "ready"),
        (reading(energy.EXPORT_STATUS, "stringValue", value=" done "), "done"),
        (reading(energy.EXPORT_STATUS, "stringValue", value="x" * 40), "x" * 32),
        (reading(energy.EXPORT_STATUS, "stringValue", value=""), None),
        (reading(energy.EXPORT_STATUS, "stringValue", value="a\x07b"), None),
        (reading(energy.EXPORT_STATUS, value=3), None),
        (
            reading(energy.EXPORT_STATUS, "stringValue", value="ok", used="false"),
            None,
        ),
        (reading(energy.EXPORT_COEFFICIENT, value=1.25), 1.25),
        (reading(energy.EXPORT_COEFFICIENT, value=0), 0.0),
        (reading(energy.EXPORT_COEFFICIENT, "stringValue", value="1.2"), None),
        (reading(energy.EXPORT_COEFFICIENT, value=None), None),
        (reading(energy.EXPORT_COEFFICIENT, value=2, available="false"), None),
    ],
)
def test_the_export_values_as_reported(resource: Resource, expected: object) -> None:
    """R-13: the export status as a short text, the coefficient as a plain
    number without a guessed unit; anything else is no value."""
    built = entities.build_sensors({resource.path: resource}, RRC_CONTEXT)
    if expected is None:
        assert built == ()
        return
    (description,) = built
    assert entities.sensor_value(description, resource) == expected
    assert description.native_unit_of_measurement is None
    assert description.device_class is None
    assert description.state_class is None
    assert description.entity_category is EntityCategory.DIAGNOSTIC
    assert description.entity_registry_enabled_default is False
    # Read only: never a control of any kind.
    assessment = assess_control(resource, RRC_CONTEXT)
    assert not assessment.eligible or assessment.policy is None


def test_the_diagnostics_name_no_value() -> None:
    resources = {**energy_leaves(), energy.NIGHT_ENABLE: night_enable()}
    report = rrc_contracts.diagnostics(resources)["energy"]
    settings = report["energy_settings"]
    assert "offset" in settings["read"] and "night_enable" in settings["read"]
    assert "gas_annualGoal" not in settings["read"]
    assert "electricity_price" in settings["writable"]
    assert "offset" not in settings["writable"]
    assert settings["currency_option_count"] == 3
    assert report["confirmation"] == "unconfirmed"
    dump = json.dumps(report)
    for value in ("EUR", EUR, "0.3", "12.4", "kWh", "natural"):
        assert value not in dump, value


# --------------------------------------------------------------- real setup


async def test_the_discovery_reads_the_settings_never_the_history(
    hass: HomeAssistant,
) -> None:
    cloud, clock = RrcCloud(tree(tariff=True)), Clock()
    entry, coordinator, _sleeps, stack = await _setup(hass, cloud, clock)
    try:
        requested = cloud.all_requested()
        expected = {
            *(f"/energy/{child}" for child in energy.ENERGY_CHILDREN),
            *rrc_contracts.optional_children(energy.TARIFF),
        }
        assert expected <= requested
        assert not set(HISTORY_PATHS) & requested
        assert not {path for path in requested if "/energy/history" in path}
        report = coordinator.discovery_diagnostics
        for path in HISTORY_PATHS:
            assert report.paths[path].read_policy == "rrc_energy_history", path
        # P14.7, P14.8: the settings the import uses are resources now.
        resources = coordinator.resources
        for path in (
            energy.OFFSET,
            energy.ELECTRICITY_PRICE,
            energy.GAS_PRICE,
            energy.GAS_TYPE,
            energy.CURRENCY,
            energy.NIGHT_PRICE,
            hybrid_controls.ELECTRICITY_PATH,
        ):
            assert path in resources, path
        assert rrc_energy_statistics.energy_offset(resources) == (90, -100.0, 100.0)
        # Read after every other path: never in place of another read.
        first = min(
            index
            for index, paths in enumerate(cloud.requests)
            if any(path.startswith("/energy") for path in paths)
        )
        assert first > max(
            index
            for index, paths in enumerate(cloud.requests)
            if any(path.startswith(("/zones/", "/programs/")) for path in paths)
        )
        # A leaf the controller does not have costs one probe per discovery.
        assert cloud.requested(MISSING_GOAL) == 1
        for _ in range(6):
            await _cycle(hass, coordinator, clock, 600)
        assert cloud.requested(MISSING_GOAL) == 1
        assert not set(HISTORY_PATHS) & cloud.all_requested()
        # Polled with the slow group, not every minute.
        assert 1 < cloud.requested(energy.OFFSET) <= 4
    finally:
        await _teardown(hass, entry, stack)


async def test_the_settings_are_probed_without_the_root(hass: HomeAssistant) -> None:
    """A controller whose /energy does not answer: its fixed leaves are read
    all the same, each once."""
    cloud, clock = RrcCloud(tree(**{"/energy": None})), Clock()
    entry, coordinator, _sleeps, stack = await _setup(hass, cloud, clock)
    try:
        for child in energy.ENERGY_CHILDREN:
            assert cloud.requested(f"/energy/{child}") == 1, child
        assert energy.OFFSET in coordinator.resources
        assert not set(HISTORY_PATHS) & cloud.all_requested()
    finally:
        await _teardown(hass, entry, stack)


async def test_other_gateways_read_nothing_of_the_energy_view(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(
        load_tree("captures/k40-cloud-2026-11-05.json"),
        forbidden=set(),
        missing_as_500=False,
    )
    entry, _coordinator, _sleeps, stack = await _setup(
        hass, cloud, Clock(), Gateway(GW, device_type="k40")
    )
    try:
        seen = cloud.all_requested()
        assert not {path for path in seen if path.startswith("/energy")}
        assert not {path for path in seen if "/night/" in path}
    finally:
        await _teardown(hass, entry, stack)


async def test_the_entities_are_created_disabled(hass: HomeAssistant) -> None:
    cloud, clock = RrcCloud(tree(tariff=True)), Clock()
    entry, _coordinator, _sleeps, stack = await _setup(hass, cloud, clock)
    try:
        registry = er.async_get(hass)
        for domain, unique_id in (*CONTROLS, *NIGHT_CONTROLS):
            entity_id = _entity_id(hass, domain, unique_id)
            assert entity_id is not None, unique_id
            item = registry.async_get(entity_id)
            assert item.disabled_by is not None, unique_id
            assert item.entity_category is EntityCategory.CONFIG, unique_id
        for unique_id in SENSORS:
            entity_id = _entity_id(hass, "sensor", unique_id)
            assert entity_id is not None, unique_id
            assert registry.async_get(entity_id).disabled_by is not None
        day = registry.async_get(
            _entity_id(hass, "sensor", uid(energy.DAY_AVERAGE, "sensor"))
        )
        assert day.translation_key == "rrc_energy_electricity_last_24h"
        assert day.original_device_class == "energy"
        assert day.entity_category is None
        # X96: one decimal for both rolling electricity values (7.4 kWh).
        rolling = {
            item.resource_path: item.suggested_display_precision
            for item in entities.SENSORS
        }
        assert rolling[energy.DAY_AVERAGE] == rolling[energy.MONTH_AVERAGE] == 1
        offset = registry.async_get(
            _entity_id(hass, "sensor", uid(energy.OFFSET, "sensor"))
        )
        assert offset.entity_category is EntityCategory.DIAGNOSTIC
        assert offset.translation_key == "rrc_energy_correction_factor"
        times = registry.async_get(_entity_id(hass, "time", uid(energy.NIGHT_START)))
        assert times.translation_key == "rrc_energy_night_tariff_start"
        # One select per setting: the currency only once, as its own.
        selects = [item for item in _entries(hass, entry) if item.domain == "select"]
        currencies = [item for item in selects if "currency" in item.unique_id]
        assert len(currencies) == 1
        # Every generic reading of these paths is a disabled diagnostic one.
        own = {unique_id for _, unique_id in (*CONTROLS, *NIGHT_CONTROLS)}
        mirrors = [
            item
            for item in _entries(hass, entry)
            if item.domain == "sensor"
            and item.unique_id not in SENSORS
            and item.unique_id not in own
            and (":energy:" in item.unique_id or ":night:" in item.unique_id)
        ]
        assert len(mirrors) >= 12
        for item in mirrors:
            assert item.disabled_by is not None, item.unique_id
            assert item.entity_category is EntityCategory.DIAGNOSTIC, item.unique_id
        assert cloud.written() == []
    finally:
        await _teardown(hass, entry, stack)


async def test_the_sensors_follow_the_controller(hass: HomeAssistant) -> None:
    """Values as reported; a value reported unavailable later turns the
    sensor unavailable in the next slow cycle."""
    cloud, clock = RrcCloud(tree()), Clock()
    enable = tuple(("sensor", unique_id) for unique_id in SENSORS)
    entry, coordinator, _sleeps, stack = await _setup(hass, cloud, clock, enable=enable)
    try:
        day = _entity_id(hass, "sensor", uid(energy.DAY_AVERAGE, "sensor"))
        state = hass.states.get(day)
        assert float(state.state) == 12.4
        assert state.attributes["unit_of_measurement"] == "kWh"
        assert "state_class" not in state.attributes
        offset = _entity_id(hass, "sensor", uid(energy.OFFSET, "sensor"))
        assert float(hass.states.get(offset).state) == 90.0
        money = _entity_id(hass, "sensor", uid(energy.CURRENCY, "sensor"))
        assert hass.states.get(money).state == "EUR"

        cloud.tree[energy.DAY_AVERAGE] = reading(
            energy.DAY_AVERAGE, unitOfMeasure="kWh", value=3.0, available="false"
        )
        cloud.tree[energy.CURRENCY] = currency(value=CZK)
        await _cycle(hass, coordinator, clock)
        assert hass.states.get(day).state == "unavailable"
        assert hass.states.get(money).state == "Kč"
    finally:
        await _teardown(hass, entry, stack)


async def test_the_export_values_are_read_never_written(hass: HomeAssistant) -> None:
    """R-13 in real cycles: both values shown when enabled, a malformed or
    unavailable value turns its sensor unavailable in the next slow cycle,
    and nothing of the export is ever written or started."""
    cloud, clock = RrcCloud(tree()), Clock()
    enable = tuple(
        ("sensor", uid(path, "sensor")) for path in EXPORT_PATHS
    )
    entry, coordinator, _sleeps, stack = await _setup(hass, cloud, clock, enable=enable)
    try:
        status = _entity_id(hass, "sensor", uid(energy.EXPORT_STATUS, "sensor"))
        factor = _entity_id(hass, "sensor", uid(energy.EXPORT_COEFFICIENT, "sensor"))
        assert hass.states.get(status).state == "ready"
        state = hass.states.get(factor)
        assert float(state.state) == 1.25
        assert "unit_of_measurement" not in state.attributes
        for path in EXPORT_PATHS:
            assert coordinator.discovery_diagnostics.paths[path].read_policy != (
                "rrc_energy_history"
            )
        cloud.tree[energy.EXPORT_STATUS] = reading(
            energy.EXPORT_STATUS, "stringValue", value="a\x07b"
        )
        cloud.tree[energy.EXPORT_COEFFICIENT] = reading(
            energy.EXPORT_COEFFICIENT, value=1.5, available="false"
        )
        await _cycle(hass, coordinator, clock)
        assert hass.states.get(status).state == "unavailable"
        assert hass.states.get(factor).state == "unavailable"
        assert cloud.written() == []
        assert not {
            path
            for path in cloud.all_requested()
            if path.startswith("/energy/export") and path not in EXPORT_PATHS
        }
    finally:
        await _teardown(hass, entry, stack)


async def test_a_controller_without_the_export_values(hass: HomeAssistant) -> None:
    """Both values missing (500): one probe each per discovery, no sensor."""
    changes: dict[str, Resource | None] = dict.fromkeys(EXPORT_PATHS)
    cloud, clock = RrcCloud(tree(**changes)), Clock()
    entry, coordinator, _sleeps, stack = await _setup(hass, cloud, clock)
    try:
        for path in EXPORT_PATHS:
            assert cloud.requested(path) == 1, path
            assert _entity_id(hass, "sensor", uid(path, "sensor")) is None, path
        for _ in range(3):
            await _cycle(hass, coordinator, clock, 600)
        for path in EXPORT_PATHS:
            assert cloud.requested(path) == 1, path
        assert energy.OFFSET in coordinator.resources
    finally:
        await _teardown(hass, entry, stack)


async def test_no_controls_without_write_access(hass: HomeAssistant) -> None:
    changes = {
        path: replace(resource, metadata=replace(resource.metadata, writable=False))
        for path, resource in tree(tariff=True).items()
        if path.startswith(("/energy/", energy.NIGHT))
    }
    cloud, clock = RrcCloud(tree(tariff=True, **changes)), Clock()
    entry, _coordinator, _sleeps, stack = await _setup(hass, cloud, clock)
    try:
        for domain, unique_id in (*CONTROLS, *NIGHT_CONTROLS):
            assert _entity_id(hass, domain, unique_id) is None, unique_id
        # The readings stay, disabled.
        assert _entity_id(hass, "sensor", uid(energy.CURRENCY, "sensor"))
    finally:
        await _teardown(hass, entry, stack)


async def test_writes_are_read_fresh_sent_once_and_read_back(
    hass: HomeAssistant,
) -> None:
    cloud, clock = RrcCloud(tree(tariff=True)), Clock()
    entry, _coordinator, sleeps, stack = await _setup(
        hass, cloud, clock, enable=(*CONTROLS, *NIGHT_CONTROLS)
    )
    try:
        unit = _entity_id(hass, "select", uid(energy.GAS_UNIT))
        assert hass.states.get(unit).state == "kwh"
        before = cloud.requested(energy.GAS_UNIT)
        await _call(hass, "select", "select_option", unit, option="m3")
        assert cloud.requested(energy.GAS_UNIT) >= before + 2  # S5 + read-back
        assert cloud.written() == [("PUT", energy.GAS_UNIT, "m3")]
        assert sleeps == [1.0]
        assert hass.states.get(unit).state == "m3"

        money = _entity_id(hass, "select", uid(energy.CURRENCY))
        state = hass.states.get(money)
        assert state.state == "EUR"
        assert state.attributes["options"] == ["EUR", "CHF", "Kč"]
        await _call(hass, "select", "select_option", money, option="Kč")
        assert cloud.written()[-1] == ("PUT", energy.CURRENCY, CZK)
        assert hass.states.get(money).state == "Kč"

        cost = _entity_id(hass, "number", uid(energy.ELECTRICITY_PRICE))
        await _call(hass, "number", "set_value", cost, value=0.35)
        assert cloud.written()[-1] == ("PUT", energy.ELECTRICITY_PRICE, 0.35)
        for value in (0.355, 11.0):
            with pytest.raises(ServiceValidationError):
                await _call(hass, "number", "set_value", cost, value=value)
        assert len(cloud.written()) == 3

        night = _entity_id(hass, "switch", uid(energy.NIGHT_ENABLE))
        assert hass.states.get(night).state == "off"
        await _call(hass, "switch", "turn_on", night)
        assert cloud.written()[-1] == ("PUT", energy.NIGHT_ENABLE, "on")
        assert hass.states.get(night).state == "on"

        start = _entity_id(hass, "time", uid(energy.NIGHT_START))
        assert hass.states.get(start).state == "22:00:00"
        await _call(hass, "time", "set_value", start, time="23:15:00")
        assert cloud.written()[-1] == ("PUT", energy.NIGHT_START, 1395)
        assert isinstance(cloud.written()[-1][2], int)
        assert hass.states.get(start).state == "23:15:00"
        with pytest.raises(ServiceValidationError) as off_step:
            await _call(hass, "time", "set_value", start, time="23:20:00")
        assert off_step.value.translation_key == "rrc_time_of_day_step"
        assert len(cloud.written()) == 5
    finally:
        await _teardown(hass, entry, stack)


async def test_write_failures_are_never_repeated(hass: HomeAssistant) -> None:
    """Timeout, 403, 5xx and 429 on the PUT, each in a real write: one PUT,
    an error, no second PUT in the following cycles."""
    cloud, clock = RrcCloud(tree(tariff=True)), Clock()
    entry, coordinator, _sleeps, stack = await _setup(
        hass, cloud, clock, enable=(*CONTROLS, *NIGHT_CONTROLS)
    )
    unit = _entity_id(hass, "select", uid(energy.GAS_UNIT))
    cost = _entity_id(hass, "number", uid(energy.GAS_PRICE))
    night = _entity_id(hass, "switch", uid(energy.NIGHT_ENABLE))
    end = _entity_id(hass, "time", uid(energy.NIGHT_END))
    try:
        # A timeout before the controller applied it: not confirmed.
        cloud.timeout_after_write[energy.GAS_UNIT] = False
        with pytest.raises(HomeAssistantError) as timeout:
            await _call(hass, "select", "select_option", unit, option="l")
        assert timeout.value.translation_key == "rrc_write_pending_confirmation"
        del cloud.timeout_after_write[energy.GAS_UNIT]
        await _cycle(hass, coordinator, clock)
        assert hass.states.get(unit).state == "kwh"
        assert cloud.calls["PUT", energy.GAS_UNIT] == 1

        # 403: refused once.
        cloud.forbidden.add(energy.GAS_PRICE)
        with pytest.raises(HomeAssistantError) as refused:
            await _call(hass, "number", "set_value", cost, value=0.15)
        assert refused.value.translation_key == "write_refused"
        cloud.forbidden.discard(energy.GAS_PRICE)
        await _cycle(hass, coordinator, clock)
        assert cloud.calls["PUT", energy.GAS_PRICE] == 1
        assert float(hass.states.get(cost).state) == 0.12

        # A server error on the PUT: an error, never sent again.
        original = cloud.put_resource_value

        async def server_error(gateway_id, path, value, **kwargs):
            if path == energy.NIGHT_END:
                cloud._write("PUT", path, value)
                raise ServiceUnavailable(503)
            return await original(gateway_id, path, value, **kwargs)

        with (
            patch.object(
                PointTClient,
                "put_resource_value",
                AsyncMock(side_effect=server_error),
            ),
            pytest.raises(HomeAssistantError),
        ):
            await _call(hass, "time", "set_value", end, time="05:00:00")
        await _cycle(hass, coordinator, clock)
        assert cloud.calls["PUT", energy.NIGHT_END] == 1
        assert hass.states.get(end).state == "06:00:00"

        # 429 with Retry-After: refused, and the brake keeps the next one
        # from being sent.
        cloud.rate_limit_writes[energy.NIGHT_ENABLE] = 120
        with pytest.raises(HomeAssistantError) as limited:
            await _call(hass, "switch", "turn_on", night)
        assert limited.value.translation_key == "write_rate_limited"
        del cloud.rate_limit_writes[energy.NIGHT_ENABLE]
        with pytest.raises(HomeAssistantError):
            await _call(hass, "switch", "turn_on", night)
        assert cloud.calls["PUT", energy.NIGHT_ENABLE] == 1
        assert len(cloud.written()) == 4
        stats = coordinator.rrc_write_stats.snapshot("energy")
        assert stats["writes_sent"] == 4
        assert stats["writes_confirmed"] == 0
    finally:
        await _teardown(hass, entry, stack)


def test_a_stored_history_path_is_dropped_on_a_controller() -> None:
    stored = {
        path: reading(path, value=1.0)
        for path in (*HISTORY_PATHS, *EXPORT_PATHS, energy.OFFSET, "/zones/list")
    }
    dropped = _not_kept(RRC_GATEWAY, stored)
    assert dropped == set(HISTORY_PATHS)
    assert not _not_kept(Gateway(GW, device_type="k40"), stored)


def test_the_night_tariff_is_probed_below_its_container_only() -> None:
    """The discovery's own fixed children of ``/system`` (every gateway) name
    the hybrid prices, never the night tariff or the energy view."""
    fixed = _optional_children("/system")
    assert set(hybrid_controls.PRICE_PATHS) <= set(fixed)
    assert not [path for path in fixed if "/night/" in path or "/energy/" in path]
