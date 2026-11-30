"""RRC 2.0 contract of the hybrid low-noise mode (P11.11).

Only the structure ``/heatSources/hybrid/lowNoise/shortcut``; see
``hybrid_low_noise``. It is read with the controls (every few minutes) and
written as a whole by the entities of ``rrc_hybrid_entities`` only, never as
a scalar control. Discovery reads it only on a hybrid
(``hybrid_low_noise.probe_paths``). Expected, untested on a real
installation.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from . import hybrid_low_noise
from .poll_group import PollGroup
from .rrc_contract_base import RrcContract

LOW_NOISE: Final = hybrid_low_noise.PATTERN
# A structure written only by the entities of this package.
STRUCTURED: Final = "rrc_structured_write"

CONTRACT = RrcContract(
    name="hybrid_low_noise",
    blocked=MappingProxyType({LOW_NOISE: STRUCTURED}),
    poll_groups=MappingProxyType({LOW_NOISE: PollGroup.CONTROL}),
    # Its generic sensor, which ``understood`` brings, stays a disabled
    # diagnostic one; the entities of the package show the mode.
    read_only_mirrors=(LOW_NOISE,),
    understood=(LOW_NOISE,),
    diagnostics=hybrid_low_noise.diagnostics,
)
