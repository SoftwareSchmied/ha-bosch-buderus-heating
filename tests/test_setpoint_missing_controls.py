"""#182: repair notices for mode-dependent heating setpoints."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    Freshness,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.pointt import Resource
from tests.ha_test_helpers import MockConfigEntry
from tests.test_discovery_recovery import Cloud, _coordinator, leaf, tree
from tests.test_p67_x149_missing_controls import _issues, _register

HC1 = "/heatingCircuits/hc1"
HC2 = "/heatingCircuits/hc2"

MANUAL = f"{HC1}/manualRoomSetpoint"
TEMPORARY = f"{HC1}/temporaryRoomSetpoint"

MODE = f"{HC1}/operationMode"


def _mode_snapshot(root, value, *, fresh=True):
    path = f"{root}/operationMode"
    return ResourceSnapshot(
        Resource(path, value=value, has_value=True),
        True,
        datetime.now(UTC),
        freshness=Freshness.FRESH if fresh else Freshness.STALE,
    )


def _setup(hass, paths, *, known):
    """Simulate controls left in the registry by a previous start."""
    entry = MockConfigEntry(domain=DOMAIN, version=3)
    entry.add_to_hass(hass)

    coordinator = _coordinator(hass, Cloud(tree()), entry=entry)

    controls = []
    for path in paths:
        key = path.strip("/").replace("/", ":")
        controls.append(_register(hass, entry, "number", f"{key}:control", name=path))

    if known:
        coordinator.discovery_recovery.plan(
            dict.fromkeys(paths, "http_404"),
            len(paths),
            0.0,
            known=paths,
        )
    else:
        coordinator._unoffered = frozenset(paths)

    return coordinator, controls


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize(
    ("path", "inactive_mode", "active_mode"),
    [
        (MANUAL, "auto", "manual"),
        (TEMPORARY, "manual", "auto"),
    ],
)
async def test_mode_dependent_notice(
    hass, freezer, known, path, inactive_mode, active_mode
):
    """Inactive setpoints are not reported as missing."""
    coordinator, controls = _setup(hass, (path,), known=known)

    snapshots = {MODE: _mode_snapshot(HC1, inactive_mode)}
    coordinator._sync_missing_controls(snapshots)

    freezer.tick(7200)
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []

    # Switch to the mode that requires the missing setpoint.
    snapshots = {MODE: _mode_snapshot(HC1, active_mode)}
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []

    freezer.tick(3599)
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []

    # The required setpoint has now been missing for one hour.
    freezer.tick(1)
    coordinator._sync_missing_controls(snapshots)

    issues = _issues(hass)
    assert len(issues) == 1
    assert (
        controls[0].entity_id in (issues[0].translation_placeholders or {})["entities"]
    )

    # Returning to the inactive mode clears the notice.
    snapshots = {MODE: _mode_snapshot(HC1, inactive_mode)}
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []


@pytest.mark.parametrize("known", [True, False])
async def test_setpoint_returns_after_mode_change(hass, freezer, known):
    """A recovered setpoint does not raise a notice."""
    coordinator, _ = _setup(hass, (MANUAL,), known=known)

    coordinator._sync_missing_controls({MODE: _mode_snapshot(HC1, "auto")})

    freezer.tick(7200)
    coordinator._sync_missing_controls({MODE: _mode_snapshot(HC1, "auto")})

    snapshots = {MODE: _mode_snapshot(HC1, "manual")}
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []

    freezer.tick(300)

    # Simulate the successful recovery of the missing resource.
    coordinator.resources[MANUAL] = leaf(MANUAL, 21.0)
    if known:
        coordinator.discovery_recovery.finish((MANUAL,), 300.0, result="ok")

    coordinator._sync_missing_controls(snapshots)

    freezer.tick(3600)
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []


def _unavailable_mode(root, value):
    path = f"{root}/operationMode"
    return ResourceSnapshot(
        Resource(path, value=value, has_value=True),
        False,
        datetime.now(UTC),
        freshness=Freshness.FRESH,
    )


# A mode read since the start keeps its value while its reads fail
# (test_failed_mode_read_keeps_the_mode); these kinds stand for a mode not
# read since the start.
_NOT_READ = ("stale", "unavailable")


def _unclear(root, kind):
    """The mode snapshots of a side whose mode is off, unknown or unread."""
    if kind is None:
        return {}
    if kind == "stale":
        return {f"{root}/operationMode": _mode_snapshot(root, "auto", fresh=False)}
    if kind == "unavailable":
        return {f"{root}/operationMode": _unavailable_mode(root, "manual")}
    return {f"{root}/operationMode": _mode_snapshot(root, kind)}


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("mode", ["off", "unknown", "stale", "unavailable", None])
async def test_off_or_unclear_mode_explains_both_setpoints(hass, freezer, known, mode):
    """Rule 1: off, an unknown mode or one that is not reported or has not
    been read since the start uses no setpoint of the circuit; nothing is
    named."""
    coordinator, _ = _setup(hass, (MANUAL, TEMPORARY), known=known)

    snapshots = _unclear(HC1, mode)
    coordinator._sync_missing_controls(snapshots)

    freezer.tick(3 * 3600)
    coordinator._sync_missing_controls(snapshots)

    assert _issues(hass) == []


@pytest.mark.parametrize("known", [True, False])
async def test_heating_circuits_are_independent(hass, freezer, known):
    """Each heating circuit follows its own operating mode."""
    manual_hc2 = f"{HC2}/manualRoomSetpoint"

    coordinator, controls = _setup(hass, (MANUAL, manual_hc2), known=known)

    snapshots = {
        MODE: _mode_snapshot(HC1, "auto"),
        f"{HC2}/operationMode": _mode_snapshot(HC2, "manual"),
    }

    coordinator._sync_missing_controls(snapshots)

    freezer.tick(3600)
    coordinator._sync_missing_controls(snapshots)

    issues = _issues(hass)
    assert len(issues) == 1

    entities = (issues[0].translation_placeholders or {})["entities"]

    assert controls[0].entity_id not in entities
    assert controls[1].entity_id in entities


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("intermediate", ["unknown", "stale", None])
async def test_mode_change_after_unknown_reading(hass, freezer, known, intermediate):
    """A temporary unknown mode must not lose the next grace period."""
    coordinator, _ = _setup(hass, (MANUAL,), known=known)

    coordinator._sync_missing_controls({MODE: _mode_snapshot(HC1, "auto")})

    freezer.tick(2700)

    if intermediate is None:
        snapshots = {}
    elif intermediate == "stale":
        snapshots = {MODE: _mode_snapshot(HC1, "auto", fresh=False)}
    else:
        snapshots = {MODE: _mode_snapshot(HC1, intermediate)}

    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []

    freezer.tick(300)

    snapshots = {MODE: _mode_snapshot(HC1, "manual")}
    coordinator._sync_missing_controls(snapshots)

    freezer.tick(3599)
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []

    freezer.tick(1)
    coordinator._sync_missing_controls(snapshots)
    assert len(_issues(hass)) == 1


@pytest.mark.parametrize("fresh", [True, False])
async def test_recovered_setpoint_still_in_discovery_list(hass, freezer, fresh):
    """K2: a setpoint read with a value since is found again, also when its
    latest read failed; the search need not find it first."""
    coordinator, _ = _setup(hass, (MANUAL,), known=True)

    snapshots = {MODE: _mode_snapshot(HC1, "manual")}
    coordinator._sync_missing_controls(snapshots)

    freezer.tick(3600)

    resource = leaf(MANUAL, 21.0)
    coordinator.resources[MANUAL] = resource

    snapshots[MANUAL] = ResourceSnapshot(
        resource,
        fresh,
        datetime.now(UTC),
        freshness=Freshness.FRESH if fresh else Freshness.STALE,
    )

    assert MANUAL in coordinator.discovery_recovery.missing_since()

    coordinator._sync_missing_controls(snapshots)

    assert _issues(hass) == []
    assert MANUAL not in coordinator.discovery_recovery.missing
    assert coordinator.discovery_recovery.recovered == 1


@pytest.mark.parametrize("known", [True, False])
async def test_crossed_heating_circuits_are_judged_separately(hass, freezer, known):
    """Each circuit's own mode decides, also when the modes are crossed."""
    hc3 = "/heatingCircuits/hc3"
    paths = (
        MANUAL,
        TEMPORARY,
        f"{HC2}/manualRoomSetpoint",
        f"{HC2}/temporaryRoomSetpoint",
        f"{hc3}/manualRoomSetpoint",
    )
    coordinator, controls = _setup(hass, paths, known=known)

    snapshots = {
        MODE: _mode_snapshot(HC1, "manual"),
        f"{HC2}/operationMode": _mode_snapshot(HC2, "auto"),
        f"{hc3}/operationMode": _mode_snapshot(hc3, "auto"),
    }
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(3600)
    coordinator._sync_missing_controls(snapshots)

    issues = _issues(hass)
    assert len(issues) == 1
    entities = (issues[0].translation_placeholders or {})["entities"]
    named = [control.entity_id in entities for control in controls]
    # hc1 manual: its manual setpoint; hc2 auto: its temporary setpoint.
    assert named == [True, False, False, True, False]

    # Only hc2 changes to manual: its manual setpoint gets its own hour,
    # hc1 stays named.
    snapshots[f"{HC2}/operationMode"] = _mode_snapshot(HC2, "manual")
    coordinator._sync_missing_controls(snapshots)
    entities = (_issues(hass)[0].translation_placeholders or {})["entities"]
    named = [control.entity_id in entities for control in controls]
    assert named == [True, False, False, False, False]

    freezer.tick(3600)
    coordinator._sync_missing_controls(snapshots)
    entities = (_issues(hass)[0].translation_placeholders or {})["entities"]
    named = [control.entity_id in entities for control in controls]
    assert named == [True, False, True, False, False]


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("after", ["off", "eco", "stale", "unavailable", None])
async def test_off_or_unknown_mode_keeps_the_grace_period(hass, freezer, known, after):
    """Rule 1 with the grace period: after auto, off or an unclear mode
    names nothing; a switch to manual names the setpoint an hour later."""
    coordinator, _ = _setup(hass, (MANUAL,), known=known)

    if after not in _NOT_READ:
        coordinator._sync_missing_controls({MODE: _mode_snapshot(HC1, "auto")})
        freezer.tick(7200)
        coordinator._sync_missing_controls({MODE: _mode_snapshot(HC1, "auto")})

    freezer.tick(300)
    snapshots = _unclear(HC1, after)
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(3 * 3600)
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []

    snapshots = {MODE: _mode_snapshot(HC1, "manual")}
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(3599)
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []

    freezer.tick(1)
    coordinator._sync_missing_controls(snapshots)
    assert len(_issues(hass)) == 1


