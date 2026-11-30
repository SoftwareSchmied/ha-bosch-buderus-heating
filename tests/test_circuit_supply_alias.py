"""P22.1: the supply temperature of a heating circuit under its short name.

Some K30/K40 gateways report a circuit's supply temperature as
``/heatingCircuits/hcN/actualSupplyTemp`` and answer 404 for the usual
``actualSupplyTemperature``. Both names give the one entity of the usual
name, with the same unique ID, also when both are reported. The calculated
supply overshoot of the circuit takes whichever the circuit has, also with
local readings. The real setups follow the procedure of
``tests/test_x40_golden.py`` (setup and one refresh cycle).
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.circuit_supply import (
    canonical_supply_path,
    circuit_supply_path,
    is_former_alias_sensor,
    is_supply_alias,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceReference,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.resource_catalog import (
    CapabilityMaturity,
    capability_maturity,
    entity_enabled_by_default,
    resource_name,
)
from custom_components.bosch_buderus_heating.sensor import (
    build_sensor_descriptions,
    sensor_unique_suffix,
)
from custom_components.bosch_buderus_heating.unit_contracts import implied_unit
from tests import test_x40_golden as golden
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.rrc_cloud import RrcCloud

CIRCUIT = "/heatingCircuits/hc1"
ALIAS = CIRCUIT + "/actualSupplyTemp"
USUAL = CIRCUIT + "/actualSupplyTemperature"
GW = golden.GATEWAY_ID
ENTITY = f"sensor {GW}:heatingCircuits:hc1:actualSupplyTemperature"
FORMER = f"{GW}:heatingCircuits:hc1:actualSupplyTemp"
OVERSHOOT = f"sensor {GW}:heatingCircuits:hc1:calculated_supply_overshoot"


def _supply(path: str, value: float, unit: str | None = "C") -> Resource:
    """The reading as the gateway reports it (the archived K40 form)."""
    return parse_resource(
        {
            "id": path,
            "type": "floatValue",
            "value": value,
            "writeable": 0,
            "recordable": 0,
            **({"unitOfMeasure": unit} if unit is not None else {}),
        }
    )


def _listed(tree: dict[str, Resource], *paths: str) -> None:
    """List ``paths`` in the circuit's own reference list."""
    container = tree[CIRCUIT]
    known = {item.path for item in container.references}
    tree[CIRCUIT] = replace(
        container,
        references=(
            *container.references,
            *(ResourceReference(path) for path in paths if path not in known),
        ),
    )


def _k40(*, alias: float | None, usual: float | None) -> dict[str, Resource]:
    tree = golden.k40_tree()
    assert ALIAS not in tree and USUAL not in tree  # the capture has neither
    if alias is not None:
        tree[ALIAS] = _supply(ALIAS, alias)
        _listed(tree, ALIAS)
    if usual is not None:
        # The usual name is asked for every circuit; it need not be listed.
        tree[USUAL] = _supply(USUAL, usual)
    return tree


def _plant(name: str, tree: dict[str, Resource], **options: Any) -> golden.Plant:
    base = golden.PLANTS[name]
    forbidden = set() if name.startswith("k40") else _icom_forbidden()
    return replace(
        base,
        name=f"{name}_p22",
        build=lambda: RrcCloud(dict(tree), forbidden=forbidden, missing_as_500=False),
        options={**base.options, **options},
    )


def _icom_forbidden() -> set[str]:
    return golden._icom_tree()[1]


def _rows(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        f"{row['platform']} {row['unique_id']}": row for row in snapshot["entities"]
    }


def _supply_rows(snapshot: dict[str, Any]) -> list[str]:
    return sorted(key for key in _rows(snapshot) if "actualSupplyTemp" in key)


def _reads(snapshot: dict[str, Any]) -> set[str]:
    cloud = snapshot["requests"]["cloud"]
    return {*cloud["setup"]["reads"], *cloud["cycle"]["reads"]}


async def _run(
    hass: HomeAssistant, freezer: Any, plant: golden.Plant
) -> dict[str, Any]:
    freezer.move_to(golden.FROZEN)
    return await golden.build_snapshot(hass, plant)


