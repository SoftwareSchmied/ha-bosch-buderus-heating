"""Tolerant interpretation and validation of PointT holiday resources."""

from __future__ import annotations

import base64
import binascii
import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta, timezone, tzinfo
from functools import lru_cache

from .can_holiday import circuit_holiday as can_circuit_holiday
from .legacy_holidays import (
    CAN_PERIOD_PATTERN,
    ICOM_SHARED_DHW_MODES_PATH,
    SYSTEM_INFO_PATH,
    icom_assignments,
    icom_components,
    icom_dates,
    icom_empty,
    icom_free,
    icom_mode,
    icom_modes,
    icom_slots,
    icom_temperature,
    is_icom_slot,
    is_legacy_holiday_path,
    legacy_active,
)
from .pointt import Resource
from .pointt.models import JsonValue

HOLIDAY_LIST_PATH = "/holidayMode/list"
HOLIDAY_CONFIGURATION_PATH = "/holidayMode/configuration"
HOLIDAY_ACTIVE_MODES_PATH = "/holidayMode/activeModes"
HOLIDAY_ACTIVATED_PATH = "/holidayMode/activated"
HOLIDAY_ENABLED_PATH = "/holidayMode/enabled"
HOLIDAY_CREATE_PATH = "/holidayMode"
HOLIDAY_TIMEZONE_PATH = "/gateway/tzInfo/timeZone"
HOLIDAY_RESOURCE_PATHS = (
    HOLIDAY_LIST_PATH,
    HOLIDAY_CONFIGURATION_PATH,
    HOLIDAY_ACTIVE_MODES_PATH,
    HOLIDAY_ACTIVATED_PATH,
    HOLIDAY_ENABLED_PATH,
)
HOLIDAY_PERIOD_PATHS = (HOLIDAY_LIST_PATH, HOLIDAY_CONFIGURATION_PATH)

_MAX_CANDIDATES = 64
_MAX_DEPTH = 6
# The years a holiday may lie in: a stored day (or time) outside them is not
# read, and a holiday outside them is not written.
HOLIDAY_FIRST_YEAR = 2000
HOLIDAY_LAST_YEAR = 2100
_MAX_HOLIDAY_ID = 2_147_483_647
_MAX_NAME_LENGTH = 80
_CIRCUIT_PATTERN = re.compile(r"(?:hc|dhw|vent)\d+", re.IGNORECASE)

