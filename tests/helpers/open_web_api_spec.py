"""The pinned Open Web API contracts, read independently of the product code.

The simulator (tests/helpers/open_web_api_server.py) and the contract tests
read the extracted specification files under
tests/fixtures/contracts/open-web-api/ with yaml.safe_load through this
module only; nothing here imports the integration, its catalog generator or
its local API catalog (plan 8.1, S-17). The files hold the contract facts of
the pinned specification (see PIN.json and tests/helpers/open_web_api_extract.py).

validate() is a small, tolerant JSON-schema check: extra fields are allowed
(additionalProperties: false is not enforced), annotations are ignored; it
checks $ref, allOf, anyOf, oneOf (as anyOf), type, enum, required,
properties, items, additionalProperties given as a schema, minimum,
maximum, maxProperties and pattern.
"""

from __future__ import annotations

import itertools
import json
import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

import yaml

CONTRACTS = Path(__file__).parents[1] / "fixtures" / "contracts" / "open-web-api"
PROFILES = ("k40-web", "k30-web", "k40-local")
WEB_PROFILES = ("k40-web", "k30-web")
PIN = CONTRACTS / "PIN.json"
_PLACEHOLDER = re.compile(r"\{([A-Za-z0-9_]+)\}")
_REF = "#/components/"


@dataclass(frozen=True, slots=True)
class Operation:
    template: str
    method: str
    params: tuple[Any, ...]
    status: int
    schema: Any
    body: Any
    limits: tuple[tuple[str, int, int], ...]
    errors: tuple[int, ...]
    headers: tuple[str, ...] | None


@dataclass(frozen=True, slots=True)
class Match:
    template: str
    values: Mapping[str, str]


@dataclass(slots=True)
class Contract:
    """One extracted specification (a profile of the simulator)."""

    profile: str
    raw: Mapping[str, Any] = field(repr=False)
    operations: dict[tuple[str, str], Operation] = field(repr=False)
    _patterns: list[tuple[re.Pattern[str], str, tuple[str, ...]]] = field(repr=False)

    @property
    def version(self) -> str:
        return str(self.raw["info"]["version"])

    @property
    def server_url(self) -> str:
        return str(self.raw["servers"][0]["url"])

    @property
    def rate_limits(self) -> dict[str, tuple[int, int]]:
        return {
            rule["policy"]: (int(rule["quota"]), int(rule["window"]))
            for rule in self.raw.get("x-rate-limits", ())
        }

    @property
    def schemas(self) -> Mapping[str, Any]:
        return self.raw["components"].get("schemas", {})

    @property
    def parameters(self) -> Mapping[str, Any]:
        return self.raw["components"].get("parameters", {})

    def templates(self, method: str = "get") -> tuple[str, ...]:
        return tuple(t for (t, m) in self.operations if m == method)

    def operation(self, template: str, method: str = "get") -> Operation | None:
        return self.operations.get((template, method))

    def parameter(self, item: Any) -> Mapping[str, Any]:
        return self.parameters[item] if isinstance(item, str) else item

    def path_values(
        self, template: str, method: str = "get"
    ) -> dict[str, tuple[str, ...] | None]:
        """Allowed values of each placeholder (None: any segment)."""
        operation = self.operations[(template, method)]
        allowed: dict[str, tuple[str, ...] | None] = {
            name: None for name in _PLACEHOLDER.findall(template)
        }
        for item in operation.params:
            param = self.parameter(item)
            if param.get("in") != "path":
                continue
            schema = self.resolve(param.get("schema", {}))
            if "enum" in schema:
                allowed[param["name"]] = tuple(schema["enum"])
        return allowed

    def query_names(self, template: str, method: str = "get") -> dict[str, bool]:
        """Query parameters of an operation and whether each is required."""
        operation = self.operations[(template, method)]
        names = {}
        for item in operation.params:
            param = self.parameter(item)
            if param.get("in") == "query":
                names[param["name"]] = bool(param.get("required"))
        return names

    def match(self, path: str, method: str = "get") -> Match | None:
        """The template a concrete path belongs to (literal segments first)."""
        for pattern, template, names in self._patterns:
            if (template, method) not in self.operations:
                continue
            found = pattern.fullmatch(path)
            if found:
                return Match(template, dict(zip(names, found.groups(), strict=True)))
        return None

    def concrete_paths(self, method: str = "get") -> tuple[str, ...]:
        """Every concrete path of the positive list for this method."""
        paths: list[str] = []
        for template in self.templates(method):
            allowed = self.path_values(template, method)
            if any(values is None for values in allowed.values()):
                raise ValueError(f"{template}: a placeholder without enumeration")
            names = list(allowed)
            for combo in itertools.product(*(allowed[name] or () for name in names)):
                path = template
                for name, value in zip(names, combo, strict=True):
                    path = path.replace("{" + name + "}", value, 1)
                paths.append(path)
        return tuple(dict.fromkeys(paths))

    def write_limit(self, path: str) -> tuple[int, int] | None:
        """(quota, window) of the write rule of a PUT path, from the pin."""
        found = self.match(path, "put")
        if found is None:
            return None
        for policy, quota, window in self.operations[(found.template, "put")].limits:
            if policy == "write":
                return quota, window
        return None

    def resolve(self, schema: Any) -> Any:
        while isinstance(schema, Mapping) and "$ref" in schema:
            ref = schema["$ref"]
            if not ref.startswith(_REF):
                raise ValueError(f"unsupported reference {ref}")
            kind, name = ref.removeprefix(_REF).split("/", 1)
            schema = self.raw["components"][kind][name]
        return schema

    def validate(self, instance: Any, schema: Any, *, where: str = "$") -> list[str]:
        return list(_problems(self, instance, schema, where))

    def answer_problems(self, path: str, body: Any, method: str = "get") -> list[str]:
        found = self.match(path, method)
        if found is None:
            return [f"{path}: not in the contract"]
        operation = self.operations[(found.template, method)]
        if operation.schema is None:
            return []
        return self.validate(body, operation.schema, where=path)