# ------------------------------------------------------------------ pure


def test_the_two_names_of_a_circuit_supply() -> None:
    assert is_supply_alias(ALIAS)
    assert not is_supply_alias(USUAL)
    assert not is_supply_alias("/heatSources/actualSupplyTemp")
    assert not is_supply_alias(ALIAS + "/x")
    assert canonical_supply_path(ALIAS) == USUAL
    assert canonical_supply_path("/heatingCircuits/hc2/actualSupplyTemp") == (
        "/heatingCircuits/hc2/actualSupplyTemperature"
    )
    assert canonical_supply_path(USUAL) == USUAL
    assert canonical_supply_path("/heatSources/actualSupplyTemp") == (
        "/heatSources/actualSupplyTemp"
    )
    assert circuit_supply_path(CIRCUIT, {ALIAS}) == ALIAS
    assert circuit_supply_path(CIRCUIT, {USUAL}) == USUAL
    assert circuit_supply_path(CIRCUIT, {ALIAS, USUAL}) == USUAL
    assert (
        circuit_supply_path(CIRCUIT, {"/heatingCircuits/hc2/actualSupplyTemp"}) is None
    )


def test_the_short_name_is_known_like_the_usual_one() -> None:
    for path in (ALIAS, USUAL):
        assert capability_maturity(path) is CapabilityMaturity.UNDERSTOOD
        assert entity_enabled_by_default(path)
        assert resource_name(path) == "Vorlauftemperatur"
        assert resource_name(path, language="en") == "Supply temperature"
        # An iCom gateway may leave out the unit of a temperature: °C.
        assert implied_unit(path, None, icom=True) == "C"
        assert implied_unit(path, None) is None


@pytest.mark.parametrize(
    ("paths", "shown"),
    [((ALIAS,), ALIAS), ((USUAL,), USUAL), ((ALIAS, USUAL), USUAL)],
    ids=["short", "usual", "both"],
)
def test_one_sensor_under_the_usual_id(paths: tuple[str, ...], shown: str) -> None:
    values = {ALIAS: 31.5, USUAL: 33.0}
    resources = {path: _supply(path, values[path]) for path in paths}
    found = [
        item
        for item in build_sensor_descriptions(resources)
        if "actualSupplyTemp" in item.resource_path
    ]
    assert [(item.resource_path, sensor_unique_suffix(item)) for item in found] == [
        (shown, "heatingCircuits:hc1:actualSupplyTemperature")
    ]
    (item,) = found
    assert item.entity_registry_enabled_default
    # Category and unit as the usual name has them.
    assert item.entity_category is EntityCategory.DIAGNOSTIC
    assert item.native_unit_of_measurement == "°C"


@pytest.mark.parametrize("path", [ALIAS, USUAL], ids=["short", "usual"])
def test_both_names_keep_the_temperature_shape(path: str) -> None:
    """A reading in another unit gives no sensor under either name."""
    resources = {path: _supply(path, 31.5, unit="%")}
    assert not [
        item
        for item in build_sensor_descriptions(resources)
        if "actualSupplyTemp" in item.resource_path
    ]


def test_an_icom_short_name_without_a_unit_is_in_celsius() -> None:
    resources = {ALIAS: _supply(ALIAS, 38.2, unit=None)}
    (item,) = (
        item
        for item in build_sensor_descriptions(resources, icom=True)
        if item.resource_path == ALIAS
    )
    assert item.native_unit_of_measurement == "°C"
    assert sensor_unique_suffix(item) == "heatingCircuits:hc1:actualSupplyTemperature"


def test_only_the_former_sensor_of_the_short_name_is_retired() -> None:
    assert is_former_alias_sensor("sensor", FORMER, {GW})
    assert not is_former_alias_sensor("sensor", FORMER, {"other"})
    assert not is_former_alias_sensor("number", FORMER, {GW})
    assert not is_former_alias_sensor("sensor", FORMER + "erature", {GW})
    assert not is_former_alias_sensor("sensor", FORMER + ":control", {GW})
    assert not is_former_alias_sensor(
        "sensor", f"{GW}:heatSources:actualSupplyTemp", {GW}
    )