# Synonyms in a fixed priority, so a row with several of them is always read
# the same way (D28): full date-times first, then dates, then the bare words;
# a separate time of day comes last.
_START_KEYS = (
    "startdatetime",
    "begindatetime",
    "fromdatetime",
    "starttimestamp",
    "startdate",
    "begindate",
    "fromdate",
    "start",
    "begin",
    "from",
    "validfrom",
    "starttime",
)
_END_KEYS = (
    "enddatetime",
    "todatetime",
    "endtimestamp",
    "enddate",
    "todate",
    "end",
    "to",
    "until",
    "validto",
    "endtime",
)
_ID_KEYS = ("id", "holidayid", "holidaymodeid", "identifier", "uuid")
_NAME_KEYS = ("name", "title", "label")
# A named zone (with its daylight saving time) before a fixed offset.
_TIME_ZONE_KEYS = (
    "timezone",
    "timezoneid",
    "tz",
    "timezoneoffset",
    "utcoffset",
    "offset",
)
_FALSE_TOKENS = frozenset(
    {
        "0",
        "disabled",
        "false",
        "inactive",
        "none",
        "notactive",
        "off",
        "stopped",
    }
)
_TRUE_TOKENS = frozenset({"1", "active", "enabled", "on", "running", "true"})
_UNKNOWN_TOKENS = frozenset({"notavailable", "notsupported", "unknown"})
# P08.5: an entry of /holidayMode/activeModes naming an active holiday.
_HOLIDAY_ID_ENTRY = re.compile(r"hm[1-9][0-9]{0,2}", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class HolidayNameCodec:
    """Cloud-advertised holiday-name encoding."""

    coding_type: str
    charset: str | None
    maximum_length: int


@dataclass(frozen=True, slots=True)
class HolidayWriteValues:
    """Known PointT fields required to safely preserve a holiday period."""

    start_date: str
    end_date: str
    heating_mode: str | None
    dhw_mode: str | None
    ventilation_mode: str | None
    assigned_to: tuple[str, ...]
    name: str | None
    thermal_disinfection: str | None
    # S-36: ``None`` for a holiday read without one; it is then left out.
    fix_temperature: float | None
    source_path: str = HOLIDAY_CREATE_PATH

    def as_payload(self) -> dict[str, JsonValue]:
        """Return the exact payload shape the cloud expects.

        S-36: a fixed temperature the holiday was read without, and an empty
        heating or hot water mode, are left out, never sent as a placeholder
        or null."""
        payload: dict[str, JsonValue] = {
            "startDate": self.start_date,
            "endDate": self.end_date,
        }
        if self.heating_mode is not None:
            payload["heatingMode"] = self.heating_mode
        if self.dhw_mode is not None:
            payload["dhwMode"] = self.dhw_mode
        payload |= {
            "ventilationMode": self.ventilation_mode,
            "assignedTo": list(self.assigned_to),
            "name": self.name,
            # The misspelling is part of the PointT wire contract.
            "thermalDesinfection": self.thermal_disinfection,
        }
        if self.fix_temperature is not None:
            payload["fixTemperature"] = self.fix_temperature
        return payload


@dataclass(frozen=True, slots=True)
class HolidayWriteConfiguration:
    """Validated capabilities needed for calendar writes."""

    date_time_mode: str
    assigned_to: tuple[str, ...]
    heating_mode: str | None
    dhw_mode: str | None
    ventilation_mode: str | None
    thermal_disinfection: str | None
    fix_temperature: float
    name_codec: HolidayNameCodec | None
    heating_modes: tuple[str, ...]
    dhw_modes: tuple[str, ...]
    ventilation_modes: tuple[str, ...]
    thermal_disinfection_modes: tuple[str, ...]
    fix_temperature_min: float | None
    fix_temperature_max: float | None
    source_path: str = HOLIDAY_CREATE_PATH
    can_delete: bool = True
    fix_temperature_step: float | None = None
    # P08.9: only the dates are changed (HMI800 HP Light); every other field
    # stays as the slot has it, readable or not.
    dates_only: bool = False


@dataclass(frozen=True, slots=True)
class HolidayPeriod:
    """One validated PointT holiday period."""

    start: datetime
    end: datetime
    identifier: str | None = None
    name: str | None = None
    all_day: bool = False
    write_values: HolidayWriteValues | None = None
    source_path: str = HOLIDAY_CREATE_PATH


@dataclass(frozen=True, slots=True)
class HolidayState:
    """Normalized holiday state without retaining arbitrary vendor fields."""

    periods: tuple[HolidayPeriod, ...]
    active: bool | None
    supported_paths: tuple[str, ...]
    invalid_period_count: int
    timezone_source: str

    @property
    def has_supported_source(self) -> bool:
        """Return whether at least one holiday resource was discovered."""
        return bool(self.supported_paths)


def parse_holiday_state(
    resources: Mapping[str, Resource],
    *,
    fallback_timezone: tzinfo | None = UTC,
    timezones: Mapping[str, tzinfo | None] | None = None,
    now: datetime | None = None,
    gateway_now: datetime | None = None,
) -> HolidayState:
    """Parse all supported PointT holiday shapes without trusting their schema.

    ``gateway_now`` (X95): the time on the gateway, for the holidays of the
    circuits on a CAN bus; without it ``now`` applies.
    """
    timezone, timezone_source = _select_timezone(
        resources, fallback_timezone, timezones
    )
    name_codec = _holiday_name_codec(resources)
    invalid = 0
    periods: list[HolidayPeriod] = []
    seen: set[tuple[datetime, datetime, str | None]] = set()
    for candidate in _holiday_candidates(resources):
        parsed = _parse_period(candidate, timezone, name_codec, timezones)
        if parsed is None:
            invalid += 1
            continue
        identity = (parsed.start, parsed.end, parsed.identifier)
        if identity in seen:
            continue
        seen.add(identity)
        periods.append(parsed)
    for source_path in icom_slots(resources):
        resource = resources.get(f"{source_path}/startStop")
        if dates := icom_dates(resource):
            start, end = dates
            periods.append(
                HolidayPeriod(
                    start=datetime.combine(start, time.min, timezone),
                    end=datetime.combine(end + timedelta(days=1), time.min, timezone),
                    identifier=source_path.rsplit("hm", 1)[-1],
                    all_day=True,
                    write_values=icom_write_values(resources, source_path),
                    source_path=source_path,
                )
            )
        elif resource is not None and not icom_empty(resource):
            invalid += 1
    periods.sort(
        key=lambda item: (item.start, item.end, item.source_path, item.identifier or "")
    )

    active = next(
        (
            active_value
            for path in (
                HOLIDAY_ACTIVE_MODES_PATH,
                HOLIDAY_ACTIVATED_PATH,
                HOLIDAY_ENABLED_PATH,
            )
            if (resource := resources.get(path)) is not None
            if (
                active_value := _active_modes_value(
                    resource, holiday_ids=path == HOLIDAY_ACTIVE_MODES_PATH
                )
            )
            is not None
        ),
        None,
    )
    current = now or datetime.now(UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=timezone)
    modern_periods = [
        item for item in periods if item.source_path == HOLIDAY_CREATE_PATH
    ]
    if active is None and modern_periods:
        active = any(period.start <= current < period.end for period in modern_periods)
    elif active is None and HOLIDAY_LIST_PATH in resources and invalid == 0:
        active = False
    icom_active = legacy_active(
        {
            path: resource
            for path, resource in resources.items()
            if path != "/system/holidayMode"
        }
    )
    icom_periods = [item for item in periods if item.source_path != HOLIDAY_CREATE_PATH]
    if icom_active is None and icom_periods:
        icom_active = any(
            period.start <= current < period.end for period in icom_periods
        )
    slots = icom_slots(resources)
    if (
        icom_active is None
        and slots
        and all(icom_empty(resources.get(f"{slot}/startStop")) for slot in slots)
    ):
        icom_active = False
    wddw_active = legacy_active(
        {
            path: resource
            for path, resource in resources.items()
            if path == "/system/holidayMode"
        }
    )
    # X74: the holiday of a heating circuit on a CAN bus (on, within its
    # period) applies to the gateway too, also without any holiday slot.
    can_states = [
        can[0]
        for path in resources
        if CAN_PERIOD_PATTERN.fullmatch(path)
        and (
            can := can_circuit_holiday(
                resources, path.split("/")[2], timezone, gateway_now or current
            )
        )
        is not None
    ]
    states = [
        value
        for value in (active, icom_active, wddw_active, *can_states)
        if value is not None
    ]
    active = any(states) if states else None

    return HolidayState(
        periods=tuple(periods),
        active=active,
        supported_paths=tuple(
            path for path in resources if is_holiday_resource_path(path)
        ),
        invalid_period_count=invalid,
        timezone_source=timezone_source,
    )


@dataclass(frozen=True, slots=True)
class ConfirmedHolidayList:
    """A complete holiday list: its readable periods and every row's ID."""

    periods: tuple[HolidayPeriod, ...]
    # P08.4: also the IDs of rows that cannot be read; such a row is kept as
    # it is and cannot be changed here.
    identifiers: frozenset[int]


def parse_confirmed_holiday_rows(
    resource: Resource,
    resources: Mapping[str, Resource],
    *,
    fallback_timezone: tzinfo,
    timezones: Mapping[str, tzinfo | None] | None = None,
) -> ConfirmedHolidayList | None:
    """Require a complete explicit list before confirming a calendar mutation.

    Every row needs its own numeric ID; a row without one, a repeated ID or
    more than 64 rows make the list unusable. A row with an ID whose dates
    cannot be read stays out of the periods but keeps its ID (P08.4).
    """
    rows = _identified_rows(resource)
    if rows is None:
        return None
    timezone, _source = _select_timezone(resources, fallback_timezone, timezones)
    codec = _holiday_name_codec(resources)
    periods: list[HolidayPeriod] = []
    for identifier, row in rows:
        period = _parse_period(row, timezone, codec, timezones)
        if period is not None and holiday_period_id(period) == identifier:
            periods.append(period)
    return ConfirmedHolidayList(
        tuple(periods), frozenset(identifier for identifier, _row in rows)
    )


def _identified_rows(
    resource: Resource,
) -> list[tuple[int, Mapping[str, JsonValue]]] | None:
    """The rows of a complete list with their own numeric IDs, or None."""
    if resource.path != HOLIDAY_LIST_PATH:
        return None
    if resource.has_value and isinstance(resource.value, list):
        rows = resource.value
    elif resource.has_values or resource.values:
        rows = list(resource.values)
    else:
        return None
    if len(rows) > _MAX_CANDIDATES:
        return None
    result: list[tuple[int, Mapping[str, JsonValue]]] = []
    seen: set[int] = set()
    for row in rows:
        if not isinstance(row, dict):
            return None
        identifier = _row_id(row)
        if identifier is None or identifier in seen:
            return None
        seen.add(identifier)
        result.append((identifier, row))
    return result


def parse_confirmed_holiday_list(
    resource: Resource,
    resources: Mapping[str, Resource],
    *,
    fallback_timezone: tzinfo,
    timezones: Mapping[str, tzinfo | None] | None = None,
) -> tuple[HolidayPeriod, ...] | None:
    """The readable periods of a complete list (``parse_confirmed_holiday_rows``)."""
    rows = parse_confirmed_holiday_rows(
        resource, resources, fallback_timezone=fallback_timezone, timezones=timezones
    )
    return rows.periods if rows is not None else None


def _row_id(row: Mapping[str, JsonValue]) -> int | None:
    """The bounded numeric ID of one list row, read like a period's ID."""
    normalized = {_normalize_key(key): value for key, value in row.items()}
    identifier = _identifier_text(_find_value(normalized, _ID_KEYS))
    if identifier is None or not identifier.isdecimal():
        return None
    value = int(identifier)
    return value if 0 <= value <= _MAX_HOLIDAY_ID else None


def parse_holiday_write_configuration(
    resources: Mapping[str, Resource],
    *,
    source_path: str | None = None,
    today: date | None = None,
    delete_missing: bool = False,
) -> HolidayWriteConfiguration | None:
    """Return a strict write configuration for the dedicated holiday endpoint.

    ``today`` is the gateway's date (``gateway_today``): on an iCom gateway a
    new holiday takes the first slot that is unused or whose holiday has
    ended before it (P08.1). ``delete_missing``: the iCom slot
    ``source_path`` has no delete resource (``icom_write_configuration``).
    """
    if source_path is not None and source_path != HOLIDAY_CREATE_PATH:
        return icom_write_configuration(
            resources, source_path, delete_missing=delete_missing
        )
    if source_path is None and HOLIDAY_LIST_PATH not in resources:
        return next(
            (
                _new_icom_holiday(configuration)
                for slot in icom_slots(resources)
                if icom_free(resources.get(f"{slot}/startStop"), today)
                if (configuration := icom_write_configuration(resources, slot))
                is not None
            ),
            None,
        )
    list_resource = resources.get(HOLIDAY_LIST_PATH)
    # PointT exposes the collection through the read-only ``/holidayMode/list``
    # resource, while entries are created and mutated through the separate
    # ``/holidayMode[/<id>]`` endpoint.  The list therefore does not need to
    # advertise scalar writes; a current list and a complete configuration are
    # the capability contract for calendar mutations.
    if list_resource is None:
        return None
    values = _holiday_configuration_values(resources)
    if values is None:
        return None

    date_modes = _allowed_string_values(values.get("date"))
    if len(date_modes) == 1 and date_modes[0] in ("date", "dateTime"):
        date_time_mode = date_modes[0]
    else:
        # P08.7: without exactly one known mode the first holiday shows the
        # format (expected, untested); without one, date and time on the
        # 15-minute grid, which every period written here keeps to.
        date_time_mode = _date_mode_of_first_holiday(list_resource)

    assigned_to = tuple(
        value
        for value in _allowed_string_values(values.get("assignedto"))
        if _CIRCUIT_PATTERN.fullmatch(value)
    )
    if not assigned_to:
        return None

    # Each mode list keeps only its readable options (``_allowed_string_values``);
    # an unreadable one leaves the others, and a list that cannot be read
    # offers none, so only the defaults below are written for it.
    heating_mode_values = _allowed_string_values(values.get("heatingmode"))
    dhw_mode_values = _allowed_string_values(values.get("dhwmode"))
    ventilation_mode_values = _allowed_string_values(values.get("ventilationmode"))
    thermal_mode_values = _allowed_string_values(
        values.get("thermaldesinfection") or values.get("thermaldisinfection")
    )
    heating_modes = frozenset(heating_mode_values)
    ventilation_modes = frozenset(ventilation_mode_values)
    thermal_modes = frozenset(thermal_mode_values)
    # These are conservative defaults for a new period. PointT expects OFF
    # even when a circuit family is not installed and therefore has no list.
    heating_mode = "FIX_TEMPERATURE" if "FIX_TEMPERATURE" in heating_modes else "OFF"
    dhw_mode = "OFF"
    ventilation_mode = "OFF" if "OFF" in ventilation_modes else None
    thermal_disinfection = "ON" if "ON" in thermal_modes else None

    fix_temperature = 17.0
    fix_temperature_min: float | None = None
    fix_temperature_max: float | None = None
    fix_config = values.get("fixtemperature")
    if isinstance(fix_config, Mapping):
        normalized_fix = {
            _normalize_key(key): value for key, value in fix_config.items()
        }
        fix_temperature_min = _finite_number(normalized_fix.get("minvalue"))
        fix_temperature_max = _finite_number(normalized_fix.get("maxvalue"))
        if any(
            key in normalized_fix and _finite_number(normalized_fix[key]) is None
            for key in ("minvalue", "maxvalue")
        ):
            return None
        if (
            fix_temperature_min is not None
            and fix_temperature_max is not None
            and fix_temperature_min > fix_temperature_max
        ):
            return None
        # X95: a new holiday starts with the temperature the configuration
        # reports (a K40: 18 °C), when it lies within the reported limits.
        reported = _finite_number(normalized_fix.get("value"))
        if (
            reported is not None
            and fix_temperature_min is not None
            and fix_temperature_max is not None
            and fix_temperature_min <= reported <= fix_temperature_max
        ):
            fix_temperature = reported

    return HolidayWriteConfiguration(
        date_time_mode=date_time_mode,
        assigned_to=assigned_to,
        heating_mode=heating_mode,
        dhw_mode=dhw_mode,
        ventilation_mode=ventilation_mode,
        thermal_disinfection=thermal_disinfection,
        fix_temperature=fix_temperature,
        name_codec=_name_codec_from_values(values),
        heating_modes=heating_mode_values,
        dhw_modes=dhw_mode_values,
        ventilation_modes=ventilation_mode_values,
        thermal_disinfection_modes=thermal_mode_values,
        fix_temperature_min=fix_temperature_min,
        fix_temperature_max=fix_temperature_max,
    )


def _new_icom_holiday(
    configuration: HolidayWriteConfiguration,
) -> HolidayWriteConfiguration:
    """P08.2: a new iCom holiday heats as on a Saturday and keeps the hot
    water off, where the slot offers these modes; otherwise the slot's own
    modes stay. Both remain changeable (expected, untested). Not with an
    HMI800 HP Light, where only the dates are written (P08.9)."""
    if configuration.dates_only:
        return configuration
    return replace(
        configuration,
        heating_mode=(
            "AUTO_SAT"
            if "AUTO_SAT" in configuration.heating_modes
            else configuration.heating_mode
        ),
        dhw_mode="OFF" if "OFF" in configuration.dhw_modes else configuration.dhw_mode,
    )


# P08.6: the circuits a holiday can apply to, and their own holiday state.
_HOLIDAY_CIRCUIT = re.compile(r"(?:hc|dhw)[1-9][0-9]{0,2}")
_CIRCUIT_ACTIVATED = re.compile(
    r"/(?:heatingCircuits|dhwCircuits)/((?:hc|dhw)[1-9][0-9]{0,2})/holidayMode/activated"
)


@dataclass(frozen=True, slots=True)
class CircuitHoliday:
    """Whether a holiday applies to one circuit now, and which one."""

    active: bool | None
    period: HolidayPeriod | None = None


def circuit_root(circuit: str) -> str:
    """The path of a heating (``hcN``) or hot water (``dhwN``) circuit."""
    kind = "dhwCircuits" if circuit.startswith("dhw") else "heatingCircuits"
    return f"/{kind}/{circuit}"


def holiday_circuits(resources: Mapping[str, Resource]) -> tuple[str, ...]:
    """P08.6: the heating and hot water circuits a holiday can apply to.

    iCom: circuits with their own holiday state and those a slot offers;
    K30/K40: those the holiday configuration offers. With an HMI800 HP Light
    holidays apply to heating circuits only (expected, untested).
    """
    circuits: set[str] = set()
    for path in resources:
        if match := _CIRCUIT_ACTIVATED.fullmatch(path):
            circuits.add(match.group(1))
    for slot in icom_slots(resources):
        circuits.update(
            icom_assignments(resources.get(f"{slot}/assignedTo"), allowed=True) or ()
        )
    if (values := _holiday_configuration_values(resources)) is not None:
        circuits.update(_allowed_string_values(values.get("assignedto")))
    if icom_components(resources.get(SYSTEM_INFO_PATH)).hmi800_hp_light:
        circuits = {circuit for circuit in circuits if circuit.startswith("hc")}
    return tuple(
        sorted(
            (circuit for circuit in circuits if _HOLIDAY_CIRCUIT.fullmatch(circuit)),
            key=lambda circuit: (
                circuit.startswith("dhw"),
                int(circuit.lstrip("chdw")),
            ),
        )
    )


def circuit_holiday_state(
    resources: Mapping[str, Resource],
    circuit: str,
    *,
    fallback_timezone: tzinfo | None = UTC,
    timezones: Mapping[str, tzinfo | None] | None = None,
    now: datetime | None = None,
    gateway_now: datetime | None = None,
) -> CircuitHoliday:
    """P08.6: whether a holiday applies to ``circuit`` now.

    In this order: the circuit's own holiday state (``…/holidayMode/activated``:
    ``hmN`` on, empty or off off, anything else unknown); the active holidays
    of ``activeModes`` (``hmN`` is holiday N) assigned to the circuit; a
    holiday running now and assigned to the circuit. With an HMI800 HP Light
    only the last applies, to every heating circuit (expected, untested).
    A circuit on a CAN bus compares its period with ``gateway_now``, the time
    on the gateway (X95), without it with ``now``.
    """
    state = parse_holiday_state(
        resources, fallback_timezone=fallback_timezone, timezones=timezones, now=now
    )
    hmi800 = icom_components(resources.get(SYSTEM_INFO_PATH)).hmi800_hp_light

    def applies(period: HolidayPeriod) -> bool | None:
        if hmi800 and period.source_path != HOLIDAY_CREATE_PATH:
            return True
        if period.write_values is None:
            return None
        return circuit in period.write_values.assigned_to

    if not hmi800:
        activated = resources.get(f"{circuit_root(circuit)}/holidayMode/activated")
        if (
            activated is not None
            and activated.has_value
            and not activated.has_values
            and isinstance(activated.value, str)
        ):
            token = activated.value.strip()
            if _HOLIDAY_ID_ENTRY.fullmatch(token):
                slot = f"/system/holidayModes/{token.casefold()}"
                return CircuitHoliday(
                    True,
                    next(
                        (item for item in state.periods if item.source_path == slot),
                        None,
                    ),
                )
            can = can_circuit_holiday(
                resources,
                circuit,
                _select_timezone(resources, fallback_timezone, timezones)[0],
                gateway_now or now or datetime.now(UTC),
            )
            if can is not None:
                # P17b (P17.2 k): the holiday of a heating circuit on a CAN
                # bus (expected, untested).
                active, start, end = can
                return CircuitHoliday(
                    active,
                    HolidayPeriod(start=start, end=end, all_day=True)
                    if active and start is not None and end is not None
                    else None,
                )
            return CircuitHoliday(False if token.casefold() in ("", "off") else None)
        if (modes := resources.get(HOLIDAY_ACTIVE_MODES_PATH)) is not None and (
            ids := _active_holiday_ids(modes)
        ) is not None:
            listed = {
                period.identifier: period
                for period in state.periods
                if period.source_path == HOLIDAY_CREATE_PATH
            }
            found = [listed.get(str(identifier)) for identifier in sorted(ids)]
            if match := next(
                (item for item in found if item is not None and applies(item)), None
            ):
                return CircuitHoliday(True, match)
            # None named, or each named one readable and for other circuits.
            if all(item is not None and applies(item) is False for item in found):
                return CircuitHoliday(False)
    current = now or datetime.now(UTC)
    running = [item for item in state.periods if item.start <= current < item.end]
    if match := next((item for item in running if applies(item)), None):
        return CircuitHoliday(True, match)
    complete = state.invalid_period_count == 0 and (
        HOLIDAY_LIST_PATH in resources or bool(icom_slots(resources))
    )
    if complete and all(applies(item) is False for item in running):
        return CircuitHoliday(False)
    return CircuitHoliday(None)


def _active_holiday_ids(resource: Resource) -> frozenset[int] | None:
    """The holidays ``activeModes`` names (``hmN``); empty when it names none
    explicitly, None when that is unknown."""
    entries: list[str] = []

    def collect(value: JsonValue, depth: int = 0) -> None:
        if depth > _MAX_DEPTH or len(entries) > _MAX_CANDIDATES:
            return
        if isinstance(value, str):
            entries.append(value.strip())
        elif isinstance(value, list):
            for item in value:
                collect(item, depth + 1)
        elif isinstance(value, dict):
            for key, item in value.items():
                if _normalize_key(key) in ("activemodes", "items", "modes", "values"):
                    collect(item, depth + 1)

    for payload in _resource_payloads(resource):
        collect(payload)
    ids = frozenset(
        int(entry[2:]) for entry in entries if _HOLIDAY_ID_ENTRY.fullmatch(entry)
    )
    if ids:
        return ids
    if _active_modes_value(resource, holiday_ids=True) is False:
        return frozenset()
    return None


@dataclass(frozen=True, slots=True)
class HolidayCapacity:
    """How many holidays the gateway stores, and how many it holds now."""

    limit: int
    used: int

    @property
    def full(self) -> bool:
        """Whether a new holiday has no place left."""
        return self.used >= self.limit


def holiday_capacity(
    resources: Mapping[str, Resource], *, today: date | None = None
) -> HolidayCapacity | None:
    """The number of holidays the gateway can store, or None when unknown.

    K30/K40 (P08.8): the holidays ``activeModes`` can name (``hmN``), and
    every row of the list, also one that cannot be read. iCom (P08.1): every
    reported slot; a slot is taken unless it is unused or its holiday ended
    before ``today``, the gateway's date. A slot with an unreadable date
    counts as taken.
    """
    if (list_resource := resources.get(HOLIDAY_LIST_PATH)) is not None:
        limit = holiday_limit(resources)
        rows = _identified_rows(list_resource)
        if limit is None or rows is None:
            return None
        return HolidayCapacity(limit=limit, used=len(rows))
    slots = icom_slots(resources)
    if not slots:
        return None
    used = sum(
        not icom_free(resources.get(f"{slot}/startStop"), today) for slot in slots
    )
    return HolidayCapacity(limit=len(slots), used=used)


def holiday_limit(resources: Mapping[str, Resource]) -> int | None:
    """P08.8: how many holidays a K30/K40 stores: the holidays (``hmN``) its
    ``activeModes`` can name, besides the empty entry. None when that is
    not clearly reported."""
    resource = resources.get(HOLIDAY_ACTIVE_MODES_PATH)
    if resource is None:
        return None
    named = [
        value
        for value in resource.metadata.allowed_values
        if not (isinstance(value, str) and not value.strip())
    ]
    if (
        not named
        or len(named) > _MAX_CANDIDATES
        or not all(
            isinstance(value, str) and _HOLIDAY_ID_ENTRY.fullmatch(value.strip())
            for value in named
        )
    ):
        return None
    return len(named)


def gateway_today(
    now: datetime, deviation_seconds: int | None, timezone: tzinfo
) -> date:
    """P08.1: today's date on the gateway, in the holiday time zone.

    ``deviation_seconds`` is the gateway clock minus the clock of Home
    Assistant; without one the date of Home Assistant applies.
    """
    shifted = now + timedelta(seconds=deviation_seconds or 0)
    return shifted.astimezone(timezone).date()


@lru_cache(maxsize=4096)
def is_holiday_resource_path(path: str) -> bool:
    """Include all three contracts without treating timezone metadata as state."""
    return path in HOLIDAY_RESOURCE_PATHS or is_legacy_holiday_path(path)


@lru_cache(maxsize=4096)
def is_holiday_period_path(path: str) -> bool:
    """WDDW2 has no dates and therefore cannot create a calendar."""
    return path in HOLIDAY_PERIOD_PATHS or (
        path.endswith("/startStop") and is_icom_slot(path.rsplit("/", 1)[0])
    )


def icom_write_values(
    resources: Mapping[str, Resource], source_path: str
) -> HolidayWriteValues | None:
    """Preserve one slot's exact values separately from the modern payload."""
    if not is_icom_slot(source_path):
        return None
    resource = resources.get(f"{source_path}/startStop")
    if icom_dates(resource) is None and not icom_empty(resource):
        return None
    assert resource is not None and isinstance(resource.value, str)
    if icom_components(resources.get(SYSTEM_INFO_PATH)).hmi800_hp_light:
        # P08.9: only the dates change there; the other fields are kept as
        # read, an unreadable one stays empty (expected, untested).
        start, end = resource.value.split("/")
        return HolidayWriteValues(
            start_date=start,
            end_date=end,
            heating_mode=icom_mode(resources.get(f"{source_path}/hcMode")),
            dhw_mode=icom_mode(resources.get(f"{source_path}/dhwMode")),
            ventilation_mode=None,
            assigned_to=icom_assignments(resources.get(f"{source_path}/assignedTo"))
            or (),
            name=None,
            thermal_disinfection=None,
            fix_temperature=icom_temperature(
                resources.get(f"{source_path}/fixTemperature")
            )
            or 0.0,
            source_path=source_path,
        )
    assignments = icom_assignments(resources.get(f"{source_path}/assignedTo"))
    if assignments is None:
        return None
    modes: dict[str, str | None] = {}
    for field, prefix in (("hcMode", "hc"), ("dhwMode", "dhw")):
        mode_resource = resources.get(f"{source_path}/{field}")
        modes[field] = icom_mode(mode_resource)
        if modes[field] is None and (
            mode_resource is not None
            or any(item.startswith(prefix) for item in assignments)
        ):
            return None
    temperature_resource = resources.get(f"{source_path}/fixTemperature")
    temperature = icom_temperature(temperature_resource)
    if temperature_resource is not None and temperature is None:
        return None
    start, end = resource.value.split("/")
    return HolidayWriteValues(
        start_date=start,
        end_date=end,
        heating_mode=modes["hcMode"],
        dhw_mode=modes["dhwMode"],
        ventilation_mode=None,
        assigned_to=assignments,
        name=None,
        thermal_disinfection=None,
        fix_temperature=temperature or 0.0,
        source_path=source_path,
    )


def icom_write_configuration(
    resources: Mapping[str, Resource],
    source_path: str,
    *,
    delete_missing: bool = False,
) -> HolidayWriteConfiguration | None:
    """Derive each slot's capabilities from its own current metadata.

    ``delete_missing``: the gateway has no delete resource for this slot
    (HTTP 403 or 404 when it was discovered, see the coordinator's
    ``icom_delete_missing``). Such a slot can still be deleted
    (``legacy_holiday_writes``).
    """
    current = icom_write_values(resources, source_path)
    if current is None:
        return None
    start = resources[f"{source_path}/startStop"]
    components = icom_components(resources.get(SYSTEM_INFO_PATH))
    if components.hmi800_hp_light:
        # P08.9 (U-19 q2, expected, untested): only the dates are changed,
        # so only a writable date is needed; circuits may even be empty.
        if not start.metadata.writable:
            return None
        return HolidayWriteConfiguration(
            date_time_mode="date",
            assigned_to=current.assigned_to,
            heating_mode=current.heating_mode,
            dhw_mode=current.dhw_mode,
            ventilation_mode=None,
            thermal_disinfection=None,
            # iCom values always hold a number (0.0 without a reading).
            fix_temperature=current.fix_temperature or 0.0,
            name_codec=None,
            heating_modes=(),
            dhw_modes=(),
            ventilation_modes=(),
            thermal_disinfection_modes=(),
            fix_temperature_min=None,
            fix_temperature_max=None,
            source_path=source_path,
            # Only the dates change on this controller; deleting stays bound
            # to a delete resource there.
            can_delete=_can_delete(resources.get(f"{source_path}/delete")),
            dates_only=True,
        )
    assigned = resources.get(f"{source_path}/assignedTo")
    allowed = icom_assignments(assigned, allowed=True)
    if (
        not start.metadata.writable
        or assigned is None
        or not assigned.metadata.writable
        or not allowed
        or not set(current.assigned_to).issubset(allowed)
    ):
        return None
    hc = resources.get(f"{source_path}/hcMode")
    dhw = resources.get(f"{source_path}/dhwMode")
    heating_modes, dhw_modes = icom_modes(hc), icom_modes(dhw)
    if not dhw_modes or current.dhw_mode not in dhw_modes:
        # S-15: a slot without hot water options of its own takes those of
        # the first slot, like the app, where they hold its current mode;
        # only a value of that list is written.
        shared = icom_modes(resources.get(ICOM_SHARED_DHW_MODES_PATH))
        if current.dhw_mode in shared:
            dhw_modes = shared
    for prefix, mode, options in (
        ("hc", current.heating_mode, heating_modes),
        ("dhw", current.dhw_mode, dhw_modes),
    ):
        if any(item.startswith(prefix) for item in allowed) and (
            not options or mode not in options
        ):
            return None
    # I2 (expected, untested on a real device): the rules for the
    # components of ``/system/info``. They only remove choices.
    if hidden := components.hidden_circuits:
        # Token 16: these circuits are not offered; one already assigned stays.
        allowed = tuple(
            item
            for item in allowed
            if item not in hidden or item in current.assigned_to
        )
    if not allowed:
        return None
    fixed = resources.get(f"{source_path}/fixTemperature")
    heating_mode = current.heating_mode
    if fixed is None:
        # PR #149: without a fixed temperature only the modes that need one
        # are left out; the slot keeps its other modes.
        heating_modes = tuple(
            mode
            for mode in heating_modes
            if mode not in ("FIX_TEMP", "FIX_TEMPERATURE")
        )
        if heating_mode in ("FIX_TEMP", "FIX_TEMPERATURE"):
            if not heating_modes or not icom_empty(start):
                # A stored fixed-temperature holiday is never changed
                # without being asked.
                return None
            # A free slot starts with an offered mode: ECO, else the first
            # one (a new holiday prefers AUTO_SAT, P08.2).
            heating_mode = "ECO" if "ECO" in heating_modes else heating_modes[0]
    minimum = maximum = step = None
    if fixed is not None and fixed.metadata.writable:
        minimum, maximum = fixed.metadata.minimum, fixed.metadata.maximum
        if (
            minimum is None
            or maximum is None
            or not math.isfinite(minimum)
            or not math.isfinite(maximum)
            or minimum > maximum
            or not fixed.metadata.step_size_valid
        ):
            return None
        step = fixed.metadata.step_size
        if step is not None and (not math.isfinite(step) or step <= 0):
            return None
    delete = resources.get(f"{source_path}/delete")
    return HolidayWriteConfiguration(
        date_time_mode="date",
        assigned_to=allowed,
        heating_mode=heating_mode,
        dhw_mode=current.dhw_mode,
        ventilation_mode=None,
        thermal_disinfection=None,
        fix_temperature=current.fix_temperature or 0.0,
        name_codec=None,
        heating_modes=heating_modes,
        dhw_modes=dhw_modes,
        ventilation_modes=(),
        thermal_disinfection_modes=(),
        fix_temperature_min=minimum,
        fix_temperature_max=maximum,
        source_path=source_path,
        can_delete=_can_delete(delete, missing=delete_missing),
        fix_temperature_step=step,
    )


def _can_delete(delete: Resource | None, *, missing: bool = False) -> bool:
    """Whether a slot's documented delete command can be sent.

    ``missing``: the gateway has no delete resource for the slot; it is
    deleted all the same (``legacy_holiday_writes``), but only while no
    delete resource is read.
    """
    if missing and delete is None:
        return True
    return bool(
        delete is not None
        and delete.metadata.writable
        and delete.metadata.resource_type == "stringValue"
        and delete.metadata.unit in (None, "")
        and not delete.has_values
        and (
            not delete.metadata.allowed_values
            or "TRUE" in delete.metadata.allowed_values
        )
    )


_DATE_ONLY_START = re.compile(r"\d{4}-\d{1,2}-\d{1,2}")


def _date_mode_of_first_holiday(resource: Resource) -> str:
    """``date`` when the first holiday of the list starts with a date alone,
    otherwise ``dateTime``."""
    rows: list[JsonValue] = (
        list(resource.value)
        if resource.has_value and isinstance(resource.value, list)
        else list(resource.values)
    )
    first = rows[0] if rows else None
    if not isinstance(first, Mapping):
        return "dateTime"
    start = {_normalize_key(key): value for key, value in first.items()}.get(
        "startdate"
    )
    if isinstance(start, str) and _DATE_ONLY_START.fullmatch(start.strip()):
        return "date"
    return "dateTime"


def _resource_payloads(resource: Resource) -> Iterable[JsonValue]:
    if resource.has_value:
        yield resource.value
    yield from resource.values


def _holiday_candidates(
    resources: Mapping[str, Resource],
) -> list[Mapping[str, JsonValue]]:
    """Use the same bounded candidates for parsing and timezone preparation."""
    candidates: list[Mapping[str, JsonValue]] = []
    for path in HOLIDAY_PERIOD_PATHS:
        resource = resources.get(path)
        if resource is None:
            continue
        for payload in _resource_payloads(resource):
            candidates.extend(_period_candidates(payload))
            if len(candidates) >= _MAX_CANDIDATES:
                return candidates[:_MAX_CANDIDATES]
    return candidates


def _period_candidates(
    payload: JsonValue, *, depth: int = 0
) -> list[Mapping[str, JsonValue]]:
    if depth > _MAX_DEPTH:
        return []
    if isinstance(payload, list):
        result: list[Mapping[str, JsonValue]] = []
        for item in payload:
            result.extend(_period_candidates(item, depth=depth + 1))
            if len(result) >= _MAX_CANDIDATES:
                break
        return result[:_MAX_CANDIDATES]
    if not isinstance(payload, dict):
        return []

    normalized = {_normalize_key(key): value for key, value in payload.items()}
    if (
        _find_value(normalized, _START_KEYS) is not None
        or _find_value(normalized, _END_KEYS) is not None
    ):
        return [payload]

    result = []
    for value in payload.values():
        if isinstance(value, list | dict):
            result.extend(_period_candidates(value, depth=depth + 1))
            if len(result) >= _MAX_CANDIDATES:
                break
    return result[:_MAX_CANDIDATES]


def _parse_period(
    candidate: Mapping[str, JsonValue],
    default_timezone: tzinfo,
    name_codec: HolidayNameCodec | None,
    timezones: Mapping[str, tzinfo | None] | None,
) -> HolidayPeriod | None:
    normalized = {_normalize_key(key): value for key, value in candidate.items()}
    start_raw = _find_value(normalized, _START_KEYS)
    end_raw = _find_value(normalized, _END_KEYS)
    if start_raw is None or end_raw is None:
        return None

    zone_name = _timezone_name_from_mapping(normalized)
    period_timezone = (
        _resolved_timezone(zone_name, timezones) if zone_name is not None else None
    ) or default_timezone
    start_result = _parse_datetime(start_raw, period_timezone)
    end_result = _parse_datetime(end_raw, period_timezone)
    if start_result is None or end_result is None:
        return None
    start, start_is_date = start_result
    end, end_is_date = end_result
    # The stored values decide: a last day of 2100 is read, its exclusive
    # end in 2101 too; an open end such as 9999-12-31 is not.
    if not (HOLIDAY_FIRST_YEAR <= start.year <= HOLIDAY_LAST_YEAR) or not (
        HOLIDAY_FIRST_YEAR <= end.year <= HOLIDAY_LAST_YEAR
    ):
        return None
    if start_is_date and end_is_date:
        # PointT end dates are inclusive; HA calendar end dates are exclusive.
        end += timedelta(days=1)
    if end <= start:
        return None

    identifier = _identifier_text(_find_value(normalized, _ID_KEYS))
    raw_name = _safe_text(_find_value(normalized, _NAME_KEYS), 512)
    period_name_codec = _name_codec(normalized.get("nameconfig")) or name_codec
    # C39: an exclusive end at midnight (T00:00:00), as written for an all-day
    # calendar event, is as much a whole day as the legacy T24:00:00 form.
    full_day_timespan = (
        isinstance(start_raw, str)
        and isinstance(end_raw, str)
        and start_raw.endswith("T00:00:00")
        and end_raw.endswith(("T24:00:00", "T00:00:00"))
    )
    return HolidayPeriod(
        start=start,
        end=end,
        identifier=identifier,
        name=_decode_holiday_name(raw_name, period_name_codec),
        all_day=(start_is_date and end_is_date) or full_day_timespan,
        write_values=_period_write_values(candidate, identifier, raw_name),
    )


def holiday_period_id(period: HolidayPeriod) -> int | None:
    """Return a bounded numeric PointT identifier for a writable period."""
    if period.identifier is None or not period.identifier.isdecimal():
        return None
    value = int(period.identifier)
    return value if 0 <= value <= _MAX_HOLIDAY_ID else None


def holiday_timezone(
    resources: Mapping[str, Resource],
    fallback_timezone: tzinfo,
    *,
    timezones: Mapping[str, tzinfo | None] | None = None,
) -> tzinfo:
    """Return the validated gateway or Home Assistant holiday time zone."""
    return _select_timezone(resources, fallback_timezone, timezones)[0]


def encode_holiday_name(name: str, codec: HolidayNameCodec | None) -> str | None:
    """Encode a holiday name in the format PointT expects.

    R-20: an empty name is sent as an empty text where the gateway reports a
    name format (ASCII or BASE64), like the app; without one as null.
    """
    value = " ".join(name.split())
    if not value:
        return (
            ""
            if codec is not None and codec.coding_type in ("ASCII", "BASE64")
            else None
        )
    if len(value) > _MAX_NAME_LENGTH:
        return None
    if codec is None or len(value) > codec.maximum_length:
        return None
    if codec.coding_type == "ASCII":
        # ASCII-coded names are not stored in PointT; submit null instead.
        return None
    encoding = _python_encoding(codec.charset)
    if codec.coding_type != "BASE64" or encoding is None:
        return None
    try:
        return base64.b64encode(value.encode(encoding)).decode("ascii")
    except UnicodeEncodeError:
        return None


def _period_write_values(
    candidate: Mapping[str, JsonValue],
    identifier: str | None,
    raw_name: str | None,
) -> HolidayWriteValues | None:
    normalized = {_normalize_key(key): value for key, value in candidate.items()}
    if identifier is None or not identifier.isdecimal():
        return None
    holiday_id = int(identifier)
    if not 0 <= holiday_id <= _MAX_HOLIDAY_ID:
        return None
    start = normalized.get("startdate")
    end = normalized.get("enddate")
    if not isinstance(start, str) or not isinstance(end, str):
        return None

    # S-36: an empty heating or hot water mode is read like a missing one.
    heating_mode = _optional_mode(normalized.get("heatingmode"), empty=True)
    dhw_mode = _optional_mode(normalized.get("dhwmode"), empty=True)
    ventilation_mode = _optional_mode(normalized.get("ventilationmode"))
    thermal_disinfection = _optional_mode(
        normalized.get("thermaldesinfection", normalized.get("thermaldisinfection")),
    )
    if any(
        value is _INVALID_MODE
        for value in (
            heating_mode,
            dhw_mode,
            ventilation_mode,
            thermal_disinfection,
        )
    ):
        return None

    assigned_raw = normalized.get("assignedto")
    if not isinstance(assigned_raw, list) or not assigned_raw:
        return None
    assigned_to: list[str] = []
    for item in assigned_raw:
        if not isinstance(item, str) or not _CIRCUIT_PATTERN.fullmatch(item):
            return None
        assigned_to.append(item)

    # S-36: a holiday without a fixed temperature stays changeable; the
    # temperature is then left out of a change.
    raw_temperature = normalized.get("fixtemperature", normalized.get("fixtemp"))
    fix_temperature = _finite_number(raw_temperature)
    if fix_temperature is None and raw_temperature is not None:
        return None
    return HolidayWriteValues(
        start_date=start,
        end_date=end,
        heating_mode=_mode_value(heating_mode),
        dhw_mode=_mode_value(dhw_mode),
        ventilation_mode=_mode_value(ventilation_mode),
        assigned_to=tuple(assigned_to),
        name=raw_name,
        thermal_disinfection=_mode_value(thermal_disinfection),
        fix_temperature=fix_temperature,
    )


_INVALID_MODE = object()


def _optional_mode(
    value: JsonValue | None, *, empty: bool = False
) -> str | object | None:
    """``empty``: an empty text counts as no mode (S-36)."""
    if value is None or (empty and value == ""):
        return None
    if not isinstance(value, str):
        return _INVALID_MODE
    return (
        value if value and len(value) <= 64 and value.isprintable() else _INVALID_MODE
    )


def _mode_value(value: str | object | None) -> str | None:
    return value if isinstance(value, str) else None


def _holiday_configuration_values(
    resources: Mapping[str, Resource],
) -> Mapping[str, JsonValue] | None:
    resource = resources.get(HOLIDAY_CONFIGURATION_PATH)
    if resource is None:
        return None
    for payload in _resource_payloads(resource):
        if not isinstance(payload, Mapping):
            continue
        normalized = {_normalize_key(key): value for key, value in payload.items()}
        nested = normalized.get("values")
        if isinstance(nested, Mapping):
            normalized = {_normalize_key(key): value for key, value in nested.items()}
        if any(
            key in normalized
            for key in ("date", "assignedto", "heatingmode", "dhwmode")
        ):
            return normalized
    return None


def _allowed_string_values(value: JsonValue | None) -> tuple[str, ...]:
    if not isinstance(value, Mapping):
        return ()
    normalized = {_normalize_key(key): item for key, item in value.items()}
    allowed = normalized.get("allowedvalues")
    if not isinstance(allowed, list) or len(allowed) > 64:
        return ()
    return tuple(
        item
        for item in allowed
        if isinstance(item, str) and 0 < len(item) <= 64 and item.isprintable()
    )


def _holiday_name_codec(
    resources: Mapping[str, Resource],
) -> HolidayNameCodec | None:
    values = _holiday_configuration_values(resources)
    return _name_codec_from_values(values) if values is not None else None


def _name_codec_from_values(
    values: Mapping[str, JsonValue],
) -> HolidayNameCodec | None:
    name = values.get("name")
    if not isinstance(name, Mapping):
        return None
    normalized_name = {_normalize_key(key): value for key, value in name.items()}
    config = normalized_name.get("stringconfig", name)
    return _name_codec(config)


def _name_codec(config: object) -> HolidayNameCodec | None:
    if not isinstance(config, Mapping):
        return None
    normalized = {_normalize_key(key): value for key, value in config.items()}
    coding_type = normalized.get("codingtype")
    charset = normalized.get("charset")
    maximum = _integer(normalized.get("maxlength"))
    if not isinstance(coding_type, str):
        return None
    coding_type = coding_type.strip().upper()
    if coding_type not in {"ASCII", "BASE64"}:
        return None
    normalized_charset = (
        re.sub(r"[^A-Z0-9]", "", charset.strip().upper())
        if isinstance(charset, str)
        else None
    )
    if coding_type == "BASE64" and _python_encoding(normalized_charset) is None:
        return None
    if maximum is None or not 1 <= maximum <= _MAX_NAME_LENGTH:
        maximum = 32
    return HolidayNameCodec(coding_type, normalized_charset, maximum)


def _decode_holiday_name(
    value: str | None, codec: HolidayNameCodec | None
) -> str | None:
    if value is None:
        return None
    if codec is None or codec.coding_type == "ASCII":
        return _safe_text(value, _MAX_NAME_LENGTH)
    encoding = _python_encoding(codec.charset)
    if encoding is None:
        return None
    try:
        decoded = base64.b64decode(value, validate=True).decode(encoding)
    except binascii.Error, UnicodeDecodeError, ValueError:
        return None
    return _safe_text(decoded, min(codec.maximum_length, _MAX_NAME_LENGTH))


def _python_encoding(charset: str | None) -> str | None:
    return {"UTF8": "utf-8", "UTF16": "utf-16-be", "UTF32": "utf-32-be"}.get(
        charset or ""
    )


def _parse_datetime(value: JsonValue, timezone: tzinfo) -> tuple[datetime, bool] | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        timestamp = float(value)
        if timestamp > 10_000_000_000:
            timestamp /= 1000
        try:
            return datetime.fromtimestamp(timestamp, UTC).astimezone(timezone), False
        except OverflowError, OSError, ValueError:
            return None
    if isinstance(value, dict):
        normalized = {_normalize_key(key): item for key, item in value.items()}
        try:
            year = _integer(normalized.get("year"))
            month = _integer(normalized.get("month"))
            day = _integer(normalized.get("day"))
            if year is None or month is None or day is None:
                return None
            hour = _integer(normalized.get("hour")) or 0
            minute = _integer(normalized.get("minute")) or 0
            second = _integer(normalized.get("second")) or 0
            parsed = datetime(year, month, day, hour, minute, second, tzinfo=timezone)
            date_only = not any(
                key in normalized for key in ("hour", "minute", "second")
            )
            return parsed, date_only
        except ValueError, OverflowError:
            # A part beyond any calendar (a year of 10**30) is no date.
            return None
    if not isinstance(value, str):
        return None

    candidate = _two_digit_date(value.strip())
    if not candidate:
        return None
    date_only = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", candidate))
    try:
        if date_only:
            parsed = datetime.combine(date.fromisoformat(candidate), time(), timezone)
        else:
            end_of_day = re.fullmatch(
                r"(\d{4}-\d{2}-\d{2})T24:([0-5]\d):([0-5]\d)", candidate
            )
            if end_of_day is not None:
                parsed = datetime.combine(
                    date.fromisoformat(end_of_day.group(1)),
                    time(
                        minute=int(end_of_day.group(2)),
                        second=int(end_of_day.group(3)),
                    ),
                    timezone,
                ) + timedelta(days=1)
            else:
                parsed = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone)
    except ValueError, OverflowError:
        # 24:00 of 9999-12-31 lies beyond the calendar.
        return None
    return parsed, date_only


