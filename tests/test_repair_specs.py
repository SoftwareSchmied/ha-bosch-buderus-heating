"""AR-06 (R-6) and ``REPAIR_SPECS`` (plan 6.6, package R9).

Every repair note of the integration has its spec: the prefix of its issue
IDs, its scope, the translation key of each cause and, when it is fixable,
its flow. Each key has its English and German text; every place that raises
a note uses a key of a spec, and every prefix constant is the prefix of a
spec. No prefix starts another, so an issue ID names exactly one spec.
"""

from __future__ import annotations

import ast
import importlib
import json
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

import pytest

from custom_components.bosch_buderus_heating import repairs
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.repair_scope import repair_id
from custom_components.bosch_buderus_heating.repairs import (
    REPAIR_SPECS,
    InvalidRepairFlow,
    ManagedRepairFlow,
    RepairContext,
    repair_spec,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_access_commands import managed

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "custom_components" / "bosch_buderus_heating"
MODULE = "custom_components.bosch_buderus_heating"


def _issues(path: Path) -> dict[str, dict]:
    return json.loads(path.read_text("utf-8")).get("issues", {})


def _keys() -> dict[str, str]:
    """Each translation key of a spec, with the prefix of its spec."""
    found: dict[str, str] = {}
    for prefix, spec in REPAIR_SPECS.items():
        for key in spec.variants.values():
            assert key not in found, f"{key} in two specs"
            found[key] = prefix
    return found


def _module(path: Path) -> str:
    return MODULE + "." + ".".join(path.relative_to(PACKAGE).with_suffix("").parts)


def _resolved(node: ast.AST, module: object) -> list[str] | None:
    """The string values an expression stands for, None when unknown."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return [node.value]
    if isinstance(node, ast.Name) and isinstance(getattr(module, node.id, None), str):
        return [getattr(module, node.id)]
    if isinstance(node, ast.IfExp):
        body, other = _resolved(node.body, module), _resolved(node.orelse, module)
        return None if body is None or other is None else body + other
    # A key looked up in a table of the module: every key of the table.
    if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name):
        table = getattr(module, node.value.id, None)
        if isinstance(table, Mapping) and all(
            isinstance(item, str) for item in table.values()
        ):
            return list(table.values())
    return None


def _raised_keys() -> tuple[set[str], list[str]]:
    """The translation keys of every ``async_create_issue`` call, and the calls
    whose key is worked out at run time."""
    keys: set[str] = set()
    open_calls: list[str] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text("utf-8"))
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "async_create_issue"
        ]
        if not calls:
            continue
        module = importlib.import_module(_module(path))
        for call in calls:
            value = next(
                (item.value for item in call.keywords if item.arg == "translation_key"),
                None,
            )
            found = None if value is None else _resolved(value, module)
            if found is None:
                open_calls.append(f"{path.name}:{call.lineno}")
            else:
                keys.update(found)
    return keys, open_calls


def test_ar06_every_note_has_its_spec_and_both_texts() -> None:
    """AR-06: every note of strings.json belongs to exactly one spec, every key
    of a spec has its text in strings.json, English and German."""
    keys = _keys()
    strings = _issues(PACKAGE / "strings.json")
    english = _issues(PACKAGE / "translations" / "en.json")
    german = _issues(PACKAGE / "translations" / "de.json")
    assert set(keys) == set(strings)
    for key in keys:
        assert english.get(key, {}).get("title"), key
        assert german.get(key, {}).get("title"), key


def test_ar06_every_raised_note_uses_a_key_of_a_spec() -> None:
    """AR-06: each place that raises a note uses the key of a spec; the few
    keys worked out at run time are known places (pages, causes)."""
    raised, open_calls = _raised_keys()
    assert raised <= set(_keys()), raised - set(_keys())
    assert len(raised) >= 15
    assert sorted(item.split(":")[0] for item in open_calls) == [
        "coordinator.py",  # the system notice and the refusal of the cloud data
        "coordinator.py",
        "entity_id_names.py",
        "local_only_heal.py",
        "managed_local.py",
        "missing_controls.py",
    ]


def test_ar06_every_prefix_constant_is_a_spec() -> None:
    """AR-06: the issue ID prefixes the modules define are the prefixes of
    specs, and each prefix written into the table equals its module's."""
    expected = {
        ("const", "RATE_LIMIT_ISSUE_PREFIX"),
        ("const", "FIRMWARE_ISSUE_PREFIX"),
        ("const", "GATEWAY_EXCHANGE_ISSUE_PREFIX"),
        ("const", "PRECONDITION_ISSUE_PREFIX"),
        ("const", "LOCAL_START_ISSUE_PREFIX"),
        ("const", "LOCAL_ADDRESS_ISSUE_PREFIX"),
        ("const", "SIGN_IN_ANSWER_LOST_ISSUE_PREFIX"),
        ("const", "SYSTEM_NOTICE_ISSUE_PREFIX"),
        ("const", "MISSING_CONTROLS_ISSUE_PREFIX"),
        ("configuration_management", "TARGETS_NOT_FOUND_PREFIX"),
        ("faults", "FAULT_SOURCE_ISSUE_PREFIX"),
        ("icom_address", "ISSUE_PREFIX"),
        ("icom_private_passcode", "ISSUE_PREFIX"),
        ("managed_entry", "SETUP_ISSUE_PREFIX"),
        ("recordings.manager", "ISSUE_PREFIX"),
        ("room_controller_support", "ISSUE_PREFIX"),
        ("unknown_access", "UNKNOWN_ACCESS_ISSUE_PREFIX"),
        ("unknown_access", "UNKNOWN_KIND_ISSUE_PREFIX"),
        ("unknown_access", "TWO_CLOUDS_ISSUE_PREFIX"),
    }
    for module, name in expected:
        value = getattr(importlib.import_module(f"{MODULE}.{module}"), name)
        assert value in REPAIR_SPECS, (module, name)
    built = {
        ("icom_source", "REFUSAL_NOTE"),
        ("local_only_heal", "CONTINUED_ISSUE"),
        ("local_only_heal", "KEPT_ISSUE"),
        ("entity_id_names", "RENAMED_ISSUE"),
        ("entity_id_names", "KEPT_ISSUE"),
        ("hybrid_gateway_update", "ISSUE_KEY"),
        ("cooling_gateway_update", "ISSUE_KEY"),
    }
    for module, name in built:
        value = getattr(importlib.import_module(f"{MODULE}.{module}"), name)
        assert value + "_" in REPAIR_SPECS, (module, name)
    defined = {
        node.targets[0].id if isinstance(node, ast.Assign) else node.target.id
        for path in PACKAGE.rglob("*.py")
        for node in ast.parse(path.read_text("utf-8")).body
        if isinstance(node, ast.Assign | ast.AnnAssign)
        and isinstance(
            target := node.targets[0] if isinstance(node, ast.Assign) else node.target,
            ast.Name,
        )
        and target.id.endswith("ISSUE_PREFIX")
    }
    assert defined <= {name for _, name in expected}, defined


def test_r9_s03_no_prefix_starts_another_and_each_id_names_one_spec() -> None:
    """R9-S03: an issue ID names exactly one spec; an unknown one none."""
    prefixes = list(REPAIR_SPECS)
    for first in prefixes:
        for second in prefixes:
            assert first == second or not second.startswith(first), (first, second)
    for prefix, spec in REPAIR_SPECS.items():
        assert spec.prefix == prefix
        assert repair_spec(prefix + "abc") is spec
    assert repair_spec("someone_else_abc") is None


def test_r9_s04_a_fixable_note_has_a_flow_and_only_it() -> None:
    """R9-S04: a spec has a flow exactly when one of its keys is fixable."""
    strings = _issues(PACKAGE / "strings.json")
    for prefix, spec in REPAIR_SPECS.items():
        fixable = any("fix_flow" in strings[key] for key in spec.variants.values())
        has_flow = spec.flow is not None or spec.legacy_flow is not None
        assert fixable == has_flow, prefix


async def test_r9_s05_a_spec_for_some_kinds_refuses_another_access(hass) -> None:
    """R9-S05: ``kinds`` (OA-RES variants): a spec for local accesses does not
    open its flow for a cloud access, the same spec for any kind does."""
    entry, _manager, cloud = managed(hass)
    spec = REPAIR_SPECS["repeated_rate_limit_"]
    data = {"entry_id": entry.entry_id, "connection_id": cloud}
    issue_id = repair_id("repeated_rate_limit_", entry, cloud)
    context = RepairContext(hass, issue_id, data, entry.entry_id, entry)
    assert spec.fits(context)
    assert not replace(spec, kinds=frozenset({"k40_local"})).fits(context)
    assert replace(spec, kinds=frozenset({"singlekey_cloud"})).fits(context)
    assert not spec.fits(replace(context, issue_id=issue_id + "x"))
    flow = await repairs.async_create_fix_flow(hass, issue_id, data)
    assert isinstance(flow, ManagedRepairFlow)
    removed = MockConfigEntry(domain=DOMAIN, entry_id="other", version=4)
    flow = await repairs.async_create_fix_flow(
        hass, issue_id, {"entry_id": removed.entry_id, "connection_id": cloud}
    )
    assert isinstance(flow, repairs.RateLimitRepairFlow)


@pytest.mark.parametrize("data", [None, {}, {"entry_id": 5}])
async def test_r9_s06_without_an_entry_only_the_statistics_note_opens(
    hass, data
) -> None:
    """R9-S06: a note of an entry with no entry in its data opens nothing."""
    for prefix in REPAIR_SPECS:
        flow = await repairs.async_create_fix_flow(hass, prefix + "x", data)
        assert isinstance(flow, InvalidRepairFlow), prefix


def _persistence() -> tuple[dict[str, set[bool]], list[str]]:
    """Per translation key, the values of ``is_persistent`` its raising calls
    pass (False when left out), and the calls with a key worked out at run
    time that pass True."""
    found: dict[str, set[bool]] = {}
    open_persistent: list[str] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        tree = ast.parse(path.read_text("utf-8"))
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "async_create_issue"
        ]
        if not calls:
            continue
        module = importlib.import_module(_module(path))
        for call in calls:
            keywords = {item.arg: item.value for item in call.keywords}
            flag = keywords.get("is_persistent")
            assert flag is None or isinstance(flag, ast.Constant), (
                path.name,
                call.lineno,
            )
            persistent = flag is not None and flag.value is True
            key = keywords.get("translation_key")
            values = None if key is None else _resolved(key, module)
            if values is None:
                if persistent:
                    open_persistent.append(f"{path.name}:{call.lineno}")
                continue
            for value in values:
                found.setdefault(value, set()).add(persistent)
    return found, open_persistent


def test_r9_s23_persistent_specs_are_the_notes_raised_as_persistent() -> None:
    """R9-S23 (RV-R9 K2): ``RepairSpec.persistent`` matches the
    ``is_persistent`` of every place that raises a note of the spec; a
    persistent spec is raised as persistent somewhere, no other spec is."""
    keys = _keys()
    found, open_persistent = _persistence()
    assert open_persistent == []
    for key, flags in found.items():
        spec = REPAIR_SPECS[keys[key]]
        assert flags == {spec.persistent}, (key, flags)
    persistent = {prefix for prefix, spec in REPAIR_SPECS.items() if spec.persistent}
    assert persistent == {keys[key] for key, flags in found.items() if True in flags}
    assert persistent  # the note of systems a sign-in did not find