async def test_placeholder_is_not_found_again(hass, freezer):
    """K2: only a reading with a value finds a missing part again."""
    coordinator, _ = _setup(hass, (MANUAL,), known=True)
    coordinator.resources[MANUAL] = Resource(MANUAL)

    snapshots = {MODE: _mode_snapshot(HC1, "manual")}
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(3600)
    coordinator._sync_missing_controls(snapshots)

    assert MANUAL in coordinator.discovery_recovery.missing
    assert len(_issues(hass)) == 1


# Zones -----------------------------------------------------------------

ZONE1 = "/zones/zone1/heating"
ZONE1_COOLING = "/zones/zone1/cooling"
ZONE2 = "/zones/zone2/heating"


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize(
    ("side", "leaf", "inactive_mode", "active_mode"),
    [
        (ZONE1, "manualRoomSetpoint", "auto", "manual"),
        (ZONE1, "temporaryRoomSetpoint", "manual", "auto"),
        # Rule 4: the cooling side of a zone uses a setpoint only in manual.
        (ZONE1_COOLING, "manualRoomSetpoint", "auto", "manual"),
        (ZONE1_COOLING, "manualRoomSetpoint", "off", "manual"),
    ],
)
async def test_zone_mode_dependent_notice(
    hass, freezer, known, side, leaf, inactive_mode, active_mode
):
    """A zone offers only the setpoint of its current mode."""
    path = f"{side}/{leaf}"
    coordinator, controls = _setup(hass, (path,), known=known)

    snapshots = {f"{side}/operationMode": _mode_snapshot(side, inactive_mode)}
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(7200)
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []

    snapshots = {f"{side}/operationMode": _mode_snapshot(side, active_mode)}
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(3599)
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []

    freezer.tick(1)
    coordinator._sync_missing_controls(snapshots)
    issues = _issues(hass)
    assert len(issues) == 1
    assert (
        controls[0].entity_id in (issues[0].translation_placeholders or {})["entities"]
    )

    snapshots = {f"{side}/operationMode": _mode_snapshot(side, inactive_mode)}
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []


