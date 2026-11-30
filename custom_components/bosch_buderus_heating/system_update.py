"""The software update of the system: its status and its last report (P19-F4).

``/system/update/status`` is read like the gateway's own update status: the
state and the progress become disabled diagnostic sensors; the identifiers
of the recipe and of the update are never offered.

``/system/update/report`` names the gateway and carries the update logs. Its
sensor (disabled, diagnostic) shows only the result of the last update
(successful, failed or cancelled) and, as a bounded attribute, the result,
previous software version, status code, time and number of log entries of
each module. The gateway ID, the module and distribution IDs and the log
texts never become a state or an attribute, nor a log record of the
integration. X126: the diagnostics show the last log lines of the report,
reduced by an allowlist (``safe_log_line``) and bounded; never an ID of the
report.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import replace
from datetime import UTC, datetime
from typing import Final

from .pointt import Resource
from .pointt.models import JsonValue
from .pointt.redaction import safe_log_line

STATUS_PATH: Final = "/system/update/status"
REPORT_PATH: Final = "/system/update/report"
# The result of the last update, in the states of the update status.
REPORT_STATES: Final = ("success", "failed", "cancelled")
_RESULTS: Final = {
    "success": "success",
    "error": "failed",
    "failed": "failed",
    "failure": "failed",
    "cancelled": "cancelled",
    "canceled": "cancelled",
}
# What the stored inventory keeps of a module of the report and of the
# status: only what the sensors show, so a backup carries no ID or log text.
_STORED_MODULE_FIELDS: Final = (
    "status",
    "previousSwVersion",
    "statusCode",
    "timeStamp",
)
_STATUS_IDENTIFIERS: Final = frozenset({"recipeId", "reciepeId", "updateId"})
# At most this many modules in the attribute.
MAX_MODULES: Final = 8
# X126: at most the last this many log lines in the diagnostics.
MAX_LOG_LINES: Final = 50
_VERSION = re.compile(r"[A-Za-z0-9._+-]{1,32}")
_DIGITS = re.compile(r"\d{1,13}")
# Times before 2000 or after 2100 are no times of an update.
_EARLIEST = 946_684_800
_LATEST = 4_102_444_800


def _modules(resource: Resource) -> list[Mapping[str, JsonValue]]:
    return [item for item in resource.values if isinstance(item, Mapping)]


def _result(value: JsonValue) -> str | None:
    if not isinstance(value, str):
        return None
    return _RESULTS.get(value.strip().casefold())


def report_state(resource: Resource) -> str | None:
    """Failed if one module failed, cancelled if one was cancelled, else
    successful when every module reports success; None without modules or
    with a result that is none of these."""
    results = [_result(item.get("status")) for item in _modules(resource)]
    if not results:
        return None
    if "failed" in results:
        return "failed"
    if "cancelled" in results:
        return "cancelled"
    return "success" if all(item == "success" for item in results) else None


def _time(value: JsonValue) -> str | None:
    """Seconds (or milliseconds) since 1970 as an ISO time in UTC."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and _DIGITS.fullmatch(value.strip()):
        value = int(value.strip())
    if not isinstance(value, int | float):
        return None
    seconds = value / 1000 if value > _LATEST else value
    if not _EARLIEST <= seconds <= _LATEST:
        return None
    return datetime.fromtimestamp(int(seconds), UTC).isoformat()


def _status_code(value: JsonValue) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if value != int(value) or not 0 <= value < 1_000_000:
        return None
    return int(value)


def _module(item: Mapping[str, JsonValue]) -> dict[str, object]:
    version = item.get("previousSwVersion")
    logs = item.get("logs")
    return {
        "result": _result(item.get("status")),
        "previous_version": (
            version
            if isinstance(version, str) and _VERSION.fullmatch(version)
            else None
        ),
        "status_code": _status_code(item.get("statusCode")),
        "time": _time(item.get("timeStamp")),
        "log_entries": len(logs) if isinstance(logs, list) else 0,
    }


def stored_resource(resource: Resource) -> Resource:
    """The status and the report as the stored inventory keeps them: the
    report's modules with only the shown fields and the number of their log
    entries, the status without its identifiers."""
    if resource.path == REPORT_PATH:
        values: list[JsonValue] = []
        for item in _modules(resource):
            module: dict[str, JsonValue] = {
                key: item[key] for key in _STORED_MODULE_FIELDS if key in item
            }
            logs = item.get("logs")
            if isinstance(logs, list):
                module["logs"] = [{} for _ in logs]
            values.append(module)
        return replace(resource, values=tuple(values))
    if resource.path == STATUS_PATH and isinstance(resource.value, Mapping):
        value = {
            key: item
            for key, item in resource.value.items()
            if key not in _STATUS_IDENTIFIERS
        }
        return replace(resource, value=value)
    return resource


def report_attributes(resource: Resource) -> dict[str, object]:
    """The bounded summary of the report; never an ID or a log text."""
    modules = _modules(resource)
    return {
        "module_count": len(modules),
        "modules": [_module(item) for item in modules[:MAX_MODULES]],
    }


def log_diagnostics(resource: Resource | None) -> dict[str, object] | None:
    """X126: the last log lines of the report for the diagnostics, or None
    without a report.

    The lines of all modules in the order of the report; of them the last
    ``MAX_LOG_LINES``, each reduced by ``safe_log_line`` (at most 200
    characters) with the number of its module in the report (never its ID)
    and its time to the second. A line without text or with nothing harmless
    left is not shown and counts as removed.
    """
    if resource is None or resource.path != REPORT_PATH:
        return None
    entries: list[tuple[int, JsonValue]] = []
    for number, module in enumerate(_modules(resource), start=1):
        logs = module.get("logs")
        if isinstance(logs, list):
            entries.extend((number, item) for item in logs)
    considered = entries[-MAX_LOG_LINES:]
    lines: list[dict[str, object]] = []
    for number, item in considered:
        if not isinstance(item, Mapping):
            continue
        text = safe_log_line(item.get("msg"))
        if text is not None:
            lines.append(
                {
                    "module": number,
                    "time": _time(item.get("timeStampMs")),
                    "text": text,
                }
            )
    return {
        "log_lines_total": len(entries),
        "log_lines_considered": len(considered),
        "log_lines_removed": len(considered) - len(lines),
        "log_lines": lines,
    }
