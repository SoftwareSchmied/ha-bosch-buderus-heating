"""I201 (#201): the brine inlet and outlet temperatures were swapped.

``collectorInflowTemp`` is the brine that comes back from the ground
collector into the heat pump (the inlet, the warmer one while it heats; the
diagnostics of #201 showed 4.5 against 1.7 °C), ``collectorOutflowTemp`` the
brine that leaves it for the collector (the outlet), as the apps name them.
Up to 0.9.6-beta.1 the names were the other way round. The entity IDs Home
Assistant gave to the old names swap once (``brine_entity_ids``).

The starts are real starts of a plant of the golden master with the two brine
temperatures added; the state "as before the update" is made from the entries
of a first real start, with the entity IDs and names of 0.9.6-beta.1.
"""

from __future__ import annotations

import copy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import entity_id_names
from custom_components.bosch_buderus_heating.brine_entity_ids import (
    CURRENT,
    KEPT_NOT_GIVEN,
    KEPT_TAKEN,
    MARKER,
    MOVED,
    SWAPPED,
    brine_entity_id_diagnostics,
    mark_current,
    swap_for_gateway,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.i18n import localize
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.resource_catalog import resource_name
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.old_code_process import TAGS, load_fixture, require_tree
from tests.helpers.old_code_process import replay as old_replay
from tests.helpers.upgrade_cases import prepare_storage, replay
from tests.test_start_counters import (
    recorder_runtime_annotations,  # noqa: F401 - fixture
)

HOLIDAYS = "holidays_legacy"
INFLOW = "collectorInflowTemp"
OUTFLOW = "collectorOutflowTemp"
# The time of the downgrade cases (tests/test_open_web_api_downgrade.py).
DOWNGRADE_FROZEN = "2026-12-25T01:00:00+00:00"
# What the gateway of #201 reported while heating.
WARM, COLD = 4.5, 1.7


def _path(leaf: str, source: str = "hs1") -> str:
    return f"/heatSources/{source}/brineCircuit/{leaf}"


def _key(leaf: str, source: str = "hs1", gateway: str = "gateway-one") -> str:
    return f"{gateway}:heatSources:{source}:brineCircuit:{leaf}"


def _cloud(
    sources: tuple[str, ...] = ("hs1",), leaves: tuple[str, ...] = (INFLOW, OUTFLOW)
):
    """A plant of the golden master with the brine temperatures of these heat
    sources (the inlet warmer, as while heating)."""
    from tests import test_x40_golden as golden

    tree = golden.load_tree("connectkey/zone-climate.json")
    for path in [path for path in tree if "/brineCircuit/" in path]:
        del tree[path]
    # The reference lists of the heat sources are made again from the tree
    # (with_containers), so that they name every heat source added here.
    for container in ("/heatSources", *(f"/heatSources/{name}" for name in sources)):
        tree.pop(container, None)
    for source in sources:
        for leaf in leaves:
            path = _path(leaf, source)
            tree[path] = parse_resource(
                {
                    "id": path,
                    "type": "floatValue",
                    "value": WARM if leaf == INFLOW else COLD,
                    "unitOfMeasure": "C",
                    "writeable": 0,
                }
            )
    return golden.RrcCloud(
        golden.with_containers(tree), forbidden=set(), missing_as_500=False
    )


def _entry(hass: HomeAssistant, freezer: Any):
    from tests import test_x40_golden as golden

    freezer.move_to(golden.FROZEN)
    return golden.managed_entry(hass, golden.PLANTS[HOLIDAYS].gateway)


def _ids(hass: HomeAssistant, entry: Any) -> dict[str, str]:
    return {
        item.unique_id: item.entity_id
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if item.domain == "sensor" and ":brineCircuit:collector" in item.unique_id
    }


async def _start(
    hass: HomeAssistant, entry: Any, cloud: Any = None, diagnostics: bool = False
):
    """One real start of the plant: the entity IDs of its brine temperatures,
    the entity IDs that changed during the start (and the diagnostics of the
    gateway); then it stops."""
    from tests import test_x40_golden as golden

    changed: list[str] = []

    @callback
    def note(event) -> None:
        if "old_entity_id" in event.data:
            changed.append(
                f"{event.data['old_entity_id']} -> {event.data['entity_id']}"
            )

    unsubscribe = hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, note)
    report = None
    try:
        with golden.cloud_patches(
            cloud or _cloud(), golden.Clock(), golden.PLANTS[HOLIDAYS].gateway
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await golden.wait_for_sources(hass, entry, 1)
            await hass.async_block_till_done()
            ids = _ids(hass, entry)
            if diagnostics:
                from custom_components.bosch_buderus_heating.diagnostics import (
                    async_get_config_entry_diagnostics,
                )

                report = await async_get_config_entry_diagnostics(hass, entry)
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()
    finally:
        unsubscribe()
    return ids, changed, report


SWAP = "sensor.bosch_buderus_heating_brine_swap"
# The entity IDs of now (a new installation) per language and heat source.
IDS = {
    "en": {
        (INFLOW, "hs1"): "sensor.heating_heat_generator_1_brine_inlet_temperature",
        (OUTFLOW, "hs1"): "sensor.heating_heat_generator_1_brine_outlet_temperature",
        (INFLOW, "hs2"): "sensor.heating_heat_generator_2_brine_inlet_temperature",
        (OUTFLOW, "hs2"): "sensor.heating_heat_generator_2_brine_outlet_temperature",
    },
    "de": {
        (INFLOW, "hs1"): "sensor.heating_warmeerzeuger_1_sole_eintrittstemperatur",
        (OUTFLOW, "hs1"): "sensor.heating_warmeerzeuger_1_sole_austrittstemperatur",
        (INFLOW, "hs2"): "sensor.heating_warmeerzeuger_2_sole_eintrittstemperatur",
        (OUTFLOW, "hs2"): "sensor.heating_warmeerzeuger_2_sole_austrittstemperatur",
    },
}
LANGUAGES = sorted(
    {
        "en",
        *(
            path.stem
            for path in (
                Path(__file__).parents[1]
                / "custom_components"
                / "bosch_buderus_heating"
                / "i18n"
            ).glob("*.json")
        ),
    }
)


def _registry_entry(hass: HomeAssistant, unique_id: str) -> er.RegistryEntry:
    registry = er.async_get(hass)
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
    assert entity_id is not None, unique_id
    item = registry.async_get(entity_id)
    assert item is not None
    return item


def _name(registry: er.EntityRegistry, unique_id: str, name: str) -> None:
    """Register the name as a version does: the shown name and, on the
    versions with entity name parts, the name the entity ID is made of."""
    names: dict[str, Any] = {"original_name": name}
    entity_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
    if entity_id is not None and hasattr(
        registry.async_get(entity_id), "object_id_base"
    ):
        names["object_id_base"] = name
    registry.async_get_or_create("sensor", DOMAIN, unique_id, **names)


def _set(hass: HomeAssistant, rows: dict[str, tuple[str, str | None]]) -> None:
    """Entity IDs (and registered names) on the entries of a real start; each
    keeps its registry entry."""
    registry = er.async_get(hass)
    for unique_id in rows:
        item = _registry_entry(hass, unique_id)
        registry.async_update_entity(
            item.entity_id, new_entity_id=f"sensor.moving_{item.id}"
        )
    for unique_id, (entity_id, name) in rows.items():
        item = _registry_entry(hass, unique_id)
        registry.async_update_entity(item.entity_id, new_entity_id=entity_id)
        if name is not None:
            _name(registry, unique_id, name)


def _without_markers(hass: HomeAssistant, keys: Any) -> None:
    """No marker, as a version from before left the entries (the start of the
    new installation the state is made from marked them as now)."""
    registry = er.async_get(hass)
    for key in keys:
        registry.async_update_entity_options(
            _registry_entry(hass, key).entity_id, MARKER, None
        )


def _as_before(hass: HomeAssistant, *sources: str) -> None:
    """The entity IDs and names of 0.9.6-beta.1: each brine temperature with
    the entity ID and the name the other one has now, without a marker."""
    rows: dict[str, tuple[str, str | None]] = {}
    for source in sources:
        inflow = _registry_entry(hass, _key(INFLOW, source))
        outflow = _registry_entry(hass, _key(OUTFLOW, source))
        rows[inflow.unique_id] = (outflow.entity_id, outflow.original_name)
        rows[outflow.unique_id] = (inflow.entity_id, inflow.original_name)
    _set(hass, rows)
    _without_markers(hass, rows)


def _kept(hass: HomeAssistant, keys: Any) -> dict[str, tuple[Any, ...]]:
    """What stays of each registry entry: its ID, unique ID, capabilities
    (state class) and unit."""
    return {
        key: (item.id, item.unique_id, item.capabilities, item.unit_of_measurement)
        for key in keys
        for item in (_registry_entry(hass, key),)
    }


def _outcomes(hass: HomeAssistant, entry: Any) -> dict[str, Any]:
    return {
        item.unique_id: item.options.get(MARKER)
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
        if item.domain == "sensor" and ":brineCircuit:collector" in item.unique_id
    }


def _gateway_report(report: dict[str, Any]) -> dict[str, Any]:
    (gateway,) = report["gateways"]
    return gateway


# --- the names and the spread ---------------------------------------------------


def test_the_brine_names_follow_the_apps_in_every_language():
    """I201-02: collectorInflowTemp is the brine inlet, collectorOutflowTemp
    the brine outlet, in English, in German and in every other language (the
    translation of the English name); in each language the two names differ
    and neither is part of the other, so the swap tells them apart."""
    assert resource_name(_path(INFLOW), language="en") == "Brine inlet temperature"
    assert resource_name(_path(OUTFLOW), language="en") == "Brine outlet temperature"
    assert resource_name(_path(INFLOW), language="de") == "Sole-Eintrittstemperatur"
    assert resource_name(_path(OUTFLOW), language="de") == "Sole-Austrittstemperatur"
    assert len(LANGUAGES) > 10
    for language in LANGUAGES:
        inlet = resource_name(_path(INFLOW, "hs2"), language=language)
        outlet = resource_name(_path(OUTFLOW, "hs2"), language=language)
        assert inlet == localize(
            language, "Sole-Eintrittstemperatur", "Brine inlet temperature"
        ), language
        assert outlet == localize(
            language, "Sole-Austrittstemperatur", "Brine outlet temperature"
        ), language
        assert inlet not in outlet and outlet not in inlet, language


# --- the entity IDs of an installation from before -------------------------------


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("language", ["en", "de"])
async def test_the_entity_ids_of_the_old_names_swap_once(hass, freezer, language):
    """I201-03: a new installation gets the entity IDs of the names of now
    and the marker "current" (I201-18). An installation from before (entity
    IDs and names of 0.9.6-beta.1) gets them swapped once at the next start,
    over a free
    entity ID in between; the registry entries stay (registry ID, unique ID,
    state class and unit), the names are the ones of now, both carry the
    marker and the diagnostics say "swapped". The start after changes
    nothing."""
    hass.config.language = language
    inlet, outlet = IDS[language][INFLOW, "hs1"], IDS[language][OUTFLOW, "hs1"]
    entry = _entry(hass, freezer)
    ids, changed, _ = await _start(hass, entry)
    assert (ids[_key(INFLOW)], ids[_key(OUTFLOW)], changed) == (inlet, outlet, [])
    assert _outcomes(hass, entry) == {
        _key(INFLOW): {"outcome": CURRENT},
        _key(OUTFLOW): {"outcome": CURRENT},
    }
    names = {key: _registry_entry(hass, key).original_name for key in ids}
    _as_before(hass, "hs1")
    assert _ids(hass, entry) == {_key(INFLOW): outlet, _key(OUTFLOW): inlet}
    kept = _kept(hass, ids)
    ids, changed, report = await _start(hass, entry, diagnostics=True)
    assert ids == {_key(INFLOW): inlet, _key(OUTFLOW): outlet}
    assert changed == [
        f"{outlet} -> {SWAP}",
        f"{inlet} -> {outlet}",
        f"{SWAP} -> {inlet}",
    ]
    assert _kept(hass, ids) == kept
    assert kept[_key(INFLOW)][2] == {"state_class": "measurement"}
    assert kept[_key(INFLOW)][3] == "°C"
    assert {key: _registry_entry(hass, key).original_name for key in ids} == names
    assert _outcomes(hass, entry) == {
        _key(INFLOW): {"outcome": SWAPPED},
        _key(OUTFLOW): {"outcome": SWAPPED},
    }
    assert _gateway_report(report).get("brine_entity_ids") == {"hs1": SWAPPED}
    again, changed, _ = await _start(hass, entry)
    assert (again, changed) == (ids, [])


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_an_entity_id_set_in_home_assistant_keeps_both(hass, freezer):
    """I201-04: one of the two entity IDs was set in Home Assistant: neither
    moves (the other keeps the entity ID of its old name); the diagnostics
    say so, and a later start still changes nothing."""
    inlet, outlet = IDS["en"][INFLOW, "hs1"], IDS["en"][OUTFLOW, "hs1"]
    entry = _entry(hass, freezer)
    await _start(hass, entry)
    _as_before(hass, "hs1")
    _set(hass, {_key(OUTFLOW): ("sensor.my_brine", None)})
    ids, changed, report = await _start(hass, entry, diagnostics=True)
    assert ids == {_key(INFLOW): outlet, _key(OUTFLOW): "sensor.my_brine"}
    assert changed == []
    assert _outcomes(hass, entry) == {
        _key(INFLOW): {"outcome": KEPT_NOT_GIVEN},
        _key(OUTFLOW): {"outcome": KEPT_NOT_GIVEN},
    }
    assert _gateway_report(report).get("brine_entity_ids") == {"hs1": KEPT_NOT_GIVEN}
    # The user sets the other one back: it was looked at, nothing moves.
    _set(hass, {_key(OUTFLOW): (inlet, None)})
    again, changed, _ = await _start(hass, entry)
    assert (again, changed) == ({_key(INFLOW): outlet, _key(OUTFLOW): inlet}, [])


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_each_heat_source_swaps_on_its_own(hass, freezer):
    """I201-05: two heat sources: the pair of hs1 swaps, the pair of hs2,
    where one entity ID was set in Home Assistant, stays."""
    hs1 = (IDS["en"][INFLOW, "hs1"], IDS["en"][OUTFLOW, "hs1"])
    hs2 = (IDS["en"][INFLOW, "hs2"], IDS["en"][OUTFLOW, "hs2"])
    cloud = _cloud(("hs1", "hs2"))
    entry = _entry(hass, freezer)
    ids, _, _ = await _start(hass, entry, cloud)
    assert ids == {
        _key(INFLOW): hs1[0],
        _key(OUTFLOW): hs1[1],
        _key(INFLOW, "hs2"): hs2[0],
        _key(OUTFLOW, "hs2"): hs2[1],
    }
    _as_before(hass, "hs1", "hs2")
    _set(hass, {_key(INFLOW, "hs2"): ("sensor.brine_two", None)})
    ids, _, report = await _start(hass, entry, _cloud(("hs1", "hs2")), diagnostics=True)
    assert ids == {
        _key(INFLOW): hs1[0],
        _key(OUTFLOW): hs1[1],
        _key(INFLOW, "hs2"): "sensor.brine_two",
        _key(OUTFLOW, "hs2"): hs2[0],
    }
    assert _gateway_report(report).get("brine_entity_ids") == {
        "hs1": SWAPPED,
        "hs2": KEPT_NOT_GIVEN,
    }


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("taken", [False, True])
async def test_alone_it_moves_to_the_entity_id_of_its_new_name(hass, freezer, taken):
    """I201-06: only the inlet is registered: it moves to the entity ID of
    its new name while that is free; taken by another entity, it stays."""
    inlet, outlet = IDS["en"][INFLOW, "hs1"], IDS["en"][OUTFLOW, "hs1"]
    entry = _entry(hass, freezer)
    ids, _, _ = await _start(hass, entry, _cloud(leaves=(INFLOW,)))
    assert ids == {_key(INFLOW): inlet}
    old = resource_name(_path(OUTFLOW), language="en")
    _set(hass, {_key(INFLOW): (outlet, f"Heat generator 1 \N{EN DASH} {old}")})
    _without_markers(hass, [_key(INFLOW)])
    if taken:
        er.async_get(hass).async_get_or_create(
            "sensor", "other", "x", suggested_object_id=inlet.split(".", 1)[1]
        )
    ids, changed, _ = await _start(hass, entry, _cloud(leaves=(INFLOW,)))
    if taken:
        assert (ids, changed) == ({_key(INFLOW): outlet}, [])
        assert _outcomes(hass, entry) == {_key(INFLOW): {"outcome": KEPT_TAKEN}}
    else:
        assert (ids, changed) == ({_key(INFLOW): inlet}, [f"{outlet} -> {inlet}"])
        assert _outcomes(hass, entry) == {_key(INFLOW): {"outcome": MOVED}}


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_removed_and_added_again_under_the_old_code_swaps_once(hass, freezer):
    """I201-12: the two entries of an installation from before were removed
    (under a version from before: no marker). The next start adds them
    again: Home Assistant gives back the entity IDs of before (and their
    options), now with the names of now, so the swap has nothing to look at
    in that start. The start after swaps them exactly once, over the entity
    ID in between, with the marker and the diagnostics; then nothing more."""
    inlet, outlet = IDS["en"][INFLOW, "hs1"], IDS["en"][OUTFLOW, "hs1"]
    entry = _entry(hass, freezer)
    await _start(hass, entry)
    _as_before(hass, "hs1")
    registry = er.async_get(hass)
    for key in (_key(INFLOW), _key(OUTFLOW)):
        registry.async_remove(_registry_entry(hass, key).entity_id)
    ids, changed, _ = await _start(hass, entry)
    assert (ids, changed) == ({_key(INFLOW): outlet, _key(OUTFLOW): inlet}, [])
    assert _registry_entry(hass, _key(INFLOW)).original_name.endswith(
        "Brine inlet temperature"
    )
    assert _outcomes(hass, entry) == {_key(INFLOW): None, _key(OUTFLOW): None}
    ids, changed, report = await _start(hass, entry, diagnostics=True)
    assert ids == {_key(INFLOW): inlet, _key(OUTFLOW): outlet}
    assert changed == [
        f"{outlet} -> {SWAP}",
        f"{inlet} -> {outlet}",
        f"{SWAP} -> {inlet}",
    ]
    assert _outcomes(hass, entry) == {
        _key(INFLOW): {"outcome": SWAPPED},
        _key(OUTFLOW): {"outcome": SWAPPED},
    }
    assert _gateway_report(report).get("brine_entity_ids") == {"hs1": SWAPPED}
    again, changed, _ = await _start(hass, entry)
    assert (again, changed) == (ids, [])


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_set_the_other_way_round_by_hand_after_a_new_installation(hass, freezer):
    """I201-18: a new installation marks its brine temperatures as now while
    Home Assistant registers them, already at the first start. The user then
    sets the two entity IDs the other way round (to keep old dashboards):
    the next starts leave them so, and the diagnostics say "current"."""
    inlet, outlet = IDS["en"][INFLOW, "hs1"], IDS["en"][OUTFLOW, "hs1"]
    entry = _entry(hass, freezer)
    ids, _, _ = await _start(hass, entry)
    assert ids == {_key(INFLOW): inlet, _key(OUTFLOW): outlet}
    assert _outcomes(hass, entry) == {
        _key(INFLOW): {"outcome": CURRENT},
        _key(OUTFLOW): {"outcome": CURRENT},
    }
    _set(hass, {_key(INFLOW): (outlet, None), _key(OUTFLOW): (inlet, None)})
    for _ in range(2):
        ids, changed, report = await _start(hass, entry, diagnostics=True)
        assert (ids, changed) == ({_key(INFLOW): outlet, _key(OUTFLOW): inlet}, [])
        assert _gateway_report(report).get("brine_entity_ids") == {"hs1": CURRENT}


# --- the swap itself (registry only) ---------------------------------------------

GW = "gateway-one"
OLD_IN = "sensor.heating_heat_generator_1_brine_inlet_temperature"
OLD_OUT = "sensor.heating_heat_generator_1_brine_outlet_temperature"


def _plain_entry(hass: HomeAssistant) -> tuple[MockConfigEntry, dr.DeviceEntry]:
    entry = MockConfigEntry(domain=DOMAIN, entry_id="entry-i201")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, GW)}, name="Heating"
    )
    return entry, device


