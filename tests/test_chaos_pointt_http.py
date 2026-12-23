"""Chaos: any HTTP answer of the cloud, at the level of the HTTP connection.

Status codes, headers, empty bodies, texts that are no JSON, cut-off JSON,
deep nesting, huge numbers and oversized bodies reach the PointT client and
its sign-in only as a result or as a PointT error: never as another
exception, never as a write, never with the text of the answer. Every write
of the client (X64) sends its request exactly once, whatever the answer; only
a refused access token sends it once more, with the renewed token. A cloud
that drops the connection after a write arrived never reports it as unsent.
"""

from __future__ import annotations

import asyncio
import gzip
import tracemalloc
from collections.abc import Awaitable, Callable
from datetime import date, datetime
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp import web
from hypothesis import example, given
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.pointt import (
    InvalidPayload,
    PointTClient,
    PointTError,
    RetryPolicy,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.auth import (
    AuthorizationGrant,
    OAuthClient,
)
from custom_components.bosch_buderus_heating.pointt.const import MAX_RESPONSE_BYTES
from custom_components.bosch_buderus_heating.pointt.models import AuthTokens, Brand
from tests.helpers.chaos_external import (
    JSON,
    SECRET,
    Answer,
    answer_server,
    answers,
    captured_logs,
    json_text,
    mutated,
    nested,
)

pytestmark = [pytest.mark.chaos, pytest.mark.usefixtures("socket_enabled")]

GATEWAY = "gateway-one"
PATHS = ("/heatingCircuits/hc1/roomtemperature", "/system/info")
# No pause between two attempts of a read: the examples stay quick.
QUICK = RetryPolicy(attempts=2, base_delay=0.0, maximum_delay=0.0)

type Call = Callable[[PointTClient], Awaitable[object]]

# Every read of the client; each is one or two GET requests (or the bulk read).
READS: dict[str, Call] = {
    "gateways": lambda client: client.get_gateways(),
    "gateway": lambda client: client.get_gateway(GATEWAY),
    "part_number": lambda client: client.get_part_number(GATEWAY),
    "resource": lambda client: client.get_resource(GATEWAY, PATHS[0]),
    "bulk": lambda client: client.get_resources_bulk(GATEWAY, PATHS),
    "payload": lambda client: client.get_resource_payload(
        GATEWAY, "/energy/history", {"entry": 1}
    ),
    "recording": lambda client: client.get_recording(
        GATEWAY,
        "/recordings/heatSources/total/energyMonitoring/outputProduced",
        "2026-11",
    ),
    "firmware": lambda client: client.get_firmware_updates(GATEWAY),
    "tariff": lambda client: client.get_tariff_hours(GATEWAY, 1, date(2026, 11, 13)),
    "wallbox": lambda client: client.get_wallbox_section(GATEWAY, "telemetry"),
    "wallbox_history": lambda client: client.get_wallbox_history(
        GATEWAY, "chargelog", datetime(2026, 11, 1), datetime(2026, 11, 2)
    ),
}

HOLIDAY = {"startStop": "2026-12-01/2026-12-03", "assignedTo": ["hc1"]}
# Every write of the client; each sends one request (PUT, POST or DELETE).
WRITES: dict[str, Call] = {
    "value": lambda client: client.put_resource_value(GATEWAY, PATHS[0], 21.5),
    "json": lambda client: client.put_resource_json(GATEWAY, PATHS[0], [1, 2]),
    "raw_json": lambda client: client.put_resource_raw_json(
        GATEWAY,
        "/heatingCircuits/hc1/switchPrograms/A",
        [{"dayOfWeek": "Mo", "switchPoint": 360, "setpoint": "comfort"}],
    ),
    "object": lambda client: client.put_resource_object(
        GATEWAY, "/dhwCircuits/dhw1/switchPrograms/A", {"switchPoints": []}
    ),
    "post": lambda client: client.post_resource(
        GATEWAY, "/heatingCircuits/hc1/switchPrograms", {"name": "x"}
    ),
    "delete": lambda client: client.delete_resource(GATEWAY, PATHS[0]),
    "icom_holiday": lambda client: client.put_icom_holiday_assignments(
        GATEWAY, 1, ("hc1", "dhw1")
    ),
    "holiday_create": lambda client: client.create_holiday_period(GATEWAY, HOLIDAY),
    "holiday_update": lambda client: client.update_holiday_period(GATEWAY, 1, HOLIDAY),
    "holiday_delete": lambda client: client.delete_holiday_period(GATEWAY, 1),
    "wallbox": lambda client: client.post_wallbox_command(
        GATEWAY, "force/limit", {"limit": 16}
    ),
}


class Renewing:
    """An access token the sign-in renews when the cloud refuses it."""

    def __init__(self) -> None:
        self.renewals = 0

    async def get_access_token(
        self, *, force_refresh: bool = False, rejected_token: str | None = None
    ) -> str:
        if force_refresh:
            self.renewals += 1
            return "synthetic-renewed"
        return "synthetic-access"


# The usual shapes of the answers, as the start of a mutation.
RESOURCE = {
    "id": PATHS[0],
    "type": "floatValue",
    "value": 21.5,
    "unitOfMeasure": "C",
    "writeable": 0,
    "state": [{"open": -3276.8}, {"short": 3276.7}],
}
SHAPES = st.sampled_from(
    [
        RESOURCE,
        [{"deviceId": GATEWAY, "deviceType": "k40", "firmwareVersion": "1"}],
        [
            {
                "gatewayId": GATEWAY,
                "resourcePaths": [
                    {
                        "resourcePath": PATHS[0],
                        "serverStatus": 200,
                        "gatewayResponse": {"status": 200, "payload": RESOURCE},
                    }
                ],
            }
        ],
        {"type": "yRecording", "unitOfMeasure": "kWh", "recording": [{"y": 1, "c": 1}]},
    ]
).flatmap(mutated)


async def _read(server, call: str) -> tuple[object, PointTError | None]:
    async with aiohttp.ClientSession() as session:
        client = PointTClient(
            session, "synthetic-access", base_url=server.url, retry_policy=QUICK
        )
        try:
            return await READS[call](client), None
        except PointTError as err:
            return None, err


@given(
    call=st.sampled_from(sorted(READS)),
    answer=answers(SHAPES | JSON),
)
@example(call="bulk", answer=Answer(body=nested(1500)))
@example(call="resource", answer=Answer(body=nested(200_000, closed=False)))
@example(call="resource", answer=Answer(body=b'{"value": ' + b"9" * 5000 + b"}"))
@example(call="gateways", answer=Answer(body=json_text([{"deviceId": 10**400}])))
async def test_any_cloud_answer_is_a_result_or_a_pointt_error(
    call: str, answer: Answer
) -> None:
    with captured_logs() as records:
        async with answer_server() as server:
            server.answer = answer
            _result, error = await _read(server, call)
    # A read stays a read: only GET requests and the bulk read, at most one
    # repeated attempt and one with a renewed token.
    assert all(
        method == "GET" or (method, path) == ("POST", "/bulk")
        for method, path in server.requests
    ), server.requests
    assert len(server.requests) <= 4
    if error is not None:
        assert SECRET not in f"{error} {error!r}"
    assert not [record for record in records if SECRET in record.getMessage()]


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(nested(1500), id="nested-1500"),
        pytest.param(nested(200_000), id="nested-200000"),
        pytest.param(nested(200_000, closed=False), id="open-200000"),
    ],
)
async def test_a_deeply_nested_cloud_answer_is_an_invalid_answer(body: bytes) -> None:
    async with answer_server() as server:
        server.answer = Answer(body=body)
        _result, error = await _read(server, "resource")
    assert isinstance(error, InvalidPayload)


