"""W5 (CT-F01): fault texts of RRC 2.0 room controllers and the numeric
classes of a notification.

Radio devices report display code A84 with a cause code; low water pressure
comes as cause code 207, 1017 or 2971 with any display code. The texts are
worded independently and expected, untested on a CT200.
"""

from __future__ import annotations

from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import i18n
from custom_components.bosch_buderus_heating.faults import (
    FaultSeverity,
    FaultTracker,
    fault_summary,
    parse_fault_resource,
)
from custom_components.bosch_buderus_heating.pointt import Resource
from tests.test_faults import NOW

RADIO = {
    "1869": (
        "Funkverbindung zu einem Gerät verloren",
        "Radio connection to a device lost",
    ),
    "1870": ("Batterie eines Funkgeräts schwach", "Battery of a radio device low"),
    "1871": (
        "Ventiladaption eines Heizkörperthermostats steht aus",
        "Valve adaptation of a radiator thermostat pending",
    ),
    "1872": (
        "Ventil eines Heizkörperthermostats zu schwergängig",
        "Valve of a radiator thermostat moves too stiffly",
    ),
    "1873": (
        "Stellbereich eines Heizkörperthermostats zu groß",
        "Valve travel of a radiator thermostat too large",
    ),
    "1874": (
        "Stellbereich eines Heizkörperthermostats zu klein",
        "Valve travel of a radiator thermostat too small",
    ),
    "1876": (
        "Verbindung zwischen Regler und Wärmeerzeuger unterbrochen",
        "Connection between controller and heat generator interrupted",
    ),
    "1879": (
        "Ventil eines Heizkörperthermostats in Fehlstellung",
        "Valve of a radiator thermostat in a wrong position",
    ),
}


def as_value(*items: object) -> Resource:
    """P40: the controller sends the list under ``value``."""
    return Resource(path="/notifications", value=list(items), has_value=True)  # type: ignore[arg-type]


def as_values(*items: object) -> Resource:
    return Resource(path="/notifications", values=items, has_values=True)  # type: ignore[arg-type]


def only(resource: Resource, **family: object):
    parsed = parse_fault_resource(resource, observed_at=NOW, **family)  # type: ignore[arg-type]
    assert parsed.invalid_entries == 0
    (fault,) = parsed.faults
    return fault


@pytest.mark.parametrize("form", [as_value, as_values])
@pytest.mark.parametrize("code", sorted(RADIO))
def test_radio_device_codes_have_texts(form, code: str) -> None:
    fault = only(form({"ccd": int(code), "dcd": "A84", "fc": 4, "dlv": 8}))
    german, english = RADIO[code]
    assert fault_summary(fault, "de") == german
    assert fault_summary(fault, "en") == english
    # A lower case display code is the same code.
    lower = only(form({"ccd": code, "dcd": "a84"}))
    assert fault_summary(lower, "en") == english


@pytest.mark.parametrize("code", ["1875", "1877", "1878", "1880"])
def test_other_radio_device_codes_fall_back_to_a_radio_text(code: str) -> None:
    fault = only(
        as_value({"ccd": code, "dcd": "A84", "dlv": 8}), room_controller=True
    )
    assert fault_summary(fault, "de") == f"Störung eines Funkgeräts (Code {code})"
    assert fault_summary(fault, "en") == f"Radio device fault (code {code})"
    # The radio texts belong to A84 only.
    other = only(
        as_value({"ccd": "1869", "dcd": "A11", "dlv": 8}), room_controller=True
    )
    assert fault_summary(other, "en") == "Unknown fault (code 1869)"
    # S-23: without a display level the entry is information, never a fault.
    listed = only(as_value({"ccd": code, "dcd": "A84"}), room_controller=True)
    assert fault_summary(listed, "en") == f"Information (code {code})"


