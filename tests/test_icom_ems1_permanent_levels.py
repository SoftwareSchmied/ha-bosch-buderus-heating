"""I194: the levels of the permanent modes of an EMS1 circuit, per circuit.

On an iCom system on the EMS1 bus, a heating circuit that reports neither
``day`` nor ``night`` among its temperature levels (for example a
controller FW100 with ``high``, ``low`` and ``frost`` alone and the modes
``auto`` and the permanent modes) gets its numbers *Frost protection
temperature*, *Reduced temperature* and *Comfort temperature* enabled by
default. A circuit that reports day or night keeps them disabled (L-07).
Each circuit decides by its own levels. An entity already in the registry
keeps its state. Synthetic values; expected, untested on a real
installation.
"""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import diagnostics
from custom_components.bosch_buderus_heating import family_controls as family
from custom_components.bosch_buderus_heating import legacy_bus_controls as legacy
from custom_components.bosch_buderus_heating import number as number_platform
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.bosch_buderus_heating.discovery_inventory import (
    DiscoveryInventory,
)
from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from tests.test_icom_legacy_bus import EMS1, by_path, number
from tests.test_icom_legacy_bus_readings import GATEWAY, Run
from tests.test_x40_golden import PLANTS, _icom_tree

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

PERMANENT = ("frost", "low", "high")
FW100 = ("high", "low", "frost")
WITH_DAY_NIGHT = ("day", "night", "frost", "low", "high")
FW100_MODES = ("auto", "permanentlyFrost", "permanentlyLow", "permanentlyHigh")


def levels_of(circuit: str, names: tuple[str, ...]) -> dict[str, Resource]:
    base = f"/heatingCircuits/{circuit}/temperatureLevels/"
    items = (number(f"{base}{name}", 15.0, minimum=5.0, maximum=30.0) for name in names)
    return {item.path: item for item in items}


def defaults(resources: dict[str, Resource], circuit: str = "hc1") -> dict[str, bool]:
    numbers = by_path(build_number_descriptions(resources, EMS1))
    base = f"/heatingCircuits/{circuit}/temperatureLevels/"
    return {
        name: bool(numbers[f"{base}{name}"].entity_registry_enabled_default)
        for name in PERMANENT
    }


# --- the rule ---------------------------------------------------------------------


def test_a_circuit_without_day_and_night_enables_them() -> None:
    assert defaults(levels_of("hc1", FW100)) == dict.fromkeys(PERMANENT, True)


def test_a_circuit_with_day_and_night_keeps_them_disabled() -> None:
    resources = levels_of("hc1", WITH_DAY_NIGHT)
    assert defaults(resources) == dict.fromkeys(PERMANENT, False)
    numbers = by_path(build_number_descriptions(resources, EMS1))
    for name in ("day", "night"):
        description = numbers[f"/heatingCircuits/hc1/temperatureLevels/{name}"]
        assert description.entity_registry_enabled_default is True


@pytest.mark.parametrize("reported", ["day", "night"])
def test_day_or_night_alone_keeps_them_disabled(reported: str) -> None:
    resources = levels_of("hc1", (reported, *FW100))
    assert defaults(resources) == dict.fromkeys(PERMANENT, False)


def test_each_circuit_decides_by_its_own_levels() -> None:
    resources = {**levels_of("hc1", WITH_DAY_NIGHT), **levels_of("hc2", FW100)}
    assert defaults(resources, "hc1") == dict.fromkeys(PERMANENT, False)
    assert defaults(resources, "hc2") == dict.fromkeys(PERMANENT, True)


def test_day_and_night_of_hc1_do_not_count_for_hc10() -> None:
    resources = {**levels_of("hc1", ("day", "night")), **levels_of("hc10", FW100)}
    assert defaults(resources, "hc10") == dict.fromkeys(PERMANENT, True)