@pytest.mark.parametrize(
    "number",
    [
        pytest.param(b"9" * 5000, id="more-digits-than-python-reads"),
        pytest.param(b"1" + b"0" * 400, id="beyond-the-float-range"),
        pytest.param(b"-1" + b"0" * 400, id="beyond-the-float-range-negative"),
    ],
)
async def test_a_number_beyond_the_float_range_voids_only_itself(
    number: bytes,
) -> None:
    """Like 1e400 or NaN: no number a reading can have. X60: the value alone
    becomes null (no new reading); the answer itself stays readable."""
    body = b'{"id": "' + PATHS[0].encode() + b'", "type": "floatValue", "value": '
    async with answer_server() as server:
        server.answer = Answer(body=body + number + b"}")
        resource, error = await _read(server, "resource")
    assert error is None
    assert resource.has_value
    assert resource.value is None


async def test_the_largest_float_number_is_still_a_reading() -> None:
    body = json_text({**RESOURCE, "value": 10**308, "minValue": -(10**308)})
    async with answer_server() as server:
        server.answer = Answer(body=body)
        resource, error = await _read(server, "resource")
    assert error is None
    assert resource.value == 10**308
    assert resource.metadata.minimum == -1e308


async def test_a_compressed_oversized_answer_is_read_only_up_to_the_limit() -> None:
    """200 MB of packed spaces are no reason to hold them all in memory."""
    packed = gzip.compress(b" " * (200 * 1024 * 1024))
    async with answer_server() as server:
        server.answer = Answer(headers={"Content-Encoding": "gzip"}, body=packed)
        tracemalloc.start()
        try:
            _result, error = await _read(server, "resource")
            peak = tracemalloc.get_traced_memory()[1]
        finally:
            tracemalloc.stop()
    # The size limit of the transport ends the read (InvalidPayload). Older
    # aiohttp releases (Home Assistant 2026.5) unpack larger parts at once and
    # end the transfer themselves (ServiceUnavailable): a PointT error as
    # well, with a bound of their own well below the unpacked size.
    assert isinstance(error, InvalidPayload | ServiceUnavailable)
    unpacks_in_parts = tuple(map(int, aiohttp.__version__.split(".")[:2])) >= (3, 14)
    assert peak < (8 * MAX_RESPONSE_BYTES if unpacks_in_parts else 128 * 1024 * 1024)


