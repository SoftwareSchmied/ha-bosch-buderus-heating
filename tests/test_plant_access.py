"""CH-01, AR-15: how a plant is reached, worked out in one place (Plan 3.4).

``plant_access()`` replaces the derivations of today (the cloud state of a
system, the systems shown from their local readings alone, an iCom system
with its cloud switched off, the kept descriptions, which bindings start).
CH-01 holds it to them: the answers recorded with the code before
``plant_access`` (tests/fixtures/characterization/plant_access_ch01.json) and,
for random entries of today, a frozen copy of the old derivations. The new
states (a binding that rests: an unknown role or the junior of two clouds)
are checked on their own; no resting binding starts. AR-15: the module
imports no Home Assistant module.
"""

from __future__ import annotations

import ast
import asyncio
import importlib
import json
import random
import subprocess
import sys
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating import (
    access_types,
    icom_source,
)
from custom_components.bosch_buderus_heating import plant_access as plant_access_module
from custom_components.bosch_buderus_heating.configuration import (
    LOCAL_KIND,
    ConfigurationError,
    load_configuration,
)
from custom_components.bosch_buderus_heating.configuration_migration import (
    convert_legacy_configuration,
)
from custom_components.bosch_buderus_heating.connection_runtime import (
    ConnectionPhase,
    ConnectionRuntime,
)
from custom_components.bosch_buderus_heating.entry_sources import (
    without_cloud_account,
)
from custom_components.bosch_buderus_heating.icom_access import icom_connection_data
from custom_components.bosch_buderus_heating.local_selection import LocalSelection
from custom_components.bosch_buderus_heating.managed_entry import ManagedEntry
from custom_components.bosch_buderus_heating.plant_access import (
    TWO_CLOUDS,
    UNKNOWN_ROLE,
    RestingBinding,
    plant_access,
)
from tests.test_configuration import OWNER, legacy
from tests.test_connection_runtime import build, settle

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "custom_components" / "bosch_buderus_heating"
RECORDED = ROOT / "tests" / "fixtures" / "characterization" / "plant_access_ch01.json"
CLOUD = "singlekey_cloud"
DISCOVERY_INVENTORY = importlib.import_module(
    "custom_components.bosch_buderus_heating.discovery_inventory"
)

# --------------------------------------------------- entries of today (CH-01)

GATEWAYS = ("000123", "gateway-b", "gateway-c")
DEVICES = ("softener-1",)
LOCAL_ONLY = "local-d"
EVIDENCE = {"basis": "synthetic_reference", "contract": "draft"}


def _local_record(form, gateway):
    common = {"kind": LOCAL_KIND, "auth_epoch": 0, "config_revision": 1}
    if form == "k40":
        return {
            **common,
            "credentials": {"token": "synthetic-local", "scope": ["open_api.read"]},
            "endpoint": {
                "host": "mx400.example.invalid",
                "port": 443,
                "transport": "https_local_api",
            },
        }
    if form == "icom":
        return {
            **common,
            **icom_connection_data(
                host="icom.example.invalid",
                gateway_password="abcd-efgh-ijkl-mnop",
                private_password="private-secret",
                gateway_id=gateway,
                verified_at=1.0,
            ),
        }
    # X119: a kind of local access of a later version (kept, never run).
    return {**common, "future_access": {"gateway_id": gateway}}


def _identity(target, gateway):
    identity = {"namespace": "local_system_gateway", "value": gateway}
    if not any(
        item.get("namespace") == "local_system_gateway" for item in target["identities"]
    ):
        target["identities"].append({**identity, "evidence": "synthetic_reference"})
    return identity


def _add_local(data, options, target_id, gateway, form, index):
    key = f"local-{index}"
    identity = _identity(data["targets"][target_id], gateway)
    data["connections"][key] = _local_record(form, gateway)
    data["bindings"][key] = {
        "connection_id": key,
        "target_id": target_id,
        "adapter": LOCAL_KIND,
        "locator": identity,
        "link_evidence": dict(EVIDENCE),
    }
    options["connections"][key] = {"enabled": True}
    options["bindings"][key] = {"enabled": True}
    options["targets"][target_id]["read_order"].insert(0, key)


def _remove_binding(data, options, key):
    binding = data["bindings"].pop(key)
    options["bindings"].pop(key)
    options["targets"][binding["target_id"]]["read_order"].remove(key)