def test_a_day_level_in_other_letter_case_counts() -> None:
    day = number("/heatingCircuits/HC1/temperatureLevels/Day", 20.0)
    resources = {**levels_of("hc1", FW100), day.path: day}
    assert defaults(resources) == dict.fromkeys(PERMANENT, False)


def test_a_day_level_without_limits_still_counts() -> None:
    # The circuit reports day (only no control for it): it keeps L-07.
    day = number("/heatingCircuits/hc1/temperatureLevels/day", 20.0, minimum=None)
    resources = {**levels_of("hc1", FW100), day.path: day}
    numbers = by_path(build_number_descriptions(resources, EMS1))
    assert day.path not in numbers
    assert defaults(resources) == dict.fromkeys(PERMANENT, False)


def test_a_level_without_limits_is_still_no_control() -> None:
    frost = number("/heatingCircuits/hc1/temperatureLevels/frost", 5.0, maximum=None)
    resources = {**levels_of("hc1", ("low", "high")), frost.path: frost}
    numbers = by_path(build_number_descriptions(resources, EMS1))
    assert frost.path not in numbers
    for name in ("low", "high"):
        description = numbers[f"/heatingCircuits/hc1/temperatureLevels/{name}"]
        assert description.entity_registry_enabled_default is True


@pytest.mark.parametrize(
    ("path", "paths", "expected"),
    [
        ("/heatingCircuits/hc1/temperatureLevels/frost", (), True),
        (
            "/heatingCircuits/hc1/temperatureLevels/low",
            ("/heatingCircuits/hc1/temperatureLevels/night",),
            False,
        ),
        (
            "/heatingCircuits/hc2/temperatureLevels/high",
            ("/heatingCircuits/hc1/temperatureLevels/day",),
            True,
        ),
        # A day elsewhere in the circuit is no level.
        (
            "/heatingCircuits/hc1/temperatureLevels/high",
            ("/heatingCircuits/hc1/day", "/heatingCircuits/hc1/temperatureLevels"),
            True,
        ),
        # Not a level of a heating circuit.
        ("/dhwCircuits/dhw1/temperatureLevels/high", (), False),
        ("/heatingCircuits/hc1/operationMode", (), False),
    ],
)
def test_permanent_levels_enabled(path: str, paths: tuple[str, ...], expected) -> None:
    assert legacy.permanent_levels_enabled(path, paths) is expected


def test_other_policies_keep_their_own_default() -> None:
    day = legacy.HC_LEVEL_POLICIES["day"]
    assert family.enabled_by_default(
        day, "/heatingCircuits/hc1/temperatureLevels/day", ()
    )
    on = legacy.EMS1_DHW_LEVEL_POLICIES["on"]
    assert family.enabled_by_default(on, "/dhwCircuits/dhw1/temperatureLevels/on", ())
    disabled = legacy.HC_LEVEL_POLICIES["frost"]
    assert disabled.enabled_by_default is False
    assert (
        family.enabled_by_default(
            disabled,
            "/heatingCircuits/hc1/temperatureLevels/frost",
            ("/heatingCircuits/hc1/temperatureLevels/day",),
        )
        is False
    )


def test_the_diagnostics_follow_the_entity_default() -> None:
    resources = {**levels_of("hc1", WITH_DAY_NIGHT), **levels_of("hc2", FW100)}
    hc1 = resources["/heatingCircuits/hc1/temperatureLevels/frost"]
    hc2 = resources["/heatingCircuits/hc2/temperatureLevels/frost"]
    control = diagnostics._control_diagnostics
    assert control(hc1, EMS1, resources)["enabled_by_default"] is False
    assert control(hc2, EMS1, resources)["enabled_by_default"] is True
    # Without the paths: the policy's own default.
    assert control(hc2, EMS1)["enabled_by_default"] is False
    # Without a family policy (no EMS1 context) there is no control: None.
    assert control(hc2, None, resources)["enabled_by_default"] is None


