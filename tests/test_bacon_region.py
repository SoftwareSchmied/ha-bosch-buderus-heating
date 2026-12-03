"""P18.1: the region of the account from the device list in record form."""

import asyncio
import inspect
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import aiohttp
import pytest
from aiohttp import web

from custom_components.bosch_buderus_heating.bacon import flow, rac_energy
from custom_components.bosch_buderus_heating.bacon.client import BaconClient
from custom_components.bosch_buderus_heating.bacon.models import (
    CLAIM_URL,
    CLAIM_V2_URL,
    LIVE_URL,
    MAX_DEVICES,
    BaconError,
    broker_host,
    claim_records,
    history_url,
)
from custom_components.bosch_buderus_heating.pointt import AuthTokens
from custom_components.bosch_buderus_heating.pointt.transport import RateLimitBackoff
from tests.test_bacon_contracts import provider, token
from tests.test_bacon_session import Mqtt, environment
from tests.test_pointt_transport_and_client import serve

MODULE = "custom_components.bosch_buderus_heating.bacon.session"
pytestmark = pytest.mark.usefixtures("socket_enabled")


def record(serial, region="eu-central-1", **extra):
    return {"serialNumber": serial, "type": "rac", "region": region, **extra}


# --- the record list ---------------------------------------------------------


def test_records_give_serials_and_drop_every_other_field():
    payload = [
        record("serial-A", name="private title", user="someone", created=1),
        record("serial-B"),
    ]
    assert claim_records(payload) == (("serial-A", "serial-B"), "eu")
    assert claim_records([]) == ((), "eu")


@pytest.mark.parametrize(
    ("regions", "expected"),
    [
        (["us-east-1", "us-east-1", "eu-central-1"], "us"),
        (["eu-central-1", "us-east-1"], "eu"),  # a tie is the EU
        (["US-EAST-1"], "us"),
        (["Eu"], "eu"),
        (["ap-southeast-1", "ap-southeast-1", "us-west-2"], "us"),
        (["ap-southeast-1"], "eu"),
        ([None, 5, True, ["us"], {"us": 1}], "eu"),
        (["us" + "x" * 31], "eu"),  # longer than 32 characters: no region
        (["us" + "x" * 30], "us"),
        ([" us-east-1"], "us"),
    ],
)
def test_the_region_most_records_name_wins(regions, expected):
    payload = [record(f"serial-{i}", region) for i, region in enumerate(regions)]
    assert claim_records(payload)[1] == expected


@pytest.mark.parametrize(
    ("selected", "expected"),
    [
        # X97: one selected US device beside two EU entries not in use.
        (("serial-0",), "us"),
        (("serial-1", "serial-2"), "eu"),
        # A selected device without a usable region: all records vote.
        (("serial-3",), "eu"),
        ((), "eu"),
    ],
)
def test_only_the_selected_devices_name_the_region(selected, expected):
    payload = [
        record("serial-0", "us-east-1"),
        record("serial-1"),
        record("serial-2"),
        record("serial-3", None),
    ]
    assert claim_records(payload, selected)[1] == expected


async def test_the_device_list_takes_the_region_of_the_selected_device():
    """X97: the broker of the device in use, not of the account's majority."""
    seen, routes = server(
        lambda _: web.json_response(
            [record("serial-A", "us-east-1"), record("serial-B"), record("serial-C")]
        )
    )
    async for client in listing(routes):
        assert await client.get_devices(("serial-A",)) == (
            "serial-A",
            "serial-B",
            "serial-C",
        )
        assert client.region == "us"
        assert client.broker == "broker.use1.bacon.bosch-tt-cw.com"
        await client.get_devices()
        assert client.region == "eu"
    assert seen == ["v2", "v2"]


def test_a_record_without_a_valid_serial_is_left_out():
    payload = [
        record("serial-A"),
        record("a/b", "us-east-1"),
        record("+", "us-east-1"),
        {"region": "us-east-1"},
        "serial-C",
        None,
        record(5, "us-east-1"),
    ]
    assert claim_records(payload) == (("serial-A",), "eu")


@pytest.mark.parametrize(
    "payload",
    [
        None,
        {"serialNumber": "serial-A"},
        "serial-A",
        [record("serial-A"), record("serial-A")],
        [record(f"serial-{i}") for i in range(MAX_DEVICES + 1)],
        [{"serialNumber": "a/b"}],
        ["serial-A"],
    ],
)
def test_an_unusable_list_is_invalid(payload):
    with pytest.raises(BaconError, match="invalid_device_list"):
        claim_records(payload)