def random_configuration(rng):
    """A random entry of today: app account, local and iCom accesses,
    switched off or deselected, cloud removed, marked or set up locally."""
    gateways = [gateway for gateway in GATEWAYS if rng.random() < 0.6]
    devices = [device for device in DEVICES if rng.random() < 0.3]
    if not gateways and not devices:
        gateways = [GATEWAYS[0]]
    snapshot = convert_legacy_configuration(OWNER, legacy(gateways, devices), {})
    data, options = deepcopy(snapshot.to_data()), deepcopy(snapshot.to_options())
    plants = {
        item["value"]: target_id
        for target_id, target in data["targets"].items()
        for item in target["identities"]
        if item.get("namespace") == "pointt_gateway"
    }
    if rng.random() < 0.35:
        # A system set up without a cloud (P49b step 7).
        data["targets"]["plant-local"] = {
            "kind": "local_installation",
            "identities": [
                {
                    "namespace": "local_system_gateway",
                    "value": LOCAL_ONLY,
                    "evidence": "synthetic_reference",
                }
            ],
        }
        options["targets"]["plant-local"] = {"read_order": []}
        plants[LOCAL_ONLY] = "plant-local"
    index = 0
    for gateway, target_id in plants.items():
        forms = rng.choice(
            ((), ("k40",), ("icom",), ("icom",), ("later",), ("k40", "icom"))
        )
        for form in forms:
            _add_local(data, options, target_id, gateway, form, index)
            index += 1
    cloud = [
        key for key, item in data["connections"].items() if item["kind"] != LOCAL_KIND
    ]
    if cloud and rng.random() < 0.2:
        # The cloud access was removed.
        for key, binding in list(data["bindings"].items()):
            if binding["connection_id"] in cloud:
                _remove_binding(data, options, key)
        for key in cloud:
            data["connections"].pop(key)
            options["connections"].pop(key)
    else:
        for key, binding in list(data["bindings"].items()):
            if binding["adapter"] == "pointt" and rng.random() < 0.15:
                _remove_binding(data, options, key)  # this system removed
        for key, binding in list(data["bindings"].items()):
            if binding["adapter"] == "pointt" and rng.random() < 0.15:
                # A cloud binding of an adapter of a later version: not
                # judged by plant_access, it runs like today.
                later = f"later-{key}"
                data["bindings"][later] = {
                    **deepcopy(binding),
                    "adapter": "later_cloud",
                }
                options["bindings"][later] = {"enabled": True}
                options["targets"][binding["target_id"]]["read_order"].append(later)
    for target_id in options["targets"]:
        if rng.random() < 0.5:
            options["targets"][target_id]["local_plant"] = True
    for key in options["connections"]:
        options["connections"][key]["enabled"] = rng.random() < 0.75
    for key in options["bindings"]:
        options["bindings"][key]["enabled"] = rng.random() < 0.8
    return data, options


def load_case(data, options):
    return load_configuration(OWNER, data, options, minor_version=2)


def random_cases(seed, count):
    rng = random.Random(seed)
    cases = []
    while len(cases) < count:
        data, options = random_configuration(rng)
        try:
            load_case(data, options)
        except ConfigurationError as error:
            raise AssertionError(f"generator built an invalid entry: {error}") from None
        cases.append((data, options))
    return cases


# ------------------------------------- the derivations of today, frozen (CH-01)


