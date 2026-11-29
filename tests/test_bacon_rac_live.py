"""P21.4: live values of the additional-cloud air conditioners."""

import asyncio
from unittest.mock import Mock, patch

import aiohttp
import pytest
from aiohttp import web
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.bacon import rac_energy, rac_live
from custom_components.bosch_buderus_heating.bacon.client import BaconClient
from custom_components.bosch_buderus_heating.bacon.models import BaconError
from custom_components.bosch_buderus_heating.bacon.rac_entities import (
    BaconRacEnergy,
    BaconRacLive,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.test_bacon_contracts import provider
from tests.test_bacon_ha import entry
from tests.test_bacon_rac import configured
from tests.test_pointt_transport_and_client import serve

NOW = 1_700_000_000.0
ROOT = "custom_components.bosch_buderus_heating"


async def until(predicate, *, timeout=10.0):  # noqa: ASYNC109
    """Wait for what the real HTTP round trips lead to, however slow the
    test machine is (no fixed sleep)."""
    async with asyncio.timeout(timeout):
        while not predicate():  # noqa: ASYNC110
            await asyncio.sleep(0.005)


def records(*items, errors=None):
    body = {"data": {"extended": {"items": list(items)}}}
    if errors is not None:
        body = {"data": None, "errors": errors}
    return body


def record(stamp, **values):
    return {
        "timestamp": stamp,
        "currentRealTimePower": 850,
        "outdoorTemp": 4.5,
        "compFreq": 42,
        **values,
    }


@pytest.fixture(autouse=True)
def fixed_time(monkeypatch):
    monkeypatch.setattr(rac_live, "time", lambda: NOW)


# ------------------------------------------------------------ the answer


def test_the_newest_record_counts():
    values = rac_live.newest(
        records(
            record(NOW - 600, currentRealTimePower=100),
            record(NOW - 60),
            record(NOW - 3000, currentRealTimePower=300),
        )
    )
    assert values == {
        "measured_at": NOW - 60,
        "power": 850.0,
        "outdoor_temperature": 4.5,
        "compressor_frequency": 42.0,
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("currentRealTimePower", -5),
        ("currentRealTimePower", 50_000),
        ("outdoorTemp", 99),
        ("outdoorTemp", True),
        ("compFreq", "42"),
        ("compFreq", None),
    ],
)
def test_a_wrong_value_is_left_out_not_zero(field, value):
    values = rac_live.newest(records(record(NOW - 60, **{field: value})))
    key = next(k for k, (name, _l, _h) in rac_live.VALUES.items() if name == field)
    assert key not in values and len(values) == 3


def test_no_record_and_malformed_answers():
    assert rac_live.newest(records()) == {}
    assert rac_live.newest(records({"timestamp": "x"}, {"timestamp": 0}, 3)) == {}
    with pytest.raises(BaconError, match=r"^history_unsupported$"):
        rac_live.newest(records(errors=[{"errorType": "Validation"}]))
    for body in ({"data": {}}, [], {"data": {"extended": {"items": {}}}}):
        with pytest.raises(BaconError, match=r"^invalid_history$"):
            rac_live.newest(body)


@pytest.mark.parametrize(
    ("errors", "category"),
    [
        ([{"errorType": "Validation"}], "history_unsupported"),
        (
            [{"message": "Validation error of type FieldUndefined: Field 'x'"}],
            "history_unsupported",
        ),
        (
            [{"extensions": {"classification": "ValidationError"}}],
            "history_unsupported",
        ),
        ([{"errorType": "ExecutionTimeout"}], "history_error"),
        ([{"errorType": "DynamoDB:ProvisionedThroughputExceeded"}], "history_error"),
        ([{"message": "x" * 300 + "validation"}], "history_error"),
        (
            [{"message": "Validation error of type FieldUndefined: " + "x" * 300}],
            "history_unsupported",
        ),
        ([None, 3], "history_error"),
    ],
)
def test_only_a_schema_error_means_no_live_values(errors, category):
    """X80: only a schema error stops the live values; others are retried."""
    with pytest.raises(BaconError, match=f"^{category}$"):
        rac_live.newest(records(errors=errors))