def _register(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    device: dr.DeviceEntry,
    leaf: str,
    entity_id: str,
    name: str,
    source: str = "hs1",
    unique_suffix: str = "",
    local_only: bool = False,
) -> str:
    """A brine temperature as a version registered it: its name and the
    entity ID (made of the device name and the name, or set)."""
    registry = er.async_get(hass)
    unique_id = _key(leaf, source) + unique_suffix
    if local_only:
        unique_id = unique_id.replace(f"{GW}:", f"{GW}:local_only:", 1)
    item = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        unique_id,
        config_entry=entry,
        device_id=device.id,
        has_entity_name=True,
        original_name=name,
        suggested_object_id=entity_id.split(".", 1)[1],
    )
    if hasattr(item, "object_id_base"):
        registry.async_get_or_create("sensor", DOMAIN, unique_id, object_id_base=name)
    if item.entity_id != entity_id:
        registry.async_update_entity(item.entity_id, new_entity_id=entity_id)
    return unique_id


def _before(hass: HomeAssistant, *, inflow: str = OLD_OUT, outflow: str = OLD_IN):
    """The pair of hs1 as 0.9.6-beta.1 registered it (crossed names)."""
    entry, device = _plain_entry(hass)
    _register(
        hass,
        entry,
        device,
        INFLOW,
        inflow,
        "Heat generator 1 \N{EN DASH} Brine outlet temperature",
    )
    _register(
        hass,
        entry,
        device,
        OUTFLOW,
        outflow,
        "Heat generator 1 \N{EN DASH} Brine inlet temperature",
    )
    return entry, device


