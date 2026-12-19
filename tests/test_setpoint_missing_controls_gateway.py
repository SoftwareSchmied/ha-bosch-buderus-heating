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
    ServiceUnavailable,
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


async def test_found_setpoint_is_not_named_after_one_failed_read(
    hass, freezer, clock, monkeypatch
):
    """K2: a setpoint a targeted read found again no longer counts as missing.

    The hourly search gets no answer here, so the setpoint stays in the
    search's list. Before, a single failed read of it more than an hour
    after the switch to manual named it at once, until the next answered
    search or the next successful read.
    """
    monkeypatch.setattr(
        coordinator_module,
        "MANUAL_SETPOINT_RETRY_DELAYS",
        (0.0, 0.0, 0.0),
    )

    cloud, coordinator, _ = await _start(hass, MANUAL, "auto", "manual", known=True)

    async def no_answer(*_args, **_kwargs):
        raise ServiceUnavailable(504)

    # The searches for the missing setpoint get no answer from now on.
    monkeypatch.setattr(coordinator_module, "async_discover_resources", no_answer)

    try:
        await _refresh(coordinator, clock, freezer, 7200)
        assert _issues(hass) == []

        # Manual mode: the gateway offers the setpoint again.
        cloud.tree[MODE] = _mode("manual")
        del cloud.down[MANUAL]
        await _refresh(coordinator, clock, freezer, 900)

        assert coordinator.data[MANUAL].available
        assert MANUAL not in coordinator.discovery_recovery.missing
        assert coordinator.discovery_recovery.recovered == 1
        assert coordinator.discovery_recovery.state == "recovered"

        await _refresh(coordinator, clock, freezer, 3600)
        assert _issues(hass) == []

        # One read of the setpoint fails: no notice.
        cloud.down[MANUAL] = 500
        failed = False
        for _ in range(6):
            await _refresh(coordinator, clock, freezer, 300)
            failed = failed or not coordinator.data[MANUAL].available
            assert _issues(hass) == []
        assert failed

        del cloud.down[MANUAL]
        await _refresh(coordinator, clock, freezer, 1800)
        assert coordinator.data[MANUAL].available
        assert _issues(hass) == []
    finally:
        tasks = list(coordinator._manual_setpoint_tasks.values())
        coordinator.cancel_manual_setpoint_recovery()
        await asyncio.gather(*tasks, return_exceptions=True)
        await coordinator.async_shutdown()


ZONE = "/zones/zone1"
ZONE_SIDE = f"{ZONE}/heating"
ZONE_MODE = f"{ZONE_SIDE}/operationMode"
ZONE_MANUAL = f"{ZONE_SIDE}/manualRoomSetpoint"
ZONE_TEMPORARY = f"{ZONE_SIDE}/temporaryRoomSetpoint"


def _zone_mode(value: str) -> Resource:
    return Resource(
        ZONE_MODE,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("off", "manual", "auto"),
            writable=True,
        ),
    )


def _zone_tree(mode: str) -> dict[str, Resource]:
    resources = tree()
    resources["/zones"] = container("/zones", ZONE)
    resources[ZONE] = container(ZONE, ZONE_SIDE)
    resources[ZONE_SIDE] = container(ZONE_SIDE, ZONE_MODE, ZONE_MANUAL, ZONE_TEMPORARY)
    resources[ZONE_MODE] = _zone_mode(mode)
    resources[ZONE_MANUAL] = setpoint(ZONE_MANUAL)
    resources[ZONE_TEMPORARY] = setpoint(ZONE_TEMPORARY)
    return resources


