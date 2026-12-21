"""Short summaries of fault codes whose meaning is documented (0.9.3-beta.7).

Each summary is worded independently and only says what the code means; no
manufacturer wording is kept here. Every summary of this module keeps the
link to the official code search next to it (``faults.fault_code_search_url``).
German and English stay here; the other languages are in ``i18n/<code>.json``,
keyed by the English text. Which summary applies is decided in ``faults``:
by the code, the kind of gateway and, for some codes, the origin or the
display code of the notification.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from types import MappingProxyType
from typing import Final

type Texts = Mapping[str, str]


def _texts(en: str, de: str) -> Texts:
    return MappingProxyType({"en": en, "de": de})


# P01.3: the safety fault of a heat pump with a flammable refrigerant. Always
# critical, on every gateway and in every class.
SAFETY_CODE: Final = "5061"
SAFETY: Final = _texts(
    "Critical safety fault of the heat pump: leave the installation room, do "
    "not switch electrical devices there, keep vents clear and call a "
    "qualified installer at once",
    "Kritische Sicherheitsstörung der Wärmepumpe: Aufstellraum verlassen, dort "
    "keine elektrischen Geräte schalten, Lüftungsöffnungen freihalten und "
    "sofort den Fachbetrieb rufen",
)

# P01.4: heat pump codes with origin 8 (the heat pump on the EMS bus), on the
# gateways of the HomeCom family (K30, K40) and iCom gateways.
ORIGIN_8: Final[Mapping[str, Texts]] = MappingProxyType(
    {
        "1018": _texts(
            "Service interval of the heating system has expired",
            "Wartungsintervall der Heizungsanlage abgelaufen",
        ),
        "5011": _texts(
            "Pressure sensor of the brine circuit faulty, compressor blocked",
            "Drucksensor des Solekreises fehlerhaft, Verdichter gesperrt",
        ),
        "5012": _texts(
            "Pressure in the brine circuit too high",
            "Druck im Solekreis zu hoch",
        ),
        "5014": _texts(
            "Pressure in the brine circuit too low",
            "Druck im Solekreis zu niedrig",
        ),
        "5017": _texts(
            "No communication with the brine circuit pump, keep the heat pump powered",
            "Keine Kommunikation mit der Solekreispumpe, Wärmepumpe nicht ausschalten",
        ),
        "5018": _texts(
            "Flow at the brine circuit pump too low, keep the heat pump powered",
            "Durchfluss an der Solekreispumpe zu gering, Wärmepumpe nicht ausschalten",
        ),
        "5050": _texts(
            "Gas sensors of the SB100 safety board faulty, ventilation running",
            "Gassensoren der Sicherheitsplatine SB100 fehlerhaft, Lüftung läuft",
        ),
        "5051": _texts(
            "Gas sensors near the end of their service life, ventilation running",
            "Gassensoren am Ende ihrer Lebensdauer, Lüftung läuft",
        ),
        "5056": _texts(
            "Alarm fault on the SB100 safety board, ventilation running",
            "Alarmfehler an der Sicherheitsplatine SB100, Lüftung läuft",
        ),
        "5057": _texts(
            "Air flow of the ventilation reduced, compressor blocked",
            "Luftstrom der Lüftung vermindert, Verdichter gesperrt",
        ),
        "5059": _texts(
            "Flammable gas escaping at the heat pump: keep it powered and call a "
            "qualified installer at once",
            "Brennbares Gas tritt an der Wärmepumpe aus: Stromversorgung "
            "eingeschaltet lassen und sofort den Fachbetrieb rufen",
        ),
        "5060": _texts(
            "Compressor shut down for safety, electric heater in emergency operation",
            "Verdichter aus Sicherheitsgründen abgeschaltet, Notbetrieb mit Heizstab",
        ),
        "5062": _texts(
            "Heat pump switched to continuous ventilation",
            "Wärmepumpe auf Dauerlüftung umgeschaltet",
        ),
        "5063": _texts(
            "Communication between refrigerant circuit board and safety board lost",
            "Kommunikation zwischen Kältekreisplatine und Sicherheitsplatine "
            "unterbrochen",
        ),
        "5065": _texts(
            "24 V supply of the refrigerant circuit board interrupted",
            "24-V-Versorgung der Kältekreisplatine unterbrochen",
        ),
        "5068": _texts(
            "24 V supply of the hydraulic circuit board interrupted",
            "24-V-Versorgung der Hydraulikplatine unterbrochen",
        ),
        "5070": _texts(
            "Permanent safety shutdown: keep the heat pump powered and call a "
            "qualified installer",
            "Dauerhafte Sicherheitsabschaltung: Stromversorgung eingeschaltet "
            "lassen und Fachbetrieb rufen",
        ),
        "5071": _texts(
            "Required differential pressure not reached, compressor blocked",
            "Erforderlicher Differenzdruck nicht erreicht, Verdichter gesperrt",
        ),
    }
)

# P01.4: codes of room controllers (RRC 2.0) without the radio display code
# A84. All but the cost settings add the hint to call an installer.
ROOM_CONTROLLER: Final[Mapping[str, Texts]] = MappingProxyType(
    {
        "1180": _texts(
            "Hybrid manager not found in the system",
            "Hybridmanager im System nicht gefunden",
        ),
        "2983": _texts(
            "No source for the outdoor temperature",
            "Keine Quelle für die Außentemperatur",
        ),
        "5103": _texts(
            "Repeated excess pressure at the high-pressure sensor of the "
            "refrigerant circuit",
            "Wiederholt zu hoher Druck am Hochdrucksensor des Kältekreises",
        ),
        "5135": _texts(
            "Input voltage of the inverter too low",
            "Eingangsspannung des Inverters zu niedrig",
        ),
        "5152": _texts(
            "Condensing temperature too high",
            "Kondensationstemperatur zu hoch",
        ),
        "5165": _texts(
            "24 V supply of the refrigerant circuit board interrupted",
            "24-V-Versorgung der Kältekreisplatine unterbrochen",
        ),
        "5453": _texts(
            "Outdoor unit without power supply",
            "Außeneinheit ohne Stromversorgung",
        ),
        "5480": _texts(
            "Circulation pump PH0 without flow",
            "Keine Durchströmung der Umwälzpumpe PH0",
        ),
        "5481": _texts(
            "Hybrid manager and outdoor unit not communicating",
            "Keine Kommunikation zwischen Hybridmanager und Außeneinheit",
        ),
        "5485": _texts(
            "Low flow at circulation pump PH0, the filter of the hybrid pump "
            "group may need cleaning",
            "Geringer Durchfluss an Umwälzpumpe PH0, Filter der "
            "Hybrid-Pumpengruppe ggf. reinigen",
        ),
        "5489": _texts(
            "Check the gas, oil and electricity prices or choose another "
            "control strategy",
            "Energiepreise für Gas, Öl und Strom prüfen oder andere "
            "Regelstrategie wählen",
        ),
        "5514": _texts(
            "Signal of the low-pressure sensor in the refrigerant circuit invalid",
            "Signal des Niederdrucksensors im Kältekreis ungültig",
        ),
    }
)
ROOM_CONTROLLER_WITHOUT_HINT: Final = frozenset({"5489"})
INSTALLER_HINT: Final = _texts(
    "contact a qualified installer if needed",
    "ggf. Fachbetrieb hinzuziehen",
)
# How a summary and the hint are joined.
HINT_JOIN: Final = "; "

# P01.4, U-04: single-room control on the gateways of the HomeCom family and
# iCom gateways; always a warning. Codes between the groups have no text.
# S-32: on a gateway of the HomeCom family (K30/K40) the codes between the
# groups are warnings as well, the whole range as the apps read it.
SINGLE_ROOM_RANGE: Final = (1300, 1354)
SINGLE_ROOM: Final[tuple[tuple[int, int, Texts], ...]] = (
    (
        1300,
        1304,
        _texts(
            "Single-room control: thermostat or repeater not reachable",
            "Einzelraumregelung: Thermostat oder Repeater nicht erreichbar",
        ),
    ),
    (
        1311,
        1314,
        _texts(
            "Single-room control: no thermostat paired",
            "Einzelraumregelung: kein Thermostat gekoppelt",
        ),
    ),
    (
        1321,
        1324,
        _texts(
            "Single-room control: heat pump stopped because of a valve fault",
            "Einzelraumregelung: Wärmepumpe wegen einer Ventilstörung angehalten",
        ),
    ),
    (
        1331,
        1334,
        _texts(
            "Single-room control: flow temperature unexpectedly high",
            "Einzelraumregelung: Vorlauftemperatur unerwartet hoch",
        ),
    ),
    (
        1341,
        1344,
        _texts(
            "Single-room control: set room temperature not reached",
            "Einzelraumregelung: Raumsolltemperatur nicht erreicht",
        ),
    ),
    (
        1351,
        1354,
        _texts(
            "Single-room control: thermostat battery very low",
            "Einzelraumregelung: Batterie eines Thermostats sehr schwach",
        ),
    ),
)

# P01.6: water softeners, by display code (expected, untested).
WATER_SOFTENER: Final[Mapping[str, Texts]] = MappingProxyType(
    {
        "E1": _texts(
            "Motor of the water softener not working properly",
            "Motor des Wasserenthärters arbeitet fehlerhaft",
        ),
        "E2": _texts(
            "Voltage of the power adapter too low",
            "Spannung des Netzteils zu niedrig",
        ),
        "E3": _texts("Salt sensor faulty", "Salzsensor fehlerhaft"),
        "E4": _texts(
            "Water consumption above the set limit",
            "Wasserverbrauch über dem eingestellten Grenzwert",
        ),
        "E5": _texts("Salt used up, refill salt", "Salz aufgebraucht, Salz nachfüllen"),
        "E6": _texts(
            "Water softener needs maintenance",
            "Wasserenthärter muss gewartet werden",
        ),
        "E7": _texts(
            "Salt level low, refill salt soon",
            "Salzstand niedrig, bald Salz nachfüllen",
        ),
        "E8": _texts(
            "Maintenance of the water softener due soon",
            "Wartung des Wasserenthärters bald fällig",
        ),
        "E9": _texts(
            "Battery of the water softener low",
            "Batterie des Wasserenthärters schwach",
        ),
        "E10": _texts(
            "Chlorine disinfection not working properly",
            "Chlordesinfektion arbeitet fehlerhaft",
        ),
    }
)

_HOT_TOO_HIGH = _texts(
    "Water too hot, scalding hazard",
    "Wassertemperatur zu hoch, Verbrühungsgefahr",
)
_SELF_TEST = _texts(
    "Self-test of the water heater failed",
    "Selbsttest des Warmwasserbereiters fehlgeschlagen",
)
_INTERNAL = _texts(
    "Internal fault of the water heater",
    "Interner Fehler des Warmwasserbereiters",
)
_JUMPER = _texts(
    "Jumper setting of the water heater invalid",
    "Jumper-Einstellung des Warmwasserbereiters ungültig",
)
_FLOW_HIGH = _texts("Water flow rate too high", "Durchflussmenge zu hoch")
_FLUE_BLOCKED = _texts("Flue gas path blocked", "Abgasweg blockiert")
_VENTING = _texts(
    "Problem with the flue gas or air supply detected",
    "Problem mit Abgasführung oder Luftzufuhr erkannt",
)
_FLUE_HOT = _texts("Flue gas temperature too high", "Abgastemperatur zu hoch")
_CONTROL_UNIT = _texts(
    "Fault of the electronic control unit",
    "Fehler der Steuerelektronik",
)

# P01.6, U-05: water heaters (WDDW2), by display code (expected, untested).
# The gateway does not say which kind of water heater it is, so only codes
# with one meaning on every kind of water heater that uses them have a text.
WATER_HEATER: Final[Mapping[str, Texts]] = MappingProxyType(
    {
        "E01": _HOT_TOO_HIGH,
        "E02": _texts(
            "Outlet water too hot, scalding hazard",
            "Auslauftemperatur zu hoch, Verbrühungsgefahr",
        ),
        "E03": _texts(
            "Outlet temperature sensor disconnected or faulty",
            "Auslauftemperaturfühler getrennt oder defekt",
        ),
        "E04": _texts(
            "Inlet temperature sensor disconnected or faulty",
            "Zulauftemperaturfühler getrennt oder defekt",
        ),
        "E05": _texts(
            "Temperatures below freezing detected",
            "Temperaturen unter dem Gefrierpunkt erkannt",
        ),
        "E07": _texts(
            "Air in the water pipes detected",
            "Luft in den Wasserleitungen erkannt",
        ),
        "E08": _texts(
            "Mains frequency outside the permitted range",
            "Netzfrequenz außerhalb des zulässigen Bereichs",
        ),
        "E09": _SELF_TEST,
        "E10": _SELF_TEST,
        "E11": _HOT_TOO_HIGH,
        "E13": _texts("Water flow measurement failed", "Durchflussmessung fehlerhaft"),
        "E14": _texts(
            "Software versions not compatible",
            "Softwarestände nicht kompatibel",
        ),
        "E15": _texts(
            "Supply voltage outside the permitted range",
            "Netzspannung außerhalb des zulässigen Bereichs",
        ),
        "E16": _texts(
            "Inlet water temperature too high",
            "Zulaufwassertemperatur zu hoch",
        ),
        "E17": _INTERNAL,
        "E18": _texts(
            "Heavy limescale build-up detected",
            "Starke Verkalkung erkannt",
        ),
        "E19": _FLOW_HIGH,
        "E20": _INTERNAL,
        "E21": _texts(
            "Heating power deviates strongly",
            "Starke Abweichung der Heizleistung",
        ),
        "E22": _texts(
            "A button of the control unit is stuck",
            "Taste der Bedieneinheit klemmt",
        ),
        "E24": _texts("No mains frequency detected", "Keine Netzfrequenz erkannt"),
        "EA2": _texts(
            "Start-up power below the required minimum",
            "Anlaufleistung unter dem erforderlichen Minimum",
        ),
        "EA3": _JUMPER,
        "EA4": _JUMPER,
        "EA5": _JUMPER,
        "A0": _texts(
            "Water temperature sensor faulty or disconnected",
            "Wassertemperaturfühler defekt oder getrennt",
        ),
        "A2": _texts(
            "External temperature sensor not connected",
            "Externer Temperaturfühler nicht angeschlossen",
        ),
        "A3": _texts("Flue gas sensor disconnected", "Abgasfühler getrennt"),
        "A4": _texts(
            "Air temperature sensor faulty or disconnected",
            "Lufttemperaturfühler defekt oder getrennt",
        ),
        "A5": _texts(
            "Flue gas sensor of the condensing unit disconnected",
            "Abgasfühler der Brennwerteinheit getrennt",
        ),
        "A6": _texts(
            "Cold water inlet sensor disconnected",
            "Kaltwasser-Zulauffühler getrennt",
        ),
        "A8": _texts(
            "Outlet temperature sensor disconnected",
            "Auslauftemperaturfühler getrennt",
        ),
        "A9": _texts(
            "Hot water temperature too low", "Warmwassertemperatur zu niedrig"
        ),
        "AA": _FLUE_HOT,
        "AD": _VENTING,
        "BB": _texts(
            "Automatic air calibration started",
            "Automatische Luftkalibrierung gestartet",
        ),
        "BC": _texts(
            "Automatic air calibration started several times in a row",
            "Automatische Luftkalibrierung mehrfach hintereinander gestartet",
        ),
        "C1": _VENTING,
        "C2": _FLUE_BLOCKED,
        "C3": _texts("Circulation pump disconnected", "Zirkulationspumpe getrennt"),
        "C5": _texts(
            "Water bypass valve not connected",
            "Bypass-Wasserventil nicht angeschlossen",
        ),
        "C7": _texts("Fan not working", "Gebläse arbeitet nicht"),
        "C8": _texts("Main water valve disconnected", "Hauptwasserventil getrennt"),
        "C9": _texts("Air pressure sensor damaged", "Luftdrucksensor beschädigt"),
        "CA": _FLOW_HIGH,
        "CE": _FLUE_BLOCKED,
        "CF": _FLUE_BLOCKED,
        "E0": _CONTROL_UNIT,
        "E5": _FLUE_HOT,
        "E7": _CONTROL_UNIT,
        "E9": _texts(
            "Thermal fuse or temperature limiter tripped",
            "Thermosicherung oder Temperaturbegrenzer ausgelöst",
        ),
        "EA": _texts("No flame after ignition", "Keine Flamme nach der Zündung"),
        "EB": _CONTROL_UNIT,
        "ED": _CONTROL_UNIT,
        "EE": _texts("Gas valve not connected", "Gasventil nicht angeschlossen"),
        "EF": _texts("Wrong gas type connected", "Falsche Gasart angeschlossen"),
        "F2": _CONTROL_UNIT,
        "F3": _CONTROL_UNIT,
        "F9": _texts(
            "Internal fault of the gas valve control",
            "Interner Fehler der Gasventilansteuerung",
        ),
        "FA": _texts("Gas leak in the gas path", "Gasundichtheit im Gasweg"),
    }
)


# P01.7: an air conditioner on a PointT gateway reports a refrigerant leak
# with these display codes (expected, untested).
REFRIGERANT_LEAK_CODES: Final = frozenset({"EHC1", "EHC2"})
REFRIGERANT_LEAK: Final = _texts(
    "Refrigerant leak reported by the air conditioner: contact a qualified installer",
    "Kältemittelaustritt am Klimagerät gemeldet: Fachbetrieb verständigen",
)
# L-37: notification classes 19 and 20 of an air conditioner name a fault of
# its Wi-Fi module (a refrigerant leak takes precedence).
WIFI_MODULE_CLASSES: Final = frozenset({19, 20})
WIFI_MODULE: Final = _texts(
    "Fault of the Wi-Fi module of the air conditioner: press the AUX button on "
    "the indoor unit for more than 10 seconds; if the fault remains, contact a "
    "qualified installer",
    "Störung am WLAN-Modul des Klimageräts: die AUX-Taste am Innengerät länger "
    "als 10 Sekunden drücken; bleibt die Störung, den Fachbetrieb verständigen",
)

# P17b (P17.2 c, key legacy_bus_summary_alarm): the summary alarm of an iCom
# system on a CAN bus. It carries no code, so no code search is linked.
SUMMARY_ALARM: Final = _texts(
    "Summary alarm of the system: the details are on the controller's display",
    "Sammelalarm der Anlage: die Details zeigt das Display des Reglers",
)


def single_room_range(code: str | None) -> bool:
    """S-32: a cause code of the whole single-room control range (1300 to
    1354), its named groups and the codes between them."""
    if code is None or not code.isdecimal():
        return False
    try:
        number = int(code)
    except ValueError:  # P84: more digits than int() reads
        return False
    return SINGLE_ROOM_RANGE[0] <= number <= SINGLE_ROOM_RANGE[1]


def single_room(code: str | None) -> Texts | None:
    """The single-room control group of a cause code, if it is in one."""
    if code is None or not code.isdecimal():
        return None
    try:
        number = int(code)
    except ValueError:  # P84: more digits than int() reads
        return None
    return next(
        (texts for low, high, texts in SINGLE_ROOM if low <= number <= high), None
    )


def display_code(subcode: str | None) -> str:
    """A display code as the tables use it: trimmed, upper case, no dashes."""
    return (subcode or "").strip().upper().replace("-", "")


def texts() -> Iterator[tuple[str, str]]:
    """Every German and English text of this module."""
    tables: list[Texts] = [
        SAFETY,
        INSTALLER_HINT,
        REFRIGERANT_LEAK,
        WIFI_MODULE,
        SUMMARY_ALARM,
    ]
    for table in (ORIGIN_8, ROOM_CONTROLLER, WATER_SOFTENER, WATER_HEATER):
        tables.extend(table.values())
    tables.extend(item for _, _, item in SINGLE_ROOM)
    for item in tables:
        yield item["de"], item["en"]
