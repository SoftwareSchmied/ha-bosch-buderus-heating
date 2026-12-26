"""MOD-03: the model check of the phases of an Open Web API access (plan 8.4,
3.12, INV-35; package OA-4a).

`PhaseMachine` drives the real provider (open_web_api/provider.py) with the
real request gate through random sequences on two gateways of one key:
answers 200, 401, 403, 404, 422, 429, 503 and 504 to reads and writes,
requests that never left, 401 answers of an older key epoch, a key revoked
and a new key, the confirmation of a held 401, switching the access off and
on, and time passing. The client is a fake that records every request that
reached it (nothing is sent anywhere); the clock is the model's own.

Checked (IDs in `claims`): no request after a confirmed 401 until a new
key and none while a single 401 waits for its confirmation (no loop), a
single 401 never asks for a new key, a gateway that sends nothing is only
probed when its check is due, `read_only` only after a 403 to a PUT,
`disabled` never sends, an answer of an older epoch changes nothing, a
request held back is never an outage, and the errors of one gateway change
neither the other gateway nor the phase of the access (INV-35).
"""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from typing import Any, ClassVar, Final

from hypothesis import strategies as st
from hypothesis.stateful import invariant, precondition, rule

from custom_components.bosch_buderus_heating.cloud_http import SecretValue
from custom_components.bosch_buderus_heating.open_web_api.client import (
    BASIC_INFO_PATH,
    GATEWAYS_PATH,
    GatewayEntry,
    GatewayKind,
)
from custom_components.bosch_buderus_heating.open_web_api.phases import (
    AUTH_CONFIRM_SECONDS,
    AccessEvent,
    Phase,
)
from custom_components.bosch_buderus_heating.open_web_api.provider import (
    OpenWebApiProvider,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ApiKeyRejected,
    GatewayRateLimited,
    GatewayUnsupported,
    PathNotOffered,
    PointTError,
    RequestDeferred,
    ResourceForbidden,
    ServiceUnavailable,
    WriteRefused,
)
from custom_components.bosch_buderus_heating.request_gate import Purpose, RequestGate
from tests.models.framework import ModelMachine, run_model
from tests.test_request_gate import ACCESS, OUTDOOR, POLICY, SETPOINT

FIRST: Final = "100000001"
SECOND: Final = "100000002"
GATEWAY_IDS: Final = (FIRST, SECOND)
OUTCOMES: Final = ("ok", "401", "403", "404", "422", "429", "503", "504", "unsent")
# Outcomes that are errors of one gateway, never of the key (INV-35).
GATEWAY_ERRORS: Final = frozenset({"403", "404", "422", "429", "504"})
WAITS: Final = (1.0, 60.0, 300.0, 900.0, 3600.0, 21600.0, 86400.0)


class ModelClock:
    """Steady time of the model; a sleep passes the time at once."""

    def __init__(self) -> None:
        self.now = 1000.0

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return 1_766_000_000.0 + self.now

    async def sleep(self, seconds: float) -> None:
        self.now += max(0.0, seconds)

    def call_later(self, delay: float, callback: Any) -> Any:
        raise AssertionError("a request waited in line in the model check")