# --- writes ------------------------------------------------------------------


@given(call=st.sampled_from(sorted(WRITES)), answer=answers(SHAPES | JSON))
@example(call="value", answer=Answer(status=401))
@example(call="value", answer=Answer(status=502))
@example(call="holiday_create", answer=Answer(status=401))
@example(call="delete", answer=Answer(status=503, headers={"Retry-After": "1"}))
@example(call="wallbox", answer=Answer(status=500))
@example(call="raw_json", answer=Answer(status=408))
async def test_any_cloud_answer_to_a_write_sends_it_once(
    call: str, answer: Answer
) -> None:
    # X64 (B-H1): never repeated, whatever the cloud answers; a refused
    # access token sends it once more, with the renewed token.
    tokens = Renewing()
    with captured_logs() as records:
        async with answer_server() as server, aiohttp.ClientSession() as session:
            server.answer = answer
            client = PointTClient(
                session, tokens, base_url=server.url, retry_policy=QUICK
            )
            try:
                await WRITES[call](client)
            except PointTError as err:
                assert SECRET not in f"{err} {err!r}"
    writes = [request for request in server.requests if request[0] != "GET"]
    assert writes == server.requests, server.requests
    expected = 2 if answer.status == 401 else 1
    assert len(writes) == expected, (answer.status, server.requests)
    assert tokens.renewals == (1 if answer.status == 401 else 0)
    assert not [record for record in records if SECRET in record.getMessage()]


async def test_a_write_the_cloud_drops_after_receiving_is_never_unsent() -> None:
    """The request arrived; the cloud closes the connection without an
    answer. Whether it was applied is open: never reported as unsent (which
    would let another way send it again)."""
    seen: list[str] = []

    async def drop(request: web.Request) -> web.StreamResponse:
        await request.read()
        seen.append(request.method)
        assert request.transport is not None
        request.transport.close()
        await asyncio.sleep(1)
        return web.Response(status=204)

    from tests.test_pointt_transport_and_client import serve

    async with (
        serve([("*", "/{tail:.*}", drop)]) as url,
        aiohttp.ClientSession() as session,
    ):
        client = PointTClient(
            session, "synthetic-access", base_url=url, retry_policy=QUICK
        )
        for name, call in WRITES.items():
            with pytest.raises(PointTError) as raised:
                await call(client)
            assert getattr(raised.value, "request_sent", None) is not False, name
    assert len(seen) == len(WRITES)


