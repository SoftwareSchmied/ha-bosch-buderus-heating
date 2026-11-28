"""Chaos: random answers over real cycles of a set-up entry.

A K40 system behind the cloud and an iCom system read from its gateway
(real HTTP and encryption) get random answers for some of their readings,
cycle after cycle: cut-off texts, wrong types, huge values, error statuses,
noise. Afterwards the gateway answers normally again. Throughout, the log
shows no traceback, no incoming answer sends a change, every entity keeps a
state, and the next normal cycle succeeds again.
"""

from __future__ import annotations

import asyncio
from contextlib import ExitStack
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.icom_client import (
    IcomError,
    IcomProblem,
    decode_answer,
)
from custom_components.bosch_buderus_heating.icom_crypto import encrypt
from custom_components.bosch_buderus_heating.pointt import Gateway, RetryPolicy
from custom_components.bosch_buderus_heating.pointt.parsers import (
    parse_batch_response,
    parse_resource,
)
from custom_components.bosch_buderus_heating.pointt.transport import PointTTransport
from tests.helpers.chaos_external import (
    JSON,
    Answer,
    AnswerSession,
    bodies,
    captured_logs,
    json_text,
    mutated,
    to_wire,
    tracebacks,
)
from tests.helpers.icom_gateway import SimulatedIcomGateway
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches
from tests.test_icom_local_plant import (
    OUTDOOR,
    PRESSURE,
    cycle,
    entry_for,
    registered,
    started,
    until,
    view_of,
)
from tests.test_icom_source import fast, gateway
from tests.test_x40_golden import k40_tree, managed_entry, source_of

__all__ = ("fast", "gateway")

pytestmark = [
    pytest.mark.chaos,
    pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled", "fast"),
]

