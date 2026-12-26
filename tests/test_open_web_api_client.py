"""OA-1: the client of the Open Web API against the simulated Open Web API.

Every case sends real requests to the simulator on 127.0.0.1 (tests/helpers/
open_web_api_server.py, values synthetic); nothing reaches the Open Web API,
the manufacturer cloud or a heating. The positive list is the pinned
specification (tests/helpers/open_web_api_spec.py), as package OA-1b will
generate it for the product.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import traceback
from collections.abc import AsyncIterator, Mapping
from typing import Any

import aiohttp
import pytest
from aiohttp import web

from custom_components.bosch_buderus_heating.cloud_http import SecretValue
from custom_components.bosch_buderus_heating.open_web_api.client import (
    GATEWAY_PATH_TEMPLATE,
    MAX_QUERY_PATHS,
    OPEN_WEB_API_BASE_URL,
    GatewayKind,
    OpenWebApiClient,
    TimeLimits,
    _entries,
    gateway_kind,
    in_bulk_query,
    user_agent,
)
from custom_components.bosch_buderus_heating.open_web_api.errors import CATEGORIES
from custom_components.bosch_buderus_heating.open_web_api.key_format import (
    MAX_KEY_LENGTH,
    KeyFormatError,
    check_key_format,
)
from custom_components.bosch_buderus_heating.pointt.const import (
    DEFAULT_USER_AGENT,
    MAX_RESPONSE_BYTES,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ApiKeyRejected,
    GatewayRateLimited,
    InvalidPayload,
    PathNotOffered,
    RateLimited,
    RequestTimeout,
    ResourceOmitted,
    UnexpectedHttpStatus,
)
from custom_components.bosch_buderus_heating.pointt.redaction import safe_log_line
from tests.helpers.open_web_api_server import (
    BASIC_INFO,
    DEFAULT_KEY,
    QUERY,
    SimGateway,
    SimulatedOpenWebApi,
)
from tests.helpers.open_web_api_spec import load_contract
from tests.test_cloud_http_characterization import loopback

pytestmark = pytest.mark.usefixtures("socket_enabled")

CONTRACT = load_contract("k40-web")
SETPOINT = "/heatingCircuits/hc1/manualRoomSetpoint"
OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
VERSION = "0.9.6-test"
REQUEST_ID = re.compile(r"[0-9a-f]{32}")


def allowed(method: str, path: str) -> bool:
    """The positive list of the pinned k40-web specification."""
    return CONTRACT.match(path, method.lower()) is not None


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


def client_for(
    sim: SimulatedOpenWebApi,
    session: aiohttp.ClientSession,
    *,
    key: str = DEFAULT_KEY,
    **changes: Any,
) -> OpenWebApiClient:
    options: dict[str, Any] = {
        "allowed": allowed,
        "user_agent": user_agent(VERSION),
        "base_url": sim.base_url,
        "sleep": sim.clock.sleep,
        "wall_clock": sim.clock.time,
    }
    options.update(changes)
    return OpenWebApiClient(session, SecretValue(key), **options)


def concrete(method: str) -> list[str]:
    """One concrete path per value of every template of the pinned list
    (a placeholder without an enumeration gets a synthetic segment)."""
    paths: list[str] = []
    for template in CONTRACT.templates(method):
        variants = [template]
        for name, values in CONTRACT.path_values(template, method).items():
            options = values or ("synthetic1",)
            variants = [
                path.replace("{" + name + "}", value, 1)
                for path in variants
                for value in options
            ]
        paths += variants
    return paths


def readable_paths(sim: SimulatedOpenWebApi) -> list[str]:
    """Paths of the simulated gateway a bulk query may read."""
    return [
        path
        for path, document in sim.gateway.documents.items()
        if path != BASIC_INFO
        and not path.startswith("/recordings")
        and document.get("type") != "refEnum"
        and allowed("GET", path)
    ]


# ------------------------------------------------------------- the key
async def test_the_key_travels_only_in_its_header(open_web_api, session) -> None:
    """OA-U-01: the key is only in the header x-api-key, never in a URL, a
    query, a body or an error; a redirect is never followed."""
    sim = open_web_api
    client = client_for(sim, session)
    gateway = sim.gateway.gateway_id
    await client.list_gateways()
    await client.get_resource(gateway, SETPOINT)
    await client.query(gateway, [SETPOINT, OUTDOOR])
    await client.put_resource_value(gateway, SETPOINT, 21.0)
    assert len(sim.journal) == 4
    for entry in sim.journal:
        assert entry.headers["x-api-key"] == DEFAULT_KEY
        assert DEFAULT_KEY not in entry.path + entry.raw_query
        assert DEFAULT_KEY.encode() not in entry.body
        assert "authorization" not in {name.lower() for name in entry.headers}
    sim.assert_secret_only_in_header(DEFAULT_KEY)

    sim.set_key(DEFAULT_KEY, "revoked")
    with pytest.raises(ApiKeyRejected) as caught:
        await client.get_resource(gateway, SETPOINT)
    text = "".join(traceback.format_exception(caught.value))
    assert DEFAULT_KEY not in text + repr(caught.value.args) + repr(client)

    sim.set_key(DEFAULT_KEY, "valid")
    sent = len(sim.journal)
    sim.check_paths = False  # a forced status leaves the entry unchecked
    sim.status_next = [302]
    with pytest.raises(UnexpectedHttpStatus):
        await client.get_resource(gateway, SETPOINT)
    assert len(sim.journal) == sent + 1  # the redirect target never asked


def test_a_key_is_checked_for_its_form_without_showing_it() -> None:
    """OA-U-13: a key is valid, empty or too long; no error repeats it."""
    assert check_key_format("  owa-Key_1.2~  ") == "owa-Key_1.2~"
    cases = {
        "": "empty",
        "   ": "empty",
        "k" * (MAX_KEY_LENGTH + 1): "too_long",
        "secret\nline": "invalid_characters",
        "secret key": "invalid_characters",
        "secr\xe9t": "invalid_characters",
    }
    for raw, reason in cases.items():
        with pytest.raises(KeyFormatError) as caught:
            check_key_format(raw)
        assert caught.value.reason == reason
        shown = str(caught.value) + repr(caught.value)
        if raw.strip():
            assert raw.strip()[:6] not in shown
    assert check_key_format("k" * MAX_KEY_LENGTH)


async def test_a_401_carries_the_epoch_of_its_key(open_web_api, session) -> None:
    """OA-1-S05 (Plan 3.12, epochs): a 401 is raised with the epoch of the
    key it was sent with; after a new key it no longer counts, also when the
    answer to the old key comes in after the change."""
    sim = open_web_api
    client = client_for(sim, session, epoch=3)
    gateway = sim.gateway.gateway_id
    sim.set_key(DEFAULT_KEY, "expired")
    with pytest.raises(ApiKeyRejected) as caught:
        await client.get_resource(gateway, SETPOINT)
    assert caught.value.epoch == 3 and client.is_current(caught.value)
    assert caught.value.category == "invalid"  # no stored expiry date passed

    sim.hang_next = 1
    task = asyncio.create_task(client.get_resource(gateway, SETPOINT))
    for _ in range(200):
        if sim.concurrent:
            break
        await asyncio.sleep(0.001)
    assert sim.concurrent == 1
    sim.set_key("owa-test-key-new", "valid")
    client.replace_key(SecretValue("owa-test-key-new"), 4)
    sim.release()
    with pytest.raises(ApiKeyRejected) as late:
        await task
    assert late.value.epoch == 3
    assert not client.is_current(late.value)
    assert client.epoch == 4
    await client.get_resource(gateway, SETPOINT)
    assert sim.journal[-1].headers["x-api-key"] == "owa-test-key-new"

    expired = client_for(
        sim, session, key="owa-test-key-new", epoch=5, key_expired=lambda: True
    )
    sim.set_key("owa-test-key-new", "expired")
    with pytest.raises(ApiKeyRejected) as gone:
        await expired.get_resource(gateway, SETPOINT)
    assert gone.value.category == "expired" and gone.value.epoch == 5


async def test_no_key_or_request_id_reaches_a_log_line(
    open_web_api, session, caplog: pytest.LogCaptureFixture
) -> None:
    """OA-U-20: with every logger on DEBUG the key shows in no log line, the
    client's repr has no key, safe_log_line hides a key; the request ID of
    an error answer shows only masked."""
    caplog.set_level(logging.DEBUG)
    sim = open_web_api
    client = client_for(sim, session)
    gateway = sim.gateway.gateway_id
    await client.get_resource(gateway, SETPOINT)
    sim.gateway.fail(SETPOINT, 404)
    with pytest.raises(PathNotOffered):
        await client.get_resource(gateway, SETPOINT)
    sim.check_paths = False  # a forced status leaves the entry unchecked
    sim.status_next = [500, 429]
    for _ in range(2):
        with pytest.raises(Exception):  # noqa: B017 - any error, only the logs count
            await client.get_resource(gateway, SETPOINT)
    sim.broken_body_next = 1
    with pytest.raises(InvalidPayload):
        await client.get_resource(gateway, SETPOINT)
    sim.set_key(DEFAULT_KEY, "revoked")
    with pytest.raises(ApiKeyRejected):
        await client.list_gateways()
    assert caplog.records
    assert DEFAULT_KEY not in caplog.text
    assert REQUEST_ID.search(caplog.text) is None
    assert "Cloud answer HTTP 401, request [id]" in caplog.text
    assert DEFAULT_KEY not in repr(client)
    line = safe_log_line(f"GET x-api-key: {DEFAULT_KEY} answered")
    assert line is not None and DEFAULT_KEY not in line


# ------------------------------------------------------------- the positive list
async def test_a_path_outside_the_positive_list_is_refused_unsent(
    open_web_api, session
) -> None:
    """OA-U-22: a path the positive list does not hold raises PathNotOffered
    before anything is sent; no outage, the next request goes on."""
    sim = open_web_api
    client = client_for(sim, session)
    gateway = sim.gateway.gateway_id
    for path in (
        "/no/such/path",
        "/heatingCircuits/hc5/operationMode",
        "/heatingCircuits/hc1/../../system/basicInfo",
        "/heatingCircuits/hc1/operationMode?x=1",
        "heatingCircuits/hc1/operationMode",
        "/heatingCircuits//hc1",
    ):
        with pytest.raises(PathNotOffered) as caught:
            await client.get_resource(gateway, path)
        assert caught.value.path == path
        assert "HTTP" not in str(caught.value)
    with pytest.raises(PathNotOffered):
        await client.put_resource_value(gateway, BASIC_INFO, 1)
    with pytest.raises(PathNotOffered):
        await client.query(gateway, [SETPOINT, "/no/such/path"])
    with pytest.raises(PathNotOffered):
        await client.get_recording(gateway, SETPOINT, "P1D")
    assert sim.journal == []
    resource = await client.get_resource(gateway, SETPOINT)
    assert resource.path == SETPOINT
    assert len(sim.journal) == 1


async def test_the_client_refuses_every_path_off_the_list(
    open_web_api, session
) -> None:
    """AR-09 (R-9, INV-22): every concrete path of the pinned list is let
    through for its method; every variant off the list is refused unsent."""
    sim = open_web_api
    client = client_for(sim, session)
    gateway = sim.gateway.gateway_id
    seen: list[tuple[str, str]] = []

    def spy(method: str, path: str) -> bool:
        seen.append((method, path))
        return allowed(method, path)

    checked = client_for(sim, session, allowed=spy)
    gets = concrete("get")
    puts = concrete("put")
    assert gets and puts
    for path in gets:
        checked._check_path("GET", path)
    for path in puts:
        checked._check_path("PUT", path)
    assert len(seen) == len(gets) + len(puts)
    variants = [
        path + suffix for path in puts[:5] for suffix in ("/x", "/..", "%2F..", "?a=1")
    ]
    variants += [path.upper() for path in puts[:5]]
    variants += ["/gateways", "/", ""]
    for path in variants:
        with pytest.raises(PathNotOffered):
            await client.get_resource(gateway, path)
        with pytest.raises(PathNotOffered):
            await client.put_resource_value(gateway, path, 1)
    assert sim.journal == []


# ------------------------------------------------------------- bulk queries
async def test_a_bulk_query_reads_at_most_ten_paths(open_web_api, session) -> None:
    """OA-U-05: at most 10 paths per bulk query, never a "?" in a path,
    recordings and basicInfo never bundled; more paths go in more queries."""
    sim = open_web_api
    client = client_for(sim, session)
    gateway = sim.gateway.gateway_id
    paths = readable_paths(sim)
    assert len(paths) > MAX_QUERY_PATHS
    assert MAX_QUERY_PATHS == 10
    with pytest.raises(ValueError):
        await client.query(gateway, paths[:11])
    with pytest.raises(ValueError):
        await client.query(gateway, [])
    for path in (BASIC_INFO, "/recordings/heatSources/emon/total/compressor"):
        with pytest.raises(ValueError):
            await client.query(gateway, [SETPOINT, path])
    assert sim.journal == []
    many = paths * 2
    unique = list(dict.fromkeys(many))
    results = await client.get_resources_bulk(gateway, many, chunk_size=30)
    assert [result.path for result in results] == unique
    # each path counts against the rule per second: the second query is
    # sent once more after its burst wait
    answered = [len(entry.paths) for entry in sim.journal if entry.status == 200]
    assert answered == [MAX_QUERY_PATHS, len(unique) - MAX_QUERY_PATHS]
    assert all(len(entry.paths) <= MAX_QUERY_PATHS for entry in sim.journal)
    assert all(entry.resource == QUERY for entry in sim.journal)
    assert all("?" not in path for entry in sim.journal for path in entry.paths)


async def test_entries_are_matched_by_id_and_a_status_is_no_value(
    open_web_api, session
) -> None:
    """OA-U-06: the entries come in another order than asked and are
    matched by their id; an entry statusCode is an error of its path, never
    a reading."""
    sim = open_web_api
    client = client_for(sim, session)
    gateway = sim.gateway.gateway_id
    paths = readable_paths(sim)[:MAX_QUERY_PATHS]
    sim.gateway.entry_status[paths[3]] = 404
    sim.gateway.entry_status[paths[5]] = 500
    for order in ("shuffled", "reversed"):
        sim.bulk_order = order
        results = await client.query(gateway, paths)
        assert [result.path for result in results] == paths
        for result in results:
            if result.path in (paths[3], paths[5]):
                assert result.resource is None and not result.ok
                continue
            assert result.ok and result.resource is not None
            assert result.resource.path == result.path
            document = sim.gateway.documents[result.path]
            if document["type"] in ("floatValue", "stringValue"):
                assert result.resource.value == document["value"]
        assert results[3].status == 404
        assert isinstance(results[3].error, PathNotOffered)
        assert results[5].status == 500


async def test_missing_doubled_and_unknown_entries(open_web_api, session) -> None:
    """OA-F-17: an entry that is missing stays without a value (never 0), a
    doubled one counts once, an unknown one is ignored, a doubled one with
    another content is an error of its path."""
    sim = open_web_api
    client = client_for(sim, session)
    gateway = sim.gateway.gateway_id
    paths = readable_paths(sim)[:4]
    sim.gateway.bulk_missing.add(paths[0])
    sim.gateway.bulk_duplicate.add(paths[1])
    results = await client.query(gateway, paths)
    assert results[0].resource is None and results[0].status is None
    assert isinstance(results[0].error, ResourceOmitted)
    assert results[1].ok and results[2].ok and results[3].ok
    assert [result.path for result in results] == paths

    item = {"id": SETPOINT, "type": "floatValue", "value": 20.0}
    other = {**item, "value": 22.0}
    stranger = {"id": "/not/asked", "type": "floatValue", "value": 1.0}
    found = _entries(
        gateway, [SETPOINT, OUTDOOR], {"references": [stranger, item, other]}
    )
    assert isinstance(found[0].error, InvalidPayload) and found[0].resource is None
    assert isinstance(found[1].error, ResourceOmitted)
    with pytest.raises(InvalidPayload):
        _entries(gateway, [SETPOINT], {"type": "query"})


# ------------------------------------------------------------- failures
async def test_a_hanging_answer_ends_at_its_time_limit(open_web_api, session) -> None:
    """OA-F-14: a hanging answer ends at the time limit of the request; it
    leaves nothing in flight and the next request is answered. The default
    limits are those of Plan 3.7 (connect 10 s, read 60 s, write 30 s)."""
    sim = open_web_api
    assert TimeLimits() == TimeLimits(connect=10.0, read=60.0, write=30.0)
    scope = client_for(sim, session).transport.rules.scope
    read = scope.timeout("GET", "gateways/1/heatingCircuits/hc1/manualRoomSetpoint")
    write = scope.timeout("PUT", "gateways/1/heatingCircuits/hc1/manualRoomSetpoint")
    assert (read.total, read.connect, write.total) == (60.0, 10.0, 30.0)
    limits = TimeLimits(connect=0.05, read=0.05, write=0.05)
    client = client_for(sim, session, limits=limits)
    gateway = sim.gateway.gateway_id
    sim.hang_next = 1
    try:
        async with asyncio.timeout(1.0):
            await client.get_resource(gateway, SETPOINT)
    except RequestTimeout:
        pass
    except TimeoutError:
        pytest.fail("the request had no time limit")
    else:
        pytest.fail("a hanging answer was taken as an answer")
    sim.release()
    for _ in range(100):
        if not sim.concurrent:
            break
        await asyncio.sleep(0.001)
    resource = await client.get_resource(gateway, SETPOINT)
    assert resource.path == SETPOINT


async def test_a_broken_empty_or_huge_body_is_a_defined_error(
    open_web_api, session, caplog: pytest.LogCaptureFixture
) -> None:
    """OA-F-16: a broken, empty or huge answer gives a defined error, never
    its text in a log line."""
    caplog.set_level(logging.DEBUG)
    sim = open_web_api
    sim.check_paths = False  # a forced fault leaves the entry unchecked
    client = client_for(sim, session)
    sim.broken_body_next = 1
    with pytest.raises(InvalidPayload):
        await client.get_resource(sim.gateway.gateway_id, SETPOINT)

    marker = b"synthetic-body-marker"
    bodies = {
        "empty": b"",
        "huge": b'{"id": "' + marker + b'", "v": "' + b"x" * MAX_RESPONSE_BYTES + b'"}',
        "html": b"<html>" + marker + b"</html>",
        "list": b"[1, 2, 3]",
    }
    for body in bodies.values():

        async def handler(_request: web.Request, body: bytes = body) -> web.Response:
            return web.Response(body=body, content_type="application/json")

        async with loopback(handler) as url:
            other = client_for(sim, session, base_url=url)
            with pytest.raises(InvalidPayload):
                await other.get_resource("100000001", SETPOINT)
    assert marker.decode() not in caplog.text


async def test_broken_rate_headers_are_tolerated(open_web_api, session) -> None:
    """OA-F-18: broken, unknown or missing rate limit headers break nothing:
    the answer is used, the state counts as unusable (the request gate then
    keeps its own book); other spellings read like the measured one."""
    sim = open_web_api
    heard: list[tuple[str, int]] = []
    client = client_for(
        sim,
        session,
        header_listener=lambda scope, _headers, status: heard.append((scope, status)),
    )
    gateway = sim.gateway.gateway_id
    for mode in ("broken", "unknown", "missing"):
        sim.header_mode = mode
        resource = await client.get_resource(gateway, SETPOINT)
        assert resource.path == SETPOINT
    assert client.diagnostics()["rate_headers_unusable"] == 3
    assert client.diagnostics()["gateways"] == []
    states = []
    for mode in ("full", "unordered", "split", "upper"):
        sim.header_mode = mode
        await client.get_resource(gateway, SETPOINT)
        (view,) = client.diagnostics()["gateways"]
        states.append({name: view[name]["quota"] for name in ("default", "burst")})
    assert states == [{"default": 1000, "burst": 10}] * 4
    assert client.diagnostics()["rate_headers_unusable"] == 3
    sim.header_mode = "missing"
    sim.gateway.fail(SETPOINT, 404)
    with pytest.raises(PathNotOffered):
        await client.get_resource(gateway, SETPOINT)
    # only successful answers count (Plan 3.7)
    assert client.diagnostics()["rate_headers_unusable"] == 3
    assert heard == [(gateway, 200)] * 7 + [(gateway, 404)]


# ------------------------------------------------------------- rate limits
async def test_a_burst_429_on_a_put_is_sent_once_more_after_its_wait(
    open_web_api, session
) -> None:
    """OA-I-20 (client part, OA-1): a burst 429 on a PUT is sent exactly once
    more, after the wait w; the change is carried out once. A second burst
    429 is raised and nothing is sent a third time."""
    sim = open_web_api
    client = client_for(sim, session)
    gateway = sim.gateway.gateway_id
    for _ in range(10):  # use up the rule per second
        await client.get_resource(gateway, OUTDOOR)
    start = len(sim.journal)
    try:
        await client.put_resource_value(gateway, SETPOINT, 22.5)
    except GatewayRateLimited:
        pytest.fail("the burst 429 was sent again without its wait")
    puts = sim.journal[start:]
    assert [(entry.method, entry.status) for entry in puts] == [
        ("PUT", 429),
        ("PUT", 204),
    ]
    assert puts[1].monotonic - puts[0].monotonic >= 1.0

    async def no_wait(_seconds: float) -> None:
        return None

    hurried = client_for(sim, session, sleep=no_wait)
    await sim.clock.sleep(1.0)
    for _ in range(10):
        await hurried.get_resource(gateway, OUTDOOR)
    start = len(sim.journal)
    raised: BaseException | None = None
    try:
        await hurried.put_resource_value(gateway, SETPOINT, 23.0)
    except Exception as err:
        raised = err
    assert type(raised) is GatewayRateLimited, repr(raised)
    assert [entry.status for entry in sim.journal[start:]] == [429, 429]


async def test_the_transport_of_the_open_web_api_has_no_brake(
    open_web_api, session
) -> None:
    """OA-F-08 (transport part, OA-1; INV-33): a 429 never stops the
    transport itself: the next request is sent (the request gate alone owns
    the pause); a 429 without a header is RateLimited of the access."""
    sim = open_web_api
    client = client_for(sim, session)
    gateway = sim.gateway.gateway_id
    assert client.transport.rules.brake is None
    sim.consume_foreign(1000)
    for _ in range(2):
        with pytest.raises(GatewayRateLimited) as caught:
            await client.get_resource(gateway, SETPOINT)
        assert caught.value.retry_after is not None and caught.value.retry_after > 0
    assert [entry.status for entry in sim.journal] == [429, 429]
    sim.check_paths = False  # a forced status leaves the entry unchecked
    sim.status_next = [429, 429]
    for _ in range(2):
        with pytest.raises(RateLimited) as plain:
            await client.list_gateways()
        assert not isinstance(plain.value, GatewayRateLimited)
    assert len(sim.journal) == 4


# ------------------------------------------------------------- gateways
async def test_gateway_types_and_pages_of_the_list(steady_clock, session) -> None:
    """OA-U-11: k40 and k30 are offered, iCom and unknown types are not;
    the list is read page by page."""
    gateways = [SimGateway(f"10000{index:04d}", "k40") for index in range(9)]
    gateways += [
        SimGateway("200000001", "k30"),
        SimGateway("200000002", "icom-ce"),
        SimGateway("200000003", "k21"),
    ]
    async with SimulatedOpenWebApi(clock=steady_clock, gateways=gateways) as sim:
        # The simulator names its page parameter "page" (OA-4a: the client
        # reads further pages only with a known parameter).
        client = client_for(sim, session, page_parameter="page")
        entries = await client.list_gateways()
        assert [entry.gateway_id for entry in entries] == [
            gateway.gateway_id for gateway in gateways
        ]
        assert len(sim.journal) == 2  # two pages of 10
        offered = {entry.gateway_type: entry.offered for entry in entries}
        assert offered == {"k40": True, "k30": True, "icom-ce": False, "k21": False}
        assert "100000000" not in repr(entries[0])
    assert gateway_kind("K40RF") is GatewayKind.K40
    assert gateway_kind("k30") is GatewayKind.K30
    assert gateway_kind("iCom") is GatewayKind.ICOM
    assert gateway_kind("K21") is GatewayKind.UNKNOWN
    assert gateway_kind(None) is GatewayKind.UNKNOWN


def test_server_path_and_user_agent_follow_the_pin() -> None:
    """OA-1-S06 (Plan 3.8): the base URL and the gateway path of the client
    are those of the pinned specification; the User-Agent names product and
    version only, not the app identifier."""
    assert CONTRACT.server_url == OPEN_WEB_API_BASE_URL + GATEWAY_PATH_TEMPLATE
    assert OPEN_WEB_API_BASE_URL.startswith("https://")
    assert user_agent("0.9.6") == "ha-bosch-buderus-heating/0.9.6"
    assert user_agent("0.9.6 (Max Mustermann)") == "ha-bosch-buderus-heating/unknown"
    assert user_agent("0.9.6") != DEFAULT_USER_AGENT


async def test_the_user_agent_is_sent(open_web_api, session) -> None:
    """OA-1-S06: every request carries the User-Agent of the integration."""
    sim = open_web_api
    await client_for(sim, session).list_gateways()
    headers = {name.lower(): value for name, value in sim.journal[0].headers.items()}
    assert headers["user-agent"] == "ha-bosch-buderus-heating/" + VERSION


# ------------------------------------------------------------- diagnostics
async def test_the_diagnostics_hold_no_key_gateway_or_request_id(
    open_web_api, session
) -> None:
    """OA-U-14: the diagnostics of the client hold the rate limit state per
    gateway (as a running number) and error categories; never the key, a
    gateway ID or a request ID."""
    sim = open_web_api
    client = client_for(sim, session)
    gateway = sim.gateway.gateway_id
    await client.get_resource(gateway, SETPOINT)
    sim.gateway.fail(OUTDOOR, 404)
    with pytest.raises(PathNotOffered):
        await client.get_resource(gateway, OUTDOOR)
    sim.set_key(DEFAULT_KEY, "revoked")
    with pytest.raises(ApiKeyRejected):
        await client.get_resource(gateway, SETPOINT)
    diagnostics = client.diagnostics()
    text = json.dumps(diagnostics)
    assert DEFAULT_KEY not in text
    assert gateway not in text
    assert REQUEST_ID.search(text) is None
    assert diagnostics["last_error"] == "unauthorized"
    assert diagnostics["errors"] == {"not_found": 1, "unauthorized": 1}
    assert set(diagnostics["errors"]) <= CATEGORIES
    (state,) = diagnostics["gateways"]
    assert state["gateway"] == 1
    assert state["default"]["quota"] == 1000
    assert state["default"]["window"] == 86400
    assert 0 < state["default"]["available"] <= 1000
    assert state["burst"]["quota"] == 10


async def test_the_answer_headers_reach_the_listener_with_their_scope(
    open_web_api, session
) -> None:
    """OA-1-S07 (Plan 3.3): the request gate hears the headers of every
    answer with its scope (the gateway, or "platform" for the gateway list),
    also of an error answer; a failing listener never stops a request."""
    sim = open_web_api
    heard: list[tuple[str, int]] = []

    def listener(scope: str, _headers: Mapping[str, str], status: int) -> None:
        heard.append((scope, status))
        if len(heard) == 2:
            raise RuntimeError("listener failed")

    client = client_for(sim, session, header_listener=listener)
    gateway = sim.gateway.gateway_id
    await client.list_gateways()
    await client.get_resource(gateway, SETPOINT)
    sim.gateway.fail(SETPOINT, 404)
    with pytest.raises(PathNotOffered):
        await client.get_resource(gateway, SETPOINT)
    await client.get_resource(gateway, OUTDOOR)
    assert heard == [
        ("platform", 200),
        (gateway, 200),
        (gateway, 404),
        (gateway, 200),
    ]


@pytest.mark.parametrize(
    ("path", "bundled"),
    [
        ("/system/basicInfo", False),
        ("/recordings", False),
        ("/recordings/heatSources/emon/total/burner", False),
        ("/gateway/query", False),
        ("/system/basicInfoX", True),
        ("/recordingsX", True),
        ("/heatingCircuits/hc1/actualSupplyTemperature", True),
    ],
)
def test_oa_5a_fix_paths_the_specification_answers_only_alone(
    path: str, bundled: bool
) -> None:
    """OA-5a-FIX: ``/system/basicInfo`` (403 in a bulk query), the
    recordings (only per request with their interval) and ``/query`` itself
    never go into a bulk query; every other path may."""
    assert in_bulk_query(path) is bundled