def _entity_ids(hass: HomeAssistant) -> dict[str, str]:
    registry = er.async_get(hass)
    return {
        key: registry.async_get_entity_id("sensor", DOMAIN, key) or ""
        for key in (_key(INFLOW), _key(OUTFLOW))
    }


async def test_the_swap_never_takes_an_entity_id_twice(hass):
    """I201-07: kept states of entities not added yet move with their entries
    (as while Home Assistant runs); a taken entity ID in between is passed
    over. A state an entity shows at one of them keeps both; so do two
    entity IDs with different numbers of Home Assistant."""
    _before(hass)
    registry = er.async_get(hass)
    for key in (_key(INFLOW), _key(OUTFLOW)):
        _registry_entry(hass, key).write_unavailable_state(hass)
    registry.async_get_or_create("sensor", "other", "y", suggested_object_id=SWAP[7:])
    assert swap_for_gateway(hass, GW) == {"hs1": SWAPPED}
    assert _entity_ids(hass) == {_key(INFLOW): OLD_IN, _key(OUTFLOW): OLD_OUT}
    assert registry.async_get(SWAP) is not None  # the other entity keeps it
    assert registry.async_get(f"{SWAP}_2") is None
    for entity_id in (OLD_IN, OLD_OUT):
        state = hass.states.get(entity_id)
        assert state is not None and state.attributes.get("restored") is True


