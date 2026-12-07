"""P71 F1 (#150): new local readings refresh at most once per five seconds.

The pacer alone with a manual clock, then a real Home Assistant setup (the
K40 capture with the ConnectKey zone fixture): the states after pacing must
be the states without it, a write and its read-back are never held back,
and an unloaded entry leaves no waiting pass. Synthetic plants only.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Iterator
from datetime import timedelta
from itertools import pairwise
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating.local_pacing import (
    LOCAL_PASS_SPACING,
    LocalPassPacer,
)
from custom_components.bosch_buderus_heating.observations import pair_for_path
from custom_components.bosch_buderus_heating.update_load import install_update_load
from tests.ha_test_helpers import async_fire_time_changed
from tests.helpers.managed_runtime import wait_for_sources
from tests.test_local_api import read, scalar
from tests.test_local_selection import NOW as LOCAL_READ
from tests.test_p71_zone_circuit_pass import FROZEN, _plant, _set, dump
from tests.test_x40_golden import source_of

A, B, C, D = "/a", "/b", "/c", "/d"
# The local capture is read at LOCAL_READ; the comparison of pacing runs an
# hour before it, so that local readings are newer than the cloud's (as in a
# real plant, where the local access reads more often than the cloud).
CLOUD_TIME = "2026-11-03 07:00:00+00:00"


class Manual:
    """A clock and the timers of one pacer, moved on by the test."""

    def __init__(self, pacer: LocalPassPacer) -> None:
        # Well after any pass the pacer started on the loop's own clock.
        self.now = 1000.0
        pacer._last = None
        self.timers: list[list[Any]] = []
        self.pacer = pacer
        pacer._now = lambda: self.now  # type: ignore[method-assign]
        pacer._schedule = self._schedule  # type: ignore[method-assign]

    def _schedule(self, delay: float) -> Callable[[], None]:
        timer = [self.now + delay, True]
        self.timers.append(timer)

        def cancel() -> None:
            timer[1] = False

        return cancel

    def advance(self, seconds: float) -> None:
        end = self.now + seconds
        while due := sorted(
            (timer for timer in self.timers if timer[1] and timer[0] <= end),
            key=lambda timer: timer[0],
        ):
            timer = due[0]
            self.now = max(self.now, timer[0])
            timer[1] = False
            self.pacer._due()
        self.timers = [timer for timer in self.timers if timer[1]]
        self.now = end


def _pacer(spacing: float = LOCAL_PASS_SPACING) -> tuple[Any, list[Any], Manual]:
    passes: list[tuple[float, frozenset[str] | None]] = []
    holder: dict[str, Manual] = {}
    pacer = LocalPassPacer(
        None, lambda paths: passes.append((holder["clock"].now, paths)), spacing=spacing
    )
    clock = holder["clock"] = Manual(pacer)
    return pacer, passes, clock


# ------------------------------------------------------------- the pacer


def test_the_first_change_after_a_quiet_spell_refreshes_at_once() -> None:
    pacer, passes, clock = _pacer()
    pacer.changed(frozenset({A}))
    assert passes == [(1000.0, frozenset({A}))]
    clock.advance(LOCAL_PASS_SPACING)
    pacer.changed(frozenset({B}))
    assert passes[-1] == (1005.0, frozenset({B}))
    assert not pacer.waiting


def test_changes_within_the_spacing_refresh_together_once_it_passed() -> None:
    pacer, passes, clock = _pacer()
    pacer.changed(frozenset({A}))
    for path in (B, C, B, D):
        clock.advance(0.5)
        pacer.changed(frozenset({path}))
    assert len(passes) == 1 and pacer.waiting
    clock.advance(2.9)  # 4.9 s after the first pass
    assert len(passes) == 1
    clock.advance(0.1)
    # Nothing is lost: every gathered path, in one pass, 5 s after the first.
    assert passes[1] == (1005.0, frozenset({B, C, D}))
    assert not pacer.waiting
    # A change right after the combined pass waits for the next 5 s again.
    clock.advance(1)
    pacer.changed(frozenset({A}))
    assert len(passes) == 2
    clock.advance(4)
    assert passes[2] == (1010.0, frozenset({A}))


def test_a_pass_of_every_entity_runs_at_once_and_takes_the_gathered_along() -> None:
    pacer, passes, clock = _pacer()
    pacer.changed(frozenset({A}))
    clock.advance(1)
    pacer.changed(frozenset({B}))
    assert pacer.waiting
    pacer.changed(None)  # a fault, the option, the access or a write
    assert passes[-1] == (1001.0, None)
    assert not pacer.waiting
    clock.advance(10)
    assert len(passes) == 2  # B was shown by the pass of every entity


def test_cancel_drops_the_waiting_pass() -> None:
    pacer, passes, clock = _pacer()
    pacer.changed(frozenset({A}))
    pacer.changed(frozenset({B}))
    pacer.cancel()
    assert not pacer.waiting
    clock.advance(10)
    assert len(passes) == 1
    pacer.cancel()  # twice is fine


def test_without_spacing_every_change_refreshes_at_once() -> None:
    passes: list[Any] = []
    pacer = LocalPassPacer(None, passes.append, spacing=0.0)
    for path in (A, B, None, C):
        pacer.changed(frozenset({path}) if path else None)
    assert passes == [frozenset({A}), frozenset({B}), None, frozenset({C})]


def test_a_failing_combined_pass_is_logged_once_with_its_class(
    caplog: pytest.LogCaptureFixture,
) -> None:
    failing = [True]
    passes: list[Any] = []

    def run(paths: Any) -> None:
        passes.append(paths)
        if failing and paths == frozenset({B}):  # only the combined pass
            raise RuntimeError("value 21.5 at /secret")

    pacer = LocalPassPacer(None, run)
    clock = Manual(pacer)
    for round_ in range(3):
        clock.advance(10)
        pacer.changed(frozenset({A}))
        pacer.changed(frozenset({B}))
        clock.advance(10)
        assert len(passes) == 2 * (round_ + 1)
    warnings = [
        record.getMessage()
        for record in caplog.records
        if record.levelno >= logging.WARNING
    ]
    assert warnings == [
        "A combined update of local readings failed (RuntimeError); further "
        "failures are logged at debug level"
    ]
    assert "21.5" not in caplog.text.split("Traceback")[0]


def test_readings_one_by_one_give_one_pass_per_spacing_and_lose_none() -> None:
    """177 readings at 0.47 s, like a start of the local access (#150)."""
    pacer, passes, clock = _pacer()
    arrived: dict[str, float] = {}
    for number in range(177):
        clock.advance(0.47)
        path = f"/p{number}"
        arrived[path] = clock.now
        pacer.changed(frozenset({path}))
    clock.advance(LOCAL_PASS_SPACING)
    starts = [at for at, _ in passes]
    assert all(b - a >= LOCAL_PASS_SPACING - 1e-9 for a, b in pairwise(starts))
    assert len(passes) <= 177 * 0.47 / LOCAL_PASS_SPACING + 2
    shown: dict[str, float] = {}
    for at, paths in passes:
        for path in paths or ():
            shown.setdefault(path, at)
    assert shown.keys() == arrived.keys()
    assert max(shown[path] - arrived[path] for path in arrived) <= LOCAL_PASS_SPACING


async def test_the_diagnostics_count_the_combined_passes(hass: HomeAssistant) -> None:
    load = install_update_load(hass)
    passes: list[Any] = []
    pacer = LocalPassPacer(hass, passes.append)
    clock = Manual(pacer)
    pacer.changed(frozenset({A}))
    pacer.changed(frozenset({B}))
    pacer.changed(frozenset({C}))
    clock.advance(10)
    report = load.diagnostics()
    assert report["local_updates_combined"] == 2
    assert report["local_combined_passes"] == 1
    assert passes == [frozenset({A}), frozenset({B, C})]


def test_a_new_state_of_the_cloud_updates_every_entity_at_once() -> None:
    """X16 with P71: readings while the cloud's state changed let every
    entity look again, at once, also within the spacing."""
    from custom_components.bosch_buderus_heating.local_selection import (
        LocalSelection,
    )
    from custom_components.bosch_buderus_heating.managed_pointt import (
        ManagedPointTCoordinator,
    )
    from tests.test_local_selection import RETURN, TARGET, FakeRuntime, local
    from tests.test_publish_gate import _fake_coordinator

    runtime = FakeRuntime([local(RETURN, 31.5, monotonic=10.0)])
    fake, seen = _fake_coordinator(LocalSelection(runtime, TARGET))
    pacer = fake._local_passes = LocalPassPacer(
        None, lambda paths: ManagedPointTCoordinator._local_pass(fake, paths)
    )
    Manual(pacer)
    update = ManagedPointTCoordinator._local_updated
    update(fake)  # the first pass: everything
    runtime.observations = [local(RETURN, 31.6, monotonic=70.0)]
    update(fake)
    assert seen == [None] and pacer.waiting  # a changed reading waits
    fake.cloud_unavailable = lambda: True
    runtime.observations = [local(RETURN, 31.7, monotonic=130.0)]
    update(fake)
    assert seen == [None, None] and not pacer.waiting


# ------------------------------------------------------- a real setup


def _record(coordinator: Any) -> list[frozenset[str] | None]:
    """The changed paths of every pass (None: every entity looked again)."""
    seen: list[frozenset[str] | None] = []
    original = coordinator.async_update_listeners

    def recorded() -> None:
        seen.append(coordinator.local_changed_paths)
        original()

    coordinator.async_update_listeners = recorded
    return seen


def _temperatures(coordinator: Any, runtime: Any) -> list[str]:
    data = coordinator.data or {}
    return sorted(
        o.request.path
        for o in runtime.observations
        if pair_for_path(o.request.path) is not None
        and o.request.path in data
        and data[o.request.path].resource.metadata.unit == "C"
        and not data[o.request.path].resource.metadata.writable
    )


def _reading(path: str, value: float, step: int, *, later: bool = False) -> Any:
    """A new local reading; ``later``: read after the frozen time (a write)."""
    observed = dt_util.utcnow() if later else LOCAL_READ
    return read(
        scalar(path, value=value),
        observed_at=observed + timedelta(seconds=step),
        observed_monotonic=2000.0 + step,
    )


def _scenario(coordinator: Any, runtime: Any, clock: Manual) -> Iterator[str]:
    """Readings arriving like during a start and later; yields at quiet points."""
    everything = list(runtime.observations)
    runtime.observations = []
    coordinator._local_updated()
    for observation in everything:
        clock.advance(0.47)
        runtime.observations = [*runtime.observations, observation]
        coordinator._local_updated()
    clock.advance(10)
    yield "start: the readings one by one"
    paths = _temperatures(coordinator, runtime)
    for step in range(40):
        clock.advance(0.3)
        path = paths[step % len(paths)]
        runtime.observations = [
            _reading(path, 30.0 + step * 0.1, step) if o.request.path == path else o
            for o in runtime.observations
        ]
        coordinator._local_updated()
        if step == 20:
            # A cloud cycle while a combined pass waits.
            _set(coordinator, {"/devices/device1/assignedHC": "hc2"})
    clock.advance(10)
    yield "changes in quick succession, a cloud cycle among them"
    # Readings that go and come back: once in two passes, once within one
    # combined pass (the gap is then never shown).
    for name, lead in (("in two passes", False), ("within one window", True)):
        if lead:
            change = paths[1]
            runtime.observations = [
                _reading(change, 12.5, 99) if o.request.path == change else o
                for o in runtime.observations
            ]
            coordinator._local_updated()
            clock.advance(0.5)
        for gone in ("/heatSources/hs1/refrigerant/status", paths[0]):
            kept = [o for o in runtime.observations if o.request.path != gone]
            back = [o for o in runtime.observations if o.request.path == gone]
            assert back, gone
            runtime.observations = kept
            coordinator._local_updated()
            clock.advance(1)
            runtime.observations = [*kept, *back]
            coordinator._local_updated()
            clock.advance(0.5)
        clock.advance(10)
        yield f"readings gone and back {name}"


async def _run(
    hass: HomeAssistant, freezer: Any, spacing: float
) -> tuple[list[tuple[str, dict[str, Any]]], list[Any]]:
    freezer.move_to(CLOUD_TIME)
    found = []
    with _plant(hass, False) as (entry, _, _):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        coordinator = source_of(entry)
        pacer = coordinator._local_passes
        pacer.spacing = spacing
        clock = Manual(pacer)
        seen = _record(coordinator)
        runtime = coordinator.local_selection._runtime
        for name in _scenario(coordinator, runtime, clock):
            await hass.async_block_till_done()
            found.append((name, dump(hass)))
        del coordinator.async_update_listeners
        assert await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
    return found, seen


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_states_after_pacing_are_the_states_without_it(
    hass: HomeAssistant, freezer: Any
) -> None:
    at_once, passes_at_once = await _run(hass, freezer, 0.0)
    paced, passes_paced = await _run(hass, freezer, LOCAL_PASS_SPACING)
    for (name, expected), (_, actual) in zip(at_once, paced, strict=True):
        differing = sorted(
            entity_id
            for entity_id in expected.keys() | actual.keys()
            if expected.get(entity_id) != actual.get(entity_id)
        )
        assert not differing, [
            (name, entity_id, expected.get(entity_id), actual.get(entity_id))
            for entity_id in differing[:3]
        ]
    # Far fewer passes; the combined ones still name only the changed paths.
    assert len(passes_paced) * 4 < len(passes_at_once)
    narrowed = [paths for paths in passes_paced if paths is not None]
    assert narrowed and max(len(paths) for paths in narrowed) > 1


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_write_and_its_read_back_refresh_at_once(hass: HomeAssistant) -> None:
    # Not frozen: the write waits for its confirmation on the loop's clock.
    with _plant(hass, False) as (entry, _, _):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        coordinator = source_of(entry)
        pacer = coordinator._local_passes
        clock = Manual(pacer)
        runtime = coordinator.local_selection._runtime
        coordinator.async_update_listeners()  # the baseline of local readings
        clock.advance(10)
        seen = _record(coordinator)

        def change(path: str, value: float, step: int, later: bool = False) -> None:
            runtime.observations = [
                _reading(path, value, step, later=later)
                if o.request.path == path
                else o
                for o in runtime.observations
            ]
            coordinator._local_updated()

        outdoor = "/system/sensors/temperatures/outdoor_t1"
        change(outdoor, 3.5, 1)  # at once
        clock.advance(0.5)
        change(outdoor, 3.6, 2)  # waits
        assert pacer.waiting and len(seen) == 1
        entity = "select.heating_hot_water_1_operating_mode"
        before = hass.states.get(entity)
        assert before is not None
        option = next(
            item for item in before.attributes["options"] if item != before.state
        )
        # The write and its confirmation: shown at once, no timer moved.
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": entity, "option": option},
            blocking=True,
        )
        state = hass.states.get(entity)
        assert state is not None and state.state == option
        written = len(seen)
        assert written > 1
        # The read-back of the written circuit, still within the spacing.
        clock.advance(0.5)
        change("/dhwCircuits/dhw1/actualTemp", 48.0, 30, later=True)
        assert len(seen) == written + 1
        assert seen[-1] is None  # every entity, at once
        assert not pacer.waiting  # and the waiting change went along
        clock.advance(10)
        assert len(seen) == written + 1
        del coordinator.async_update_listeners
        assert await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("end", ["unload", "remove"])