def test_addresses_of_each_region():
    assert broker_host("eu") == "broker.euc1.bacon.bosch-tt-cw.com"
    assert broker_host("us") == "broker.use1.bacon.bosch-tt-cw.com"
    assert broker_host("ap") == "broker.euc1.bacon.bosch-tt-cw.com"
    assert history_url("us") == "https://history.use1.bacon.bosch-tt-cw.com/graphql"
    assert history_url("eu") == rac_energy.GRAPHQL_URL
    assert (
        CLAIM_V2_URL == "https://claiming.bacon.bosch-tt-cw.com/v2/users/self/devices"
    )
    assert LIVE_URL == "https://claiming.bacon.bosch-tt-cw.com/v1/users/self/live"
    client = BaconClient(None, provider())
    assert client.v2_url == CLAIM_V2_URL and client.url == CLAIM_URL
    assert client.live_url == LIVE_URL
    assert client.broker == broker_host("eu")
    client.region = "us"
    assert client.broker == broker_host("us")
    assert rac_energy.graphql_url(client) == history_url("us")
    # A list of another address (a local test server) has no record list.
    assert BaconClient(None, provider(), url="http://x/devices").v2_url is None


# --- HTTP: record list first, earlier list as fallback -----------------------


async def listing(routes, **kwargs):
    async with (
        serve(routes) as url,
        aiohttp.ClientSession() as http,
    ):
        client = BaconClient(
            http, provider(), url=url + "/v1", v2_url=url + "/v2", **kwargs
        )
        yield client


def server(v2, v1=None):
    seen = []

    async def first(request):
        seen.append("v2")
        return await v2(request) if inspect.iscoroutinefunction(v2) else v2(request)

    async def second(request):
        seen.append("v1")
        return web.json_response(["serial-A"]) if v1 is None else v1(request)

    return seen, [("GET", "/v2", first), ("GET", "/v1", second)]


async def test_us_records_choose_the_us_region():
    seen, routes = server(
        lambda _: web.json_response(
            [record("serial-A", "us-east-1"), record("serial-B", "us-east-1")]
        )
    )
    async for client in listing(routes):
        assert await client.get_devices() == ("serial-A", "serial-B")
        assert client.region == "us" and client.device_list_source == "v2"
        assert client.broker == "broker.use1.bacon.bosch-tt-cw.com"
        assert await client.get_devices() == ("serial-A", "serial-B")
    assert seen == ["v2", "v2"]


@pytest.mark.parametrize(
    "answer",
    [
        lambda _: web.Response(status=404),
        lambda _: web.Response(status=405),
        lambda _: web.json_response({"devices": []}),
        lambda _: web.Response(body=b"not json"),
        lambda _: web.json_response([record("x")] * 2),
        lambda _: web.Response(body=b"[" + b" " * (128 * 1024) + b"]"),
    ],
)
async def test_an_unoffered_or_unreadable_record_list_falls_back_once(answer):
    seen, routes = server(answer)
    async for client in listing(routes):
        client.region = "us"
        assert await client.get_devices() == ("serial-A",)
        assert client.region == "eu" and client.device_list_source == "v1_fallback"
        assert client.v2_unsupported
        # The rest of the session asks only the earlier list.
        assert await client.get_devices() == ("serial-A",)
    assert seen == ["v2", "v1", "v1"]


@pytest.mark.parametrize(
    ("status", "category"),
    [
        (400, "service_unavailable"),
        (500, "service_unavailable"),
        (403, "authentication"),
    ],
)
async def test_other_answers_of_the_record_list_never_fall_back(status, category):
    seen, routes = server(lambda _: web.Response(status=status))
    async for client in listing(routes):
        with pytest.raises(BaconError, match=category):
            await client.get_devices()
        assert not client.v2_unsupported and client.device_list_source is None
    assert seen == ["v2"]


async def test_a_429_of_the_record_list_pauses_without_a_fallback():
    seen, routes = server(
        lambda _: web.Response(status=429, headers={"Retry-After": "120"})
    )
    backoff = RateLimitBackoff()
    async for client in listing(routes, backoff=backoff):
        with pytest.raises(BaconError, match="rate_limited"):
            await client.get_devices()
        assert backoff.remaining > 0 and not client.v2_unsupported
    assert seen == ["v2"]