def test_an_old_record_is_not_current():
    values = rac_live.newest(records(record(NOW - rac_live.WINDOW + 1)))
    assert rac_live.current(values, "power", NOW) == 850.0
    assert rac_live.current(values, "power", NOW + 2) is None
    assert rac_live.current({}, "power", NOW) is None


@pytest.mark.usefixtures("socket_enabled")
async def test_the_query_names_the_device_and_the_window():
    seen = []

    async def graphql(request):
        seen.append(await request.json())
        return web.json_response(records(record(NOW - 60)))

    async with (
        serve([("POST", "/graphql", graphql)]) as url,
        aiohttp.ClientSession() as http,
    ):
        client = BaconClient(http, provider(), url=url + "/devices")
        values = await rac_live.fetch_live(client, "serial-A")
    assert values["power"] == 850.0
    (body,) = seen
    assert body["operationName"] == "racExtended"
    assert body["variables"] == {
        "serialNumber": "serial-A",
        "since": int(NOW) - rac_live.WINDOW,
        "limit": rac_live.LIMIT,
    }
    assert "listRacExtendedRecords" in body["query"]


# ------------------------------------------------------------ real cycles


@pytest.mark.usefixtures("socket_enabled")
@pytest.mark.parametrize("status", [404, 405])
async def test_a_service_without_live_values_stops_once(monkeypatch, status):
    calls = []

    async def graphql(request):
        calls.append(1)
        return web.Response(status=status)

    monkeypatch.setattr(rac_live, "INTERVAL", 0.05)
    async with (
        serve([("POST", "/graphql", graphql)]) as url,
        aiohttp.ClientSession() as http,
    ):
        account = configured()[0]
        account.client = BaconClient(http, provider(), url=url + "/devices")
        feed = rac_live.feed(account, "serial-A")
        logged = []
        release = feed.subscribe(Mock(), asyncio.create_task, logged.append)
        await until(lambda: bool(logged))
        # Several intervals later it is still the one request.
        await asyncio.sleep(0.3)
        release()
    assert calls == [1] and logged == ["history_unsupported"]
    assert BaconRacLive(account, "serial-A", "power").native_value is None


@pytest.mark.usefixtures("socket_enabled")
async def test_a_temporary_error_answer_is_retried(monkeypatch):
    """X80: a failed resolver answers with an error and no data; the live
    values are asked again after the usual wait, never stopped."""
    calls = []

    async def graphql(request):
        calls.append(1)
        if len(calls) == 1:
            return web.json_response(
                records(errors=[{"errorType": "ExecutionTimeout"}])
            )
        return web.json_response(records(record(NOW - 60)))

    monkeypatch.setattr(rac_live, "INTERVAL", 10.0)
    monkeypatch.setattr(rac_energy, "RETRY_AFTER_FAILURE", 0.05)
    async with (
        serve([("POST", "/graphql", graphql)]) as url,
        aiohttp.ClientSession() as http,
    ):
        account = configured()[0]
        account.client = BaconClient(http, provider(), url=url + "/devices")
        account.client.subject = "account-A"
        feed = rac_live.feed(account, "serial-A")
        logged = []
        release = feed.subscribe(Mock(), asyncio.create_task, logged.append)
        await until(lambda: feed.values.get("power") == 850.0)
        release()
    assert len(calls) == 2 and logged == [] and feed.stopped is None
    assert BaconRacLive(account, "serial-A", "power").native_value == 850.0


