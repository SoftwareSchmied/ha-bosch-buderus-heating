"""AR-07 (R-7) and the error taxonomy of plan 3.12 (package R9).

``RequestDeferred`` (a request the gate held back) is a ``PointTError`` but no
``TransportError`` and no ``RateLimited``: a catcher of ``PointTError`` takes
it as a failure (fail-safe), the central consumers take it as "not sent"
before that. Every catcher of ``TransportError`` or ``RateLimited`` (``except``,
``isinstance`` and ``type`` checks) stands in a checked list
(tests/fixtures/architecture/transport_catchers.json): a new one fails here
until it is checked against ``RequestDeferred`` and added (after the check,
``python -m tests.test_error_taxonomy`` writes the list anew). The new classes of
the taxonomy have the bases of the plan, and the app cloud raises none of
them (it raises what it raised before).
"""

from __future__ import annotations

import ast
import json
from collections import Counter
from pathlib import Path

from custom_components.bosch_buderus_heating.pointt import exceptions as errors

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "custom_components" / "bosch_buderus_heating"
CATCHERS = ROOT / "tests" / "fixtures" / "architecture" / "transport_catchers.json"
WATCHED = ("TransportError", "RateLimited")
# Plan 3.12: the new classes and the base each must have.
NEW_CLASSES = {
    "GatewayRateLimited": errors.RateLimited,
    "WriteLimited": errors.WriteRefused,
    "PathNotOffered": errors.ResourceError,
    "GatewayUnsupported": errors.PointTError,
    "ApiKeyRejected": errors.AuthenticationError,
}


def _name(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _names(node: ast.AST | None) -> list[str]:
    """The class names an ``except`` or a check names (tuples and ``A | B``)."""
    if node is None:
        return []
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return [name for item in node.elts for name in _names(item)]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        return _names(node.left) + _names(node.right)
    name = _name(node)
    return [name] if name is not None else []


class _Catchers(ast.NodeVisitor):
    def __init__(self, path: str) -> None:
        self.path = path
        self.scope: list[str] = []
        self.found: Counter[str] = Counter()

    def _note(self, form: str, names: list[str]) -> None:
        for name in names:
            if name in WATCHED:
                where = ".".join(self.scope) or "<module>"
                self.found[f"{self.path}::{where}::{form}::{name}"] += 1

    def _scoped(self, node: ast.AST, name: str) -> None:
        self.scope.append(name)
        self.generic_visit(node)
        self.scope.pop()

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        self._scoped(node, node.name)

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self._scoped(node, node.name)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
        self._scoped(node, node.name)

    def visit_ExceptHandler(self, node: ast.ExceptHandler) -> None:
        self._note("except", _names(node.type))
        self.generic_visit(node)

    def visit_Call(self, node: ast.Call) -> None:
        if _name(node.func) in ("isinstance", "issubclass") and len(node.args) == 2:
            self._note("isinstance", _names(node.args[1]))
        self.generic_visit(node)

    def visit_Compare(self, node: ast.Compare) -> None:
        left = node.left
        if (
            isinstance(left, ast.Call)
            and _name(left.func) == "type"
            and all(isinstance(op, ast.Is | ast.Eq | ast.In) for op in node.ops)
        ):
            for item in node.comparators:
                self._note("type", _names(item))
        self.generic_visit(node)


def catchers() -> dict[str, int]:
    """Every catcher of a watched class in the product code, with its count."""
    found: Counter[str] = Counter()
    for path in sorted(PACKAGE.rglob("*.py")):
        relative = path.relative_to(PACKAGE).as_posix()
        if relative == "pointt/exceptions.py":
            continue  # the taxonomy itself (refusal_from is checked below)
        visitor = _Catchers(relative)
        visitor.visit(ast.parse(path.read_text("utf-8")))
        found.update(visitor.found)
    return dict(sorted(found.items()))


def test_ar07_request_deferred_is_no_transport_error() -> None:
    """AR-07: ``RequestDeferred`` is a ``PointTError``, never a ``TransportError``
    or a ``RateLimited``, so no catcher of these counts it as an outage."""
    deferred = errors.RequestDeferred()
    assert isinstance(deferred, errors.PointTError)
    assert not isinstance(deferred, errors.TransportError)
    assert not isinstance(deferred, errors.RateLimited)
    assert not isinstance(deferred, errors.AuthenticationError | errors.ResourceError)
    # A write that was never sent is no refusal either.
    assert errors.refusal_from(deferred) is None


def test_ar07_every_catcher_of_a_transport_error_is_checked() -> None:
    """AR-07: every ``except``/``isinstance``/``type`` catcher of ``TransportError``
    or ``RateLimited`` stands in the checked list; none is new or gone."""
    recorded = json.loads(CATCHERS.read_text("utf-8"))
    current = catchers()
    new = sorted(set(current) - set(recorded["catchers"]))
    gone = sorted(set(recorded["catchers"]) - set(current))
    assert not new, f"check against RequestDeferred, then list: {new}"
    assert not gone, f"no longer in the code, take out of the list: {gone}"
    assert current == recorded["catchers"]
    forms = Counter(key.split("::")[2] for key in current)
    assert forms["except"] > 0 and forms["isinstance"] > 0


def test_r9_s01_the_new_classes_have_the_bases_of_the_plan() -> None:
    """R9-S01: plan 3.12 - each new class sits where the existing catchers
    already handle it right; none of them is a ``TransportError`` by accident."""
    for name, base in NEW_CLASSES.items():
        cls = getattr(errors, name)
        assert issubclass(cls, base), name
    assert not issubclass(errors.GatewayUnsupported, errors.TransportError)
    assert not issubclass(errors.GatewayUnsupported, errors.ResourceError)
    assert not issubclass(errors.ApiKeyRejected, errors.TransportError)
    assert errors.ApiKeyRejected("expired").category == "expired"
    assert errors.ApiKeyRejected().category == "invalid"
    limited = errors.WriteLimited(until=12.0)
    assert limited.status == 429 and limited.until == 12.0
    assert errors.refusal_from(limited) is limited
    assert errors.GatewayRateLimited(30.0).retry_after == 30.0


def test_r9_s02_the_app_cloud_raises_none_of_the_new_classes() -> None:
    """R9-S02: the app cloud raises what it raised before; no product module
    builds one of the new classes, except the package of the Open Web API
    (from OA-1 on), which the app cloud never uses."""
    used: list[str] = []
    for path in sorted(PACKAGE.rglob("*.py")):
        relative = path.relative_to(PACKAGE).as_posix()
        if relative == "pointt/exceptions.py" or relative.startswith("open_web_api/"):
            continue
        for node in ast.walk(ast.parse(path.read_text("utf-8"))):
            if isinstance(node, ast.Call) and _name(node.func) in NEW_CLASSES:
                used.append(f"{path.name}:{node.lineno}")
    assert used == []


if __name__ == "__main__":
    CATCHERS.write_text(
        json.dumps(
            {**json.loads(CATCHERS.read_text("utf-8")), "catchers": catchers()},
            indent=1,
            sort_keys=True,
        )
        + "\n",
        "utf-8",
    )