async def test_a_401_of_the_record_list_renews_the_token_once():
    calls = []

    def answer(request):
        calls.append(request.headers["Authorization"])
        if len(calls) == 1:
            return web.Response(status=401)
        return web.json_response([record("serial-A", "us-west-2")])

    seen, routes = server(answer)
    tokens = provider()
    tokens.get_access_token.side_effect = [token(), token(signature="renewed")]
    async with (
        serve(routes) as url,
        aiohttp.ClientSession() as http,
    ):
        client = BaconClient(http, tokens, url=url + "/v1", v2_url=url + "/v2")
        assert await client.get_devices() == ("serial-A",)
    assert calls == ["Bearer " + token(), "Bearer " + token(signature="renewed")]
    assert seen == ["v2", "v2"] and client.region == "us"


# --- setup ---------------------------------------------------------------------


class Response:
    def __init__(self, body):
        self.status, self._body = 200, body
        self.headers = {}
        self.content = SimpleNamespace(iter_chunked=self._chunks)

    async def _chunks(self, _size):
        yield self._body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return None


async def test_setup_finds_us_devices_without_another_input():
    urls = []

    def get(url, **kwargs):
        urls.append(url)
        return Response(json.dumps([record("serial-U", "us-east-1")]).encode())

    tokens = AuthTokens(
        access_token=token(), refresh_token="r", expires_at=10**12, scope=("bacon",)
    )
    devices, account = await flow.discover(SimpleNamespace(get=get), tokens)
    assert devices == ("serial-U",) and account
    assert urls == [CLAIM_V2_URL]


# --- the session ---------------------------------------------------------------


async def test_a_new_region_reconnects_once_to_its_broker_without_a_failure():
    account = environment()
    first, second = Mqtt(), Mqtt()
    second.queue.put_nowait(None)
    account._factory = Mock(side_effect=[first, second])
    calls = []

    async def listed(_selected):
        calls.append(account.client.region)
        if len(calls) >= 2:
            account.client.region = "us"
        return ("serial-A", "serial-B")

    account.client.get_devices.side_effect = listed
    errors = []
    account.on_error = errors.append
    with (
        patch(MODULE + ".MAINTENANCE_INTERVAL", 0.001),
        patch(MODULE + ".RESYNC_INTERVAL", 0.001),
        patch(MODULE + ".asyncio.sleep", side_effect=asyncio.CancelledError),
        pytest.raises(asyncio.CancelledError),
    ):
        await account.run()
    hosts = [c.args[0] for c in account._factory.call_args_list]
    assert hosts == [
        "broker.euc1.bacon.bosch-tt-cw.com",
        "broker.use1.bacon.bosch-tt-cw.com",
    ]
    assert account.region_changes == 1 and account.renewals == 1
    # No failure was reported for the change; the second session ended by its
    # closed stream only.
    assert [e.category for e in errors] == ["connection"]
    # No command was sent on either connection.
    for mqtt in (first, second):
        assert all(
            c.args[0].endswith("shadows/state/get")
            for c in mqtt.publish.await_args_list
        )
    report = account.diagnostics()
    assert report["region"] == "us" and report["region_changes"] == 1
    assert report["device_list"] is None  # the list was replaced in this test


def test_diagnostics_name_region_and_list_only():
    account = environment()
    account.client.region, account.client.device_list_source = "us", "v2"
    report = account.diagnostics()
    assert (report["region"], report["device_list"], report["region_changes"]) == (
        "us",
        "v2",
        0,
    )
    assert "serial" not in json.dumps(report)


# --- the region holds over a single failed answer -----------------------------

FAILED_ANSWERS = [
    lambda: web.Response(status=404),
    lambda: web.Response(status=405),
    lambda: web.Response(body=b"not json"),
    lambda: web.json_response({"devices": []}),
]


@pytest.mark.parametrize("failed", FAILED_ANSWERS)
async def test_a_confirmed_record_list_keeps_the_region_over_one_failed_answer(
    failed,
):
    """Once the record list answered in this session, a 404, 405 or an
    unreadable answer is a failed request like a server error: the region
    and the list stay, and the next answer is asked from the record list."""
    answers = iter(
        [
            lambda: web.json_response([record("serial-A", "us-east-1")]),
            failed,
            lambda: web.json_response([record("serial-A", "us-east-1")]),
        ]
    )
    seen, routes = server(lambda _: next(answers)(), v1=lambda _: web.json_response([]))
    async for client in listing(routes):
        assert await client.get_devices() == ("serial-A",)
        assert client.region == "us"
        with pytest.raises(BaconError, match="service_unavailable"):
            await client.get_devices()
        assert client.region == "us" and client.device_list_source == "v2"
        assert not client.v2_unsupported
        assert await client.get_devices() == ("serial-A",)
        assert client.region == "us"
    assert seen == ["v2", "v2", "v2"]


