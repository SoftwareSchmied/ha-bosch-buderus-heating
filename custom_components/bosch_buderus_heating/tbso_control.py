"""A new operating mode while the SmartGrid tariff optimisation is on (R-30).

Like the apps: when a write of the operating mode of a heating circuit on an
iCom gateway finds the tariff optimisation on (``TariffOptimisationActive``,
read live with the guards of the write), the optimisation is switched off
first with the advertised ``off`` value and read back; only when that is
confirmed is the operating mode written, once. A persistent notification
says that SmartGrid is off now. When the optimisation cannot be switched off
(not writable, no ``off`` value, refused, not confirmed), the operating mode
is not written. The setpoints keep their own rule (``tbso_hours.status_known``).
German and English stay here, the other languages in ``i18n/<code>.json``.
Expected, untested on a real installation.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from homeassistant.components import persistent_notification as pn

from .const import DOMAIN
from .coordinator import Freshness
from .i18n import localize
from .tbso_policy import PATH, SWITCH_POLICY, switches_off_first, wire_value
from .variable_tariff import TariffOptimisationActive
from .writes import assess_control, context_of

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)


def notification_id(entry_id: str) -> str:
    """One notice per config entry; no gateway identifier."""
    return f"{DOMAIN}_tbso_switched_off_{entry_id}"


async def async_write_switching_off[T](
    coordinator: BoschBuderusDataUpdateCoordinator,
    path: str,
    write: Callable[[], Awaitable[T]],
) -> T:
    """Run ``write``; when it finds the optimisation on for a new operating
    mode, switch the optimisation off first and run ``write`` once more.
    Every other write, and a mode that cannot switch it off, keeps the
    refusal."""
    try:
        return await write()
    except TariffOptimisationActive:
        if not switches_off_first(path):
            raise
        off = _off_value(coordinator)
        if off is None:
            raise
    # The mode was not sent: the optimisation goes off first, read back.
    await coordinator.async_write_control(PATH, off, SWITCH_POLICY)
    _notify(coordinator)
    return await write()


def _off_value(coordinator: BoschBuderusDataUpdateCoordinator) -> str | None:
    """The advertised ``off`` of a current, writable reading of the switch."""
    snapshot = coordinator.display_snapshot(PATH)
    if (
        snapshot is None
        or not snapshot.available
        or snapshot.freshness is Freshness.STALE
        or snapshot.resource.path != PATH
    ):
        return None
    resource = snapshot.resource
    assessment = assess_control(resource, context_of(coordinator))
    if not assessment.eligible or assessment.policy is not SWITCH_POLICY:
        return None
    return wire_value(resource, on=False)


def _notify(coordinator: BoschBuderusDataUpdateCoordinator) -> None:
    """The notice that SmartGrid is off now; never turns the change into a
    failure."""
    try:
        entry = coordinator.config_entry
        if entry is None:
            return
        hass = coordinator.hass
        language = hass.config.language
        pn.async_create(
            hass,
            localize(
                language,
                "Für die neue Betriebsart wurde SmartGrid (die Tarifoptimierung) "
                "ausgeschaltet, wie es auch die App tut. Schalte es wieder ein, "
                "wenn du es weiter nutzen möchtest.",
                "SmartGrid (the tariff optimization) was switched off for the "
                "new operating mode, as the app does as well. Switch it on "
                "again if you want to keep using it.",
            ),
            localize(language, "SmartGrid ausgeschaltet", "SmartGrid switched off"),
            notification_id(entry.entry_id),
        )
    except Exception:
        _LOGGER.debug("The SmartGrid notice could not be shown", exc_info=True)
