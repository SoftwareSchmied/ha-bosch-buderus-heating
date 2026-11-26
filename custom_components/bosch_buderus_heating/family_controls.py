"""P17: the controls that apply only to one device family or bus.

A policy here is chosen in ``writes.assess_control`` after the RRC contracts
and before the generic policies, and only when the write context
(``ControlContext``: ``family`` from the reported device type, ``bus`` from
``/system/bus``) matches its rule. Without a family and a bus nothing here
applies, and every path keeps its generic policy (``_policy_for_path`` stays
a function of the path alone).

Pure data without Home Assistant imports, like ``write_policies``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache
from typing import Final

from .write_policies import ControlContext, EnumWritePolicy, NumberWritePolicy

type FamilyPolicy = EnumWritePolicy | NumberWritePolicy


@dataclass(frozen=True, slots=True)
class FamilyRule:
    """A policy and the families (and buses) it applies to.

    ``buses`` None: any bus of these families.
    """

    policy: FamilyPolicy
    families: frozenset[str]
    buses: frozenset[str] | None = None

    def applies(self, family: str | None, bus: str | None) -> bool:
        return family in self.families and (self.buses is None or bus in self.buses)


# The rules in the order they are tried; the entries of P17 add theirs.
RULES: Final[tuple[FamilyRule, ...]] = ()


def policy_for(path: str, context: ControlContext | None) -> FamilyPolicy | None:
    """The family policy of a path in this context, or None."""
    if context is None or (context.family is None and context.bus is None):
        return None
    return _policy_for(path, context.family, context.bus)


@lru_cache(maxsize=4096)
def _policy_for(path: str, family: str | None, bus: str | None) -> FamilyPolicy | None:
    for rule in RULES:
        if rule.applies(family, bus) and re.fullmatch(rule.policy.path_pattern, path):
            return rule.policy
    return None


def owns(policy: object) -> bool:
    """Whether a policy is one of the family policies."""
    return any(rule.policy is policy for rule in RULES)
