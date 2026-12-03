"""P71 (#150): at most one update pass of new local readings per five seconds.

A local access publishes after every single read, and every reading that
became current or changed used to start an update pass of all entities of
the plant at once. During a start, with many readings arriving one by one,
that kept a small machine busy. The first change after a quiet spell still
starts its pass at once (leading edge); changes that follow within the
spacing are gathered, their paths joined, and refresh together in one pass
when the spacing has passed (trailing pass), so none is lost. A pass that
lets every entity look again (``None``: a changed fault list, option, local
access, write state or state of the cloud) is never held back and takes the
gathered paths along.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import Final

from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_call_later

from .connection_runtime import RepeatedFailure
from .update_load import update_load

_LOGGER = logging.getLogger(__name__)

#: Seconds between two update passes of local readings.
LOCAL_PASS_SPACING: Final = 5.0


class LocalPassPacer:
    """Runs ``run(paths)`` for changed local readings, paced (see above)."""

    def __init__(
        self,
        hass: HomeAssistant | None,
        run: Callable[[frozenset[str] | None], None],
        *,
        spacing: float = LOCAL_PASS_SPACING,
    ) -> None:
        self._hass = hass
        self._run = run
        self.spacing = spacing
        # Loop time of the last pass started here; None before the first.
        self._last: float | None = None
        # The paths gathered for the trailing pass, while one is due.
        self._gathered: set[str] = set()
        self._timer: CALLBACK_TYPE | None = None
        self._failure = RepeatedFailure(
            _LOGGER, "A combined update of local readings failed"
        )

    @property
    def waiting(self) -> bool:
        """A trailing pass is due."""
        return self._timer is not None

    @callback
    def changed(self, paths: frozenset[str] | None) -> None:
        """New local readings: ``paths`` changed, ``None`` every entity."""
        if paths is None:
            # Every entity looks again: the gathered paths need no pass.
            self.cancel()
            self._start(None)
            return
        if self._timer is not None:
            self._gather(paths)
            return
        if self.spacing <= 0:
            self._start(paths)
            return
        now = self._now()
        if self._last is None or now - self._last >= self.spacing:
            self._start(paths)
            return
        self._gather(paths)
        self._timer = self._schedule(self._last + self.spacing - now)

    @callback
    def cancel(self) -> None:
        """No trailing pass any more (the view ends, or a full pass runs)."""
        if self._timer is not None:
            self._timer()
            self._timer = None
        self._gathered.clear()

    def _gather(self, paths: frozenset[str]) -> None:
        self._gathered |= paths
        if self._hass is not None and (load := update_load(self._hass)) is not None:
            load.local_updates_combined += 1

    def _start(self, paths: frozenset[str] | None) -> None:
        if self.spacing > 0:
            self._last = self._now()
        self._run(paths)

    def _now(self) -> float:
        assert self._hass is not None
        return self._hass.loop.time()

    def _schedule(self, delay: float) -> CALLBACK_TYPE:
        assert self._hass is not None
        return async_call_later(self._hass, max(0.0, delay), self._due)

    @callback
    def _due(self, _now: datetime | None = None) -> None:
        """The trailing pass with every gathered path."""
        self._timer = None
        paths = frozenset(self._gathered)
        self._gathered.clear()
        if not paths:
            return
        if self._hass is not None and (load := update_load(self._hass)) is not None:
            load.local_combined_passes += 1
        try:
            self._start(paths)
        except Exception as error:
            # C61: once with the error class only; later readings go on.
            self._failure.failed(error)
        else:
            self._failure.succeeded()
