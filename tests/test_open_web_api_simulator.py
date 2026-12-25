"""Self-tests of the Open Web API simulator and its contract (OA-T0, plan 8.1).

The simulator (tests/helpers/open_web_api_server.py) answers in the shapes
measured in Phase 0 (capture-2026-12-25.json, synthetic values) and checks
its own answers against the extracted contract (tests/fixtures/contracts/
open-web-api/). These tests hold both to the measurement and to the pinned
specification; later packages rely on them.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from typing import Any

import aiohttp
import pytest
from yarl import URL

from tests.helpers.fake_clock import SteadyClock
from tests.helpers.open_web_api_server import (
    BASIC_INFO,
    DEFAULT_KEY,
    QUERY,
    WRITE_ALT,
    SimulatedOpenWebApi,
    capture,
    default_gateway,
)
from tests.helpers.open_web_api_spec import CONTRACTS, PROFILES, load_contract, pin

TRANSPORT_HEADERS = {
    "content-length",
    "date",
    "connection",
    "transfer-encoding",
    "server",
}
SETTING = "/heatingCircuits/hc1/manualRoomSetpoint"
MODE = "/dhwCircuits/dhw1/operationMode"

# A real aiohttp server on 127.0.0.1:0 (the network lock allows the loopback).
pytestmark = pytest.mark.usefixtures("socket_enabled")


async def _get(
    session: aiohttp.ClientSession,
    url: str,
    *,
    key: str | None = DEFAULT_KEY,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], Any, aiohttp.ClientResponse]:
    sent = dict(headers or {})
    if key is not None:
        sent["x-api-key"] = key
    async with session.get(
        URL(url, encoded=True), headers=sent, allow_redirects=False
    ) as response:
        text = await response.text()
        try:
            body = json.loads(text) if text else None
        except ValueError:
            body = text
        return response.status, dict(response.headers), body, response


async def _put(
    session: aiohttp.ClientSession,
    sim: SimulatedOpenWebApi,
    path: str,
    value: Any,
    *,
    key: str = DEFAULT_KEY,
    raw: bytes | None = None,
    content_type: str = "application/json",
) -> tuple[int, dict[str, str], Any]:
    data = raw if raw is not None else json.dumps({"value": value}).encode()
    async with session.put(
        sim.gateway_url() + path,
        data=data,
        headers={"x-api-key": key, "content-type": content_type},
    ) as response:
        text = await response.text()
        return (
            response.status,
            dict(response.headers),
            json.loads(text) if text else None,
        )


@pytest.fixture
async def sim() -> Any:
    async with SimulatedOpenWebApi(clock=SteadyClock()) as server:
        yield server


@pytest.fixture
async def session() -> Any:
    async with aiohttp.ClientSession() as client:
        yield client


# ------------------------------------------------------------------ contract
def test_the_contract_fixtures_match_their_pin() -> None:
    """OA-T0-S01: each extract has the hash and the operation counts of
    PIN.json (spec tag openapi@2026-12-16); a changed extract is noticed."""
    data = pin()
    assert data["tag"] == "openapi@2026-12-16"
    for profile in PROFILES:
        entry = data["profiles"][profile]
        text = (CONTRACTS / f"{profile}.yaml").read_bytes().replace(b"\r\n", b"\n")
        assert hashlib.sha256(text).hexdigest() == entry["extract_sha256"], profile
        contract = load_contract(profile)
        assert contract.version == entry["info_version"]
        assert len(contract.templates("get")) == entry["operations"]["get"]
        assert len(contract.templates("put")) == entry["operations"]["put"]


def test_the_write_paths_and_limits_of_the_contract() -> None:
    """OA-T0-S02: 10 PUT templates give the 28 concrete paths on both web
    profiles; the local interface offers no PUT; the quota rules are 1000 per
    day and 10 per second."""
    for profile in ("k40-web", "k30-web"):
        contract = load_contract(profile)
        paths = contract.concrete_paths("put")
        assert len(paths) == 28, profile
        assert all("{" not in path for path in paths)
        assert contract.rate_limits == {"default": (1000, 86400), "burst": (10, 1)}
    assert load_contract("k40-local").concrete_paths("put") == ()
    assert load_contract("k40-web").match("/no/such/path") is None


# --------------------------------------------------------------- calibration
async def test_the_simulator_replays_the_phase_0_exchanges(session) -> None:
    """OA-T0-S03: PA1-PA8 of the capture in the same order and at the same
    clock times: same status, same RateLimit lines, same content type, same
    body (bulk answers as a set, problem details without the request ID) and
    the measured header names."""
    data = capture()
    clock = SteadyClock()
    async with SimulatedOpenWebApi(clock=clock) as server:
        start = data["exchanges"][0]["at_s"]
        elapsed = start
        for exchange in data["exchanges"]:
            clock.advance(exchange["at_s"] - elapsed)
            elapsed = exchange["at_s"]
            base = (
                server.base_url
                if exchange["scope"] == "platform"
                else server.gateway_url()
            )
            key = DEFAULT_KEY if exchange["status"] != 401 else "revoked-key"
            status, headers, body, _ = await _get(
                session, base + exchange["path"], key=key
            )
            name = exchange["name"]
            assert status == exchange["status"], name
            assert headers.get("ratelimit") == exchange["ratelimit"], name
            assert headers.get("ratelimit-policy") == exchange["ratelimit_policy"], name
            assert headers["Content-Type"].startswith(exchange["content_type"]), name
            expected = exchange["body"]
            if exchange["content_type"] == "application/problem+json":
                assert set(body) == set(expected), name
                assert {k: body[k] for k in ("type", "title", "status")} == {
                    k: expected[k] for k in ("type", "title", "status")
                }, name
            elif isinstance(expected, dict) and expected.get("type") == "query":
                order = [item["id"] for item in body["references"]]
                assert sorted(order) == sorted(
                    i["id"] for i in expected["references"]
                ), name
                key_of = lambda item: item["id"]  # noqa: E731
                assert sorted(body["references"], key=key_of) == sorted(
                    expected["references"], key=key_of
                ), name
                requested = [v for k, v in sorted(URL(exchange["path"]).query.items())]
                assert order != requested, f"{name}: answered in the request order"
            else:
                assert body == expected, name
            scope = {"platform": "platform", "gateway": "gateway"}[exchange["scope"]]
            measured = set(data["header_names"]["problem" if status >= 400 else scope])
            if status >= 400 and exchange["ratelimit"] is None:
                measured -= {"ratelimit", "ratelimit-policy"}
            names = {n.lower() for n in headers} - TRANSPORT_HEADERS
            assert names == measured - TRANSPORT_HEADERS, name
        assert server.schema_problems == []
        server.assert_secret_only_in_header(DEFAULT_KEY)
        # /gateways costs nothing; every gateway request costs one token.
        assert server.default_state()[0] == 1000 - 6


# ---------------------------------------------------------------- quota rules
async def test_burst_and_default_buckets_answer_429_with_retry_after(
    sim, session
) -> None:
    """OA-T0-S04: GCRA. The burst bucket refuses the 11th request in the same
    second with 429 and Retry-After; a refused request costs nothing; after
    the wait the request passes. A bulk query of n paths takes n burst
    tokens."""
    url = sim.gateway_url() + SETTING
    for _ in range(10):
        assert (await _get(session, url))[0] == 200
    status, headers, body, _ = await _get(session, url)
    assert status == 429 and headers["Retry-After"] == "1"
    assert '"burst";a=0' in headers["ratelimit"] and body["status"] == 429
    assert sim.counted() == 10
    sim.clock.advance(1)
    uris = "&".join(f"uri{i}={MODE}" for i in range(1, 11))
    status, headers, _, _ = await _get(session, f"{sim.gateway_url()}{QUERY}?{uris}")
    assert status == 200 and '"burst";a=0' in headers["ratelimit"]
    assert '"default";a=989' in headers["ratelimit"]


async def test_the_daily_quota_and_foreign_consumption(session) -> None:
    """OA-T0-S04: the steady default bucket refills one token per 86.4 s;
    another program's requests at the same gateway reduce it; the robustness
    profile "daily" starts full again at midnight (UTC)."""
    clock = SteadyClock()
    async with SimulatedOpenWebApi(clock=clock) as sim:
        sim.consume_foreign(999)
        assert sim.default_state()[0] == 1
        assert (await _get(session, sim.gateway_url() + MODE))[0] == 200
        status, headers, _, _ = await _get(session, sim.gateway_url() + MODE)
        assert status == 429 and int(headers["Retry-After"]) == 87
        clock.advance(87)
        assert (await _get(session, sim.gateway_url() + MODE))[0] == 200
    clock = SteadyClock(datetime(2026, 12, 25, 23, 30, tzinfo=UTC))
    async with SimulatedOpenWebApi(clock=clock, quota="daily") as sim:
        sim.consume_foreign(1000)
        status, headers, _, _ = await _get(session, sim.gateway_url() + MODE)
        assert status == 429 and int(headers["Retry-After"]) == 30 * 60
        clock.advance(30 * 60)
        assert sim.default_state()[0] == 1000


# ---------------------------------------------------------------------- bulk
async def test_bulk_answers_follow_the_measured_rules(sim, session) -> None:
    """OA-T0-S05: basicInfo inside a bulk query is a 403 entry, folders are
    allowed, an unknown path is a 404 entry, more than 10 paths or a query in
    a path is 400; entries can be left out or doubled; the answer is never
    in the request order."""
    gateway = sim.gateway
    gateway.bulk_missing.add(MODE)
    gateway.bulk_duplicate.add(SETTING)
    query = (
        f"uri1={BASIC_INFO}&uri2=/heatingCircuits&uri3={SETTING}&uri4={MODE}&uri5=/x/y"
    )
    status, _, body, _ = await _get(session, f"{sim.gateway_url()}{QUERY}?{query}")
    assert status == 200
    entries = body["references"]
    by_id: dict[str, list[Any]] = {}
    for item in entries:
        by_id.setdefault(item["id"], []).append(item)
    assert by_id[BASIC_INFO] == [{"id": BASIC_INFO, "type": "statusCode", "value": 403}]
    assert by_id["/heatingCircuits"][0]["type"] == "refEnum"
    assert len(by_id[SETTING]) == 2 and MODE not in by_id
    assert by_id["/x/y"][0] == {"id": "/x/y", "type": "statusCode", "value": 404}
    many = "&".join(f"uri{i}={MODE}" for i in range(1, 12))
    assert (await _get(session, f"{sim.gateway_url()}{QUERY}?{many}"))[0] == 400
    assert (await _get(session, f"{sim.gateway_url()}{QUERY}?uri1={MODE}%3Fa%3D1"))[
        0
    ] == 400


# ---------------------------------------------------------------- recordings
async def test_recordings_follow_the_measured_rules(sim, session) -> None:
    """OA-T0-S06: PT1H over more than 7 days is refused; only completed
    hourly slots; P1D includes the running day; "all" for one day gives the
    PT1H and P1D groups; without dates the whole history; a gap lowers c."""
    path = "/recordings/heatSources/emon/total/compressor"
    url = sim.gateway_url() + path
    status, _, _, _ = await _get(
        session, url + "?sampleRate=PT1H&startDate=2026-12-17&endDate=2026-12-24"
    )
    assert status == 400
    sim.clock.set_wall(datetime(2026, 12, 25, 10, 30, tzinfo=UTC))
    sim.gateway.recording_gaps[(path, "2026-12-25T05:00:00+00:00")] = 0
    status, _, body, _ = await _get(
        session, url + "?sampleRate=PT1H&startDate=2026-12-25&endDate=2026-12-25"
    )
    assert status == 200 and body["type"] == "yRecordingExtended"
    (group,) = body["values"]
    # 00:00 Berlin = 23:00 UTC; 10:30 UTC = 11:30 Berlin: 11 completed slots, one gap.
    assert len(group["recording"]) == 10
    assert group["startTime"] == "2026-12-25T00:00:00+01:00"
    status, _, body, _ = await _get(
        session, url + "?sampleRate=all&startDate=2026-12-25&endDate=2026-12-25"
    )
    assert [g["sampleRate"] for g in body["values"]] == ["PT1H", "P1D"]
    status, _, body, _ = await _get(
        session, url + "?sampleRate=P1D&startDate=2026-12-24&endDate=2026-12-25"
    )
    assert [r["c"] for r in body["values"][0]["recording"]] == [24, 10]
    status, _, body, _ = await _get(session, url + "?sampleRate=P1M")
    months = body["values"][0]
    assert months["startTime"].startswith("2026-08-01") and months[
        "endTime"
    ].startswith("2026-11-01")
    assert {r["c"] for r in months["recording"]} == {1}
    assert sim.schema_problems == []


# ------------------------------------------------------------------ the key
async def test_key_states(sim, session) -> None:
    """OA-T0-S07: no, expired or revoked key: 401 without RateLimit and not
    counted; a key of another account sees no gateway (403, empty list); a
    read-only key reads but cannot write; a change mid-run applies to the
    next request."""
    for key, state in (
        ("old", "expired"),
        ("gone", "revoked"),
        ("other", "other_account"),
        ("ro", "read_only"),
    ):
        sim.set_key(key, state)
    url = sim.gateway_url() + MODE
    for key in (None, "old", "gone", "unknown"):
        status, headers, _, _ = await _get(session, url, key=key)
        assert status == 401 and "ratelimit" not in headers
    status, headers, _, _ = await _get(session, url, key="other")
    assert status == 403 and "ratelimit" not in headers
    assert (await _get(session, sim.base_url + "/gateways", key="other"))[2][
        "data"
    ] == []
    assert sim.counted() == 0
    assert (await _get(session, url, key="ro"))[0] == 200
    assert (await _put(session, sim, MODE, "low", key="ro"))[0] == 403
    sim.set_key(DEFAULT_KEY, "revoked")
    assert (await _get(session, url))[0] == 401


# ---------------------------------------------------------------------- PUT
async def test_writes_as_specified_and_in_the_other_reading(session) -> None:
    """OA-T0-S08: Q12 switchable. As specified: 204 with RateLimit including
    the write rule, one default token, the value at once. The other reading:
    204 without headers, no default token, the value 3 s later. Wrong values,
    media types and paths are refused."""
    clock = SteadyClock()
    async with SimulatedOpenWebApi(clock=clock) as sim:
        quota, window = sim.contract.write_limit(MODE)
        status, headers, _ = await _put(session, sim, MODE, "low")
        assert status == 204 and '"write";' in headers["ratelimit"]
        assert sim.gateway.documents[MODE]["value"] == "low"
        assert sim.default_state()[0] == 999
        for _ in range(quota - 1):
            assert (await _put(session, sim, MODE, "eco"))[0] == 204
        status, headers, _ = await _put(session, sim, MODE, "low")
        assert status == 429 and '"write";a=0' in headers["ratelimit"]
        for value, raw, kind, expected in (
            ("boil", None, "application/json", 400),
            (None, b"value=low", "text/plain", 415),
            (None, b"{", "application/json", 400),
        ):
            clock.advance(window)
            assert (await _put(session, sim, MODE, value, raw=raw, content_type=kind))[
                0
            ] == expected
        assert (await _put(session, sim, SETTING, 99))[0] == 400
        assert (await _put(session, sim, "/dhwCircuits/dhw1/actualTemp", 50))[0] == 405
        assert sim.schema_problems == []
    clock = SteadyClock()
    async with SimulatedOpenWebApi(clock=clock, write=WRITE_ALT) as sim:
        status, headers, _ = await _put(session, sim, MODE, "low")
        assert status == 204 and "ratelimit" not in headers
        assert sim.default_state()[0] == 1000
        assert (await _get(session, sim.gateway_url() + MODE))[2]["value"] == "eco"
        clock.advance(3)
        assert (await _get(session, sim.gateway_url() + MODE))[2]["value"] == "low"


async def test_a_lost_put_answer_still_applies_the_value(sim, session) -> None:
    """OA-T0-S08: the connection drops after the write; the value is set."""
    # aiohttp sends an idempotent request (PUT too) once more after a lost
    # connection: both answers are lost here.
    sim.lose_put_answer_next = 2
    with pytest.raises(aiohttp.ClientError):
        await _put(session, sim, MODE, "high")
    assert sim.gateway.documents[MODE]["value"] == "high"
    assert 1 <= len(sim.requests()) <= 2


# ------------------------------------------------------------------- faults
async def test_faults_hang_abort_broken_body_and_server_errors(sim, session) -> None:
    """OA-T0-S09: a hanging request ends on release; an aborted connection
    (journal: no status, aborted), a broken body, 5xx without RateLimit, a
    redirect with Location, an offline gateway (504) and an iCom gateway
    (422); latency runs on the test clock; status_next refuses path errors."""
    url = sim.gateway_url() + MODE
    sim.hang_next = 1
    task = asyncio.create_task(_get(session, url))
    await asyncio.sleep(0)
    for _ in range(50):
        if sim.journal:
            break
        await asyncio.sleep(0.001)
    assert not task.done()
    sim.release()
    assert (await task)[0] == 200
    sim.abort_next = 2  # aiohttp repeats an idempotent request once
    with pytest.raises(aiohttp.ClientError):
        await _get(session, url)
    cut = sim.journal[-2:]
    assert [(e.aborted, e.status) for e in cut] == [(True, None), (True, None)]
    sim.abort_next = 0
    sim.broken_body_next = 1
    assert (await _get(session, url))[2] == '{"id": "/broken", "value": '
    sim.gateway.fail(MODE, 503)
    status, headers, _, _ = await _get(session, url)
    assert status == 503 and "ratelimit" not in headers
    sim.gateway.fail(MODE, 404, times=None)
    for _ in range(2):
        status, headers, _, _ = await _get(session, url)
        assert status == 404 and "ratelimit" in headers
    for path_error in (404, 403, 200):
        with pytest.raises(ValueError, match=r"gateway\.fail"):
            sim.status_next.append(path_error)
    with pytest.raises(ValueError):
        sim.status_next = [503, 404]
    sim.status_next.append(302)
    status, headers, _, _ = await _get(session, url)
    assert status == 302 and headers["Location"] == sim.redirect_to
    sim.gateway.online = False
    assert (await _get(session, url))[0] == 504
    sim.add_gateway(default_gateway("200000002", "icom"))
    assert (await _get(session, sim.gateway_url("200000002") + MODE))[0] == 422
    assert (await _get(session, sim.gateway_url("300000003") + MODE))[0] == 403


async def test_latency_waits_on_the_test_clock_only() -> None:
    """OA-T0-S09: a configured latency of 5 s does not wait in real time."""
    clock = SteadyClock()
    async with (
        SimulatedOpenWebApi(clock=clock) as sim,
        aiohttp.ClientSession() as session,
    ):
        sim.latency = 5.0
        before = clock.monotonic()
        assert (await _get(session, sim.gateway_url() + MODE))[0] == 200
        assert clock.monotonic() - before == 5.0


@pytest.mark.parametrize(
    "mode", ["missing", "broken", "unordered", "split", "upper", "unknown"]
)
async def test_header_modes(sim, session, mode) -> None:
    """OA-T0-S10: RateLimit headers missing, broken, unordered, split over
    lines, in other letter case or well-formed without a known rule."""
    sim.header_mode = mode
    *_, response = await _get(session, sim.gateway_url() + MODE)
    lines = response.headers.getall("ratelimit", [])
    if mode == "missing":
        assert lines == []
    elif mode == "broken":
        assert "a=x" in lines[0]
    elif mode == "unordered":
        assert lines[0].startswith('"burst";') and ", default;" in lines[0]
    elif mode == "split":
        assert len(lines) == 2
    elif mode == "unknown":
        assert lines == ['"other";a=5;w=1']
    else:
        assert lines and b"RateLimit" in {name for name, _value in response.raw_headers}


# ------------------------------------------------------------------ journal
async def test_the_journal_checks_find_a_leaked_key_and_foreign_paths(
    sim, session
) -> None:
    """OA-T0-S11: the key in a query or a body and a path outside the
    positive list are found."""
    await _get(session, sim.gateway_url() + MODE)
    sim.assert_secret_only_in_header(DEFAULT_KEY)
    sim.assert_only_offered_paths()
    await _get(
        session, sim.gateway_url() + "/heatingCircuits/hc9/unknown?k=" + DEFAULT_KEY
    )
    with pytest.raises(AssertionError, match="secret outside the header"):
        sim.assert_secret_only_in_header(DEFAULT_KEY)
    with pytest.raises(AssertionError, match="positive list"):
        sim.assert_only_offered_paths()
    assert sim.count(MODE) == 1


# ---------------------------------------------------------------- profiles
async def test_the_k30_and_local_profiles(session) -> None:
    """OA-T0-S12: the K30 profile answers like K40; the local profile wants a
    bearer token, sends no RateLimit, has no gateway prefix and no PUT."""
    async with SimulatedOpenWebApi(profile="k30-web", clock=SteadyClock()) as sim:
        assert sim.gateway.gateway_type == "k30"
        assert (await _get(session, sim.gateway_url() + MODE))[0] == 200
    async with SimulatedOpenWebApi(
        profile="k40-local", clock=SteadyClock(), keys={"local-token": "valid"}
    ) as sim:
        assert (await _get(session, sim.base_url + MODE, key=None))[0] == 401
        status, headers, body, _ = await _get(
            session,
            sim.base_url + MODE,
            key=None,
            headers={"Authorization": "Bearer local-token"},
        )
        assert status == 200 and "ratelimit" not in headers and body["id"] == MODE
        async with session.put(
            sim.base_url + MODE,
            json={"value": "low"},
            headers={"Authorization": "Bearer local-token"},
        ) as response:
            assert response.status == 405


# ------------------------------------------------------------------ schema
async def test_schema_check_is_tolerant_and_off_in_real_mode(session) -> None:
    """OA-T0-S13: an extra field is allowed, a wrong type is a problem; mode
    "real" checks nothing (a real answer must never fail a test run)."""
    for mode, expected in (("spec", 1), ("real", 0)):
        async with SimulatedOpenWebApi(clock=SteadyClock(), mode=mode) as sim:
            sim.gateway.documents[MODE] = {**sim.gateway.documents[MODE], "extra": 1}
            await _get(session, sim.gateway_url() + MODE)
            assert sim.schema_problems == []
            sim.gateway.documents[SETTING] = {
                **sim.gateway.documents[SETTING],
                "value": "warm",
            }
            await _get(session, sim.gateway_url() + SETTING)
            assert len(sim.schema_problems) == expected, mode
