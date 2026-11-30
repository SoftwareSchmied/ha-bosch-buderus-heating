"""X122: a rate limit (429) of a single reading in an otherwise answered bulk
request of an iCom gateway on single readings (428 on every root).

Both the one-time probe of the single readings and the hourly check of the
roots pause the cloud requests like a rate limit of the whole request: the
pause is counted, no other request is sent before it ends, and nothing of the
answer is used (no reading, no discovery). The cycles are real: a coordinator
refreshes against a client whose bulk answers go through the real parser.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.access_precondition import (
    ICOM_LEAF_PROBE_PATHS,
    ROOT_CHECK_PATHS,
)
from custom_components.bosch_buderus_heating.pointt.metrics import RequestMetrics
from custom_components.bosch_buderus_heating.pointt.parsers import (
    parse_batch_response,
)
from tests.test_precondition_428 import clock
from tests.test_precondition_icom_probe import (
    ANSWERING,
    FULL_ONLY,
    HOUR,
    _coordinator,
    _probe_report,
    _probes,
    _recovering_cloud,
    _root_checks,
    _run,
)

LIMITED_LEAF = "/heatSources/systemPressure"
LIMITED_ROOT = "/gateway"


def _parsed(gateway: str, items: list[dict[str, object]], paths: tuple[str, ...]):
    return parse_batch_response(
        [{"gatewayId": gateway, "resourcePaths": items}],
        gateway_id=gateway,
        requested_paths=paths,
    )


def _probe_cloud(*, limited: bool) -> AsyncMock:
    """Refuses every root with 428; two single readings answer with data and,
    when ``limited``, one more single reading answers 429."""
    client = AsyncMock()
    client.metrics = RequestMetrics()

    def item(path: str) -> dict[str, object]:
        if path in ANSWERING:
            return {
                "resourcePath": path,
                "serverStatus": 200,
                "gatewayResponse": {
                    "status": 200,
                    "payload": {
                        "id": path,
                        "type": "floatValue",
                        "value": 21.5,
                        "unitOfMeasure": "C",
                    },
                },
            }
        if limited and path == LIMITED_LEAF:
            return {"resourcePath": path, "serverStatus": 429}
        return {"resourcePath": path, "serverStatus": 428}

    def answer(gateway: str, paths: tuple[str, ...]):
        return _parsed(gateway, [item(path) for path in paths], paths)

    client.get_resources_bulk.side_effect = answer
    return client


@pytest.mark.parametrize("limited", [True, False])
async def test_a_rate_limited_single_reading_of_the_probe_pauses_the_cloud(
    hass: HomeAssistant, limited: bool
) -> None:
    assert LIMITED_LEAF in ICOM_LEAF_PROBE_PATHS
    client = _probe_cloud(limited=limited)
    coordinator = _coordinator(hass, client)
    with clock() as now:
        await coordinator.async_refresh()
        assert _probes(client) == 1
        report = _probe_report(hass, coordinator)
        if not limited:
            # Counter-check: the answering single readings are used, no pause.
            assert coordinator.last_update_success
            assert set(coordinator.resources) == ANSWERING
            assert coordinator._rate_limit_events == 0
            assert coordinator._cloud_backoff_until <= now.now
            assert report["readings_used"] is True
            assert report["failure"] is None
            await coordinator.async_shutdown()
            return
        # The rate limit pauses the cloud requests and counts once; the
        # readings that answered in the same request are not used.
        assert not coordinator.last_update_success
        assert not coordinator.resources
        assert coordinator._rate_limit_events == 1
        assert coordinator._cloud_backoff_until > now.now
        assert report["failure"] == "rate_limited"
        assert report["readings_used"] is False
        # No further request before the pause ends, however often HA wakes.
        calls = client.get_resources_bulk.await_count
        until = coordinator._cloud_backoff_until
        while now.now + 60 < until:
            now.now += 60
            await coordinator.async_refresh()
        assert client.get_resources_bulk.await_count == calls
        assert coordinator._rate_limit_events == 1
    await coordinator.async_shutdown()


@pytest.mark.parametrize("limited", [True, False])
async def test_a_rate_limited_root_in_the_hourly_check_pauses_the_cloud(
    hass: HomeAssistant, limited: bool
) -> None:
    assert LIMITED_ROOT in ROOT_CHECK_PATHS
    client = _recovering_cloud()
    answer = client.get_resources_bulk.side_effect

    def checking(gateway, paths):
        results = answer(gateway, paths)
        if not limited or tuple(paths) != ROOT_CHECK_PATHS:
            return results
        # /heatSources answers with data; /gateway meets the rate limit.
        refused = _parsed(
            gateway,
            [{"resourcePath": LIMITED_ROOT, "serverStatus": 429}],
            (LIMITED_ROOT,),
        )
        return type(results)(
            [result for result in results if result.path != LIMITED_ROOT]
            + list(refused)
        )

    client.get_resources_bulk.side_effect = checking
    coordinator = _coordinator(hass, client)
    with clock() as now:
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert set(coordinator.resources) == ANSWERING
        # The pairing is fixed: the roots answer from now on.
        client.roots_answer = True
        await _run(coordinator, now, HOUR)
        assert _root_checks(client) == 1
        report = _probe_report(hass, coordinator)
        if not limited:
            # Counter-check: the answering roots start the full discovery.
            assert report["root_check_result"] == "answered"
            assert coordinator.rescan_result == "success"
            assert FULL_ONLY in coordinator.resources
            assert coordinator._rate_limit_events == 0
            await coordinator.async_shutdown()
            return
        # The rate limit pauses the cloud requests and plans no discovery,
        # although another root answered with data.
        assert report["root_check_result"] == "rate_limited"
        assert report["reading_single_readings"] is True
        assert coordinator.rescan_result is None
        assert coordinator._rescan_due is None
        assert FULL_ONLY not in coordinator.resources
        assert coordinator._rate_limit_events == 1
        assert coordinator._cloud_backoff_until > now.now
        # No further request before the pause ends, however often HA wakes.
        calls = client.get_resources_bulk.await_count
        until = coordinator._cloud_backoff_until
        while now.now + 60 < until:
            now.now += 60
            await coordinator.async_refresh()
        assert client.get_resources_bulk.await_count == calls
        # After the pause the single readings go on; the roots are checked
        # again an hour after the limited check, not earlier.
        await _run(coordinator, now, 300)
        assert client.get_resources_bulk.await_count > calls
        assert _root_checks(client) == 1
        assert coordinator.rescan_result is None
        assert coordinator.data["/heatSources/actualSupplyTemperature"].available
    await coordinator.async_shutdown()
