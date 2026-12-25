"""Extract reviewed API facts and examples from the pinned OpenAPI sources.

The sources are byte-exact copies of ``openapi/k40-local.yaml`` (Open Local
API), ``openapi/k40-web.yaml`` and ``openapi/k30-web.yaml`` (Open Web API) of
bosch-home-comfort/api-docs, kept in scripts/api_spec/ with their commit,
``info.version`` and SHA-256 in scripts/api_spec/PIN.json. Before v16 the
local file was ``openapi/k-40-rf.yaml`` (v15.00.01, commit 78e36b3).

- ``k40-local`` writes ``local_api/_data.py`` and
  ``tests/fixtures/local_api_examples.json``;
- ``k40-web`` and ``k30-web`` write ``open_web_api/_spec_k40_web.py`` and
  ``open_web_api/_spec_k30_web.py``, the schema table both share
  (``open_web_api/_spec_schemas.py``) and
  ``tests/fixtures/open_web_api_examples.json``.

``--check`` verifies each source against its SHA-256, the number of its read
operations (and of the PUT templates of a web variant), every read example
of a web variant against its response contract, and that every generated
file is current. Nothing is downloaded.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import pprint
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
SPEC_DIR = ROOT / "scripts" / "api_spec"
PIN_FILE = SPEC_DIR / "PIN.json"
LOCAL = "k40-local"
WEB_PROFILES = ("k40-web", "k30-web")
PROFILES = (LOCAL, *WEB_PROFILES)
COMPONENT = ROOT / "custom_components" / "bosch_buderus_heating"
WEB_MODULES = {
    "k40-web": COMPONENT / "open_web_api" / "_spec_k40_web.py",
    "k30-web": COMPONENT / "open_web_api" / "_spec_k30_web.py",
}
WEB_SCHEMAS = COMPONENT / "open_web_api" / "_spec_schemas.py"
WEB_EXAMPLES = ROOT / "tests" / "fixtures" / "open_web_api_examples.json"
# v16 renamed the tags; the reviewed group names stay, so the schema keys of
# stored local schedules keep matching (tests/test_local_polling.py).
GROUPS = {
    "Devices": "devices",
    "Domestic Hot Water Circuits": "dhw circuits",
    "Gateway": "gateway",
    "Heat Sources": "heat sources",
    "Heating Circuits": "heating circuits",
    "Notifications": "notifications",
    "Pool": "pool",
    "Recordings": "recordings",
    "Signals": "signals",
    "Solar Circuits": "solar circuits",
    "System": "system",
    "Ventilation": "ventilation",
    "Zones": "zones",
}
ANNOTATIONS = {"description", "example", "readOnly", "title"}
FACETS = {
    "$ref",
    "type",
    "required",
    "properties",
    "items",
    "enum",
    "allOf",
    "oneOf",
    "anyOf",
    "additionalProperties",
    "minimum",
    "maximum",
    "minProperties",
    "maxProperties",
    "minItems",
    "maxItems",
    "minLength",
    "maxLength",
    "pattern",
    "format",
}


def pin() -> dict[str, Any]:
    """The reviewed pin: commit, tag and, per profile, the file, its version,
    its SHA-256 and its operation counts."""
    return json.loads(PIN_FILE.read_text(encoding="utf-8"))


def schema_facts(schema, unknown=None, where="schema"):
    """Keep the contract facets of a schema; annotations are dropped.

    With ``unknown`` (a list) anything a new specification uses that the
    reviewed extraction does not know is recorded there with its place and
    kept, instead of stopping (P44). Without it, the pinned rules are asserted.
    """
    if unknown is None:
        _check_known(schema)
    elif not isinstance(schema, dict):
        unknown.append(f"{where}: schema {json.dumps(schema)} is not an object")
        return schema
    else:
        kind, form = schema.get("type"), schema.get("format")
        if isinstance(kind, list) or kind not in _TYPES:
            unknown.append(f"{where}: type {json.dumps(kind)}")
        if isinstance(form, list) or form not in _FORMATS:
            unknown.append(f"{where}: format {json.dumps(form)}")
        unknown.extend(
            f"{where}: keyword {key!r}"
            for key in sorted(set(schema) - FACETS - ANNOTATIONS)
        )
    result = {}
    for key, value in schema.items():
        if key in ANNOTATIONS:
            continue
        if key == "properties" and isinstance(value, dict):
            value = {
                name: schema_facts(child, unknown, f"{where}.{name}")
                for name, child in value.items()
            }
        elif key in {"items", "additionalProperties"} and isinstance(value, dict):
            value = schema_facts(value, unknown, f"{where}.{key}")
        elif key in {"allOf", "oneOf", "anyOf"} and isinstance(value, list):
            value = [
                schema_facts(child, unknown, f"{where}.{key}[{index}]")
                for index, child in enumerate(value)
            ]
        result[key] = value
    return result


_TYPES = {None, "object", "array", "string", "integer", "number", "boolean"}
_FORMATS = {None, "float", "double", "int32", "int64", "date", "date-time", "uri"}
# Path item and operation keys that carry no contract of a read.
_PATH_ITEM_NOTES = {"summary", "description", "servers"}
_OPERATION_KEYS = {"operationId", "description", "summary", "tags", "responses"}
_OPERATION_KEYS |= {"parameters", "externalDocs"}
# A PUT of a web variant also has its request body and its write limit.
_WRITE_KEYS = _OPERATION_KEYS | {"requestBody", "x-rate-limits"}
# Kept only when present, so the pinned facts stay unchanged.
_OPTIONAL_PARAMETER_FACTS = ("style", "explode", "allowEmptyValue", "deprecated")
_OPTIONAL_OPERATION_FACTS = ("deprecated", "security")
_RATE_RULE = ("policy", "quota", "window")


def _folder(content):
    """A folder: its only answer is the reference list of its children.

    v16 documents every folder (``refEnum``) of the resource tree. The local
    integration reads leaves only and finds them with its own candidates,
    never by walking folders, so folders are no read operations of the local
    catalog. The Open Web API catalogs keep them: the positive list allows
    every read the pinned variant documents (plan 3.6).
    """
    schema = content.get("schema") if isinstance(content, dict) else None
    return isinstance(schema, dict) and schema == {
        "$ref": "#/components/schemas/RefEnum"
    }


def _check_known(schema):
    assert schema.get("type") in _TYPES
    assert schema.get("format") in _FORMATS
    assert set(schema) <= FACETS | ANNOTATIONS, set(schema) - FACETS - ANNOTATIONS


def extract(spec, unknown=None):
    """Schemas, read operations and examples of one local specification.

    Without ``unknown`` this is the strict extraction for the pin. With it, a
    candidate is read as far as possible and every deviation is recorded.
    """
    try:
        schemas, operations, _writes, examples = _extract(spec, unknown, web=False)
    except (AttributeError, KeyError, IndexError, TypeError) as err:  # pragma: no cover
        if unknown is None:
            raise
        unknown.append(f"specification: not readable ({type(err).__name__})")
        return {}, {}, []
    return schemas, operations, examples


def extract_web(spec, unknown=None):
    """Schemas, reads (folders included), PUT templates and read examples of
    one Open Web API specification; tolerant with ``unknown`` as ``extract``."""
    try:
        return _extract(spec, unknown, web=True)
    except (AttributeError, KeyError, IndexError, TypeError) as err:  # pragma: no cover
        if unknown is None:
            raise
        unknown.append(f"specification: not readable ({type(err).__name__})")
        return {}, {}, {}, []


def rate_rules(rules, unknown=None, where="specification"):
    """``x-rate-limits`` as [policy, quota, window] rows, in source order."""
    rows = []
    for rule in rules or ():
        if unknown is None:
            assert isinstance(rule, dict) and set(rule) == set(_RATE_RULE), rule
        elif not isinstance(rule, dict) or set(rule) != set(_RATE_RULE):
            unknown.append(f"{where}: rate rule {json.dumps(rule)}")
            continue
        rows.append([rule[key] for key in _RATE_RULE])
    return rows


def _parameters(components, path, item, operation, unknown):
    tolerant = unknown is not None
    parameters = []
    for parameter in item.get("parameters", []) + operation.get("parameters", []):
        if "$ref" in parameter:
            name = parameter["$ref"].split("/")[-1]
            if tolerant and name not in (components.get("parameters") or {}):
                unknown.append(f"path {path}: parameter reference {name!r} missing")
                continue
            parameter = components["parameters"][name]
        facts = {k: parameter[k] for k in ("name", "in", "required") if k in parameter}
        if tolerant:
            facts |= {
                k: parameter[k] for k in _OPTIONAL_PARAMETER_FACTS if k in parameter
            }
            if "schema" not in parameter:
                unknown.append(
                    f"path {path}: parameter {parameter.get('name')!r} without schema"
                )
                parameters.append(facts | {"schema": {}})
                continue
        facts["schema"] = schema_facts(
            parameter["schema"],
            unknown,
            f"path {path} parameter {facts.get('name')}",
        )
        parameters.append(facts)
    return parameters


def _write(components, path, item, unknown):
    """One PUT template of a web variant: parameters, body and write limit."""
    tolerant = unknown is not None
    put = item["put"]
    if tolerant:
        unknown.extend(
            f"path {path}: PUT keyword {key!r}"
            for key in sorted(set(put) - _WRITE_KEYS - set(_OPTIONAL_OPERATION_FACTS))
        )
        content = ((put.get("requestBody") or {}).get("content") or {}).get(
            "application/json"
        )
        if not isinstance(content, dict) or "schema" not in content:
            unknown.append(f"path {path}: PUT without a JSON body schema")
            content = {"schema": {}}
        tags = put.get("tags") or [None]
    else:
        assert set(put) <= _WRITE_KEYS, set(put) - _WRITE_KEYS
        assert put["requestBody"]["required"] is True
        content = put["requestBody"]["content"]["application/json"]
        tags = put["tags"]
    write = {
        "group": GROUPS.get(tags[0], tags[0]),
        "parameters": _parameters(components, path, item, put, unknown),
        "body": schema_facts(content["schema"], unknown, f"path {path} PUT body"),
        "limits": rate_rules(put.get("x-rate-limits"), unknown, f"path {path} PUT"),
    }
    if tolerant:
        write |= {k: put[k] for k in _OPTIONAL_OPERATION_FACTS if k in put}
    else:
        assert write["limits"], f"PUT {path} without a write limit"
    return write


def _extract(spec, unknown, *, web):
    tolerant = unknown is not None
    components = (spec.get("components") or {}) if tolerant else spec["components"]
    raw_schemas = (
        (components.get("schemas") or {}) if tolerant else components["schemas"]
    )
    if tolerant and not raw_schemas:
        unknown.append("specification: no components.schemas")
    schemas = {
        name: schema_facts(value, unknown, f"schema {name}")
        for name, value in raw_schemas.items()
    }
    operations = {}
    writes = {}
    examples = []
    methods = {"get", "put", "parameters"} if web else {"get", "parameters"}
    paths = (spec.get("paths") or {}) if tolerant else spec["paths"]
    for path, item in paths.items():
        if not tolerant:
            assert set(item) <= methods and "get" in item
        else:
            others = set(item) - methods - _PATH_ITEM_NOTES
            if others or "get" not in item:
                unknown.append(
                    f"path {path}: operations {sorted(set(item) - {'parameters'})}"
                )
        if web and isinstance(item.get("put"), dict):
            writes[path] = _write(components, path, item, unknown)
        if tolerant and not isinstance(item.get("get"), dict):
            continue
        get = item["get"]
        if tolerant:
            unknown.extend(
                f"path {path}: operation keyword {key!r}"
                for key in sorted(
                    set(get) - _OPERATION_KEYS - set(_OPTIONAL_OPERATION_FACTS)
                )
            )
        parameters = _parameters(components, path, item, get, unknown)
        if not web and _folder(
            ((get.get("responses") or {}).get("200") or {})
            .get("content", {})
            .get("application/json")
        ):
            continue
        if tolerant:
            content = (
                ((get.get("responses") or {}).get("200") or {}).get("content") or {}
            ).get("application/json")
            if not isinstance(content, dict) or "schema" not in content:
                unknown.append(f"path {path}: no JSON schema for status 200")
                content = {"schema": {}}
            tags = get.get("tags") or [None]
            if tags == [None]:
                unknown.append(f"path {path}: no tags")
        else:
            content = get["responses"]["200"]["content"]["application/json"]
            tags = get["tags"]
        operations[path] = {
            "group": GROUPS.get(tags[0], tags[0]),
            "parameters": parameters,
            "response": schema_facts(
                content["schema"], unknown, f"path {path} response"
            ),
        }
        if tolerant:
            operations[path] |= {
                k: get[k] for k in _OPTIONAL_OPERATION_FACTS if k in get
            }
        if "example" in content:
            examples.append(
                {"template": path, "name": "default", "response": content["example"]}
            )
        for name, example in content.get("examples", {}).items():
            if tolerant and not (isinstance(example, dict) and "value" in example):
                unknown.append(f"path {path}: example {name!r} without inline value")
                continue
            examples.append(
                {"template": path, "name": name, "response": example["value"]}
            )
    return schemas, operations, writes, examples


def web_access(spec):
    """Server, sign-in header and the general rate rules of a web variant."""
    (server,) = spec["servers"]
    (scheme,) = spec["components"]["securitySchemes"].values()
    assert scheme["type"] == "apiKey" and scheme["in"] == "header", scheme
    assert spec["security"] == [
        {name: []} for name in spec["components"]["securitySchemes"]
    ]
    return {
        "server": server["url"],
        "api_key_header": scheme["name"],
        "rate_limits": rate_rules(spec["x-rate-limits"]),
    }


def _source(profile: str, facts: dict[str, Any], source: Path | None) -> bytes:
    path = source or SPEC_DIR / Path(facts["source_file"]).name
    raw = path.read_bytes()
    assert hashlib.sha256(raw).hexdigest() == facts["sha256"], (
        f"{profile}: review a new source with scripts/compare_local_api_spec.py "
        "before updating the pin"
    )
    return raw


def _formatted(target: Path, text: str) -> str:
    # Formatting is deterministic and also checked by the repository's Ruff gate.
    import subprocess
    import sys

    return subprocess.check_output(
        [sys.executable, "-m", "ruff", "format", "--stdin-filename", str(target), "-"],
        input=text,
        text=True,
    )


def _table(name: str, value: Any, annotation: str = "dict[str, Any]") -> str:
    return (
        f"{name}: {annotation} = "
        + pprint.pformat(value, sort_dicts=False, width=85)
        + "\n"
    )


def local_targets(pinned: dict[str, Any], raw: bytes) -> dict[Path, str]:
    """The local catalog, written as before the web variants (byte for byte)."""
    facts = pinned["profiles"][LOCAL]
    commit, sha256 = pinned["commit"], facts["sha256"]
    schemas, operations, examples = extract(yaml.safe_load(raw))
    assert len(operations) == facts["operations"]["get"]
    header = (
        '"""Reviewed API facts. Rebuild with scripts/update_local_api_catalog.py.\n\n'
        "Adapted from Bosch Thermotechnik GmbH (2026), Apache-2.0.\n"
        "See LICENSE in this directory. Descriptions and examples are omitted.\n"
        '"""\n\nfrom typing import Any\n\n'
    )
    data = header + f'SOURCE_COMMIT = "{commit}"\nSOURCE_SHA256 = "{sha256}"\n\n'
    data += _table("SCHEMAS", schemas) + "\n" + _table("OPERATIONS", operations)
    fixture = {
        "source_commit": commit,
        "source_sha256": sha256,
        "copyright": "Bosch Thermotechnik GmbH 2026",
        "license": "Apache-2.0",
        "templates": list(operations),
        "examples": examples,
    }
    print(f"{LOCAL}: {len(operations)} operations and {len(examples)} examples")
    return {
        COMPONENT / "local_api" / "_data.py": data,
        ROOT / "tests/fixtures/local_api_examples.json": json.dumps(
            fixture, indent=2, ensure_ascii=False
        )
        + "\n",
    }