# --- sign-in -----------------------------------------------------------------

TOKEN = {
    "access_token": "synthetic-access-" + SECRET,
    "refresh_token": "synthetic-refresh-" + SECRET,
    "expires_in": 3600,
    "token_type": "Bearer",
    "scope": "openid",
    "refresh_expires_in": 7200,
}
REJECTION = {"error": "invalid_grant", "error_description": "refresh " + SECRET}


@given(
    refresh=st.booleans(),
    answer=answers(st.sampled_from([TOKEN, REJECTION]).flatmap(mutated) | JSON),
)
@example(refresh=True, answer=Answer(body=json_text({**TOKEN, "expires_in": 10**400})))
@example(
    refresh=False,
    answer=Answer(body=json_text({**TOKEN, "refresh_expires_in": -(10**400)})),
)
@example(refresh=True, answer=Answer(status=400, body=nested(4000, closed=False)))
async def test_any_answer_of_the_sign_in_is_keys_or_a_pointt_error(
    refresh: bool, answer: Answer
) -> None:
    with captured_logs() as records:
        async with answer_server() as server, aiohttp.ClientSession() as session:
            server.answer = answer
            client = OAuthClient(session, token_url=server.url + "/token")
            # L-49: where another token address answers 404 or 405, the code
            # goes once to the fixed address; here the same local server.
            fixed = patch(
                "custom_components.bosch_buderus_heating.pointt.auth.OAUTH_TOKEN_URL",
                server.url + "/fixed-token",
            )
            with fixed:
                tokens = await _sign_in(client, refresh=refresh)
    fallback = not refresh and answer.status in (404, 405)
    assert server.requests in (
        [("POST", "/token")],
        [("POST", "/token"), ("POST", "/fixed-token")] if fallback else None,
    )
    assert not [record for record in records if SECRET in record.getMessage()]
    if tokens is not None:
        assert tokens.access_token
        assert tokens.expires_at == tokens.expires_at  # never NaN
        assert SECRET not in repr(tokens)


async def _sign_in(client: OAuthClient, *, refresh: bool) -> AuthTokens | None:
    """The tokens of the sign-in or renewal, or None after a PointT error."""
    try:
        if refresh:
            return await client.refresh("synthetic-refresh-" + SECRET)
        return await client.exchange_code(
            Brand.BOSCH,
            AuthorizationGrant(
                "synthetic-code-" + SECRET, "synthetic-verifier-" + SECRET
            ),
        )
    except PointTError as err:
        assert SECRET not in f"{err} {err!r}"
        assert SECRET not in repr(getattr(err, "rejection", None))
        return None


@pytest.mark.parametrize("lifetime", [10**400, -(10**400)])
async def test_a_session_lifetime_beyond_the_float_range_falls_back_to_the_default(
    lifetime: int,
) -> None:
    """S-48: an unusable lifetime is no error; the short default applies."""
    async with answer_server() as server, aiohttp.ClientSession() as session:
        server.answer = Answer(body=json_text({**TOKEN, "expires_in": lifetime}))
        tokens = await OAuthClient(session, token_url=server.url).refresh("synthetic")
    assert tokens.expiry_source == "default"
    assert tokens.refresh_token == TOKEN["refresh_token"]


async def test_a_refresh_lifetime_beyond_the_float_range_is_not_reported() -> None:
    async with answer_server() as server, aiohttp.ClientSession() as session:
        server.answer = Answer(body=json_text({**TOKEN, "refresh_expires_in": 10**400}))
        tokens = await OAuthClient(session, token_url=server.url).refresh("synthetic")
    assert tokens.refresh_expires_in is None
    assert tokens.access_token == TOKEN["access_token"]
