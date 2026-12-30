"""ON-2-N1 (RV-ON-2 round 0, K-1/K-2/W-1): the hand-over of a cloud change
holds each value only within its validity (AENDERUNGEN 0f no. 27: "without a
gap" does not mean "beyond the validity").

- K-1: while the next source of the plant hangs before it published (here
  its gateway list does not answer), the old view keeps each value up to the
  end of its validity, then the entity is unavailable; the hand-over ends
  once no value is valid any more, at the latest after HAND_OVER_LIMIT.
- K-2: the values the new source carries over end at the end of their
  validity in the view they came from, at that moment (a timer of their
  own), also while the first own cycle of the new source hangs; a path the
  new cloud does not read ends the same way; the carried values go once the
  new source read the path and at the end.
- W-1 (Runde 1): a new source that fails before it published ends the
  hand-over of the view handed to it at once (S21, A -> O and O -> A).
- W-1: every timer on the test clock, Home Assistant's time with it
  (``couple_ha_time``), and the point-in-time timers of Home Assistant too
  (``couple_timers`` of tests/test_oa_on2_handover.py).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable
from datetime import datetime
from typing import Any

import pytest
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating.managed_open_web_api import (
    REFUSED,
    OpenWebApiSource,
    _path_keys,
)
from custom_components.bosch_buderus_heating.managed_pointt import (
    HAND_OVER_LIMIT,
    ManagedPointTCoordinator,
    PointTSource,
)
from tests.helpers.mode_harness import GATEWAY_ID, ModeHarness, mode_harness
from tests.helpers.oa_on4_matrix import couple_ha_time, plant_coordinator
from tests.test_oa_on2_handover import couple_timers

pytestmark = pytest.mark.usefixtures("socket_enabled")

DOWN = frozenset({"unavailable", None})
# The timer of the coordinator fires one second after a validity ended
# (VALIDITY_TIMER_MARGIN); the ordered bridge runs it at its test time.
EARLY, LATE = 1.0, 2.5
CHANGE = "cloud_change_to_open_web_api"
# S20 (ON-2-T2: a fixed set instead of the threshold 10): the paths of the
# documents of the test plant (20) the Open Web API shows 600 s after it
# answered again, measured 13 (12.3); the containers and the readings
# without an enabled entity of their own are no such path.
SERVED_AFTER_A_RELOAD: frozenset[str] = frozenset(
    {
        "/dhwCircuits/dhw1/actualTemp",
        "/dhwCircuits/dhw1/charge",
        "/dhwCircuits/dhw1/chargeDuration",
        "/dhwCircuits/dhw1/operationMode",
        "/heatSources/additionalHeater/operationMode",
        "/heatSources/emon/totalConsumption",
        "/heatSources/hs1/workingTime",
        "/heatSources/returnTemperature",
        "/heatSources/systemPressure",
        "/heatingCircuits/hc1/manualRoomSetpoint",
        "/heatingCircuits/hc1/operationMode",
        "/system/awayMode/enabled",
        "/system/sensors/temperatures/outdoor_t1",
    }
)


def _hang_gateways(monkeypatch: pytest.MonkeyPatch, release: asyncio.Event) -> None:
    """The new source of the Open Web API does not get its gateway list: it
    never publishes (K-1)."""
    original = OpenWebApiSource._gateways

    async def hanging(self: OpenWebApiSource, *args: Any) -> Any:
        await release.wait()
        return await original(self, *args)

    monkeypatch.setattr(OpenWebApiSource, "_gateways", hanging)


def _hang_first_cycle(monkeypatch: pytest.MonkeyPatch, release: asyncio.Event) -> None:
    """The source that took a view over published from the stored inventory,
    but its first own cycle does not end (K-2)."""
    original = ManagedPointTCoordinator._async_update_data

    async def hanging(self: ManagedPointTCoordinator) -> Any:
        if self._carried:
            await release.wait()
        return await original(self)

    monkeypatch.setattr(ManagedPointTCoordinator, "_async_update_data", hanging)


def _paths_of_sensors(hass: Any, domain: str = "sensor") -> dict[str, str]:
    """The entity of a domain for each path of the plant (its unique ID is
    the path; a control's ends with ``:control``)."""
    prefix = f"{GATEWAY_ID}:"
    return {
        "/"
        + entry.unique_id.removeprefix(prefix)
        .removesuffix(":control")
        .replace(":", "/"): entry.entity_id
        for entry in er.async_get(hass).entities.values()
        if entry.domain == domain and entry.unique_id.startswith(prefix)
    }


def _served(hass: Any, coordinator: Any, documents: Any) -> set[str]:
    """The paths the Open Web API offers (its documents) with a value of
    the coordinator that an enabled entity shows: its unique ID starts with
    one of the keys of the path (``_path_keys``)."""
    prefix = f"{GATEWAY_ID}:"
    shown = [
        entry.unique_id.removeprefix(prefix)
        for entry in er.async_get(hass).entities.values()
        if entry.unique_id.startswith(prefix)
        and entry.disabled_by is None
        and (state := hass.states.get(entry.entity_id)) is not None
        and state.state not in DOWN
    ]
    return {
        path
        for path, snapshot in (coordinator.data or {}).items()
        if path in documents
        and snapshot.available
        # A container (its references) names no reading of its own.
        and not snapshot.resource.references
        and any(
            unique == key or unique.startswith(f"{key}:")
            for key in _path_keys(path)
            for unique in shown
        )
    }


def _keyed_sensors(hass: Any, paths: Iterable[str]) -> dict[str, str]:
    """The sensor of each path whose unique ID is one of the keys of the
    path (``_path_keys``: the semantic IDs of the main readings)."""
    prefix = f"{GATEWAY_ID}:"
    by_key = {
        entry.unique_id.removeprefix(prefix): entry.entity_id
        for entry in er.async_get(hass).entities.values()
        if entry.domain == "sensor" and entry.unique_id.startswith(prefix)
    }
    return {
        path: entity_id
        for path in paths
        for key in sorted(_path_keys(path))
        if (entity_id := by_key.get(key)) is not None
    }


def _first_down(changes: list[tuple[float, str | None]]) -> float | None:
    """When the entity went unavailable for some time of the clock (a state
    written and replaced at the same moment does not count, P6/P7)."""
    since: float | None = None
    for at, state in changes:
        if state in DOWN and since is None:
            since = at
        elif state not in DOWN and since is not None:
            if at > since:
                return since
            since = None
    return since


class _Run:
    """A change A -> O with the source of the Open Web API on, the ordered
    bridge and the coupled clocks; the state changes of every entity after
    the step, in seconds of the clock since the step."""

    def __init__(self, harness: ModeHarness) -> None:
        self.harness = harness
        self.changes: dict[str, list[tuple[float, str | None]]] = {}
        self.start = 0.0
        self.moment = dt_util.utcnow()

    def at(self, moment: datetime) -> float:
        """A time of Home Assistant in seconds of the clock since the step."""
        return (moment - self.moment).total_seconds()

    def down(self, entity_id: str) -> float | None:
        return _first_down(self.changes.get(entity_id, []))


async def _change(
    hass: Any,
    hass_storage: Any,
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    check: Callable[[_Run, ManagedPointTCoordinator, set[str]], Awaitable[None]],
    *,
    hang: Callable[[pytest.MonkeyPatch, asyncio.Event], None] | None = None,
    prepare: Callable[[Any, ManagedPointTCoordinator], None] | None = None,
) -> None:
    release = asyncio.Event()
    if hang is not None:
        hang(monkeypatch, release)
    harness = mode_harness(
        hass, "A", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    harness.bridge.ordered = True
    couple_ha_time(harness, monkeypatch)
    couple_timers(harness, monkeypatch)
    run = _Run(harness)
    async with harness:
        await harness.advance(300, step=60)
        old = plant_coordinator(harness)
        shown = {
            state.entity_id
            for state in hass.states.async_all()
            if state.state not in ("unavailable", "unknown")
        }
        if prepare is not None:
            prepare(harness, old)

        @callback
        def record(event: Event[Any]) -> None:
            new = event.data.get("new_state")
            run.changes.setdefault(event.data["entity_id"], []).append(
                (
                    harness.clock.monotonic() - run.start,
                    None if new is None else new.state,
                )
            )

        stop = hass.bus.async_listen(EVENT_STATE_CHANGED, record)
        try:
            run.start, run.moment = harness.clock.monotonic(), dt_util.utcnow()
            await harness.run_step(CHANGE)
            await check(run, old, shown)
        finally:
            stop()
            release.set()
            await harness.advance(60, step=30)


def _late_or_early(
    run: _Run, expected: dict[str, float], paths: dict[str, str], shown: set[str]
) -> tuple[list[tuple[str, float, float | None]], int]:
    """The shown sensors of the expected paths that did not go unavailable
    at the expected time, and how many were checked."""
    checked = [
        (entity_id, end)
        for path, end in expected.items()
        if (entity_id := paths.get(path)) in shown
    ]
    wrong = [
        (entity_id, round(end, 1), run.down(entity_id))
        for entity_id, end in checked
        if (down := run.down(entity_id)) is None
        or not end - EARLY <= down <= end + LATE
    ]
    return sorted(wrong), len(checked)


async def test_oa_on_2_s17_a_hanging_new_source_ends_the_old_values_with_their_validity(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch
) -> None:
    """OA-ON-2-S17 (K-1, AENDERUNGEN 0f no. 27, INV-28): the new source of the
    plant does not publish; each value of the old view is shown up to the
    end of its validity and its sensor is unavailable from then on (the
    timer of the view runs on after its cloud work stopped); the hand-over
    ends once no value is valid any more, at the latest after
    HAND_OVER_LIMIT, and the view is released (no local access)."""

    async def check(run: _Run, old: ManagedPointTCoordinator, shown: set[str]) -> None:
        runtime = run.harness.entry.runtime_data.connections
        assert old._handing_over
        assert old._hand_over_until is not None
        until = run.at(old._hand_over_until)
        assert 0 < until <= HAND_OVER_LIMIT.total_seconds() + LATE
        expected, beyond = {}, 0
        for path in old.data or {}:
            held = old.displayed_cloud_snapshot(path)
            if held is None or not held.available or held.last_success is None:
                continue
            validity = old.validity_limit(held)
            end = until if validity is None else run.at(held.last_success + validity)
            beyond += end > until
            expected[path] = min(end, until)
        assert beyond, "no value outlives the limit of a hand-over"
        assert min(expected.values()) < 600, "no value ends early"
        await run.harness.advance(HAND_OVER_LIMIT.total_seconds() + 300, step=60)
        wrong, checked = _late_or_early(run, expected, _paths_of_sensors(hass), shown)
        assert checked >= 10, checked
        assert not wrong, (len(wrong), wrong[:15])
        # The controls show the stored reading while the last cycle of their
        # view succeeded (held_readings): they end with it all the same.
        controls: list[tuple[str, float, float | None]] = []
        count = 0
        for domain in ("number", "select", "switch"):
            found, checked = _late_or_early(
                run, expected, _paths_of_sensors(hass, domain), shown
            )
            controls += found
            count += checked
        assert count >= 3, count
        assert not controls, (len(controls), controls[:15])
        assert not old._handing_over
        assert runtime.view_holder(old.source.binding_id, old) is None
        assert old._hand_over_unsub is None
        assert old._validity_unsub is None

    await _change(hass, hass_storage, tmp_path, monkeypatch, check, hang=_hang_gateways)


async def test_oa_on_2_s18_carried_values_end_with_their_validity(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch
) -> None:
    """OA-ON-2-S18 (K-2): the new source published and carries the values of
    the old view over, but its first own cycle does not end; each carried
    value ends at the end of its validity in the old view, its sensor is
    unavailable at that moment (not at the next update), and no carried
    value is left at the end."""

    async def check(run: _Run, old: ManagedPointTCoordinator, shown: set[str]) -> None:
        new = plant_coordinator(run.harness)
        assert new is not old and new._carried
        expected = {path: run.at(end) for path, end in new._carried_ends.items()}
        assert all(
            end <= HAND_OVER_LIMIT.total_seconds() + LATE for end in expected.values()
        )
        assert min(expected.values()) < 600, "no value ends early"
        await run.harness.advance(HAND_OVER_LIMIT.total_seconds() + 300, step=60)
        # ON-2-T2: the sensors of the carried paths by their keys (the main
        # readings have semantic unique IDs, _path_keys); K-4 carries only
        # paths the Open Web API offers.
        sensors = {**_paths_of_sensors(hass), **_keyed_sensors(hass, expected)}
        wrong, checked = _late_or_early(run, expected, sensors, shown)
        assert checked >= 10, checked
        assert not wrong, (len(wrong), wrong[:15])
        assert not new._carried and not new._carried_ends

    await _change(
        hass, hass_storage, tmp_path, monkeypatch, check, hang=_hang_first_cycle
    )


async def test_oa_on_2_s19_carried_values_go_once_the_new_source_read_them(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch
) -> None:
    """OA-ON-2-S19 (K-2): with a new source that runs, a carried value goes
    as soon as the new source read its path itself (also in vain: its own
    state is shown then), and at the end of the hand-over no carried value
    is left, neither with that source nor with the one of the new read plan
    after its first complete discovery. (The simulated plant of the Open Web
    API reads every path of the inventory in its first cycle; a path it does
    not read at all ends with its validity as in S18.)"""

    async def check(run: _Run, old: ManagedPointTCoordinator, shown: set[str]) -> None:
        harness = run.harness
        new = plant_coordinator(harness)
        assert new is not old and new._carried
        carried = dict(new._carried)
        await harness.advance(60, step=30)
        read = {
            path
            for path, snapshot in (new.data or {}).items()
            if path in carried
            and snapshot.last_attempt is not None
            and snapshot.last_attempt > (carried[path].last_success or run.moment)
        }
        assert len(read) >= 10, len(read)
        assert not read & set(new._carried), sorted(read & set(new._carried))[:10]
        await harness.advance(HAND_OVER_LIMIT.total_seconds() + 240, step=60)
        latest = plant_coordinator(harness)
        assert not latest._carried and not new._carried
        assert not latest._carried_ends and not new._carried_ends

    await _change(hass, hass_storage, tmp_path, monkeypatch, check)


async def test_oa_on_2_s20_a_reload_during_the_hand_over(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch
) -> None:
    """OA-ON-2-S20 (K-1): a reload of the entry while the old view hands over
    to a source that hangs ends the hand-over with the view (no timer of it
    runs on); the entry starts anew without a carried value, and once the
    Open Web API answers its values are shown."""

    async def check(run: _Run, old: ManagedPointTCoordinator, shown: set[str]) -> None:
        harness = run.harness
        await harness.advance(120, step=30)
        assert old._handing_over and old._hand_over_unsub is not None
        assert harness.entry is not None
        assert await hass.config_entries.async_reload(harness.entry.entry_id)
        await harness.advance(60, step=30)
        assert old._hand_over_unsub is None and old._validity_unsub is None
        runtime = harness.entry.runtime_data.connections
        assert runtime.view_holder(old.source.binding_id, old) is None
        release.set()
        await harness.advance(600, step=60)
        new = plant_coordinator(harness)
        assert new is not old and not new._carried
        # ON-2-T (RV-OA-LL round 10, point 6): the paths the Open Web API
        # offers and answered, each shown by an enabled entity of its keys
        # (the main readings have semantic unique IDs, _path_keys).
        served = _served(hass, new, harness.simulator.gateway.documents)
        assert served == SERVED_AFTER_A_RELOAD, sorted(served ^ SERVED_AFTER_A_RELOAD)

    release = asyncio.Event()

    def hang(patch: pytest.MonkeyPatch, _release: asyncio.Event) -> None:
        _hang_gateways(patch, release)

    await _change(hass, hass_storage, tmp_path, monkeypatch, check, hang=hang)


# RV-ON-2 Runde 1 W-1: the way, its start, the step and the source of the
# new cloud, made to fail before it published.
FAILING_WAYS: dict[str, tuple[str, str, type]] = {
    "A-O": ("A", CHANGE, OpenWebApiSource),
    "O-A": ("O", "cloud_change_to_app", PointTSource),
}
# The failure path runs within the first step of the bridge after the
# change; a value of the old view would otherwise be held up to its
# validity or the limit of the hand-over (minutes).
AT_ONCE = 5.0


@pytest.mark.parametrize("way", sorted(FAILING_WAYS))
async def test_oa_on_2_s21_a_failing_new_source_ends_the_hand_over_at_once(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch, way
) -> None:
    """OA-ON-2-S21 (RV-ON-2 Runde 1 W-1, INV-28/AK-07): the new source of the
    plant fails before it published (its gateway list fails): the view
    handed to it ends its hand-over at once as a cloud that stopped now, not
    with its timer; without a local access it is released, its sensors and
    controls are unavailable at once, and a change is refused as with a
    stopped cloud, no longer held for the hand-over."""
    start, step, kind = FAILING_WAYS[way]
    harness = mode_harness(
        hass, start, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    harness.bridge.ordered = True
    couple_ha_time(harness, monkeypatch)
    couple_timers(harness, monkeypatch)
    run = _Run(harness)
    failed: list[float] = []
    async with harness:
        await harness.advance(300, step=60)
        old = plant_coordinator(harness)
        assert harness.entry is not None
        runtime = harness.entry.runtime_data.connections
        domains = ("sensor", "number", "select", "switch")
        watched = {
            entity_id
            for domain in domains
            for entity_id in _paths_of_sensors(hass, domain).values()
            if (state := hass.states.get(entity_id)) is not None
            and state.state not in ("unavailable", "unknown")
        }

        async def failing(self: Any, *args: Any) -> Any:
            failed.append(harness.clock.monotonic() - run.start)
            raise RuntimeError("the gateway list of the new cloud fails")

        monkeypatch.setattr(kind, "_gateways", failing)

        @callback
        def record(event: Event[Any]) -> None:
            new = event.data.get("new_state")
            run.changes.setdefault(event.data["entity_id"], []).append(
                (
                    harness.clock.monotonic() - run.start,
                    None if new is None else new.state,
                )
            )

        stop = hass.bus.async_listen(EVENT_STATE_CHANGED, record)
        try:
            run.start, run.moment = harness.clock.monotonic(), dt_util.utcnow()
            await harness.run_step(step)
            await harness.advance(AT_ONCE + 5, step=1)
        finally:
            stop()
        assert failed, "the new source did not fail"
        assert min(failed) < AT_ONCE, failed
        assert not old._handing_over
        assert old._hand_over_unsub is None
        assert runtime.view_holder(old.source.binding_id, old) is None
        assert not old.cloud_holding()
        assert old._cloud_down()[0] == "cloud_stopped"
        assert len(watched) >= 10, len(watched)
        held = sorted(
            (entity_id, run.down(entity_id))
            for entity_id in watched
            if (down := run.down(entity_id)) is None or down > min(failed) + AT_ONCE
        )
        assert not held, (len(held), held[:15])


async def test_oa_on_2_s23_no_value_of_a_path_the_open_web_api_lacks_is_carried(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch
) -> None:
    """OA-ON-2-S23 (K-4, P12, RV-OA-LL round 10 point 3, decision A): the
    source of the Open Web API carries over no value of the app's view of a
    path it does not offer (outside its positive list) or refused: such a
    value would show the app's number up to HAND_OVER_LIMIT although the
    path is never read; its entity (the heating temperature of circuit 1,
    the compressor status) is unavailable from the first publication on,
    also while the first own cycle of the new source hangs."""

    noted: list[tuple[str, str]] = []

    def refuse_one(harness: Any, old: ManagedPointTCoordinator) -> None:
        # A path the Open Web API offers and refused earlier in this Home
        # Assistant (a former Open Web API source of the gateway noted it;
        # REFUSED lives in hass.data across the entries): a shown sensor of
        # the app's view the Open Web API would carry otherwise.
        documents = harness.simulator.gateway.documents
        sensors = {**_paths_of_sensors(hass), **_keyed_sensors(hass, documents)}
        path = min(
            path
            for path in documents
            if path in (old.data or {})
            and path in sensors
            and (state := hass.states.get(sensors[path])) is not None
            and state.state not in DOWN
        )
        hass.data.setdefault(REFUSED, {}).setdefault(GATEWAY_ID, set()).add(path)
        noted.append((path, sensors[path]))

    async def check(run: _Run, old: ManagedPointTCoordinator, shown: set[str]) -> None:
        harness = run.harness
        await harness.advance(5, step=1)
        new = plant_coordinator(harness)
        assert new is not old and new._carried
        offers = new.view_capabilities.gateway.offers
        refused = new._refused()
        assert all(offers(path) and path not in refused for path in new._carried)
        # The refused path is offered (the filter by the positive list alone
        # would carry it) and its sensor was shown.
        ((path, entity_id),) = noted
        assert offers(path) and path in refused and path not in new._carried, path
        assert new.refuses(path) and not old.refuses(path), path
        assert entity_id in shown, entity_id
        state = hass.states.get(entity_id)
        assert state is not None and state.state in DOWN, (entity_id, state)
        assert set(new._carried_ends) == set(new._carried)
        # The paths of the app's view outside the positive list (the view
        # that handed over is released, its values unavailable now).
        lacking = {path for path in old.data or {} if not offers(path)}
        assert len(lacking) >= 5, sorted(lacking)
        for domain, path in (
            ("number", "/heatingCircuits/hc1/temperatureLevels/comfort2"),
            ("sensor", "/heatSources/compressor/status"),
        ):
            assert path in lacking, path
            entity_id = _paths_of_sensors(hass, domain)[path]
            assert entity_id in shown, entity_id
            state = hass.states.get(entity_id)
            assert state is not None and state.state in DOWN, (entity_id, state)

    await _change(
        hass,
        hass_storage,
        tmp_path,
        monkeypatch,
        check,
        hang=_hang_first_cycle,
        prepare=refuse_one,
    )
