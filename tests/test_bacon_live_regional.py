"""P21.8: the active-client report tries the region's address once."""

import aiohttp
import pytest
from aiohttp import web

from custom_components.bosch_buderus_heating.bacon.client import BaconClient
from custom_components.bosch_buderus_heating.bacon.models import (
    LIVE_URL,
    BaconError,
    regional_live_url,
)
from tests.test_bacon_contracts import provider
from tests.test_bacon_session import environment
from tests.test_pointt_transport_and_client import serve

pytestmark = pytest.mark.usefixtures("socket_enabled")


def answering(regionless, regional, calls):
    def handler(name, status):
        async def answer(request):
            calls.append(name)
            return web.Response(status=status)

        return answer

    return [
        ("POST", "/live", handler("regionless", regionless)),
        ("POST", "/eu/live", handler("eu", regional)),
        ("POST", "/us/live", handler("us", regional)),
    ]


def client_for(http, url, region="eu"):
    client = BaconClient(
        http,
        provider(),
        url=url + "/devices",
        regional_live=lambda name: url + "/" + name + "/live",
    )
    client.region = region
    return client


def test_the_regional_address_follows_the_region():
    assert regional_live_url("eu") == (
        "https://claiming.euc1.bacon.bosch-tt-cw.com/v1/users/self/live"
    )
    assert regional_live_url("us") == (
        "https://claiming.use1.bacon.bosch-tt-cw.com/v1/users/self/live"
    )
    assert regional_live_url("unknown") == regional_live_url("eu")
    client = BaconClient(None, provider())
    assert client.live_url == LIVE_URL and client.live_host == "regionless"
    client.region = "us"
    assert client._regional_url() == regional_live_url("us")
    # A list of another address (tests, local services) has no regional report.
    assert BaconClient(None, provider(), url="http://x/devices")._regional_url() is None


@pytest.mark.parametrize("status", [404, 405])
@pytest.mark.parametrize("region", ["eu", "us"])
async def test_an_unsupported_report_is_tried_once_on_the_regional_address(
    status, region
):
    calls = []
    async with (
        serve(answering(status, 204, calls)) as url,
        aiohttp.ClientSession() as http,
    ):
        client = client_for(http, url, region)
        await client.report_live()
        assert calls == ["regionless", region]
        assert client.live_host == "regional"
        # The address that took the report is kept.
        await client.report_live()
        assert calls == ["regionless", region, region]


async def test_the_kept_regional_address_is_asked_once_per_report():
    calls = []
    statuses = {"eu": 204}

    async def regionless(request):
        calls.append("regionless")
        return web.Response(status=404)

    async def regional(request):
        calls.append("eu")
        return web.Response(status=statuses["eu"])

    async with (
        serve([("POST", "/live", regionless), ("POST", "/eu/live", regional)]) as url,
        aiohttp.ClientSession() as http,
    ):
        client = client_for(http, url)
        await client.report_live()
        statuses["eu"] = 404
        with pytest.raises(BaconError, match=r"^live_unsupported$"):
            await client.report_live()
    assert calls == ["regionless", "eu", "eu"]


@pytest.mark.parametrize("status", [404, 405])
async def test_both_addresses_unsupported_stop_the_report(status):
    calls = []
    async with (
        serve(answering(404, status, calls)) as url,
        aiohttp.ClientSession() as http,
    ):
        client = client_for(http, url)
        with pytest.raises(BaconError, match=r"^live_unsupported$"):
            await client.report_live()
    assert calls == ["regionless", "eu"]
    assert client.live_host == "regionless"


@pytest.mark.parametrize("status", [401, 403, 415, 429, 500])
async def test_other_answers_never_try_the_regional_address(status):
    calls = []
    async with (
        serve(answering(status, 204, calls)) as url,
        aiohttp.ClientSession() as http,
    ):
        client = client_for(http, url)
        with pytest.raises(BaconError):
            await client.report_live()
    # X80: a 401 is asked once more with a renewed token, never regionally.
    assert calls == ["regionless"] * (2 if status == 401 else 1)


@pytest.mark.parametrize("regional,disabled", [(204, False), (404, True)])
async def test_the_session_keeps_reporting_after_the_regional_address_took_it(
    regional, disabled
):
    calls = []
    account = environment()
    async with (
        serve(answering(405, regional, calls)) as url,
        aiohttp.ClientSession() as http,
    ):
        client = account.client
        del client.report_live  # the real report instead of the test double
        client.session = http
        client.live_url = url + "/live"
        client._regional_live = lambda name: url + "/" + name + "/live"
        await account._report_live()
        await account._report_live()
    assert account._live.disabled is disabled
    assert account._live.sent == (0 if disabled else 2)
    assert calls == (["regionless", "eu"] if disabled else ["regionless", "eu", "eu"])
    report = account.diagnostics()["live_report"]
    assert report["host"] == ("regionless" if disabled else "regional")
    assert url not in str(account.diagnostics())