class FakeClient:
    """The client of the Open Web API as the provider sees it: every request
    that reaches it is recorded and answered from the script of its
    gateway (default 200)."""

    def __init__(self) -> None:
        self.epoch = 0
        self.revoked = False
        self.script: dict[str, list[str]] = {gateway: [] for gateway in GATEWAY_IDS}
        self.sent: list[tuple[str | None, str, str]] = []

    def replace_key(self, key: SecretValue, epoch: int) -> None:
        self.epoch, self.revoked = epoch, False

    def diagnostics(self) -> dict[str, object]:
        return {}

    def _answer(self, gateway: str | None, method: str, path: str) -> None:
        outcome = "ok"
        if gateway is not None and self.script[gateway]:
            outcome = self.script[gateway].pop(0)
        if outcome == "unsent":
            raise ServiceUnavailable(request_sent=False)
        self.sent.append((gateway, method, path))
        if outcome == "stale401":
            # The answer to a request sent with the key before the last one.
            raise ApiKeyRejected(epoch=self.epoch - 1)
        if self.revoked or outcome == "401":
            raise ApiKeyRejected(epoch=self.epoch)
        if outcome == "403":
            if method == "PUT":
                raise WriteRefused(403)
            raise ResourceForbidden(path, 403)
        if outcome == "404":
            raise PathNotOffered(path, 404)
        if outcome == "422":
            raise GatewayUnsupported("not served")
        if outcome == "429":
            raise GatewayRateLimited(60.0)
        if outcome in ("503", "504"):
            raise ServiceUnavailable(int(outcome))

    async def list_gateways(self, *, ticket: Any = None) -> tuple[GatewayEntry, ...]:
        async with ticket(0):
            self._answer(None, "GET", GATEWAYS_PATH)
        return tuple(GatewayEntry(gw, "k40", GatewayKind.K40) for gw in GATEWAY_IDS)

    async def get_resource(self, gateway_id: str, path: str) -> object:
        self._answer(gateway_id, "GET", path)
        return object()

    async def put_resource_value(
        self, gateway_id: str, path: str, value: object
    ) -> None:
        self._answer(gateway_id, "PUT", path)