def _frozen_derivations(snapshot: Any, tree: bool) -> dict[str, Any]:
    """The derivations as they were before ``plant_access`` (connection_runtime
    ``cloud_state``, ``target_view_gateways``, ``switched_off_tree``,
    ``tree_handover_allowed``; local_selection ``has_local_access``; icom_write
    ``icom_binding``; managed_entry ``_keep_templates``; entry_sources
    ``without_cloud_account``; the bindings ``synchronize`` starts)."""
    options = snapshot.to_options()
    bindings = options["bindings"]
    connections = options["connections"]

    def state(target_id: str) -> str | None:
        found = None
        for key, binding in snapshot.bindings.items():
            if (
                binding.target_id != target_id
                or binding.adapter != "pointt"
                or not bindings.get(key, {}).get("enabled")
            ):
                continue
            if connections.get(binding.connection_id, {}).get("enabled"):
                return "on"
            found = "off"
        return found

    def has_local(target_id: str) -> bool:
        for key, binding in snapshot.bindings.items():
            if (
                binding.target_id != target_id
                or binding.adapter != LOCAL_KIND
                or bindings.get(key, {}).get("enabled") is not True
            ):
                continue
            settings = connections.get(binding.connection_id)
            if isinstance(settings, dict) and settings.get("enabled") is False:
                continue
            if snapshot.connections[binding.connection_id].unknown_access is not None:
                continue
            return True
        return False

    def icom_tree(target_id: str) -> bool:
        icom = any(
            binding.target_id == target_id
            and binding.adapter == LOCAL_KIND
            and "icom_access" in snapshot.connections[binding.connection_id].to_data()
            for binding in snapshot.bindings.values()
        )
        return tree and icom and has_local(target_id)

    def switched_off_tree(target_id: str) -> bool:
        return state(target_id) == "off" and icom_tree(target_id)

    def views(marked: bool) -> dict[str, str]:
        result = {}
        for target_id, target in snapshot.targets.items():
            removed = options["targets"].get(target_id, {}).get(
                "local_plant"
            ) is True and not any(
                binding.target_id == target_id and binding.adapter == "pointt"
                for binding in snapshot.bindings.values()
            )
            if not removed and (marked or not switched_off_tree(target_id)):
                continue
            gateway = plant_access_module.plant_gateway(target.kind, target.to_data())
            if isinstance(gateway, str) and (marked or has_local(target_id)):
                result[target_id] = gateway
        return result

    shown, marked = views(False), views(True)
    kept = {
        binding.to_data()["locator"]["value"]
        for key, binding in snapshot.bindings.items()
        if binding.adapter == "pointt" and bindings[key]["enabled"]
    }
    kept.update(marked.values())
    started = sorted(
        key
        for key, binding in snapshot.bindings.items()
        if connections[binding.connection_id]["enabled"]
        and snapshot.connections[binding.connection_id].unknown_access is None
        and bindings[key]["enabled"]
    )
    return {
        "targets": {
            target_id: {
                "cloud_state": state(target_id),
                "switched_off_tree": switched_off_tree(target_id),
                "tree_handover_allowed": state(target_id) == "on"
                and icom_tree(target_id),
                "target_view": shown.get(target_id),
                "marked_view": marked.get(target_id),
                "has_local_access": has_local(target_id),
            }
            for target_id in snapshot.targets
        },
        "kept_descriptions": sorted(kept),
        "without_cloud_account": not any(
            connection.kind == CLOUD for connection in snapshot.connections.values()
        ),
        "started": started,
    }


# ------------------------------------------- the same answers, asked today


def _runtime(
    data: dict[str, Any],
    options: dict[str, Any],
    factories: dict[str, Any] | None = None,
) -> ConnectionRuntime:
    """A runtime of the entry, never started (no task, no request)."""
    entry = SimpleNamespace(
        entry_id=OWNER, data=data, options=options, version=4, minor_version=2
    )
    hass = SimpleNamespace(
        config_entries=SimpleNamespace(async_get_entry=lambda entry_id: entry)
    )
    if factories is None:
        factories = {CLOUD: object(), LOCAL_KIND: object()}
    return ConnectionRuntime(hass, entry, factories)


def _kept(runtime: ConnectionRuntime) -> list[str]:
    seen: list[list[str]] = []
    inventory = SimpleNamespace(
        loaded=True, keep_templates=lambda kept: seen.append(sorted(kept))
    )
    owner = SimpleNamespace(
        hass=None,
        _closed=False,
        entry=SimpleNamespace(entry_id=OWNER),
        connections=runtime,
    )
    with patch.object(
        DISCOVERY_INVENTORY, "discovery_inventory", lambda hass, entry_id: inventory
    ):
        ManagedEntry._keep_templates(owner)
    (kept,) = seen
    return kept


