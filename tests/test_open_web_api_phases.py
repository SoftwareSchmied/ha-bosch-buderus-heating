"""OA-4a: the phases of an Open Web API access and the states of its
bindings as pure rules (open_web_api/phases.py, Plan 3.12). No network, no
Home Assistant: times are plain numbers."""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating import plant_access
from custom_components.bosch_buderus_heating.open_web_api.phases import (
    AUTH_CONFIRM_SECONDS,
    BINDING_STATES,
    DENIED_PROBE_SECONDS,
    ENDED_HINT_SECONDS,
    NOT_FOUND_SECONDS,
    NOT_LISTED_SECONDS,
    PERMISSIONS,
    UNSUPPORTED_CHECKS,
    AccessEvent,
    AccessState,
    Action,
    BindingAction,
    BindingEvent,
    BindingTrack,
    Phase,
    PhaseEvent,
    ended_hint,
    next_binding,
    next_permission,
    next_phase,
    note_not_found,
)


def run(state: AccessState, *events: PhaseEvent) -> AccessState:
    for event in events:
        state, _actions = next_phase(state, event)
    return state


def test_the_states_are_those_of_the_runtime() -> None:
    """OA-4a-S01: the binding states and permissions of the rules are the
    values the runtime and the status know (plant_access)."""
    assert BINDING_STATES == plant_access.BINDING_STATES
    assert PERMISSIONS == plant_access.PERMISSIONS


def test_a_single_401_holds_and_only_its_confirmation_asks_for_a_key() -> None:
    """OA-F-35, OA-I-10 (M-72): the first 401 holds the access and asks for a
    confirmation; a confirming 401 before five minutes changes nothing; after
    five minutes it asks for a new key once; a good answer goes on."""
    ready = AccessState(Phase.READY)
    held, actions = next_phase(ready, PhaseEvent(AccessEvent.REJECTED, 100.0, 0))
    assert held.phase is Phase.READY and held.holding and not held.sends
    assert actions == {Action.HOLD, Action.CONFIRM}
    early = PhaseEvent(AccessEvent.CONFIRMED, 100.0 + AUTH_CONFIRM_SECONDS - 1, 0)
    assert next_phase(held, early) == (held, frozenset())
    again = PhaseEvent(AccessEvent.REJECTED, 100.0 + AUTH_CONFIRM_SECONDS, 0)
    assert next_phase(held, again)[0] == held  # only the confirmation counts
    confirmed = PhaseEvent(AccessEvent.CONFIRMED, 100.0 + AUTH_CONFIRM_SECONDS, 0)
    required, actions = next_phase(held, confirmed)
    assert required.phase is Phase.AUTH_REQUIRED and actions == {Action.REAUTH}
    assert next_phase(required, confirmed) == (required, frozenset())
    answered = next_phase(held, PhaseEvent(AccessEvent.ANSWERED, 200.0, 0))[0]
    assert answered.phase is Phase.READY and not answered.holding


def test_auth_required_ends_only_with_a_newer_key() -> None:
    """OA-F-01, OA-I-21 (M-43): nothing but a key of a newer epoch leaves
    auth_required; an event of an older epoch changes nothing."""
    required = AccessState(Phase.AUTH_REQUIRED, epoch=2, auth_required_since=5.0)
    for kind in (AccessEvent.ANSWERED, AccessEvent.UNREACHABLE, AccessEvent.BINDING):
        assert next_phase(required, PhaseEvent(kind, 10.0, 2))[0] == required
    assert next_phase(required, PhaseEvent(AccessEvent.NEW_KEY, 10.0, 2))[0] == required
    renewed, actions = next_phase(required, PhaseEvent(AccessEvent.NEW_KEY, 10.0, 3))
    assert renewed == AccessState(Phase.CONNECTING, epoch=3)
    assert actions == {Action.RESUME}
    held = AccessState(Phase.READY, epoch=3)
    stale = PhaseEvent(AccessEvent.REJECTED, 20.0, 2)
    assert next_phase(held, stale) == (held, frozenset())


def test_switched_off_and_idle_send_nothing() -> None:
    """OA-4a-S02: a switched-off access and one without a binding send
    nothing; a held 401 is dropped with them; a held request is no outage."""
    held = AccessState(Phase.READY, held_since=5.0)
    off = run(held, PhaseEvent(AccessEvent.SWITCHED_OFF, 6.0))
    assert off.phase is Phase.DISABLED and not off.sends and not off.holding
    assert run(off, PhaseEvent(AccessEvent.ANSWERED, 7.0)).phase is Phase.DISABLED
    on = run(off, PhaseEvent(AccessEvent.SWITCHED_ON, 8.0))
    assert on.phase is Phase.CONNECTING and on.sends
    idle = run(on, PhaseEvent(AccessEvent.NO_BINDING, 9.0))
    assert idle.phase is Phase.IDLE and not idle.sends
    ready = AccessState(Phase.READY)
    assert run(ready, PhaseEvent(AccessEvent.DEFERRED, 9.0)) == ready
    assert run(ready, PhaseEvent(AccessEvent.UNREACHABLE, 9.0)).phase is (
        Phase.UNAVAILABLE
    )


