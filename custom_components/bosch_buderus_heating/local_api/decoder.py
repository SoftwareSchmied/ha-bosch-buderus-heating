"""Decode complete local response forms without guessing device or cloud links."""

from __future__ import annotations

import base64
import binascii
import math
from dataclasses import replace
from datetime import datetime
from decimal import Decimal
from types import MappingProxyType
from typing import Any, cast
from urllib.parse import parse_qsl

from ..gateway_identity import GatewayNamespace, IdentityContext
from ..unit_contracts import DURATION_UNITS, ENERGY_UNITS, TEMPERATURE_UNITS
from .catalog import ReadRequest, response_schema, validate_path
from .compatibility import received_document, response_for_validation
from .errors import LocalResourceError, Problem
from .json import DEFAULT_LIMITS, JsonLimits, load_json
from .models import (
    AccessPoint,
    AccessPointList,
    ConfigurationValue,
    DataIssue,
    DeviceFault,
    DeviceFaultList,
    DevicePattern,
    Fault,
    FaultList,
    InclusionEntry,
    InclusionWhitelist,
    JsonObject,
    JsonValue,
    LocalObservation,
    NamedNumber,
    NamedValues,
    Recording,
    RecordingGroup,
    RecordingSample,
    ReferenceList,
    ResourceData,
    ResourceReference,
    ScalarValue,
    SystemInfo,
    SystemModule,
    UpdateModule,
    UpdateReport,
    UpdateStatus,
    ValueArray,
)
from .schema import is_number, iso_datetime, matches, setting

# Preserve the reported unit; normalization/conversion belongs to later adapters.
_UNITS = frozenset(
    {
        "",
        "%",
        "1/min",
        "bar",
        "C",
        "°C",
        "K",
        "count",
        "db",
        "dB",
        "kW",
        "kWh",
        "l/h",
        "l/min",
        # Pressure spellings of generic signals (for example a pressure
        # difference); only recognized, never converted.
        "mbar",
        "hPa",
        "kPa",
        "Pa",
        "min",
        "mins",
        "h",
        "ppm",
        "rpm",
        "s",
        "W",
        "Wh",
        "wh",
    }
)


_SCALAR_TYPES = frozenset({"floatValue", "integerValue", "stringValue"})


def _freeze(value: Any) -> JsonValue:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze(child) for key, child in value.items()})
    if isinstance(value, list):
        return tuple(_freeze(child) for child in value)
    return cast(JsonValue, value)


def _object(value: dict[str, Any]) -> JsonObject:
    return cast(JsonObject, _freeze(value))


def _identifier(value: str | int | Decimal) -> str | int:
    if isinstance(value, Decimal):
        if value != value.to_integral_value():
            raise LocalResourceError(Problem.INVALID_METADATA)
        return int(value)
    return value


def _unit_issues(unit: str | None, *, required: bool = False) -> tuple[DataIssue, ...]:
    if unit is None or unit == "":
        return (DataIssue.MISSING_UNIT,) if required else ()
    return () if known_unit(unit) else (DataIssue.UNKNOWN_UNIT,)


def known_unit(unit: str) -> bool:
    """A local unit, or a spelling of the alias list the cloud reads too
    (``KWh``, ``degC``, ``hours`` ...). Nothing is converted here."""
    return (
        unit in _UNITS
        or unit in TEMPERATURE_UNITS
        or unit in DURATION_UNITS
        or unit in ENERGY_UNITS
    )


def _reference(raw: dict[str, Any]) -> ResourceReference:
    validate_path(raw["id"])
    return ResourceReference(raw["id"], raw["uri"])


def _named(rows: list[dict[str, Any]], *, single: bool) -> tuple[NamedNumber, ...]:
    result: dict[str, NamedNumber] = {}
    for row in rows:
        if not row or (single and len(row) != 1):
            raise LocalResourceError(Problem.INVALID_METADATA)
        for name, value in row.items():
            if name in result or not is_number(value):
                raise LocalResourceError(Problem.INVALID_METADATA)
            result[name] = NamedNumber(name, value)
    return tuple(result.values())