def _derivations(
    data: dict[str, Any], options: dict[str, Any], tree: bool
) -> dict[str, Any]:
    with patch.object(icom_source, "LOCAL_PLANT_TREE", tree):
        runtime = _runtime(data, options)
        snapshot = runtime.snapshot
        shown = runtime.target_view_gateways()
        accesses = runtime.plant_accesses()
        started = sorted(
            key
            for connection_id, connection in snapshot.connections.items()
            if runtime._options()["connections"][connection_id]["enabled"]
            and connection.unknown_access is None
            for key in runtime._bindings(connection_id)
        )
        entry = SimpleNamespace(
            entry_id=OWNER, version=4, minor_version=2, data=data, options=options
        )
        targets = {}
        for target_id in snapshot.targets:
            local = LocalSelection(runtime, target_id).has_local_access
            assert (accesses[target_id].local is not None) is local
            targets[target_id] = {
                "cloud_state": runtime.cloud_state(target_id),
                "switched_off_tree": runtime.switched_off_tree(target_id),
                "tree_handover_allowed": runtime.tree_handover_allowed(target_id),
                "target_view": shown.get(target_id),
                "has_local_access": local,
            }
        return {
            "targets": targets,
            "kept_descriptions": _kept(runtime),
            "without_cloud_account": without_cloud_account(entry),
            "started": started,
        }


def test_ch01_recorded_snapshots_answer_as_before() -> None:
    """CH-01: for every entry recorded with the code before plant_access
    (cloud, local and iCom accesses, switched off, deselected, cloud removed,
    set up locally; the iCom view switch on and off) the answers are the
    same; the frozen copy of the old derivations gives them too."""
    recorded = json.loads(RECORDED.read_text("utf-8"))
    assert len(recorded["cases"]) >= 100
    seen: set[tuple[str, object]] = set()
    for case in recorded["cases"]:
        snapshot = load_case(case["data"], case["options"])
        for tree, expected in case["expected"].items():
            assert _frozen_derivations(snapshot, tree == "true") == expected
            answers = _derivations(case["data"], case["options"], tree == "true")
            assert answers == _without_marked_views(expected)
            for item in expected["targets"].values():
                seen.update(item.items())
    # The recording covers every answer of today.
    assert {
        ("cloud_state", "on"),
        ("cloud_state", "off"),
        ("cloud_state", None),
        ("switched_off_tree", True),
        ("tree_handover_allowed", True),
        ("has_local_access", True),
    } <= seen


def _without_marked_views(answers: dict[str, Any]) -> dict[str, Any]:
    """The marked systems (cloud removed, with or without a local access)
    only kept their descriptions; that answer is in "kept_descriptions"."""
    return {
        **answers,
        "targets": {
            target_id: {
                key: value for key, value in item.items() if key != "marked_view"
            }
            for target_id, item in answers["targets"].items()
        },
    }


@given(seed=st.integers(0, 2**32 - 1), tree=st.booleans())
def test_ch01_random_entries_answer_like_the_frozen_derivations(
    seed: int, tree: bool
) -> None:
    """CH-01: for random entries of today (app, local and iCom accesses) the
    answers equal the frozen derivations of today."""
    data, options = random_configuration(random.Random(seed))
    snapshot = load_case(data, options)
    assert _derivations(data, options, tree) == _without_marked_views(
        _frozen_derivations(snapshot, tree)
    )


# ------------------------------------------------ the states of plant_access


def _entry(*, gateways: tuple[str, ...] = ("000123",)) -> tuple[dict, dict, str]:
    snapshot = convert_legacy_configuration(OWNER, legacy(list(gateways)), {})
    data, options = deepcopy(snapshot.to_data()), deepcopy(snapshot.to_options())
    return data, options, next(iter(data["connections"]))


def _second_cloud(data: dict, options: dict, cloud: str, *, adapter: str) -> str:
    """A second app account binding the same plant (only after a downgrade
    or from a backup)."""
    data["connections"]["second"] = deepcopy(data["connections"][cloud])
    options["connections"]["second"] = deepcopy(options["connections"][cloud])
    first = next(
        key for key, item in data["bindings"].items() if item["adapter"] == "pointt"
    )
    data["bindings"]["second"] = {
        **deepcopy(data["bindings"][first]),
        "connection_id": "second",
        "adapter": adapter,
    }
    options["bindings"]["second"] = {"enabled": True}
    target = data["bindings"][first]["target_id"]
    options["targets"][target]["read_order"].append("second")
    return first


