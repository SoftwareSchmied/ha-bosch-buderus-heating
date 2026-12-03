"""P71: fakes of the K40 coordinator whose local passes run at once."""

from __future__ import annotations

from typing import Any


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
