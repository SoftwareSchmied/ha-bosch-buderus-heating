"""ON-2 (OA-ON P5, INV-28/AK-07): no value goes unavailable while the cloud
of a plant changes, with the source of the Open Web API switched on as after
OA-ON (OA-T-29 over all eight ways; its table in tests/test_mode_harness.py
still runs with the source dark until package ON-3).

The old view keeps its entities until the new source published, then they
are hung over (K-4). The entity platform still removes the entity of the old
source and adds that of the new one at the same moment, so the state
unavailable is written for a moment (no time of the clock passes): that rest
is P6/P7 (K4_REST in tests/test_open_web_api_paired_plan.py), S02 names it."""

from __future__ import annotations

from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.const import EVENT_STATE_CHANGED
from homeassistant.core import Event, callback
from homeassistant.helpers import event as ha_event

from custom_components.bosch_buderus_heating.managed_open_web_api import (
    REFUSED,
    OpenWebApiCoordinator,
)
from custom_components.bosch_buderus_heating.managed_pointt import (
    ManagedPointTCoordinator,
)
from custom_components.bosch_buderus_heating.sensor import (
    _SYSTEM_PRESSURE_RANGE_PATH,
    BoschBuderusSensor,
)
from tests.helpers.mode_harness import (
    GATEWAY_ID,
    ModeHarness,
    TransitionEvidence,
    _row_path,
    may_lose_source,
    mode_harness,
    sourceless,
)
from tests.helpers.oa_on4_matrix import couple_ha_time, plant_coordinator
from tests.test_mode_harness import CLOUD_WAYS

pytestmark = pytest.mark.usefixtures("socket_enabled")

DOWN = frozenset({"unavailable", None})
# The fault entities show a state once the new source read the fault list
# (as in OA-5a-N4-S18): at most one wake-up.
FAULT_ENTITIES = (
    "system_fault",
    "system_notifications",
    "active_faults",
    "active_notifications",
)
WAKE_UP = 60.0
# The side finding of ON-2 (76 s): after the first own cycle of a new
# source of the Open Web API beside a local access (OL), a paired reading it
# does not offer and the paired counters stay without a value until the
# first look of its plan at the local inventory (RV-OA-5a-N4 W-1/K-1; a new
# start of the source after LOCAL_FIRST_INTERVALS main intervals), as after
# every start of an OL plant, not only after a cloud change. To the app (AL)
# a reading only the local access reads (the hot gas) shows only within the
# validity of the slow local scan (matrix (b)).
# One short wait of the bridge (ShortWaitBridge, 0.1 s) between the removal
# of an entity and its new add when a view handed over within the Open Web
# API is released (the moment of P6/P7).
NEW_PLAN_MOMENT = 0.5
# Measured over the hour only for the two ways without a local access (with
# the ordered bridge a way with one takes longer than TL-20 allows).
HOUR_WAYS = ("A-O", "O-A")
# A reading the Open Web API of the test plant delivers (S20).
OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
# The further readings a combined entity needs besides the path of its
# object (sensor._pressure_status_description: the pressure and its range).
_FURTHER_INPUTS: dict[str, tuple[str, ...]] = {
    "system_pressure_status": (_SYSTEM_PRESSURE_RANGE_PATH,),
}
P6_P7 = (
    "ON-2 P6/P7 (K4_REST): the entity platform removes the entity of the old "
    "source and adds that of the new one when the published source changes, "
    "so the state unavailable is written for a moment (no time of the clock)"
)


def couple_timers(harness: ModeHarness, monkeypatch: pytest.MonkeyPatch) -> None:
    """The point-in-time timers of Home Assistant on the test clock as well
    with ``couple_ha_time`` (RV-ON-2 W-1): they count from time.time, which
    the test clock does not move, so a timer set after some test time fired
    that much later."""
    bridge = harness.bridge

    def utcnow() -> datetime:
        return bridge.start + timedelta(seconds=bridge.elapsed)

    def stamp() -> float:
        return utcnow().timestamp()

    monkeypatch.setattr(ha_event, "time", SimpleNamespace(time=stamp))
    monkeypatch.setattr(ha_event, "time_tracker_timestamp", stamp)
    monkeypatch.setattr(ha_event, "time_tracker_utcnow", utcnow)


def _spells(changes: list[tuple[float, str | None]], end: float) -> list[float]:
    """How long each spell of unavailable (or no entity) lasted (time of the
    clock; 0 for a state written and replaced at the same moment)."""
    spells: list[float] = []
    since: float | None = None
    for at, state in changes:
        if state in DOWN and since is None:
            since = at
        elif state not in DOWN and since is not None:
            spells.append(at - since)
            since = None
    if since is not None:
        spells.append(end - since)
    return spells


