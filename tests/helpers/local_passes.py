"""P71: fakes of the K40 coordinator whose local passes run at once."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from typing import Any
from unittest.mock import patch


def immediate_local_passes(fake: Any) -> Any:
    """Give ``fake`` the pacer of P71 without spacing: every change of local
    readings starts its pass at once, as before P71."""
    from custom_components.bosch_buderus_heating.local_pacing import LocalPassPacer
    from custom_components.bosch_buderus_heating.managed_pointt import (
        ManagedPointTCoordinator,
    )

    fake._local_passes = LocalPassPacer(
        None,
        lambda paths: ManagedPointTCoordinator._local_pass(fake, paths),
        spacing=0.0,
    )
    return fake


def passes_at_once(coordinator: Any) -> Any:
    """A real K40 coordinator whose passes of local readings run at once, for
    tests about what a pass does (the pacing has tests of its own)."""
    coordinator._local_passes.spacing = 0.0
    return coordinator


@contextmanager
def every_pass_at_once() -> Iterator[None]:
    """P82: each K40 coordinator made meanwhile runs its passes of local
    readings at once, as ``passes_at_once`` does for one, instead of the
    paced pass up to five seconds of real time later. For tests about what
    a pass shows; the pacing has tests of its own
    (``tests/test_p71_local_pacing.py``, ``tests/test_p76_local_plant_pacing.py``)."""
    from custom_components.bosch_buderus_heating import managed_pointt

    paced = managed_pointt.LocalPassPacer
    with patch.object(managed_pointt, "LocalPassPacer", partial(paced, spacing=0.0)):
        yield