def _web_header(subject: str) -> str:
    return (
        f'"""{subject}\n\nRebuild with scripts/update_local_api_catalog.py. '
        "Adapted from Bosch Thermotechnik\nGmbH (2026), Apache-2.0; see LICENSE and "
        "NOTICE in this directory.\nDescriptions and examples are omitted. Imported "
        "only by\n_spec_catalog.load_web_catalog, in the import executor.\n"
        '"""\n\nfrom typing import Any\n\n'
    )


def _check_examples(profile, schemas, operations, examples) -> None:
    """Every read example matches its response contract with the schemas of
    its variant, after the tolerance rules the local decoder applies to a
    received answer (local_api/compatibility.py), so the pinned facts and the
    documented answers agree."""
    import sys

    if str(ROOT) not in sys.path:  # also when started as a file
        sys.path.insert(0, str(ROOT))
    from custom_components.bosch_buderus_heating.local_api.compatibility import (
        received_document,
        response_for_validation,
    )
    from custom_components.bosch_buderus_heating.local_api.json import load_json
    from custom_components.bosch_buderus_heating.local_api.schema import (
        matches,
        setting,
    )

    wrong = []
    for row in examples:
        schema = operations[row["template"]]["response"]
        # Read as a received answer is read (numbers as the decoder has them).
        payload = load_json(json.dumps(row["response"]).encode())
        document = response_for_validation(received_document(payload))
        if not matches(document, schema, schemas=schemas) and (
            setting(schema)
            or not matches(document, schema, open_value=True, schemas=schemas)
        ):
            wrong.append(f"{row['template']}:{row['name']}")
    assert not wrong, f"{profile}: examples outside their contract: {wrong}"


