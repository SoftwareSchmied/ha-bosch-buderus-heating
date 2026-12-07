"""P76 (#150): the local plant view refreshes like the local readings of a
cloud view (P71).

The view of a plant without a cloud rebuilt its data on every publication of
the local access and started an update pass of all its entities each time.
It now uses the pacer of P71: the first change after a quiet spell at once,
later ones together, at most one pass per five seconds; a changed fault
state at once. The comparison runs the managed entry with its real platforms
(the K40 local capture as the readings of a plant whose cloud access is off):
every state and attribute at every quiet point must be the one without
pacing; the one pinned exception is the name an entity of the heat source
gets when it is created (see there). Synthetic plants only; nothing here
confirms a real installation.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import timedelta
from typing import Any
from unittest.mock import Mock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating.counter_selection import (
    counter_source_store,
)
from custom_components.bosch_buderus_heating.icom_plant import (
    IcomPlantCoordinator,
    IcomPlantHost,
    IcomTreeClient,
)
from custom_components.bosch_buderus_heating.local_pacing import LOCAL_PASS_SPACING
from custom_components.bosch_buderus_heating.managed_local_plant import (
    LocalPlantCoordinator,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.update_load import install_update_load
from tests.ha_test_helpers import MockConfigEntry, async_fire_time_changed
from tests.test_local_faults import ITEM
from tests.test_local_selection import TARGET
from tests.test_managed_local_plant import (
    CURRENT,
    GATEWAY,
    ROOM,
    STARTS,
    Runtime,
    everyday,
    fault_view,
    plant,
    shown,
    starts,
)
from tests.test_p71_local_pacing import Manual, _reading

# ------------------------------------------------------------- the view


async def _paced(hass: HomeAssistant, **kwargs: Any) -> tuple[Any, Runtime, Manual]:
    coordinator, runtime = await plant(hass, **kwargs)
    pacer = coordinator._local_passes
    pacer.spacing = LOCAL_PASS_SPACING
    return coordinator, runtime, Manual(pacer)


async def test_a_changed_view_refreshes_at_most_once_per_five_seconds(
    hass: HomeAssistant,
) -> None:
    load = install_update_load(hass)
    coordinator, runtime, clock = await _paced(hass)
    updates = Mock()
    coordinator.async_add_listener(updates)
    runtime.publish(everyday())  # the first change: at once
    assert updates.call_count == 1
    clock.advance(0.5)
    runtime.publish(everyday(current=22.0))
    # The view itself is up to date; its entities follow with the next pass.
    assert updates.call_count == 1 and coordinator._local_passes.waiting
    assert shown(coordinator, CURRENT) == 22.0
    clock.advance(0.5)
    runtime.publish(everyday(current=22.5, room=21.5))
    runtime.publish(everyday(current=22.5, room=21.5))  # the same answers
    assert updates.call_count == 1
    clock.advance(3.9)  # 4.9 s after the first pass
    assert updates.call_count == 1
    clock.advance(0.1)
    assert updates.call_count == 2 and not coordinator._local_passes.waiting
    assert shown(coordinator, CURRENT) == 22.5
    assert coordinator.local_only_reading(ROOM).value == 21.5
    report = load.diagnostics()
    # Two changes gathered (the same answers again are no change, G1).
    assert report["local_updates_combined"] == 2
    assert report["local_combined_passes"] == 1
    clock.advance(10)
    runtime.publish(everyday(current=23.0))  # after a quiet spell: at once
    assert updates.call_count == 3
    await coordinator.async_release_retention()


async def test_a_counter_is_decided_with_the_combined_pass(hass: HomeAssistant) -> None:
    coordinator, runtime, clock = await _paced(hass)
    runtime.publish([starts(140)])
    assert shown(coordinator, STARTS) == 140
    clock.advance(1)
    runtime.publish([starts(141)])
    runtime.publish([starts(142)])
    # Never shown before the counter rule decided it in a pass.
    assert shown(coordinator, STARTS) == 140
    clock.advance(LOCAL_PASS_SPACING)
    assert shown(coordinator, STARTS) == 142
    await coordinator.async_release_retention()


async def test_a_changed_fault_state_refreshes_at_once(hass: HomeAssistant) -> None:
    coordinator, runtime, clock = await _paced(hass)
    updates = Mock()
    coordinator.async_add_listener(updates)
    runtime.publish(everyday())
    clock.advance(0.5)
    runtime.publish(everyday(current=22.0))
    assert updates.call_count == 1 and coordinator._local_passes.waiting
    runtime.publish(everyday(current=22.0), faults=fault_view(ITEM, monotonic=1.0))
    # At once, and the waiting change went along.
    assert updates.call_count == 2 and not coordinator._local_passes.waiting
    assert len(coordinator.faults.active_faults) == 1
    clock.advance(10)
    assert updates.call_count == 2
    await coordinator.async_release_retention()


@pytest.mark.parametrize("end", ["release", "stop"])
async def test_an_ended_view_runs_no_waiting_pass(
    hass: HomeAssistant, end: str
) -> None:
    """With the loop's own timer: nothing is left scheduled, nothing runs."""
    coordinator, runtime = await plant(hass)
    pacer = coordinator._local_passes
    pacer.spacing = LOCAL_PASS_SPACING
    updates = Mock()
    coordinator.async_add_listener(updates)
    runtime.publish(everyday())
    runtime.publish(everyday(current=22.0))
    assert updates.call_count == 1 and pacer.waiting
    if end == "release":
        await coordinator.async_release_retention()
    else:
        await coordinator.async_stop_source()
    assert not pacer.waiting
    assert not [
        handle
        for handle in hass.loop._scheduled  # type: ignore[attr-defined]
        if "_due" in repr(handle) and not handle.cancelled()
    ]
    calls = updates.call_count
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert updates.call_count == calls


