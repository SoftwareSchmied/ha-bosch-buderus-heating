"""Tolerant parsers with strict validation of known PointT fields."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence

from ..numbers import finite as _finite
from .bulk import normalize_resource_path
from .exceptions import (
    InvalidBatchEnvelope,
    InvalidPayload,
    ResourceError,
    ResourceForbidden,
    ResourceNotAcceptable,
    ResourceNotFound,
    ResourceOmitted,
    ResourcePasswordChanged,
    ResourcePreconditionRequired,
)
from .models import (
    BatchItemResult,
    Gateway,
    JsonScalar,
    JsonValue,
    Resource,
    ResourceMetadata,
    ResourceReference,
)
from .redaction import safe_error_details


def _mapping(value: object, *, message: str) -> Mapping[str, object]:
    if not isinstance(value, Mapping):
        raise InvalidPayload(message)
    return value


def _sequence(value: object, *, message: str) -> Sequence[object]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes, bytearray)):
        raise InvalidPayload(message)
    return value


def _optional_string(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidPayload("Expected a string field")
    return value


def _required_string(value: object, *, message: str) -> str:
    result = _optional_string(value)
    if not result:
        raise InvalidPayload(message)
    return result


def _optional_number(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise InvalidPayload("Expected a numeric field")
    if not _finite(value):
        raise InvalidPayload("Expected a finite numeric field")
    return float(value)


def _status(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdecimal():
        try:
            return int(value)
        except ValueError:  # P84: more digits than int() reads
            return None
    return None


def _json_value(value: object) -> JsonValue:
    if (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and not _finite(value)
    ):
        # NaN, infinity or a whole number no float can hold: every check of
        # a reading would fail on it.
        raise InvalidPayload("Expected a finite JSON number")
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return {str(key): _json_value(item) for key, item in value.items()}
    raise InvalidPayload("Unsupported JSON value")


def _scalar(value: object) -> JsonScalar:
    parsed = _json_value(value)
    if isinstance(parsed, (list, dict)):
        raise InvalidPayload("Expected a scalar value")
    return parsed


def _response_resource_path(path: str) -> str:
    """Keep invalid paths from cloud payloads inside protocol error handling."""
    try:
        return normalize_resource_path(path)
    except ValueError as err:
        raise InvalidPayload("Response contained an invalid resource path") from err


def _lenient_string(value: object) -> str | None:
    """Optional descriptive gateway fields: an unexpected type is just absent."""
    return value if isinstance(value, str) else None


def _presence(data: Mapping[str, object], key: str) -> bool | None:
    """Whether a secret field of the gateway list holds something.

    None: the field is not in the answer. The value itself is never kept.
    """
    if key not in data:
        return None
    value = data[key]
    return value is not None and value != "" and value is not False


def parse_gateway(payload: object) -> Gateway:
    """Parse one gateway while tolerating unknown fields."""
    data = _mapping(payload, message="Gateway response must be an object")
    gateway_id = _required_string(
        data.get(
            "deviceId",
            data.get("id", data.get("gatewayId", data.get("gateway_id"))),
        ),
        message="Gateway response did not contain an ID",
    )
    return Gateway(
        gateway_id=gateway_id,
        device_type=_lenient_string(data.get("deviceType", data.get("device_type"))),
        model=_lenient_string(data.get("model")),
        firmware_version=_lenient_string(
            data.get("firmwareVersion", data.get("firmware_version"))
        ),
        user_password_set=_presence(data, "userPassword"),
        gateway_password_set=_presence(data, "gatewayPassword"),
    )


def parse_gateway_list(payload: object) -> tuple[tuple[Gateway, ...], int]:
    """Parse a gateway list and count entries that cannot be read.

    One unreadable entry, for example a new device of the account without an
    ID, does not block the others. Only a list without any readable entry is
    an invalid answer.
    """
    items: Sequence[object]
    if isinstance(payload, Mapping) and "gateways" in payload:
        items = _sequence(
            payload["gateways"], message="Gateway list field must be an array"
        )
    elif isinstance(payload, Mapping):
        items = (payload,)
    else:
        items = _sequence(payload, message="Gateway list response must be an array")
    gateways: list[Gateway] = []
    skipped = 0
    for item in items:
        try:
            gateways.append(parse_gateway(item))
        except InvalidPayload:
            skipped += 1
    if skipped and not gateways:
        raise InvalidPayload("Gateway list did not contain a readable gateway")
    return tuple(gateways), skipped


def parse_gateways(payload: object) -> tuple[Gateway, ...]:
    """Parse common gateway list response variants, skipping unreadable entries."""
    return parse_gateway_list(payload)[0]


def parse_part_number(payload: object) -> str:
    """Parse a gateway part-number response."""
    data = _mapping(payload, message="Part-number response must be an object")
    return _required_string(
        data.get("partNumber", data.get("partnumber", data.get("value"))),
        message="Part-number response did not contain a value",
    )


# #187: the lists of an air conditioner (functions, schedule, solar) carry
# each member as a complete resource in their references (value, unit, limits,
# options, writability); the apps read the values only there, as some units
# refuse reading a function on its own (403). Only these lists keep such a
# resource, every other container keeps the path and name alone.
EMBEDDED_REFERENCE_CONTAINERS = frozenset(
    {
        "/airConditioning/standardFunctions",
        "/airConditioning/advancedFunctions",
        "/airConditioning/switchPrograms/list",
        "/pv/list",
    }
)
# A bound of the kept resources per list (memory protection); entries beyond
# it keep their path only.
MAX_EMBEDDED_REFERENCES = 32


# The fields of a reference that only names its target.
_REFERENCE_FIELDS = frozenset({"id", "path", "uri", "name"})


def _embedded_resource(item: Mapping[str, object], path: str) -> Resource | None:
    """The resource a reference carries (an entry with more than its path),
    parsed by the rules of a single reading; None for a path-only entry or
    one that cannot be read as a resource (its path stays)."""
    if not set(item) - _REFERENCE_FIELDS or path in EMBEDDED_REFERENCE_CONTAINERS:
        return None
    try:
        return parse_resource(item, path=path)
    except InvalidPayload:
        return None


def _parse_references(
    value: object, issues: list[str] | None = None, *, embedded: bool = False
) -> tuple[ResourceReference, ...]:
    """The references of a container. X91: a list that is no list, or an
    entry with a path that is no valid resource path, names nothing to read;
    the other entries and the reading itself stay (noted in ``issues``).
    ``embedded``: keep the resource each entry carries (#187)."""
    if value is None:
        return ()
    if not isinstance(value, list):
        if issues is not None:
            issues.append("references")
        return ()
    parsed: list[ResourceReference] = []
    kept = 0
    for item in value:
        if isinstance(item, str):
            path: object = item
            name: object = None
        elif isinstance(item, Mapping):
            path = item.get("id", item.get("path"))
            name = item.get("name")
        else:
            continue  # an entry without a path names nothing to read
        if not isinstance(path, str) or not path:
            continue  # an entry without a path names nothing to read
        try:
            reference_path = _response_resource_path(path)
        except InvalidPayload:
            if issues is not None and "references" not in issues:
                issues.append("references")
            continue
        resource = (
            _embedded_resource(item, reference_path)
            if embedded and isinstance(item, Mapping) and kept < MAX_EMBEDDED_REFERENCES
            else None
        )
        kept += resource is not None
        parsed.append(
            ResourceReference(
                path=reference_path,
                name=name if isinstance(name, str) else None,
                resource=resource,
            )
        )
    return tuple(parsed)


# The states that mark a numeric value as no reading.
NUMERIC_ERROR_STATES = ("short", "open", "overflow", "underflow", "invalid")
# Readings whose state "na" (not available) is a placeholder as well: a
# system pressure without a valid measurement is no pressure of 0 bar.
NOT_AVAILABLE_STATE = "na"
NOT_AVAILABLE_PATHS = frozenset({"/heatSources/systemPressure"})
# L-17: further readings whose "na" is no value, as the apps read them: the
# primary pump and the flow of a fresh water station, the solar pump and the
# mean humidity of a zone (any circuit or zone).
_NOT_AVAILABLE_PATTERN = re.compile(
    r"^/(?:dhwCircuits/[^/]+/(?:friwaPrimaryPumpModulation|volumeFlow)"
    r"|solarCircuits/[^/]+/pumpModulation"
    r"|zones/[^/]+/averageActualHumidity)$"
)


def not_available_path(path: str) -> bool:
    """Whether the state "na" of this reading marks it as no value (L-17):
    the system pressure and the readings of ``_NOT_AVAILABLE_PATTERN``."""
    return path in NOT_AVAILABLE_PATHS or bool(_NOT_AVAILABLE_PATTERN.fullmatch(path))


# P01-F4: a generous bound of the state list (memory protection). A longer
# list keeps its first entries up to the bound; its value stays a reading.
MAX_STATE_ENTRIES = 256


def _state_marker(value: object) -> int | float | None:
    """A numeric marker of the state list: a finite number, or a text that
    holds one ("-3276.8"); anything else marks nothing."""
    if _finite(value):
        assert isinstance(value, (int, float))
        return value
    if isinstance(value, str):
        try:
            number = float(value.strip())
        except ValueError:
            return None
        return number if math.isfinite(number) else None
    return None


def _parse_numeric_error_states(
    value: object, keys: tuple[str, ...] = NUMERIC_ERROR_STATES
) -> tuple[tuple[int | float, ...], bool]:
    """Retain only bounded numeric error markers, never arbitrary state data.

    X91: an entry that is no object, or a marker that holds no number, is
    left out; the markers of the other entries still count. Only a state
    that is no list makes the markers unknown. P01-F4: of a longer list the
    first ``MAX_STATE_ENTRIES`` entries count.
    """
    if value is None:
        return (), True
    if not isinstance(value, list):
        return (), False
    markers: set[int | float] = set()
    for item in value[:MAX_STATE_ENTRIES]:
        if not isinstance(item, Mapping):
            continue
        for key in keys:
            marker = _state_marker(item.get(key))
            if marker is not None:
                markers.add(marker)
    return tuple(sorted(markers)), True


# A4/#73: the state a flow reports below its sensor's measuring range, as the
# local access declares it ("lowflow", "LOW_FLOW").
_LOW_FLOW_STATE = re.compile(r"(?:^|[^a-z0-9])low[_ -]?flow(?:[^a-z0-9]|$)")
# P94: the names an error marker can have in the diagnostics; a flow below the
# range of its sensor is "low_flow", whatever its spelling.
LOW_FLOW_NAME = "low_flow"
ERROR_STATE_NAMES = frozenset(
    {*NUMERIC_ERROR_STATES, NOT_AVAILABLE_STATE, LOW_FLOW_NAME}
)


def _parse_error_state_names(
    value: object, keys: tuple[str, ...] = NUMERIC_ERROR_STATES
) -> tuple[tuple[int | float, str], ...]:
    """P94: each error marker with the name of its entry (``ERROR_STATE_NAMES``
    only), by the same rules as the markers themselves; for the diagnostics,
    which tell the name and never the value."""
    if not isinstance(value, list):
        return ()
    names: set[tuple[int | float, str]] = set()
    for item in value[:MAX_STATE_ENTRIES]:
        if not isinstance(item, Mapping):
            continue
        for key in keys:
            marker = _state_marker(item.get(key))
            if marker is not None:
                names.add((marker, key))
        for key, raw in item.items():
            if (
                isinstance(key, str)
                and _LOW_FLOW_STATE.search(key.casefold()) is not None
                and (marker := _state_marker(raw)) is not None
            ):
                names.add((marker, LOW_FLOW_NAME))
    return tuple(sorted(names))


def _parse_below_range_states(value: object) -> tuple[int | float, ...]:
    """The numeric values declared as below the measuring range (P01-F4:
    of the first ``MAX_STATE_ENTRIES`` entries).

    RV1-R7: like the error markers, an entry that is no object or a marker
    that holds no number is left out; the other entries still count, and a
    text that holds a number ("65535") is a marker.
    """
    if not isinstance(value, list):
        return ()
    markers: set[int | float] = set()
    for item in value[:MAX_STATE_ENTRIES]:
        if not isinstance(item, Mapping):
            continue
        for key, raw in item.items():
            if (
                isinstance(key, str)
                and _LOW_FLOW_STATE.search(key.casefold()) is not None
                and (marker := _state_marker(raw)) is not None
            ):
                markers.add(marker)
    return tuple(sorted(markers))


# P10.2: the state entry a setpoint reports for "off" (exact key, as reported);
# a value equal to it is a switched-off setpoint, not a temperature.
OFF_STATE = "off"
# P98 (#166): the supply temperature setpoint of a heating circuit reports
# "off" of a circuit switched off for heating or for cooling as these states
# (on iCom gateways 0 and 90); only for this path, every other path keeps
# "off" alone.
CIRCUIT_OFF_STATES = ("off_heat", "off_cool")
CIRCUIT_SUPPLY_SETPOINT = re.compile(
    r"/heatingCircuits/[^/]+/supplyTemperatureSetpoint"
)


def _parse_off_states(
    value: object, keys: tuple[str, ...] = (OFF_STATE,)
) -> tuple[int | float, ...]:
    """The numeric values declared as "off" by the state list.

    A marker of another type (bool, not finite, a text without a number) is
    left out; a text that holds a number ("0") is a marker like the error
    markers. RV1-R7: an entry that is no object is left out as well; the rest
    of the list still counts. P01-F4: of the first ``MAX_STATE_ENTRIES``
    entries.
    """
    if not isinstance(value, list):
        return ()
    markers: set[int | float] = set()
    for item in value[:MAX_STATE_ENTRIES]:
        if not isinstance(item, Mapping):
            continue
        for key in keys:
            marker = _state_marker(item.get(key))
            if marker is not None:
                markers.add(marker)
    return tuple(sorted(markers))


def _parse_availability_flag(
    data: Mapping[str, object], key: str
) -> tuple[bool | None, bool]:
    """Read a used/available flag; an absent flag is valid and unreported."""
    if key not in data:
        return None, True
    raw = data[key]
    if isinstance(raw, bool):
        return raw, True
    # The TC100.2 RRC controller sends the JSON strings "true"/"false"; any
    # letter case counts. Other texts and numbers remain malformed.
    if isinstance(raw, str) and raw.strip().casefold() in ("true", "false"):
        return raw.strip().casefold() == "true", True
    return None, False


def _metadata_number(
    data: Mapping[str, object], key: str, issues: list[str]
) -> float | None:
    """A limit of the wrong type is not reported (noted in ``issues``)."""
    try:
        return _optional_number(data.get(key))
    except InvalidPayload:
        issues.append(key)
        return None


def _metadata_unit(data: Mapping[str, object], issues: list[str]) -> str | None:
    """A unit that is not a text is not reported (noted in ``issues``)."""
    unit = data.get("unitOfMeasure")
    if unit is None or isinstance(unit, str):
        return unit
    issues.append("unitOfMeasure")
    return None


def _metadata_writable(data: Mapping[str, object], issues: list[str]) -> bool:
    """Only a boolean or 0/1 grants a write; anything else is not reported,
    so the resource is read-only (noted in ``issues``)."""
    raw = data.get("writeable", data.get("writable", False))
    if isinstance(raw, bool | int) and raw in (0, 1):
        return bool(raw)
    issues.append("writeable")
    return False


def _metadata_allowed_values(
    data: Mapping[str, object], issues: list[str]
) -> tuple[JsonScalar, ...]:
    """The scalar options; an entry that is no scalar is left out and an
    option list that is no list offers nothing (noted in ``issues``)."""
    raw = data.get("allowedValues")
    if raw is None:
        return ()
    if not isinstance(raw, list):
        issues.append("allowedValues")
        return ()
    options: list[JsonScalar] = []
    for item in raw:
        try:
            options.append(_scalar(item))
        except InvalidPayload:
            if "allowedValues" not in issues:
                issues.append("allowedValues")
    return tuple(options)


SWITCH_PROGRAM_FIELDS = (
    "setpointProperty",
    "maxNbOfSwitchPoints",
    "maxNbOfSwitchPointsPerDay",
    "switchPointTimeRaster",
    "switchPoints",
    # The range of an absolute program (numbers instead of levels).
    "switchPointMin",
    "switchPointMax",
    "switchPointResolution",
)
# The weekly programs of an air conditioner (``deviceType`` ``rac``) and their
# configuration. A program is read without checking its ``type``, and the
# configuration lists one object per operation mode in ``allowedValues``; both
# are kept for the program rules instead of being refused. Only these exact
# paths, never a heating path.
_AIRCON_PROGRAM = re.compile(r"^/airConditioning/switchPrograms/program[1-9]$")
AIRCON_PROGRAM_CONFIGURATION = "/airConditioning/switchPrograms/configuration"
_AIRCON_CONFIGURATION_FIELDS = (
    "allowedValues",
    "maxNbOfSwitchPoints",
    "maxNbOfSwitchPointsPerDay",
    "switchPointTimeRaster",
)


def _aircon_configuration(path: str, data: Mapping[str, object]) -> bool:
    """The air-conditioner program configuration with mode objects."""
    allowed = data.get("allowedValues")
    return (
        path == AIRCON_PROGRAM_CONFIGURATION
        and isinstance(allowed, list)
        and any(isinstance(item, Mapping) for item in allowed)
    )


# L-50: the state text of an operation mode is kept when it is short; a
# longer one (a sentence) is dropped.
MAX_INFO_TEXT = 16
# S-42: the days until a planned regeneration of a water softener. Without a
# reported limit the vendor's app offers 1 and 15 days (each limit on its
# own), so the integration does the same, in days or without a unit only.
_SOFTENER_PLAN = re.compile(r"^/swCircuits/[^/]+/regeneration/singleRegAppoint$")
SOFTENER_PLAN_BOUNDS = (1.0, 15.0)
_DAY_UNITS = frozenset({"", "none", "d", "days"})


def _fallback_bounds(
    path: str, unit: str | None, minimum: float | None, maximum: float | None
) -> tuple[float | None, float | None]:
    """The app's limits where the resource reports none."""
    if (
        (minimum is not None and maximum is not None)
        or not _SOFTENER_PLAN.fullmatch(path)
        or (unit or "").strip().casefold() not in _DAY_UNITS
    ):
        return minimum, maximum
    low, high = SOFTENER_PLAN_BOUNDS
    return (
        low if minimum is None else minimum,
        high if maximum is None else maximum,
    )


def _info_text(path: str, value: object) -> str | None:
    """The ``infoText`` of an operation mode: a short printable text."""
    if not path.endswith("/operationMode") or not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > MAX_INFO_TEXT or not text.isprintable():
        return None
    return text


def parse_resource(payload: object, *, path: str | None = None) -> Resource:
    """Parse one resource without rejecting unknown vendor fields."""
    data = _mapping(payload, message="Resource response must be an object")
    resource_path = path or _required_string(
        data.get("id"), message="Resource response did not contain an ID"
    )
    resource_path = _response_resource_path(resource_path)
    if path is not None and "id" in data:
        response_id = _required_string(
            data["id"], message="Resource ID must be a string"
        )
        if _response_resource_path(response_id) != resource_path:
            raise InvalidPayload("Resource ID did not match the requested path")

    aircon_configuration = _aircon_configuration(resource_path, data)
    # Metadata of the wrong type counts as not reported; the value stays.
    metadata_issues: list[str] = []
    allowed_values: tuple[JsonScalar, ...] = ()
    if not aircon_configuration:
        allowed_values = _metadata_allowed_values(data, metadata_issues)

    values_raw = data.get("values")
    values: tuple[JsonValue, ...] = ()
    if values_raw is not None:
        # PointT normally returns an array here, but structured resources such
        # as systemPressureRange use one object directly. Normalize both wire
        # formats so downstream entity extraction stays shape-independent.
        if isinstance(values_raw, Mapping):
            values = (_json_value(values_raw),)
        elif isinstance(values_raw, list):
            values = tuple(_json_value(item) for item in values_raw)
        else:
            # X91: values of another shape (a text, a number) are not
            # reported; the rest of the answer stays.
            metadata_issues.append("values")
            values_raw = None

    writable = _metadata_writable(data, metadata_issues)
    unit = _metadata_unit(data, metadata_issues)
    minimum = _metadata_number(data, "minValue", metadata_issues)
    maximum = _metadata_number(data, "maxValue", metadata_issues)
    minimum, maximum = _fallback_bounds(resource_path, unit, minimum, maximum)

    error_keys = (
        (*NUMERIC_ERROR_STATES, NOT_AVAILABLE_STATE)
        if not_available_path(resource_path)
        else NUMERIC_ERROR_STATES
    )
    numeric_error_values, numeric_error_states_valid = _parse_numeric_error_states(
        data.get("state"), error_keys
    )
    below_range_values = _parse_below_range_states(data.get("state"))
    if below_range_values:
        # Not a reading either: shown as unknown, like the local access.
        numeric_error_values = tuple(
            sorted({*numeric_error_values, *below_range_values})
        )
    try:
        step_size = _optional_number(data.get("stepSize"))
    except InvalidPayload:
        step_size = None
    step_size_valid = "stepSize" not in data or step_size is not None
    used, used_valid = _parse_availability_flag(data, "used")
    available, available_valid = _parse_availability_flag(data, "available")
    program_fields = (
        {key: _json_value(data[key]) for key in SWITCH_PROGRAM_FIELDS if key in data}
        if data.get("type") == "switchProgram"
        or (
            _AIRCON_PROGRAM.fullmatch(resource_path) is not None
            and isinstance(data.get("switchPoints"), list)
        )
        else {}
    )
    if aircon_configuration:
        program_fields = {
            key: _json_value(data[key])
            for key in _AIRCON_CONFIGURATION_FIELDS
            if key in data
        }
    switch_fields = frozenset(program_fields)
    info_text = _info_text(resource_path, data.get("infoText"))
    if data.get("type") == "stringValue" and isinstance(data.get("valueConfig"), dict):
        # TP-05: the text coding of a name (charset, coding, length); kept
        # with its content, and still listed as an unknown field.
        program_fields["valueConfig"] = _json_value(data["valueConfig"])
    resource_type = data.get("type")
    if resource_type is not None and not isinstance(resource_type, str):
        # X91: a type that is no text is not reported; the value stays.
        metadata_issues.append("type")
        resource_type = None
    references = _parse_references(
        data.get("references"),
        metadata_issues,
        embedded=resource_path in EMBEDDED_REFERENCE_CONTAINERS,
    )
    return Resource(
        path=resource_path,
        value=_json_value(data.get("value")),
        has_value="value" in data,
        values=values,
        has_values=values_raw is not None,
        metadata=ResourceMetadata(
            resource_type=resource_type,
            unit=unit,
            allowed_values=allowed_values,
            allowed_values_missing="allowedValues" not in data,
            minimum=minimum,
            maximum=maximum,
            writable=writable,
            numeric_error_values=numeric_error_values,
            numeric_error_states_valid=numeric_error_states_valid,
            below_range_values=below_range_values,
            error_state_names=_parse_error_state_names(data.get("state"), error_keys),
            off_values=_parse_off_states(
                data.get("state"),
                (OFF_STATE, *CIRCUIT_OFF_STATES)
                if CIRCUIT_SUPPLY_SETPOINT.fullmatch(resource_path)
                else (OFF_STATE,),
            ),
            step_size=step_size,
            step_size_valid=step_size_valid,
            used=used,
            available=available,
            availability_flags_valid=used_valid and available_valid,
            metadata_issues=tuple(metadata_issues),
        ),
        references=references,
        program_fields=program_fields,
        info_text=info_text,
        unknown_fields=frozenset(data)
        - switch_fields
        - {
            "id",
            "type",
            "value",
            "values",
            "references",
            "allowedValues",
            "writeable",
            "writable",
            "recordable",
            "unitOfMeasure",
            "minValue",
            "maxValue",
            "stepSize",
            "state",
            "used",
            "available",
        },
    )


def resource_error(path: str, status: int) -> ResourceError:
    """Map a per-resource HTTP status to a stable exception."""
    if status == 403:
        return ResourceForbidden(path, status)
    if status == 404:
        return ResourceNotFound(path, status)
    if status == 406:
        return ResourceNotAcceptable(path, status)
    if status == 428:
        return ResourcePreconditionRequired(path, status)
    if status == 423:
        return ResourcePasswordChanged(path, status)
    return ResourceError(path, status)


def _same_json(first: object, second: object) -> bool:
    """Equal JSON values; ``1`` and ``1.0`` are equal, ``true`` and ``1`` not."""
    if isinstance(first, Mapping) and isinstance(second, Mapping):
        return first.keys() == second.keys() and all(
            _same_json(first[key], second[key]) for key in first
        )
    if isinstance(first, list | tuple) and isinstance(second, list | tuple):
        return len(first) == len(second) and all(
            _same_json(one, other) for one, other in zip(first, second, strict=True)
        )
    if _plain_number(first) and _plain_number(second):
        return first == second
    return type(first) is type(second) and first == second


def _plain_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _same_bulk_item(first: Mapping[str, object], second: Mapping[str, object]) -> bool:
    """X135: two bulk items of one path with the same answer; the spelling of
    the path itself (with or without ``/resource``) does not count."""
    return _same_json(
        {key: value for key, value in first.items() if key != "resourcePath"},
        {key: value for key, value in second.items() if key != "resourcePath"},
    )


def parse_batch_response(
    payload: object, *, gateway_id: str, requested_paths: Sequence[str]
) -> tuple[BatchItemResult, ...]:
    """Parse a partial-success PointT bulk response in request order."""
    envelopes = _sequence(payload, message="Bulk response must be an array")
    if not envelopes:
        raise InvalidBatchEnvelope("Bulk response was empty")

    selected: Mapping[str, object] | None = None
    for envelope in envelopes:
        if not isinstance(envelope, Mapping):
            # X91: an entry that is no object answers for no gateway; the
            # entry of the requested gateway still counts.
            continue
        candidate = envelope
        if candidate.get("gatewayId") in (None, gateway_id):
            selected = candidate
            if candidate.get("gatewayId") == gateway_id:
                break
    if selected is None:
        raise InvalidBatchEnvelope(
            "Bulk response did not contain the requested gateway"
        )

    raw_items = _sequence(
        selected.get("resourcePaths"),
        message="Bulk gateway item did not contain resource paths",
    )
    indexed: dict[str, Mapping[str, object]] = {}
    # X135: a path the answer names twice with different content; neither
    # entry is taken, as which one belongs to the reading cannot be told.
    contradicted: set[str] = set()
    for raw_item in raw_items:
        if not isinstance(raw_item, Mapping):
            # X91: an item that is no object answers for no path; the paths
            # it would have answered get their own "omitted" result below.
            continue
        item = raw_item
        raw_path = item.get("resourcePath")
        if isinstance(raw_path, str):
            try:
                response_path = _response_resource_path(raw_path)
            except InvalidPayload:
                # Ignore an unindexable item; requested paths absent from the
                # remaining response still receive their own malformed result.
                continue
            previous = indexed.get(response_path)
            if previous is not None and not _same_bulk_item(previous, item):
                contradicted.add(response_path)
            indexed[response_path] = item

    results: list[BatchItemResult] = []
    for requested in requested_paths:
        path = normalize_resource_path(requested)
        indexed_item = indexed.get(path)
        if indexed_item is None:
            results.append(
                BatchItemResult(
                    gateway_id=gateway_id,
                    path=path,
                    status=None,
                    error=ResourceOmitted("Bulk response omitted a requested path"),
                )
            )
            continue
        if path in contradicted:
            # X135: no usable answer for the reading, as if left out: a single
            # read may recover it, the last good value stays within its limit.
            results.append(
                BatchItemResult(
                    gateway_id=gateway_id,
                    path=path,
                    status=None,
                    error=ResourceOmitted(
                        "Bulk response answered a requested path twice "
                        "with different content"
                    ),
                )
            )
            continue

        server_status = _status(indexed_item.get("serverStatus"))
        if server_status != 200:
            status = server_status or 0
            results.append(
                BatchItemResult(
                    gateway_id=gateway_id,
                    path=path,
                    status=server_status,
                    error=resource_error(path, status),
                    server_status=server_status,
                    error_details=safe_error_details(indexed_item),
                )
            )
            continue

        gateway_response = indexed_item.get("gatewayResponse")
        if not isinstance(gateway_response, Mapping):
            results.append(
                BatchItemResult(
                    gateway_id=gateway_id,
                    path=path,
                    status=server_status,
                    error=InvalidPayload(
                        "Bulk item did not contain a gateway response"
                    ),
                    server_status=server_status,
                )
            )
            continue
        gateway_status = _status(gateway_response.get("status"))
        if gateway_status != 200:
            status = gateway_status or 0
            results.append(
                BatchItemResult(
                    gateway_id=gateway_id,
                    path=path,
                    status=gateway_status,
                    error=resource_error(path, status),
                    server_status=server_status,
                    gateway_status=gateway_status,
                )
            )
            continue

        try:
            resource = parse_resource(gateway_response.get("payload"), path=path)
        except InvalidPayload as err:
            results.append(
                BatchItemResult(
                    gateway_id=gateway_id,
                    path=path,
                    status=gateway_status,
                    error=err,
                    server_status=server_status,
                    gateway_status=gateway_status,
                )
            )
        else:
            results.append(
                BatchItemResult(
                    gateway_id=gateway_id,
                    path=path,
                    status=gateway_status,
                    resource=resource,
                    server_status=server_status,
                    gateway_status=gateway_status,
                )
            )
    return tuple(results)