def test_a_level_the_list_names_counts_without_its_reading() -> None:
    # The circuit's list names day; the reading of day itself is missing.
    resources = {
        **levels_of("hc1", FW100),
        "/heatingCircuits/hc1/temperatureLevels": _reference_list(
            "/heatingCircuits/hc1/temperatureLevels",
            [f"/heatingCircuits/hc1/temperatureLevels/{n}" for n in WITH_DAY_NIGHT],
        ),
    }
    assert defaults(resources) == dict.fromkeys(PERMANENT, False)
    assert "/heatingCircuits/hc1/temperatureLevels/day" in legacy.reported_levels(
        resources
    )


def test_a_level_the_list_names_last_counts() -> None:
    # Night is the last entry of the list; its reading is missing.
    hc1_list = "/heatingCircuits/hc1/temperatureLevels"
    names = ("frost", "low", "high", "night")
    resources = {
        **levels_of("hc1", FW100),
        hc1_list: _reference_list(hc1_list, [f"{hc1_list}/{n}" for n in names]),
    }
    assert defaults(resources) == dict.fromkeys(PERMANENT, False)
    assert f"{hc1_list}/night" in legacy.reported_levels(resources)


def test_the_list_of_another_circuit_does_not_count() -> None:
    hc2_list = "/heatingCircuits/hc2/temperatureLevels"
    resources = {
        **levels_of("hc1", FW100),
        hc2_list: _reference_list(hc2_list, [f"{hc2_list}/day", f"{hc2_list}/night"]),
    }
    assert defaults(resources) == dict.fromkeys(PERMANENT, True)


def test_a_discovered_level_without_a_current_reading_counts() -> None:
    # The builder sees only current readings; the coordinator found day.
    current = levels_of("hc1", FW100)
    discovered = {**current, **levels_of("hc1", ("day",))}
    numbers = by_path(build_number_descriptions(current, EMS1, discovered))
    for name in PERMANENT:
        description = numbers[f"/heatingCircuits/hc1/temperatureLevels/{name}"]
        assert description.entity_registry_enabled_default is False, name
    assert defaults(current) == dict.fromkeys(PERMANENT, True)


def test_the_setup_builder_adds_the_discovered_resources() -> None:
    current = levels_of("hc1", FW100)
    coordinator = SimpleNamespace(resources={**current, **levels_of("hc1", ("night",))})
    numbers = by_path(number_platform._builder(coordinator)(current, EMS1))
    frost = numbers["/heatingCircuits/hc1/temperatureLevels/frost"]
    assert frost.entity_registry_enabled_default is False


def test_reported_levels_keeps_only_heating_circuit_levels() -> None:
    hc1_list = "/heatingCircuits/hc1/temperatureLevels"
    dhw = number("/dhwCircuits/dhw1/temperatureLevels/high", 50.0)
    mode = number("/heatingCircuits/hc1/operationMode", 1.0)
    resources = {
        dhw.path: dhw,
        mode.path: mode,
        hc1_list: _reference_list(hc1_list, [f"{hc1_list}/night"]),
    }
    assert legacy.reported_levels(resources, levels_of("hc2", ("low",))) == {
        f"{hc1_list}/night",
        "/heatingCircuits/hc2/temperatureLevels/low",
    }


# --- with the real setup and discovery ---------------------------------------------


def _reference_list(path: str, children: list[str]) -> Resource:
    return parse_resource(
        {
            "id": path,
            "type": "refEnum",
            "references": [{"id": kid} for kid in children],
        },
        path=path,
    )


