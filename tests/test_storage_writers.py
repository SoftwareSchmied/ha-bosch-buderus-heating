"""Only ``_save`` changes accesses and bindings (INV-37: AR-14, OA-U-25).

Bindings and accesses change only through ``ConfigurationManagement._save``.
The other callers of ``async_update_entry`` (plan 3.13) write the options of
their own feature, a narrow patch of renewed sign-in data, the version of a
legacy entry, or convert the storage format (``storage_migration``, the named
exception). The static part freezes every caller and what it passes; the
runtime part checks what the writers that build a new mapping keep.
"""

from __future__ import annotations

import ast
from copy import deepcopy
from pathlib import Path

from custom_components.bosch_buderus_heating.const import PollingProfile
from custom_components.bosch_buderus_heating.repairs import (
    REPAIR_SPECS,
    ManagedRepairFlow,
    RateLimitRepairFlow,
    RepairContext,
)
from custom_components.bosch_buderus_heating.wallbox_options import (
    OPTION_WALLBOXES,
    SETTINGS,
    migrated_options,
)
from tests.test_configuration_access import NEW, configured

PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
# The migration of the storage format may write data and options as a whole.
MIGRATION = "storage_migration.py"
# Every caller of ``async_update_entry`` (file, function) with the keywords
# it passes and how often; the list only shrinks.
CALLERS: dict[tuple[str, str], tuple[int, frozenset[str]]] = {
    ("__init__.py", "_migrate_preview_devices"): (1, frozenset({"version"})),
    ("auth_lifecycle.py", "entry_auth.persist_tokens"): (1, frozenset({"data"})),
    (
        "component_devices_flow.py",
        "ComponentDevicesOptionsFlow.async_step_components",
    ): (
        1,
        frozenset({"options"}),
    ),
    ("config_flow.py", "BoschBuderusOptionsFlow.async_step_notifications"): (
        1,
        frozenset({"options"}),
    ),
    ("configuration_management.py", "ConfigurationManagement._save"): (
        2,
        frozenset({"data", "options", "minor_version"}),
    ),
    ("recordings_flow.py", "RecordingsOptionsFlow.async_step_recordings"): (
        1,
        frozenset({"options"}),
    ),
    ("recordings_flow.py", "RecordingsOptionsFlow.async_step_recordings_delete"): (
        1,
        frozenset({"options"}),
    ),
    ("repairs.py", "RateLimitRepairFlow.async_step_confirm"): (
        1,
        frozenset({"options"}),
    ),
    (MIGRATION, "migrate_entry_storage"): (
        2,
        frozenset({"data", "options", "version", "minor_version"}),
    ),
    ("wallbox_flow.py", "WallboxOptionsFlow._save_wallbox_settings"): (
        1,
        frozenset({"options"}),
    ),
    ("wallbox_options.py", "async_migrate_wallbox_settings"): (
        1,
        frozenset({"options"}),
    ),
}
# Who may pass ``data``: the owner of saves, the narrow patch of renewed
# sign-in data (checked below) and the migration.
DATA_WRITERS = {
    ("configuration_management.py", "ConfigurationManagement._save"),
    ("auth_lifecycle.py", "entry_auth.persist_tokens"),
    (MIGRATION, "migrate_entry_storage"),
}
# Options built by a function the runtime part checks.
CHECKED_BUILDERS = {"migrated_options", "polling_options"}


def _calls() -> dict[tuple[str, str], list[ast.Call]]:
    found: dict[tuple[str, str], list[ast.Call]] = {}

    def visit(node: ast.AST, rel: str, scope: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            inner = scope
            if isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                inner = (*scope, child.name)
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr == "async_update_entry"
            ):
                found.setdefault((rel, ".".join(scope)), []).append(child)
            visit(child, rel, inner)

    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(PACKAGE).as_posix()
        visit(ast.parse(path.read_text("utf-8")), rel, ())
    return found


def _function(rel: str, qualname: str) -> ast.AST:
    node: ast.AST = ast.parse((PACKAGE / rel).read_text("utf-8"))
    for name in qualname.split("."):
        node = next(
            child
            for child in ast.walk(node)
            if isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef)
            and child.name == name
        )
    return node


def _keeps_the_options(call: ast.Call, function: ast.AST) -> bool:
    """The options passed are the entry's options with one feature changed:
    ``{**entry.options, …}``, a copy ``dict(entry.options)`` changed in place,
    or the result of a builder the runtime part checks."""
    value = next(item.value for item in call.keywords if item.arg == "options")

    def kept(node: ast.expr) -> bool:
        if isinstance(node, ast.Dict):
            return (
                bool(node.keys)
                and node.keys[0] is None
                and isinstance(node.values[0], ast.Attribute)
                and node.values[0].attr == "options"
            )
        if isinstance(node, ast.Call):
            func = node.func
            name = (
                func.attr
                if isinstance(func, ast.Attribute)
                else getattr(func, "id", "")
            )
            if name == "dict":
                return (
                    len(node.args) == 1
                    and isinstance(node.args[0], ast.Attribute)
                    and node.args[0].attr == "options"
                )
            return name in CHECKED_BUILDERS
        return False

    if isinstance(value, ast.Name):
        sources = [
            node.value
            for node in ast.walk(function)
            if isinstance(node, ast.Assign)
            and any(
                isinstance(target, ast.Name) and target.id == value.id
                for target in node.targets
            )
        ]
        return bool(sources) and all(kept(source) for source in sources)
    return kept(value)


