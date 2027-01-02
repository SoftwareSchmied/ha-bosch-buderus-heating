"""N-04: the duration of the low-noise operation is written again at a start.

The low-noise operation of a K30/K40 heat pump has a mode
(``/system/lowNoise/mode``, a selection over the reported values) and a
duration (``/system/lowNoise/duration``, a number). Like the app, a start
(a confirmed mode other than ``inactive``, in any letter case) writes the
current duration once more right after the mode, so a gateway that resets
the duration with a new mode keeps the one set. The duration is remembered
as shown before the mode is written; after the confirmed mode it is sent
once, also when the gateway now reports another one (it reset it with the
mode), and read back; nothing is repeated. Without a writable duration with
a whole number only the mode is written. Stopping (``inactive``) writes
only the mode.

The mode is confirmed before the duration is sent: a failed duration never
reports the mode as failed. It is a notice of its own instead (a persistent
notification, one per config entry, removed by the next start whose
duration is confirmed).

Expected, untested on a real installation: whether a gateway resets the
duration with a new mode is not known.
"""

from __future__ import annotations

import logging
import math
from typing import TYPE_CHECKING, Final

from homeassistant.components import persistent_notification as pn
from homeassistant.exceptions import HomeAssistantError

from .const import DOMAIN
from .entity_resources import fresh_resource
from .i18n import localize
from .pointt import Resource
from .single_value_write import async_write_single_value
from .system_controls_extra import (
    LOW_NOISE_DURATION_POLICY,
    LOW_NOISE_MODE_POLICY,
)
from .writes import assess_control, context_of

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)

DURATION_PATH: Final = "/system/lowNoise/duration"
INACTIVE: Final = "inactive"


def starts(policy: object, mode: object) -> bool:
    """Whether a confirmed write of ``mode`` with ``policy`` starts the
    low-noise operation (any mode other than inactive)."""
    return (
        policy is LOW_NOISE_MODE_POLICY
        and isinstance(mode, str)
        and bool(mode.strip())
        and mode.strip().casefold() != INACTIVE
    )


def duration_to_send(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> Resource | None:
    """The current reading of a writable duration with a whole number, else
    None."""
    resource = fresh_resource(coordinator, DURATION_PATH)
    if resource is None or not resource.has_value:
        return None
    value = resource.value
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not math.isfinite(value)
        or not float(value).is_integer()
    ):
        return None
    assessment = assess_control(resource, context_of(coordinator))
    if not assessment.eligible or assessment.policy is not LOW_NOISE_DURATION_POLICY:
        return None
    return resource


def notification_id(entry_id: str) -> str:
    """The notice of a duration not written again; no gateway identifier."""
    return f"{DOMAIN}_low_noise_duration_{entry_id}"


def remembered_duration(
    coordinator: BoschBuderusDataUpdateCoordinator, policy: object, mode: object
) -> Resource | None:
    """Before the mode is written: the duration a start writes again after
    it, as shown now; None for a stop or without a usable duration."""
    if not starts(policy, mode):
        return None
    return duration_to_send(coordinator)


async def async_after_mode(
    coordinator: BoschBuderusDataUpdateCoordinator, duration: Resource | None
) -> None:
    """After a confirmed start: write the remembered duration once more.

    A gateway that reports another duration now reset it with the mode: the
    remembered one is sent all the same. A failure is a notice of its own;
    the confirmed mode stays a success."""
    if duration is None:
        return
    value = duration.value
    assert isinstance(value, int | float)
    wire = int(value)
    try:
        await async_write_single_value(
            coordinator,
            duration,
            wire,
            lambda reading: (
                isinstance(reading.value, int | float)
                and not isinstance(reading.value, bool)
                and reading.value == wire
            ),
            changed_allowed=True,
        )
    except HomeAssistantError:
        _LOGGER.debug("The low-noise duration was not written again", exc_info=True)
        _show_notice(coordinator)
        return
    if (entry := coordinator.config_entry) is not None:
        pn.async_dismiss(coordinator.hass, notification_id(entry.entry_id))


def _show_notice(coordinator: BoschBuderusDataUpdateCoordinator) -> None:
    """The notice of a started low-noise operation whose duration was not
    confirmed."""
    entry = coordinator.config_entry
    if entry is None:
        return
    hass = coordinator.hass
    language = hass.config.language
    pn.async_create(
        hass,
        localize(
            language,
            "Der leise Betrieb ist eingeschaltet. Seine Dauer konnte danach "
            "nicht noch einmal gespeichert werden; prüfe die Dauer und stelle "
            "sie bei Bedarf neu ein.",
            "The low-noise operation is on. Its duration could not be saved "
            "again afterwards; check the duration and set it again if needed.",
        ),
        localize(
            language,
            "Leiser Betrieb: Dauer nicht gespeichert",
            "Low-noise operation: duration not saved",
        ),
        notification_id(entry.entry_id),
    )
