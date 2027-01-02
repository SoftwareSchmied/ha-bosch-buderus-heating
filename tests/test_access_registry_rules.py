"""Architecture rules R-1 and R-2 and the registry of the kinds of access.

AR-01: the values of kinds, adapters, markers and brands are written out only
in the registry files; the places of today are a frozen list that only
shrinks. The registry itself keeps today's values and names the dialog steps
of each kind. AR-02: only the configuration layer reads ``connections``,
``targets`` and ``bindings`` from ``entry.data``/``entry.options``; the
places of today are a frozen list as well.

The frozen lists: tests/fixtures/architecture/frozen_places.json. After a
place is removed, lower its count there (the test names it).
"""

from __future__ import annotations

import ast
import importlib
import json
import subprocess
import sys
from collections import Counter
from collections.abc import Iterator
from dataclasses import fields
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

from custom_components.bosch_buderus_heating import access_behaviors, access_types
from custom_components.bosch_buderus_heating.access_types import (
    ACCESS_TYPES,
    ICOM_ACCESS_MARKER,
    LOCAL_ACCESS_MARKER,
    access_type,
    adapter_type,
    forgettable_adapter,
    inventory_family,
    is_cloud_kind,
    is_heating_cloud,
    reauthenticates,
)
from custom_components.bosch_buderus_heating.bacon.models import account_key
from custom_components.bosch_buderus_heating.config_flow import (
    BoschBuderusConfigFlow,
)
from custom_components.bosch_buderus_heating.configuration import (
    CLOUD_KIND,
    LOCAL_KIND,
    STORAGE_MINOR_VERSION,
    ConfigurationError,
    load_configuration,
)
from custom_components.bosch_buderus_heating.configuration_migration import (
    convert_legacy_configuration,
)
from custom_components.bosch_buderus_heating.connection_flow import (
    ConnectionOptionsFlow,
)
from custom_components.bosch_buderus_heating.connection_status import _TEXTS
from custom_components.bosch_buderus_heating.icom_access import ICOM_ACCESS_KEY
from custom_components.bosch_buderus_heating.local_credentials import (
    LOCAL_STORAGE_MINOR_VERSION,
)
from custom_components.bosch_buderus_heating.managed_entry import ManagedEntry
from custom_components.bosch_buderus_heating.pointt.models import Brand

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "custom_components" / "bosch_buderus_heating"
FROZEN = ROOT / "tests" / "fixtures" / "architecture" / "frozen_places.json"
OPEN_WEB_API = "open_web_api"

# R-1: the files that may write the values out (Plan 3.21).
R1_ALLOWED = frozenset(
    {
        "access_types.py",
        "access_matrix.py",
        "storage_migration.py",
        "configuration_migration.py",
        "storage_compat.py",
    }
)
# A provider package may name its own adapter.
R1_OWN_NAMES = {
    "pointt/": frozenset({"pointt"}),
    "bacon/": frozenset({"bacon"}),
    "open_web_api/": frozenset({"open_web_api"}),
}
# The constants of the kinds, and reads of a binding's adapter and of the
# option "local_plant" (new code asks the registry or plant_access()).
R1_NAMES = frozenset({"CLOUD_KIND", "LOCAL_KIND"})
R1_ATTRIBUTES = frozenset({"adapter", "local_plant", *R1_NAMES})
R1_OPTIONS = frozenset({"local_plant"})
# plant_access() is the one place that reads a binding's adapter (asking the
# registry) and the mark "local_plant" for the other code (Plan 3.4, R-1);
# it also names the view mode "local_plant". Fixed upper limits: a further
# place there counts like anywhere else.
R1_ANSWERS = {"plant_access.py": {"attribute:adapter": 2, "value:local_plant": 4}}
# R-2: the configuration layer (ConfigurationSnapshot, ConfigurationManagement).
R2_ALLOWED = frozenset({"configuration.py", "configuration_management.py"})
R2_KEYS = frozenset({"connections", "targets", "bindings"})


def _registry_values() -> frozenset[str]:
    """Every kind, adapter, marker and brand of the registry."""
    return frozenset(
        value
        for access in ACCESS_TYPES.values()
        for value in (
            access.kind,
            *access.adapters,
            *access.markers,
            *access.brands,
        )
    )


def _modules() -> Iterator[tuple[str, ast.Module]]:
    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(PACKAGE).as_posix()
        yield rel, ast.parse(path.read_text(encoding="utf-8"), filename=rel)


