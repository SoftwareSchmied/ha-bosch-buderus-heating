"""L-10: the cooling of a K30/K40 heat pump needs a gateway update.

Like the app, one answer pattern of the discovery says that the gateway
firmware is too old for the cooling of a heating circuit: the circuit's
cooling control type (``cooling/controlType``) answers 404 while its
cooling mode (``cooling/operationMode``) answers 500. A repair notice then
asks for a gateway update, and the diagnostics name the circuits. Nothing
is written and no update is started. A 404 of the control type alone (an
older cooling) and every other answer stay silent, as in the app. The
app's second variant of the pattern depends on a setting of its own that
the integration does not know; it is left out.

Pure logic without Home Assistant imports. Expected, untested on a real
installation.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final, Protocol

ISSUE_KEY: Final = "cooling_gateway_update_required"
_CONTROL_TYPE: Final = re.compile(r"^(/heatingCircuits/hc[0-9]+)/cooling/controlType$")
NOT_FOUND: Final = "http_404"
SERVER_ERROR: Final = "http_500"


class PathResult(Protocol):
    """The discovery's result of one path (``DiscoveryPathDiagnostic``)."""

    @property
    def bulk_result(self) -> str: ...

    @property
    def fallback_result(self) -> str | None: ...

    @property
    def discovered(self) -> bool: ...


def _result(item: PathResult | None) -> str | None:
    if item is None or item.discovered:
        return None
    return item.fallback_result or item.bulk_result


def circuits_needing_update(paths: Mapping[str, PathResult]) -> tuple[str, ...]:
    """The heating circuits (``hc1`` …) whose cooling answers the pattern."""
    found: list[str] = []
    for path, item in paths.items():
        match = _CONTROL_TYPE.fullmatch(path)
        if match is None or _result(item) != NOT_FOUND:
            continue
        if _result(paths.get(match[1] + "/cooling/operationMode")) == SERVER_ERROR:
            found.append(match[1].rsplit("/", 1)[-1])
    return tuple(sorted(found, key=lambda item: int(item[2:])))


def diagnostics(paths: Mapping[str, PathResult]) -> dict[str, object]:
    """Whether the notice applies and for which circuits (no identifiers)."""
    circuits = circuits_needing_update(paths)
    return {"update_required": bool(circuits), "circuits": list(circuits)}
