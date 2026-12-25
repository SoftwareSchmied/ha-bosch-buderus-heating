"""Extract the contract facts of a pinned Open Web API specification.

Run by hand when the pin changes (never in a test):

    python -I tests/helpers/open_web_api_extract.py PROFILE SPEC.yaml OUT.yaml

The specification is read with yaml.safe_load only and nothing of it is
executed. Descriptions, summaries, titles and examples are dropped; what
stays are the paths, parameters, schemas, the 2xx answers, the request body
of each PUT, the rate-limit rules and the error statuses. The format of the
output is read by tests/helpers/open_web_api_spec.py (and nothing else):

- "paths": one line per path template, {get: {...}, put: {...}} with
  "params" (names of components.parameters, or inline parameters),
  "status" and "schema" (2xx answer), "headers" (only where the answer does
  not carry exactly RateLimit and RateLimit-Policy), "body" (PUT request
  body), "limits" (x-rate-limits of the operation) and "errors" only where
  they differ from "error_codes";
- "components": parameters, schemas, responses, headers.

The source SHA-256 is taken over the file as git stores it (LF line ends).
"""

from __future__ import annotations

import hashlib
import json
import sys
from typing import Any

import yaml

DROP = frozenset(
    {"description", "summary", "example", "examples", "tags", "title", "externalDocs"}
)
RATE_HEADERS = sorted(["RateLimit-Policy", "RateLimit"])
PARAMETER = "#/components/parameters/"


def facts(node: Any, *, names: bool = False) -> Any:
    """Drop annotations; the keys of "properties" are field names and stay."""
    if isinstance(node, dict):
        return {
            key: facts(value, names=key == "properties" and not names)
            for key, value in node.items()
            if names or key not in DROP
        }
    if isinstance(node, list):
        return [facts(value) for value in node]
    return node


def _answer(operation: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    params: list[Any] = []
    for item in operation.get("parameters", ()):
        ref = item.get("$ref", "")
        if ref.startswith(PARAMETER):
            params.append(ref.removeprefix(PARAMETER))
        else:
            params.append(facts(item))
    if params:
        result["params"] = params
    for code, answer in operation["responses"].items():
        if not str(code).startswith("2"):
            continue
        result["status"] = int(code)
        content = answer.get("content", {}).get("application/json")
        if content is not None:
            result["schema"] = facts(content["schema"])
        headers = sorted(answer.get("headers", {}))
        if headers != RATE_HEADERS:
            result["headers"] = headers
    if "requestBody" in operation:
        result["body"] = facts(
            operation["requestBody"]["content"]["application/json"]["schema"]
        )
    if "x-rate-limits" in operation:
        result["limits"] = operation["x-rate-limits"]
    result["errors"] = sorted(
        int(code) for code in operation["responses"] if not str(code).startswith("2")
    )
    return result


def extract(raw: bytes) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    spec = yaml.safe_load(raw)
    paths: dict[str, Any] = {}
    error_sets: dict[str, dict[tuple[int, ...], int]] = {}
    for path, item in spec["paths"].items():
        entry: dict[str, Any] = {}
        for method, operation in item.items():
            if method == "parameters":
                continue
            if method not in ("get", "put"):
                raise SystemExit(f"unexpected method {method} at {path}")
            entry[method] = _answer(operation)
            errors = tuple(entry[method]["errors"])
            counts = error_sets.setdefault(method, {})
            counts[errors] = counts.get(errors, 0) + 1
        paths[path] = entry
    error_codes = {
        method: list(max(counts, key=counts.__getitem__))
        for method, counts in error_sets.items()
    }
    for entry in paths.values():
        for method, answer in entry.items():
            if answer["errors"] == error_codes[method]:
                del answer["errors"]
    servers = [
        {
            "url": server["url"],
            "variables": {
                name: {"default": variable.get("default")}
                for name, variable in server.get("variables", {}).items()
            },
        }
        for server in spec.get("servers", ())
    ]
    components = spec.get("components", {})
    head = {
        "openapi": spec["openapi"],
        "info": {"title": spec["info"]["title"], "version": spec["info"]["version"]},
        "servers": servers,
        "x-rate-limits": spec.get("x-rate-limits", []),
        "error_codes": error_codes,
    }
    rest = {
        key: facts(components[key])
        for key in ("parameters", "schemas", "responses", "headers")
        if key in components
    }
    return spec, head, {"paths": paths, "components": rest}


def main(profile: str, source: str, target: str) -> None:
    with open(source, "rb") as handle:
        raw = handle.read().replace(b"\r\n", b"\n")
    spec, head, body = extract(raw)
    text = (
        f"# Contract facts of {profile} ({head['info']['version']}), extracted\n"
        "# from the pinned specification (PIN.json, NOTICE); descriptions and\n"
        "# examples removed.\n"
    )
    text += yaml.safe_dump(head, sort_keys=False, width=100000)
    text += "paths:\n" + "".join(
        "  "
        + json.dumps(path)
        + ": "
        + yaml.safe_dump(entry, default_flow_style=True, width=100000)
        for path, entry in body["paths"].items()
    )
    text += yaml.safe_dump(
        {"components": body["components"]}, sort_keys=False, width=100000
    )
    assert yaml.safe_load(text)["paths"] == body["paths"]
    with open(target, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    operations = {
        method: sum(method in item for item in spec["paths"].values())
        for method in ("get", "put")
    }
    print(
        json.dumps(
            {
                "profile": profile,
                "info_version": head["info"]["version"],
                "source_sha256": hashlib.sha256(raw).hexdigest(),
                "extract_sha256": hashlib.sha256(text.encode()).hexdigest(),
                "operations": operations,
                "size": len(text),
            }
        )
    )


if __name__ == "__main__":
    main(*sys.argv[1:4])