def test_ch01_a_switched_off_or_deselected_binding_never_serves() -> None:
    """CH-01: a selected binding of a switched-on access serves the plant; a
    switched-off access leaves it "off" without an active cloud; a
    deselected binding takes no part (cloud state None)."""
    data, options, cloud = _entry()
    binding = next(iter(data["bindings"]))
    target = data["bindings"][binding]["target_id"]

    def access() -> Any:
        return plant_access(load_configuration(OWNER, data, options))[target]

    served = access()
    assert (served.active_cloud, served.cloud_state, served.view_mode) == (
        binding,
        "on",
        "cloud",
    )
    assert served.keep_descriptions == {"000123"} and served.dormant == ()
    options["connections"][cloud]["enabled"] = False
    off = access()
    assert (off.active_cloud, off.cloud_state, off.view_mode) == (None, "off", "cloud")
    options["connections"][cloud]["enabled"] = True
    options["bindings"][binding]["enabled"] = False
    out = access()
    assert (out.active_cloud, out.cloud_state, out.view_mode) == (None, None, "none")
    assert out.keep_descriptions == frozenset() and out.reason is None


def test_ch01_a_binding_of_an_unknown_role_rests_with_a_reason() -> None:
    """CH-01: a role other than "primary" (written by a later version) rests
    with a reason; its descriptions stay. A missing role is "primary"."""
    data, options, _cloud = _entry()
    binding = next(iter(data["bindings"]))
    target = data["bindings"][binding]["target_id"]
    options["bindings"][binding]["role"] = "primary"
    assert (
        plant_access(load_configuration(OWNER, data, options))[target].active_cloud
        == binding
    )
    options["bindings"][binding]["role"] = "reserve"
    rests = plant_access(load_configuration(OWNER, data, options))[target]
    assert rests.active_cloud is None and rests.cloud_state is None
    assert rests.dormant == (RestingBinding(binding, "unknown_role"),)
    assert rests.reason == UNKNOWN_ROLE
    assert rests.keep_descriptions == {"000123"}


def test_ch01_of_two_clouds_the_senior_kind_serves(monkeypatch) -> None:
    """CH-01 (INV-03): of two active clouds of a plant the kind with the
    smaller seniority serves, the other rests; with equal rank the binding
    stored first. Nothing is saved (a pure function)."""
    data, options, cloud = _entry()
    first = _second_cloud(data, options, cloud, adapter="pointt")
    target = data["bindings"][first]["target_id"]
    before = deepcopy((data, options))
    access = plant_access(load_configuration(OWNER, data, options))[target]
    assert access.active_cloud == first and access.conflict
    assert access.dormant == (RestingBinding("second", "conflict"),)
    assert access.reason == TWO_CLOUDS and access.cloud_state == "on"
    assert (data, options) == before
    # A senior kind (a smaller number) wins over the app account.
    data["bindings"]["second"]["adapter"] = "senior_cloud"
    senior = replace(access_types.ACCESS_TYPES[CLOUD], kind="senior", seniority=5)
    adapter = access_types.adapter_type("pointt")
    assert adapter is not None
    real_adapter, real_access = (
        plant_access_module.adapter_type,
        plant_access_module.access_type,
    )
    monkeypatch.setattr(
        plant_access_module,
        "adapter_type",
        lambda name: (
            ("senior", adapter[1]) if name == "senior_cloud" else real_adapter(name)
        ),
    )
    monkeypatch.setattr(
        plant_access_module,
        "access_type",
        lambda kind: senior if kind == "senior" else real_access(kind),
    )
    monkeypatch.setattr(
        plant_access_module,
        "is_heating_cloud",
        lambda name: name in ("senior_cloud", "pointt"),
    )
    access = plant_access(load_configuration(OWNER, data, options))[target]
    assert access.active_cloud == "second" and access.conflict
    assert access.cloud_state == "on"
    assert access.dormant == (RestingBinding(first, "conflict"),)