async def _through_the_change(
    hass: Any,
    hass_storage: Any,
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    way: str,
    *,
    whole: bool = False,
    ordered: bool = False,
) -> tuple[dict[str, list[float]], set[str]]:
    """The spells of each entity shown with a value before the change of
    the way (less those that may lose their source and stay unavailable
    without one, 3.16), and the entities that were down at all: through the
    hand-over, up to the end of the first own cycle of the new source of the
    plant (from then on it shows what it read itself); ``whole``: up to the
    end of the change (its hour included), less the values the new cloud
    does not deliver at the end; ``ordered``: with the bridge that fires
    each timer at its test time."""
    start, steps = CLOUD_WAYS[way]
    changes: dict[str, list[tuple[float, str | None]]] = {}
    took: list[float] = []
    cycle = ManagedPointTCoordinator._async_update_data

    async def own_cycle(self: ManagedPointTCoordinator) -> Any:
        carried = bool(self._carried)
        try:
            return await cycle(self)
        finally:
            if carried:
                took.append(harness.clock.monotonic())

    monkeypatch.setattr(ManagedPointTCoordinator, "_async_update_data", own_cycle)
    harness = mode_harness(
        hass, start, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    # A measurement of times (OA-T1d-S21): each timer at its own test time.
    # Up to the first own cycle the hold does not depend on the time (the old
    # view until the new source published, then the carried values), so the
    # old bridge is enough there; over the hour after it a timer 0 to 1 s
    # late on the loop's real time made a spell depend on the load.
    harness.bridge.ordered = ordered
    # RV-ON-2 W-1: Home Assistant's time follows the test clock, so a value
    # held or carried over outlives its validity as on a running system.
    couple_ha_time(harness, monkeypatch)
    couple_timers(harness, monkeypatch)
    async with harness:
        await harness.advance(300, step=60)
        shown = {
            state.entity_id
            for state in hass.states.async_all()
            if state.state != "unavailable"
        }
        took.clear()

        @callback
        def record(event: Event[Any]) -> None:
            new = event.data.get("new_state")
            changes.setdefault(event.data["entity_id"], []).append(
                (harness.clock.monotonic(), None if new is None else new.state)
            )

        stop = hass.bus.async_listen(EVENT_STATE_CHANGED, record)
        try:
            evidence = await harness.change(steps, restart=False)
        finally:
            stop()
        end = harness.clock.monotonic()
        # A value the new cloud does not deliver at all is lost, not handed
        # over: the table of the cloud change judges it (P1 of OA-T-06/T-10,
        # HEAT_DEMAND_LOST), not INV-28.
        lost = {
            entity_id
            for entity_id in shown
            if (state := hass.states.get(entity_id)) is None
            or state.state == "unavailable"
        }
        undelivered = _undelivered(hass, harness, evidence)
    assert evidence.before.entities, "nothing to check"
    if not whole:
        assert took, "the new source of the plant took no view over"
        # Decision A (OA-LL-N10/N11, K-4, ON-2-T2): an entity of a path the
        # new cloud does not deliver is unavailable from the first
        # publication of the new source on, not handed over; still down at
        # the end of the change, the table of the cloud change judges it
        # (OFFER_LACKING_*, REFUSED_READINGS of FOUND_WITH_SOURCE), not
        # INV-28. Any other entity is measured up to the first own cycle.
        end, lost = took[0], lost & undelivered
    exempt = {
        entity_id
        for entity_id in sourceless(evidence.after)
        if may_lose_source(evidence, entity_id)
    }
    spells = {
        entity_id: _spells(
            [item for item in changes.get(entity_id, []) if item[0] <= end], end
        )
        for entity_id in shown - exempt - lost
    }
    down = {entity_id for entity_id, found in spells.items() if found}
    return spells, down


def _undelivered(
    hass: Any, harness: ModeHarness, evidence: TransitionEvidence
) -> set[str]:
    """The entities before the change whose path (or a further reading a
    combined entity needs) the Open Web API at the end does not deliver:
    outside its positive list (``gateway.offers``) or refused by its gateway
    (REFUSED). Empty at an end without it."""
    if "O" not in harness.current_mode():
        return set()
    offers = plant_coordinator(harness).view_capabilities.gateway.offers
    refused = hass.data.get(REFUSED, {}).get(GATEWAY_ID, set())
    return {
        row["entity_id"]
        for key, row in evidence.before.entities.items()
        if (path := _row_path(evidence.before, key)) is not None
        and any(
            not offers(item) or item in refused
            for item in (path, *_FURTHER_INPUTS.get(key[1].partition(":")[2], ()))
        )
    }


def _too_long(
    spells: dict[str, list[float]], moment: float = 0.0
) -> list[tuple[str, list[float]]]:
    """The entities unavailable for longer than ``moment`` (the fault
    entities: for a wake-up or longer)."""
    return sorted(
        (entity_id, found)
        for entity_id, found in spells.items()
        if any(
            spell >= WAKE_UP if entity_id.endswith(FAULT_ENTITIES) else spell > moment
            for spell in found
        )
    )


@pytest.mark.parametrize("way", list(CLOUD_WAYS))
async def test_oa_on_2_s01_no_value_goes_unavailable_while_the_cloud_changes(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch, way
) -> None:
    """OA-ON-2-S01 (OA-T-29, B-054, INV-28, AK-07; the source of the Open Web
    API on): over the four cloud directions and the ways through a state
    between two steps no entity that shows a value is unavailable for any
    time of the clock while the view of the plant goes from the old cloud to
    the new one (every state change is recorded, up to the end of the first
    own cycle of the new source): the old view stays shown until the new
    source published, is hung over then (K-4) and the new source shows the
    values and controls carried over until it read them itself. The fault
    entities show a state once the new source read the fault list (at most
    a wake-up). Exempt is only an entity that may lose its source in the
    change and stays unavailable without one (3.16). Before, the entities of
    the old cloud went unavailable at the change and stayed so until the new
    cloud had read."""
    spells, _ = await _through_the_change(
        hass, hass_storage, tmp_path, monkeypatch, way
    )
    lost = _too_long(spells)
    assert not lost, (len(lost), lost[:20])


async def test_oa_on_2_s01_a_delivered_value_down_to_the_end_is_measured(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch
) -> None:
    """OA-ON-2-S01 (ON-2-T3, the strictness of its exception): a sensor of
    a path the Open Web API delivers (the outdoor temperature) that goes
    unavailable with the first publication of the new source and stays so
    up to the end of the change is measured, not left to the table: only an
    entity of a path the new cloud does not deliver is (decision A)."""
    held: set[str] = set()
    available = BoschBuderusSensor.available

    def broken(self: BoschBuderusSensor) -> bool:
        if (
            isinstance(self.coordinator, OpenWebApiCoordinator)
            and self.entity_description.resource_path == OUTDOOR
        ):
            if self.entity_id is not None:
                held.add(self.entity_id)
            return False
        return available.fget(self)  # type: ignore[attr-defined]

    monkeypatch.setattr(BoschBuderusSensor, "available", property(broken))
    spells, _ = await _through_the_change(
        hass, hass_storage, tmp_path, monkeypatch, "A-O"
    )
    assert held, "no sensor of the outdoor temperature"
    found = dict(_too_long(spells))
    assert held <= set(found), (sorted(held), sorted(found)[:20])


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=P6_P7)
@pytest.mark.parametrize("way", ["A-O", "O-A"])
async def test_oa_on_2_s02_no_value_is_unavailable_for_a_moment(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch, way
) -> None:
    """OA-ON-2-S02 (INV-28, the rest P6/P7): through the hand-over no entity
    shown with a value writes the state unavailable at all, also not for a
    moment."""
    _, down = await _through_the_change(hass, hass_storage, tmp_path, monkeypatch, way)
    assert not down, (len(down), sorted(down)[:20])