def r1_places() -> dict[str, dict[str, int]]:
    """Per file, how often each value, constant or attribute occurs."""
    values = _registry_values() | R1_OPTIONS
    found: dict[str, dict[str, int]] = {}
    for rel, tree in _modules():
        if rel in R1_ALLOWED:
            continue
        own = next(
            (names for prefix, names in R1_OWN_NAMES.items() if rel.startswith(prefix)),
            frozenset(),
        )
        counts: Counter[str] = Counter()
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and node.value in values - own
            ):
                counts["value:" + node.value] += 1
            elif isinstance(node, ast.Name) and node.id in R1_NAMES:
                counts["name:" + node.id] += 1
            elif isinstance(node, ast.Attribute) and node.attr in R1_ATTRIBUTES:
                counts["attribute:" + node.attr] += 1
        for token, limit in R1_ANSWERS.get(rel, {}).items():
            counts[token] -= min(counts[token], limit)
            if not counts[token]:
                del counts[token]
        if counts:
            found[rel] = dict(sorted(counts.items()))
    return found


def _reads_store(node: ast.AST) -> bool:
    """An expression that reads ``<something>.data`` or ``.options``."""
    return any(
        isinstance(sub, ast.Attribute)
        and sub.attr in ("data", "options")
        and isinstance(sub.ctx, ast.Load)
        for sub in ast.walk(node)
    )


def _key(node: ast.AST) -> str | None:
    return (
        node.value if isinstance(node, ast.Constant) and node.value in R2_KEYS else None
    )


def r2_places() -> dict[str, dict[str, int]]:
    """Per file, reads of connections/targets/bindings from entry data or
    options: directly (``entry.options["bindings"]``,
    ``entry.data.get("connections")``, ``f(entry.data, "targets")``) or
    through a local name assigned from them."""
    found: dict[str, dict[str, int]] = {}
    for rel, tree in _modules():
        if rel in R2_ALLOWED:
            continue
        counts: Counter[str] = Counter()
        for node in ast.walk(tree):
            if isinstance(node, ast.Subscript):
                if (
                    isinstance(node.value, ast.Attribute)
                    and node.value.attr in ("data", "options")
                    and (key := _key(node.slice))
                ):
                    counts[key] += 1
            elif isinstance(node, ast.Call):
                keys = [key for arg in node.args if (key := _key(arg))]
                if keys and (
                    (
                        isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Attribute)
                        and node.func.value.attr in ("data", "options")
                    )
                    or any(
                        isinstance(arg, ast.Attribute)
                        and arg.attr in ("data", "options")
                        for arg in node.args
                    )
                ):
                    counts[keys[0]] += 1
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                continue
            aliases = {
                target.id
                for node in ast.walk(function)
                if isinstance(node, ast.Assign)
                and _reads_store(node.value)
                and not any(_key(sub) for sub in ast.walk(node.value))
                for target in node.targets
                if isinstance(target, ast.Name)
            }
            for node in ast.walk(function) if aliases else ():
                if (
                    isinstance(node, ast.Subscript)
                    and isinstance(node.value, ast.Name)
                    and node.value.id in aliases
                    and (key := _key(node.slice))
                ) or (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and isinstance(node.func.value, ast.Name)
                    and node.func.value.id in aliases
                    and node.args
                    and (key := _key(node.args[0]))
                ):
                    counts["via name:" + key] += 1
        if counts:
            found[rel] = dict(sorted(counts.items()))
    return found


def _compare(rule: str, now: dict[str, dict[str, int]]) -> None:
    frozen: dict[str, dict[str, int]] = json.loads(FROZEN.read_text("utf-8"))[rule]
    grown = {
        f"{rel} {token}: {count} > {frozen.get(rel, {}).get(token, 0)}"
        for rel, counts in now.items()
        for token, count in counts.items()
        if count > frozen.get(rel, {}).get(token, 0)
    }
    assert not grown, f"{rule}: new places (ask the registry instead): {grown}"
    shrunk = {
        f"{rel} {token}: {count} -> {now.get(rel, {}).get(token, 0)}"
        for rel, counts in frozen.items()
        for token, count in counts.items()
        if count > now.get(rel, {}).get(token, 0)
    }
    assert not shrunk, f"{rule}: lower the frozen list: {shrunk}"


def test_ar01_values_of_kinds_only_in_registry_files() -> None:
    """AR-01: kind, adapter, marker and brand values, the kind constants and
    reads of ``.adapter``/``local_plant`` outside the registry files only
    at the frozen places of today; the list only shrinks."""
    _compare("R-1", r1_places())


