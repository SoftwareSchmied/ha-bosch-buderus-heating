"""Phases of an Open Web API access and states of its bindings, as pure
functions (Plan 3.12, 4.2; PhaseModel MOD-03; package OA-4a).

No state comes from a single answer (Plan 3.12, "kein Dauerzustand aus einer
Einzelantwort"):

- a single 401 of the current key epoch holds the access (no further gateway
  request) and is confirmed with one ``GET /gateways`` after at least five
  minutes; only a 401 of that confirmation asks for a new key
  (``auth_required``, Home Assistant's reauthentication); a good answer goes
  on;
- a 422 to a read makes the gateway ``gateway_unsupported``, checked again
  after 15 min, 1 h, 6 h and then daily; its repair comes after the 6-h check;
- a 403 to a whole request of a gateway asks the list once: a missing
  gateway is ``not_listed`` (asked again at most hourly), a listed one
  ``access_denied`` (probed daily);
- a 404 withdraws a path only after two cycles at least one hour apart;
- the first 403 to a PUT makes the key ``read_only`` (a read-only key always
  answers so); a 403 to a GET never does;
- an answer of an older key epoch changes nothing.

Errors of one gateway stay with that gateway (INV-35): a 504, 422 or a pause
changes only its binding state, never the phase of the access.

``next_phase`` and ``next_binding`` return the new state and the actions the
caller carries out; they never wait, send or read a clock. Imports neither
Home Assistant nor aiohttp (R-15).
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Final, Literal

# A single 401 is confirmed by GET /gateways after at least this time.
AUTH_CONFIRM_SECONDS: Final = 300.0
# F-59 (a): a key refused this long although it has not expired gives a
# neutral hint (the Open Web API may have ended); never a repair by itself.
ENDED_HINT_SECONDS: Final = 7 * 86400.0
# A gateway missing in the list is looked for again at most hourly (OA-F-05).
NOT_LISTED_SECONDS: Final = 3600.0
# A gateway the key may not read is probed once a day.
DENIED_PROBE_SECONDS: Final = 86400.0
# The checks of a gateway the Open Web API does not serve (422): after
# 15 min, 1 h, 6 h, then daily; the repair follows the failed 6-h check.
UNSUPPORTED_CHECKS: Final = (900.0, 3600.0, 21600.0, 86400.0)
UNSUPPORTED_REPAIR_STAGE: Final = 3
# A 404 withdraws a path after two cycles at least this far apart.
NOT_FOUND_SECONDS: Final = 3600.0

type BindingState = Literal[
    "ok", "gateway_offline", "gateway_unsupported", "not_listed", "access_denied"
]
type Permission = Literal["unknown", "read_only", "read_write"]
# The same values as plant_access.BINDING_STATES and PERMISSIONS (test).
BINDING_STATES: Final[tuple[BindingState, ...]] = (
    "ok",
    "gateway_offline",
    "gateway_unsupported",
    "not_listed",
    "access_denied",
)
PERMISSIONS: Final[tuple[Permission, ...]] = ("unknown", "read_only", "read_write")
# The binding states that still send the requests of the cadence.
SENDING: Final = frozenset({"ok", "gateway_offline"})


class Phase(StrEnum):
    """The phase of an access (the names of connection_runtime.ConnectionPhase)."""

    CONNECTING = "connecting"
    READY = "ready"
    UNAVAILABLE = "unavailable"
    AUTH_REQUIRED = "auth_required"
    UNSUPPORTED = "unsupported"
    IDLE = "idle"
    DISABLED = "disabled"
    STOPPED = "stopped"


# The phases in which an access sends (unless it holds after a 401).
_SENDING_PHASES: Final = frozenset({Phase.CONNECTING, Phase.READY, Phase.UNAVAILABLE})


class AccessEvent(StrEnum):
    """What happened to an access."""

    # A good answer to a request with the key (also GET /gateways).
    ANSWERED = "answered"
    # A 401 to a request with the key.
    REJECTED = "rejected"
    # A 401 to the confirming GET /gateways.
    CONFIRMED = "confirmed"
    # 5xx, a timeout or a connection that could not be made (the whole access).
    UNREACHABLE = "unreachable"
    # The gate held a request back: nothing was sent, never an outage.
    DEFERRED = "deferred"
    NEW_KEY = "new_key"
    SWITCHED_OFF = "switched_off"
    SWITCHED_ON = "switched_on"
    NO_BINDING = "no_binding"
    BINDING = "binding"
    NO_FACTORY = "no_factory"
    STOPPED = "stopped"


class Action(StrEnum):
    """What the caller does after a step of the phase."""

    HOLD = "hold"
    CONFIRM = "confirm"
    REAUTH = "reauth"
    RESUME = "resume"
    PROBE = "probe"


@dataclass(frozen=True, slots=True)
class PhaseEvent:
    """One event; ``epoch`` is the key epoch of the request it came from."""

    kind: AccessEvent
    at: float = 0.0
    epoch: int | None = None


@dataclass(frozen=True, slots=True)
class AccessState:
    """The phase of an access with what the rules of Plan 3.12 keep."""

    phase: Phase = Phase.CONNECTING
    epoch: int = 0
    # The time of a 401 that is not confirmed yet (the access holds).
    held_since: float | None = None
    # Since when a new key is asked for (F-59 a).
    auth_required_since: float | None = None

    @property
    def holding(self) -> bool:
        """A single 401 waits for its confirmation: no gateway request."""
        return self.held_since is not None

    @property
    def sends(self) -> bool:
        """Whether gateway requests go out at all."""
        return self.phase in _SENDING_PHASES and not self.holding


def confirmation_due(held_since: float | None, now: float) -> bool:
    """Whether a held 401 may be confirmed now (at least five minutes later);
    also for the checks of a key in the dialog (OA-RES hook)."""
    return held_since is not None and now - held_since >= AUTH_CONFIRM_SECONDS


def ended_hint(state: AccessState, now: float, *, key_expired: bool) -> bool:
    """F-59 (a): a new key has been asked for seven days although the stored
    expiry date has not passed: a neutral hint, no repair."""
    since = state.auth_required_since
    return (
        state.phase is Phase.AUTH_REQUIRED
        and since is not None
        and now - since >= ENDED_HINT_SECONDS
        and not key_expired
    )


_NOTHING: Final[frozenset[Action]] = frozenset()


def next_phase(
    state: AccessState, event: PhaseEvent
) -> tuple[AccessState, frozenset[Action]]:
    """The next state of an access and the actions to carry out."""
    kind = event.kind
    if state.phase is Phase.STOPPED:
        return state, _NOTHING
    if event.epoch is not None and event.epoch < state.epoch:
        return state, _NOTHING  # an answer to an older key changes nothing
    if kind is AccessEvent.STOPPED:
        return AccessState(Phase.STOPPED, state.epoch), _NOTHING
    if kind is AccessEvent.NEW_KEY:
        if event.epoch is None or event.epoch <= state.epoch:
            return state, _NOTHING
        phase = state.phase if state.phase is Phase.DISABLED else Phase.CONNECTING
        return AccessState(phase, event.epoch), frozenset({Action.RESUME})
    if kind is AccessEvent.NO_FACTORY:
        return replace(state, phase=Phase.UNSUPPORTED, held_since=None), _NOTHING
    if state.phase is Phase.UNSUPPORTED:
        return state, _NOTHING
    if kind is AccessEvent.SWITCHED_OFF:
        return replace(state, phase=Phase.DISABLED, held_since=None), _NOTHING
    if state.phase is Phase.DISABLED:
        if kind is AccessEvent.SWITCHED_ON:
            return replace(state, phase=Phase.CONNECTING), frozenset({Action.RESUME})
        return state, _NOTHING
    if kind is AccessEvent.NO_BINDING:
        if state.phase is Phase.AUTH_REQUIRED:
            return state, _NOTHING
        return replace(state, phase=Phase.IDLE, held_since=None), _NOTHING
    if state.phase is Phase.IDLE:
        if kind is AccessEvent.BINDING:
            return replace(state, phase=Phase.CONNECTING), frozenset({Action.RESUME})
        return state, _NOTHING
    if state.phase is Phase.AUTH_REQUIRED:
        return state, _NOTHING  # sends nothing until a new key
    if kind in (AccessEvent.REJECTED, AccessEvent.CONFIRMED):
        if not state.holding:
            held = replace(state, held_since=event.at)
            return held, frozenset({Action.HOLD, Action.CONFIRM})
        if kind is AccessEvent.CONFIRMED and confirmation_due(
            state.held_since, event.at
        ):
            required = AccessState(
                Phase.AUTH_REQUIRED, state.epoch, None, auth_required_since=event.at
            )
            return required, frozenset({Action.REAUTH})
        return state, _NOTHING
    if kind is AccessEvent.ANSWERED:
        if state.phase is Phase.READY and not state.holding:
            return state, _NOTHING
        return replace(state, phase=Phase.READY, held_since=None), frozenset(
            {Action.RESUME}
        )
    if kind is AccessEvent.UNREACHABLE:
        if state.phase is Phase.UNAVAILABLE:
            return state, _NOTHING
        return replace(state, phase=Phase.UNAVAILABLE), frozenset({Action.PROBE})
    return state, _NOTHING  # DEFERRED, a BINDING that changes nothing


# ------------------------------------------------------------ bindings
class BindingEvent(StrEnum):
    """What happened to one gateway of an access."""

    ANSWERED = "answered"  # a good answer of this gateway
    OFFLINE = "offline"  # 504
    UNSUPPORTED = "unsupported"  # 422 to a read
    FORBIDDEN = "forbidden"  # 403 to a whole request of the gateway
    LISTED = "listed"  # the list of the key names the gateway
    NOT_LISTED = "not_listed"  # the list of the key does not name it
    PROBE_FAILED = "probe_failed"  # a due check failed again
    NEW_KEY = "new_key"


class BindingAction(StrEnum):
    """What the caller does after a step of a binding."""

    LIST_GATEWAYS = "list_gateways"
    REPAIR = "repair"


@dataclass(frozen=True, slots=True)
class BindingTrack:
    """The state of one gateway of an access and its next check."""

    state: BindingState = "ok"
    # The checks of a gateway_unsupported done so far.
    stage: int = 0
    check_at: float | None = None
    # A 403 to a whole request: the list is asked once before deciding.
    listing: bool = False
    repair: bool = False

    @property
    def sends(self) -> bool:
        return self.state in SENDING

    def due(self, now: float) -> bool:
        """Whether the check of a gateway that sends nothing is due."""
        return not self.sends and self.check_at is not None and now >= self.check_at


_OK: Final = BindingTrack()
_NO_ACTION: Final[frozenset[BindingAction]] = frozenset()


def _unsupported_after(stage: int) -> float:
    return UNSUPPORTED_CHECKS[min(stage, len(UNSUPPORTED_CHECKS) - 1)]


def next_binding(
    track: BindingTrack, event: BindingEvent, *, now: float
) -> tuple[BindingTrack, frozenset[BindingAction]]:
    """The next state of one gateway of an access."""
    if event in (BindingEvent.ANSWERED, BindingEvent.NEW_KEY):
        return _OK, _NO_ACTION
    if event is BindingEvent.FORBIDDEN:
        if track.sends:
            return replace(track, listing=True), frozenset(
                {BindingAction.LIST_GATEWAYS}
            )
        event = BindingEvent.PROBE_FAILED
    if event is BindingEvent.LISTED:
        if track.listing:
            return (
                BindingTrack("access_denied", check_at=now + DENIED_PROBE_SECONDS),
                _NO_ACTION,
            )
        if track.state == "not_listed":
            return _OK, _NO_ACTION
        return track, _NO_ACTION
    if event is BindingEvent.NOT_LISTED:
        return (
            BindingTrack("not_listed", check_at=now + NOT_LISTED_SECONDS),
            _NO_ACTION,
        )
    if event is BindingEvent.OFFLINE and track.sends:
        return BindingTrack("gateway_offline"), _NO_ACTION
    if event is BindingEvent.UNSUPPORTED and track.sends:
        return (
            BindingTrack("gateway_unsupported", check_at=now + _unsupported_after(0)),
            _NO_ACTION,
        )
    if track.sends:
        return track, _NO_ACTION
    # A due check failed again (a 504, 422 or 403 of the probe included).
    if track.state == "gateway_unsupported":
        stage = track.stage + 1
        repair = stage >= UNSUPPORTED_REPAIR_STAGE
        actions = (
            frozenset({BindingAction.REPAIR})
            if repair and not track.repair
            else _NO_ACTION
        )
        return (
            replace(
                track,
                stage=stage,
                check_at=now + _unsupported_after(stage),
                repair=repair,
            ),
            actions,
        )
    wait = NOT_LISTED_SECONDS if track.state == "not_listed" else DENIED_PROBE_SECONDS
    return replace(track, check_at=now + wait), _NO_ACTION


# ------------------------------------------------------------ permission
def next_permission(
    permission: Permission,
    *,
    method: str,
    status: int,
    sent_epoch: int | None,
    epoch: int,
) -> Permission:
    """What the key may do after an answer: the first 403 to a PUT makes it
    read-only, a good PUT read-write; a GET never changes it, nor an answer
    to an older key epoch."""
    if sent_epoch != epoch or method.upper() != "PUT":
        return permission
    if status == 403:
        return "read_only"
    if 200 <= status < 300:
        return "read_write"
    return permission


# ------------------------------------------------------------ not found
@dataclass(frozen=True, slots=True)
class NotFound:
    """The first 404 of a path and whether it is withdrawn."""

    first: float
    withdrawn: bool = False


def note_not_found(found: NotFound | None, now: float) -> NotFound:
    """A 404 of a path: withdrawn once a 404 comes at least an hour after the
    first one (two cycles)."""
    if found is None:
        return NotFound(now)
    if found.withdrawn or now - found.first < NOT_FOUND_SECONDS:
        return found
    return NotFound(found.first, withdrawn=True)
