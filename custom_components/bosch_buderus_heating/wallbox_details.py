"""Further fields of the wallbox objects (``telemetry``, ``conf``, ``info``).

The objects carry more than the charging values: the reported temperature,
charge permission, phases and meter source of the telemetry, the light of the
configuration, and of the information the connected phases, which optional
parts the wallbox has (MID meter, RFID reader, powerline), part numbers,
serial numbers and dates of its two boards (HCB, HMI) and the product, vendor
and software of an external meter. Each becomes a disabled diagnostic entity
once the wallbox has sent it (``wallbox_entities``).

Their meaning is not documented: the values are shown as reported (a short
text, a number or an on/off fact), without a unit or device class. The serial
numbers of the wallbox and its boards are entities only; like every value of
the objects they never reach the diagnostics, which count fields and list
the names of unread keys. The serial numbers of the MID meter and of an
external meter are not read at all.

Pure logic without Home Assistant imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final, Literal

from .numbers import finite_number_or_text
from .wallbox_leaves import flag_text

type DetailSection = Literal["telemetry", "conf", "info"]
type DetailKind = Literal["text", "number", "count", "flag"]
type DetailValue = str | float | int | None

# A reported text is shown up to this many characters; a longer one is unknown.
MAX_TEXT_LENGTH: Final = 64
# No wallbox has more connected phases than this.
MAX_PHASES: Final = 3


@dataclass(frozen=True, slots=True)
class DetailField:
    """One further field of an object: where it is, how it reads, its key."""

    section: DetailSection
    wire: str
    key: str
    kind: DetailKind


DETAIL_FIELDS: Final[tuple[DetailField, ...]] = (
    DetailField("telemetry", "temp", "temperature", "number"),
    DetailField("telemetry", "chargePermission", "charge_permission", "text"),
    DetailField("telemetry", "phases", "phases", "text"),
    DetailField("telemetry", "meterSource", "meter_source", "text"),
    DetailField("conf", "light", "light", "flag"),
    DetailField("info", "connectedPhases", "connected_phases", "count"),
    DetailField("info", "midAvailable", "mid_available", "flag"),
    DetailField("info", "midExpdate", "mid_expiry_date", "text"),
    DetailField("info", "rfidAvailable", "rfid_available", "flag"),
    DetailField("info", "plcAvailable", "plc_available", "flag"),
    DetailField("info", "boxSerial", "serial_number", "text"),
    DetailField("info", "hcbPart", "hcb_part_number", "text"),
    DetailField("info", "hcbSerial", "hcb_serial_number", "text"),
    DetailField("info", "hcbDate", "hcb_date", "text"),
    DetailField("info", "hmiPart", "hmi_part_number", "text"),
    DetailField("info", "hmiSerial", "hmi_serial_number", "text"),
    DetailField("info", "hmiDate", "hmi_date", "text"),
    DetailField("info", "extmeterProductName", "external_meter_product", "text"),
    DetailField("info", "extmeterVendorName", "external_meter_vendor", "text"),
    DetailField("info", "extmeterSWVersion", "external_meter_software", "text"),
)
DETAIL_BY_KEY: Final = {item.key: item for item in DETAIL_FIELDS}


# L-31: the solar surplus state, derived from the charging state:
# available while a vehicle prepares, charges, is limited or paused by
# itself; not available in the other known states; unknown without a state
# and while the wallbox is locked.
SURPLUS_AVAILABLE_STATES: Final = frozenset(
    {"Preparing", "Charging", "Limited", "SuspendedEV"}
)
SURPLUS_UNAVAILABLE_STATES: Final = frozenset(
    {"Init", "Available", "Faulted", "Authenticated", "PhaseSwitch", "SuspendedEVSE"}
)
SURPLUS_OPTIONS: Final = ("available", "not_available")


def solar_surplus(wb_state: object) -> str | None:
    """``available``, ``not_available`` or None (unknown) for a charging state."""
    if not isinstance(wb_state, str):
        return None
    if wb_state in SURPLUS_AVAILABLE_STATES:
        return "available"
    if wb_state in SURPLUS_UNAVAILABLE_STATES:
        return "not_available"
    return None


def detail_names(section: DetailSection) -> frozenset[str]:
    """The wire names of the further fields of one object."""
    return frozenset(item.wire for item in DETAIL_FIELDS if item.section == section)


def _text(raw: object) -> str | None:
    if (
        isinstance(raw, str)
        and 0 < len(raw.strip()) <= MAX_TEXT_LENGTH
        and raw.isprintable()
    ):
        return raw.strip()
    # A number sent as a JSON number is shown as its text ("2" for 2).
    if isinstance(raw, int) and not isinstance(raw, bool) and abs(raw) < 10**12:
        return str(raw)
    return None


def _count(raw: object) -> int | None:
    number = finite_number_or_text(raw, max_length=16)
    if number is None or not number.is_integer() or not 0 <= number <= MAX_PHASES:
        return None
    return int(number)


def detail_value(kind: DetailKind, raw: object) -> DetailValue:
    """One reported value as its kind reads it; anything else is unknown."""
    if kind == "flag":
        return flag_text(raw)
    if kind == "number":
        return finite_number_or_text(raw, max_length=32)
    if kind == "count":
        return _count(raw)
    return _text(raw)


def parse_details(
    section: DetailSection, raw: dict[object, object]
) -> dict[str, DetailValue]:
    """The further fields of one object by key; a missing field is None."""
    return {
        item.key: detail_value(item.kind, raw.get(item.wire))
        for item in DETAIL_FIELDS
        if item.section == section
    }
