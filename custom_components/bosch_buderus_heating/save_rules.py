"""The rules of a save, as a table (Plan 3.18, 4.6 INV-03; RESERVE.md 2).

Loading stays tolerant: an entry that breaks a rule (two active clouds of
one plant after going back to an older version or restoring a backup) loads,
``plant_access`` lets the senior kind serve and a note names it; nothing is
stored on loading (INV-18). A save refuses only a change that breaks a rule
anew (the relative rule): a violation the stored entry already has does not
block any other change, and the change that resolves it (``cloud_change``)
is one save. New entries and switching an access or a binding on go through
the same check.

``SAVE_RULES``: each rule with its error code and what breaks it; the backup
access adds its rules here (RESERVE.md 2, RS-1 to RS-6). ``checked_save``
is what ``ConfigurationManagement._save`` stores and ``checked_new_entry``
what the setup flow creates: the projection for the released versions
(storage_compat), the check of the loader and these rules.

No Home Assistant import (rule R-15, like plant_access.py): the model check
of the configuration (MOD-01) runs it as it is.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Hashable, Mapping
from dataclasses import dataclass
from typing import Final

from .configuration import (
    ConfigurationError,
    ConfigurationSnapshot,
    JsonObject,
    load_configuration,
)
from .plant_access import TWO_CLOUDS, PlantAccess, plant_access
from .storage_compat import project_entry

type Violations = frozenset[Hashable]


@dataclass(frozen=True, slots=True)
class SaveRule:
    """One rule of a save: ``code`` is the error of a save that breaks it
    anew; ``violations`` what breaks it in a stored configuration (a save
    may keep each of them, never add one)."""

    code: str
    violations: Callable[[ConfigurationSnapshot, Mapping[str, PlantAccess]], Violations]


def competing_clouds(
    snapshot: ConfigurationSnapshot, accesses: Mapping[str, PlantAccess]
) -> Violations:
    """INV-03: per plant with two active clouds, each competing binding (the
    one that serves and those that rest because of it)."""
    del snapshot  # the plant accesses say it all
    return frozenset(
        (target_id, binding_id)
        for target_id, access in accesses.items()
        if access.conflict and access.active_cloud is not None
        for binding_id in (
            access.active_cloud,
            *(item.binding_id for item in access.dormant if item.reason == "conflict"),
        )
    )


SAVE_RULES: Final[tuple[SaveRule, ...]] = (SaveRule(TWO_CLOUDS, competing_clouds),)
# The error codes of the rules: a dialog names the broken rule as the reason
# it stops (RV-OA-3 K-7), every other refusal of a save as a changed
# configuration.
SAVE_RULE_CODES: Final = frozenset(rule.code for rule in SAVE_RULES)
# G1 of the cloud change (Plan 4.5): no plant may keep no access at all. Not a
# rule of the save: the command checks it before it saves
# (access_commands.plan_cloud_change); a dialog names it like a broken rule.
NO_ACCESS_LEFT: Final = "cloud_change_no_access_left"
COMMAND_CODES: Final = frozenset({NO_ACCESS_LEFT})


def refusal_reason(error: BaseException, known: Collection[str] = ()) -> str:
    """The reason a dialog stops with for a refused command: the code of a
    save rule it broke, of a check of the command (COMMAND_CODES) or one of
    ``known`` (the dialog's own codes), any other refusal as a changed
    configuration (RV-OA-3 K-7, RV-OA-4b K-6)."""
    reason = str(error)
    if isinstance(error, ConfigurationError) and (
        reason in SAVE_RULE_CODES or reason in COMMAND_CODES or reason in known
    ):
        return reason
    return "configuration_changed"


def broken_rule(
    before: ConfigurationSnapshot | None, after: ConfigurationSnapshot
) -> str | None:
    """The code of the first rule ``after`` breaks anew compared with
    ``before`` (None for a new entry: every violation is new); None when
    it breaks none anew."""
    old = plant_access(before) if before is not None else None
    new = plant_access(after)
    for rule in SAVE_RULES:
        known: Violations = (
            frozenset()
            if before is None or old is None
            else rule.violations(before, old)
        )
        if rule.violations(after, new) - known:
            return rule.code
    return None


def checked_save(
    before: ConfigurationSnapshot,
    data: JsonObject,
    options: JsonObject,
    minor_version: int,
) -> tuple[ConfigurationSnapshot, int]:
    """What a save of ``before`` stores for the asked change, with the minor
    version to store; ``ConfigurationError`` before anything is stored."""
    data, options, minor = project_entry(before, data, options, minor_version)
    snapshot = load_configuration(before.owner_id, data, options, minor_version=minor)
    if (code := broken_rule(before, snapshot)) is not None:
        raise ConfigurationError(code)
    return snapshot, minor


def checked_new_entry(
    owner_id: str, data: JsonObject, options: JsonObject, minor_version: int
) -> tuple[JsonObject, JsonObject, int]:
    """What the setup flow stores for a new entry: the same projection,
    check and rules as every save (Plan 3.18)."""
    data, options, minor = project_entry(None, data, options, minor_version)
    snapshot = load_configuration(owner_id, data, options, minor_version=minor)
    if (code := broken_rule(None, snapshot)) is not None:
        raise ConfigurationError(code)
    return snapshot.to_data(), snapshot.to_options(), minor