async def test_a_shown_state_keeps_both(hass, caplog):
    """I201-07: an entity shows a state at the outlet's entity ID: nothing
    moves (taken), without trying (no warning)."""
    _before(hass)
    hass.states.async_set(OLD_OUT, "4.5")
    assert swap_for_gateway(hass, GW) == {"hs1": KEPT_TAKEN}
    assert _entity_ids(hass) == {_key(INFLOW): OLD_OUT, _key(OUTFLOW): OLD_IN}
    assert not [record for record in caplog.records if record.levelname == "WARNING"]


async def test_other_numbers_keep_both(hass):
    """I201-07: Home Assistant numbered one of the two ("_2", another
    gateway had it first) and not the other: not a pair as it gave them."""
    _before(hass, inflow=OLD_OUT + "_2")
    assert swap_for_gateway(hass, GW) == {"hs1": KEPT_NOT_GIVEN}
    assert _entity_ids(hass) == {_key(INFLOW): OLD_OUT + "_2", _key(OUTFLOW): OLD_IN}


async def test_the_same_number_swaps(hass):
    """I201-07: both numbered alike ("_2"): they swap and keep the number."""
    _before(hass, inflow=OLD_OUT + "_2", outflow=OLD_IN + "_2")
    assert swap_for_gateway(hass, GW) == {"hs1": SWAPPED}
    assert _entity_ids(hass) == {
        _key(INFLOW): OLD_IN + "_2",
        _key(OUTFLOW): OLD_OUT + "_2",
    }


