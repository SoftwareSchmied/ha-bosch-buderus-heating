"""N-04: the duration of the low-noise operation is written again at a start.

The low-noise operation of a K30/K40 heat pump has a mode
(``/system/lowNoise/mode``, a selection over the reported values) and a
duration (``/system/lowNoise/duration``, a number). Like the app, a start
(a confirmed mode other than ``inactive``, in any letter case) writes the
current duration once more right after the mode, so a gateway that resets
the duration with a new mode keeps the one set. The duration is read fresh
first and must still be the one shown, is sent once and read back; nothing
is repeated. Without a writable duration with a whole number only the mode
is written. Stopping (``inactive``) writes only the mode.

Expected, untested on a real installation: whether a gateway resets the
duration with a new mode is not known.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Final

from .entity_resources import fresh_resource
from .pointt import Resource
from .single_value_write import async_write_single_value
from .system_controls_extra import (
    LOW_NOISE_DURATION_POLICY,
    LOW_NOISE_MODE_POLICY,
)
from .writes import assess_control, context_of

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator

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


async def async_after_mode(
    coordinator: BoschBuderusDataUpdateCoordinator, policy: object, mode: object
) -> None:
    """After a confirmed start: write the current duration once more."""
    if not starts(policy, mode):
        return
    duration = duration_to_send(coordinator)
    if duration is None:
        return
    value = duration.value
    assert isinstance(value, int | float)
    wire = int(value)
    await async_write_single_value(
        coordinator,
        duration,
        wire,
        lambda reading: (
            isinstance(reading.value, int | float)
            and not isinstance(reading.value, bool)
            and reading.value == wire
        ),
    )
