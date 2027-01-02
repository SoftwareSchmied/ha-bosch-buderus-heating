"""An iCom gateway whose cloud data the cloud refuses with 428 (#146, X111).

(1) The repair notice follows what the gateway list reports about the
personal password of the pairing (a flag only, never a value). (2) When the
cloud refuses every root of the discovery with 428, single readings of the
iCom gateway are read once in one bulk request; those that answer are used.
(3) P01-F1: while they are in use, the roots are read again once an hour;
when they answer, the full discovery runs.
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
    ROOT_CHECK_INTERVAL,
    ROOT_CHECK_PATHS,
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
HOUR = ROOT_CHECK_INTERVAL.total_seconds()
ANSWERING = frozenset(
    {
        "/system/sensors/temperatures/outdoor_t1",
        "/heatSources/actualSupplyTemperature",
    }
)
# A reading only the full discovery finds (not one of the single readings).
FULL_ONLY = "/heatSources/supplyTemperatureSetpoint"
GENERAL = "gateway_precondition"
PERSONAL = "gateway_precondition_personal_password"


def _cloud(
    *,
    answering: frozenset[str] = frozenset(),
    status: int = 428,
    empty: frozenset[str] = frozenset(),
    null: frozenset[str] = frozenset(),
) -> AsyncMock:
    """A cloud that refuses every path with ``status`` except
    ``answering``, which answer with a temperature, through the real parser.
    ``empty`` answer without a value, ``null`` with the value null."""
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
            elif path in null:
                items.append(
                    {
                        "resourcePath": path,
                        "serverStatus": 200,
                        "gatewayResponse": {
                            "status": 200,
                            "payload": {
                                "id": path,
                                "type": "floatValue",
                                "value": None,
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


def _root_checks(client: AsyncMock) -> int:
    return sum(
        1
        for call in client.get_resources_bulk.await_args_list
        if tuple(call[0][1]) == ROOT_CHECK_PATHS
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
        pytest.param(428, True, False, PERSONAL, id="428-True-False-personal"),
        pytest.param(428, True, None, PERSONAL, id="428-True-None-personal"),
        (428, True, True, GENERAL),
        (428, False, False, GENERAL),
        (428, False, None, GENERAL),
        pytest.param(
            423,
            True,
            False,
            "gateway_password_changed",
            id="423-True-False-gateway_code_changed",
        ),
    ],
)
def test_the_notice_of_a_refusal(status, icom, flag, key) -> None:
    assert refusal_translation_key(status, icom=icom, user_password_set=flag) == key


@pytest.mark.parametrize(
    ("device_type", "flag", "key"),
    [
        pytest.param("icom", False, PERSONAL, id="icom-False-personal"),
        pytest.param("icom", None, PERSONAL, id="icom-None-personal"),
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
async def test_no_probe_for_other_gateways_or_a_changed_passcode(
    hass: HomeAssistant, device_type, status
) -> None:
    client = _cloud(status=status, answering=LEAVES)
    coordinator = _coordinator(hass, client, device_type=device_type)
    with clock() as now:
        await coordinator.async_refresh()
        assert not coordinator.last_update_success
        assert _probes(client) == 0
        assert _issue(hass, coordinator) is not None
        # P01-F1: no single readings, so no hourly check of the roots.
        assert not coordinator.gateway_access.leaf_probe.reading_leaves
        now.now += 2 * HOUR
        await coordinator.async_refresh()
        assert _root_checks(client) == 0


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


async def test_single_readings_that_answer_only_null_are_not_used(
    hass: HomeAssistant,
) -> None:
    """Readings that all answer with the value null hold no data: the
    refusal, its notice and its pause stay."""
    client = _cloud(null=frozenset(ICOM_LEAF_PROBE_PATHS[:3]))
    coordinator = _coordinator(hass, client)
    with clock():
        await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert _issue(hass, coordinator) is not None
    assert coordinator.gateway_access.precondition.active
    assert not coordinator.gateway_access.leaf_probe.reading_leaves
    report = access_diagnostics(hass, coordinator._config_entry.entry_id, 0.0)
    assert report[0]["leaf_probe"]["readings_used"] is False


async def test_a_null_reading_next_to_one_with_data_is_used(
    hass: HomeAssistant,
) -> None:
    """One reading with data is enough; a null one beside it is kept like
    any reading of the discovery that has no value yet."""
    nulls = frozenset({ICOM_LEAF_PROBE_PATHS[-1]}) - ANSWERING
    client = _cloud(answering=ANSWERING, null=nulls)
    coordinator = _coordinator(hass, client)
    with clock():
        await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert _issue(hass, coordinator) is None
    assert set(coordinator.resources) == ANSWERING | nulls


# ---- (3) P01-F1: the roots are checked again every hour -----------------


def _recovering_cloud() -> AsyncMock:
    """Refuses every root with 428 and answers two single readings, until
    ``client.roots_answer`` is set: then the roots answer as well, and
    ``/heatSources`` lists a reading only the full discovery finds."""
    client = AsyncMock()
    client.metrics = RequestMetrics()
    client.roots_answer = False

    def item(path: str) -> dict[str, object]:
        if client.roots_answer and path == "/heatSources":
            payload: dict[str, object] = {
                "id": path,
                "type": "refEnum",
                "references": [
                    {"id": "/heatSources/actualSupplyTemperature"},
                    {"id": FULL_ONLY},
                ],
            }
        elif path in ANSWERING or (client.roots_answer and path == FULL_ONLY):
            payload = {
                "id": path,
                "type": "floatValue",
                "value": 21.5,
                "unitOfMeasure": "C",
            }
        elif client.roots_answer:
            return {
                "resourcePath": path,
                "serverStatus": 200,
                "gatewayResponse": {"status": 404},
            }
        else:
            return {"resourcePath": path, "serverStatus": 428}
        return {
            "resourcePath": path,
            "serverStatus": 200,
            "gatewayResponse": {"status": 200, "payload": payload},
        }

    def answer(gateway: str, paths: tuple[str, ...]):
        return parse_batch_response(
            [{"gatewayId": gateway, "resourcePaths": [item(p) for p in paths]}],
            gateway_id=gateway,
            requested_paths=paths,
        )

    client.get_resources_bulk.side_effect = answer
    return client


def _extra_requests(
    client: AsyncMock, coordinator: BoschBuderusDataUpdateCoordinator, start: int
) -> int:
    """Requests since call ``start`` that read anything but the readings in use."""
    known = set(coordinator.resources)
    return sum(
        1
        for call in client.get_resources_bulk.await_args_list[start:]
        if not set(call[0][1]) <= known
    )


async def _run(coordinator, now, seconds: float, step: float = 60.0) -> None:
    """Regular cycles every ``step`` seconds for ``seconds``."""
    end = now.now + seconds
    while now.now + step <= end:
        now.now += step
        await coordinator.async_refresh()


def _probe_report(hass, coordinator) -> dict[str, object]:
    report = access_diagnostics(hass, coordinator._config_entry.entry_id, 0.0)
    return report[0]["leaf_probe"]


async def test_on_single_readings_the_roots_are_checked_once_an_hour(
    hass: HomeAssistant,
) -> None:
    client = _recovering_cloud()
    coordinator = _coordinator(hass, client)
    with clock() as now:
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert set(coordinator.resources) == ANSWERING
        probe = coordinator.gateway_access.leaf_probe
        assert probe.reading_leaves
        diagnostics = probe.diagnostics(now.now)
        assert diagnostics["reading_single_readings"] is True
        assert diagnostics["next_root_check_in_seconds"] == HOUR
        assert diagnostics["root_checks"] == 0
        for hour in range(1, 4):
            start = client.get_resources_bulk.await_count
            await _run(coordinator, now, HOUR)
            # Exactly one check per hour, and the cloud load beyond the
            # readings in use stays within 15 requests an hour (X111).
            assert _root_checks(client) == hour
            assert _extra_requests(client, coordinator, start) <= 15
            assert coordinator.last_update_success
        # A refused check plans no discovery and reads no single reading
        # again: the readings in use go on.
        assert _probes(client) == 1
        assert coordinator.rescan_result is None
        assert set(coordinator.resources) == ANSWERING
        report = _probe_report(hass, coordinator)
        assert report["root_checks"] == 3
        assert report["root_check_result"] == "http_428"
        assert report["reading_single_readings"] is True
        assert "21.5" not in str(report)
        # Only reads.
        called = {name for name, _args, _kwargs in client.mock_calls}
        assert called <= {"get_resources_bulk", "get_resource"}
    await coordinator.async_shutdown()


async def test_roots_that_answer_again_start_the_full_discovery(
    hass: HomeAssistant,
) -> None:
    client = _recovering_cloud()
    coordinator = _coordinator(hass, client)
    with clock() as now:
        await coordinator.async_refresh()
        assert FULL_ONLY not in coordinator.resources
        # The pairing is fixed: the roots answer from now on.
        client.roots_answer = True
        await _run(coordinator, now, HOUR - 120)
        assert _root_checks(client) == 0
        assert FULL_ONLY not in coordinator.resources
        start = client.get_resources_bulk.await_count
        await _run(coordinator, now, 120)
        # The check and, in the same cycle, the full discovery.
        assert _root_checks(client) == 1
        assert coordinator.last_update_success
        assert coordinator.rescan_result == "success"
        assert FULL_ONLY in coordinator.resources
        assert coordinator.data[FULL_ONLY].available
        # A single reading the discovery did not report stays.
        assert set(coordinator.resources) >= ANSWERING
        assert any(
            "/heatSources" in call[0][1]
            for call in client.get_resources_bulk.await_args_list[start:]
        )
        probe = coordinator.gateway_access.leaf_probe
        assert not probe.reading_leaves
        report = _probe_report(hass, coordinator)
        assert report["root_check_result"] == "answered"
        assert report["reading_single_readings"] is False
        assert report["next_root_check_in_seconds"] is None
        # Running on the roots again: no further check.
        await _run(coordinator, now, 2 * HOUR)
        assert _root_checks(client) == 1
        assert _probes(client) == 1
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("error", "result"),
    [
        (RequestTimeout(), "timeout"),
        (RateLimited(retry_after=60), "rate_limited"),
        (None, "http_423"),
    ],
)
async def test_a_failed_check_keeps_the_single_readings_for_an_hour(
    hass: HomeAssistant, error, result
) -> None:
    client = _recovering_cloud()
    answer = client.get_resources_bulk.side_effect

    def failing(gateway, paths):
        if tuple(paths) == ROOT_CHECK_PATHS:
            if error is not None:
                raise error
            return parse_batch_response(
                [
                    {
                        "gatewayId": gateway,
                        "resourcePaths": [
                            {"resourcePath": path, "serverStatus": 423}
                            for path in paths
                        ],
                    }
                ],
                gateway_id=gateway,
                requested_paths=paths,
            )
        return answer(gateway, paths)

    client.get_resources_bulk.side_effect = failing
    coordinator = _coordinator(hass, client)
    with clock() as now:
        await coordinator.async_refresh()
        await _run(coordinator, now, HOUR)
        assert _root_checks(client) == 1
        report = _probe_report(hass, coordinator)
        assert report["root_check_result"] == result
        assert report["reading_single_readings"] is True
        assert coordinator.rescan_result is None
        if isinstance(error, RateLimited):
            assert coordinator._cloud_backoff_until > 0
        # Not asked again before the hour is over, however often HA wakes.
        await _run(coordinator, now, HOUR - 180)
        assert _root_checks(client) == 1
        # The readings in use go on meanwhile.
        assert coordinator.last_update_success
        assert coordinator.data["/heatSources/actualSupplyTemperature"].available
        assert _issue(hass, coordinator) is None
        await _run(coordinator, now, 240)
        assert _root_checks(client) == 2
        assert _probes(client) == 1
    await coordinator.async_shutdown()


async def test_the_check_waits_for_a_rate_limit_pause(hass: HomeAssistant) -> None:
    client = _recovering_cloud()
    answer = client.get_resources_bulk.side_effect
    limited = {"active": False}

    def pausing(gateway, paths):
        if limited["active"]:
            limited["active"] = False
            raise RateLimited(retry_after=1800)
        return answer(gateway, paths)

    client.get_resources_bulk.side_effect = pausing
    coordinator = _coordinator(hass, client)
    with clock() as now:
        await coordinator.async_refresh()
        await _run(coordinator, now, HOUR - 300)
        # The cloud meets its limit on a regular read shortly before the check.
        limited["active"] = True
        await _run(coordinator, now, 60)
        assert coordinator._cloud_backoff_until > now.now
        await _run(coordinator, now, 600)
        # Due by now, held back by the pause.
        assert _root_checks(client) == 0
        await _run(coordinator, now, 1800)
        assert _root_checks(client) == 1
    await coordinator.async_shutdown()


def _null_answers(gateway: str, paths: tuple[str, ...]):
    """Every single reading answers with the value null (no data)."""
    return parse_batch_response(
        [
            {
                "gatewayId": gateway,
                "resourcePaths": [
                    {
                        "resourcePath": path,
                        "serverStatus": 200,
                        "gatewayResponse": {
                            "status": 200,
                            "payload": {
                                "id": path,
                                "type": "floatValue",
                                "value": None,
                            },
                        },
                    }
                    for path in paths
                ],
            }
        ],
        gateway_id=gateway,
        requested_paths=paths,
    )


@pytest.mark.parametrize(
    ("error", "result"),
    [
        (RequestTimeout(), "failed"),
        (RateLimited(retry_after=60), "postponed"),
        (None, "failed"),  # the probe answers, but only null
    ],
)
async def test_a_failed_probe_after_an_answering_check_keeps_the_single_readings(
    hass: HomeAssistant, error, result
) -> None:
    """RV1-R5: the hourly check sees the roots answer, the discovery that
    follows is refused again and the probe gets no answer: no notice, no
    pause of the refusal, and the single readings in use stay."""
    client = _recovering_cloud()
    answer = client.get_resources_bulk.side_effect
    probes = {"count": 0}

    def flaky(gateway, paths):
        paths = tuple(paths)
        if paths == ROOT_CHECK_PATHS:
            # Only the check sees the roots answer; the discovery is refused.
            client.roots_answer = True
            try:
                return answer(gateway, paths)
            finally:
                client.roots_answer = False
        if paths == ICOM_LEAF_PROBE_PATHS:
            probes["count"] += 1
            if probes["count"] == 2:
                if error is None:
                    return _null_answers(gateway, paths)
                raise error
        return answer(gateway, paths)

    client.get_resources_bulk.side_effect = flaky
    coordinator = _coordinator(hass, client)
    with clock() as now:
        await coordinator.async_refresh()
        assert set(coordinator.resources) == ANSWERING
        await _run(coordinator, now, HOUR)
        assert _root_checks(client) == 1
        assert _probes(client) == 2
        assert coordinator.rescan_result == result
        assert _issue(hass, coordinator) is None
        assert not coordinator.gateway_access.precondition.active
        assert coordinator.gateway_access.precondition.failures == 0
        probe = coordinator.gateway_access.leaf_probe
        assert probe.reading_leaves
        assert set(coordinator.resources) == ANSWERING
        # The single readings go on in the regular cycles (after the rate
        # limit pause the discovery runs once more and the probe answers).
        await _run(coordinator, now, 600)
        assert coordinator.last_update_success
        assert coordinator.data["/heatSources/actualSupplyTemperature"].available
        assert _issue(hass, coordinator) is None
        assert set(coordinator.resources) == ANSWERING
        # The roots are checked again an hour after the check.
        checks = _root_checks(client)
        await _run(coordinator, now, HOUR)
        assert _root_checks(client) == checks + 1
    await coordinator.async_shutdown()


async def test_a_changed_passcode_on_single_readings_is_noted(
    hass: HomeAssistant,
) -> None:
    """RV1-R5: only a 428 refusal on single readings keeps quiet; when the
    discovery after an answering check is refused with 423 (the device
    password was changed), the notice is raised as before."""
    client = _recovering_cloud()
    answer = client.get_resources_bulk.side_effect
    changed = {"active": False}

    def refusing(gateway, paths):
        paths = tuple(paths)
        if paths == ROOT_CHECK_PATHS:
            client.roots_answer = True
            try:
                return answer(gateway, paths)
            finally:
                client.roots_answer = False
                changed["active"] = True
        if changed["active"] and not set(paths) <= ANSWERING:
            return parse_batch_response(
                [
                    {
                        "gatewayId": gateway,
                        "resourcePaths": [
                            {"resourcePath": path, "serverStatus": 423}
                            for path in paths
                        ],
                    }
                ],
                gateway_id=gateway,
                requested_paths=paths,
            )
        return answer(gateway, paths)

    client.get_resources_bulk.side_effect = refusing
    coordinator = _coordinator(hass, client)
    with clock() as now:
        await coordinator.async_refresh()
        await _run(coordinator, now, HOUR)
        assert _root_checks(client) == 1
        assert _probes(client) == 1  # no probe for a changed password
        assert coordinator.rescan_result == "failed"
        issue = _issue(hass, coordinator)
        assert issue is not None
        assert issue.translation_key == "gateway_password_changed"
        assert coordinator.gateway_access.precondition.active
    await coordinator.async_shutdown()


async def test_after_a_source_restart_without_readings_the_notice_stays(
    hass: HomeAssistant,
) -> None:
    """RV1-R5: the record of the gateway outlives a source restart; a new
    coordinator that has no single readings yet raises the notice when the
    probe gets no answer (there is nothing to keep)."""
    client = _recovering_cloud()
    answer = client.get_resources_bulk.side_effect
    timing_out = {"active": False}

    def flaky(gateway, paths):
        if timing_out["active"] and tuple(paths) == ICOM_LEAF_PROBE_PATHS:
            raise RequestTimeout()
        return answer(gateway, paths)

    client.get_resources_bulk.side_effect = flaky
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)

    def build() -> BoschBuderusDataUpdateCoordinator:
        return BoschBuderusDataUpdateCoordinator(
            hass, client, Gateway("gateway-one", device_type="icom"), entry
        )

    first = build()
    with clock():
        await first.async_refresh()
        assert first.gateway_access.leaf_probe.reading_leaves
        await first.async_shutdown()
        timing_out["active"] = True
        second = build()
        assert second.gateway_access is first.gateway_access
        await second.async_refresh()
        assert not second.last_update_success
        assert _issue(hass, second) is not None
        assert second.gateway_access.precondition.active
    await second.async_shutdown()
