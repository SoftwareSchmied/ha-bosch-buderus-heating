"""Chaos: migrations of entity IDs, the registry and the stored configuration.

Every migration runs on random starting points, and runs again:

- the entity IDs Home Assistant gave to the old names of the readings of
  the holiday slots (``given_entity_ids``): any mix of entity IDs Home
  Assistant gave (with and without its number, with the area and the
  device name in front), entity IDs set in Home Assistant, entity IDs of
  another language and new entity IDs that are already taken (by another
  integration, another entity or a state) - each moves at most once, to
  the entity ID of its new name and only where that is free; a second start
  changes nothing; the registry entry, its settings and every other
  registry entry stay;
- the start of a plant whose entities were changed in Home Assistant at
  random (names, entity IDs, areas, icons, switched off, hidden, next to
  entries of another integration): two starts in a row keep every change
  set in Home Assistant and every other integration's entry, and the second
  start changes nothing;
- the conversion of a stored configuration of version 3 (any selection of
  gateways and devices, any options, unknown fields) to version 4: it is
  refused with a reason and nothing changes, or it converts once and keeps
  every option and field it does not know; a second run changes nothing.
"""

from __future__ import annotations

import json
import re
from copy import deepcopy
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify
from hypothesis import HealthCheck, Phase, given, settings
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating import async_migrate_entry
from custom_components.bosch_buderus_heating.config_flow import (
    BoschBuderusConfigFlow,
)
from custom_components.bosch_buderus_heating.configuration import (
    ConfigurationError,
    load_configuration,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.gateway_exchange import (
    GatewayExchangeError,
    _apply,
    async_check_exchange,
    plan_exchange,
)
from custom_components.bosch_buderus_heating.storage_migration import (
    migrate_entry_storage,
)
from tests import test_gateway_exchange as exchange
from tests import test_given_entity_ids as given_ids
from tests import test_x40_golden as golden
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.chaos_external import captured_logs, tracebacks
from tests.helpers.chaos_inputs import junk, running
from tests.test_configuration import legacy
from tests.test_numbered_entity_ids import _forget
from tests.test_storage_migration import stored

pytestmark = [pytest.mark.chaos, pytest.mark.usefixtures("enable_custom_integrations")]

# One example starts a plant two or three times: a few in the normal run,
# a hundred in the long run (2000 // 20).
EXAMPLES = max(3, settings.default.max_examples // 20)
SYSTEM = settings(
    max_examples=EXAMPLES,
    # Each example starts its plant anew on the same Home Assistant.
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
    # An example takes seconds: a problem is reported as found.
    phases=(Phase.explicit, Phase.reuse, Phase.generate),
)
OTHER = "other_integration"


# --- the entity IDs of the readings of the holiday slots ----------------------

SLOTS = (2, 4)
KEYS = tuple(
    given_ids._key(slot, field) for slot in SLOTS for field in given_ids.FIELDS
)


def _parts(language: str, key: str) -> tuple[str, str]:
    """The part after the device name of the entity ID of before (without
    a number) and of now, for one reading."""
    slot = int(re.search(r":hm([0-9]+):", key)[1])  # type: ignore[index]
    field = key.rsplit(":", 1)[1]
    before = given_ids.BEFORE[language][field][0].removeprefix("sensor.heating_")
    now = given_ids.AFTER[language][field].format(slot=slot)
    return before, now.removeprefix("sensor.heating_")


def _heads(device: str | None, area: str | None) -> list[str]:
    """What Home Assistant puts in front of the name of a reading: the
    device name (of Home Assistant or of the integration), from 2026.9 with
    the area of the device in front."""
    names = [slugify(device)] if device else []
    names.append("heating")
    heads = [f"{name}_" for name in names]
    if area and given_ids.AREA_IN_ENTITY_ID:
        heads += [f"{slugify(area)}_{name}_" for name in names]
    return heads


def expected_move(
    entity_id: str, key: str, language: str, device: str | None, area: str | None
) -> str | None:
    """The entity ID a reading moves to (when it is free), None when it
    stays: only an entity ID Home Assistant gave to the old name."""
    before, now = _parts(language, key)
    for head in _heads(device, area):
        given = f"sensor.{head}{before}"
        if entity_id == given or re.fullmatch(
            re.escape(given) + r"_([2-9]|[1-9][0-9]+)", entity_id
        ):
            return f"sensor.{head}{now}"
    return None


@st.composite
def starting_points(draw: st.DrawFn) -> dict[str, Any]:
    """Entity IDs of the readings, the device's name and area, and the
    entity IDs other entries and states hold."""
    language = draw(st.sampled_from(["en", "de"]))
    device = draw(st.sampled_from([None, None, "Boiler room"]))
    area = draw(st.sampled_from([None, "Basement"]))
    other_language = "de" if language == "en" else "en"
    ids: dict[str, str] = {}
    for key in KEYS:
        before, now = _parts(language, key)
        heads = _heads(device, area)
        head = heads[draw(st.integers(0, len(heads) - 1))]
        number = draw(st.sampled_from(["", "", "_2", "_3", "_12", "_02", "_1"]))
        other_before, _ = _parts(other_language, key)
        choice = draw(
            st.sampled_from(
                [
                    f"sensor.{head}{before}{number}",
                    f"sensor.{head}{before}{number}",
                    f"sensor.{head}{now}",
                    f"sensor.my_{before}{number}",
                    f"sensor.basement_heating_{before}{number}",
                    f"sensor.heating_{other_before}{number}",
                    f"sensor.heating_{before}_extra",
                    "now of another",
                ]
            )
        )
        if choice == "now of another":
            other = KEYS[draw(st.integers(0, len(KEYS) - 1))]
            choice = f"sensor.heating_{_parts(language, other)[1]}"
        ids[key] = choice
    # No two readings with one entity ID: a later one takes one of its own.
    seen: set[str] = set()
    for index, key in enumerate(KEYS):
        if ids[key] in seen:
            ids[key] = f"sensor.my_reading_{index}"
        seen.add(ids[key])
    targets = sorted(
        {
            f"sensor.{head}{_parts(language, key)[1]}"
            for key in KEYS
            for head in _heads(device, area)
        }
        - set(ids.values())
    )
    taken = {
        target: draw(st.sampled_from(["free", "free", "registry", "state"]))
        for target in targets
    }
    return {
        "language": language,
        "device": device,
        "area": area,
        "ids": ids,
        "taken": taken,
        "settings": {
            key: draw(
                st.fixed_dictionaries(
                    {
                        "name": st.sampled_from([None, None, "Holiday"]),
                        "disabled": st.booleans(),
                        "hidden": st.booleans(),
                    }
                )
            )
            for key in KEYS
        },
    }


def _clean(hass: HomeAssistant) -> None:
    """Remove the entries and states an earlier example left."""
    registry = er.async_get(hass)
    for item in list(registry.entities.values()):
        if item.platform == OTHER:
            registry.async_remove(item.entity_id)
    # A removed entry would get its entity ID back.
    for key in [key for key in registry.deleted_entities if key[1] == OTHER]:
        del registry.deleted_entities[key]
    for state in hass.states.async_all():
        hass.states.async_remove(state.entity_id)


def _settings(item: er.RegistryEntry) -> tuple[Any, ...]:
    return (item.id, item.name, item.disabled_by, item.hidden_by, item.icon)


@SYSTEM
@given(point=starting_points())
async def test_the_given_entity_ids_move_once_from_any_starting_point(
    hass: HomeAssistant, freezer: Any, point: dict[str, Any]
) -> None:
    await _forget(hass)
    _clean(hass)
    hass.config.language = point["language"]
    entry = given_ids._entry(hass, freezer)
    await given_ids._start(hass, entry)
    devices = dr.async_get(hass)
    area = (
        ar.async_get(hass).async_get_or_create(point["area"]) if point["area"] else None
    )
    for device in dr.async_entries_for_config_entry(devices, entry.entry_id):
        devices.async_update_device(
            device.id,
            name_by_user=point["device"],
            area_id=area.id if area is not None else None,
        )
    given_ids._set(hass, point["ids"])
    registry = er.async_get(hass)
    for key, chosen in point["settings"].items():
        registry.async_update_entity(
            registry.async_get_entity_id("sensor", DOMAIN, key),
            name=chosen["name"],
            disabled_by=er.RegistryEntryDisabler.USER if chosen["disabled"] else None,
            hidden_by=er.RegistryEntryHider.USER if chosen["hidden"] else None,
        )
    for index, (target, how) in enumerate(point["taken"].items()):
        if how == "registry":
            registry.async_get_or_create(
                "sensor",
                OTHER,
                f"other-{index}",
                suggested_object_id=target.split(".", 1)[1],
            )
            assert registry.async_is_registered(target)
        elif how == "state":
            hass.states.async_set(target, "on")
    others = {
        item.entity_id: item.unique_id
        for item in registry.entities.values()
        if item.platform != DOMAIN
    }
    kept = {key: _settings(registry.async_get(point["ids"][key])) for key in KEYS}
    occupied = {item.entity_id for item in registry.entities.values()} | {
        state.entity_id for state in hass.states.async_all()
    }
    expected = {}
    for key, entity_id in point["ids"].items():
        target = expected_move(
            entity_id, key, point["language"], point["device"], point["area"]
        )
        expected[key] = (
            target if target is not None and target not in occupied else entity_id
        )
    with captured_logs() as records:
        first, _ = await given_ids._start(hass, entry)
        second, changed = await given_ids._start(hass, entry)
    assert {key: first[key] for key in KEYS} == expected
    assert (second, changed) == (first, [])
    assert {key: _settings(registry.async_get(first[key])) for key in KEYS} == kept
    assert {
        item.entity_id: item.unique_id
        for item in registry.entities.values()
        if item.platform != DOMAIN
    } == others
    assert tracebacks(records) == []


def test_the_expected_moves_follow_the_forms_home_assistant_gives() -> None:
    """The oracle of the property test: the forms Home Assistant gives move,
    every other one stays."""
    key = given_ids._key(2, "delete")
    assert (
        expected_move("sensor.heating_system_delete", key, "en", None, None)
        == "sensor.heating_system_holiday_2_delete"
    )
    assert (
        expected_move("sensor.heating_system_delete_12", key, "en", None, None)
        == "sensor.heating_system_holiday_2_delete"
    )
    assert (
        expected_move(
            "sensor.boiler_room_system_delete_2", key, "en", "Boiler room", None
        )
        == "sensor.boiler_room_system_holiday_2_delete"
    )
    for stays in (
        "sensor.heating_system_delete_1",
        "sensor.heating_system_delete_02",
        "sensor.my_system_delete",
        "sensor.heating_system_delete_extra",
        "sensor.heating_anlage_delete",
    ):
        assert expected_move(stays, key, "en", None, None) is None
    area = expected_move(
        "sensor.basement_heating_system_delete", key, "en", None, "Basement"
    )
    assert area == (
        "sensor.basement_heating_system_holiday_2_delete"
        if given_ids.AREA_IN_ENTITY_ID
        else None
    )
    assert (
        expected_move("sensor.basement_heating_system_delete", key, "en", None, None)
        is None
    )


# --- a restart keeps what was set in Home Assistant ---------------------------

# With the K40 with its local readings: its local-only readings hand their
# entries over to the cloud's and back.
RESTART_PLANTS = (
    tuple(
        name
        for name, plant in golden.PLANTS.items()
        if plant.kind == "pointt" and plant.options in ({}, {"local": True})
    )
    if settings.default.max_examples > 100
    else (
        "holidays_legacy",
        "icom_gateway",
        "k40_cloud",
        "k40_cloud_local",
        "rrc_ct200",
    )
)


@st.composite
def changes(draw: st.DrawFn) -> list[tuple[int, str, Any]]:
    """Changes set in Home Assistant: (which entity, what, value)."""
    return draw(
        st.lists(
            st.tuples(
                st.integers(0, 2**16),
                st.sampled_from(
                    [
                        "name",
                        "entity_id",
                        "disabled",
                        "enabled",
                        "hidden",
                        "icon",
                        "area",
                    ]
                ),
                st.sampled_from(["", "Mine", "x" * 60, "Obývačka", "mdi:fire"]),
            ),
            max_size=12,
        )
    )


def _snapshot(hass: HomeAssistant) -> dict[str, tuple[Any, ...]]:
    return {
        f"{item.platform} {item.domain} {item.unique_id}": (
            item.id,
            item.entity_id,
            item.name,
            item.icon,
            item.area_id,
            item.disabled_by,
            item.hidden_by,
            item.original_name,
        )
        for item in er.async_get(hass).entities.values()
    }


@pytest.mark.parametrize("name", RESTART_PLANTS)
@settings(SYSTEM, max_examples=max(3, settings.default.max_examples // 200))
@given(data=st.data())
async def test_a_restart_keeps_what_was_set_in_home_assistant(
    hass: HomeAssistant, name: str, data: st.DataObject
) -> None:
    plant = golden.PLANTS[name]
    local = bool(plant.options.get("local"))
    await _forget(hass)
    _clean(hass)
    async with running(hass, plant.build(), plant.gateway, local=local) as entry:
        pass
    registry = er.async_get(hass)
    ours = sorted(
        item.entity_id
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
    )
    area = ar.async_get(hass).async_get_or_create("Basement")
    # An entry of another integration next to them.
    registry.async_get_or_create(
        "sensor", OTHER, "other-1", suggested_object_id="other"
    )
    changed: dict[str, set[str]] = {}
    for index, what, value in data.draw(changes(), label="changes"):
        entity_id = ours[index % len(ours)]
        item = registry.async_get(entity_id)
        if item is None:
            continue
        kwargs: dict[str, Any] = {
            "name": {"name": value or None},
            "entity_id": {
                "new_entity_id": f"{item.domain}.mine_{slugify(value) or 'x'}_{index}"
            },
            "disabled": {"disabled_by": er.RegistryEntryDisabler.USER},
            "enabled": {"disabled_by": None},
            "hidden": {"hidden_by": er.RegistryEntryHider.USER},
            "icon": {"icon": value if value.startswith("mdi:") else "mdi:home"},
            "area": {"area_id": area.id},
        }[what]
        if "new_entity_id" in kwargs and registry.async_is_registered(
            kwargs["new_entity_id"]
        ):
            continue
        try:
            registry.async_update_entity(entity_id, **kwargs)
        except ValueError:
            # Refused by Home Assistant itself (such as an area of an entity
            # without a name of its own): nothing set.
            continue
        current = registry.async_get_entity_id(item.domain, DOMAIN, item.unique_id)
        assert current is not None
        changed.setdefault(f"{DOMAIN} {item.domain} {item.unique_id}", set()).add(what)
    before = _snapshot(hass)
    with captured_logs() as records:
        async with running(hass, plant.build(), plant.gateway, local=local):
            pass
        first = _snapshot(hass)
        async with running(hass, plant.build(), plant.gateway, local=local):
            pass
        second = _snapshot(hass)
    assert second == first
    problems = []
    for key, whats in changed.items():
        if key not in first:
            problems.append(f"{key} set in Home Assistant ({whats}) is gone")
            continue
        was, now = before[key], first[key]
        fields = {
            "entity_id": 1,
            "name": 2,
            "icon": 3,
            "area": 4,
            "disabled": 5,
            "enabled": 5,
            "hidden": 6,
        }
        for what in whats:
            if was[fields[what]] != now[fields[what]] or was[0] != now[0]:
                problems.append(f"{key}: {what} {was} -> {now}")
    problems += [
        f"{key} of another integration changed"
        for key in before
        if not key.startswith(DOMAIN) and before[key] != first.get(key)
    ]
    assert problems + tracebacks(records) == []


# --- a gateway exchange --------------------------------------------------------

# Unique IDs after the gateway ID or another owner; the exchange moves those
# of the old gateway only.
_OWNERS = (exchange.OLD, exchange.KEPT, exchange.NEW, exchange.OTHER, "bacon", "entry")
_PARTS = (
    exchange.SETPOINT,
    ":active_faults",
    ":heatingCircuits:hc1:supplyTemperatureSetpoint",
    ":request_metrics:requests",
    ":filter",
)


@st.composite
def exchange_registries(draw: st.DrawFn) -> list[tuple[str, str, str, dict[str, Any]]]:
    """Entries of the integration next to those of the old gateway: (owner,
    part, platform, what was set in Home Assistant)."""
    rows = draw(
        st.lists(
            st.tuples(
                st.sampled_from(_OWNERS),
                st.sampled_from(_PARTS),
                st.sampled_from(["number", "sensor", "binary_sensor"]),
                st.fixed_dictionaries(
                    {
                        "name": st.sampled_from([None, "Mine"]),
                        "disabled": st.booleans(),
                        "entity_id": st.booleans(),
                    }
                ),
            ),
            max_size=10,
            unique_by=lambda row: (row[0], row[1], row[2]),
        )
    )
    return rows


def _unique_id(entry: Any, owner: str, part: str) -> str:
    if owner == "bacon":
        return "bacon:" + "a" * 64 + part
    if owner == "entry":
        return entry.entry_id + part
    return owner + part


def _registry_state(hass: HomeAssistant, entry: Any) -> Any:
    return (
        sorted(
            (item.id, item.entity_id, item.unique_id, item.name, item.disabled_by)
            for item in er.async_get(hass).entities.values()
        ),
        sorted(
            (device.id, tuple(sorted(device.identifiers)))
            for device in dr.async_entries_for_config_entry(
                dr.async_get(hass), entry.entry_id
            )
        ),
        json.dumps(dict(entry.data), sort_keys=True),
        json.dumps(dict(entry.options), sort_keys=True),
    )


@pytest.mark.usefixtures("socket_enabled")
@SYSTEM
@given(rows=exchange_registries())
async def test_a_gateway_exchange_moves_each_identity_once(
    hass: HomeAssistant, rows: list[tuple[str, str, str, dict[str, Any]]]
) -> None:
    """The registry and configuration step of a gateway exchange (as at a
    start that finishes an interrupted one): the entries of the old gateway
    take the new gateway's unique IDs and keep everything else; every other
    entry stays; a unique ID of the new gateway that is already taken
    refuses the whole step and nothing changes; done again, it changes
    nothing."""
    await _forget(hass)
    async with exchange.running(hass, exchange.ExchangeBackend()) as (
        entry,
        cloud,
        owner,
        _,
    ):
        binding = await exchange._detected(hass, entry, cloud, owner)
        check = await async_check_exchange(hass, entry, cloud, binding, exchange.NEW)
        plan = plan_exchange(hass, entry, check)
        assert await hass.config_entries.async_unload(entry.entry_id)
        registry = er.async_get(hass)
        for owner_name, part, platform, chosen in rows:
            item = registry.async_get_or_create(
                platform,
                DOMAIN,
                _unique_id(entry, owner_name, part),
                config_entry=entry,
            )
            registry.async_update_entity(
                item.entity_id,
                name=chosen["name"],
                disabled_by=er.RegistryEntryDisabler.USER
                if chosen["disabled"]
                else None,
                **(
                    {"new_entity_id": f"{platform}.mine_{item.id}"}
                    if chosen["entity_id"]
                    else {}
                ),
            )
        before = _registry_state(hass, entry)
        old = f"{exchange.OLD}:"
        taken = any(
            owner_name == exchange.NEW
            and (exchange.OLD, part, platform) in {row[:3] for row in rows}
            for owner_name, part, platform, _chosen in rows
        )
        try:
            _apply(hass, entry, plan)
        except GatewayExchangeError:
            assert taken
            assert _registry_state(hass, entry) == before
            return
        assert not taken
        after = _registry_state(hass, entry)
        moved = {
            row[0]: (row[2].replace(old, f"{exchange.NEW}:", 1), row)
            for row in before[0]
            if row[2].startswith(old)
        }
        for row in after[0]:
            if row[0] in moved:
                unique_id, was = moved[row[0]]
                assert row == (was[0], was[1], unique_id, was[3], was[4])
            else:
                assert row in before[0]
        _apply(hass, entry, plan)
        assert _registry_state(hass, entry) == after


# --- the stored configuration of version 3 -------------------------------------

_GATEWAYS = st.sampled_from(["000123", "000456", "gateway-two", "", "x" * 80, "0 1"])


@st.composite
def stored_v3(draw: st.DrawFn) -> tuple[dict[str, Any], dict[str, Any]]:
    """The data and options of an entry of version 3: as the integration
    saved them, with fields changed, left out or added."""
    data = legacy(
        draw(st.lists(_GATEWAYS, max_size=3)),
        draw(st.lists(st.sampled_from(["air", "dryer", ""]), max_size=2)),
    )
    for _ in range(draw(st.integers(0, 3))):
        key = draw(
            st.sampled_from([*data, "cloud_auth_epoch", "future_field", "notes"])
        )
        if draw(st.booleans()) and key in data:
            del data[key]
        else:
            data[key] = draw(junk)
    options: dict[str, Any] = {}
    for key, value in (
        (
            "polling_profile",
            st.sampled_from(["standard", "cloud_friendly", "fast"]) | junk,
        ),
        (
            "fault_notifications",
            st.fixed_dictionaries({"enabled": st.booleans()}) | junk,
        ),
        ("future_option", junk),
        ("legacy_options", junk),
        ("connections", junk),
    ):
        if draw(st.booleans()):
            options[key] = draw(value)
    return data, options


async def _update(hass: HomeAssistant, entry: Any) -> Any:
    """The migration Home Assistant runs at a start; the stored entry."""
    assert await async_migrate_entry(hass, entry) is True
    return stored(entry)


@settings(
    max_examples=settings.default.max_examples,
    # Each example adds its own entry and removes it again.
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(old=stored_v3())
async def test_any_stored_configuration_of_version_3_converts_once_or_stays(
    hass: HomeAssistant, old: tuple[dict[str, Any], dict[str, Any]]
) -> None:
    data, options = old
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        data=deepcopy(data),
        options=deepcopy(options),
    )
    entry.add_to_hass(hass)
    try:
        before = stored(entry)
        try:
            migrate_entry_storage(
                hass, entry, minor_version=BoschBuderusConfigFlow.MINOR_VERSION
            )
        except ConfigurationError:
            # Refused with its reason: nothing changed.
            assert stored(entry) == before
            return
        converted = stored(entry)
        assert converted["version"] == 4
        assert converted["minor_version"] == BoschBuderusConfigFlow.MINOR_VERSION
        load_configuration(
            entry.entry_id,
            entry.data,
            entry.options,
            version=4,
            minor_version=entry.minor_version,
        )
        # Again, and through the migration Home Assistant runs at a start.
        migrate_entry_storage(
            hass, entry, minor_version=BoschBuderusConfigFlow.MINOR_VERSION
        )
        assert stored(entry) == converted
        assert await _update(hass, entry) == converted
        # Nothing of before is lost: every option and every unknown field.
        new_options = dict(entry.options)
        kept_aside = new_options.get("legacy_options") or {}
        for key, value in options.items():
            if key == "polling_profile":
                (connection,) = new_options["connections"].values()
                assert value in (connection["polling_profile"], kept_aside.get(key))
            elif key in ("connections", "targets", "bindings", "legacy_options"):
                assert kept_aside.get(key) == value
            else:
                assert new_options[key] == value
        extra = entry.data.get("legacy_extra") or {}
        for key, value in data.items():
            if key in ("future_field", "notes"):
                assert extra[key] == value
        assert json.loads(json.dumps(converted)) == converted
    finally:
        await hass.config_entries.async_remove(entry.entry_id)


@settings(
    max_examples=settings.default.max_examples,
    # Each example adds its own entry and removes it again.
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(old=stored_v3())
async def test_a_stored_configuration_of_version_4_takes_the_current_minor_version_once(
    hass: HomeAssistant, old: tuple[dict[str, Any], dict[str, Any]]
) -> None:
    """Stored as version 4 of the first minor version (as an earlier
    version of the integration converted it): the start moves it to the
    current minor version once and keeps its data and options; a second
    start changes nothing."""
    data, options = old
    entry = MockConfigEntry(
        domain=DOMAIN, version=3, data=deepcopy(data), options=deepcopy(options)
    )
    entry.add_to_hass(hass)
    try:
        try:
            migrate_entry_storage(hass, entry)
        except ConfigurationError:
            return
        first = stored(entry)
        assert (first["version"], first["minor_version"]) == (4, 1)
        assert await _update(hass, entry) == {
            **first,
            "minor_version": BoschBuderusConfigFlow.MINOR_VERSION,
        }
        again = stored(entry)
        assert await _update(hass, entry) == again
    finally:
        await hass.config_entries.async_remove(entry.entry_id)