def web_targets(pinned: dict[str, Any], raws: dict[str, bytes]) -> dict[Path, str]:
    """Both web catalogs, their shared schema table and their examples."""
    extracted = {}
    for profile in WEB_PROFILES:
        facts = pinned["profiles"][profile]
        spec = yaml.safe_load(raws[profile])
        schemas, operations, writes, examples = extract_web(spec)
        assert spec["info"]["version"] == facts["info_version"], profile
        assert len(operations) == facts["operations"]["get"], profile
        assert len(writes) == facts["operations"]["put"], profile
        _check_examples(profile, schemas, operations, examples)
        extracted[profile] = (spec, schemas, operations, writes, examples)
    local_templates = set(yaml.safe_load(raws[LOCAL])["paths"])
    first, second = (extracted[profile][1] for profile in WEB_PROFILES)
    shared = {
        name: schema
        for name, schema in first.items()
        if name in second and second[name] == schema
    }
    result = {
        WEB_SCHEMAS: _web_header("Schemas the K40 and K30 Open Web API catalogs share.")
        + f'SOURCE_COMMIT = "{pinned["commit"]}"\n\n'
        + _table("SCHEMAS", shared)
    }
    fixture: dict[str, Any] = {
        "source_commit": pinned["commit"],
        "copyright": "Bosch Thermotechnik GmbH 2026",
        "license": "Apache-2.0",
        "profiles": {},
    }
    for profile in WEB_PROFILES:
        facts = pinned["profiles"][profile]
        spec, schemas, operations, writes, examples = extracted[profile]
        access = web_access(spec)
        own = {name: s for name, s in schemas.items() if name not in shared}
        # Reads only the local access delivers under this variant; a K30 has
        # no local access, so nothing is local only there.
        local_only = (
            sorted(local_templates - set(spec["paths"])) if profile == "k40-web" else []
        )
        data = _web_header(f"Reviewed Open Web API facts ({profile}).")
        data += f'SOURCE_COMMIT = "{pinned["commit"]}"\n'
        data += f'SOURCE_FILE = "{facts["source_file"]}"\n'
        data += f'SOURCE_SHA256 = "{facts["sha256"]}"\n'
        data += f'INFO_VERSION = "{facts["info_version"]}"\n'
        data += f'SERVER_URL = "{access["server"]}"\n'
        data += f'API_KEY_HEADER = "{access["api_key_header"]}"\n\n'
        data += _table("RATE_LIMITS", access["rate_limits"], "list[list[Any]]")
        data += "\n# Schemas of this variant that the shared table does not hold.\n"
        data += _table("SCHEMAS", own) + "\n"
        data += _table("OPERATIONS", operations) + "\n"
        data += _table("PUTS", writes) + "\n"
        data += _table("LOCAL_ONLY", tuple(local_only), "tuple[str, ...]")
        result[WEB_MODULES[profile]] = data
        fixture["profiles"][profile] = {
            "source_sha256": facts["sha256"],
            "templates": list(operations),
            "writes": list(writes),
            "examples": examples,
        }
        print(
            f"{profile}: {len(operations)} reads, {len(writes)} PUT templates, "
            f"{len(examples)} examples, {len(own)} own schemas"
        )
    result[WEB_EXAMPLES] = _one_row_per_line(fixture)
    return result