@pytest.mark.parametrize("returns", [True, False])
async def test_zone_setpoint_repair_with_gateway(
    hass, freezer, clock, monkeypatch, returns
):
    """A zone in auto does not offer its manual setpoint: no notice then;
    after the switch to manual it is named only if still missing an hour
    later, and a setpoint found again is no longer missing."""
    monkeypatch.setattr(
        coordinator_module,
        "MANUAL_SETPOINT_RETRY_DELAYS",
        (0.0, 0.0, 0.0),
    )
    entry = MockConfigEntry(domain=DOMAIN, version=3)
    entry.add_to_hass(hass)
    inventory = _inventory(hass)

    # An earlier start in manual read the manual setpoint.
    first = _coordinator(hass, Cloud(_zone_tree("manual")), inventory, entry)
    await first.async_refresh()
    assert first.last_update_success
    assert ZONE_MANUAL in first.resources
    await first.async_shutdown()

    key = ZONE_MANUAL.strip("/").replace("/", ":")
    control = _register(hass, entry, "number", f"{key}:control", name=ZONE_MANUAL)

    # Now in auto: the zone answers its manual setpoint with "not found".
    cloud = Cloud(_zone_tree("auto"))
    cloud.down[ZONE_MANUAL] = 404
    coordinator = _coordinator(hass, cloud, inventory, entry)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert ZONE_MANUAL in coordinator.discovery_recovery.missing_since()

    try:
        await _refresh(coordinator, clock, freezer, 7200)
        assert _issues(hass) == []

        cloud.tree[ZONE_MODE] = _zone_mode("manual")
        if returns:
            del cloud.down[ZONE_MANUAL]

        await _refresh(coordinator, clock, freezer, 900)
        assert coordinator.data[ZONE_MODE].resource.value == "manual"
        assert _issues(hass) == []

        await _refresh(coordinator, clock, freezer, 2400)
        assert _issues(hass) == []

        await _refresh(coordinator, clock, freezer, 3600)
        if returns:
            assert coordinator.data[ZONE_MANUAL].available
            assert ZONE_MANUAL not in coordinator.discovery_recovery.missing
            assert _issues(hass) == []
        else:
            issues = _issues(hass)
            assert len(issues) == 1
            assert (
                control.entity_id
                in (issues[0].translation_placeholders or {})["entities"]
            )

        # Back in auto: the manual setpoint is not named again.
        cloud.tree[ZONE_MODE] = _zone_mode("auto")
        cloud.down[ZONE_MANUAL] = 404
        await _refresh(coordinator, clock, freezer, 7200)
        assert _issues(hass) == []
    finally:
        tasks = list(coordinator._manual_setpoint_tasks.values())
        coordinator.cancel_manual_setpoint_recovery()
        await asyncio.gather(*tasks, return_exceptions=True)
        await coordinator.async_shutdown()


# App-like rules (#182): a setpoint the current mode or status does not use.

SU_WI = f"{HC1}/currentSuWiMode"
HEAT_COOL = f"{HC1}/heatCoolMode"
COOLING = f"{HC1}/cooling"
COOLING_MODE = f"{COOLING}/operationMode"
COOLING_SETPOINT = f"{COOLING}/roomTempSetpoint"
COOLING_CONTROL = f"{COOLING}/controlType"


def _string(path: str, value: str, *allowed: str) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=allowed or (value,),
            writable=True,
        ),
    )


def _circuit_tree(
    mode: str,
    *,
    su_wi: str | None = None,
    cooling_mode: str | None = None,
    cooling_control: str = "rtcc_with_dewpoint",
) -> dict[str, Resource]:
    resources = _tree("auto")
    resources[MODE] = _string(MODE, mode, "off", "manual", "auto")
    children = [MODE, MANUAL, TEMPORARY]
    if su_wi is not None:
        resources[SU_WI] = _string(SU_WI, su_wi, "off", "forced", "cooling")
        resources[HEAT_COOL] = _string(HEAT_COOL, "heatCool", "heat", "heatCool")
        children += [SU_WI, HEAT_COOL]
    if cooling_mode is not None:
        resources[COOLING] = container(
            COOLING, COOLING_MODE, COOLING_SETPOINT, COOLING_CONTROL
        )
        resources[COOLING_MODE] = _string(
            COOLING_MODE, cooling_mode, "off", "manual", "auto"
        )
        resources[COOLING_SETPOINT] = setpoint(COOLING_SETPOINT)
        resources[COOLING_CONTROL] = _string(
            COOLING_CONTROL, cooling_control, "constant", "rtcc_with_dewpoint"
        )
        children.append(COOLING)
    resources[HC1] = container(HC1, *children)
    return resources


async def _start_missing(hass, monkeypatch, resources, target):
    """Restart while the gateway no longer offers a setpoint an earlier start
    read; its control is still registered."""
    monkeypatch.setattr(
        coordinator_module, "MANUAL_SETPOINT_RETRY_DELAYS", (0.0, 0.0, 0.0)
    )
    monkeypatch.setattr(coordinator_module, "LOOKUP_DELAYS", (0.0,))
    entry = MockConfigEntry(domain=DOMAIN, version=3)
    entry.add_to_hass(hass)
    inventory = _inventory(hass)

    first = _coordinator(hass, Cloud(resources), inventory, entry)
    await first.async_refresh()
    assert first.last_update_success
    assert target in first.resources
    await first.async_shutdown()

    key = target.strip("/").replace("/", ":")
    control = _register(hass, entry, "number", f"{key}:control", name=target)

    cloud = Cloud(resources)
    cloud.down[target] = 404
    coordinator = _coordinator(hass, cloud, inventory, entry)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert target in coordinator.discovery_recovery.missing_since()
    return cloud, coordinator, control