async def test_only_once_also_after_a_downgrade(hass):
    """I201-08: once looked at, a pair is never looked at again: after a
    downgrade the released version registers the old names again; the user
    had set the old entity IDs again: nothing swaps a second time. A new
    installation (names of now) gets no marker."""
    _before(hass)
    assert swap_for_gateway(hass, GW) == {"hs1": SWAPPED}
    registry = er.async_get(hass)
    # Back to the entity IDs and the names of before, the markers stay.
    registry.async_update_entity(OLD_IN, new_entity_id="sensor.moving")
    registry.async_update_entity(OLD_OUT, new_entity_id=OLD_IN)
    registry.async_update_entity("sensor.moving", new_entity_id=OLD_OUT)
    _name(
        registry, _key(INFLOW), "Heat generator 1 \N{EN DASH} Brine outlet temperature"
    )
    _name(
        registry, _key(OUTFLOW), "Heat generator 1 \N{EN DASH} Brine inlet temperature"
    )
    assert swap_for_gateway(hass, GW) == {}
    assert _entity_ids(hass) == {_key(INFLOW): OLD_OUT, _key(OUTFLOW): OLD_IN}


async def test_a_new_installation_is_marked_as_now(hass):
    """I201-18: registered with the names of now and the entity IDs Home
    Assistant gave to them: nothing moves, both get the marker "current";
    entity IDs set the other way round by hand later are never swapped back.
    With entity IDs set in Home Assistant there is nothing to look at (no
    marker)."""
    entry, device = _plain_entry(hass)
    _register(
        hass,
        entry,
        device,
        INFLOW,
        OLD_IN,
        "Heat generator 1 \N{EN DASH} Brine inlet temperature",
    )
    _register(
        hass,
        entry,
        device,
        OUTFLOW,
        OLD_OUT,
        "Heat generator 1 \N{EN DASH} Brine outlet temperature",
    )
    assert swap_for_gateway(hass, GW) == {"hs1": CURRENT}
    assert _markers(hass) == {
        _key(INFLOW): {"outcome": CURRENT},
        _key(OUTFLOW): {"outcome": CURRENT},
    }
    assert _report(hass) == {"hs1": CURRENT}
    registry = er.async_get(hass)
    registry.async_update_entity(OLD_IN, new_entity_id="sensor.moving")
    registry.async_update_entity(OLD_OUT, new_entity_id=OLD_IN)
    registry.async_update_entity("sensor.moving", new_entity_id=OLD_OUT)
    assert swap_for_gateway(hass, GW) == {}
    assert _entity_ids(hass) == {_key(INFLOW): OLD_OUT, _key(OUTFLOW): OLD_IN}


async def test_a_new_entry_next_to_a_crossed_partner_is_not_marked(hass):
    """I201-23: the inlet came back with its crossed entity ID of before
    (removed and added again under a version from before) and no marker; the
    outlet is registered new, with its name of now and the entity ID Home
    Assistant gives to it (numbered, the inlet has the plain one). Marking
    new entries as now leaves both, so the pair is still looked at."""
    entry, device = _plain_entry(hass)
    _register(
        hass,
        entry,
        device,
        INFLOW,
        OLD_OUT,
        "Heat generator 1 \N{EN DASH} Brine inlet temperature",
    )
    _register(
        hass,
        entry,
        device,
        OUTFLOW,
        OLD_OUT + "_2",
        "Heat generator 1 \N{EN DASH} Brine outlet temperature",
    )
    mark_current(hass, f"{GW}:")
    assert _markers(hass) == {_key(INFLOW): None, _key(OUTFLOW): None}
    assert swap_for_gateway(hass, GW) == {"hs1": KEPT_NOT_GIVEN}