def ems1_plant(circuits: dict[str, tuple[str, ...]]) -> tuple[dict[str, Any], set[str]]:
    """The iCom fixture on the EMS1 bus with these circuits and levels."""
    tree, forbidden = _icom_tree()
    tree["/system/bus"] = replace(tree["/system/bus"], value="EMS1_0")
    for path in [
        p for p in tree if p.startswith("/heatingCircuits/hc1/temperatureLevels/")
    ]:
        del tree[path]
    tree["/heatingCircuits"] = _reference_list(
        "/heatingCircuits", [f"/heatingCircuits/{hc}" for hc in circuits]
    )
    for circuit, names in circuits.items():
        base = f"/heatingCircuits/{circuit}"
        mode = f"{base}/operationMode"
        tree[mode] = parse_resource(
            {
                "id": mode,
                "type": "stringValue",
                "value": "auto",
                "writeable": 1,
                "allowedValues": list(
                    FW100_MODES if "day" not in names else ("night", "day", "auto")
                ),
            },
            path=mode,
        )
        if circuit != "hc1":
            tree[base] = _reference_list(base, [mode, f"{base}/temperatureLevels"])
        tree[f"{base}/temperatureLevels"] = _reference_list(
            f"{base}/temperatureLevels",
            [f"{base}/temperatureLevels/{name}" for name in names],
        )
        for value, name in enumerate(names, start=5):
            path = f"{base}/temperatureLevels/{name}"
            tree[path] = parse_resource(
                {
                    "id": path,
                    "type": "floatValue",
                    "value": float(value),
                    "writeable": 1,
                    "unitOfMeasure": "C",
                    "minValue": 3.0,
                    "maxValue": 30.0,
                    "stepSize": 0.5,
                },
                path=path,
            )
    return tree, forbidden


def level_id(circuit: str, name: str) -> str:
    """The unique ID of a level's number, after the gateway."""
    return f"heatingCircuits:{circuit}:temperatureLevels:{name}:control"


def registered(run: Run, circuit: str) -> dict[str, er.RegistryEntry]:
    return {name: run.entity(level_id(circuit, name), "number") for name in PERMANENT}


async def test_an_fw100_circuit_shows_its_levels(hass: HomeAssistant) -> None:
    async with Run(hass, *ems1_plant({"hc1": FW100})) as run:
        for name, entry in registered(run, "hc1").items():
            assert entry.disabled_by is None, name
            assert entry.translation_key == f"legacy_bus_level_{name}"
            assert entry.unique_id == f"{GATEWAY}:{level_id('hc1', name)}"
        await run.cycle()
        state = hass.states.get(
            run.entity(level_id("hc1", "frost"), "number").entity_id
        )
        assert state is not None
        assert state.state == "7.0"
        assert (state.attributes["min"], state.attributes["max"]) == (3.0, 30.0)


async def test_a_circuit_with_day_and_night_keeps_them_disabled_in_the_setup(
    hass: HomeAssistant,
) -> None:
    async with Run(hass, *ems1_plant({"hc1": WITH_DAY_NIGHT})) as run:
        for name, entry in registered(run, "hc1").items():
            assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION, name
        for name in ("day", "night"):
            assert run.entity(level_id("hc1", name), "number").disabled_by is None
        await run.cycle()
        assert registered(run, "hc1")["low"].disabled_by is (
            er.RegistryEntryDisabler.INTEGRATION
        )


async def test_two_circuits_decide_each_for_itself(hass: HomeAssistant) -> None:
    plant = ems1_plant({"hc1": WITH_DAY_NIGHT, "hc2": FW100})
    async with Run(hass, *plant) as run:
        assert run.cloud.requested("/heatingCircuits/hc2/temperatureLevels/frost")
        for name, entry in registered(run, "hc1").items():
            assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION, name
        for name, entry in registered(run, "hc2").items():
            assert entry.disabled_by is None, name


async def test_an_entry_already_disabled_stays_disabled(hass: HomeAssistant) -> None:
    run = Run(hass, *ems1_plant({"hc1": FW100}))
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "number",
        DOMAIN,
        f"{GATEWAY}:{level_id('hc1', 'frost')}",
        config_entry=run.entry,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    async with run:
        entries = registered(run, "hc1")
        assert entries["frost"].disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert entries["low"].disabled_by is None
        assert entries["high"].disabled_by is None