def test_ar02_only_the_configuration_layer_reads_stored_accesses() -> None:
    """AR-02: ``connections``, ``targets`` and ``bindings`` are read from
    entry data or options only by the configuration layer, apart from the
    frozen places of today; the list only shrinks."""
    _compare("R-2", r2_places())


def test_ar01_registry_matches_todays_values() -> None:
    """AR-01: the registry keeps today's kinds, adapters and rules, and its
    helpers answer as the literal checks they replace."""
    # OA-3 adds the row of the Open Web API at the end (offered off).
    assert tuple(ACCESS_TYPES) == (CLOUD_KIND, LOCAL_KIND, OPEN_WEB_API)
    assert all(key == access.kind for key, access in ACCESS_TYPES.items())
    kinds = (CLOUD_KIND, LOCAL_KIND, OPEN_WEB_API, "other")
    assert [is_cloud_kind(kind) for kind in kinds] == [True, False, True, False]
    adapters = ("pointt", "bacon", "k40_local", OPEN_WEB_API, "other")
    assert {adapter: is_heating_cloud(adapter) for adapter in adapters} == {
        "pointt": True,
        "bacon": False,
        "k40_local": False,
        OPEN_WEB_API: True,
        "other": False,
    }
    # The adapters the stored inventory accepts, with their family.
    assert {adapter: inventory_family(adapter) for adapter in adapters} == {
        "pointt": "pointt",
        "bacon": "bacon",
        "k40_local": "k40_local",
        OPEN_WEB_API: "pointt",
        "other": None,
    }
    # The kind and identity namespace a binding of each adapter needs.
    assert {
        adapter: (found[0], found[1].namespaces)
        for adapter in adapters
        if (found := adapter_type(adapter)) is not None
    } == {
        "pointt": (CLOUD_KIND, ("pointt_gateway",)),
        "bacon": (CLOUD_KIND, ("bacon_device",)),
        "k40_local": (LOCAL_KIND, ("local_system_gateway",)),
        OPEN_WEB_API: (OPEN_WEB_API, ("pointt_gateway", "open_web_api_gateway")),
    }
    assert adapter_type("other") is None
    assert access_type("other") is None
    assert [forgettable_adapter(a) for a in adapters[:4]] == [True, True, False, True]
    assert [reauthenticates(kind) for kind in kinds] == [True, False, True, False]
    cloud, local = ACCESS_TYPES[CLOUD_KIND], ACCESS_TYPES[LOCAL_KIND]
    assert cloud.brands == tuple(brand.value for brand in Brand)
    assert local.markers == (LOCAL_ACCESS_MARKER, ICOM_ACCESS_MARKER)
    assert cloud.namespaces == ("pointt_gateway", "bacon_device")
    assert dict(cloud.families) == {"pointt": "pointt", "bacon": "bacon"}
    assert ICOM_ACCESS_MARKER == ICOM_ACCESS_KEY
    assert (cloud.min_minor, local.min_minor) == (
        STORAGE_MINOR_VERSION,
        LOCAL_STORAGE_MINOR_VERSION,
    )
    assert (cloud.max_global, cloud.seniority, cloud.quota_policy) == (1, 10, None)
    assert local.quota_policy is None
    web = ACCESS_TYPES[OPEN_WEB_API]
    assert (web.role_in_plant, web.seniority, web.min_minor) == ("cloud", 20, 3)
    # Offered since OA-ON; the backup role is not offered yet (OA-RES).
    assert (web.offered, web.reserve_role, web.reserve_offered) == (True, True, False)
    assert [access.offered for access in (cloud, local)] == [True, True]
    assert not any(access.reserve_role for access in (cloud, local))


def test_ar01_every_kind_names_its_steps_and_behaviour() -> None:
    """AR-01: each row names dialog steps the setup flow has, a credential
    check and a driver factory; the app account is renewed through Home
    Assistant's reauthentication as today. Rows are data only."""
    for kind, access in ACCESS_TYPES.items():
        for name in (access.credential_step, access.reauth_step):
            # A row offered off (dark) may name steps a later package builds.
            if name is not None and access.offered:
                assert callable(getattr(BoschBuderusConfigFlow, f"async_step_{name}"))
        assert access.credential_step is not None, kind
        assert access.credentials_schema in access_behaviors.CREDENTIAL_CHECKS
        assert access_behaviors.credential_check(kind) is not None
        assert not any(
            callable(getattr(access, item.name)) for item in fields(access)
        ), kind
    assert ACCESS_TYPES[CLOUD_KIND].reauth_step == "reauth_confirm"
    assert ACCESS_TYPES[LOCAL_KIND].reauth_step is None
    flow = BoschBuderusConfigFlow()
    assert flow.access_step(CLOUD_KIND, "reauth") == flow.async_step_reauth_confirm
    assert flow.access_step(CLOUD_KIND, "credential") == flow.async_step_cloud
    assert flow.access_step(LOCAL_KIND, "reauth") is None
    assert flow.access_step("other", "reauth") is None
    assert access_behaviors.credential_check("other") is None
    # The row of the Open Web API, offered since OA-ON: its steps.
    assert flow.access_step(OPEN_WEB_API, "credential") == (
        flow.async_step_open_web_api_intro
    )
    assert flow.access_step(OPEN_WEB_API, "reauth") == (
        flow.async_step_open_web_api_reauth
    )