@pytest.mark.parametrize("code", [207, 1017, 2971])
@pytest.mark.parametrize("display", ["H07", "A01", "", None])
def test_low_water_pressure_with_any_display_code(code: int, display) -> None:
    fault = only(as_value({"ccd": code, "dcd": display}))
    assert fault_summary(fault, "de") == "Wasserdruck zu niedrig"
    assert fault_summary(fault, "en-GB") == "Water pressure too low"


def test_a_language_without_a_translation_gets_english() -> None:
    fault = only(as_value({"ccd": 1870, "dcd": "A84"}))
    expected = i18n.CATALOGS["da"].get(
        "Battery of a radio device low", "Battery of a radio device low"
    )
    assert fault_summary(fault, "da") == expected


@pytest.mark.parametrize(
    ("item", "pointt_class", "severity"),
    [
        # A room controller: 18 and 20 maintenance, every other class a fault
        # at display level 8 (P01.1: also 19 and 21 and above).
        ({"fc": 18, "dlv": 8}, "maintenance", FaultSeverity.MAINTENANCE),
        ({"fc": "20", "dlv": "4"}, "maintenance", FaultSeverity.MAINTENANCE),
        ({"fc": "4", "dlv": "8"}, "fault", FaultSeverity.FAULT),
        ({"fc": 17.0, "dlv": 8}, "fault", FaultSeverity.FAULT),
        ({"fc": "17", "dlv": "8"}, "fault", FaultSeverity.FAULT),
        ({"fc": "19", "dlv": "8"}, "fault", FaultSeverity.FAULT),
        ({"fc": "21", "dlv": "8"}, "fault", FaultSeverity.FAULT),
        ({"fc": 99, "dlv": 8}, "fault", FaultSeverity.FAULT),
        # Below the user's display level: information, for every class.
        ({"fc": "15", "dlv": "4"}, None, FaultSeverity.INFO),
        ({"fc": "4", "dlv": "4"}, None, FaultSeverity.INFO),
        ({"fc": "19", "dlv": "2"}, None, FaultSeverity.INFO),
        ({"fc": "21", "dlv": "0"}, None, FaultSeverity.INFO),
        # S-23: without a display level, or another one, information.
        ({"fc": "4"}, None, FaultSeverity.INFO),
        ({"fc": "19"}, None, FaultSeverity.INFO),
        ({"fc": "18"}, None, FaultSeverity.INFO),
        ({"fc": "4", "dlv": "6"}, None, FaultSeverity.INFO),
        ({"fc": "4", "dlv": "16"}, None, FaultSeverity.INFO),
        ({"fc": "4", "dlv": "user"}, None, FaultSeverity.INFO),
        ({}, None, FaultSeverity.INFO),
        # A missing or unreadable class: a fault at level 8, else information.
        ({"fc": "-4", "dlv": "8"}, "fault", FaultSeverity.FAULT),
        ({"fc": "4.5", "dlv": "8"}, "fault", FaultSeverity.FAULT),
        ({"fc": "xyz", "dlv": "8"}, "fault", FaultSeverity.FAULT),
        ({"dlv": "8"}, "fault", FaultSeverity.FAULT),
        ({"dlv": 8}, "fault", FaultSeverity.FAULT),
        ({"dlv": "4"}, None, FaultSeverity.INFO),
        ({"dlv": "0"}, None, FaultSeverity.INFO),
        ({"fc": "xyz", "dlv": "2"}, None, FaultSeverity.INFO),
        # Class 12 follows the room controller's table like every other
        # numeric class: information below the user's level, else a fault.
        ({"fc": "12", "dlv": "4"}, None, FaultSeverity.INFO),
        ({"fc": "12", "dlv": "0"}, None, FaultSeverity.INFO),
        ({"fc": "12.0", "dlv": "2"}, None, FaultSeverity.INFO),
        ({"fc": "12", "dlv": "8"}, "fault", FaultSeverity.FAULT),
        ({"fc": "12"}, None, FaultSeverity.INFO),
        # Named classes keep their meaning.
        ({"fc": "WARNING", "dlv": "8"}, "warning", FaultSeverity.WARNING),
        ({"fc": "BLOCKING", "dlv": "4"}, "blocking", FaultSeverity.FAULT),
    ],
)
def test_numeric_classes_of_a_room_controller(item, pointt_class, severity) -> None:
    fault = only(as_value({"ccd": 1880, "dcd": "A84", **item}), room_controller=True)
    assert fault.pointt_class == pointt_class
    assert fault.severity is severity
    # A room controller keeps an unknown class unknown, unmarked.
    assert not fault.class_unknown