# ------------------------------------------------------------ real setups


@pytest.mark.parametrize(
    ("alias", "usual", "state"),
    [(31.5, None, "31.5"), (None, 33.0, "33.0"), (31.5, 33.0, "33.0")],
    ids=["short", "usual", "both"],
)
@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_k40_shows_one_supply_entity(
    hass: HomeAssistant,
    freezer: Any,
    alias: float | None,
    usual: float | None,
    state: str,
) -> None:
    tree = _k40(alias=alias, usual=usual)
    snapshot = await _run(hass, freezer, _plant("k40_cloud", tree))
    assert _supply_rows(snapshot) == [ENTITY]
    row = _rows(snapshot)[ENTITY]
    assert row["disabled_by"] is None
    assert row["entity_category"] == "diagnostic"
    shown = snapshot["states"][ENTITY]
    assert shown["state"] == state
    assert shown["attributes"]["unit_of_measurement"] == "°C"
    reads = _reads(snapshot)
    # The short name is read only where the circuit lists it.
    assert (ALIAS in reads) is (alias is not None)
    assert USUAL in reads


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_plain_k40_does_not_ask_for_the_short_name(
    hass: HomeAssistant, freezer: Any
) -> None:
    snapshot = await _run(hass, freezer, golden.PLANTS["k40_cloud"])
    assert ALIAS not in _reads(snapshot)
    assert _supply_rows(snapshot) == []


@pytest.mark.parametrize(
    ("alias", "usual"), [(31.5, None), (None, 33.0)], ids=["short", "usual"]
)
@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_circuit_overshoot_takes_either_name_with_local_readings(
    hass: HomeAssistant, freezer: Any, alias: float | None, usual: float | None
) -> None:
    tree = _k40(alias=alias, usual=usual)
    snapshot = await _run(hass, freezer, _plant("k40_cloud_local", tree))
    assert _supply_rows(snapshot) == [ENTITY]
    assert OVERSHOOT in _rows(snapshot)
    assert snapshot["states"][OVERSHOOT]["state"] not in ("unavailable",)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_without_either_name_there_is_no_circuit_overshoot(
    hass: HomeAssistant, freezer: Any
) -> None:
    snapshot = await _run(hass, freezer, golden.PLANTS["k40_cloud_local"])
    assert OVERSHOOT not in _rows(snapshot)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_icom_reporting_the_short_name_without_a_unit(
    hass: HomeAssistant, freezer: Any
) -> None:
    tree, _forbidden = golden._icom_tree()
    usual = tree.pop(USUAL)
    assert usual.value == 38.2
    tree[ALIAS] = _supply(ALIAS, 38.2, unit=None)
    tree[CIRCUIT] = replace(
        tree[CIRCUIT],
        references=tuple(
            ResourceReference(ALIAS) if item.path == USUAL else item
            for item in tree[CIRCUIT].references
        ),
    )
    snapshot = await _run(hass, freezer, _plant("icom_gateway", tree))
    assert _supply_rows(snapshot) == [ENTITY]
    shown = snapshot["states"][ENTITY]
    assert shown["state"] == "38.2"
    assert shown["attributes"]["unit_of_measurement"] == "°C"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_former_sensor_of_the_short_name_is_removed(
    hass: HomeAssistant, freezer: Any
) -> None:
    """Earlier versions created a disabled diagnostic sensor for the short
    name; its value now shows under the usual one, so the old entry goes."""
    original = golden.managed_entry

    def with_former(hass: HomeAssistant, gateway: Gateway) -> MockConfigEntry:
        entry = original(hass, gateway)
        er.async_get(hass).async_get_or_create(
            "sensor",
            DOMAIN,
            FORMER,
            config_entry=entry,
            disabled_by=er.RegistryEntryDisabler.INTEGRATION,
            entity_category=EntityCategory.DIAGNOSTIC,
        )
        return entry

    with patch.object(golden, "managed_entry", with_former):
        snapshot = await _run(
            hass, freezer, _plant("k40_cloud", _k40(alias=31.5, usual=None))
        )
    rows = _rows(snapshot)
    assert f"sensor {FORMER}" not in rows
    assert ENTITY in rows