@pytest.mark.parametrize("failed", FAILED_ANSWERS)
async def test_a_confirmed_record_list_gone_for_an_hour_falls_back(failed):
    """A record list that keeps failing so for an hour after its last answer
    is no longer offered: the earlier list stands in again, and the record
    list is asked again an hour later."""
    now = [1000.0]
    answers = iter(
        [
            lambda: web.json_response([record("serial-A", "us-east-1")]),
            failed,
            failed,
            failed,
            lambda: web.json_response([record("serial-A", "us-east-1")]),
        ]
    )
    seen, routes = server(lambda _: next(answers)())
    async for client in listing(routes, clock=lambda: now[0]):
        assert await client.get_devices() == ("serial-A",)
        assert client.region == "us"
        # The first failed answer and the ones within the hour after it hold.
        now[0] += 300
        with pytest.raises(BaconError, match="service_unavailable"):
            await client.get_devices()
        now[0] += 3599
        with pytest.raises(BaconError, match="service_unavailable"):
            await client.get_devices()
        assert client.region == "us" and client.device_list_source == "v2"
        # An hour after the first failed answer: the earlier list.
        now[0] += 1
        assert await client.get_devices() == ("serial-A",)
        assert client.region == "eu" and client.device_list_source == "v1_fallback"
        assert client.v2_unsupported and not client.v2_confirmed
        now[0] += 3599
        assert await client.get_devices() == ("serial-A",)
        # An hour later the record list is asked again; it answers.
        now[0] += 1
        assert await client.get_devices() == ("serial-A",)
        assert client.region == "us" and client.device_list_source == "v2"
        assert client.v2_confirmed and not client.v2_unsupported
    assert seen == ["v2", "v2", "v2", "v2", "v1", "v1", "v2"]


async def test_an_answer_of_the_record_list_starts_the_hour_anew():
    """A valid answer between two failed ones: the hour counts from the
    later failed answer, a single one never falls back."""
    now = [1000.0]

    def ok() -> web.Response:
        return web.json_response([record("serial-A", "us-east-1")])

    def failed() -> web.Response:
        return web.Response(status=404)

    answers = iter([ok, failed, ok, failed, failed])
    seen, routes = server(lambda _: next(answers)())
    async for client in listing(routes, clock=lambda: now[0]):
        assert await client.get_devices() == ("serial-A",)
        with pytest.raises(BaconError, match="service_unavailable"):
            await client.get_devices()
        now[0] += 3000
        assert await client.get_devices() == ("serial-A",)
        now[0] += 1000
        with pytest.raises(BaconError, match="service_unavailable"):
            await client.get_devices()
        now[0] += 3599
        with pytest.raises(BaconError, match="service_unavailable"):
            await client.get_devices()
        assert client.region == "us" and client.v2_confirmed
    assert seen == ["v2"] * 5


async def test_the_record_list_is_asked_again_an_hour_after_a_fallback():
    """Never answered in this session: the earlier list stands in, and the
    record list is asked again an hour later; its region then applies."""
    now = [1000.0]
    answers = iter(
        [
            lambda: web.Response(status=404),
            lambda: web.json_response([record("serial-A", "us-east-1")]),
        ]
    )
    seen, routes = server(lambda _: next(answers)())
    async for client in listing(routes, clock=lambda: now[0]):
        assert await client.get_devices() == ("serial-A",)
        assert client.region == "eu" and client.v2_unsupported
        now[0] += 3599
        assert await client.get_devices() == ("serial-A",)
        assert client.device_list_source == "v1_fallback"
        now[0] += 1
        assert await client.get_devices() == ("serial-A",)
        assert client.region == "us" and client.device_list_source == "v2"
        assert not client.v2_unsupported
    assert seen == ["v2", "v1", "v1", "v2"]


# --- a record list without the selected devices --------------------------------


@pytest.mark.parametrize(
    "records", [[], [record("serial-X", "us-east-1")]], ids=["empty", "other"]
)
async def test_a_record_list_without_the_selected_devices_is_checked_once(records):
    """The earlier list is asked once per session; when it lists a selected
    device, it is used for the rest of the session."""
    seen, routes = server(lambda _: web.json_response(records))
    async for client in listing(routes):
        assert await client.get_devices(("serial-A",)) == ("serial-A",)
        assert client.region == "eu" and client.device_list_source == "v1_fallback"
        assert await client.get_devices(("serial-A",)) == ("serial-A",)
    assert seen == ["v2", "v1", "v1"]