async def test_the_names_of_now_with_entity_ids_set_by_hand_get_no_marker(hass):
    """I201-18: the names of now, the entity IDs set in Home Assistant:
    nothing to look at, no marker."""
    entry, device = _plain_entry(hass)
    for leaf, name in ((INFLOW, "inlet"), (OUTFLOW, "outlet")):
        _register(
            hass,
            entry,
            device,
            leaf,
            f"sensor.my_brine_{name}",
            f"Heat generator 1 \N{EN DASH} Brine {name} temperature",
        )
    assert swap_for_gateway(hass, GW) == {}
    assert all(
        MARKER not in item.options for item in er.async_get(hass).entities.values()
    )


async def test_both_set_by_hand_with_the_old_names_get_the_marker(hass):
    """I201-19: both entity IDs set in Home Assistant, registered with the old
    names (by a version from before): nothing moves; both get the marker
    kept_not_given and the diagnostics say so."""
    _before(hass, inflow="sensor.my_brine_a", outflow="sensor.my_brine_b")
    assert swap_for_gateway(hass, GW) == {"hs1": KEPT_NOT_GIVEN}
    assert _entity_ids(hass) == {
        _key(INFLOW): "sensor.my_brine_a",
        _key(OUTFLOW): "sensor.my_brine_b",
    }
    assert _markers(hass) == {
        _key(INFLOW): {"outcome": KEPT_NOT_GIVEN},
        _key(OUTFLOW): {"outcome": KEPT_NOT_GIVEN},
    }
    assert _report(hass) == {"hs1": KEPT_NOT_GIVEN}


async def test_each_source_of_a_pair_and_the_local_readings_swap_too(hass):
    """I201-07: the sensors of each source of a paired reading and the
    local-only readings swap like the readings."""
    entry, device = _plain_entry(hass)
    for kind, extra in (("source", " (local)"), ("local_only", "")):
        suffix = ":source_local" if kind == "source" else ""
        for leaf, now, before in (
            (INFLOW, OLD_IN, "outlet"),
            (OUTFLOW, OLD_OUT, "inlet"),
        ):
            _register(
                hass,
                entry,
                device,
                leaf,
                (OLD_OUT if leaf == INFLOW else OLD_IN) + ("_local" if suffix else ""),
                f"Heat generator 1 \N{EN DASH} Brine {before} temperature{extra}",
                unique_suffix=suffix,
                local_only=kind == "local_only",
            )
            del now
    assert swap_for_gateway(hass, GW) == {
        "hs1:source_local": SWAPPED,
        "local_only:hs1": SWAPPED,
    }
    registry = er.async_get(hass)
    assert registry.async_get_entity_id(
        "sensor", DOMAIN, _key(INFLOW) + ":source_local"
    ) == (OLD_IN + "_local")
    assert (
        registry.async_get_entity_id(
            "sensor", DOMAIN, f"{GW}:local_only:heatSources:hs1:brineCircuit:{INFLOW}"
        )
        == OLD_IN
    )


def _report(hass: HomeAssistant) -> dict[str, str]:
    coordinator = SimpleNamespace(hass=hass, gateway=SimpleNamespace(gateway_id=GW))
    return brine_entity_id_diagnostics(coordinator)  # type: ignore[arg-type]


def _markers(hass: HomeAssistant) -> dict[str, Any]:
    registry = er.async_get(hass)
    return {
        key: _registry_entry(hass, key).options.get(MARKER)
        for key in (_key(INFLOW), _key(OUTFLOW))
        if registry.async_get_entity_id("sensor", DOMAIN, key)
    }


async def test_a_device_renamed_with_one_entity_id_keeps_both(hass):
    """I201-14: the device was renamed in Home Assistant and only the entity
    ID of the inlet was renamed with it: both are entity IDs Home Assistant
    gave, with the same number but other parts in front, so not a pair as it
    gave them; both stay, with the marker and the diagnostics."""
    _, device = _before(hass)
    dr.async_get(hass).async_update_device(device.id, name_by_user="Ground source")
    renamed = "sensor.ground_source_heat_generator_1_brine_outlet_temperature"
    er.async_get(hass).async_update_entity(OLD_OUT, new_entity_id=renamed)
    assert swap_for_gateway(hass, GW) == {"hs1": KEPT_NOT_GIVEN}
    assert _entity_ids(hass) == {_key(INFLOW): renamed, _key(OUTFLOW): OLD_IN}
    assert _markers(hass) == {
        _key(INFLOW): {"outcome": KEPT_NOT_GIVEN},
        _key(OUTFLOW): {"outcome": KEPT_NOT_GIVEN},
    }
    assert _report(hass) == {"hs1": KEPT_NOT_GIVEN}