class PhaseMachine(ModelMachine):
    """Random sequences of answers on two gateways of one key."""

    model_id: ClassVar[str] = "MOD-03"
    claims: ClassVar[dict[str, str]] = {
        "NO-LOOP": "no request after a confirmed 401 or while a 401 waits",
        "CONFIRMED-401": "a single 401 never asks for a new key",
        "QUIET-BINDING": "a gateway that sends nothing is only probed when due",
        "READ-ONLY": "read_only only after a 403 to a PUT",
        "DISABLED": "a switched-off access never sends",
        "OLD-EPOCH": "an answer of an older key epoch changes nothing",
        "DEFERRED": "a request held back is never an outage",
        "INV-35": "errors of one gateway change neither the other nor the phase",
    }

    def __init__(self) -> None:
        super().__init__()
        self.clock = ModelClock()
        # The list of gateways shares one flight on the loop (platform gate).
        self.loop = asyncio.new_event_loop()
        self.client = FakeClient()
        self.gate = RequestGate(POLICY, clock=self.clock)
        self.provider = OpenWebApiProvider(
            self.client,  # type: ignore[arg-type]
            self.gate,
            access=ACCESS,
            clock=self.clock,
        )
        self.held_at: float | None = None
        self.last_phase = self.provider.phase
        self.keys = 0

    def teardown(self) -> None:
        self.loop.close()

    def drive(self, step: Coroutine[Any, Any, Any]) -> Any:
        """Run a coroutine of the provider on the loop of the model (time is
        the model's own: nothing waits)."""
        return self.loop.run_until_complete(step)

    # ------------------------------------------------------------ helpers
    def _states(self) -> dict[str, str]:
        return {gw: self.provider.binding_state(gw) for gw in GATEWAY_IDS}

    def _send(self, gateway: str, method: str) -> PointTError | None:
        provider = self.provider
        try:
            if method == "PUT":
                self.drive(provider.put(gateway, SETPOINT, 21.0))
            else:
                self.drive(
                    provider.get_resource(
                        gateway, OUTDOOR, purpose=Purpose.POLL_SETTINGS
                    )
                )
        except PointTError as err:
            return err
        return None

    def _check_in(self, gateway: str) -> float:
        """Seconds until the check of a gateway that sends nothing."""
        for item in self.provider.diagnostics()["gateways"]:  # type: ignore[union-attr]
            if item["binding_state"] == self.provider.binding_state(gateway) and (
                item["gateway"] == self.provider._number(gateway)
            ):
                return float(item.get("next_check_seconds", 0))
        return 0.0

    def _note_hold(self) -> None:
        phase = self.provider.phase
        if phase is Phase.AUTH_REQUIRED and self.last_phase is not Phase.AUTH_REQUIRED:
            held_at = self.held_at
            self.check(
                "CONFIRMED-401",
                held_at is not None
                and self.clock.now - held_at >= AUTH_CONFIRM_SECONDS,
                (held_at, self.clock.now),
            )
        self.last_phase = phase
        if self.provider.holding and self.held_at is None:
            self.held_at = self.clock.now
        elif not self.provider.holding:
            self.held_at = None

    # ------------------------------------------------------------ rules
    @rule(
        gateway=st.sampled_from(GATEWAY_IDS),
        method=st.sampled_from(("GET", "GET", "PUT")),
        outcome=st.sampled_from(OUTCOMES),
    )
    def request(self, gateway: str, method: str, outcome: str) -> None:
        provider, client = self.provider, self.client
        other = SECOND if gateway == FIRST else FIRST
        before_phase, before_states = provider.phase, self._states()
        before_permission, holding = provider.permission, provider.holding
        held_at = self.held_at
        due = held_at is not None and self.clock.now - held_at >= AUTH_CONFIRM_SECONDS
        quiet = before_states[gateway] not in ("ok", "gateway_offline")
        waiting = quiet and self._check_in(gateway) > 0
        count = len(client.sent)
        client.script[gateway] = [outcome]
        error = self._send(gateway, method)
        client.script[gateway] = []
        self.step(f"{method} {gateway[-1]} -> {outcome}: {type(error).__name__}")
        sent = client.sent[count:]
        to_gateways = [item for item in sent if item[0] is not None]
        lists = [item for item in sent if item[2] == GATEWAYS_PATH]

        if before_phase is Phase.AUTH_REQUIRED:
            self.check("NO-LOOP", not sent, sent)
        if holding and not due:
            self.check("NO-LOOP", not sent, sent)
        if holding and due:
            self.check("NO-LOOP", len(lists) <= 1, sent)
            if provider.phase is Phase.AUTH_REQUIRED or provider.holding:
                self.check("NO-LOOP", not to_gateways, sent)
        if before_phase is Phase.DISABLED:
            self.check("DISABLED", not sent, sent)
        if quiet and before_states[gateway] == provider.binding_state(gateway):
            probes = [item for item in to_gateways if item[2] != BASIC_INFO_PATH]
            self.check("QUIET-BINDING", not probes, sent)
        if waiting:
            self.check("QUIET-BINDING", not [i for i in sent if i[0] == gateway], sent)
        if provider.permission == "read_only" and before_permission != "read_only":
            self.check("READ-ONLY", method == "PUT" and outcome == "403", outcome)
        if isinstance(error, RequestDeferred) and not to_gateways:
            self.check(
                "DEFERRED",
                provider.phase is not Phase.UNAVAILABLE
                or before_phase is Phase.UNAVAILABLE,
                provider.phase,
            )
        self.check("INV-35", self._states()[other] == before_states[other], other)
        if outcome in GATEWAY_ERRORS and not holding and to_gateways:
            self.check(
                "INV-35",
                provider.phase in (before_phase, Phase.READY),
                (before_phase, provider.phase),
            )
        self._note_hold()

    @precondition(
        lambda self: (
            self.keys > 0
            and self.provider.phase in (Phase.CONNECTING, Phase.READY)
            and not self.provider.holding
        )
    )
    @rule(gateway=st.sampled_from(GATEWAY_IDS))
    def old_epoch_401(self, gateway: str) -> None:
        provider = self.provider
        before = (provider.phase, provider.holding, provider.permission, self._states())
        if before[3][gateway] not in ("ok", "gateway_offline"):
            return
        self.client.script[gateway] = ["stale401"]
        error = self._send(gateway, "GET")
        self.client.script[gateway] = []
        self.step(f"old-epoch 401 on {gateway[-1]}: {type(error).__name__}")
        after = (provider.phase, provider.holding, provider.permission, self._states())
        self.check("OLD-EPOCH", after == before, (before, after))
        self.check("OLD-EPOCH", not isinstance(error, ApiKeyRejected), error)
        self._note_hold()

    @rule(seconds=st.sampled_from(WAITS))
    def wait(self, seconds: float) -> None:
        self.clock.now += seconds
        self.step(f"wait {seconds:g} s")
        self._note_hold()

    @rule()
    def revoke(self) -> None:
        self.client.revoked = True
        self.step("key revoked")
        self._note_hold()

    @rule()
    def new_key(self) -> None:
        self.keys += 1
        self.provider.replace_key(
            SecretValue(f"key-{self.keys}"), self.provider.epoch + 1
        )
        self.step("new key")
        self.check("READ-ONLY", self.provider.permission == "unknown", "kept")
        self._note_hold()

    @rule()
    def confirm(self) -> None:
        count = len(self.client.sent)
        holding = self.provider.holding
        self.drive(self.provider.async_confirm_key())
        self.step("confirm")
        sent = self.client.sent[count:]
        self.check("NO-LOOP", len(sent) <= (1 if holding else 0), sent)
        self._note_hold()

    @rule(off=st.booleans())
    def switch(self, off: bool) -> None:
        self.provider.note_event(
            AccessEvent.SWITCHED_OFF if off else AccessEvent.SWITCHED_ON
        )
        self.step("switched off" if off else "switched on")
        self._note_hold()

    @invariant()
    def auth_required_holds_nothing(self) -> None:
        if self.provider.phase is Phase.AUTH_REQUIRED:
            self.check("NO-LOOP", not self.provider.holding, "held")


