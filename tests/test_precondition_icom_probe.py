"""An iCom gateway whose cloud data the cloud refuses with 428 (#146, X111).

(1) The repair notice follows what the gateway list reports about the
personal password of the pairing (a flag only, never a value). (2) When the
cloud refuses every root of the discovery with 428, single readings of the
iCom gateway are read once in one bulk request; those that answer are used.
The cycles are real: a coordinator refreshes against a client whose bulk
answers go through the real parser, with a clock the tests move.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating.access_precondition import (
    ICOM_LEAF_PROBE_PATHS,
    access_diagnostics,
    refusal_translation_key,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    RateLimited,
    RequestTimeout,
)
from custom_components.bosch_buderus_heating.pointt.metrics import RequestMetrics
from custom_components.bosch_buderus_heating.pointt.parsers import (
    parse_batch_response,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_precondition_428 import clock

LEAVES = frozenset(ICOM_LEAF_PROBE_PATHS)
GENERAL = "gateway_precondition"
PERSONAL = "gateway_precondition_personal_password"


def _cloud(
    *,
    answering: frozenset[str] = frozenset(),
    status: int = 428,
    empty: frozenset[str] = frozenset(),
) -> AsyncMock:
    """A cloud that refuses every path with ``status`` except
    ``answering``, which answer with a temperature, through the real parser."""
    client = AsyncMock()
    client.metrics = RequestMetrics()

    def answer(gateway: str, paths: tuple[str, ...]):
        items = []
        for path in paths:
            if path in answering:
                items.append(
                    {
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
                )
            elif path in empty:
                items.append(
                    {
                        "resourcePath": path,
                        "serverStatus": 200,
                        "gatewayResponse": {"status": 200, "payload": {"id": path}},
                    }
                )
            else:
                items.append({"resourcePath": path, "serverStatus": status})
        return parse_batch_response(
            [{"gatewayId": gateway, "resourcePaths": items}],
            gateway_id=gateway,
            requested_paths=paths,
        )

    client.get_resources_bulk.side_effect = answer
    return client


def _coordinator(
    hass: HomeAssistant,
    client: AsyncMock,
    *,
    device_type: str = "icom",
    user_password_set: bool | None = None,
) -> BoschBuderusDataUpdateCoordinator:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    return BoschBuderusDataUpdateCoordinator(
        hass,
        client,
        Gateway(
            "gateway-one",
            device_type=device_type,
            user_password_set=user_password_set,
        ),
        entry,
    )


def _issue(hass: HomeAssistant, coordinator: BoschBuderusDataUpdateCoordinator):
    return ir.async_get(hass).async_get_issue(
        DOMAIN, coordinator._precondition_issue_id()
    )


def _probes(client: AsyncMock) -> int:
    return sum(
        1
        for call in client.get_resources_bulk.await_args_list
        if tuple(call[0][1]) == ICOM_LEAF_PROBE_PATHS
    )


# ---- (1) the notice follows the password flag ---------------------------


@pytest.mark.parametrize(
    ("status", "icom", "flag", "key"),
    [
        (428, True, False, PERSONAL),
        (428, True, None, PERSONAL),
        (428, True, True, GENERAL),
        (428, False, False, GENERAL),
        (428, False, None, GENERAL),
        (423, True, False, "gateway_password_changed"),
    ],
)
def test_the_notice_of_a_refusal(status, icom, flag, key) -> None:
    assert refusal_translation_key(status, icom=icom, user_password_set=flag) == key


@pytest.mark.parametrize(
    ("device_type", "flag", "key"),
    [
        ("icom", False, PERSONAL),
        ("icom", None, PERSONAL),
        ("icom", True, GENERAL),
        ("MX300", False, GENERAL),
    ],
)
async def test_a_refused_discovery_raises_the_notice_of_its_flag(
    hass: HomeAssistant, device_type, flag, key
) -> None:
    client = _cloud()
    coordinator = _coordinator(
        hass, client, device_type=device_type, user_password_set=flag
    )
    with clock():
        await coordinator.async_refresh()
    assert not coordinator.last_update_success
    issue = _issue(hass, coordinator)
    assert issue is not None
    assert issue.translation_key == key
    assert issue.translation_placeholders == {"app": "HomeCom Easy / MyBuderus"}


def test_both_notices_have_texts_with_the_same_placeholder() -> None:
    import json
    from pathlib import Path

    root = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        issues = json.loads((root / name).read_text("utf-8"))["issues"]
        text = issues[PERSONAL]["description"]
        assert "{app}" in text
        assert "428" in text
        assert set(issues[PERSONAL]) == {"title", "description"}


# ---- (2) single readings while every root is refused --------------------


async def test_answering_single_readings_are_used(hass: HomeAssistant) -> None:
    answering = frozenset(
        {
            "/system/sensors/temperatures/outdoor_t1",
            "/heatSources/actualSupplyTemperature",
        }
    )
    client = _cloud(answering=answering)
    coordinator = _coordinator(hass, client, user_password_set=False)
    with clock():
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert answering <= set(coordinator.resources)
        assert coordinator.data["/heatSources/actualSupplyTemperature"].available
        # Data arrived: no notice and no pause.
        assert _issue(hass, coordinator) is None
        assert not coordinator.gateway_access.precondition.active
        assert _probes(client) == 1
        # Only reads: never a write, a password, terms or a pairing call.
        called = {name for name, _args, _kwargs in client.mock_calls}
        assert called <= {"get_resources_bulk", "get_resource"}
        report = access_diagnostics(hass, coordinator._config_entry.entry_id, 0.0)
        probe = report[0]["leaf_probe"]
        assert probe["readings_used"] is True
        assert probe["attempts"] == 1
        assert probe["status_counts"] == {"200": 2, "428": len(LEAVES) - 2}
        assert sorted(probe["answered_paths"]) == sorted(answering)
        assert "21.5" not in str(report)

        # The next regular cycle reads them like any discovered reading.
        before = client.get_resources_bulk.await_count
        coordinator._next_update.clear()
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert client.get_resources_bulk.await_count > before
        assert _probes(client) == 1
    await coordinator.async_shutdown()


async def test_the_probe_runs_once_per_pause(hass: HomeAssistant) -> None:
    client = _cloud()
    coordinator = _coordinator(hass, client)
    with clock() as now:
        await coordinator.async_refresh()
        assert _probes(client) == 1
        assert _issue(hass, coordinator).translation_key == PERSONAL
        # Within the pause nothing is asked, however often HA wakes.
        for _ in range(4):
            now.now += 60
            await coordinator.async_refresh()
        assert _probes(client) == 1
        # After the pause the discovery and its probe run once more.
        now.now = coordinator.gateway_access.precondition.until + 1
        await coordinator.async_refresh()
        assert _probes(client) == 2
        # In the first hour (pauses of 5, 15 and 30 minutes) at most four
        # refused discoveries, each with one probe.
        assert client.get_resources_bulk.await_count <= 15
        report = access_diagnostics(hass, coordinator._config_entry.entry_id, 0.0)
        assert report[0]["leaf_probe"]["readings_used"] is False
        assert report[0]["leaf_probe"]["status_counts"] == {"428": len(LEAVES)}


@pytest.mark.parametrize(("device_type", "status"), [("MX300", 428), ("icom", 423)])
async def test_no_probe_for_other_gateways_or_a_changed_password(
    hass: HomeAssistant, device_type, status
) -> None:
    client = _cloud(status=status, answering=LEAVES)
    coordinator = _coordinator(hass, client, device_type=device_type)
    with clock():
        await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert _probes(client) == 0
    assert _issue(hass, coordinator) is not None


@pytest.mark.parametrize(
    ("error", "failure"),
    [(RequestTimeout(), "timeout"), (RateLimited(retry_after=60), "rate_limited")],
)
async def test_a_probe_without_an_answer_keeps_the_refusal(
    hass: HomeAssistant, error, failure
) -> None:
    client = _cloud()
    answer = client.get_resources_bulk.side_effect

    def failing(gateway, paths):
        if tuple(paths) == ICOM_LEAF_PROBE_PATHS:
            raise error
        return answer(gateway, paths)

    client.get_resources_bulk.side_effect = failing
    coordinator = _coordinator(hass, client)
    with clock():
        await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert _issue(hass, coordinator) is not None
    assert coordinator.gateway_access.precondition.active
    report = access_diagnostics(hass, coordinator._config_entry.entry_id, 0.0)
    assert failure in str(report[0]["leaf_probe"]["failure"])


async def test_a_single_reading_without_data_is_not_used(hass: HomeAssistant) -> None:
    """An answer without a value is no reading: the refusal stays."""
    client = _cloud(empty=frozenset({"/heatSources/systemPressure"}))
    coordinator = _coordinator(hass, client)
    with clock():
        await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert _issue(hass, coordinator) is not None
    report = access_diagnostics(hass, coordinator._config_entry.entry_id, 0.0)
    assert report[0]["leaf_probe"]["readings_used"] is False
    assert report[0]["leaf_probe"]["answered_paths"] == []