async def test_the_loop_timer_runs_the_combined_pass(hass: HomeAssistant) -> None:
    coordinator, runtime = await plant(hass)
    coordinator._local_passes.spacing = LOCAL_PASS_SPACING
    updates = Mock()
    coordinator.async_add_listener(updates)
    runtime.publish(everyday())
    runtime.publish(everyday(current=22.0))
    runtime.publish(everyday(current=22.5))
    assert updates.call_count == 1
    async_fire_time_changed(
        hass, dt_util.utcnow() + timedelta(seconds=LOCAL_PASS_SPACING + 1)
    )
    await hass.async_block_till_done()
    assert updates.call_count == 2
    await coordinator.async_release_retention()


async def _view_states(
    hass: HomeAssistant, spacing: float
) -> list[tuple[str, dict[str, Any]]]:
    """What the view shows at every quiet point of one scenario."""
    counter_source_store(hass)._rows.clear()
    coordinator, runtime = await plant(hass)
    coordinator._local_passes.spacing = spacing
    clock = Manual(coordinator._local_passes)
    found: list[tuple[str, dict[str, Any]]] = []

    def seen() -> dict[str, Any]:
        snapshots = {
            path: (
                (item.available, item.resource.value, item.last_error_category)
                if (item := coordinator.display_snapshot(path)) is not None
                else None
            )
            for path in coordinator.resources
        }
        sensors = {
            path: (
                reading_.value
                if (reading_ := coordinator.local_only_reading(path)) is not None
                else None
            )
            for path in coordinator.local_plant_sensors()
        }
        return {
            "snapshots": snapshots,
            "sensors": sensors,
            # Without the times of each run (when a fault was first seen).
            "faults": sorted(
                (item.code, item.subcode, str(item.severity))
                for item in coordinator.faults.active_faults
            ),
            "known": coordinator.faults.has_known_state,
            "success": coordinator.last_update_success,
        }

    values = everyday()
    for number in range(len(values)):
        clock.advance(0.4)
        runtime.publish([*values[: number + 1], starts(140)])
    clock.advance(10)
    found.append(("start", seen()))
    for step in range(30):
        clock.advance(0.3)
        runtime.publish([*everyday(current=20 + step / 10), starts(140 + step)])
        if step == 12:
            runtime.publish(
                [*everyday(current=20 + step / 10), starts(140 + step)],
                faults=fault_view(ITEM, monotonic=1.0),
            )
    clock.advance(10)
    found.append(("quick changes, a fault among them", seen()))
    latest = [*everyday(current=25.0), starts(170)]
    runtime.publish(latest[1:])  # one reading gone
    clock.advance(0.5)
    runtime.publish(latest, faults=fault_view(monotonic=2.0))  # and back
    clock.advance(10)
    found.append(("a reading gone and back within one window", seen()))
    runtime.publish(ready=False)
    clock.advance(0.5)
    runtime.publish(latest)
    clock.advance(10)
    found.append(("the access offline and back", seen()))
    runtime.publish(ready=False)
    clock.advance(10)
    found.append(("the access offline", seen()))
    await coordinator.async_release_retention()
    return found


async def test_the_view_after_pacing_is_the_view_without_it(
    hass: HomeAssistant,
) -> None:
    at_once = await _view_states(hass, 0.0)
    paced = await _view_states(hass, LOCAL_PASS_SPACING)
    differing = [
        (name, key, expected[key], actual[key])
        for (name, expected), (_, actual) in zip(at_once, paced, strict=True)
        for key in expected
        if expected[key] != actual[key]
    ]
    assert not differing, differing
    # The steps really change what the view shows.
    assert len({repr(item) for _, item in at_once}) >= 4


