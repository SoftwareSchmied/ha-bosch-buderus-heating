"""Upgrade and downgrade cases of the kinds kept today (OA-M-01/02/05/06).

The same module runs in two places:

- in this repository, against the current code (tests import it as
  tests.helpers.upgrade_cases), and
- copied as tests/owa_upgrade_cases_<helper version>.py into a tree of an
  older tag that tests/helpers/old_code_process.py extracted with git
  archive, against the code of that tag. There it is also the pytest plugin
  that records a case after one of the tag's own tests (capture mode).

So it imports only what both trees have: Home Assistant, the integration and
the test helpers that already existed in v0.9.5.

A case file holds the config entry (version, minor version, data, options)
and the stored files of the integration and of the entity and device
registries, as one version wrote them. Every value comes from the synthetic
test plants of the tag; no real data.

The files of the integration go into the test storage unchanged. The two
registry files are in the format of the Home Assistant that made the case
(2026.12 writes the device registry as version 3, 2026.5 reads only 1), so
they are only a description: load_registries() builds the same devices and
entities through the registry API of the running Home Assistant, which then
writes its own format. That keeps the cases usable on every supported
version.
"""

from __future__ import annotations

import copy
import json
import os
import time
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

DOMAIN = "bosch_buderus_heating"
CASE_FORMAT = 1
# Stored files a case keeps: the integration's own and the two registries.
STORAGE_PREFIXES = (DOMAIN, "core.entity_registry", "core.device_registry")
# Bestandsarten: the tag test that creates the case and how it is replayed.
CASES: dict[str, dict[str, str]] = {
    "L": {
        "test": "tests/test_local_first.py::test_local_only_works_on_a_fresh_install",
        "replay": "local",
    },
    "AL": {
        "test": "tests/test_local_first.py::"
        "test_cloud_and_local_continue_with_the_new_plant",
        "replay": "local+plant:k40_cloud",
    },
    "A": {
        "test": "tests/test_x40_golden.py::"
        "test_the_plant_matches_the_state_before_the_plant_model[k40_cloud]",
        "replay": "plant:k40_cloud",
    },
    "iCom": {
        "test": "tests/test_x40_golden.py::"
        "test_the_plant_matches_the_state_before_the_plant_model[icom_gateway]",
        "replay": "plant:icom_gateway",
    },
    "RRC": {
        "test": "tests/test_x40_golden.py::"
        "test_the_plant_matches_the_state_before_the_plant_model[rrc_ct200]",
        "replay": "plant:rrc_ct200",
    },
}
INVENTORY_WARNING = "The entity inventory could not be loaded"
# Kept at import, inside a dict: a frozen clock (freezer) replaces
# time.monotonic and every module attribute that refers to it. thread_time:
# the CPU time of the calling thread (the event loop's).
_REAL = {"monotonic": time.monotonic, "thread_time": time.thread_time}
FLUSH_ROUNDS = 20
# How long the replay waits for the first attempt of every source: CPU
# seconds of the loop's thread and at least as many real seconds, at the
# latest SOURCES_CAP real seconds (the Patience of tests/helpers/background.py,
# kept here as well: this file also runs in the tree of a released tag,
# whose tests/helpers may not have background.py). A loaded machine does not
# end the wait early (FIX-TH Laststabilität); a source that never starts
# still fails it.
SOURCES_WAIT = 10.0
SOURCES_CAP = 60.0


async def flush(hass: HomeAssistant) -> None:
    """Write every delayed save now (registries, discovery, counters), as Home
    Assistant does when it stops; no clock jump, so no retry starts. A save
    scheduled while the first saves ran (an entity registered meanwhile)
    waits for the event again: fired until no store waits for it."""
    for _ in range(FLUSH_ROUNDS):
        hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
        await hass.async_block_till_done()
        if not hass.bus.async_listeners().get(EVENT_HOMEASSISTANT_FINAL_WRITE):
            return
    raise AssertionError(f"stores still wait to be written after {FLUSH_ROUNDS} rounds")


def _plain(value: Any) -> Any:
    return json.loads(json.dumps(value, default=str))


