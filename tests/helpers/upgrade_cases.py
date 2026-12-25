"""Upgrade and downgrade cases of the kinds kept today (OA-M-01/02/05/06).

The same module runs in two places:

- in this repository, against the current code (tests import it as
  tests.helpers.upgrade_cases), and
- copied as tests/owa_upgrade_cases.py into a tree of an older tag that
  tests/helpers/old_code_process.py extracted with git archive, against the
  code of that tag. There it is also the pytest plugin that records a case
  after one of the tag's own tests (capture mode).

So it imports only what both trees have: Home Assistant, the integration and
the test helpers that already existed in v0.9.5.

A case file holds the config entry (version, minor version, data, options)
and the stored files of the integration and of the entity and device
registries, as one version wrote them. Every value comes from the synthetic
test plants of the tag; no real data.
"""

from __future__ import annotations

import copy
import json
import os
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


async def flush(hass: HomeAssistant) -> None:
    """Write every delayed save now (registries, discovery, counters), as Home
    Assistant does when it stops; no clock jump, so no retry starts."""
    hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
    await hass.async_block_till_done()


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
def prepare_storage(hass_storage: dict[str, Any], case: dict[str, Any]) -> None:
    """The stored files of the case (before the hass fixture or after it)."""
    hass_storage.update(copy.deepcopy(case["storage"]))


async def load_registries(hass: HomeAssistant, case: dict[str, Any]) -> None:
    """The test Home Assistant starts with empty registries; load the stored
    ones of the case (devices first: entities refer to them)."""
    from homeassistant.helpers import device_registry as dr

    for key, registry in (
        ("core.device_registry", dr.async_get(hass)),
        ("core.entity_registry", er.async_get(hass)),
    ):
        if key not in case["storage"]:
            continue
        loaded = getattr(registry, "_loaded_event", None)
        if loaded is not None:
            loaded.clear()  # loaded empty by the test harness; load again
        await registry.async_load()


def _replay_patches(stack: ExitStack, case: dict[str, Any], request: Any) -> Any:
    """ "local": the synthetic local probe answers; "plant:<name>": the cloud of
    that golden plant, under the gateway ID the case stored."""
    parts = CASES[case["kind"]]["replay"].split("+")
    if "local" in parts:
        request.getfixturevalue("supported")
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
) -> dict[str, Any]:
    """Load the case with the code of this tree; one cycle; write back."""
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
            "dump": dump(hass, hass_storage, case["kind"]),
        }
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    return result