_SHORT_DATE = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})(?=$|[T ])")


def _two_digit_date(text: str) -> str:
    """S-11: a one-digit month or day (``2026-1-5``) read as two digits, in
    every form (a date, a date and time, 24:00); never written so."""
    return _SHORT_DATE.sub(
        lambda match: f"{match[1]}-{int(match[2]):02d}-{int(match[3]):02d}",
        text,
        count=1,
    )


def _active_modes_value(
    resource: Resource, *, holiday_ids: bool = False
) -> bool | None:
    """Whether a holiday is active; ``holiday_ids`` for ``activeModes``.

    P08.5: ``activeModes`` lists the active holidays as ``hmN`` (holiday N).
    There an entry of that form is active, an empty text or list or a known
    off value is not, and anything else alone is unknown, never on.
    """
    payloads = tuple(_resource_payloads(resource))
    if not payloads:
        # A successfully returned activeModes resource without entries is an
        # explicit empty active-mode list.
        return False
    results = tuple(
        _active_payload_value(payload, holiday_ids=holiday_ids) for payload in payloads
    )
    known = tuple(result for result in results if result is not None)
    return any(known) if known else None


def _active_payload_value(
    value: JsonValue, *, holiday_ids: bool = False
) -> bool | None:
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float) and not isinstance(value, bool):
        return value != 0
    if isinstance(value, str):
        if holiday_ids and _HOLIDAY_ID_ENTRY.fullmatch(value.strip()):
            return True
        token = re.sub(r"[\s_-]+", "", value.strip().casefold())
        if token in _FALSE_TOKENS or not token:
            return False
        if token in _TRUE_TOKENS:
            return True
        if token in _UNKNOWN_TOKENS or holiday_ids:
            return None
        return True
    if isinstance(value, list):
        if not value:
            return False
        results = tuple(
            _active_payload_value(item, holiday_ids=holiday_ids) for item in value
        )
        known = tuple(result for result in results if result is not None)
        return any(known) if known else (None if holiday_ids else True)
    if isinstance(value, dict):
        normalized = {_normalize_key(key): item for key, item in value.items()}
        for key in ("active", "enabled", "isactive"):
            if key in normalized:
                return _active_payload_value(normalized[key], holiday_ids=holiday_ids)
        for key in ("activemodes", "items", "modes", "values"):
            if key in normalized:
                return _active_payload_value(normalized[key], holiday_ids=holiday_ids)
        return None if holiday_ids else bool(value)
    return None