def tour() -> PhaseMachine:
    """A fixed run (no randomness) through every claim: a revoked key held,
    confirmed and renewed, an answer of the old key, 403 to a write, 422
    with its checks, 504 on one gateway, switched off and on."""
    machine = PhaseMachine()
    machine.request(FIRST, "GET", "ok")
    machine.request(FIRST, "PUT", "403")
    machine.request(SECOND, "GET", "422")
    machine.request(SECOND, "GET", "ok")  # not due: held back, nothing sent
    machine.request(FIRST, "GET", "504")
    machine.request(FIRST, "GET", "ok")
    machine.revoke()
    machine.request(FIRST, "GET", "ok")  # the first 401: held
    machine.request(FIRST, "GET", "ok")  # held: nothing sent
    machine.wait(300.0)
    machine.confirm()  # the confirming 401: a new key is asked for
    assert machine.provider.phase is Phase.AUTH_REQUIRED
    assert machine.provider.permission == "read_only"
    assert machine.provider.binding_state(SECOND) == "gateway_unsupported"
    machine.request(FIRST, "GET", "ok")
    machine.new_key()
    machine.old_epoch_401(FIRST)
    machine.switch(True)
    machine.request(FIRST, "GET", "ok")
    machine.switch(False)
    machine.wait(900.0)
    machine.request(SECOND, "GET", "ok")
    machine.auth_required_holds_nothing()
    return machine


def test_the_phase_model_holds_the_invariants_of_mod_03() -> None:
    """MOD-03 (M-57, M-68, M-72): the phase model with two gateways per
    access: no loop after 401/422, an older epoch changes nothing, errors of
    one gateway stay with it (INV-35)."""
    machine = tour()
    try:
        assert machine.provider.phase is Phase.READY
        assert machine.client.sent.count((FIRST, "GET", OUTDOOR)) >= 3
    finally:
        machine.teardown()
    run_model(PhaseMachine)
    assert set(PhaseMachine.claims) == PhaseMachine.ever_checked