async def _stop(coordinator) -> None:
    tasks = list(coordinator._manual_setpoint_tasks.values())
    coordinator.cancel_manual_setpoint_recovery()
    await asyncio.gather(*tasks, return_exceptions=True)
    await coordinator.async_shutdown()


def _named(hass, control) -> bool:
    issues = _issues(hass)
    return bool(issues) and control.entity_id in (
        issues[0].translation_placeholders or {}
    ).get("entities", "")


@pytest.mark.parametrize("unclear", ["off", "eco", "unreadable"])
async def test_circuit_off_or_unclear_mode_explains_with_gateway(
    hass, freezer, clock, monkeypatch, unclear
):
    """Rule 1: a circuit in off, or whose mode is unknown or cannot be read,
    uses no setpoint; after the switch to manual the hour starts."""
    resources = _circuit_tree("manual")
    cloud, coordinator, control = await _start_missing(
        hass, monkeypatch, resources, MANUAL
    )
    try:
        if unclear == "unreadable":
            cloud.down[MODE] = 500
        else:
            cloud.tree[MODE] = _string(MODE, unclear, "off", "manual", "auto")
        await _refresh(coordinator, clock, freezer, 3 * 3600)
        assert not _named(hass, control)

        cloud.down.pop(MODE, None)
        cloud.tree[MODE] = _string(MODE, "manual", "off", "manual", "auto")
        await _refresh(coordinator, clock, freezer, 2700)
        assert coordinator.data[MODE].resource.value == "manual"
        assert not _named(hass, control)

        # Rule 5: the setpoint of the current mode is named after the hour.
        await _refresh(coordinator, clock, freezer, 1800)
        assert _named(hass, control)
    finally:
        await _stop(coordinator)


@pytest.mark.parametrize(
    ("su_wi", "unreadable", "named"),
    [
        ("off", False, False),
        ("cooling", False, False),
        ("forced", False, True),
        ("off", True, True),
    ],
)
async def test_circuit_auto_status_with_gateway(
    hass, freezer, clock, monkeypatch, su_wi, unreadable, named
):
    """Rule 2: in auto, a status read for sure that is not heating explains
    the temporary setpoint; heating or an unreadable status does not."""
    resources = _circuit_tree("auto", su_wi=su_wi)
    cloud, coordinator, control = await _start_missing(
        hass, monkeypatch, resources, TEMPORARY
    )
    try:
        if unreadable:
            cloud.down[SU_WI] = 500
        await _refresh(coordinator, clock, freezer, 2 * 3600)
        assert coordinator.data[SU_WI].available is not unreadable
        assert _named(hass, control) is named
    finally:
        await _stop(coordinator)


async def test_circuit_status_change_to_heating_with_gateway(
    hass, freezer, clock, monkeypatch
):
    """Rule 2 and the grace period: from idle to heating, the missing
    temporary setpoint is named an hour later."""
    resources = _circuit_tree("auto", su_wi="off")
    cloud, coordinator, control = await _start_missing(
        hass, monkeypatch, resources, TEMPORARY
    )
    try:
        await _refresh(coordinator, clock, freezer, 2 * 3600)
        assert not _named(hass, control)

        cloud.tree[SU_WI] = _string(SU_WI, "forced", "off", "forced", "cooling")
        await _refresh(coordinator, clock, freezer, 2700)
        assert coordinator.data[SU_WI].resource.value == "forced"
        assert not _named(hass, control)

        await _refresh(coordinator, clock, freezer, 1800)
        assert _named(hass, control)
    finally:
        await _stop(coordinator)