@pytest.mark.parametrize("known", [True, False])
async def test_zones_and_their_sides_are_judged_separately(hass, freezer, known):
    """Each zone side follows its own mode; a zone explains no circuit."""
    paths = (
        f"{ZONE1}/manualRoomSetpoint",
        f"{ZONE1_COOLING}/manualRoomSetpoint",
        f"{ZONE2}/manualRoomSetpoint",
        MANUAL,
    )
    coordinator, controls = _setup(hass, paths, known=known)

    snapshots = {
        f"{ZONE1}/operationMode": _mode_snapshot(ZONE1, "manual"),
        f"{ZONE1_COOLING}/operationMode": _mode_snapshot(ZONE1_COOLING, "auto"),
        f"{ZONE2}/operationMode": _mode_snapshot(ZONE2, "auto"),
        MODE: _mode_snapshot(HC1, "manual"),
    }
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(3600)
    coordinator._sync_missing_controls(snapshots)

    issues = _issues(hass)
    assert len(issues) == 1
    entities = (issues[0].translation_placeholders or {})["entities"]
    named = [control.entity_id in entities for control in controls]
    assert named == [True, False, False, True]


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("side", [ZONE1, ZONE1_COOLING])
@pytest.mark.parametrize("after", ["off", "eco", "stale", "unavailable", None])
async def test_zone_off_or_unknown_mode_explains_the_setpoints(
    hass, freezer, known, side, after
):
    """Rule 3: each zone side in off, or with a mode that is unknown or has
    not been read since the start, uses no setpoint; manual names it an hour
    later."""
    paths = (f"{side}/manualRoomSetpoint", f"{side}/temporaryRoomSetpoint")
    mode = f"{side}/operationMode"
    coordinator, controls = _setup(hass, paths, known=known)

    if after not in _NOT_READ:
        coordinator._sync_missing_controls({mode: _mode_snapshot(side, "auto")})
    freezer.tick(300)
    snapshots = _unclear(side, after)
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(3 * 3600)
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []

    snapshots = {mode: _mode_snapshot(side, "manual")}
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(3599)
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []

    freezer.tick(1)
    coordinator._sync_missing_controls(snapshots)
    entities = (_issues(hass)[0].translation_placeholders or {})["entities"]
    assert [control.entity_id in entities for control in controls] == [True, False]