# --------------------------------------------- the iCom system without cloud


async def test_the_icom_tree_view_starts_no_pass_for_local_readings(
    hass: HomeAssistant,
) -> None:
    """P16b.1: its readings come from its own polling cycles; a publication of
    the access only wakes a waiting first discovery."""
    runtime = Runtime()
    entry = MockConfigEntry(domain="bosch_buderus_heating", data={})
    entry.add_to_hass(hass)
    host = IcomPlantHost(hass, entry, runtime, TARGET, GATEWAY)  # type: ignore[arg-type]
    coordinator = IcomPlantCoordinator(
        host,
        IcomTreeClient(hass, runtime, TARGET, GATEWAY),  # type: ignore[arg-type]
        Gateway(GATEWAY, device_type="icom"),
    )
    updates = Mock()
    coordinator.async_add_listener(updates)
    for value in (21.0, 21.5, 22.0):
        runtime.publish(everyday(current=value))
    assert not updates.called and coordinator._access_changed.is_set()
    assert not coordinator._local_passes.waiting
    await coordinator.async_stop_source()


# ------------------------------------------- the managed entry, every entity


def _entities(hass: HomeAssistant, entry: Any) -> dict[str, Any]:
    """State and every attribute of every entity of the entry, by unique ID."""
    import json

    from homeassistant.helpers import entity_registry as er

    found: dict[str, Any] = {}
    for item in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id):
        state = hass.states.get(item.entity_id)
        found[f"{item.domain}:{item.unique_id}"] = (
            [
                state.state,
                json.loads(
                    json.dumps(dict(state.attributes), default=repr, sort_keys=True)
                ),
            ]
            if state is not None
            else None
        )
    return found


async def _entry_states(
    hass: HomeAssistant, spacing: float, interval: float = 0.47
) -> tuple[list[tuple[str, dict[str, Any]]], int]:
    """The K40 local capture as the readings of a plant whose cloud access is
    off (the local plant view), arriving like during a start and later."""
    from tests.test_connection_runtime import settle
    from tests.test_local_backed import ReadingBackend
    from tests.test_local_capture import observations
    from tests.test_local_only_mode import cloud_off, first_run
    from tests.test_local_plant_mode import plant_view, publish, retained
    from tests.test_managed_pointt import eventually, running

    backend = ReadingBackend()
    await first_run(hass, backend)
    found: list[tuple[str, dict[str, Any]]] = []
    with plant_view():
        async with running(hass, backend, configure=cloud_off()) as (
            entry,
            _,
            owner,
            _,
        ):
            await owner.start_platforms()
            await eventually(lambda: isinstance(retained(owner), LocalPlantCoordinator))
            await eventually(lambda: "local" in owner.connections._contexts)
            view = retained(owner)
            pacer = view._local_passes
            pacer.spacing = spacing
            clock = Manual(pacer)
            passes: list[int] = []
            original = view.async_update_listeners

            def counted() -> None:
                passes.append(1)
                original()

            view.async_update_listeners = counted

            async def step(readings: list[Any], seconds: float) -> None:
                clock.advance(seconds)
                publish(owner, readings)
                await hass.async_block_till_done()

            async def quiet(name: str) -> None:
                clock.advance(10)
                await settle(hass)
                found.append((name, _entities(hass, entry)))

            everything = list(observations())
            current: list[Any] = []
            for observation in everything:
                current = [*current, observation]
                await step(current, interval)
            await quiet("start: the readings one by one")
            temperatures = sorted(
                item.request.path
                for item in everything
                if item.type == "floatValue"
                and item.document.get("unitOfMeasure") == "C"
                and not item.request.path.startswith("/signals/")
            )
            assert len(temperatures) >= 5
            for number in range(40):
                path = temperatures[number % len(temperatures)]
                current = [
                    _reading(path, 30.0 + number / 10, number)
                    if item.request.path == path
                    else item
                    for item in current
                ]
                await step(current, 0.3)
            await quiet("changes in quick succession")
            for name, lead in (("in two passes", False), ("within one window", True)):
                if lead:
                    await step(current, 10)  # a pass starts the window
                gone = temperatures[1]
                kept = [item for item in current if item.request.path != gone]
                await step(kept, 0.5)
                await step(current, 0.5 if lead else 10)
                await quiet(f"a reading gone and back {name}")
            await step([], 0.5)  # no current reading any more
            await quiet("no reading current")
            await step(current, 0.5)
            await quiet("every reading back")
            del view.async_update_listeners
    return found, len(passes)


