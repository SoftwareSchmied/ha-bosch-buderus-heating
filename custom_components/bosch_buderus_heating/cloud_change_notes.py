"""The "what changes" page of a cloud change (Plan 6.4; package OA-7).

``describe_cloud_change(snapshot, target_id, to_kind, facts)`` works out,
without Home Assistant and without a request, which sections the
confirmation page of a cloud change shows for one plant: from the controls
of the plant (who reads and who writes each of them, its limits and
restrictions per cloud), the devices only the app reaches, the quota level
of the Open Web API and whether the old access serves anything else. The
names of the sections depend only on the difference, never on the
direction; a list is cut to its count and at most five entity IDs.
``describe_change(start, end, facts)`` is the same for two modes (L, AL,
OL, A, O); the dialog itself comes with OA-UX2.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final

from .access_matrix import CLOUD_MODES, MODE_OPEN_WEB_API, cloud_mode
from .configuration import ConfigurationSnapshot
from .plant_access import plant_access

# The note of a plant whose new cloud published nothing within the limit of
# the command (Plan 4.5 step 10; raised by cloud_change, listed in the
# repair specs); its ID names the entry and the plant.
NO_VALUES: Final = "cloud_change_no_values"
NO_VALUES_PREFIX: Final = f"{NO_VALUES}_"


def no_values_issue_id(entry_id: str, target_id: str) -> str:
    """The ID of the note cloud_change_no_values of one plant."""
    return f"{NO_VALUES_PREFIX}{entry_id}_{target_id}"


# The sections in the order of the page (Plan 6.4).
CONTROLS_GAINED: Final = "controls_gained"
CONTROLS_BLOCKED: Final = "controls_blocked"
FEATURES_RESTRICTED: Final = "features_restricted"
CONTROLS_LIMITED: Final = "controls_limited"
CONTROLS_WITHOUT_SOURCE: Final = "controls_without_source"
CADENCE: Final = "cadence"
RECORDINGS: Final = "recordings"
DEVICES_WITHOUT_ACCESS: Final = "devices_without_access"
GATEWAYS_UNSUPPORTED: Final = "gateways_unsupported"
OLD_ACCESS_UNUSED: Final = "old_access_unused"
BUDGET: Final = "budget"
SECTIONS: Final = (
    CONTROLS_GAINED,
    CONTROLS_BLOCKED,
    FEATURES_RESTRICTED,
    CONTROLS_LIMITED,
    CONTROLS_WITHOUT_SOURCE,
    CADENCE,
    RECORDINGS,
    DEVICES_WITHOUT_ACCESS,
    GATEWAYS_UNSUPPORTED,
    OLD_ACCESS_UNUSED,
    BUDGET,
)
NAMES_SHOWN: Final = 5
LOCAL: Final = "L"
# The polling interval of a mode in minutes (Plan 4.4: 1 min -> 15 min).
CADENCE_MINUTES: Final[Mapping[str, int]] = MappingProxyType(
    {"L": 1, "AL": 1, "OL": 1, "A": 1, "O": 15}
)
# The recordings of a cloud: hourly from the app, once a day from the Open
# Web API (Plan 3.11).
RECORDINGS_BY_CLOUD: Final[Mapping[str, str]] = MappingProxyType(
    {"A": "hourly", "O": "daily"}
)


@dataclass(frozen=True, slots=True)
class Control:
    """One control of the plant: the clouds and the local access (letters A,
    O, L) that read it and those that write it, a write limit per cloud
    ("2 changes per 24 h") and a restriction per cloud (a translation key,
    for example "setpoint_manual_only" or "no_climate_off")."""

    entity_id: str
    read_by: frozenset[str]
    write_by: frozenset[str]
    limits: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))
    restrictions: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType({})
    )


@dataclass(frozen=True, slots=True)
class PlantFacts:
    """What the page needs besides the modes (module docstring)."""

    controls: tuple[Control, ...] = ()
    app_only_devices: tuple[str, ...] = ()
    quota_level: str = "normal"
    old_access_serves_more: bool = False
    gateway_supported: bool = True


@dataclass(frozen=True, slots=True)
class ChangeNote:
    """One section of the page: how many and at most five names; ``detail``
    carries the values of a section (an interval before and after, a limit
    or restriction per entity)."""

    section: str
    count: int = 0
    names: tuple[str, ...] = ()
    detail: tuple[str, ...] = ()


def _cloud(mode: str) -> str | None:
    letter = mode.removesuffix(LOCAL)
    return letter or None


def _note(
    section: str, names: Iterable[str], detail: tuple[str, ...] = ()
) -> ChangeNote:
    found = sorted(names)
    return ChangeNote(section, len(found), tuple(found[:NAMES_SHOWN]), detail)


def describe_change(start: str, end: str, facts: PlantFacts) -> tuple[ChangeNote, ...]:
    """The sections of the page for a change of the plant from mode
    ``start`` to mode ``end`` (only those that apply, in page order)."""
    before, after = _cloud(start), _cloud(end)
    seen_after = {letter for letter in (after,) if letter} | (
        {LOCAL} if end.endswith(LOCAL) else set()
    )
    notes: list[ChangeNote] = []
    writes_before = {c.entity_id for c in facts.controls if before in c.write_by}
    writes_after = {c.entity_id for c in facts.controls if after in c.write_by}
    readable_after = {c.entity_id for c in facts.controls if c.read_by & seen_after}
    candidates = (
        (CONTROLS_GAINED, writes_after - writes_before),
        (CONTROLS_BLOCKED, (writes_before - writes_after) & readable_after),
    )
    notes.extend(_note(name, found) for name, found in candidates if found)
    for section, attribute in (
        (FEATURES_RESTRICTED, "restrictions"),
        (CONTROLS_LIMITED, "limits"),
    ):
        # Only what is new or other than before (O <-> OL changes nothing).
        found = {
            c.entity_id: getattr(c, attribute)[after]
            for c in facts.controls
            if after is not None
            and c.entity_id in writes_after
            and after in getattr(c, attribute)
            and (
                c.entity_id not in writes_before
                or getattr(c, attribute).get(before or "")
                != getattr(c, attribute)[after]
            )
        }
        if found:
            detail = tuple(f"{key}: {found[key]}" for key in sorted(found))
            notes.append(_note(section, found, detail[:NAMES_SHOWN]))
    seen_before = {letter for letter in (before,) if letter} | (
        {LOCAL} if start.endswith(LOCAL) else set()
    )
    gone = {
        c.entity_id for c in facts.controls if c.read_by & seen_before
    } - readable_after
    if gone:
        notes.append(_note(CONTROLS_WITHOUT_SOURCE, gone))
    old, new = CADENCE_MINUTES.get(start), CADENCE_MINUTES.get(end)
    if old is not None and new is not None and old != new:
        notes.append(ChangeNote(CADENCE, detail=(f"{old} min", f"{new} min")))
    recordings = RECORDINGS_BY_CLOUD.get(after or "")
    if recordings is not None and RECORDINGS_BY_CLOUD.get(before or "") != recordings:
        notes.append(ChangeNote(RECORDINGS, detail=(recordings,)))
    if after == MODE_OPEN_WEB_API != before and facts.app_only_devices:
        notes.append(_note(DEVICES_WITHOUT_ACCESS, facts.app_only_devices))
    if not facts.gateway_supported:
        notes.append(ChangeNote(GATEWAYS_UNSUPPORTED, 1))
    if before is not None and before != after and not facts.old_access_serves_more:
        notes.append(ChangeNote(OLD_ACCESS_UNUSED, detail=(before,)))
    if after == MODE_OPEN_WEB_API != before and facts.quota_level != "normal":
        notes.append(ChangeNote(BUDGET, detail=(facts.quota_level,)))
    return tuple(notes)


def plant_mode(snapshot: ConfigurationSnapshot, target_id: str) -> str | None:
    """The mode of a plant now (from its plant access; None: no access)."""
    access = plant_access(snapshot).get(target_id)
    if access is None:
        return None
    kind = None
    if access.active_cloud is not None:
        binding = snapshot.bindings[access.active_cloud]
        kind = snapshot.connections[binding.connection_id].kind
        if kind not in CLOUD_MODES:
            return None
    return cloud_mode(kind, access.local is not None)


def describe_cloud_change(
    snapshot: ConfigurationSnapshot,
    target_id: str,
    to_kind: str | None,
    facts: PlantFacts,
) -> tuple[ChangeNote, ...]:
    """The sections of the page for the cloud change of one plant to the
    cloud of ``to_kind`` (None: no cloud); the local access stays."""
    start = plant_mode(snapshot, target_id)
    if start is None:
        return ()
    end = cloud_mode(to_kind, start.endswith(LOCAL))
    return () if end is None else describe_change(start, end, facts)