@pytest.mark.parametrize("known", [True, False])
async def test_zone_cooling_auto_explains_both_setpoints(hass, freezer, known):
    """Rule 4: the cooling side of a zone in auto uses no setpoint, while
    the heating side in auto still uses its temporary setpoint (rule 5)."""
    paths = (
        f"{ZONE1_COOLING}/manualRoomSetpoint",
        f"{ZONE1_COOLING}/temporaryRoomSetpoint",
        f"{ZONE1}/temporaryRoomSetpoint",
    )
    coordinator, controls = _setup(hass, paths, known=known)
    snapshots = {
        f"{ZONE1_COOLING}/operationMode": _mode_snapshot(ZONE1_COOLING, "auto"),
        f"{ZONE1}/operationMode": _mode_snapshot(ZONE1, "auto"),
    }
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(3600)
    coordinator._sync_missing_controls(snapshots)
    entities = (_issues(hass)[0].translation_placeholders or {})["entities"]
    assert [control.entity_id in entities for control in controls] == [
        False,
        False,
        True,
    ]


# Status of a circuit in auto (rule 2) ----------------------------------

SU_WI = f"{HC1}/currentSuWiMode"
HEAT_COOL = f"{HC1}/heatCoolMode"


def _snapshot(path, value, *, fresh=True):
    return ResourceSnapshot(
        Resource(path, value=value, has_value=True),
        True,
        datetime.now(UTC),
        freshness=Freshness.FRESH if fresh else Freshness.STALE,
    )


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize(
    ("status", "named"),
    [
        # Read for sure and not heating: idle or cooling.
        ({SU_WI: ("off", True)}, False),
        ({SU_WI: ("off", True), HEAT_COOL: ("heat", True)}, False),
        ({SU_WI: ("cooling", True), HEAT_COOL: ("cool", True)}, False),
        ({SU_WI: ("forced", True), HEAT_COOL: ("cool", True)}, False),
        # Heating (rule 5): the temporary setpoint is named.
        ({SU_WI: ("forced", True)}, True),
        ({SU_WI: ("forced", True), HEAT_COOL: ("heatCool", True)}, True),
        # Not read for sure: as before.
        ({}, True),
        ({SU_WI: ("off", False)}, True),
        ({SU_WI: ("off", True), HEAT_COOL: ("heat", False)}, True),
        ({SU_WI: ("cooling", True), HEAT_COOL: ("heat", True)}, True),
        ({SU_WI: ("summer", True)}, True),
        ({SU_WI: (None, True)}, True),
    ],
)
async def test_auto_status_explains_the_temporary_setpoint(
    hass, freezer, known, status, named
):
    """Rule 2: in auto, only a status read for sure that is not heating
    explains the temporary setpoint; the manual one stays explained."""
    coordinator, controls = _setup(hass, (TEMPORARY, MANUAL), known=known)
    snapshots = {MODE: _mode_snapshot(HC1, "auto")}
    snapshots.update(
        {
            path: _snapshot(path, value, fresh=fresh)
            for path, (value, fresh) in status.items()
        }
    )
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(3600)
    coordinator._sync_missing_controls(snapshots)

    issues = _issues(hass)
    entities = (issues[0].translation_placeholders or {})["entities"] if issues else ""
    assert [control.entity_id in entities for control in controls] == [named, False]