@pytest.mark.usefixtures("socket_enabled")
async def test_live_values_follow_the_newest_record_and_age(monkeypatch):
    calls = []
    # The second answer waits until the test has checked the first one.
    second = asyncio.Event()

    async def graphql(request):
        calls.append(1)
        if len(calls) == 1:
            return web.json_response(records(record(NOW - 60)))
        await second.wait()
        return web.json_response(records())

    monkeypatch.setattr(rac_live, "INTERVAL", 0.1)
    async with (
        serve([("POST", "/graphql", graphql)]) as url,
        aiohttp.ClientSession() as http,
    ):
        account = configured()[0]
        account.client = BaconClient(http, provider(), url=url + "/devices")
        account.client.subject = "account-A"
        power = BaconRacLive(account, "serial-A", "power")
        outdoor = BaconRacLive(account, "serial-A", "outdoor_temperature")
        assert not power.entity_registry_enabled_default
        assert (power.device_class, power.native_unit_of_measurement) == ("power", "W")
        assert outdoor.native_unit_of_measurement == "°C"
        assert not power.available
        tasks = []

        def start(coroutine):
            tasks.append(asyncio.create_task(coroutine))
            return tasks[-1]

        releases = [
            entity.records.subscribe(Mock(), start, Mock())
            for entity in (power, outdoor)
        ]
        await until(lambda: power.available)
        # One feed for both values.
        assert len(tasks) == 1 and power.records is outdoor.records
        assert power.available and power.native_value == 850.0
        assert outdoor.native_value == 4.5
        assert power.extra_state_attributes == {
            "measured_at": "2023-11-14T22:12:20+00:00"
        }
        # Two hours later the same record is no longer current.
        monkeypatch.setattr(rac_live, "time", lambda: NOW + rac_live.WINDOW)
        assert not power.available and power.extra_state_attributes is None
        monkeypatch.setattr(rac_live, "time", lambda: NOW)
        # The next answer has no record in the window: nothing current.
        second.set()
        await until(lambda: power.native_value is None)
        assert len(calls) >= 2
        for release in releases:
            release()
        await asyncio.gather(*tasks, return_exceptions=True)


# ------------------------------------------------------------ totals


def test_totals_count_as_total_and_follow_a_lower_value():
    account = configured()[0]
    entity = BaconRacEnergy(account, "serial-A", "heating")
    feed = entity.totals
    feed.fetched_at = rac_energy.monotonic()
    feed.values = {"heating": 100.0}
    assert entity.state_class == "total" and entity.native_value == 100.0
    feed.values = {"heating": 40.0}
    assert entity.native_value == 40.0


# ------------------------------------------------------------ Home Assistant


@pytest.mark.usefixtures("enable_custom_integrations", "legacy_platform_runtime")
async def test_live_values_in_home_assistant(hass, monkeypatch):
    calls = []

    async def fetch(client, serial):
        calls.append(serial)
        return rac_live.newest(records(record(NOW - 60)))

    monkeypatch.setattr(rac_live, "fetch_live", fetch)
    config = entry(hass)
    account, climate, _ = configured()
    registry = er.async_get(hass)
    identity = climate.unique_id.rsplit(":", 1)[0]
    registry.async_get_or_create("sensor", DOMAIN, identity + ":rac_live_power")

    async def wait():
        await asyncio.Event().wait()

    with (
        patch(ROOT + ".BaconAccount", return_value=account),
        patch.object(account, "run", side_effect=wait),
    ):
        assert await hass.config_entries.async_setup(config.entry_id)
        await hass.async_block_till_done()
        power = registry.async_get_entity_id(
            "sensor", DOMAIN, identity + ":rac_live_power"
        )
        state = hass.states.get(power)
        assert state.state == "850.0"
        assert state.attributes["unit_of_measurement"] == "W"
        assert state.attributes["state_class"] == "measurement"
        assert state.attributes["measured_at"] == "2023-11-14T22:12:20+00:00"
        for key in ("outdoor_temperature", "compressor_frequency"):
            entity = registry.async_get(
                registry.async_get_entity_id(
                    "sensor", DOMAIN, identity + ":rac_live_" + key
                )
            )
            assert entity.disabled_by == er.RegistryEntryDisabler.INTEGRATION
        assert calls == ["serial-A"]
        assert await hass.config_entries.async_unload(config.entry_id)
        await hass.async_block_till_done()
        assert rac_live.feed(account, "serial-A")._task is None