def _one_row_per_line(fixture: dict[str, Any]) -> str:
    """JSON with each template and example on a line of its own."""

    def dumped(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, separators=(",", ":"))

    lines = ["{"]
    for key, value in fixture.items():
        if key != "profiles":
            lines.append(f"{dumped(key)}:{dumped(value)},")
    lines.append('"profiles":{')
    for index, (profile, facts) in enumerate(fixture["profiles"].items()):
        lines.append(f"{dumped(profile)}:{{")
        for number, (key, value) in enumerate(facts.items()):
            end = "," if number < len(facts) - 1 else ""
            if isinstance(value, list):
                lines.append(f"{dumped(key)}:[")
                lines += [
                    dumped(row) + ("," if row_number < len(value) - 1 else "")
                    for row_number, row in enumerate(value)
                ]
                lines.append("]" + end)
            else:
                lines.append(f"{dumped(key)}:{dumped(value)}{end}")
        lines.append("}" + ("," if index < len(fixture["profiles"]) - 1 else ""))
    lines += ["}", "}"]
    return "\n".join(lines) + "\n"


def targets(
    profiles: tuple[str, ...], sources: dict[str, Path] | None = None
) -> dict[Path, str]:
    """Every generated file of the given profiles, formatted.

    The web catalogs are always written together (they share a schema
    table) and read the local source for the reads only it delivers.
    """
    pinned = pin()
    sources = sources or {}
    web = bool(set(profiles) & set(WEB_PROFILES))
    needed = {LOCAL, *WEB_PROFILES} if web else {LOCAL}
    raws = {
        profile: _source(profile, pinned["profiles"][profile], sources.get(profile))
        for profile in PROFILES
        if profile in needed
    }
    result: dict[Path, str] = {}
    if LOCAL in profiles:
        result |= local_targets(pinned, raws[LOCAL])
    if web:
        result |= web_targets(pinned, raws)
    return {
        target: _formatted(target, text) if target.suffix == ".py" else text
        for target, text in result.items()
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "source",
        type=Path,
        nargs="?",
        help="a copy of one pinned source file (default: scripts/api_spec/)",
    )
    parser.add_argument("--profile", choices=PROFILES, action="append")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    profiles = tuple(args.profile or PROFILES)
    sources = {}
    if args.source is not None:
        by_name = {
            Path(facts["source_file"]).name: profile
            for profile, facts in pin()["profiles"].items()
        }
        profile = by_name.get(args.source.name, LOCAL)
        sources[profile] = args.source
        profiles = tuple(args.profile or (profile,))
    for target, text in targets(profiles, sources).items():
        if args.check:
            assert target.read_text(encoding="utf-8") == text, target
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding="utf-8")
    print("Verified" if args.check else "Written", ", ".join(profiles))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