def test_a_maintenance_request_is_no_fault(hass: HomeAssistant) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    notifications = as_value(
        {"ccd": 1870, "dcd": "A84", "fc": 18, "dlv": 8},
        {"ccd": 207, "dcd": "H07", "fc": 4, "dlv": 8},
    )
    tracker.process_resources({notifications.path: notifications})
    assert len(tracker.active) == 2
    (fault,) = tracker.active_faults
    assert fault.code == "207"
    assert tracker.highest_severity is FaultSeverity.FAULT


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # SYSTEM-18: without a zone the local time of Home Assistant's zone.
        ("2026-08-18T10:15:00", datetime(2026, 8, 18, 8, 15, tzinfo=UTC)),
        ("2026-01-18T10:15:00", datetime(2026, 1, 18, 9, 15, tzinfo=UTC)),
        # A time with a zone keeps it.
        ("2026-08-18T10:15:00Z", datetime(2026, 8, 18, 10, 15, tzinfo=UTC)),
        ("2026-08-18T10:15:00+01:00", datetime(2026, 8, 18, 9, 15, tzinfo=UTC)),
    ],
)
def test_a_time_without_a_zone_is_local_time(raw: str, expected: datetime) -> None:
    previous = dt_util.get_default_time_zone()
    dt_util.set_default_time_zone(ZoneInfo("Europe/Berlin"))
    try:
        fault = parse_fault_resource(
            as_value({"ccd": 1038, "dcd": "A11", "t": raw}), observed_at=NOW
        ).faults[0]
    finally:
        dt_util.set_default_time_zone(previous)
    assert fault.occurred_at == expected


def test_below_the_user_level_counts_every_class(hass: HomeAssistant) -> None:
    """P01.2: also a maintenance message below the user's level is counted."""
    tracker = FaultTracker(hass, "entry", "gateway")
    tracker.room_controller = True
    notifications = as_value(
        {"ccd": 1870, "dcd": "A84", "fc": 18, "dlv": 4},
        {"ccd": 1880, "dcd": "A84", "fc": 21, "dlv": 2},
        {"ccd": 207, "dcd": "H07", "fc": 4, "dlv": 8},
    )
    tracker.process_resources({notifications.path: notifications})
    diagnostics = tracker.diagnostics()
    assert diagnostics["below_user_display_level"] == 2
    assert diagnostics["history"] == 0
    assert [item.code for item in tracker.active_faults] == ["207"]


def test_1876_names_the_heat_generator_only_with_a84() -> None:
    """P01.5: only 1876 with display code A84 reads this text."""
    english = "Connection between controller and heat generator interrupted"
    fault = only(as_value({"ccd": 1876, "dcd": "A84", "fc": 4, "dlv": 8}))
    assert fault_summary(fault, "en") == english
    without = only(as_value({"ccd": 1876, "fc": 4, "dlv": 8}))
    assert fault_summary(without, "en") == "Unknown fault (code 1876)"
    radio = only(as_value({"ccd": 1869, "dcd": "A84", "fc": 4, "dlv": 8}))
    assert fault_summary(radio, "en") == "Radio connection to a device lost"
    # The earlier text is gone from every language file.
    for code in i18n.LANGUAGES:
        assert (
            "Radio device lost its connection to the controller"
            not in i18n.CATALOGS.get(code, {})
        )
