"""Names, icons and categories shared by the device page and controls dialog."""

from __future__ import annotations

from homeassistant.const import EntityCategory

from . import (
    circuit_controls,
    hc_controls_extra,
    hybrid_controls,
    rrc_contracts,
    system_controls_extra,
    variable_tariff_controls,
    ventilation_controls,
)
from .coordinator import BoschBuderusDataUpdateCoordinator
from .device import grouped_entity_name
from .i18n import localize

# Keep the meaning of each setting, especially DHW start temperatures.
_LABELS = {
    "operationMode": ("Betriebsart", "Operating mode"),
    "manualRoomSetpoint": ("Manueller Sollwert", "Manual setpoint"),
    "maxFlowTemp": ("Vorlaufgrenze", "Flow temperature limit"),
    "temperatureLevels/comfort2": ("Heiztemperatur", "Heating temperature"),
    "chargeDuration": ("Dauer Extra-Warmwasser", "Extra hot water duration"),
    "singleChargeSetpoint": ("Extra-Warmwasser Sollwert", "Extra hot water target"),
    "charge": ("Extra-Warmwasser", "Extra hot water"),
    "reduceTempOnAlarm": ("Absenkung bei Störung", "Reduce on alarm"),
    "silentMode/enabled": ("Flüstermodus", "Silent mode"),
    "awayMode/enabled": ("Abwesenheit", "Away mode"),
    "seasonOptimizer/mode": ("Saisonumschaltung", "Season switching"),
    # Named like its reading: the mode of the auxiliary heater, not a switch.
    "additionalHeater/operationMode": (
        "Betriebsart des Zuheizers",
        "Auxiliary heater operation mode",
    ),
    "awayTemperature": ("Abwesenheitstemperatur", "Away temperature"),
    # Named like the other cooling settings: a circuit may also report the
    # cooling threshold next to its heating limit (suWiCoolingThreshold,
    # "Cooling start outdoor temperature").
    "cooling/outdoorThreshold": (
        "Kühlen: Außentemperaturgrenze",
        "Cooling: outdoor temperature limit",
    ),
    "cooling/temperatureLevels/on": ("Kühltemperatur", "Cooling temperature"),
    # Own names, so that the cooling mode does not read as the second
    # operating mode of the circuit.
    "cooling/operationMode": ("Kühlen: Betriebsart", "Cooling: operation mode"),
    # P90: the heating curve and the room influence of a circuit, named like
    # the same settings of a room controller.
    "heatCurveMin": ("Heizkurve Fußpunkt", "Heating curve base point"),
    "heatCurveMax": ("Heizkurve Endpunkt", "Heating curve end point"),
    "roomInfluence": ("Raumeinfluss", "Room influence"),
}


def _heating_presentation(path: str) -> bool:
    return path.startswith(("/heatingCircuits/", "/dhwCircuits/")) or path in {
        "/system/awayMode/enabled",
        "/system/silentMode/enabled",
        "/system/seasonOptimizer/mode",
        "/heatSources/additionalHeater/operationMode",
    }


def control_label(
    path: str, fallback: str, language: str, *, contract: bool = False
) -> str:
    """Short localized function name without discarding its meaning.

    ``contract``: the control comes from an RRC contract, whose name wins.
    """
    if contract and (label := rrc_contracts.name(path, language)) is not None:
        return label
    if not _heating_presentation(path):
        return fallback
    if "/temperatureLevels/" in path:
        level = path.rsplit("/", 1)[-1]
        if path.startswith("/dhwCircuits/"):
            level_labels = {
                "eco": localize(language, "Startschwelle Eco+", "Start threshold Eco+"),
                "low": localize(language, "Startschwelle Eco", "Start threshold Eco"),
                "high": localize(
                    language, "Startschwelle Komfort", "Start threshold Comfort"
                ),
            }
            if level in level_labels:
                return level_labels[level]
        elif level == "eco":
            return localize(language, "Absenktemperatur", "Setback temperature")
    for suffix, labels in reversed(tuple(_LABELS.items())):
        if path.endswith("/" + suffix):
            return localize(language, *labels)
    return fallback


def control_name(
    coordinator: BoschBuderusDataUpdateCoordinator,
    path: str,
    fallback: str,
    *,
    contract: bool = False,
) -> str:
    """The name of a control in the form of every other entity of its group.

    P16e: "Heating circuit 1 \N{EN DASH} Boost" like "Heating circuit 1
    \N{EN DASH} Boost duration"; configured room and device names stay.
    """
    if not _heating_presentation(path):
        return grouped_entity_name(coordinator, path, fallback)
    language = coordinator.hass.config.language
    name = control_label(path, fallback, language, contract=contract)
    return grouped_entity_name(coordinator, path, name)


def control_icon(
    path: str, *, numeric: bool = False, contract: bool = False
) -> str | None:
    if contract and (icon := rrc_contracts.icon(path)) is not None:
        return icon
    if not _heating_presentation(path):
        return None
    if (
        icon := circuit_controls.icon(path) or hc_controls_extra.icon(path)
    ) is not None:
        # The entities take the same icon from icons.json.
        return icon
    if path.endswith("/chargeDuration"):
        return "mdi:timer-outline"
    if numeric:
        return "mdi:thermometer"
    if path.startswith("/dhwCircuits/"):
        return "mdi:water-boiler"
    if "/awayMode/" in path:
        return "mdi:home-export-outline"
    if "/silentMode/" in path:
        return "mdi:volume-low"
    if "/seasonOptimizer/" in path:
        return "mdi:sun-snowflake"
    return "mdi:radiator"


def control_category(
    path: str, *, numeric: bool = False, contract: bool = False
) -> EntityCategory | None:
    if contract and (category := rrc_contracts.category(path)) is not None:
        return EntityCategory(category)
    if path in hybrid_controls.CONTROL_PATHS:
        return EntityCategory.CONFIG
    if variable_tariff_controls.is_control_path(path):
        # P11.6: the settings of the variable tariff of a K30/K40.
        return EntityCategory.CONFIG
    if not _heating_presentation(path):
        return (
            EntityCategory.CONFIG
            if numeric
            or system_controls_extra.is_selection_path(path)
            # R-28: the demand sensitivity of a ventilation unit.
            or ventilation_controls.is_selection_path(path)
            else None
        )
    # Keep the original controls available for automations while combined
    # climate/water-heater entities provide everyday controls on the device page.
    if path.startswith("/heatingCircuits/") and path.endswith(
        ("/manualRoomSetpoint", "/operationMode")
    ):
        return EntityCategory.CONFIG
    if path.startswith("/dhwCircuits/") and path.endswith("/operationMode"):
        return EntityCategory.CONFIG
    if path.startswith("/heatingCircuits/") and path.endswith(
        (
            "/suWiSwitchMode",
            "/boostMode",
            "/setpointOptimization",
            "/controlType",
            # L-12: the release of time program B.
            "/switchPrograms/enableB",
        )
    ):
        return EntityCategory.CONFIG
    if path.startswith("/heatingCircuits/") and path.endswith(
        "/openWindowDetection/enabled"
    ):
        return EntityCategory.CONFIG
    if numeric and not path.endswith("/manualRoomSetpoint"):
        return EntityCategory.CONFIG
    if path in {
        "/heatSources/additionalHeater/operationMode",
        "/system/seasonOptimizer/mode",
    } or path.endswith("/reduceTempOnAlarm"):
        return EntityCategory.CONFIG
    return None
