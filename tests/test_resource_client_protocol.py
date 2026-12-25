"""The resource client protocol and the typed access to the running owner.

CH-03: the polling, discovery, the writes and the startup reads take the
protocol ``ResourceClient``; every client handed to them today (the
``PointTClient`` and the clients derived from it) meets it. mypy strict (job
``quality``) checks every call; these tests keep the modules on the protocol
and the client's requests in line with it.

HA-15: the running owner of an entry is read through ``runtime_of(entry)``.
The places of today that still read ``runtime_data`` themselves are a frozen
list that only shrinks.
"""

from __future__ import annotations

import ast
import inspect
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from custom_components.bosch_buderus_heating.entry_runtime import runtime_of
from custom_components.bosch_buderus_heating.pointt import PointTClient
from custom_components.bosch_buderus_heating.resource_client import (
    BrakedResourceClient,
    ResourceClient,
)

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "custom_components" / "bosch_buderus_heating"

# The modules that take the protocol, and the annotation of their client.
PROTOCOL_MODULES = {
    "coordinator.py": "BrakedResourceClient",
    "discovery.py": "ResourceClient",
    "recordings/sources.py": "ResourceClient",
    "single_value_write.py": "ResourceClient",
    "startup_reader.py": "BrakedResourceClient",
    "writes.py": "ResourceClient",
}
# The one typed way to the requests of the app cloud: the coordinator's
# property ``app_client`` (may name the app client and import it).
APP_CLIENT_PROPERTY = {"coordinator.py": "app_client"}
# Reads of ``runtime_data`` outside entry_runtime.py (getattr and attribute
# reads; setting it is no read). Only shrinks: lower a count after a place
# moved to runtime_of().
FROZEN_RUNTIME_READS = {
    "__init__.py": 17,
    "config_flow.py": 3,
    "connection_flow.py": 1,
    "notifications.py": 2,
    "platform_scope.py": 1,
    "repairs.py": 3,
}


def _members(protocol: type) -> dict[str, Any]:
    return {
        name: value
        for name, value in vars(protocol).items()
        if not name.startswith("_") and (callable(value) or isinstance(value, property))
    }


@pytest.mark.parametrize("protocol", [ResourceClient, BrakedResourceClient])
def test_ch03_pointt_client_offers_every_request_of_the_protocol(
    protocol: type,
) -> None:
    """CH-03: each request of the protocol exists on the client, with the same
    parameters; further parameters of the client have a default."""
    for name, member in _members(protocol).items():
        offered = getattr(PointTClient, name)
        if isinstance(member, property):
            assert isinstance(offered, property), name
            continue
        assert inspect.iscoroutinefunction(offered), name
        wanted = inspect.signature(member).parameters
        given = inspect.signature(offered).parameters
        for parameter in wanted.values():
            assert parameter.name in given, (name, parameter.name)
            assert given[parameter.name].kind is parameter.kind, (name, parameter.name)
            if parameter.default is not inspect.Parameter.empty:
                assert given[parameter.name].default is not inspect.Parameter.empty
        for parameter in given.values():
            if parameter.name not in wanted:
                assert parameter.default is not inspect.Parameter.empty, (
                    name,
                    parameter.name,
                )


def test_ch03_the_protocol_names_the_four_requests() -> None:
    """CH-03: reading, reading in bulk, writing one value, reading a
    recording; the account brake only for the startup reads."""
    assert set(_members(ResourceClient)) == {
        "get_resource",
        "get_resources_bulk",
        "put_resource_value",
        "get_recording",
    }
    assert set(_members(BrakedResourceClient)) == {"backoff"}


@pytest.mark.parametrize(("module", "annotation"), sorted(PROTOCOL_MODULES.items()))
def test_ch03_modules_take_the_protocol_not_the_app_client(
    module: str, annotation: str
) -> None:
    """CH-03: the module does not name the app client (the coordinator only
    in ``app_client``); its clients are annotated with the protocol."""
    tree = ast.parse((PACKAGE / module).read_text(encoding="utf-8"))
    allowed = {
        id(inner)
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef)
        and node.name == APP_CLIENT_PROPERTY.get(module)
        for inner in ast.walk(node)
    }
    names = {
        node.id
        for node in ast.walk(tree)
        if isinstance(node, ast.Name) and id(node) not in allowed
    }
    if module not in APP_CLIENT_PROPERTY:
        names |= {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            for alias in node.names
        }
    else:
        assert allowed, "the coordinator has its typed app_client"
    assert "PointTClient" not in names
    annotated = [
        ast.unparse(node.annotation)
        for node in ast.walk(tree)
        if isinstance(node, ast.arg | ast.AnnAssign)
        and node.annotation is not None
        and (
            node.arg == "client"
            if isinstance(node, ast.arg)
            else ast.unparse(node.target) == "client"
        )
    ]
    assert annotated
    assert set(annotated) == {annotation}


def test_ch03_runtime_of_returns_what_setup_stored() -> None:
    """CH-03 (HA-15): the stored owner as it is; None without one or
    without an entry."""
    owner = object()
    assert runtime_of(SimpleNamespace(runtime_data=owner)) is owner
    assert runtime_of(SimpleNamespace()) is None
    assert runtime_of(None) is None


def _runtime_reads() -> dict[str, int]:
    found: dict[str, int] = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(PACKAGE).as_posix()
        if rel == "entry_runtime.py":
            continue
        counts: Counter[str] = Counter()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and node.args[1].value == "runtime_data"
            ) or (
                isinstance(node, ast.Attribute)
                and node.attr == "runtime_data"
                and isinstance(node.ctx, ast.Load)
            ):
                counts[rel] += 1
        found.update(counts)
    return found


def test_ch03_runtime_data_is_read_only_through_runtime_of() -> None:
    """CH-03 (HA-15): no new place reads ``runtime_data`` itself; the
    frozen places only shrink."""
    now = _runtime_reads()
    grown = {
        rel: count
        for rel, count in now.items()
        if count > FROZEN_RUNTIME_READS.get(rel, 0)
    }
    assert not grown, f"read through runtime_of(entry) instead: {grown}"
    shrunk = {
        rel: (count, now.get(rel, 0))
        for rel, count in FROZEN_RUNTIME_READS.items()
        if now.get(rel, 0) < count
    }
    assert not shrunk, f"lower FROZEN_RUNTIME_READS (frozen, now): {shrunk}"