async def test_status_change_to_heating_starts_the_grace_period(hass, freezer):
    """Rule 2 keeps the hour: from idle to heating, the temporary setpoint is
    named an hour after the change."""
    coordinator, _ = _setup(hass, (TEMPORARY,), known=True)
    snapshots = {MODE: _mode_snapshot(HC1, "auto"), SU_WI: _snapshot(SU_WI, "off")}
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(7200)
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []

    snapshots[SU_WI] = _snapshot(SU_WI, "forced")
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(3599)
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []
    freezer.tick(1)
    coordinator._sync_missing_controls(snapshots)
    assert len(_issues(hass)) == 1


# Cooling side of a circuit (rule 4) -----------------------------------

COOLING = f"{HC1}/cooling"
COOLING_MODE = f"{COOLING}/operationMode"
COOLING_CONTROL = f"{COOLING}/controlType"
COOLING_SETPOINTS = (
    f"{COOLING}/roomTempSetpoint",
    f"{COOLING}/manualRoomSetpoint",
    f"{COOLING}/temporaryRoomSetpoint",
)


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize(
    ("mode", "control", "named"),
    [
        ("off", None, False),
        ("auto", None, False),
        ("on", None, False),
        ("On", None, False),
        ("manual", ("constant", True), False),
        ("manual", ("CONSTANT", True), False),
        ("off", ("rtcc_with_dewpoint", True), False),
        # Manual with room temperature control, or not known without it.
        ("manual", None, True),
        ("manual", ("rtcc_with_dewpoint", True), True),
        ("manual", ("constant", False), True),
        # Unknown, unread or missing cooling mode: none, as in rule 1.
        ("eco", None, False),
        ("stale", None, False),
        ("unavailable", None, False),
        (None, None, False),
    ],
)
async def test_circuit_cooling_setpoints(hass, freezer, known, mode, control, named):
    """Rule 4: the cooling setpoints of a circuit are used only in the
    cooling mode manual with room temperature control, in any season; an
    unknown, unread or missing cooling mode uses none (rule 1)."""
    coordinator, controls = _setup(hass, COOLING_SETPOINTS, known=known)
    snapshots = {MODE: _mode_snapshot(HC1, "auto"), SU_WI: _snapshot(SU_WI, "off")}
    if mode == "stale":
        snapshots[COOLING_MODE] = _mode_snapshot(COOLING, "manual", fresh=False)
    elif mode == "unavailable":
        snapshots[COOLING_MODE] = _unavailable_mode(COOLING, "manual")
    elif mode is not None:
        snapshots[COOLING_MODE] = _mode_snapshot(COOLING, mode)
    if control is not None:
        snapshots[COOLING_CONTROL] = _snapshot(
            COOLING_CONTROL, control[0], fresh=control[1]
        )
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(3600)
    coordinator._sync_missing_controls(snapshots)

    issues = _issues(hass)
    entities = (issues[0].translation_placeholders or {})["entities"] if issues else ""
    assert [control.entity_id in entities for control in controls] == [named] * 3