def _decoded_text(raw: dict[str, Any]) -> tuple[str | None, tuple[DataIssue, ...]]:
    config = raw.get("valueConfig")
    if not isinstance(config, dict):
        return None, ()
    if "maxLength" in config and (
        type(config["maxLength"]) is not int or config["maxLength"] < 0
    ):
        raise LocalResourceError(Problem.INVALID_METADATA)
    charset, coding = config.get("charset"), config.get("codingType")
    if not isinstance(charset, str) or not isinstance(coding, str):
        return None, (DataIssue.UNSUPPORTED_TEXT_ENCODING,)
    charset = charset.replace("-", "").upper()
    if coding.lower() == "ascii" and charset in {"UTF8", "ASCII"}:
        return raw["value"], ()
    if coding.lower() != "base64" or charset not in {
        "UTF16",
        "UTF8",
        "ASCII",
    }:
        return None, (DataIssue.UNSUPPORTED_TEXT_ENCODING,)
    try:
        data = base64.b64decode(raw["value"], validate=True)
        encoding = {"UTF16": "utf-16-be", "UTF8": "utf-8", "ASCII": "ascii"}[charset]
        if charset == "UTF16" and data.startswith((b"\xff\xfe", b"\xfe\xff")):
            encoding = "utf-16"
        return data.decode(encoding), ()
    except ValueError, UnicodeError, binascii.Error:
        raise LocalResourceError(Problem.INVALID_METADATA) from None


def _scalar(raw: dict[str, Any]) -> ScalarValue:
    numeric = raw["type"] in {"floatValue", "integerValue"}
    minimum, maximum, step = (
        raw.get(key) if numeric else None
        for key in ("minValue", "maxValue", "stepSize")
    )
    if (minimum is not None and maximum is not None and minimum > maximum) or (
        step is not None and step <= 0
    ):
        raise LocalResourceError(Problem.INVALID_METADATA)
    state = raw.get("state", []) if numeric else []
    states = _named([state] if isinstance(state, dict) else state, single=False)
    # The gateway's key order of a state map changes between answers; the
    # states' values do not: in their order, the options stay the same.
    states = tuple(sorted(states, key=lambda item: (item.value, item.name)))
    decoded, issues = _decoded_text(raw) if raw["type"] == "stringValue" else (None, ())
    value = raw["value"]
    unit = raw.get("unitOfMeasure") if numeric else None
    allowed = tuple(raw.get("allowedValues", ())) if not numeric else ()
    return ScalarValue(
        value,
        unit,
        allowed,
        minimum,
        maximum,
        step,
        states,
        tuple(
            state.name for state in states if is_number(value) and state.value == value
        ),
        decoded,
        issues + _unit_issues(unit),
    )


def _recording_sample(sample: object) -> RecordingSample:
    """One slot as it came; a slot that is no number pair is kept as it is
    and judged by the reader (``recordings.parse``: ``invalid_value``)."""
    if not isinstance(sample, dict):
        return RecordingSample(None, None)
    return RecordingSample(sample.get("y"), sample.get("c"))


def _recording(raw: dict[str, Any]) -> Recording:
    """Slot by slot: a faulty slot never drops the recording, and a group
    whose end lies before its start drops that group only."""
    groups = []
    issues = list(_unit_issues(raw.get("unitOfMeasure"), required=True))
    for row in raw["values"]:
        start, end = iso_datetime(row["startTime"]), iso_datetime(row["endTime"])
        if end < start:
            issues.append(DataIssue.REVERSED_GROUP)
            continue
        groups.append(
            RecordingGroup(
                row["sampleRate"],
                start,
                end,
                tuple(_recording_sample(sample) for sample in row["recording"]),
            )
        )
    return Recording(
        _reference(raw["recordedResource"]),
        raw["recordingType"],
        raw.get("unitOfMeasure"),
        tuple(groups),
        tuple(issues),
    )