@pytest.mark.parametrize(
    ("cooling_mode", "control_type", "named"),
    [
        ("off", "rtcc_with_dewpoint", False),
        ("auto", "rtcc_with_dewpoint", False),
        ("manual", "constant", False),
        ("manual", "rtcc_with_dewpoint", True),
    ],
)
async def test_circuit_cooling_setpoint_with_gateway(
    hass, freezer, clock, monkeypatch, cooling_mode, control_type, named
):
    """Rule 4: only the cooling mode manual with room temperature control
    uses the cooling setpoint; it is named after an hour, in any season."""
    resources = _circuit_tree(
        "auto", su_wi="off", cooling_mode=cooling_mode, cooling_control=control_type
    )
    _, coordinator, control = await _start_missing(
        hass, monkeypatch, resources, COOLING_SETPOINT
    )
    try:
        await _refresh(coordinator, clock, freezer, 3 * 3600)
        assert coordinator.data[COOLING_MODE].resource.value == cooling_mode
        assert _named(hass, control) is named
    finally:
        await _stop(coordinator)


@pytest.mark.parametrize("unclear", ["eco", "unreadable", "missing"])
async def test_circuit_cooling_unclear_mode_with_gateway(
    hass, freezer, clock, monkeypatch, unclear
):
    """Rule 4 with rule 1: a cooling mode that is unknown, cannot be read or
    is no longer offered uses no cooling setpoint; back in manual with room
    temperature control, the setpoint is named an hour later."""
    resources = _circuit_tree("auto", su_wi="off", cooling_mode="manual")
    cloud, coordinator, control = await _start_missing(
        hass, monkeypatch, resources, COOLING_SETPOINT
    )
    try:
        if unclear == "unreadable":
            cloud.down[COOLING_MODE] = 500
        elif unclear == "missing":
            cloud.down[COOLING_MODE] = 404
        else:
            cloud.tree[COOLING_MODE] = _string(
                COOLING_MODE, unclear, "off", "manual", "auto"
            )
        await _refresh(coordinator, clock, freezer, 3 * 3600)
        if unclear == "eco":
            assert coordinator.data[COOLING_MODE].resource.value == "eco"
        else:
            assert not coordinator.data[COOLING_MODE].available
        assert not _named(hass, control)

        cloud.down.pop(COOLING_MODE, None)
        cloud.tree[COOLING_MODE] = _string(
            COOLING_MODE, "manual", "off", "manual", "auto"
        )
        await _refresh(coordinator, clock, freezer, 2700)
        assert coordinator.data[COOLING_MODE].resource.value == "manual"
        assert not _named(hass, control)

        await _refresh(coordinator, clock, freezer, 1800)
        assert _named(hass, control)
    finally:
        await _stop(coordinator)


async def test_circuit_cooling_switch_to_manual_with_gateway(
    hass, freezer, clock, monkeypatch
):
    """Rule 4 with the grace period: after the switch from off to manual, the
    cooling setpoint is named only an hour later."""
    resources = _circuit_tree("auto", su_wi="off", cooling_mode="off")
    cloud, coordinator, control = await _start_missing(
        hass, monkeypatch, resources, COOLING_SETPOINT
    )
    try:
        await _refresh(coordinator, clock, freezer, 2 * 3600)
        assert not _named(hass, control)

        cloud.tree[COOLING_MODE] = _string(
            COOLING_MODE, "manual", "off", "manual", "auto"
        )
        await _refresh(coordinator, clock, freezer, 2700)
        assert coordinator.data[COOLING_MODE].resource.value == "manual"
        assert not _named(hass, control)

        await _refresh(coordinator, clock, freezer, 1800)
        assert _named(hass, control)
    finally:
        await _stop(coordinator)


@pytest.mark.parametrize("unclear", ["off", "eco", "unreadable"])
async def test_zone_off_or_unclear_mode_explains_with_gateway(
    hass, freezer, clock, monkeypatch, unclear
):
    """Rule 3: a zone side in off, or whose mode is unknown or cannot be
    read, uses no setpoint; manual again names it an hour later."""
    cloud, coordinator, control = await _start_missing(
        hass, monkeypatch, _zone_tree("manual"), ZONE_MANUAL
    )
    try:
        if unclear == "unreadable":
            cloud.down[ZONE_MODE] = 500
        else:
            cloud.tree[ZONE_MODE] = _zone_mode(unclear)
        await _refresh(coordinator, clock, freezer, 3 * 3600)
        assert not _named(hass, control)

        cloud.down.pop(ZONE_MODE, None)
        cloud.tree[ZONE_MODE] = _zone_mode("manual")
        await _refresh(coordinator, clock, freezer, 2700)
        assert not _named(hass, control)
        await _refresh(coordinator, clock, freezer, 1800)
        assert _named(hass, control)
    finally:
        await _stop(coordinator)