def _frost_control(report: dict[str, Any]) -> dict[str, Any]:
    capabilities = report["gateways"][0]["capabilities"]
    (frost,) = (
        item
        for item in capabilities
        if item["path_template"] == "/heatingCircuits/{hc}/temperatureLevels/frost"
    )
    return frost["control"]


@pytest.mark.parametrize("status", [500, 504])
async def test_a_failed_first_read_of_day_keeps_them_disabled(
    hass: HomeAssistant, status: int
) -> None:
    # The circuit lists day and night; their first reads fail.
    base = "/heatingCircuits/hc1/temperatureLevels"
    run = Run(hass, *ems1_plant({"hc1": WITH_DAY_NIGHT}))
    for name in ("day", "night"):
        run.cloud.down[f"{base}/{name}"] = status
    async with run:
        for name in ("day", "night"):
            assert run.cloud.requested(f"{base}/{name}")
            assert f"{base}/{name}" not in run.coordinator.resources
            assert not run.has(level_id("hc1", name), "number")
        for name, entry in registered(run, "hc1").items():
            assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION, name
        report = await async_get_config_entry_diagnostics(hass, run.entry)
        assert _frost_control(report)["enabled_by_default"] is False
        # Day and night answer again: the three stay disabled.
        run.cloud.down.clear()
        await run.cycle()
        for name, entry in registered(run, "hc1").items():
            assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION, name


async def test_the_diagnostics_show_an_fw100_circuit_enabled(
    hass: HomeAssistant,
) -> None:
    async with Run(hass, *ems1_plant({"hc1": FW100})) as run:
        report = await async_get_config_entry_diagnostics(hass, run.entry)
        assert _frost_control(report)["enabled_by_default"] is True


def _start_from_stored(
    hass: HomeAssistant, hass_storage: dict[str, Any], names: tuple[str, ...]
) -> Run:
    """A run whose cloud does not answer at the start; the stored inventory
    of the previous start lists `names` for hc1, without day and night
    readings (their reads had failed then)."""
    base = "/heatingCircuits/hc1/temperatureLevels"
    tree, forbidden = ems1_plant({"hc1": names})
    run = Run(hass, tree, forbidden)
    previous = DiscoveryInventory(hass, "previous-start")
    previous.store.async_delay_save = lambda data, delay: None
    previous.record(
        PLANTS["icom_gateway"].gateway,
        {
            path: item
            for path, item in tree.items()
            if path not in {f"{base}/day", f"{base}/night"}
        },
    )
    key = f"{DOMAIN}.discovery_inventory.{run.entry.entry_id}"
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": previous._data(),
    }
    run.cloud.gateway_errors[GATEWAY] = ServiceUnavailable(503)
    return run


async def test_a_start_from_the_stored_inventory_keeps_them_disabled(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    # P47: the stored list of hc1 names day and night, their values do not.
    base = "/heatingCircuits/hc1/temperatureLevels"
    async with _start_from_stored(hass, hass_storage, WITH_DAY_NIGHT) as run:
        coordinator = run.coordinator
        assert coordinator.startup_mode == "inventory"
        assert f"{base}/day" not in coordinator.resources
        for name, entry in registered(run, "hc1").items():
            assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION, name
        assert f"{base}/day" in legacy.reported_levels(coordinator.resources)
        # The cloud answers again: they stay disabled.
        run.cloud.gateway_errors.clear()
        await run.cycle()
        assert coordinator.last_update_success
        for name, entry in registered(run, "hc1").items():
            assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION, name


async def test_a_start_from_the_stored_inventory_of_an_fw100_enables_them(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    async with _start_from_stored(hass, hass_storage, FW100) as run:
        assert run.coordinator.startup_mode == "inventory"
        for name, entry in registered(run, "hc1").items():
            assert entry.disabled_by is None, name