async def test_cooling_switch_to_manual_starts_the_grace_period(hass, freezer):
    """Rule 4 keeps the hour after the switch to manual."""
    coordinator, _ = _setup(hass, COOLING_SETPOINTS[:1], known=True)
    snapshots = {COOLING_MODE: _mode_snapshot(COOLING, "off")}
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(7200)
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []

    snapshots = {COOLING_MODE: _mode_snapshot(COOLING, "manual")}
    coordinator._sync_missing_controls(snapshots)
    freezer.tick(3599)
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []
    freezer.tick(1)
    coordinator._sync_missing_controls(snapshots)
    assert len(_issues(hass)) == 1


# A failed read of a mode read since the start (review of beta.4, finding 1)


def _failed(snapshot, category="http_500"):
    return replace(
        snapshot,
        available=False,
        freshness=Freshness.STALE,
        last_error_category=category,
    )


_SIDES = (HC1, f"{HC1}/cooling", "/zones/zone1/heating", "/zones/zone1/cooling")


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("side", _SIDES)
async def test_failed_mode_read_keeps_the_mode(hass, freezer, known, side):
    """A mode read since the start whose read fails counts as unchanged: a
    shown notice stays, and the next read of the same mode does not start
    the hour again."""
    coordinator, _ = _setup(hass, (f"{side}/manualRoomSetpoint",), known=known)
    mode = f"{side}/operationMode"
    manual = _mode_snapshot(side, "manual")
    coordinator._sync_missing_controls({mode: manual})
    freezer.tick(3600)
    coordinator._sync_missing_controls({mode: manual})
    assert len(_issues(hass)) == 1

    for failed in (
        _failed(manual),
        _failed(manual, "no_answer_requesttimeout"),
        _failed(manual, "poll_deferred"),
        replace(manual, available=False),
    ):
        coordinator._sync_missing_controls({mode: failed})
        assert len(_issues(hass)) == 1
        freezer.tick(600)
        coordinator._sync_missing_controls({mode: failed})
        assert len(_issues(hass)) == 1
        coordinator._sync_missing_controls({mode: manual})
        assert len(_issues(hass)) == 1


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("side", _SIDES)
@pytest.mark.parametrize("gone", ["http_404", "not_found", "removed"])
async def test_mode_no_longer_offered_explains(hass, freezer, known, side, gone):
    """Rule 1: a mode no longer offered (not found, or without a reading)
    uses no setpoint, also after it was read; read again in manual, the
    setpoint is named an hour later."""
    coordinator, _ = _setup(hass, (f"{side}/manualRoomSetpoint",), known=known)
    mode = f"{side}/operationMode"
    manual = _mode_snapshot(side, "manual")
    coordinator._sync_missing_controls({mode: manual})
    freezer.tick(3600)
    coordinator._sync_missing_controls({mode: manual})
    assert len(_issues(hass)) == 1

    snapshots = {} if gone == "removed" else {mode: _failed(manual, gone)}
    coordinator._sync_missing_controls(snapshots)
    assert _issues(hass) == []
    if gone == "removed":
        # Without a reading the last read is forgotten: a reading that comes
        # back without a current value is not read since the start.
        freezer.tick(300)
        coordinator._sync_missing_controls({mode: _failed(manual)})
        assert _issues(hass) == []

    freezer.tick(300)
    coordinator._sync_missing_controls({mode: manual})
    freezer.tick(3599)
    coordinator._sync_missing_controls({mode: manual})
    assert _issues(hass) == []
    freezer.tick(1)
    coordinator._sync_missing_controls({mode: manual})
    assert len(_issues(hass)) == 1


@pytest.mark.parametrize("known", [True, False])
async def test_failed_mode_read_keeps_off(hass, freezer, known):
    """A circuit read in off whose mode reads fail for hours names nothing;
    the last mode read, not the stale value, decides."""
    coordinator, _ = _setup(hass, (MANUAL, TEMPORARY), known=known)
    coordinator._sync_missing_controls({MODE: _mode_snapshot(HC1, "off")})
    failed = _failed(_mode_snapshot(HC1, "manual"))
    for _ in range(4):
        freezer.tick(3600)
        coordinator._sync_missing_controls({MODE: failed})
    assert _issues(hass) == []