def _decode(raw: dict[str, Any]) -> ResourceData:
    match raw["type"]:
        case "floatValue" | "integerValue" | "stringValue":
            return _scalar(raw)
        case "arrayData":
            return ValueArray(tuple(raw["values"]), tuple(raw.get("allowedValues", ())))
        case "emonValue":
            return NamedValues(
                _named(raw["values"], single=True),
                raw.get("unit"),
                _unit_issues(raw.get("unit"), required=True),
            )
        case "refEnum":
            refs = tuple(_reference(row) for row in raw["references"])
            if len({ref.id for ref in refs}) != len(refs):
                raise LocalResourceError(Problem.INVALID_METADATA)
            return ReferenceList(refs)
        case "configData":
            return ConfigurationValue(_object(raw["values"]))
        case "systeminfo":
            modules = tuple(
                SystemModule(
                    row["Tok"],
                    row["Id"],
                    row.get("Ver"),
                    _identifier(row["ModuleSerialNumber"])
                    if "ModuleSerialNumber" in row
                    else None,
                    row.get("ModuleHwIdentStr"),
                    row.get("ProductSerialNumber"),
                    row.get("ProductName"),
                )
                for row in raw["values"]
            )
            return SystemInfo(
                raw["status"], raw["timeStamp"], raw["gatewayId"], modules
            )
        case "errorList":
            return FaultList(
                tuple(
                    Fault(row["dcd"], row["ccd"], row["orig"], row["dlv"], row["fc"])
                    for row in raw["values"]
                )
            )
        case "deviceErrors":
            return DeviceFaultList(
                tuple(
                    DeviceFault(
                        row["errorType"],
                        row["occurrenceId"],
                        row["value"],
                        tuple(row["allowedValues"]),
                    )
                    for row in raw["values"]
                )
            )
        case "apList":
            return AccessPointList(
                tuple(
                    AccessPoint(row["ssid"], row["strength"], row["secType"])
                    for row in raw["values"]
                )
            )
        case "inclusionWhitelist":
            return InclusionWhitelist(
                tuple(
                    InclusionEntry(
                        row["assignedHC"],
                        row["actualDevices"],
                        row["maxSupportedDevices"],
                        tuple(
                            DevicePattern(pattern["type"], pattern["pattern"])
                            for pattern in row["sgtinPattern"]
                        ),
                    )
                    for row in raw["value"]
                )
            )
        case "updateStatus":
            return UpdateStatus(_object(raw["value"]))
        case "updateReport":
            return UpdateReport(
                raw["timeStamp"],
                raw["recipeId"],
                raw["status"],
                raw["gatewayId"],
                tuple(
                    UpdateModule(
                        _identifier(
                            row["moduleId"] if "moduleId" in row else row["module_id"]
                        ),
                        row["status"],
                        row["timeStamp"],
                        _object(row),
                    )
                    for row in raw["values"]
                ),
                tuple(_object(row) for row in raw.get("logs", ())),
            )
        case "yRecordingExtended":
            return _recording(raw)
    raise LocalResourceError(Problem.INVALID_SCHEMA)


def decode_resource(
    request: ReadRequest,
    body: bytes,
    *,
    context: IdentityContext,
    observed_at: datetime,
    observed_monotonic: float,
    limits: JsonLimits = DEFAULT_LIMITS,
) -> LocalObservation:
    """Decode one successful response. HTTP outcomes belong to the transport."""
    if (
        not isinstance(context, IdentityContext)
        or context.namespace != GatewayNamespace.K40_LOCAL
        or not isinstance(observed_at, datetime)
        or observed_at.utcoffset() is None
        or type(observed_monotonic) not in {int, float}
        or not math.isfinite(observed_monotonic)
        or observed_monotonic < 0
    ):
        raise LocalResourceError(Problem.INVALID_CONTEXT)
    schema = response_schema(request)
    payload = load_json(body, limits=limits)
    if not isinstance(payload, dict):
        raise LocalResourceError(Problem.INVALID_SCHEMA)
    if not _response_id_matches(payload.get("id"), request):
        raise LocalResourceError(Problem.WRONG_RESOURCE)
    payload = received_document(payload)
    document = response_for_validation(payload)
    undeclared = False
    if not matches(document, schema):
        # A value of a resource that is no setting and that the pinned schema
        # does not list yet (a later firmware, or a list the specification
        # added later, such as the radio device assignment in v16): read and
        # marked, as by the cloud. A setting keeps the strict list.
        kind = payload.get("type")
        if (
            not isinstance(kind, str)
            or kind not in _SCALAR_TYPES
            or setting(schema)
            or not matches(document, schema, open_value=True)
        ):
            raise LocalResourceError(Problem.INVALID_SCHEMA)
        undeclared = True
    data = _decode(payload)
    if undeclared and isinstance(data, ScalarValue):
        data = replace(data, issues=(*data.issues, DataIssue.UNDECLARED_VALUE))
    return LocalObservation(
        request,
        context,
        observed_at,
        observed_monotonic,
        payload["type"],
        # v16 no longer requires the flag on a folder (refEnum): not writeable.
        bool(payload.get("writeable", 0)),
        bool(payload["recordable"]) if "recordable" in payload else None,
        data,
        _object(payload),
    )


def _response_id_matches(value: object, request: ReadRequest) -> bool:
    if value == request.path:
        return True
    if (
        not isinstance(value, str)
        or "yRecordingExtended" not in request.definition.response_schemas
    ):
        return False
    path, separator, query = value.partition("?")
    if not separator or path != request.path:
        return False
    try:
        pairs = parse_qsl(
            query,
            keep_blank_values=True,
            strict_parsing=True,
            errors="strict",
            max_num_fields=3,
        )
    except ValueError, UnicodeError:
        return False
    return (
        len({key for key, _ in pairs}) == len(pairs)
        and tuple(sorted(pairs)) == request.query
    )