OLD_ENTITY_ID = "sensor.heating_heating_circuit_1_actual_supply_temp"


async def _upgrade(
    hass: HomeAssistant,
    freezer: Any,
    tree: dict[str, Resource],
    **former: Any,
) -> dict[str, Any]:
    """A setup over a registry that still holds the former sensor of the short
    name (as earlier versions registered it, with FORMER_CHANGES as changed
    by the user)."""
    original = golden.managed_entry

    def with_former(hass: HomeAssistant, gateway: Gateway) -> MockConfigEntry:
        entry = original(hass, gateway)
        registry = er.async_get(hass)
        item = registry.async_get_or_create(
            "sensor",
            DOMAIN,
            FORMER,
            config_entry=entry,
            suggested_object_id=OLD_ENTITY_ID.split(".", 1)[1],
            disabled_by=er.RegistryEntryDisabler.INTEGRATION,
            entity_category=EntityCategory.DIAGNOSTIC,
            has_entity_name=True,
            original_name="Heating circuit 1 \N{EN DASH} Actual supply temp",
        )
        assert item.entity_id == OLD_ENTITY_ID
        if former:
            registry.async_update_entity(OLD_ENTITY_ID, **former)
        return entry

    with patch.object(golden, "managed_entry", with_former):
        return await _run(hass, freezer, _plant("k40_cloud", tree))


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize(
    ("former", "disabled_by"),
    [
        # Switched on by the user, nothing else changed.
        ({"disabled_by": None}, None),
        # Named by the user while disabled: the name stays, and the sensor is
        # switched on like every usual one (enabled by default).
        ({"name": "Supply HC1"}, None),
        # Switched off by the user: it stays off.
        ({"disabled_by": er.RegistryEntryDisabler.USER}, "user"),
    ],
)
async def test_a_former_sensor_the_user_changed_becomes_the_usual_one(
    hass: HomeAssistant,
    freezer: Any,
    former: dict[str, Any],
    disabled_by: str | None,
) -> None:
    """The entity ID, the user's settings and the history stay: the entry
    takes the unique ID of the usual name, and no second sensor appears."""
    snapshot = await _upgrade(hass, freezer, _k40(alias=31.5, usual=None), **former)
    rows = _rows(snapshot)
    assert f"sensor {FORMER}" not in rows
    row = rows[ENTITY]
    assert row["entity_id"] == OLD_ENTITY_ID
    assert _supply_rows(snapshot) == [ENTITY]
    assert row["disabled_by"] == disabled_by
    item = er.async_get(hass).async_get(OLD_ENTITY_ID)
    assert item is not None and item.name == former.get("name")
    if disabled_by is None:
        assert snapshot["states"][ENTITY]["state"] == "31.5"


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("name", [None, "Mine"])
async def test_a_former_sensor_next_to_the_usual_one_goes(
    hass: HomeAssistant, freezer: Any, name: str | None
) -> None:
    """Both names reported before: the usual sensor exists already, so the
    former one (switched on) is removed; one the user named stays as it is."""
    original = golden.managed_entry

    def with_both(hass: HomeAssistant, gateway: Gateway) -> MockConfigEntry:
        entry = original(hass, gateway)
        registry = er.async_get(hass)
        for unique_id in (FORMER, ENTITY.split(" ", 1)[1]):
            item = registry.async_get_or_create(
                "sensor", DOMAIN, unique_id, config_entry=entry, has_entity_name=True
            )
            if unique_id == FORMER and name is not None:
                registry.async_update_entity(item.entity_id, name=name)
        return entry

    with patch.object(golden, "managed_entry", with_both):
        snapshot = await _run(
            hass, freezer, _plant("k40_cloud", _k40(alias=31.5, usual=None))
        )
    rows = _rows(snapshot)
    assert (f"sensor {FORMER}" in rows) is (name is not None)
    assert ENTITY in rows
