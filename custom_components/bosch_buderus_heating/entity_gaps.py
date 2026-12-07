"""P94 (#146, #166): why an entity of a system shown without a cloud has no
value, for the diagnostics (``views_without_cloud[].entities_without_value``).

For each enabled entity of the view that is unavailable or unknown: its
platform, its translation key, its key (the part of its unique ID after the
gateway, masked like a path), the masked path template of its reading, its
state and a fixed reason:

* the failure of the last read of its reading: ``forbidden`` (403),
  ``not_found`` (404), ``timeout``, ``expired``, ``malformed`` or ``failed``;
* ``stale``: the last read did not confirm the value (also a reading skipped
  for the cycle budget, not supplied right now by the local access or whose
  source stopped);
* ``not_read``: the reading is known but was not read yet (also one known
  only from the stored inventory);
* ``not_offered``: the gateway does not offer the reading (the result of the
  search or of the survey of the tree, if any, gives the failure instead);
* ``no_reading``: no known reading belongs to the entity (a calculated
  value, or a reading neither the search nor the survey names);
* with a current answer: for an iCom gateway read in full through its local
  access the display code of the sensor rules (``icom_supplements.display``,
  such as ``error_marker`` with ``device_code`` ``open``); ``not_shown`` when
  those rules would show the value or for another gateway.

Never a value, an entity ID, a name or an identifier. The list is sorted by
path template and key, entities with a reading first, and holds at most
``MAX_ENTRIES`` entries; ``count`` counts them all.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any, Final

from .circuit_supply import canonical_supply_path
from .cloud_results import NO_ANSWER_PREFIX
from .entity_keys import semantic_key
from .icom_supplements import SHOWN, display_with_code
from .pointt.redaction import (
    diagnostic_resource_path,
    masked_path,
    resource_path_template,
)
from .state_twins import CONTROL_SUFFIX

MAX_ENTRIES: Final = 100
# The failure categories of a read (of the coordinator, the search and the
# survey of the tree) and the reason they give.
_FAILURES: Final = {
    "http_403": "forbidden",
    "forbidden": "forbidden",
    "http_404": "not_found",
    "not_found": "not_found",
    "timeout": "timeout",
    "requesttimeout": "timeout",
    "request_timeout": "timeout",
    "expired": "expired",
    "malformed": "malformed",
}
FAILED: Final = "failed"
STALE: Final = "stale"
NOT_READ: Final = "not_read"
# Categories of a reading that was not read (yet) or not confirmed, without a
# failed request: known only from the stored inventory, skipped for the cycle
# budget, not supplied right now by the local access, or its source stopped.
_NOT_FAILED: Final = {
    "startup_inventory": NOT_READ,
    "poll_deferred": STALE,
    "local_not_current": STALE,
    "source_stopped": STALE,
    # A write the next read did not confirm: the value is not confirmed, the
    # read itself did not fail.
    "holiday_write_unconfirmed": STALE,
    "write_not_confirmed": STALE,
    "rrc_write_unconfirmed": STALE,
}
NOT_OFFERED: Final = "not_offered"
NO_READING: Final = "no_reading"
NOT_SHOWN: Final = "not_shown"
REASONS: Final = frozenset(
    {*_FAILURES.values(), FAILED, STALE, NOT_READ, NOT_OFFERED, NO_READING, NOT_SHOWN}
)
# The states of an entity without a value; an entity that is not loaded has
# no state at all.
_WITHOUT_VALUE: Final = frozenset({"unavailable", "unknown"})
# Platforms whose state is unknown until something happens.
_UNKNOWN_BY_DESIGN: Final = frozenset({"button", "event", "scene"})
# A key is its reading's, perhaps with one part of its value after it, and
# with the suffix of a control; a reading has at least two parts.
_MIN_PARTS: Final = 2
_TOKEN: Final = re.compile(r"[a-z0-9_]{1,64}")
# The search's results that say nothing about a refusal.
_NO_RESULT: Final = frozenset({"success", "not_attempted", "pending"})
_SURVEY_OK: Final = "ok"
# The type of a directory: it names other paths and holds no value.
_DIRECTORY: Final = "refEnum"


def failure_reason(category: str | None) -> str:
    """The reason of a failure category of a read (a fixed code)."""
    if not category:
        return FAILED
    if category in _NOT_FAILED:
        return _NOT_FAILED[category]
    return _FAILURES.get(category.removeprefix(NO_ANSWER_PREFIX), FAILED)


def _template(path: str) -> str:
    """A path as a template: every part that looks like an identifier hidden
    first, then the circuits and other logical names as placeholders."""
    return resource_path_template(diagnostic_resource_path(masked_path(path)))


def _masked_key(rest: str) -> str:
    """The key of an entity, masked like a path (``hc1`` becomes ``{hc}``, a
    part that looks like an identifier is hidden)."""
    return _template("/" + rest.replace(":", "/")).strip("/").replace("/", ":")


def _token(value: object) -> str | None:
    if value is None:
        return None
    return value if isinstance(value, str) and _TOKEN.fullmatch(value) else "other"


def _results(view: Any, *, icom: bool) -> tuple[dict[str, str], frozenset[str]]:
    """The failed results of the search of the view and, for an iCom gateway,
    of the last survey of its tree (which wins), and the paths the survey
    answered."""
    failed: dict[str, str] = {}
    report = getattr(view, "discovery_diagnostics", None)
    for path, item in (getattr(report, "paths", None) or {}).items():
        result = getattr(item, "fallback_result", None) or getattr(
            item, "bulk_result", None
        )
        if isinstance(result, str) and result not in _NO_RESULT:
            failed[path] = result
    answered: set[str] = set()
    source = None
    if icom:
        client = getattr(view, "client", None)
        source = getattr(client, "source", None)
    inventory = getattr(source() if callable(source) else None, "inventory", None)
    results = inventory.results() if inventory is not None else {}
    for path, result in results.items():
        if result == _SURVEY_OK:
            answered.add(path)
            failed.pop(path, None)
        else:
            failed[path] = result
    return failed, frozenset(answered)


def _keys(known: Iterable[str]) -> dict[str, str]:
    """The key of each known reading (the one its entity is made with: its
    path, the usual name of a short supply path, or a legacy key), with the
    path."""
    from .sensor import legacy_unique_keys

    keys: dict[str, str] = {}
    for path in sorted(known):
        keys.setdefault(semantic_key(path, None), path)
        keys.setdefault(semantic_key(canonical_supply_path(path), None), path)
    for path, legacy in legacy_unique_keys():
        if path in known:
            keys.setdefault(f"gateway:{legacy}", path)
    return keys


def _holds_value(view: Any, path: str) -> bool:
    """Whether a path is a reading with a value of its own (no directory)."""
    snapshot = (getattr(view, "data", None) or {}).get(path)
    resource = (
        snapshot.resource
        if snapshot is not None
        else (getattr(view, "resources", None) or {}).get(path)
    )
    return resource is not None and resource.metadata.resource_type != _DIRECTORY


def _reading_path(rest: str, keys: Mapping[str, str], view: Any) -> str | None:
    """The path of the reading of an entity: its key without the suffix of a
    control, or, for a reading with a value, without the last part (a part of
    the value). A directory is never the reading of a climate or another
    entity named after it."""
    parts = rest.removesuffix(CONTROL_SUFFIX).split(":")
    if len(parts) >= _MIN_PARTS and (path := keys.get(":".join(parts))):
        return path
    if (
        len(parts) - 1 >= _MIN_PARTS
        and (path := keys.get(":".join(parts[:-1])))
        and _holds_value(view, path)
    ):
        return path
    return None


def _reason(
    path: str,
    view: Any,
    failed: Mapping[str, str],
    answered: frozenset[str],
    *,
    icom: bool,
) -> tuple[str, str | None]:
    snapshot = (getattr(view, "data", None) or {}).get(path)
    if snapshot is not None:
        if not snapshot.available:
            return failure_reason(snapshot.last_error_category), None
        # The entity shows the displayed copy, which runs out of its validity
        # limit ("expired") while the stored reading stays as it was read.
        displayed = getattr(view, "displayed_cloud_snapshot", None)
        if (
            callable(displayed)
            and (shown := displayed(path)) is not None
            and not shown.available
        ):
            return failure_reason(shown.last_error_category), None
        if getattr(snapshot.freshness, "value", None) != "fresh":
            return STALE, None
        if icom:
            code, name = display_with_code(snapshot.resource)
            # The rules would show it: the entity is empty for another reason.
            return (NOT_SHOWN, None) if code == SHOWN else (code, name)
        return NOT_SHOWN, None
    if path in (getattr(view, "resources", None) or {}) or path in answered:
        return NOT_READ, None
    result = failed.get(path)
    return (NOT_OFFERED if result is None else failure_reason(result)), None


def entities_without_value(
    view: Any,
    entries: Iterable[Any],
    state_of: Callable[[str], Any],
    *,
    icom: bool,
) -> dict[str, object]:
    """The entities of a view without a value and why (see the module)."""
    prefix = f"{view.gateway.gateway_id}:"
    failed, answered = _results(view, icom=icom)
    known = {
        *(getattr(view, "resources", None) or {}),
        *(getattr(view, "data", None) or {}),
        *failed,
        *answered,
    }
    keys = _keys(known)
    found: list[dict[str, object]] = []
    for entry in entries:
        if entry.disabled_by is not None or not entry.unique_id.startswith(prefix):
            continue
        state = state_of(entry.entity_id)
        shown = None if state is None else state.state
        if shown is not None and shown not in _WITHOUT_VALUE:
            continue
        if shown == "unknown" and entry.domain in _UNKNOWN_BY_DESIGN:
            continue
        rest = entry.unique_id[len(prefix) :]
        path = _reading_path(rest, keys, view)
        reason, code = (
            (NO_READING, None)
            if path is None
            else _reason(path, view, failed, answered, icom=icom)
        )
        found.append(
            {
                "platform": _token(entry.domain),
                "translation_key": _token(entry.translation_key),
                "key": _masked_key(rest),
                "path_template": None if path is None else _template(path),
                "state": "not_loaded" if shown is None else shown,
                "reason": reason,
                "device_code": code,
            }
        )
    # Entities with a reading first, so calculated values never push them
    # out of the bounded list.
    found.sort(
        key=lambda item: (
            item["path_template"] is None,
            item["path_template"] or "",
            item["key"],
            item["platform"],
        )
    )
    return {
        "count": len(found),
        "listed_at_most": MAX_ENTRIES,
        "entries": found[:MAX_ENTRIES],
    }
