"""Flow mixin: the dialog step of each kind of access (Plan 3.4).

The registry row of a kind names its steps (``credential_step``,
``reauth_step``); a flow class that has the step as ``async_step_<name>``
reaches it through ``access_step``. No Home Assistant import.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Literal

from .access_types import access_type

type StepPurpose = Literal["credential", "reauth"]


class AccessSteps[ResultT]:
    """Maps a kind of access to the step of this flow for a purpose; ResultT
    is the result type of the flow's steps."""

    def access_step(
        self, kind: str, purpose: StepPurpose
    ) -> Callable[[], Awaitable[ResultT]] | None:
        """The step of this flow for a kind and purpose; None when the kind
        names none, is not offered (dark, Plan 7.1) or this flow does not
        have it."""
        access = access_type(kind)
        if access is None or not access.offered:
            return None
        name = access.credential_step if purpose == "credential" else access.reauth_step
        step = getattr(self, f"async_step_{name}", None) if name else None
        return step if callable(step) else None
