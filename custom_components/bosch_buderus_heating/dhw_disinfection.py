"""L-13: the thermal disinfection mode of a hot water circuit as a selection.

``/dhwCircuits/dhwN/tdMode`` is a reading on most plants. Where the gateway
reports it as writable with at least two values (the current one among them),
a selection over exactly these values joins the reading, disabled by default
(safety: the disinfection protects the hot water against germs such as
Legionella). Nothing is offered that the gateway does not list. Each change
is read fresh, sent once, read back and never repeated on its own. After a
confirmed switch-off the Legionella notice of ``dhw_notices`` is shown;
switching it on again removes it. The reading stays as it is.

Pure data without Home Assistant imports. Expected, untested on a real
installation.
"""

from __future__ import annotations

import re
from typing import Final

from .write_policies import EnumWritePolicy

TD_MODE_PATTERN: Final = r"^/dhwCircuits/dhw[0-9]+/tdMode$"
TD_MODE_PATH: Final = re.compile(TD_MODE_PATTERN)
TRANSLATION_KEY: Final = "hot_water_disinfection_mode"
# The order of the options when the gateway lists these values.
PREFERRED_OPTIONS: Final = ("on", "off")

TD_MODE_POLICY: Final = EnumWritePolicy(
    TD_MODE_PATTERN,
    frozenset({"stringValue"}),
    frozenset(),
    enabled_by_default=False,
    min_options=2,
    current_required=True,
    ignored_options=frozenset({""}),
)
ENUM_POLICIES: Final = (TD_MODE_POLICY,)


def selection_key(policy: object) -> str | None:
    """The translation key of the selection, else None."""
    return TRANSLATION_KEY if policy is TD_MODE_POLICY else None
