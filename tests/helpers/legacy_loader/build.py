"""Build the one copy of the old loaders (plan 8.1, 3.18) from the release tags.

Run by hand from a checkout with the tags (never in a test):

    python -I tests/helpers/legacy_loader/build.py

v0.9.5 and v0.9.6-beta.1 are equal in every file used here; the build stops
when they differ. It writes, from v0.9.6-beta.1 (read with git show, as
git archive would give them):

- whole files: the configuration loader and its imports (HA-free), const.py
  and the resource models of the cloud client;
- store_loaders.py: the loader parts of connection_inventory.py,
  discovery_inventory.py, counter_selection.py and the error names of
  pointt/parsers.py, each top-level definition copied character for
  character in the order of its file;
- MANIFEST.json: the SHA-256 of every source file at both tags and of every
  copied part. tests/test_open_web_api_legacy.py compares the copy with it
  (and with the tags when git and the tags are there).

Only _shims.py and __init__.py of the copy are written by hand (stand-ins
for the parts the copy leaves out; see there).
"""

from __future__ import annotations

import ast
import hashlib
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
TAGS = ("v0.9.5", "v0.9.6-beta.1")
SOURCE_TAG = "v0.9.6-beta.1"
PACKAGE = "custom_components/bosch_buderus_heating"
COPY = HERE / "bosch_buderus_heating"
WHOLE = (
    "configuration.py",
    "gateway_identity.py",
    "icom_access.py",
    "icom_crypto.py",
    "icom_identity.py",
    "local_api/__init__.py",
    "local_api/errors.py",
    "local_api/json.py",
    "local_credentials.py",
    "local_probe.py",
    "numbers.py",
)
PARTS = (
    ("const.py", ("DOMAIN",)),
    (
        "pointt/models.py",
        (
            "Gateway",
            "ResourceReference",
            "ResourceMetadata",
            "MAX_SHARED_METADATA",
            "_SHARED_METADATA",
            "_METADATA_FIELDS",
            "_typed",
            "shared_metadata",
            "Resource",
        ),
    ),
    (
        "pointt/parsers.py",
        (
            "NUMERIC_ERROR_STATES",
            "NOT_AVAILABLE_STATE",
            "LOW_FLOW_NAME",
            "ERROR_STATE_NAMES",
        ),
    ),
    (
        "connection_inventory.py",
        (
            "MAX_ENTITY_RECORDS",
            "_FIELDS",
            "_INTERNED",
            "RetainedEntity",
            "ConnectionInventory",
        ),
    ),
    (
        "discovery_inventory.py",
        (
            "MAX_AGE",
            "MAX_RESOURCES_PER_GATEWAY",
            "metadata_only",
            "_Invalid",
            "_json",
            "_optional",
            "_number",
            "_flag",
            "_texts",
            "_scalars",
            "_error_names",
            "resource_from_data",
            "_gateway_from_data",
            "_time",
            "_Seen",
            "GatewayInventory",
            "_gateways",
            "_bounded_templates",
        ),
    ),
    ("counter_selection.py", ("MAX_ROWS", "SOURCES", "_ID", "ShownCounter", "_rows")),
)
# Parts that differ between the tags: kept once per tag (platforms.py).
PER_TAG = (("const.py", "PLATFORMS"),)
HEADER = '''"""Loader parts of v0.9.6-beta.1 (equal in v0.9.5), copied character for
character by tests/helpers/legacy_loader/build.py. Do not edit; see
MANIFEST.json for the checksums and _shims.py for the left-out parts."""

# ruff: noqa
from __future__ import annotations

import asyncio
import logging
import math
import re
import sys
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from dataclasses import fields
from typing import Final

from homeassistant.const import Platform
from homeassistant.core import callback

from ._shims import ConfigurationManagement, _not_kept, stored_resource
from .configuration import (
    ConfigurationError,
    JsonObject,
    json_object,
    require_identifier,
)
from .numbers import finite
from .platforms import PLATFORMS_V0_9_6_BETA_1 as PLATFORMS

_LOGGER = logging.getLogger(__name__)
'''


