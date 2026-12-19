"""#182: mode-dependent missing controls with simulated gateway responses."""

from __future__ import annotations

import asyncio

import pytest

from custom_components.bosch_buderus_heating import (
    coordinator as coordinator_module,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_discovery_recovery import (
    Cloud,
    _coordinator,
    _inventory,
    clock,
    container,
    tree,
)
from tests.test_manual_setpoint_recovery import setpoint
from tests.test_p67_x149_missing_controls import (
    _issues,
    _register,
    _step,
)

__all__ = ["clock"]

ROOT = "/heatingCircuits"
HC1 = f"{ROOT}/hc1"

MODE = f"{HC1}/operationMode"
MANUAL = f"{HC1}/manualRoomSetpoint"
TEMPORARY = f"{HC1}/temporaryRoomSetpoint"


def _mode(value: str) -> Resource:
    return Resource(
        MODE,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("auto", "manual"),
            writable=True,
        ),
    )


def _tree(mode: str) -> dict[str, Resource]:
    resources = tree()
    resources[ROOT] = container(ROOT, HC1)
    resources[HC1] = container(HC1, MODE, MANUAL, TEMPORARY)
    resources[MODE] = _mode(mode)
    resources[MANUAL] = setpoint(MANUAL)
    resources[TEMPORARY] = setpoint(TEMPORARY)
    return resources


async def _start(hass, target, inactive_mode, active_mode, *, known):
    """Restart while the gateway does not offer a registered setpoint."""
    entry = MockConfigEntry(domain=DOMAIN, version=3)
    entry.add_to_hass(hass)

    inventory = _inventory(hass)

    before = Cloud(_tree(active_mode if known else inactive_mode))
    if not known:
        before.down[target] = 404

    first = _coordinator(hass, before, inventory, entry)
    await first.async_refresh()
    assert first.last_update_success

    if known:
        assert target in first.resources

    await first.async_shutdown()

    key = target.strip("/").replace("/", ":")
    control = _register(hass, entry, "number", f"{key}:control", name=target)

    cloud = Cloud(_tree(inactive_mode))
    cloud.down[target] = 404

    coordinator = _coordinator(hass, cloud, inventory, entry)
    await coordinator.async_refresh()

    assert coordinator.last_update_success
    assert target not in coordinator.resources

    if known:
        assert target in coordinator.discovery_recovery.missing_since()
    else:
        assert target in coordinator._unoffered

    return cloud, coordinator, control


async def _refresh(coordinator, clock, freezer, seconds):
    """Advance both clocks and run actual coordinator refresh cycles."""
    for _ in range(seconds // 300):
        _step(clock, freezer, 300)
        await coordinator.async_refresh()
        assert coordinator.last_update_success

        tasks = list(coordinator._manual_setpoint_tasks.values())
        if tasks:
            await asyncio.gather(*tasks)


@pytest.mark.parametrize("known", [True, False])
@pytest.mark.parametrize("returns", [True, False])
@pytest.mark.parametrize(
    ("target", "inactive_mode", "active_mode"),
    [
        (MANUAL, "auto", "manual"),
        (TEMPORARY, "manual", "auto"),
    ],
)
async def test_setpoint_repair_with_gateway(
    hass,
    freezer,
    clock,
    monkeypatch,
    known,
    returns,
    target,
    inactive_mode,
    active_mode,
):
    """Exercise discovery, polling, recovery and repair notices."""
    monkeypatch.setattr(
        coordinator_module,
        "MANUAL_SETPOINT_RETRY_DELAYS",
        (0.0, 0.0, 0.0),
    )
    monkeypatch.setattr(
        coordinator_module,
        "LOOKUP_DELAYS",
        (0.0,),
    )

    cloud, coordinator, control = await _start(
        hass, target, inactive_mode, active_mode, known=known
    )

    try:
        # The inactive setpoint is absent for two hours.
        await _refresh(coordinator, clock, freezer, 7200)
        assert _issues(hass) == []

        # Switch to the mode that requires this setpoint.
        cloud.tree[MODE] = _mode(active_mode)

        if returns:
            del cloud.down[target]

        # Allow the coordinator to observe the new operating mode.
        await _refresh(coordinator, clock, freezer, 900)

        assert coordinator.data[MODE].resource.value == active_mode
        assert _issues(hass) == []

        # No notice before the full grace period has elapsed.
        await _refresh(coordinator, clock, freezer, 2400)
        assert _issues(hass) == []

        # Allow sufficient time for recovery or a repair notice.
        await _refresh(coordinator, clock, freezer, 3600)

        if returns:
            assert target in coordinator.resources
            assert coordinator.data[target].available
            assert _issues(hass) == []
        else:
            issues = _issues(hass)
            assert len(issues) == 1
            assert (
                control.entity_id
                in (issues[0].translation_placeholders or {})["entities"]
            )

        # Returning to the original mode clears any notice.
        cloud.tree[MODE] = _mode(inactive_mode)
        cloud.down[target] = 404

        await _refresh(coordinator, clock, freezer, 900)
        assert _issues(hass) == []

    finally:
        tasks = list(coordinator._manual_setpoint_tasks.values())
        coordinator.cancel_manual_setpoint_recovery()
        await asyncio.gather(*tasks, return_exceptions=True)
        await coordinator.async_shutdown()