def test_the_ended_hint_needs_seven_days_and_a_valid_expiry() -> None:
    """OA-F-34 (a): a key asked for seven days although its expiry date has
    not passed gives the neutral hint; an expired key never does."""
    state = AccessState(Phase.AUTH_REQUIRED, auth_required_since=0.0)
    assert not ended_hint(state, ENDED_HINT_SECONDS - 1, key_expired=False)
    assert ended_hint(state, ENDED_HINT_SECONDS, key_expired=False)
    assert not ended_hint(state, ENDED_HINT_SECONDS, key_expired=True)
    assert not ended_hint(AccessState(Phase.READY), 1e9, key_expired=False)


def test_422_is_checked_after_15_min_1_h_6_h_and_then_daily() -> None:
    """OA-F-07, OA-F-32, OA-F-35: a 422 makes the gateway unsupported; each
    failed check waits for the next stage; the repair comes with the failed
    6-h check, once; an answer makes it ok."""
    assert UNSUPPORTED_CHECKS == (900.0, 3600.0, 21600.0, 86400.0)
    track, actions = next_binding(BindingTrack(), BindingEvent.UNSUPPORTED, now=0.0)
    assert track.state == "gateway_unsupported" and track.check_at == 900.0
    assert not track.sends and not actions and not track.due(899.0)
    now, waits, repairs = 900.0, [], []
    for _check in range(5):
        track, actions = next_binding(track, BindingEvent.PROBE_FAILED, now=now)
        assert track.check_at is not None
        waits.append(track.check_at - now)
        repairs.append(BindingAction.REPAIR in actions)
        now = track.check_at
    assert waits == [3600.0, 21600.0, 86400.0, 86400.0, 86400.0]
    assert repairs == [False, False, True, False, False]
    assert next_binding(track, BindingEvent.ANSWERED, now=now)[0] == BindingTrack()


def test_a_403_to_a_whole_request_asks_the_list_once() -> None:
    """OA-F-36, OA-F-05: a 403 to a whole request asks the list; listed means
    access_denied (probed daily), missing means not_listed (looked for
    hourly); a not_listed gateway listed again is ok."""
    track, actions = next_binding(BindingTrack(), BindingEvent.FORBIDDEN, now=0.0)
    assert track.listing and track.sends and actions == {BindingAction.LIST_GATEWAYS}
    denied = next_binding(track, BindingEvent.LISTED, now=10.0)[0]
    assert denied.state == "access_denied" and denied.check_at == 10.0 + (
        DENIED_PROBE_SECONDS
    )
    again = next_binding(denied, BindingEvent.FORBIDDEN, now=denied.check_at)[0]
    assert again.state == "access_denied" and not again.listing
    missing = next_binding(track, BindingEvent.NOT_LISTED, now=10.0)[0]
    assert missing.state == "not_listed" and missing.check_at == 10.0 + (
        NOT_LISTED_SECONDS
    )
    assert next_binding(missing, BindingEvent.LISTED, now=20.0)[0] == BindingTrack()
    assert next_binding(BindingTrack(), BindingEvent.LISTED, now=0.0)[0] == (
        BindingTrack()
    )


def test_504_makes_only_this_gateway_offline() -> None:
    """OA-F-13: a 504 makes the gateway offline; it still sends (the cadence
    goes on); its next answer makes it ok."""
    offline = next_binding(BindingTrack(), BindingEvent.OFFLINE, now=0.0)[0]
    assert offline.state == "gateway_offline" and offline.sends
    assert next_binding(offline, BindingEvent.ANSWERED, now=1.0)[0] == BindingTrack()


@pytest.mark.parametrize(
    ("method", "status", "sent", "expected"),
    [
        ("PUT", 403, 1, "read_only"),
        ("PUT", 204, 1, "read_write"),
        ("GET", 403, 1, "unknown"),
        ("GET", 200, 1, "unknown"),
        ("PUT", 403, 0, "unknown"),
        ("PUT", 500, 1, "unknown"),
    ],
)
def test_only_a_403_to_a_put_makes_the_key_read_only(
    method: str, status: int, sent: int, expected: str
) -> None:
    """OA-U-33 (M-68): the first 403 to a PUT makes the key read-only, a good
    PUT read-write; a GET never changes it, nor an answer of an older key."""
    found = next_permission(
        "unknown", method=method, status=status, sent_epoch=sent, epoch=1
    )
    assert found == expected


def test_a_404_withdraws_a_path_only_after_two_cycles_an_hour_apart() -> None:
    """OA-F-35 (M-72): one 404 never withdraws a path; a second one within the
    hour neither; one at least an hour after the first does."""
    found = note_not_found(None, 0.0)
    assert not found.withdrawn
    assert not note_not_found(found, NOT_FOUND_SECONDS - 1).withdrawn
    assert note_not_found(found, NOT_FOUND_SECONDS).withdrawn
