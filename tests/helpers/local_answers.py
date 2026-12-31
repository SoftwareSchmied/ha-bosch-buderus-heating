"""Synthetic answers of the local interface of a K40/MX400 plant for a
running local access: the probe of the access and its read client
(package OA-T1c; shared by tests/helpers/mode_harness.py).

The answers come from the factories of the local tests
(tests/test_local_probe.response, tests/test_local_identity.cloud_system,
tests/test_local_polling.success), imported here once at the top, so a
helper that runs in the event loop imports nothing late.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

from custom_components.bosch_buderus_heating.local_api.decoder import decode_resource
from custom_components.bosch_buderus_heating.local_api.models import ScalarValue
from custom_components.bosch_buderus_heating.local_probe import ProbePath
from custom_components.bosch_buderus_heating.local_read import ReadMetrics
from custom_components.bosch_buderus_heating.local_transport import (
    LocalProbeExchange,
)
from tests.test_local_identity import cloud_system
from tests.test_local_polling import success
from tests.test_local_probe import response

# Answers in the typed form of the interface for paths whose value is no
# number (OA-T1d task 4): the heat demand is a list of texts (arrayData) as
# the plant sends it; answered as the number 21 it became a measurement
# sensor the plant never has, a row of its own about an hour into the local
# plant view. The texts of TEXTS_ANSWERED answer as the capture of the K40
# has them (CAPTURED_TEXTS).
TYPED: Final[dict[str, dict[str, Any]]] = {
    "/heatSources/actualHeatDemand": {
        "type": "arrayData",
        "writeable": 0,
        "values": ["ch"],
        "allowedValues": ["", "ch", "dhw", "frost"],
    },
}
# The hot gas temperature of the first heat pump, a local single value the
# Open Web API delivers as well (its simulator answers 42.5 °C): the local
# plant of the harness offers it and reads it early (mode_harness, LOCAL_AFTER;
# OA-11b, the hand-over to the local access), with a value of its own, so a
# test sees which access a shown value came from.
HOT_GAS: Final = "/heatSources/hs1/refrigerant/hotGasTemp"
# Counts as the plant sends them: a number without a unit (task 3 of OA-11b:
# answered as 21 °C, a count of starts stored a unit the plant never sends,
# and at the hand-over its entry was set aside beside the app's sensor
# instead of staying with its entity ID). The recordings of a count are
# series of their own.


# Units as a K40 sends them, by the kind of the path (OA-T1d-N6, RV-OA-11b
# round 3): before, every path answered in "C", also the volume flow of a heat
# source, and the unit rule of local single values then dropped the unit and
# class its cloud gives it (primary_flow_rate_pc0 without L/h). The paths of
# the redacted capture of a K40 heat pump keep its unit (also for the other
# circuits, sources and devices of the same kind); every other path takes the
# unit its name says, and a state, a status or a text none.
_CAPTURE: Final = (
    Path(__file__).parents[1]
    / "fixtures"
    / "local_capture"
    / "k40rf-heat-pump-2026-11-08.jsonl"
)
_NUMBERED: Final = re.compile(r"/(hs|hc|dhw|zone|device|sc|input)\d+(?=/|$)")


def _template(path: str) -> str:
    return _NUMBERED.sub(lambda match: f"/{match.group(1)}N", path)


def _captured_units() -> dict[str, str]:
    units: dict[str, str] = {}
    for line in _CAPTURE.read_text(encoding="utf-8").splitlines():
        body = json.loads(line).get("body") or {}
        unit = body.get("unitOfMeasure")
        if isinstance(unit, str) and isinstance(body.get("id"), str):
            units.setdefault(_template(body["id"]), unit)
    return units


CAPTURED_UNITS: Final = _captured_units()
# The answer types of the capture that carry no number (a text, a list).
TEXT_TYPES: Final = frozenset({"stringValue", "arrayData"})


def _captured_texts() -> dict[str, dict[str, Any]]:
    """The documents of the capture whose value is no number, by template
    (ON-N1 B4: answered as the number 21, the operating status of a circuit,
    a text of an enum, became a measurement sensor without its enum once the
    local plant view served it alone)."""
    texts: dict[str, dict[str, Any]] = {}
    for line in _CAPTURE.read_text(encoding="utf-8").splitlines():
        body = json.loads(line).get("body") or {}
        if body.get("type") in TEXT_TYPES and isinstance(body.get("id"), str):
            document = {key: value for key, value in body.items() if key != "id"}
            texts.setdefault(_template(body["id"]), document)
    return texts


CAPTURED_TEXTS: Final = _captured_texts()
# The texts of the capture the local plant answers so far: the operating
# status of the circuits (ON-N1 B4). The other texts and lists of the capture
# still answer as the number 21; answered as captured, the heat generator
# sensor, the firmware version and the heat demand of a wave changed in the
# rows of the local plant view (measured ON-N1), a step of its own.
TEXTS_ANSWERED: Final = frozenset(
    {"/heatingCircuits/hcN/overallStatus", "/dhwCircuits/dhwN/overallStatus"}
)
# The unit a path's last part says, in this order (the first match counts).
KIND_UNITS: Final[tuple[tuple[str, str], ...]] = (
    (r"humidity", "%"),
    (r"airquality", "ppm"),
    (r"volumeflow", "l/h"),
    (r"temp|setpoint", "C"),
    (r"pressure", "bar"),
    (r"modulation|speed|position", "%"),
    (r"power$", "W"),
    (r"consumption|yield", "kWh"),
    (r"remainingtime", "mins"),
    (r"runtime", "h"),
)


def unit_of(path: str) -> str | None:
    """The unit of the synthetic answer of a path: the unit of its kind as
    the plant sends it; none for a count, a state or a text. A recording
    keeps "C" (its series are not single values)."""
    if path.startswith("/recordings/"):
        return "C"
    if path.endswith("/numberOfStarts"):
        return None
    captured = CAPTURED_UNITS.get(_template(path))
    if captured is not None:
        return captured
    leaf = path.rsplit("/", 1)[-1].lower()
    for pattern, unit in KIND_UNITS:
        if re.search(pattern, leaf):
            return unit
    return None


VALUES: Final[dict[str, float]] = {HOT_GAS: 41.5}


def document_of(
    path: str, value: float, unit: str | None
) -> MappingProxyType[str, Any]:
    """The document of the synthetic answer of a path as a K40 sends it: its
    type and, for a value with a unit, unitOfMeasure (before, only
    {"id", "value"}: the local plant view, which takes the document, showed
    the sensors of the app it serves in L without unit and class, T05/T15
    P3, LOCAL_SCHEMA_LOST)."""
    document: dict[str, Any] = {
        "id": path,
        "type": "floatValue",
        "writeable": 0,
        "value": value,
    }
    if unit is not None:
        document["unitOfMeasure"] = unit
    return MappingProxyType(document)


def probe_exchange(context: Any, gateway_id: str) -> LocalProbeExchange:
    """The probe of a running access: every probe path answers, the system
    names the gateway and a local interface version."""
    system = {
        **cloud_system(),
        "id": ProbePath.SYSTEM.value,
        "timeStamp": "",
        "writeable": 0,
    }
    system["values"][0]["Ver"] = "1.0"
    return LocalProbeExchange(
        tuple(
            replace(
                response(path, context=context, gatewayId=gateway_id),
                body=json.dumps(system).encode(),
            )
            if path is ProbePath.SYSTEM
            else response(path, context=context)
            for path in ProbePath
        )
    )


class ReadClient:
    """The read client of a running access: every read answers a value."""

    metrics = ReadMetrics()
    reads: list[Any]
    monotonic: Callable[[], float]

    def __init__(self, context: Any, token: Any, pin: Any, **_kw: Any) -> None:
        self.context = context

    async def read(self, request: Any, **_options: Any) -> Any:
        self.reads.append(request)
        now = self.monotonic()
        value = VALUES.get(request.path, 21)
        unit = unit_of(request.path)
        result = success(
            request,
            now,
            value=value,
            data=ScalarValue(value, unit, (), None, None, None, (), (), None, ()),
            document=document_of(request.path, value, unit),
            context=self.context.identity,
        )
        template = _template(request.path)
        typed = TYPED.get(request.path) or (
            CAPTURED_TEXTS.get(template) if template in TEXTS_ANSWERED else None
        )
        if typed is None:
            return result
        observation = decode_resource(
            request,
            json.dumps({"id": request.path, **typed}).encode(),
            context=self.context.identity,
            observed_at=datetime(2026, 11, 1, tzinfo=UTC),
            observed_monotonic=now,
        )
        return replace(result, observation=observation)

    async def close(self) -> None:
        return None

    @classmethod
    def counting(cls, reads: list[Any], monotonic: Callable[[], float]) -> type:
        """A client class that records its reads in ``reads`` and stamps
        them with ``monotonic``."""
        return type(
            "CountingReadClient",
            (cls,),
            {"reads": reads, "monotonic": staticmethod(monotonic)},
        )