async def test_an_unloaded_entry_leaves_no_waiting_pass(
    hass: HomeAssistant, freezer: Any, end: str
) -> None:
    freezer.move_to(FROZEN)
    with _plant(hass, False) as (entry, _, _):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        coordinator = source_of(entry)
        pacer = coordinator._local_passes  # the loop's own clock and timers
        runtime = coordinator.local_selection._runtime
        coordinator.async_update_listeners()
        seen = _record(coordinator)
        path = _temperatures(coordinator, runtime)[0]
        for step in range(3):
            runtime.observations = [
                _reading(path, 10.0 + step, step) if o.request.path == path else o
                for o in runtime.observations
            ]
            coordinator._local_updated()
        # Within 5 s of the first pass of local readings: all of them wait.
        assert not seen and pacer.waiting
        if end == "unload":
            assert await hass.config_entries.async_unload(entry.entry_id)
        else:
            assert await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
        assert not pacer.waiting
        assert not [
            handle
            for handle in hass.loop._scheduled  # type: ignore[attr-defined]
            if "_due" in repr(handle) and not handle.cancelled()
        ]
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
        await hass.async_block_till_done()
        assert not seen


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_loop_timer_runs_the_combined_pass(
    hass: HomeAssistant, freezer: Any
) -> None:
    """The pacer's own timer of the event loop, not a manual one."""
    freezer.move_to(FROZEN)
    with _plant(hass, False) as (entry, _, _):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        coordinator = source_of(entry)
        runtime = coordinator.local_selection._runtime
        coordinator.async_update_listeners()
        seen = _record(coordinator)
        first, second = _temperatures(coordinator, runtime)[:2]
        for step, path in enumerate((first, second, first)):
            runtime.observations = [
                _reading(path, 10.0 + step, step) if o.request.path == path else o
                for o in runtime.observations
            ]
            coordinator._local_updated()
        # Within 5 s of the baseline pass: they wait for the loop's timer.
        assert not seen
        async_fire_time_changed(
            hass, dt_util.utcnow() + timedelta(seconds=LOCAL_PASS_SPACING + 1)
        )
        await hass.async_block_till_done()
        assert len(seen) == 1
        combined = seen[0]
        assert combined is not None and {first, second} <= combined
        del coordinator.async_update_listeners
        assert await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