# OA-LL-N10 settled the gap of the energy collections (decision A: a path
# the Open Web API refused is not read again; XPASS since N10): S03 holds on
# both ways.
@pytest.mark.parametrize("way", HOUR_WAYS)
async def test_oa_on_2_s03_no_value_goes_unavailable_in_the_hour_after(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch, way
) -> None:
    """OA-ON-2-S03 (OA-T-29 over its whole window, a measurement with the
    ordered bridge): also in the hour after the change no entity that still
    shows a value at its end was unavailable for some time of the clock (a
    value the new cloud does not deliver is judged by the table of the cloud
    change). The new start of the source of the Open Web API for the new
    plan after its first complete discovery (RV-OA-5b K4, side finding of
    ON-2: 36-38 entities about 76-90 s after the start) removes the entities
    of the view it handed over and adds them anew when that view is released:
    the moment of K4_REST/P6-P7 (one short wait, 0.1 s). The ways with a
    local access are measured up to the first own cycle (S01); after it
    (owner ON-3): a paired reading the Open Web API does not offer and the
    paired counters wait for the first look of its plan (W-1), and to the app (AL)
    a reading only the local access reads shows only within the validity of
    the slow local scan."""
    spells, _ = await _through_the_change(
        hass, hass_storage, tmp_path, monkeypatch, way, whole=True, ordered=True
    )
    lost = _too_long(spells, NEW_PLAN_MOMENT)
    assert not lost, (len(lost), lost[:20])