async def test_ch01_resting_bindings_are_never_started(hass) -> None:
    """CH-01 (INV-32): a binding of an unknown role and the junior of two
    clouds never start: the junior's access is idle (no sign-in, no
    request), the resting binding has no source; the entry is not saved."""
    entry, cloud, _target, harness, runtime = build(hass)
    data, options = deepcopy(dict(entry.data)), deepcopy(dict(entry.options))
    first = _second_cloud(data, options, cloud, adapter="pointt")
    reserve = next(
        key
        for key, binding in data["bindings"].items()
        if binding["connection_id"] == cloud
        and binding["adapter"] == "pointt"
        and key != first
    )
    options["bindings"][reserve]["role"] = "reserve"
    hass.config_entries.async_update_entry(entry, data=data, options=options)
    runtime = ConnectionRuntime(
        hass,
        entry,
        {CLOUD: harness.factory, LOCAL_KIND: harness.factory},
        sleep=harness.sleep,
    )
    saved = (deepcopy(dict(entry.data)), deepcopy(dict(entry.options)))
    runtime.start()
    await settle(hass)
    try:
        assert runtime.connection_phase(cloud) is ConnectionPhase.READY
        assert "second" not in harness.drivers
        assert runtime.connection_phase("second") is ConnectionPhase.IDLE
        sources = harness.drivers[cloud][-1].sources
        assert first in sources and reserve not in sources
        assert runtime.source_phase(reserve) is not ConnectionPhase.READY
        assert {
            item.binding_id
            for item in runtime.plant_access(
                data["bindings"][first]["target_id"]
            ).dormant
        } == {"second"}
        assert (dict(entry.data), dict(entry.options)) == saved
    finally:
        await runtime.close()


async def test_ch01_the_epoch_counts_each_change_of_plant_access(hass) -> None:
    """CH-01: plant_access is worked out in the generation fence; the same
    configuration again keeps the epoch, a changed answer counts it up."""
    _entry, cloud, _target, _harness, runtime = build(hass)
    runtime.start()
    await settle(hass)
    try:
        epoch = runtime.arbiter_epoch
        runtime.synchronize(runtime.management.current())
        assert runtime.arbiter_epoch == epoch
        binding = next(
            key
            for key, item in runtime.snapshot.bindings.items()
            if item.connection_id == cloud and item.adapter == "pointt"
        )
        runtime.management.set_binding_enabled(
            runtime.management.edit(cloud), binding, False
        )
        await settle(hass)
        assert runtime.arbiter_epoch == epoch + 1
        assert (
            runtime.plant_access(
                runtime.snapshot.bindings[binding].target_id
            ).cloud_state
            is None
        )
    finally:
        await runtime.close()
    await asyncio.sleep(0)


# ------------------------------- resting bindings elsewhere in the runtime


def _reserve_first() -> tuple[dict, dict, str, str]:
    """The plant's first stored cloud binding has an unknown role (it rests),
    a second app account serves the plant."""
    data, options, cloud = _entry()
    first = _second_cloud(data, options, cloud, adapter="pointt")
    options["bindings"][first]["role"] = "reserve"
    return data, options, first, data["bindings"][first]["target_id"]


def test_ch01_a_resting_binding_never_takes_a_view_over() -> None:
    """CH-01: when a target stops being shown alone, its view goes to the
    cloud binding that serves it, never to a resting one stored before it
    (it would never start or publish)."""
    data, options, first, target = _reserve_first()
    runtime = _runtime(data, options)
    assert runtime.plant_access(target).active_cloud == "second"
    assert runtime.plant_access(target).dormant == (
        RestingBinding(first, "unknown_role"),
    )
    runtime._target_views[target] = SimpleNamespace(retain_for_local=lambda: True)
    runtime._end_target_view(target)
    assert set(runtime._retained) == {"second"}


def test_ch01_the_full_view_waits_for_no_resting_binding() -> None:
    """CH-01: before an iCom system is read in full, the view waits for the
    cloud bindings to stop; of two clouds the junior never started, so
    nothing waits for it."""
    data, options, cloud = _entry()
    first = _second_cloud(data, options, cloud, adapter="pointt")
    target = data["bindings"][first]["target_id"]
    runtime = _runtime(data, options)
    assert runtime.plant_access(target).conflict
    runtime._hand_to_tree(target)
    assert runtime._target_waits[target] == {first}


def test_ch01_a_resting_binding_of_a_switched_off_access_gets_no_view() -> None:
    """CH-01: a switched-off access shows a view without requests (P49) for
    each selected binding, not for one that rests (unknown role)."""
    data, options, cloud = _entry(gateways=("000123", "gateway-b"))
    options["connections"][cloud]["enabled"] = False
    serving, resting = sorted(data["bindings"])
    options["bindings"][resting]["role"] = "reserve"
    runtime = _runtime(data, options, {CLOUD: SimpleNamespace(dormant_view=object())})
    builds: list[Any] = []
    runtime._build = builds.append  # type: ignore[method-assign]
    runtime._start_dormant(cloud, runtime.snapshot.connections[cloud])
    for work in builds:
        work.close()
    assert runtime._dormant == {serving} and len(builds) == 1