def dump(
    hass: HomeAssistant, hass_storage: dict[str, Any], kind: str
) -> dict[str, Any]:
    entries = [
        {
            "entry_id": entry.entry_id,
            "title": entry.title,
            "unique_id": entry.unique_id,
            "version": entry.version,
            "minor_version": entry.minor_version,
            "data": _plain(dict(entry.data)),
            "options": _plain(dict(entry.options)),
        }
        for entry in hass.config_entries.async_entries(DOMAIN)
    ]
    storage = {
        key: _plain(value)
        for key, value in sorted(hass_storage.items())
        if key.startswith(STORAGE_PREFIXES)
    }
    return {"format": CASE_FORMAT, "kind": kind, "entries": entries, "storage": storage}


def entity_ids(hass: HomeAssistant, entry_id: str) -> list[str]:
    registry = er.async_get(hass)
    return sorted(
        item.entity_id for item in er.async_entries_for_config_entry(registry, entry_id)
    )


def states(hass: HomeAssistant, entry_id: str) -> dict[str, str | None]:
    """The state of each registered entity of the entry (None: no object)."""
    registry = er.async_get(hass)
    found: dict[str, str | None] = {}
    for item in er.async_entries_for_config_entry(registry, entry_id):
        state = hass.states.get(item.entity_id)
        found[item.entity_id] = state.state if state is not None else None
    return found


# ---------------------------------------------------------------- capture mode
@pytest.fixture(autouse=True)
async def owa_capture(
    verify_cleanup: None,
    request: pytest.FixtureRequest,
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
) -> Any:
    """After the tag's own test: write the case it created (capture mode; the
    module is a pytest plugin there, never in this repository). After
    verify_cleanup, so that Home Assistant stops before its executor does."""
    yield
    out = os.environ.get("BBH_CAPTURE_OUT")
    names = {case["test"]: name for name, case in CASES.items()}
    nodeid = request.node.nodeid.replace("\\", "/")
    name = next((n for test, n in names.items() if nodeid.endswith(test)), None)
    if not out or name is None:
        return
    await flush(hass)
    Path(out, name + ".json").write_text(  # noqa: ASYNC240 (test teardown)
        json.dumps(dump(hass, hass_storage, name), indent=1, sort_keys=True) + "\n",
        encoding="utf-8",
    )


# ----------------------------------------------------------------- replay mode
REGISTRY_FILES = ("core.entity_registry", "core.device_registry")


def prepare_storage(hass_storage: dict[str, Any], case: dict[str, Any]) -> None:
    """The stored files of the integration (before the hass fixture or after
    it); the registries come from load_registries() after the entry."""
    hass_storage.update(
        {
            key: copy.deepcopy(value)
            for key, value in case["storage"].items()
            if key not in REGISTRY_FILES
        }
    )


def _accepted(function: Any) -> frozenset[str]:
    """The keyword names a registry method of the running version takes."""
    import annotationlib
    import inspect

    signature = inspect.signature(
        function, annotation_format=annotationlib.Format.FORWARDREF
    )
    return frozenset(signature.parameters)


def _call(function: Any, *args: Any, **kwargs: Any) -> Any:
    """Call with the arguments this version knows; unset values stay out."""
    names = _accepted(function)
    return function(
        *args,
        **{
            key: value
            for key, value in kwargs.items()
            if key in names and value is not None
        },
    )


def _rows(case: dict[str, Any], key: str, name: str) -> list[dict[str, Any]]:
    return list(case["storage"].get(key, {}).get("data", {}).get(name, []))


def _enum(kind: Any, value: Any) -> Any:
    return None if value is None else kind(value)