def test_ar01_driver_factories_follow_the_registry() -> None:
    """AR-01: one driver factory per kind, built from the registry rows."""
    from custom_components.bosch_buderus_heating.managed_cloud import (
        CloudDriverFactory,
    )
    from custom_components.bosch_buderus_heating.managed_local import (
        LocalDriverFactory,
    )
    from custom_components.bosch_buderus_heating.managed_open_web_api import (
        OpenWebApiDriverFactory,
    )

    hass, entry, runtime = object(), object(), object()
    factories = access_behaviors.driver_factories(hass, entry, lambda: runtime)
    assert list(factories) == list(ACCESS_TYPES)
    assert isinstance(factories[CLOUD_KIND], CloudDriverFactory)
    assert isinstance(factories[LOCAL_KIND], LocalDriverFactory)
    assert isinstance(factories[OPEN_WEB_API], OpenWebApiDriverFactory)
    assert all(
        (factory.hass, factory.entry) == (hass, entry) for factory in factories.values()
    )


def test_ar01_factories_load_with_the_integration_not_in_the_event_loop(
    monkeypatch,
) -> None:
    """AR-01: Home Assistant lets import_module run in the event loop only for
    a name already in sys.modules. Importing the integration (in a fresh
    process, as Home Assistant does in its executor) loads the module of every
    driver factory, and building the factories asks only for those full
    names; a relative name is never in sys.modules and warned on every start."""
    code = (
        "import sys, custom_components.bosch_buderus_heating\n"
        "from custom_components.bosch_buderus_heating import access_behaviors as a\n"
        "print(sorted(a.factory_module(n) in sys.modules for n in a.DRIVER_FACTORIES))"
    )
    done = subprocess.run(
        [sys.executable, "-c", code],
        cwd=PACKAGE.parents[1],
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert done.stdout.strip() == "[True, True, True]", done.stderr[-2000:]

    asked: list[str] = []

    def as_home_assistant_allows(name: str, package: str | None = None) -> Any:
        assert package is None and name in sys.modules, name
        asked.append(name)
        return importlib.import_module(name)

    monkeypatch.setattr(access_behaviors, "import_module", as_home_assistant_allows)
    access_behaviors.driver_factories(object(), object(), lambda: object())
    assert sorted(asked) == sorted(
        access_behaviors.factory_module(access.driver_factory)
        for access in ACCESS_TYPES.values()
    )


def test_ar01_registry_modules_import_no_home_assistant() -> None:
    """AR-01: the registry, its behaviour table and the flow mixin import no
    Home Assistant module at module level (Plan 3.4)."""
    for name in ("access_types.py", "access_behaviors.py", "access_steps.py"):
        tree = ast.parse((PACKAGE / name).read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Import | ast.ImportFrom):
                module = getattr(node, "module", None) or ""
                names = [alias.name for alias in node.names]
                assert not module.startswith("homeassistant"), name
                assert not any(n.startswith("homeassistant") for n in names), name


def test_ar15_the_platform_gate_imports_no_home_assistant() -> None:
    """AR-15 (R-15, RV-W3 K4): the platform gate imports no Home Assistant
    module, also not inside functions, and loads with Home Assistant refused."""
    from tests.test_open_web_api_architecture import run_alone

    tree = ast.parse((PACKAGE / "platform_gate.py").read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import | ast.ImportFrom):
            names = [getattr(node, "module", None) or ""]
            names.extend(alias.name for alias in node.names)
            assert not any(name.startswith("homeassistant") for name in names)
    result = run_alone("import custom_components.bosch_buderus_heating.platform_gate\n")
    assert result.returncode == 0, result.stderr[-2000:]


def test_ar01_adapter_names_are_unique_across_kinds() -> None:
    """AR-01: no adapter belongs to two kinds (the adapter table would hide
    one of them)."""
    assert len(access_types._ADAPTERS) == sum(
        len(access.adapters) for access in ACCESS_TYPES.values()
    )


def test_ar01_ui_keys_of_every_kind_exist() -> None:
    """AR-01: the menu, status, test and repair keys of each row exist as
    texts today."""
    strings = json.loads((PACKAGE / "strings.json").read_text("utf-8"))
    steps = strings["options"]["step"]
    for kind, access in ACCESS_TYPES.items():
        ui = access.ui
        assert set(ui.menu) <= set(steps["connection"]["menu_options"]), kind
        for code in (ui.test_auth, *ui.test_auth_by_marker.values()):
            if code is not None:
                assert f"connection_test_{code}" in steps, (kind, code)
        assert set(ui.test_auth_by_marker) <= set(access.markers), kind
        assert set(ui.repairs) <= set(strings["issues"]), kind
        for key in (ui.label, ui.last_success):
            assert key is None or key in _TEXTS["en"], (kind, key)


def test_ar01_only_kinds_with_a_reauth_step_start_a_reauthentication() -> None:
    """AR-01: of the accesses waiting for a sign-in, only one whose kind names
    a reauth step starts Home Assistant's reauthentication (the app account,
    not a local access)."""
    records = {
        "local": SimpleNamespace(kind=LOCAL_KIND),
        "cloud": SimpleNamespace(kind=CLOUD_KIND),
    }
    for pending, expected in ((("local",), None), (("local", "cloud"), "cloud")):
        owner = ManagedEntry.__new__(ManagedEntry)
        owner.hass = Mock()
        owner._closed = False
        owner.entry = Mock()
        owner.entry.async_get_active_flows.return_value = iter(())
        owner.connections = SimpleNamespace(
            pending_reauthentication=pending,
            snapshot=SimpleNamespace(
                connections=records,
                bindings={},
                to_options=lambda: {"bindings": {}},
            ),
        )
        owner.schedule_reauthentication()
        calls = owner.entry.async_start_reauth.call_args_list
        assert [call.kwargs["context"]["connection_id"] for call in calls] == (
            [] if expected is None else [expected]
        )


class _Binding:
    def __init__(self, connection_id: str, adapter: str, value: str) -> None:
        self.connection_id, self.adapter, self._value = connection_id, adapter, value

    def to_data(self) -> dict[str, Any]:
        return {"locator": {"value": self._value}}


def test_ar01_forget_offers_only_the_adapters_of_the_registry() -> None:
    """AR-01: "Forget gateway" lists deselected bindings of the adapters named
    in ``forget_adapters`` (app cloud and additional devices), never those
    of a local access."""
    bindings = {
        "plant": _Binding("cloud", "pointt", "gateway-1"),
        "device": _Binding("cloud", "bacon", "device-1"),
        "local": _Binding("local", "k40_local", "gateway-1"),
    }
    snapshot = SimpleNamespace(
        bindings=bindings,
        to_options=lambda: {"bindings": {key: {"enabled": False} for key in bindings}},
    )
    assert ConnectionOptionsFlow._forgettable(snapshot, "cloud") == {
        "plant": "gateway-1",
        "device": "device-1",
    }
    assert ConnectionOptionsFlow._forgettable(snapshot, "local") == {}


def _cloud_entry() -> tuple[dict[str, Any], dict[str, Any]]:
    old = {
        "brand": "buderus",
        "gateway_ids": ["000123"],
        "bacon_device_ids": [],
        "bacon_account": account_key("synthetic-account"),
        "access_token": "synthetic-token",
        "refresh_token": "synthetic-refresh",
        "expires_at": 0.0,
        "scope": ["bacon"],
        "token_type": "Bearer",
    }
    snapshot = convert_legacy_configuration("private-owner", old, {})
    return snapshot.to_data(), snapshot.to_options()


def test_ar01_binding_locator_namespace_must_fit_the_adapter() -> None:
    """AR-01: a binding of the app cloud whose locator is in the namespace of
    another adapter is refused as ``adapter_conflict``, even on a cloud
    access and a plant target."""
    data, options = _cloud_entry()
    load_configuration("private-owner", data, options)
    target = next(iter(data["targets"].values()))
    binding = next(iter(data["bindings"].values()))
    assert binding["adapter"] == "pointt"
    other = {
        "namespace": "bacon_device",
        "value": "device-2",
        "account_key": account_key("synthetic-account"),
    }
    target["identities"].append({**other, "evidence": "synthetic_reference"})
    binding["locator"] = other
    try:
        load_configuration("private-owner", data, options)
    except ConfigurationError as error:
        code: str | None = str(error)
    else:
        code = None
    assert code == "adapter_conflict"