def show(tag: str, path: str) -> str:
    return subprocess.run(
        ["git", "-C", str(ROOT), "show", f"{tag}:{PACKAGE}/{path}"],
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def segments(source: str, names: tuple[str, ...]) -> dict[str, str]:
    """The top-level definitions with these names, as written in the file."""
    tree = ast.parse(source)
    lines = source.splitlines(keepends=True)
    found: dict[str, str] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            node_names = [node.name]
        elif isinstance(node, ast.Assign):
            node_names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
            node_names = [node.target.id]
        else:
            continue
        for name in node_names:
            if name in names:
                first = min(
                    [node.lineno]
                    + [d.lineno for d in getattr(node, "decorator_list", [])]
                )
                found[name] = "".join(lines[first - 1 : node.end_lineno])
    missing = sorted(set(names) - set(found))
    if missing:
        raise SystemExit(f"not found: {missing}")
    return found


def main() -> None:
    manifest: dict[str, object] = {
        "tags": list(TAGS),
        "source_tag": SOURCE_TAG,
        "files": {},
        "parts": {},
    }
    sources: dict[str, str] = {}
    by_tag: dict[str, dict[str, str]] = {}
    for path in dict.fromkeys(
        WHOLE + tuple(p for p, _n in PARTS) + tuple(p for p, _n in PER_TAG)
    ):
        texts = {tag: show(tag, path) for tag in TAGS}
        if path in WHOLE and len(set(texts.values())) != 1:
            raise SystemExit(f"{path} differs between {TAGS}")
        sources[path] = texts[SOURCE_TAG]
        by_tag[path] = texts
        manifest["files"][path] = {tag: sha(text) for tag, text in texts.items()}  # type: ignore[index]
    for path, names in PARTS:
        older = segments(by_tag[path][TAGS[0]], names)
        newer = segments(by_tag[path][TAGS[1]], names)
        changed = [name for name in names if older[name] != newer[name]]
        if changed:
            raise SystemExit(f"{path}: {changed} differ between {TAGS}")
    for path in WHOLE:
        target = COPY / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(sources[path], encoding="utf-8", newline="\n")
    body = HEADER
    for path, names in PARTS:
        parts = segments(sources[path], names)
        body += f"\n\n# --- {path}\n"
        for name in names:
            body += "\n\n" + parts[name]
            manifest["parts"][f"{path}:{name}"] = sha(parts[name])  # type: ignore[index]
    (COPY / "store_loaders.py").write_text(body, encoding="utf-8", newline="\n")
    platforms = (
        '"""The platform list of each tag, copied by build.py (the only loader part\n'
        'that differs: v0.9.6-beta.1 added Platform.DATE). Do not edit."""\n\n'
        "# ruff: noqa\nfrom typing import Final\n\n"
        "from homeassistant.const import Platform\n"
    )
    for path, name in PER_TAG:
        for tag in TAGS:
            part = segments(by_tag[path][tag], (name,))[name]
            suffix = tag.removeprefix("v").replace(".", "_").replace("-", "_").upper()
            platforms += f"\n# {tag} {path}\n" + part.replace(
                f"{name}:", f"{name}_V{suffix}:", 1
            )
            manifest["parts"][f"{tag}:{path}:{name}"] = sha(part)  # type: ignore[index]
    (COPY / "platforms.py").write_text(platforms, encoding="utf-8", newline="\n")
    manifest["platforms_sha256"] = sha(platforms)
    manifest["store_loaders_sha256"] = sha(body)
    (HERE / "MANIFEST.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    print(
        f"copied {len(WHOLE)} files and {sum(len(n) for _p, n in PARTS)} parts",
        file=sys.stderr,
    )


if __name__ == "__main__":
    main()