def _icom_without_cloud() -> tuple[dict, dict, str]:
    """An iCom system whose cloud access was removed (shown alone)."""
    data, options, cloud = _entry()
    target = next(iter(data["targets"]))
    for key in list(data["bindings"]):
        _remove_binding(data, options, key)
    data["connections"].pop(cloud)
    options["connections"].pop(cloud)
    _add_local(data, options, target, "000123", "icom", 0)
    options["targets"][target]["local_plant"] = True
    return data, options, target


def test_ch01_the_icom_switch_changes_the_view_without_a_new_snapshot() -> None:
    """CH-01: the switch of the iCom view is an input of plant_access; with
    the same snapshot the view mode follows it and the epoch counts up."""
    data, options, target = _icom_without_cloud()
    with patch.object(icom_source, "LOCAL_PLANT_TREE", True):
        runtime = _runtime(data, options)
        snapshot = runtime.snapshot
        assert runtime.plant_access(target).view_mode == "icom_tree"
        epoch = runtime.arbiter_epoch
    with patch.object(icom_source, "LOCAL_PLANT_TREE", False):
        assert runtime.plant_access(target).view_mode == "local_plant"
        assert runtime.snapshot is snapshot
        assert runtime.arbiter_epoch == epoch + 1


async def test_ch01_plant_access_stands_before_anything_stops(hass) -> None:
    """CH-01: synchronize works plant_access out first (generation fence):
    when the switched-off access stops, the new epoch already stands."""
    _entry, cloud, _target, _harness, runtime = build(hass)
    runtime.start()
    await settle(hass)
    try:
        epoch = runtime.arbiter_epoch
        seen: list[int] = []
        stop = runtime._stop_connection

        def stopping(key: str, *, retain: bool = False) -> None:
            seen.append(runtime.arbiter_epoch)
            stop(key, retain=retain)

        runtime._stop_connection = stopping  # type: ignore[method-assign]
        runtime.management.set_enabled(runtime.management.edit(cloud), False)
        await settle(hass)
        assert seen and seen[0] == epoch + 1 == runtime.arbiter_epoch
    finally:
        await runtime.close()


# --------------------------------------------------------------------- AR-15


_WITHOUT_HOME_ASSISTANT = """
import importlib, importlib.abc, sys, types

class Refuse(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name == "homeassistant" or name.startswith("homeassistant."):
            raise ImportError(name)
        return None

sys.meta_path.insert(0, Refuse())
# The package without its __init__ (which sets up the integration).
for name, path in (("custom_components", sys.argv[1]), (sys.argv[2], sys.argv[3])):
    module = types.ModuleType(name)
    module.__path__ = [path]
    sys.modules[name] = module
importlib.import_module(sys.argv[2] + "." + sys.argv[4])
"""
# R-15: the modules without Home Assistant (save_rules: RV-W4 K1; the
# view handover and the notes of the cloud change: OA-7).
WITHOUT_HOME_ASSISTANT = (
    "plant_access",
    "save_rules",
    "target_views",
    "cloud_change_notes",
)


@pytest.mark.parametrize("module", WITHOUT_HOME_ASSISTANT)
def test_ar15_plant_access_imports_no_home_assistant(module: str) -> None:
    """AR-15 (R-15): plant_access.py, save_rules.py, target_views.py and
    cloud_change_notes.py import no Home Assistant module, also not through
    the modules they import (loaded with Home Assistant refused)."""
    tree = ast.parse((PACKAGE / f"{module}.py").read_text("utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            names = [getattr(node, "module", None) or ""]
            names.extend(alias.name for alias in node.names)
            assert not any(name.startswith("homeassistant") for name in names)
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            _WITHOUT_HOME_ASSISTANT,
            str(PACKAGE.parent),
            "custom_components.bosch_buderus_heating",
            str(PACKAGE),
            module,
        ],
        capture_output=True,
        text=True,
        check=False,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr[-2000:]