def _select_timezone(
    resources: Mapping[str, Resource],
    fallback_timezone: tzinfo | None,
    timezones: Mapping[str, tzinfo | None] | None,
) -> tuple[tzinfo, str]:
    timezone_resource = resources.get(HOLIDAY_TIMEZONE_PATH)
    if timezone_resource is not None and isinstance(timezone_resource.value, str):
        timezone = _resolved_timezone(timezone_resource.value, timezones)
        if timezone is not None:
            return timezone, "gateway"
    if fallback_timezone is not None:
        return fallback_timezone, "home_assistant"
    return UTC, "utc_fallback"


def _timezone_name_from_mapping(values: Mapping[str, JsonValue]) -> str | None:
    value = _find_value(values, _TIME_ZONE_KEYS)
    return value.strip() if isinstance(value, str) else None


def _resolved_timezone(
    value: str, timezones: Mapping[str, tzinfo | None] | None
) -> tzinfo | None:
    """Use prepared named zones or construct a fixed offset without file I/O."""
    candidate = value.strip()
    match = re.fullmatch(r"(?:UTC)?([+-])(\d{2}):?(\d{2})", candidate, re.IGNORECASE)
    if match:
        hours, minutes = int(match.group(2)), int(match.group(3))
        if hours > 23 or minutes > 59:
            return None
        delta = timedelta(hours=hours, minutes=minutes)
        return timezone(delta if match.group(1) == "+" else -delta)
    return timezones.get(candidate) if timezones is not None else None