async def test_a_mixed_pair_keeps_both(hass):
    """I201-14: the inlet registered with its old name and the entity ID of
    it, the outlet already with its new name and the entity ID Home
    Assistant gave to that (numbered, the inlet had it): both stay, with the
    marker and the diagnostics."""
    entry, device = _plain_entry(hass)
    _register(
        hass,
        entry,
        device,
        INFLOW,
        OLD_OUT,
        "Heat generator 1 \N{EN DASH} Brine outlet temperature",
    )
    _register(
        hass,
        entry,
        device,
        OUTFLOW,
        OLD_OUT + "_2",
        "Heat generator 1 \N{EN DASH} Brine outlet temperature",
    )
    assert swap_for_gateway(hass, GW) == {"hs1": KEPT_NOT_GIVEN}
    assert _entity_ids(hass) == {_key(INFLOW): OLD_OUT, _key(OUTFLOW): OLD_OUT + "_2"}
    assert _markers(hass) == {
        _key(INFLOW): {"outcome": KEPT_NOT_GIVEN},
        _key(OUTFLOW): {"outcome": KEPT_NOT_GIVEN},
    }
    assert _report(hass) == {"hs1": KEPT_NOT_GIVEN}


async def test_the_old_names_of_another_language_swap_too(hass):
    """I201-13: the version from before ran with English, Home Assistant is
    on German now: the old names are found in every language, so the pair
    swaps (the entity IDs stay English)."""
    hass.config.language = "de"
    _before(hass)
    assert swap_for_gateway(hass, GW) == {"hs1": SWAPPED}
    assert _entity_ids(hass) == {_key(INFLOW): OLD_IN, _key(OUTFLOW): OLD_OUT}
    assert _report(hass) == {"hs1": SWAPPED}


@pytest.mark.parametrize("registered", ["earlier", "later"])
async def test_the_earlier_swedish_names_swap_too(hass, registered):
    """I201-13: Swedish had other names up to 0.9.3-beta.6; their entity IDs
    swap as well, registered still with those names (an update straight
    from then) or with the names of a later version (the entity IDs of the
    earlier ones stay)."""
    hass.config.language = "sv"
    inlet, outlet = "Köldbärare inloppstemperatur", "Köldbärare utloppstemperatur"
    later = {
        INFLOW: localize("sv", "", "Brine outlet temperature"),
        OUTFLOW: localize("sv", "", "Brine inlet temperature"),
    }
    assert later == {
        INFLOW: "Utloppstemperatur köldbärare",
        OUTFLOW: "Inloppstemperatur köldbärare",
    }
    entry, device = _plain_entry(hass)
    ids = {
        INFLOW: "sensor.heating_varmekalla_1_koldbarare_utloppstemperatur",
        OUTFLOW: "sensor.heating_varmekalla_1_koldbarare_inloppstemperatur",
    }
    for leaf, earlier in ((INFLOW, outlet), (OUTFLOW, inlet)):
        name = earlier if registered == "earlier" else later[leaf]
        _register(hass, entry, device, leaf, ids[leaf], f"Värmekälla 1 {name}")
    assert swap_for_gateway(hass, GW) == {"hs1": SWAPPED}
    assert _entity_ids(hass) == {_key(INFLOW): ids[OUTFLOW], _key(OUTFLOW): ids[INFLOW]}


async def test_names_of_no_version_keep_both_with_the_marker(hass):
    """I201-13: registered with names no version had (in no language): not
    looked at as old or new names; both stay, with the marker and the
    diagnostics."""
    entry, device = _plain_entry(hass)
    for leaf, word in ((INFLOW, "A"), (OUTFLOW, "B")):
        _register(
            hass,
            entry,
            device,
            leaf,
            f"sensor.heating_brine_temperature_{word.lower()}",
            f"Brine temperature {word}",
        )
    assert swap_for_gateway(hass, GW) == {"hs1": KEPT_NOT_GIVEN}
    assert _markers(hass) == {
        _key(INFLOW): {"outcome": KEPT_NOT_GIVEN},
        _key(OUTFLOW): {"outcome": KEPT_NOT_GIVEN},
    }
    assert _report(hass) == {"hs1": KEPT_NOT_GIVEN}


def test_the_round_of_the_names_of_0_9_3_leaves_the_brine_temperatures():
    """I201-09: the entity IDs of the brine temperatures follow only the
    swap (``brine_entity_ids``): the round of 0.9.3 (X114) leaves them,
    cloud, local-only and each source; other brine readings stay in it."""
    for unique_id in (
        _key(INFLOW),
        _key(OUTFLOW, "hs2"),
        f"{GW}:local_only:heatSources:hs1:brineCircuit:{INFLOW}",
        _key(OUTFLOW) + ":source_cloud",
    ):
        item = SimpleNamespace(domain="sensor", unique_id=unique_id)
        assert entity_id_names._named_reading(item, "en"), unique_id  # type: ignore[arg-type]
    item = SimpleNamespace(
        domain="sensor",
        unique_id=f"{GW}:heatSources:hs1:brineCircuit:calculated_brine_spread",
    )
    assert not entity_id_names._named_reading(item, "en")  # type: ignore[arg-type]


