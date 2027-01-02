"""Complete versioned read catalog; address domains are not device discovery.

The form is shared: a ``ResourceCatalog`` is built from the pinned tables of
one specification. The module-level names are the local catalog (k40-local);
the Open Web API catalogs (open_web_api/_spec_catalog.py) are built the same
way from their own tables, and a request remembers its catalog.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Final, Literal
from urllib.parse import quote, urlencode

from ._data import OPERATIONS, SCHEMAS, SOURCE_COMMIT, SOURCE_SHA256
from .errors import LocalResourceError, Problem
from .schema import matches

__all__ = [
    "CATALOG",
    "LOCAL_CATALOG",
    "SOURCE_COMMIT",
    "SOURCE_SHA256",
    "Parameter",
    "ReadRequest",
    "ResourceCatalog",
    "ResourceDefinition",
    "catalog_of",
    "make_request",
    "request_for_path",
    "validate_path",
]

LOCAL_CATALOG: Final = "k40-local"


@dataclass(frozen=True, slots=True)
class Parameter:
    name: str
    location: str
    required: bool
    kind: str
    options: tuple[str | bool, ...] = ()
    format: str | None = None


@dataclass(frozen=True, slots=True)
class ResourceDefinition:
    template: str
    group: str
    parameters: tuple[Parameter, ...]
    response_schemas: tuple[str, ...]
    # The catalog the definition belongs to: equal templates of two catalogs
    # can have different contracts. Not in the repr, which the schema keys of
    # stored local schedules hash (local_polling/storage.py).
    catalog: str = field(default=LOCAL_CATALOG, repr=False)


@dataclass(frozen=True, slots=True)
class ReadRequest:
    """A canonical, explicitly selected resource. No endpoint or credentials."""

    definition: ResourceDefinition
    path: str = field(repr=False)
    query: tuple[tuple[str, str | bool], ...] = field(repr=False)
    # Worked out once: the polling inventory and every publication ask for
    # it per resource. Not part of equality or the hash.
    _target: str = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        query = urlencode(
            [
                (key, str(value).lower() if type(value) is bool else value)
                for key, value in self.query
            ]
        )
        object.__setattr__(
            self, "_target", quote(self.path, safe="/") + ("?" + query if query else "")
        )

    @property
    def method(self) -> Literal["GET"]:
        return "GET"

    @property
    def target(self) -> str:
        return self._target


def _parameter(data: dict[str, Any], schemas: dict[str, Any]) -> Parameter:
    schema = data["schema"]
    if "$ref" in schema:
        schema = schemas[schema["$ref"].rsplit("/", 1)[-1]]
    return Parameter(
        data["name"],
        data["in"],
        data.get("required", False),
        schema["type"],
        tuple(schema.get("enum", ())),
        schema.get("format"),
    )


def _refs(schema: dict[str, Any]) -> set[str]:
    if "$ref" in schema:
        name = schema["$ref"].rsplit("/", 1)[-1]
        return (
            set()
            if name in {"ReadableResource", "WriteableResource", "BaseResource"}
            else {name}
        )
    return {
        name
        for key in ("oneOf", "anyOf", "allOf")
        for child in schema.get(key, ())
        for name in _refs(child)
    }


def _shared(value: Any, seen: dict[object, Any]) -> tuple[Any, object]:
    """One instance for each distinct substructure, and its comparison key.

    The tables are only read, so equal parts can be one object. The key keeps
    types and key order, so only truly identical parts are joined; a shared
    part is identified by its object, which ``seen`` keeps alive.
    """
    shared: Any
    if isinstance(value, dict):
        items = [(name, _shared(child, seen)) for name, child in value.items()]
        key: object = (dict, tuple((name, part[1]) for name, part in items))
        shared = seen.get(key)
        if shared is None:
            shared = seen[key] = {name: part[0] for name, part in items}
        return shared, id(shared)
    if isinstance(value, list):
        parts = [_shared(child, seen) for child in value]
        key = (list, tuple(part[1] for part in parts))
        shared = seen.get(key)
        if shared is None:
            shared = seen[key] = [part[0] for part in parts]
        return shared, id(shared)
    return value, (type(value), value)


def _share_tables(*tables: dict[str, Any]) -> None:
    """Replace repeated parts of read-only API tables by one instance."""
    seen: dict[object, Any] = {}
    for table in tables:
        for name, value in table.items():
            table[name] = _shared(value, seen)[0]


def _first_segment(path: str) -> str:
    return path[1:].partition("/")[0]


_Pattern = tuple[re.Pattern[str], ResourceDefinition]


def _pattern_groups(
    patterns: tuple[_Pattern, ...],
) -> tuple[dict[str, tuple[_Pattern, ...]], tuple[_Pattern, ...]]:
    """The patterns per literal first path segment, in catalog order.

    A template whose first segment holds a parameter can match any path, so
    it is part of every group at its catalog position.
    """
    groups: dict[str, list[_Pattern]] = {}
    anywhere: list[_Pattern] = []
    for item in patterns:
        first = _first_segment(item[1].template)
        if "{" in first:
            anywhere.append(item)
            for members in groups.values():
                members.append(item)
        else:
            groups.setdefault(first, list(anywhere)).append(item)
    return (
        {first: tuple(members) for first, members in groups.items()},
        tuple(anywhere),
    )


# Characters that never occur in a canonical resource ID: controls, space,
# DEL, the escape and percent signs, query and fragment markers.
_FORBIDDEN = re.compile(r"[\x00-\x20\x7f\\%?#]")


def validate_path(path: str) -> None:
    """Accept a canonical resource ID, never a URI or query-bearing input."""
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 1024:
        raise LocalResourceError(Problem.INVALID_PATH)
    if (
        any(part in {"", ".", ".."} for part in path[1:].split("/"))
        or _FORBIDDEN.search(path) is not None
    ):
        raise LocalResourceError(Problem.INVALID_PATH)
    try:
        path.encode("utf-8")
    except UnicodeError:
        raise LocalResourceError(Problem.INVALID_PATH) from None


_CATALOGS: dict[str, ResourceCatalog] = {}


class ResourceCatalog:
    """The read catalog of one pinned specification.

    Built from its tables (``operations``: template → group, parameters and
    response contract; ``schemas``: the named schemas). The tables are only
    read afterwards; equal parts become one instance. Each catalog is
    registered under its name, so a request finds its contract again.
    """

    __slots__ = (
        "_any_first_segment",
        "_by_template",
        "_pattern_groups",
        "definitions",
        "name",
        "operations",
        "patterns",
        "schemas",
    )

    def __init__(
        self, name: str, operations: dict[str, Any], schemas: dict[str, Any]
    ) -> None:
        _share_tables(schemas, operations)
        self.name = name
        self.operations = operations
        self.schemas = schemas
        self.definitions = tuple(
            ResourceDefinition(
                path,
                item["group"],
                tuple(_parameter(p, schemas) for p in item["parameters"]),
                tuple(sorted(_refs(item["response"]))),
                name,
            )
            for path, item in operations.items()
        )
        self._by_template = {item.template: item for item in self.definitions}
        self.patterns = tuple(
            (
                re.compile(
                    re.sub(r"\\\{[^}]+\\\}", "([^/]+)", re.escape(item.template))
                ),
                item,
            )
            for item in self.definitions
        )
        # A lookup tries only the templates that can match the path's first
        # segment, in the same order as a scan of all templates.
        self._pattern_groups, self._any_first_segment = _pattern_groups(self.patterns)
        _CATALOGS[name] = self

    def make_request(
        self,
        template: str,
        *,
        parameters: Mapping[str, str] | None = None,
        query: Mapping[str, str | bool] | None = None,
        signal_ids: Collection[str] = (),
    ) -> ReadRequest:
        """Build one request. Dynamic signals require caller-supplied read evidence."""
        definition = self._by_template.get(template)
        if definition is None:
            raise LocalResourceError(Problem.INVALID_PATH)
        path_values, query_values = dict(parameters or {}), dict(query or {})
        path_names = {p.name for p in definition.parameters if p.location == "path"}
        query_names = {p.name for p in definition.parameters if p.location == "query"}
        if set(path_values) != path_names or not set(query_values) <= query_names:
            raise LocalResourceError(Problem.INVALID_PARAMETER)
        for parameter in definition.parameters:
            values = path_values if parameter.location == "path" else query_values
            if parameter.name not in values:
                if parameter.required:
                    raise LocalResourceError(Problem.INVALID_PARAMETER)
                continue
            value = values[parameter.name]
            schema: dict[str, Any] = {"type": parameter.kind}
            if parameter.options:
                schema["enum"] = parameter.options
            if parameter.format:
                schema["format"] = parameter.format
            if not matches(value, schema):
                raise LocalResourceError(Problem.INVALID_PARAMETER)
            if parameter.location == "path":
                if "/" in str(value):
                    raise LocalResourceError(Problem.INVALID_PATH)
                validate_path("/" + str(value))
        if "signalId" in path_values and path_values["signalId"] not in signal_ids:
            raise LocalResourceError(Problem.UNCONFIRMED_SIGNAL)
        if query_values.get("refresh") is True:
            raise LocalResourceError(Problem.UNSAFE_QUERY)
        start, end = query_values.get("startDate"), query_values.get("endDate")
        if isinstance(start, str) and isinstance(end, str) and end < start:
            raise LocalResourceError(Problem.INVALID_PARAMETER)
        path = template.format_map(path_values)
        validate_path(path)
        return ReadRequest(definition, path, tuple(sorted(query_values.items())))

    def request_for_path(
        self,
        path: str,
        *,
        query: Mapping[str, str | bool] | None = None,
        signal_ids: Collection[str] = (),
    ) -> ReadRequest:
        """Match the exact canonical path without expanding any address domain.

        A template whose enumerations do not hold the path's values does not
        take the path: a folder such as ``/devices/{deviceId}`` leaves
        ``/devices/inclusionTime`` to its own template. (In the local catalog
        the first template a path matches is always its own: OA-1b-S03.)
        """
        validate_path(path)
        first: tuple[ResourceDefinition, dict[str, str]] | None = None
        for pattern, definition in self._pattern_groups.get(
            _first_segment(path), self._any_first_segment
        ):
            if matched := pattern.fullmatch(path):
                names = [p for p in definition.parameters if p.location == "path"]
                values = dict(
                    zip((p.name for p in names), matched.groups(), strict=True)
                )
                if all(not p.options or values[p.name] in p.options for p in names):
                    first = (definition, values)
                    break
                first = first or (definition, values)
        if first is None:
            raise LocalResourceError(Problem.INVALID_PATH)
        # No template holds the values: the first match refuses them, as it
        # always did (invalid parameter).
        return self.make_request(
            first[0].template, parameters=first[1], query=query, signal_ids=signal_ids
        )


_LOCAL = ResourceCatalog(LOCAL_CATALOG, OPERATIONS, SCHEMAS)
CATALOG = _LOCAL.definitions
_PATTERNS = _LOCAL.patterns
make_request = _LOCAL.make_request
request_for_path = _LOCAL.request_for_path


def catalog_of(request: ReadRequest) -> ResourceCatalog:
    """The catalog a request was built from (its schemas and contracts)."""
    catalog = _CATALOGS.get(request.definition.catalog)
    if catalog is None:
        raise LocalResourceError(Problem.INVALID_PARAMETER)
    return catalog


def response_schema(request: ReadRequest) -> dict[str, Any]:
    """Revalidate constructed requests before selecting their response contract.

    The result is kept per request: the catalog is fixed, and a request equal
    to a checked one is valid as well. The query value types are part of the
    key, so ``1`` never stands in for ``True``. A rejected request is never
    kept and is checked again each time.
    """
    try:
        return _cached_schema(
            request, tuple(type(value).__name__ for _, value in request.query)
        )
    except TypeError:
        return _checked_schema(request)  # unhashable, so never valid: not kept


@lru_cache(maxsize=4096)
def _cached_schema(request: ReadRequest, _types: tuple[str, ...]) -> dict[str, Any]:
    return _checked_schema(request)


def _checked_schema(request: ReadRequest) -> dict[str, Any]:
    signal = (
        request.path.removeprefix("/signals/")
        if request.path.startswith("/signals/")
        else ""
    )
    catalog = catalog_of(request)
    # The local catalog through the module name, which tests may wrap.
    check = (
        request_for_path if catalog.name == LOCAL_CATALOG else catalog.request_for_path
    )
    checked = check(request.path, query=dict(request.query), signal_ids=(signal,))
    if checked != request:
        raise LocalResourceError(Problem.INVALID_PARAMETER)
    return catalog.operations[checked.definition.template]["response"]  # type: ignore[no-any-return]