def holiday_timezone_names(resources: Mapping[str, Resource]) -> frozenset[str]:
    """Collect only zones used by the bounded holiday parser, without loading them."""
    names: set[str] = set()
    gateway_zone = resources.get(HOLIDAY_TIMEZONE_PATH)
    if gateway_zone is not None and isinstance(gateway_zone.value, str):
        names.add(gateway_zone.value.strip())
    for candidate in _holiday_candidates(resources):
        normalized = {_normalize_key(key): value for key, value in candidate.items()}
        if (name := _timezone_name_from_mapping(normalized)) is not None:
            names.add(name)
    # Fixed offsets are handled entirely in memory. Reject oversized/unprintable
    # input before passing a cloud-supplied name to the timezone database.
    return frozenset(
        name
        for name in names
        if 0 < len(name) <= 255
        and name.isprintable()
        and not re.fullmatch(r"(?:UTC)?[+-]\d{2}:?\d{2}", name, re.IGNORECASE)
    )


def _find_value(
    values: Mapping[str, JsonValue], keys: tuple[str, ...]
) -> JsonValue | None:
    """The value of the first synonym present, in the order of ``keys``."""
    return next((values[key] for key in keys if key in values), None)


def _normalize_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]", "", value.casefold())


def _integer(value: JsonValue | None) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str) and value.isdecimal():
        try:
            return int(value)
        except ValueError:  # P84: more digits than int() reads
            return None
    return None


def _finite_number(value: JsonValue | None) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _identifier_text(value: JsonValue | None) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and 0 <= value <= _MAX_HOLIDAY_ID:
        return str(value)
    return _safe_text(value, 96)


def _safe_text(value: JsonValue | None, maximum: int) -> str | None:
    if not isinstance(value, str):
        return None
    candidate = " ".join(value.split())
    if not candidate or len(candidate) > maximum or not candidate.isprintable():
        return None
    return candidate