_TYPES: dict[str, Any] = {
    "string": lambda v: isinstance(v, str),
    "integer": lambda v: isinstance(v, int) and not isinstance(v, bool),
    "number": lambda v: isinstance(v, int | float) and not isinstance(v, bool),
    "boolean": lambda v: isinstance(v, bool),
    "array": lambda v: isinstance(v, list),
    "object": lambda v: isinstance(v, dict),
    "null": lambda v: v is None,
}


def _problems(contract: Contract, value: Any, schema: Any, where: str) -> Iterator[str]:
    schema = contract.resolve(schema)
    if not isinstance(schema, Mapping):
        return
    for part in schema.get("allOf", ()):
        yield from _problems(contract, value, part, where)
    for key in ("anyOf", "oneOf"):
        if key in schema:
            options = [
                list(_problems(contract, value, part, where)) for part in schema[key]
            ]
            if all(options):
                yield f"{where}: matches no {key} option ({options[0][0]})"
    kind = schema.get("type")
    if kind is not None:
        kinds = kind if isinstance(kind, list) else [kind]
        if not any(_TYPES[item](value) for item in kinds):
            yield f"{where}: {type(value).__name__} is not {kind}"
            return
    if "enum" in schema and value not in schema["enum"]:
        yield f"{where}: {json.dumps(value)} not in {schema['enum']}"
    if isinstance(value, int | float) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            yield f"{where}: {value} below {schema['minimum']}"
        if "maximum" in schema and value > schema["maximum"]:
            yield f"{where}: {value} above {schema['maximum']}"
    if (
        isinstance(value, str)
        and "pattern" in schema
        and not re.search(schema["pattern"], value)
    ):
        yield f"{where}: does not match {schema['pattern']}"
    if isinstance(value, dict):
        for name in schema.get("required", ()):
            if name not in value:
                yield f"{where}: missing {name}"
        properties = schema.get("properties", {})
        for name, item in value.items():
            if name in properties:
                yield from _problems(
                    contract, item, properties[name], f"{where}.{name}"
                )
            elif isinstance(schema.get("additionalProperties"), Mapping):
                yield from _problems(
                    contract, item, schema["additionalProperties"], f"{where}.{name}"
                )
        if "maxProperties" in schema and len(value) > schema["maxProperties"]:
            yield f"{where}: more than {schema['maxProperties']} fields"
    if isinstance(value, list) and "items" in schema:
        for index, item in enumerate(value):
            yield from _problems(contract, item, schema["items"], f"{where}[{index}]")


def _pattern(
    template: str, contract_ops: Mapping[tuple[str, str], Operation], raw: Any
) -> tuple[re.Pattern[str], tuple[str, ...]]:
    names = tuple(_PLACEHOLDER.findall(template))
    allowed: dict[str, tuple[str, ...] | None] = {name: None for name in names}
    for method in ("get", "put"):
        operation = contract_ops.get((template, method))
        if operation is None:
            continue
        for item in operation.params:
            param = (
                raw["components"]["parameters"][item] if isinstance(item, str) else item
            )
            if param.get("in") != "path":
                continue
            schema = param.get("schema", {})
            if "enum" in schema:
                allowed[param["name"]] = tuple(schema["enum"])
    regex = ""
    rest = template
    for name in names:
        before, rest = rest.split("{" + name + "}", 1)
        regex += re.escape(before)
        values = allowed[name]
        regex += "(" + ("|".join(map(re.escape, values)) if values else "[^/]+") + ")"
    regex += re.escape(rest)
    return re.compile(regex), names


@cache
def load_contract(profile: str) -> Contract:
    """Read one extracted specification with yaml.safe_load (cached)."""
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile}")
    raw = yaml.safe_load((CONTRACTS / f"{profile}.yaml").read_text(encoding="utf-8"))
    default_errors = raw.get("error_codes", {})
    operations: dict[tuple[str, str], Operation] = {}
    for template, entry in raw["paths"].items():
        for method, answer in entry.items():
            operations[(template, method)] = Operation(
                template=template,
                method=method,
                params=tuple(answer.get("params", ())),
                status=int(answer.get("status", 200)),
                schema=answer.get("schema"),
                body=answer.get("body"),
                limits=tuple(
                    (rule["policy"], int(rule["quota"]), int(rule["window"]))
                    for rule in answer.get("limits", ())
                ),
                errors=tuple(answer.get("errors", default_errors.get(method, ()))),
                headers=tuple(answer["headers"]) if "headers" in answer else None,
            )
    templates = list(dict.fromkeys(t for t, _m in operations))
    # Literal templates first, then by fewer placeholders, then longer.
    templates.sort(key=lambda t: (len(_PLACEHOLDER.findall(t)), -len(t)))
    patterns = []
    for template in templates:
        regex, names = _pattern(template, operations, raw)
        patterns.append((regex, template, names))
    return Contract(profile, raw, operations, patterns)


def pin() -> dict[str, Any]:
    return json.loads(PIN.read_text(encoding="utf-8"))