async def test_history_and_statistics_stay_with_each_reading(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    hass,
    freezer,
):
    """I201-10: Home Assistant's recorder moves the history and the
    statistics of each brine temperature with its registry entry: after the
    swap the inlet's entity ID has the inlet's (warm) states and statistics,
    the outlet's the cold ones; nothing is lost or mixed."""
    from datetime import UTC, datetime, timedelta

    from homeassistant.components.recorder.history import get_significant_states
    from homeassistant.components.recorder.statistics import (
        get_last_short_term_statistics,
    )
    from homeassistant.setup import async_setup_component

    from tests.ha_recorder_helpers import (
        async_wait_recording_done,
        do_adhoc_statistics,
        get_start_time,
    )

    start = get_start_time(datetime.now(UTC)) + timedelta(minutes=5)
    freezer.move_to(start)
    assert await async_setup_component(hass, "sensor", {})
    _before(hass)
    attributes = {"state_class": "measurement", "unit_of_measurement": "°C"}
    # Before the update the inlet (warm) shows under the outlet's entity ID.
    for minute, (warm, cold) in enumerate(((4.5, 1.7), (4.6, 1.8)), 1):
        freezer.move_to(start + timedelta(minutes=minute))
        hass.states.async_set(OLD_OUT, str(warm), attributes)
        hass.states.async_set(OLD_IN, str(cold), attributes)
        await async_wait_recording_done(hass)
    freezer.move_to(start + timedelta(minutes=5))
    do_adhoc_statistics(hass, start=start)
    await async_wait_recording_done(hass)
    # Stopped: the entities are not added yet when the swap runs.
    hass.states.async_remove(OLD_OUT)
    hass.states.async_remove(OLD_IN)
    assert swap_for_gateway(hass, GW) == {"hs1": SWAPPED}
    await async_wait_recording_done(hass)
    history = await recorder_mock.async_add_executor_job(
        get_significant_states, hass, start, None, [OLD_IN, OLD_OUT]
    )
    shown = {
        entity_id: [state.state for state in states if state.state not in ("", None)]
        for entity_id, states in history.items()
    }
    assert shown == {OLD_IN: ["4.5", "4.6"], OLD_OUT: ["1.7", "1.8"]}
    # Time-weighted: one minute the first value, three minutes the second.
    for entity_id, mean in ((OLD_IN, 4.575), (OLD_OUT, 1.775)):
        rows = await recorder_mock.async_add_executor_job(
            get_last_short_term_statistics, hass, 1, entity_id, False, {"mean"}
        )
        assert [row["mean"] for row in rows[entity_id]] == [pytest.approx(mean)]
    assert not await recorder_mock.async_add_executor_job(
        get_last_short_term_statistics, hass, 1, SWAP, False, {"mean"}
    )


# --- the released code after the swap (downgrade) --------------------------------

PUMP_IN = "sensor.heating_heat_pump_brine_inlet_temperature"
PUMP_OUT = "sensor.heating_heat_pump_brine_outlet_temperature"


def _with_old_brine_rows(case: dict[str, Any]) -> dict[str, Any]:
    """The case of a tag with the two brine temperatures of its plant's
    device as 0.9.6-beta.1 registered them: crossed names, the entity IDs
    Home Assistant gave to them."""
    case = copy.deepcopy(case)
    (stored,) = case["entries"]
    registry = case["storage"]["core.entity_registry"]["data"]["entities"]
    (device,) = [
        row
        for row in case["storage"]["core.device_registry"]["data"]["devices"]
        if [DOMAIN, "gateway-one"] in row["identifiers"]
    ]
    template = next(row for row in registry if row["platform"] == DOMAIN)
    for leaf, entity_id, word in (
        (INFLOW, PUMP_OUT, "outlet"),
        (OUTFLOW, PUMP_IN, "inlet"),
    ):
        name = f"Heat pump \N{EN DASH} Brine {word} temperature"
        registry.append(
            {
                **template,
                "capabilities": {"state_class": "measurement"},
                "config_entry_id": stored["entry_id"],
                "device_id": device["id"],
                "disabled_by": None,
                "entity_category": None,
                "entity_id": entity_id,
                "has_entity_name": True,
                "id": f"i201{leaf.lower()}",
                "name": None,
                "object_id_base": name,
                "options": {"sensor": {"suggested_display_precision": 1}},
                "original_device_class": "temperature",
                "original_name": name,
                "translation_key": None,
                "unique_id": _key(leaf),
                "unit_of_measurement": "°C",
            }
        )
    return case


def _brine_rows(dump: dict[str, Any]) -> dict[str, tuple[str, Any]]:
    return {
        row["unique_id"]: (row["entity_id"], row["options"].get(MARKER))
        for row in dump["storage"]["core.entity_registry"]["data"]["entities"]
        if ":brineCircuit:collector" in row["unique_id"]
    }


@pytest.mark.old_code_process
@pytest.mark.timeout(900)
@pytest.mark.parametrize("tag", TAGS)
async def test_the_released_code_keeps_the_swapped_entity_ids(
    hass, enable_custom_integrations, hass_storage, request, caplog, freezer, tag
):
    """I201-11: downgrade after the swap. The current code swaps the entity
    IDs of a case of the tag (its plant with the brine temperatures as
    0.9.6-beta.1 registered them) and marks both; the released code of the
    tag (v0.9.5, v0.9.6-beta.1) then loads what it wrote in a process of its
    own: the entry loads without a new warning, the entry's version and minor
    version stay, and the brine temperatures keep the swapped entity IDs and
    their markers (it neither reads nor removes them)."""
    require_tree(tag)
    case = _with_old_brine_rows(load_fixture(tag, "A"))
    freezer.move_to(DOWNGRADE_FROZEN)
    prepare_storage(hass_storage, case)
    current = await replay(hass, hass_storage, case, request, caplog)
    assert current["state"] == "loaded", current["warnings"]
    swapped = {
        _key(INFLOW): (PUMP_IN, {"outcome": SWAPPED}),
        _key(OUTFLOW): (PUMP_OUT, {"outcome": SWAPPED}),
    }
    assert _brine_rows(current["dump"]) == swapped
    (written,) = current["dump"]["entries"]
    assert (written["version"], written["minor_version"]) == (
        case["entries"][0]["version"],
        case["entries"][0]["minor_version"],
    )
    old = (
        await hass.async_add_executor_job(old_replay, tag, {"I201": current["dump"]})
    )["I201"]
    assert old["state"] == "loaded", old["warnings"]
    assert set(old["warnings"]) <= set(current["warnings"]), old["warnings"]
    assert _brine_rows(old["dump"]) == swapped
    (reread,) = old["dump"]["entries"]
    for field in ("version", "minor_version", "data", "options"):
        assert reread[field] == written[field], field