async def _compared(
    hass: HomeAssistant, hass_storage: dict[str, Any], interval: float
) -> tuple[list[tuple[str, str, Any, Any]], list[dict[str, Any]], int, int]:
    """Every entity at every quiet point, without and with pacing."""
    from custom_components.bosch_buderus_heating.const import DOMAIN

    hass.config.components.add(DOMAIN)
    # A first start registers the view's entities and stores what it learned
    # (counters, the defrost monitor); both compared runs start from exactly
    # that state, so only the pacing differs between them.
    await _entry_states(hass, 0.0, interval)
    stored = deepcopy(hass_storage)
    counters = counter_source_store(hass)
    rows = dict(counters._rows)

    async def run(spacing: float) -> tuple[list[tuple[str, dict[str, Any]]], int]:
        hass_storage.clear()
        hass_storage.update(deepcopy(stored))
        counters._rows = dict(rows)
        return await _entry_states(hass, spacing, interval)

    at_once, passes_at_once = await run(0.0)
    paced, passes_paced = await run(LOCAL_PASS_SPACING)
    assert [name for name, _ in at_once] == [name for name, _ in paced]
    differing = [
        (name, key, expected.get(key), actual.get(key))
        for (name, expected), (_, actual) in zip(at_once, paced, strict=True)
        for key in sorted(expected.keys() | actual.keys())
        if expected.get(key) != actual.get(key)
    ]
    return differing, [item for _, item in at_once], passes_at_once, passes_paced


@pytest.mark.usefixtures("socket_enabled", "enable_custom_integrations")
@pytest.mark.parametrize("interval", [1.26, 0.47, 0.1])
async def test_every_entity_after_pacing_is_the_one_without_it(
    hass: HomeAssistant, hass_storage: dict[str, Any], interval: float
) -> None:
    """At the rate of #150 (1.26 s) and faster: every state and attribute.

    One difference is expected and pinned: an entity of the heat source is
    named when it is created, from the readings known then. Paced, it can be
    created up to 5 s later, after the heat pump type: then it is named
    "Heat pump" as with the complete readings, where without pacing the
    first readings named it "Heat generator". Nothing else differs."""
    differing, shown_, passes_at_once, passes_paced = await _compared(
        hass, hass_storage, interval
    )
    names = {}
    for _, key, expected, actual in differing:
        assert expected is not None and actual is not None, key
        names[key] = (expected[1].pop("friendly_name"), actual[1].pop("friendly_name"))
        assert expected == actual, (key, expected, actual)
    assert all(
        "Heat generator" in before and "Heat pump" in after
        for before, after in names.values()
    ), names
    assert {key.split(":")[2] for key in names} <= {
        "gateway",
        "heatSources",
        "local_only",
    }, names
    if interval == 0.47:
        assert not names  # here every heat pump reading came in time
    assert len(shown_[0]) > 50  # the capture gives the view many entities
    # The steps really change what the entities show.
    assert len({repr(item) for item in shown_}) >= 3
    assert passes_paced * 2 < passes_at_once, (passes_paced, passes_at_once)


@pytest.mark.usefixtures("socket_enabled", "enable_custom_integrations")
@pytest.mark.parametrize("spacing", [0.0, LOCAL_PASS_SPACING], ids=["at_once", "paced"])
async def test_a_first_start_registers_from_the_readings_known_then(
    hass: HomeAssistant, spacing: float
) -> None:
    """The first start of a new view registers each entity once: its entity
    ID and its enabled default follow the readings known at that moment. The
    starts of all heat sources repeat those of the only one and are created
    disabled (as with the cloud) once the heat source is known; with readings
    every 0.1 s and pacing it is known before, without pacing not yet."""
    from homeassistant.helpers import entity_registry as er

    from custom_components.bosch_buderus_heating.const import DOMAIN

    hass.config.components.add(DOMAIN)
    await _entry_states(hass, spacing, 0.1)
    registry = er.async_get(hass)
    central = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{GATEWAY}:heatSources:numberOfStarts"
    )
    total = registry.async_get_entity_id(
        "sensor", DOMAIN, f"{GATEWAY}:heatSources:hs1:numberOfStarts:total"
    )
    assert central is not None and total is not None
    disabled = registry.async_get(central).disabled_by is not None
    if spacing:
        assert disabled and total == "sensor.mx400_heat_pump_number_of_starts_total"
    else:
        assert not disabled
        assert total == "sensor.mx400_heat_generator_1_number_of_starts_total"