def test_ar14_every_caller_of_async_update_entry_is_known() -> None:
    """AR-14 (INV-37): every caller of async_update_entry, with what it passes;
    the frozen list only shrinks."""
    found = {
        key: (
            len(calls),
            frozenset(item.arg for call in calls for item in call.keywords if item.arg),
        )
        for key, calls in _calls().items()
    }
    assert found == CALLERS


def test_ar14_only_save_the_sign_in_patch_and_the_migration_write_data() -> None:
    """AR-14 (INV-37): data, and with it accesses and bindings, are written only
    by _save, the narrow patch of renewed sign-in data and the migration."""
    writers = {
        key
        for key, calls in _calls().items()
        for call in calls
        if any(item.arg == "data" for item in call.keywords)
    }
    assert writers == DATA_WRITERS


def test_ar14_every_options_writer_keeps_the_other_options() -> None:
    """AR-14 (INV-37): an options writer other than _save and the migration
    passes the entry's options with only its own feature changed, so the
    sections of accesses and bindings stay as they are."""
    open_writers = []
    for (rel, qualname), calls in _calls().items():
        if (rel, qualname) in DATA_WRITERS:
            continue
        function = _function(rel, qualname)
        for call in calls:
            if any(item.arg == "options" for item in call.keywords) and not (
                _keeps_the_options(call, function)
            ):
                open_writers.append((rel, qualname))
    assert open_writers == []


def test_ar14_save_is_called_only_by_the_commit_of_the_command_layer() -> None:
    """AR-14 (INV-37, CH-06): of the owner of saves and its command layer
    only ``_commit`` calls ``_save`` (other modules' ``_save`` are stores)."""
    callers = set()
    for path in (
        PACKAGE / "configuration_management.py",
        PACKAGE / "access_commands.py",
    ):
        tree = ast.parse(path.read_text("utf-8"))
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            for node in ast.walk(function):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "_save"
                ):
                    callers.add((path.name, function.name))
    assert callers == {("configuration_management.py", "_commit")}


def _sections(mapping: dict) -> dict:
    return {key: mapping.get(key) for key in ("connections", "bindings", "targets")}


async def test_oa_u_25_renewed_sign_in_data_change_only_the_renewed_access(
    hass,
) -> None:
    """OA-U-25: the patch of renewed sign-in data keeps every access, binding
    and target; only the credentials of the renewed access change."""
    entry, configuration = configured(hass)
    before = deepcopy(dict(entry.data))
    data = configuration.rotated_data(
        configuration.context(), configuration.tokens(), NEW
    )
    assert data is not None
    key = configuration.connection_id
    assert data["bindings"] == before["bindings"]
    assert data["targets"] == before["targets"]
    assert set(data["connections"]) == set(before["connections"])
    for name, access in data["connections"].items():
        old = before["connections"][name]
        if name != key:
            assert access == old
            continue
        assert {k: v for k, v in access.items() if k != "credentials"} == {
            k: v for k, v in old.items() if k != "credentials"
        }
        assert access["credentials"] != old["credentials"]


async def test_oa_u_25_the_wallbox_move_keeps_accesses_and_bindings(hass) -> None:
    """OA-U-25: moving the wallbox settings into their blocks keeps the
    sections of accesses, bindings and targets."""
    entry, _configuration = configured(hass)
    options = {**deepcopy(dict(entry.options)), next(iter(SETTINGS)): 16}
    moved = migrated_options(options, {"wallbox-gateway"})
    assert moved is not None and OPTION_WALLBOXES in moved
    assert _sections(moved) == _sections(options)


async def test_oa_u_25_the_profile_patch_runs_only_for_a_legacy_entry(hass) -> None:
    """OA-U-25: the polling profile patch of the repair flow (it rewrites a
    setting of an access) opens only for an entry before version 4; an entry
    of version 4 gets the flow that saves through _save."""
    entry, configuration = configured(hass)
    spec = REPAIR_SPECS["repeated_rate_limit_"]
    context = RepairContext(
        hass,
        "x",
        {"entry_id": entry.entry_id, "connection_id": configuration.connection_id},
        entry.entry_id,
        entry,
    )
    assert spec.flow is not None and spec.legacy_flow is not None
    assert isinstance(spec.flow(context), ManagedRepairFlow)
    assert isinstance(spec.legacy_flow(context), RateLimitRepairFlow)
    assert PollingProfile.CLOUD_FRIENDLY in PollingProfile
