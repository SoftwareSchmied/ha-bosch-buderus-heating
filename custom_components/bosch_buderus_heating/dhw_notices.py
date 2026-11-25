"""Notices after confirmed hot water changes (P09.9).

A persistent Home Assistant notification, shown only after a change made in
Home Assistant was confirmed by reading it back, never for a reading alone,
a refused or an unconfirmed change, or a change made elsewhere:

- Risk of scalding: a hot water temperature above 60 °C was saved (a hot
  water level, the extra hot water temperature or the current setpoint;
  on a room controller its hot water temperature). The value is kept as
  set; the notice only informs.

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
    from .coordinator import BoschBuderusDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

# P09.9: above this hot water temperature (°C) the notice is shown.
SCALD_LIMIT_C: Final = 60.0
_SCALD_PATH: Final = re.compile(
    r"^/dhwCircuits/(dhw[0-9]+)/(?:temperatureLevels/(?:high|low|eco)"
    r"|singleChargeSetpoint|currentSetpoint)$"
)


def scald_notification_id(entry_id: str, circuit: str) -> str:
    return f"{DOMAIN}_dhw_scald_{entry_id}_{circuit}"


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
        message = localize(
            language,
            "Warmwasser über 60 °C kann an der Zapfstelle zu Verbrühungen "
            "führen. Der Wert {value} wurde gespeichert.",
            "Hot water above 60 °C can cause scalding at the tap. "
            "The value {value} has been saved.",
        )
        pn.async_create(
            hass,
            message.format(value=f"{celsius:g} °C"),
            localize(language, "Verbrühungsgefahr", "Risk of scalding"),
            scald_notification_id(entry.entry_id, match[1]),
        )
