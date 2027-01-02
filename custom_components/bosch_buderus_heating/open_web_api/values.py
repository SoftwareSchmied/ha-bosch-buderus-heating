"""Open Web API documents as the resources of the integration (Plan 3.16).

The Open Web API serves the documents of the gateway in the form of the
specification, as the local interface does (the same schemas), so values and
units stay as the gateway reports them and the existing normalization of the
integration applies (``C`` is °C, ``mins`` is minutes: unit_contracts.py). Only
what differs from the forms the resource parser knows is adjusted here
(Phase 0, Q5/Q8):

- ``emonValue`` carries its unit in ``unit`` (like the local decoder reads it),
  not in ``unitOfMeasure``;
- ``pumpVolumeFlow`` reports 65535 without a state entry when the flow is
  below the range of its sensor; locally that raw value is the declared
  state "lowflow", so it is marked the same way and never becomes a reading.

``allowedValues`` come live from each answer and are never rewritten (their
case is the plant's). Imports neither Home Assistant nor aiohttp itself.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final

from ..pointt.models import Resource
from ..pointt.parsers import parse_resource

# The raw value of a flow below the measuring range of its sensor.
LOW_FLOW_RAW: Final = 65535
_PUMP_FLOW: Final = re.compile(r"/heatSources/[^/]+/pumpVolumeFlow")


def normalize_document(document: Mapping[str, object]) -> dict[str, object]:
    """A copy of one document in the form the resource parser reads."""
    data = dict(document)
    if (
        data.get("type") == "emonValue"
        and "unitOfMeasure" not in data
        and isinstance(data.get("unit"), str)
    ):
        data["unitOfMeasure"] = data["unit"]
    path = data.get("id")
    value = data.get("value")
    if (
        isinstance(path, str)
        and _PUMP_FLOW.fullmatch(path)
        and type(value) is int
        and value == LOW_FLOW_RAW
    ):
        state = data.get("state")
        rows = (
            [row for row in state if isinstance(row, Mapping)]
            if isinstance(state, list)
            else []
        )
        if not any(LOW_FLOW_RAW in row.values() for row in rows):
            data["state"] = [*rows, {"lowflow": LOW_FLOW_RAW}]
    return data


def to_resource(document: object, *, path: str | None = None) -> Resource:
    """One Open Web API document as a resource (raises ``InvalidPayload`` for
    a document that is no object or belongs to another path)."""
    if isinstance(document, Mapping):
        document = normalize_document(document)
    return parse_resource(document, path=path)
