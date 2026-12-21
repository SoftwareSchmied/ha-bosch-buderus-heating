"""Notices after confirmed hot water changes (P09.6, P09.9).

Two persistent Home Assistant notifications, each shown only after a change
made in Home Assistant was confirmed by reading it back, never for a
reading alone, a refused or an unconfirmed change, or a change made
elsewhere:

- Risk of scalding: a hot water temperature above 60 °C was saved. F-02:
  every writable hot water temperature counts: a hot water level of any
  name (also the levels "on" and "off" of an EMS1 system and on a room
  controller its hot water temperature), a hot water level of a CAN system
  (``dhwSpLevels``), the extra hot water temperature, the current setpoint,
  the temperature of the manual mode of an electric water heater (WDDW2) and
  the target of a Bacon water heater. The value is kept as set; the notice
  only informs. It names the value in the temperature unit of the
  installation, rounded (0.5 °C, 1 °F).
- Thermal disinfection switched off (room controllers, and L-13 the
  disinfection mode ``tdMode`` where the gateway lets it be changed): the
  disinfection protects the hot water against germs such as Legionella.
  Switching it on again removes the notice.

Each notice has one ID per config entry and hot water circuit, so a new one
replaces the last instead of piling up; the ID holds no gateway identifier.
German and English stay here, the other languages in ``i18n/<code>.json``.
"""

from __future__ import annotations

import logging
import math
import re
from typing import TYPE_CHECKING, Final

from homeassistant.components import persistent_notification as pn
from homeassistant.const import UnitOfTemperature
from homeassistant.util.unit_conversion import TemperatureConverter

from .const import DOMAIN
from .i18n import localize
from .pointt import Resource
from .unit_contracts import TEMPERATURE_UNITS

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

    from .coordinator import BoschBuderusDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

# P09.9: above this hot water temperature (°C) the notice is shown.
SCALD_LIMIT_C: Final = 60.0
_SCALD_PATH: Final = re.compile(
    r"^/dhwCircuits/(dhw[0-9]+)/(?:temperatureLevels/[^/]+|dhwSpLevels/[^/]+"
    r"|singleChargeSetpoint|currentSetpoint|manual[sS]etpoint)$"
)
_DISINFECTION_PATH: Final = re.compile(
    r"^/dhwCircuits/(dhw[0-9]+)/thermalDisinfect/state$"
)
# L-13: the disinfection mode, on every gateway that lets it be changed.
_TD_MODE_PATH: Final = re.compile(r"^/dhwCircuits/(dhw[0-9]+)/tdMode$")
_OFF: Final = "off"
_ON: Final = "on"


def scald_notification_id(entry_id: str, circuit: str) -> str:
    return f"{DOMAIN}_dhw_scald_{entry_id}_{circuit}"


def disinfection_notification_id(entry_id: str, circuit: str) -> str:
    return f"{DOMAIN}_dhw_disinfection_{entry_id}_{circuit}"


def _shown(hass: HomeAssistant, value: float) -> str:
    """X94: a temperature in °C as Home Assistant shows it, in the unit of
    the installation and rounded (0.5 °C, 1 °F)."""
    unit = hass.config.units.temperature_unit
    converted = TemperatureConverter.convert(value, UnitOfTemperature.CELSIUS, unit)
    step = 1.0 if unit == UnitOfTemperature.FAHRENHEIT else 0.5
    rounded = round(converted / step) * step
    return f"{rounded:g} {unit}"


def show_scald_notice(hass: HomeAssistant, celsius: float, notification: str) -> None:
    """The notice about the risk of scalding after a confirmed change to
    ``celsius`` (above the limit), under the ID ``notification``."""
    language = hass.config.language
    message = localize(
        language,
        "Warmwasser über 60 °C kann an der Zapfstelle zu Verbrühungen "
        "führen. Der Wert {value} wurde gespeichert.",
        "Hot water above 60 °C can cause scalding at the tap. "
        "The value {value} has been saved.",
    )
    pn.async_create(
        hass,
        message.format(value=_shown(hass, celsius)),
        localize(language, "Verbrühungsgefahr", "Risk of scalding"),
        notification,
    )


def after_confirmed_appliance_target(
    hass: HomeAssistant, entry_id: str, appliance: str, celsius: float
) -> None:
    """F-02: the notice after a confirmed target of a hot water appliance of
    its own (a Bacon water heater), in °C; ``appliance`` is a key without
    an identifier (its entity's key). Never turns the change into a
    failure."""
    try:
        if math.isfinite(celsius) and celsius > SCALD_LIMIT_C:
            show_scald_notice(hass, celsius, scald_notification_id(entry_id, appliance))
    except Exception:
        _LOGGER.debug("A hot water notice could not be shown", exc_info=True)


def _celsius(value: object, unit: str | None) -> float | None:
    """A temperature in °C, None for anything else."""
    native = TEMPERATURE_UNITS.get(unit or "")
    if (
        native is None
        or isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
    ):
        return None
    return TemperatureConverter.convert(float(value), native, UnitOfTemperature.CELSIUS)


def after_confirmed_write(
    coordinator: BoschBuderusDataUpdateCoordinator,
    path: str,
    requested: object,
    confirmed: Resource,
) -> None:
    """Show or remove a notice for a confirmed change of ``path``.

    ``requested``: the value written; ``confirmed``: the reading that
    confirmed it. The change is confirmed already: nothing here may turn it
    into a failure.
    """
    try:
        _after_confirmed_write(coordinator, path, requested, confirmed)
    except Exception:
        _LOGGER.debug("A hot water notice could not be shown", exc_info=True)


def _after_confirmed_write(
    coordinator: BoschBuderusDataUpdateCoordinator,
    path: str,
    requested: object,
    confirmed: Resource,
) -> None:
    hass = coordinator.hass
    entry = coordinator.config_entry
    if entry is None:
        return
    language = hass.config.language
    if (match := _SCALD_PATH.fullmatch(path)) is not None:
        celsius = _celsius(requested, confirmed.metadata.unit)
        if celsius is None or celsius <= SCALD_LIMIT_C:
            return
        show_scald_notice(
            hass, celsius, scald_notification_id(entry.entry_id, match[1])
        )
        return
    if (match := _TD_MODE_PATH.fullmatch(path)) is not None:
        # L-13: a reported code in any letter case.
        state = requested.strip().casefold() if isinstance(requested, str) else None
    else:
        match = _DISINFECTION_PATH.fullmatch(path)
        if match is None or not coordinator.control_context().rrc_plant:
            return
        state = requested if isinstance(requested, str) else None
    notification = disinfection_notification_id(entry.entry_id, match[1])
    if state == _ON:
        pn.async_dismiss(hass, notification)
        return
    if state != _OFF:
        return
    pn.async_create(
        hass,
        localize(
            language,
            "Die thermische Desinfektion verhindert, dass sich im Warmwasser "
            "Keime wie Legionellen vermehren. Sie ist jetzt ausgeschaltet; "
            "schalte sie wieder ein, falls das nicht beabsichtigt war.",
            "Thermal disinfection prevents the growth of germs such as "
            "Legionella in the hot water. It is now off; switch it on again "
            "if this was not intended.",
        ),
        localize(
            language,
            "Thermische Desinfektion ausgeschaltet",
            "Thermal disinfection switched off",
        ),
        notification,
    )