async def test_the_earlier_list_without_the_selected_devices_leaves_the_records():
    seen, routes = server(
        lambda _: web.json_response([record("serial-X", "us-east-1")]),
        v1=lambda _: web.json_response(["serial-Y"]),
    )
    async for client in listing(routes):
        assert await client.get_devices(("serial-A",)) == ("serial-X",)
        assert client.region == "us" and client.device_list_source == "v2"
        # Checked once per session only.
        assert await client.get_devices(("serial-A",)) == ("serial-X",)
    assert seen == ["v2", "v1", "v2"]


@pytest.mark.parametrize("status", [404, 500])
async def test_a_failed_check_of_the_earlier_list_leaves_the_records(status):
    seen, routes = server(
        lambda _: web.json_response([]), v1=lambda _: web.Response(status=status)
    )
    async for client in listing(routes):
        assert await client.get_devices(("serial-A",)) == ()
        assert client.device_list_source == "v2"
        assert await client.get_devices(("serial-A",)) == ()
    assert seen == ["v2", "v1", "v2"]


@pytest.mark.parametrize(
    "failed",
    [
        lambda _: web.Response(status=503),
        lambda _: web.Response(status=429, headers={"Retry-After": "60"}),
    ],
    ids=["server_error", "rate_limited"],
)
async def test_a_failed_check_of_the_earlier_list_is_asked_again_an_hour_later(
    failed,
):
    """A check that got no answer is no answer: the earlier list is asked
    again at a listing an hour later, not before."""
    now = [1000.0]

    def listed(_request):
        return web.json_response(["serial-A"])

    answers = iter([failed])
    seen, routes = server(
        lambda _: web.json_response([]),
        v1=lambda request: next(answers, listed)(request),
    )
    async for client in listing(routes, clock=lambda: now[0]):
        assert await client.get_devices(("serial-A",)) == ()
        now[0] += 3599
        assert await client.get_devices(("serial-A",)) == ()
        assert client.device_list_source == "v2"
        now[0] += 1
        assert await client.get_devices(("serial-A",)) == ("serial-A",)
        assert client.region == "eu" and client.device_list_source == "v1_fallback"
        assert await client.get_devices(("serial-A",)) == ("serial-A",)
    assert seen == ["v2", "v1", "v2", "v2", "v1", "v1"]


@pytest.mark.parametrize(
    "answer",
    [
        lambda _: web.json_response(["serial-Y"]),
        lambda _: web.Response(body=b"not json"),
    ],
    ids=["other_devices", "unreadable"],
)
async def test_an_answer_of_the_earlier_list_ends_the_check(answer):
    """An answer, also one that names no selected device or cannot be read,
    is the check of the session."""
    now = [1000.0]
    seen, routes = server(lambda _: web.json_response([]), v1=answer)
    async for client in listing(routes, clock=lambda: now[0]):
        assert await client.get_devices(("serial-A",)) == ()
        now[0] += 7200
        assert await client.get_devices(("serial-A",)) == ()
        assert client.device_list_source == "v2"
    assert seen == ["v2", "v1", "v2"]


async def test_a_record_list_with_a_selected_device_needs_no_check():
    seen, routes = server(
        lambda _: web.json_response([record("serial-A", "us-east-1")])
    )
    async for client in listing(routes):
        assert await client.get_devices(("serial-A", "serial-B")) == ("serial-A",)
        assert await client.get_devices() == ("serial-A",)
    assert seen == ["v2", "v2"]


async def test_the_session_asks_for_the_list_with_its_selection():
    account = environment()
    account.client.get_devices.return_value = ("serial-A", "serial-B")
    account.client.access_token = AsyncMock(side_effect=BaconError("authentication"))
    with pytest.raises(BaconError, match="authentication"):
        await account.run_connection()
    account.client.get_devices.assert_awaited_once_with(account.selected)


async def test_a_rejected_sign_in_while_checking_the_earlier_list_is_raised():
    seen, routes = server(
        lambda _: web.json_response([]), v1=lambda _: web.Response(status=403)
    )
    async for client in listing(routes):
        with pytest.raises(BaconError, match="authentication"):
            await client.get_devices(("serial-A",))
    assert seen == ["v2", "v1"]


async def test_the_periodic_list_is_asked_with_the_selection():
    account = environment()
    account.client.get_devices.return_value = ("serial-A", "serial-B")
    assert await account._resync_membership()
    account.client.get_devices.assert_awaited_once_with(account.selected)
