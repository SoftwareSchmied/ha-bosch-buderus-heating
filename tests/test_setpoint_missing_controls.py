"""#182: repair notices for mode-dependent heating setpoints."""

from __future__ import annotations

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


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("mode", ["unknown", "stale", None])
async def test_unknown_mode_does_not_hide_missing_control(hass, freezer, known, mode):
    """Only a confirmed operating mode explains a missing setpoint."""
    coordinator, _ = _setup(hass, (MANUAL,), known=known)

    if mode is None:
        snapshots = {}
    elif mode == "stale":
        snapshots = {MODE: _mode_snapshot(HC1, "auto", fresh=False)}
    else:
        snapshots = {MODE: _mode_snapshot(HC1, mode)}

    coordinator._sync_missing_controls(snapshots)

    freezer.tick(3600)
    coordinator._sync_missing_controls(snapshots)

    assert len(_issues(hass)) == 1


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
    """A fresh reading takes precedence over a pending discovery gap."""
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

    if fresh:
        assert _issues(hass) == []
    else:
        assert len(_issues(hass)) == 1