def _in_via_order(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Devices behind their via device: it must exist first."""
    by_id = {row["id"]: row for row in rows}
    done: list[dict[str, Any]] = []
    seen: set[str] = set()

    def visit(row: dict[str, Any]) -> None:
        if row["id"] in seen:
            return
        seen.add(row["id"])
        if (via := by_id.get(row.get("via_device_id"))) is not None:
            visit(via)
        done.append(row)

    for row in rows:
        visit(row)
    return done


def _area(hass: HomeAssistant, area_id: str | None) -> str | None:
    """The area of a stored device or entity. The case keeps no area file:
    an area that is missing is made under the same ID (its name is the ID)."""
    if not area_id:
        return None
    from homeassistant.helpers import area_registry as ar

    areas = ar.async_get(hass)
    if areas.async_get_area(area_id) is None:
        made = areas.async_create(area_id)
        if made.id != area_id:
            areas.async_delete(made.id)
            return None
    return area_id


def _load_devices(hass: HomeAssistant, case: dict[str, Any]) -> dict[str, str]:
    from homeassistant.helpers import device_registry as dr

    registry = dr.async_get(hass)
    ids: dict[str, str] = {}
    for row in _in_via_order(_rows(case, "core.device_registry", "devices")):
        # 2026.5 stores "config_entries", 2026.12 one "config_entry_id".
        named = row.get("config_entries") or [row.get("config_entry_id")]
        entries = [
            entry_id
            for entry_id in named
            if entry_id and hass.config_entries.async_get_entry(entry_id)
        ]
        if not entries:
            continue
        device = _call(
            registry.async_get_or_create,
            config_entry_id=entries[0],
            identifiers={tuple(item) for item in row.get("identifiers", [])},
            connections={tuple(item) for item in row.get("connections", [])},
            manufacturer=row.get("manufacturer"),
            model=row.get("model"),
            model_id=row.get("model_id"),
            name=row.get("name"),
            serial_number=row.get("serial_number"),
            sw_version=row.get("sw_version"),
            hw_version=row.get("hw_version"),
            configuration_url=row.get("configuration_url"),
            entry_type=_enum(dr.DeviceEntryType, row.get("entry_type")),
        )
        for entry_id in entries[1:]:
            registry.async_update_device(device.id, add_config_entry_id=entry_id)
        _call(
            registry.async_update_device,
            device.id,
            via_device_id=ids.get(row.get("via_device_id")),
            name_by_user=row.get("name_by_user"),
            area_id=_area(hass, row.get("area_id")),
            labels=set(row["labels"]) if row.get("labels") else None,
            disabled_by=_enum(dr.DeviceEntryDisabler, row.get("disabled_by")),
        )
        ids[row["id"]] = device.id
    return ids


def _load_entities(
    hass: HomeAssistant, case: dict[str, Any], devices: dict[str, str]
) -> None:
    from homeassistant.helpers.entity import EntityCategory

    registry = er.async_get(hass)
    for row in _rows(case, "core.entity_registry", "entities"):
        entry_id = row.get("config_entry_id")
        entry = hass.config_entries.async_get_entry(entry_id) if entry_id else None
        domain, object_id = row["entity_id"].split(".", 1)
        disabled_by = _enum(er.RegistryEntryDisabler, row.get("disabled_by"))
        hidden_by = _enum(er.RegistryEntryHider, row.get("hidden_by"))
        entity_id = registry.async_get_entity_id(
            domain, row["platform"], row["unique_id"]
        )
        if entity_id is None:
            entity_id = _call(
                registry.async_get_or_create,
                domain,
                row["platform"],
                row["unique_id"],
                config_entry=entry,
                device_id=devices.get(row.get("device_id")),
                suggested_object_id=object_id,
                object_id_base=row.get("object_id_base"),
                disabled_by=disabled_by,
                hidden_by=hidden_by,
                capabilities=row.get("capabilities"),
                entity_category=_enum(EntityCategory, row.get("entity_category")),
                has_entity_name=row.get("has_entity_name"),
                original_device_class=row.get("original_device_class"),
                original_icon=row.get("original_icon"),
                original_name=row.get("original_name"),
                supported_features=row.get("supported_features"),
                translation_key=row.get("translation_key"),
                unit_of_measurement=row.get("unit_of_measurement"),
            ).entity_id
        aliases = [alias for alias in row.get("aliases") or [] if alias]
        _call(
            registry.async_update_entity,
            entity_id,
            new_entity_id=row["entity_id"] if row["entity_id"] != entity_id else None,
            name=row.get("name"),
            icon=row.get("icon"),
            device_class=row.get("device_class"),
            area_id=_area(hass, row.get("area_id")),
            aliases=set(aliases) if aliases else None,
            labels=set(row["labels"]) if row.get("labels") else None,
            disabled_by=disabled_by,
            hidden_by=hidden_by,
        )
        for option_domain, options in (row.get("options") or {}).items():
            registry.async_update_entity_options(
                row["entity_id"], option_domain, options
            )


async def load_registries(hass: HomeAssistant, case: dict[str, Any]) -> None:
    """Build the devices and entities of the case's registry files through
    the registry API of the running version (its own storage format; see
    the module docstring). Entries that exist already are brought to the
    stored values. Call it after the config entry was added."""
    devices = _load_devices(hass, case)
    _load_entities(hass, case, devices)
    await hass.async_block_till_done()


def _parts(case: dict[str, Any]) -> list[str]:
    return str(case.get("replay") or CASES[case["kind"]]["replay"]).split("+")


async def await_sources_started(hass: HomeAssistant, entry: Any) -> None:
    """Wait until every source of the entry has started once or failed once
    (data or a counted failure per binding, or a failure of its access), or
    never runs (switched off, or a kind the released code does not know:
    "unsupported" from the start), then until Home Assistant is idle. The
    sources run in tasks that async_block_till_done does not wait for:
    without this, the state written depends on whether the first attempt of
    a source (the Open Web API of an OL entry failing, then the plant from
    its local readings) came before or after the snapshot."""
    import asyncio

    connections = entry.runtime_data.connections

    def started() -> bool:
        return all(
            connections.source_data(key) is not None
            or connections.source_failures(key).get("failures")
            or connections.connection_failures(binding.connection_id).get("failures")
            or str(connections.source_phase(key)) in ("disabled", "unsupported")
            for key, binding in connections.snapshot.bindings.items()
        )

    # Not the loop time: a frozen clock (freezer) stops it, so a timeout of
    # asyncio would never end the wait.
    wall, cpu = _REAL["monotonic"](), _REAL["thread_time"]()

    def spent() -> bool:
        real = _REAL["monotonic"]() - wall
        return real >= max(SOURCES_CAP, SOURCES_WAIT) or (
            real >= SOURCES_WAIT and _REAL["thread_time"]() - cpu >= SOURCES_WAIT
        )

    while not started():
        await hass.async_block_till_done()
        await asyncio.sleep(0)
        if not spent():
            continue
        raise AssertionError(
            f"a source neither started nor failed within {SOURCES_WAIT:g} s of"
            " the loop's CPU time: "
            + repr(
                {
                    binding.adapter: (
                        str(connections.source_phase(key)),
                        connections.source_data(key) is not None,
                        connections.source_failures(key),
                        connections.connection_failures(binding.connection_id),
                        connections.source_starts(key),
                    )
                    for key, binding in connections.snapshot.bindings.items()
                }
            )
        )
    await hass.async_block_till_done()


def _replay_patches(stack: ExitStack, case: dict[str, Any], request: Any) -> Any:
    """ "local": the synthetic local probe answers; "localread": the local
    access of the plant also starts and reads (probe of the running access
    and its read client, synthetic answers, gateway 000123); "plant:<name>":
    the cloud of that golden plant, under the gateway ID the case stored. A
    case may name its own replay ("replay"), else the one of its kind."""
    parts = _parts(case)
    if "local" in parts:
        request.getfixturevalue("supported")
    if "localread" in parts:
        _local_reads(stack)
    plants = [part.split(":", 1)[1] for part in parts if part.startswith("plant:")]
    if not plants:
        return None
    from dataclasses import replace as _replace

    from tests.helpers.rrc_cloud import Clock, cloud_patches
    from tests.test_x40_golden import PLANTS

    plant = PLANTS[plants[0]]
    gateway = plant.gateway
    stored = _gateway_ids(case)
    if stored and gateway.gateway_id not in stored:
        gateway = _replace(gateway, gateway_id=stored[0])
    clock = Clock()
    stack.enter_context(cloud_patches(plant.build(), clock, gateway))
    return clock


def _local_reads(stack: ExitStack) -> None:
    """The local interface of the plant for a running local access, with
    what v0.9.5, v0.9.6-beta.1 and this version all have: the probe of
    managed_local and its read client answer synthetic values."""
    from dataclasses import replace as _replace
    from unittest.mock import patch

    from custom_components.bosch_buderus_heating import managed_local
    from custom_components.bosch_buderus_heating.local_probe import ProbePath
    from custom_components.bosch_buderus_heating.local_read import ReadMetrics
    from custom_components.bosch_buderus_heating.local_transport import (
        LocalProbeExchange,
    )
    from tests.test_local_identity import cloud_system
    from tests.test_local_polling import success
    from tests.test_local_probe import response

    async def probe(context: Any, *_args: Any, **_kwargs: Any) -> Any:
        system = {
            **cloud_system(),
            "id": ProbePath.SYSTEM.value,
            "timeStamp": "",
            "writeable": 0,
        }
        system["values"][0]["Ver"] = "1.0"
        return LocalProbeExchange(
            tuple(
                _replace(
                    response(path, context=context, gatewayId="000123"),
                    body=json.dumps(system).encode(),
                )
                if path is ProbePath.SYSTEM
                else response(path, context=context)
                for path in ProbePath
            )
        )

    class Client:
        metrics = ReadMetrics()

        def __init__(self, context: Any, *_args: Any, **_kwargs: Any) -> None:
            self.context = context

        async def read(self, request: Any, **_options: Any) -> Any:
            return success(request, _local_now(), context=self.context.identity)

        async def close(self) -> None:
            return None

    stack.enter_context(patch.object(managed_local, "read_local_probe", probe))
    stack.enter_context(patch.object(managed_local, "LocalReadClient", Client))


def _local_now() -> float:
    """The time of the clock the local polling service reads: its default
    (managed_local passes none), bound when the module was imported, so in
    a test process the real monotonic clock, not the frozen one of the
    replay. An answer stamped with the frozen time.monotonic lay in the
    future of the service ("invalid_local_poll_observation", readings paused
    for 60 s); it showed once the first read came before the snapshot, on a
    loaded machine (FIX-TH Laststabilität, v0.9.5-OL)."""
    from custom_components.bosch_buderus_heating.local_polling import service

    defaults = service.LocalPollingService.__init__.__kwdefaults__ or {}
    clock = defaults.get("clock")
    # Without a default the frozen time.monotonic would come back (RV-FIX-TH
    # K4): fail instead.
    assert callable(clock), "the local polling service has no default clock"
    return float(clock())


def _gateway_ids(case: dict[str, Any]) -> list[str]:
    (stored,) = case["entries"]
    return sorted(
        binding["locator"]["value"]
        for binding in stored["data"].get("bindings", {}).values()
        if isinstance(binding.get("locator"), dict)
        and binding["locator"].get("namespace") == "pointt_gateway"
    )


async def replay(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    case: dict[str, Any],
    request: Any,
    caplog: pytest.LogCaptureFixture,
    *,
    settle: Any = None,
) -> dict[str, Any]:
    """Load the case with the code of this tree; one cycle; write back.

    ``settle`` (OA-11a, W-4): awaited once the sources started, before the
    cycle, to let the entry run on (the local start reads of this code go
    one path at a time, the released code read them all at its start)."""
    from tests.ha_test_helpers import MockConfigEntry

    (stored,) = case["entries"]
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=stored["entry_id"],
        title=stored["title"],
        unique_id=stored["unique_id"],
        version=stored["version"],
        minor_version=stored["minor_version"],
        data=copy.deepcopy(stored["data"]),
        options=copy.deepcopy(stored["options"]),
    )
    entry.add_to_hass(hass)
    await load_registries(hass, case)
    before = entity_ids(hass, entry.entry_id)
    with ExitStack() as stack:
        clock = _replay_patches(stack, case, request)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        if "localread" in _parts(case) and entry.state is ConfigEntryState.LOADED:
            await await_sources_started(hass, entry)
        if settle is not None and entry.state is ConfigEntryState.LOADED:
            await settle()
        if clock is not None and entry.state is ConfigEntryState.LOADED:
            # One coordinator cycle an hour later, as the golden procedure.
            from tests.helpers.managed_runtime import wait_for_sources

            await wait_for_sources(hass, entry, 1)
            clock.now += 3600
            owner = entry.runtime_data
            for key in owner.connections.snapshot.bindings:
                source = owner.connections.source_data(key)
                if source is not None and hasattr(source, "async_refresh"):
                    await source.async_refresh()
            await hass.async_block_till_done()
        await flush(hass)
        result = {
            "state": entry.state.value,
            "warnings": sorted(
                {
                    record.getMessage()
                    for record in caplog.records
                    if record.levelname in ("WARNING", "ERROR", "CRITICAL")
                    and record.name.startswith("custom_components." + DOMAIN)
                }
            ),
            "entity_ids_before": before,
            "entity_ids": entity_ids(hass, entry.entry_id),
            # The state of each entity of the entry after the cycle (None
            # without a state object), so "reads locally" and "shown without
            # values" can be checked, not only the IDs (RV-W4 W1).
            "states": states(hass, entry.entry_id),
            "dump": dump(hass, hass_storage, case["kind"]),
        }
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    return result