# One example sets up a whole system; a sixth of the profile's examples keeps
# the normal run short, the chaos profile still runs hundreds.
SYSTEM_EXAMPLES = max(3, settings.default.max_examples // 6)


def _states(hass: Any, entity_ids: set[str]) -> dict[str, str | None]:
    return {
        entity_id: None
        if (state := hass.states.get(entity_id)) is None
        else state.state
        for entity_id in entity_ids
    }


# --- K40 behind the cloud ---------------------------------------------------


class FuzzCloud(RrcCloud):
    """The K40 tree, sent as the cloud sends it and read by the real
    transport and parsers; ``answers`` replaces readings by path."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.answers: dict[str, Any] = {}
        self.bulk_body: bytes | None = None

    async def _decoded(self, body: bytes) -> Any:
        session = AnswerSession(lambda _m, _p, _b: Answer(body=body))
        transport = PointTTransport(session, retry_policy=RetryPolicy(1))  # type: ignore[arg-type]
        return await transport.request_json("POST", "bulk", "synthetic-access")

    async def get_resources_bulk(self, gateway_id, paths, **kwargs):
        results = await super().get_resources_bulk(gateway_id, paths, **kwargs)
        items = []
        for result in results:
            status = result.status or 500
            item: dict[str, Any] = {
                "resourcePath": result.path,
                "serverStatus": 200 if result.resource is not None else status,
                "gatewayResponse": {"status": status},
            }
            if result.resource is not None:
                item["gatewayResponse"]["payload"] = self.answers.get(
                    result.path, to_wire(result.resource)
                )
            items.append(item)
        body = self.bulk_body or json_text(
            [{"gatewayId": gateway_id, "resourcePaths": items}]
        )
        payload = await self._decoded(body)
        return parse_batch_response(
            payload, gateway_id=gateway_id, requested_paths=tuple(paths)
        )

    async def get_resource(self, gateway_id, path, **kwargs):
        resource = await super().get_resource(gateway_id, path, **kwargs)
        payload = await self._decoded(
            json_text(self.answers.get(path, to_wire(resource)))
        )
        return parse_resource(payload, path=path)


K40_TREE = k40_tree()
K40_PATHS = sorted(path for path, resource in K40_TREE.items() if resource.has_value)


@st.composite
def k40_rounds(draw: st.DrawFn) -> list[tuple[dict[str, Any], bytes | None]]:
    rounds = []
    for _ in range(draw(st.integers(1, 3))):
        paths = draw(st.lists(st.sampled_from(K40_PATHS), max_size=6, unique=True))
        answers = {
            path: draw(mutated(to_wire(K40_TREE[path])) | JSON) for path in paths
        }
        bulk = draw(st.none() | st.none() | st.none() | bodies())
        rounds.append((answers, bulk))
    return rounds


@settings(
    max_examples=SYSTEM_EXAMPLES,
    # Each example sets up the entry and unloads it again; between examples
    # Home Assistant holds only the unloaded entry and its registry entries.
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(rounds=k40_rounds())
async def test_random_cloud_answers_over_k40_cycles(hass, rounds) -> None:
    cloud = FuzzCloud(dict(K40_TREE), forbidden=set(), missing_as_500=False)
    clock = Clock()
    gateway = Gateway("gateway-one", device_type="k40")
    # One entry for all examples: set up and unloaded again in each.
    entry = next(iter(hass.config_entries.async_entries(DOMAIN)), None)
    entry = entry or managed_entry(hass, gateway)
    with captured_logs() as records, ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, gateway))
        assert await hass.config_entries.async_setup(entry.entry_id)
        try:
            recovered, before, after = await _k40_cycles(
                hass, entry, cloud, clock, rounds
            )
        finally:
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()
    assert cloud.writes == []
    assert tracebacks(records) == []
    assert recovered
    assert {e for e, s in after.items() if s == "unavailable"} <= {
        e for e, s in before.items() if s == "unavailable"
    }


async def _k40_cycles(hass, entry, cloud, clock, rounds):
    await wait_for_sources(hass, entry, 1)
    source = source_of(entry)
    own = {state.entity_id for state in hass.states.async_all()}
    before = _states(hass, own)
    for answers, bulk in rounds:
        cloud.answers, cloud.bulk_body = answers, bulk
        clock.now += 3600
        await source.async_refresh()
        await hass.async_block_till_done()
        assert all(state is not None for state in _states(hass, own).values())
    cloud.answers, cloud.bulk_body = {}, None
    clock.now += 3600
    await source.async_refresh()
    await hass.async_block_till_done()
    return source.last_update_success, before, _states(hass, own)


# --- iCom without a cloud ----------------------------------------------------

ICOM = SimulatedIcomGateway()
ICOM_PATHS = sorted(
    path for path, document in ICOM.documents.items() if "value" in document
)


@st.composite
def icom_rounds(draw: st.DrawFn) -> list[dict[str, tuple[str, Any]]]:
    rounds = []
    for _ in range(draw(st.integers(1, 3))):
        paths = draw(st.lists(st.sampled_from(ICOM_PATHS), max_size=5, unique=True))
        answers: dict[str, tuple[str, Any]] = {}
        for path in paths:
            kind = draw(st.sampled_from(("plain", "plain", "raw", "status")))
            if kind == "plain":
                document = draw(mutated(ICOM.documents[path]) | JSON)
                answers[path] = (kind, draw(st.just(json_text(document)) | bodies()))
            elif kind == "raw":
                answers[path] = (kind, draw(bodies()))
            else:
                answers[path] = (kind, draw(st.sampled_from([400, 403, 404, 500, 503])))
        rounds.append(answers)
    return rounds


@settings(
    max_examples=SYSTEM_EXAMPLES,
    # As above; the simulated gateway is shared as well and answers normally
    # at the start of every example.
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(rounds=icom_rounds())
async def test_random_gateway_answers_over_icom_cycles(hass, gateway, rounds) -> None:
    gateway.path_plain.clear()
    gateway.path_raw.clear()
    gateway.path_status.clear()
    gateway.writes.clear()
    with captured_logs() as records:
        entry = next(iter(hass.config_entries.async_entries(DOMAIN)), None)
        entry = entry or entry_for(hass, gateway)
        assert await hass.config_entries.async_setup(entry.entry_id)
        try:
            await _icom_cycles(hass, gateway, entry, rounds)
        finally:
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()
    assert gateway.writes == []
    assert tracebacks(records) == []


def _noise(key: bytes, kind: str, answer: Any) -> bool:
    """Whether an answer reads as noise of wrong passwords."""
    if kind == "status":
        return False
    try:
        decode_answer(key, encrypt(key, answer) if kind == "plain" else answer)
    except IcomError as err:
        return err.problem is IcomProblem.UNDECRYPTABLE
    return False


async def _icom_cycles(hass, gateway, entry, rounds) -> None:
    await until(hass, lambda: bool(entry.runtime_data.connections.target_views()))
    view = view_of(entry)
    await until(hass, lambda: view.last_update_success and bool(view.data))
    own = {
        item.entity_id
        for item in registered(hass, entry).values()
        if item.disabled_by is None
    }
    for answers in rounds:
        gateway.path_plain.clear()
        gateway.path_raw.clear()
        gateway.path_status.clear()
        for path, (kind, answer) in answers.items():
            {"plain": gateway.path_plain, "raw": gateway.path_raw}.get(
                kind, gateway.path_status
            )[path] = answer
        view._circuit_open_until = 0.0
        await cycle(hass, view)
        assert all(state is not None for state in _states(hass, own).values())
    gateway.path_plain.clear()
    gateway.path_raw.clear()
    gateway.path_status.clear()
    if any(
        _noise(gateway.key, *answer)
        for answers in rounds
        for answer in answers.values()
    ):
        # Noise is what wrong passwords give: the access waits for them.
        return
    async with asyncio.timeout(10):
        while not view.last_update_success:
            view._circuit_open_until = 0.0
            await cycle(hass, view)
            await asyncio.sleep(0.05)


async def test_icom_answers_that_are_no_object_fail_only_their_readings(
    hass, gateway
) -> None:
    """Found by the chaos run: readings answered with null or false in one
    cycle counted as wrong passwords; the access stopped and waited for new
    passwords."""
    entry, view = await started(hass, gateway)
    gateway.path_plain.update(
        {
            "/heatingCircuits/hc1/temperatureLevels/comfort2": b"null",
            "/dhwCircuits/dhw1/tdMode": b"null",
            "/heatingCircuits/hc1/controlType": b"false",
            OUTDOOR: b"42",
        }
    )
    view._circuit_open_until = 0.0
    await cycle(hass, view)
    assert view.last_update_success
    assert not view.data[OUTDOOR].available
    assert view.data[PRESSURE].available
    gateway.path_plain.clear()
    for _ in range(2):
        view._circuit_open_until = 0.0
        await cycle(hass, view)
    assert view.control_status()[0] != "auth_required"
    assert view.last_update_success
    await hass.config_entries.async_unload(entry.entry_id)
