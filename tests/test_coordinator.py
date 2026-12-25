"""Tests for dynamic gateway discovery and polling."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from time import monotonic
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import UpdateFailed

from custom_components.bosch_buderus_heating.const import (
    DOMAIN,
    RATE_LIMIT_ISSUE_PREFIX,
    PollingProfile,
)
from custom_components.bosch_buderus_heating.coordinator import (
    FORBIDDEN_PAUSE_THRESHOLD,
    BoschBuderusDataUpdateCoordinator,
    Freshness,
    ResourceSnapshot,
    SnapshotSource,
    _energy_decreases,
    _error_category,
)
from custom_components.bosch_buderus_heating.holiday_writes import (
    HolidayAlreadyExists,
    HolidayWriteNotConfirmed,
    HolidayWriteService,
)
from custom_components.bosch_buderus_heating.holidays import (
    HOLIDAY_CONFIGURATION_PATH,
    HOLIDAY_LIST_PATH,
    HolidayWriteValues,
)
from custom_components.bosch_buderus_heating.pointt import (
    AuthenticationError,
    BatchItemResult,
    Gateway,
    InvalidPayload,
    RateLimited,
    RequestMetrics,
    Resource,
    ResourceError,
    ResourceForbidden,
    ResourceMetadata,
    ResourceNotFound,
    ResourceReference,
    ServiceUnavailable,
    WriteRequest,
    WriteResult,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.read_plan import (
    APP_READ_PLAN,
    APP_READ_PLAN_CLOUD_FRIENDLY,
)
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from custom_components.bosch_buderus_heating.writes import (
    HEATING_CIRCUIT_OPERATION_MODE_POLICY,
    number_policy_for_resource,
)
from tests.ha_test_helpers import MockConfigEntry


def _coordinator(
    hass: HomeAssistant, client: AsyncMock
) -> BoschBuderusDataUpdateCoordinator:
    client.metrics = RequestMetrics()
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    return BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("gateway-one", device_type="MX300"), entry
    )


def _resource(path: str, value: float, *, writable: bool = False) -> Resource:
    return Resource(
        path=path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(writable=writable),
    )


def _success(path: str, value: float) -> BatchItemResult:
    return BatchItemResult(
        gateway_id="gateway-one",
        path=path,
        status=200,
        resource=_resource(path, value),
    )


async def test_first_refresh_discovers_and_classifies_resources(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    fast = _resource("/heatSources/actualModulation", 10.0)
    slow = Resource(
        path="/heatSources/hs1/workingTime",
        values=({"total": 3600},),
        metadata=ResourceMetadata(resource_type="emonValue"),
    )
    static = _resource("/gateway/versionHardware", 1.0)
    with patch(
        "custom_components.bosch_buderus_heating.coordinator.async_discover_resources",
        AsyncMock(return_value={item.path: item for item in (fast, slow, static)}),
    ):
        result = await coordinator._async_update_data()

    assert set(result) == {fast.path, slow.path, static.path}
    assert coordinator._paths_by_group[PollGroup.FAST] == (fast.path,)
    assert coordinator._paths_by_group[PollGroup.SLOW] == (slow.path,)
    assert coordinator.resources[static.path] is static
    assert coordinator.capability_metrics(fast.path)["attempts_by_source"] == {
        "discovery": 1
    }


async def test_discovery_adds_fault_sources_and_adapts_notification_polling(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    notifications = Resource(
        path="/notifications",
        values=({"ccd": 6249, "fc": "12"},),
        metadata=ResourceMetadata(resource_type="errorList"),
    )
    heat_sources = Resource(
        path="/heatSources",
        references=(ResourceReference("/heatSources/hs1"),),
    )
    heat_source = Resource(path="/heatSources/hs1")
    active_failure = "/heatSources/hs1/activefailure"
    failure_list = "/heatSources/hs1/failurelist"
    client.get_resources_bulk.return_value = (
        BatchItemResult(
            "gateway-one",
            active_failure,
            404,
            error=ResourceNotFound(active_failure, 404),
        ),
        BatchItemResult(
            "gateway-one",
            failure_list,
            404,
            error=ResourceNotFound(failure_list, 404),
        ),
    )
    with patch(
        "custom_components.bosch_buderus_heating.coordinator.async_discover_resources",
        AsyncMock(
            return_value={
                item.path: item for item in (notifications, heat_sources, heat_source)
            }
        ),
    ):
        result = await coordinator._async_update_data()

    assert set(result) == {"/notifications", "/heatSources", "/heatSources/hs1"}
    assert active_failure in coordinator.resources
    assert failure_list in coordinator.resources
    assert coordinator._paths_by_group[PollGroup.NOTIFICATIONS] == (
        "/notifications",
        active_failure,
    )
    assert len(coordinator.faults.active_faults) == 1
    assert coordinator.diagnostics_summary()["notification_poll_interval_seconds"] == 60
    assert coordinator._negative_until[active_failure] > 0


async def test_unsupported_fault_probe_waits_a_day_and_can_recover(hass):
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    notifications = Resource("/notifications", has_values=True)
    heat_source = Resource("/heatSources/hs1")
    active_path = "/heatSources/hs1/activefailure"
    history_path = "/heatSources/hs1/failurelist"
    active = Resource(
        active_path, values=({"ccd": "6249", "fc": "12"},), has_values=True
    )
    readable = False

    def read_resources(gateway, paths):
        available = {notifications.path: notifications}
        if readable:
            available[active_path] = active
        return tuple(
            BatchItemResult(
                gateway,
                path,
                200 if path in available else 404,
                available.get(path),
            )
            for path in paths
        )

    def reads_of(path):
        return sum(
            path in call.args[1] for call in client.get_resources_bulk.await_args_list
        )

    client.get_resources_bulk.side_effect = read_resources
    with (
        patch(
            "custom_components.bosch_buderus_heating.coordinator.async_discover_resources",
            AsyncMock(
                return_value={item.path: item for item in (notifications, heat_source)}
            ),
        ),
        patch(
            "custom_components.bosch_buderus_heating.coordinator.monotonic",
            return_value=1000.0,
        ),
    ):
        coordinator.data = await coordinator._async_update_data()
    assert active_path in coordinator.resources
    assert active_path not in coordinator.data
    assert history_path not in coordinator.data
    assert reads_of(active_path) == reads_of(history_path) == 1

    for attempt in range(2):
        deadline = coordinator._negative_until[active_path]
        with patch(
            "custom_components.bosch_buderus_heating.coordinator.monotonic",
            return_value=deadline - 0.5,
        ):
            coordinator.data = await coordinator._async_update_data()
        assert reads_of(active_path) == attempt + 1
        readable = attempt == 1
        with patch(
            "custom_components.bosch_buderus_heating.coordinator.monotonic",
            return_value=deadline + 300,
        ):
            coordinator.data = await coordinator._async_update_data()
        assert reads_of(active_path) == attempt + 2
        if not readable:
            assert coordinator._negative_until[active_path] == deadline + 300 + 86400

    assert reads_of(history_path) == 1
    assert active_path not in coordinator._negative_until
    assert coordinator.data[active_path].available
    assert len(coordinator.faults.active_faults) == 1


async def test_optional_fault_probe_failure_does_not_block_main_discovery(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    notifications = Resource(path="/notifications", values=())
    heat_source = Resource(path="/heatSources/hs1")
    client.get_resources_bulk.side_effect = ServiceUnavailable()
    with patch(
        "custom_components.bosch_buderus_heating.coordinator.async_discover_resources",
        AsyncMock(
            return_value={item.path: item for item in (notifications, heat_source)}
        ),
    ):
        result = await coordinator._async_update_data()

    assert set(result) == {"/notifications", "/heatSources/hs1"}
    assert coordinator.faults.has_supported_source
    assert (
        coordinator.diagnostics_summary()["notification_poll_interval_seconds"] == 300
    )


async def test_polling_preserves_last_good_values(hass: HomeAssistant) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    fast_path = "/heatSources/actualModulation"
    slow_path = "/heatSources/hs1/workingTime"
    first = _resource(fast_path, 21.5)
    second = _resource(slow_path, 31.0)
    coordinator.resources = {fast_path: first, slow_path: second}
    coordinator._paths_by_group = {
        PollGroup.FAST: (fast_path,),
        PollGroup.SLOW: (slow_path,),
    }
    coordinator._next_update = {group: 0.0 for group in APP_READ_PLAN.intervals}
    coordinator.data = {
        fast_path: _snapshot(first),
        slow_path: _snapshot(second),
    }
    client.get_resources_bulk.return_value = (
        _success(fast_path, 22.0),
        BatchItemResult(
            gateway_id="gateway-one",
            path=slow_path,
            status=404,
            error=ResourceNotFound(slow_path, 404),
        ),
    )

    result = await coordinator._async_update_data()

    assert client.get_resources_bulk.await_args.args[1] == (fast_path, slow_path)
    assert result[fast_path].resource.value == 22.0
    assert result[slow_path].resource.value == 31.0
    assert not result[slow_path].available
    assert result[slow_path].freshness is Freshness.STALE
    assert result[slow_path].last_error_category == "http_404"
    assert result[slow_path].consecutive_failures == 1
    assert result[slow_path].last_attempt is not None
    assert coordinator.capability_metrics(fast_path) == {
        "attempts_total": 1,
        "successful": 1,
        "failed": 0,
        "success_rate_percent": 100.0,
        "results": {"success": 1},
        "attempts_by_source": {"batch": 1},
        "last_result": "success",
    }
    assert coordinator.capability_metrics(slow_path)["results"] == {"not_found": 1}
    assert coordinator.diagnostics_summary()["capability_attempts"] == {
        "total": 2,
        "successful": 1,
        "failed": 1,
        "paths_failing": 1,
        "success_rate_percent": 50.0,
    }


def _snapshot(resource: Resource) -> ResourceSnapshot:
    return ResourceSnapshot(resource, True, datetime.now(UTC))


def test_energy_reset_detection_uses_only_valid_counter_components() -> None:
    path = "/heatSources/emon/totalConsumption"
    metadata = ResourceMetadata(resource_type="emonValue")
    previous = Resource(
        path=path,
        values=({"compressor": 120.0, "eheater": 4.0, "outputProduced": 350.0},),
        metadata=metadata,
    )
    reset = Resource(
        path=path,
        values=({"compressor": 2.0, "eheater": 4.5, "outputProduced": 3.0},),
        metadata=metadata,
    )

    # The compressor counter was reset; the produced heat is counted apart.
    assert _energy_decreases(previous, reset) == (1, 1)
    assert _energy_decreases(reset, reset) == (0, 0)
    assert _energy_decreases(
        previous,
        Resource(path="/other", values=reset.values, metadata=metadata),
    ) == (0, 0)


async def test_poll_records_energy_resets_without_changing_values(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    path = "/heatSources/emon/totalConsumption"
    metadata = ResourceMetadata(resource_type="emonValue", unit="kWh")
    previous = Resource(
        path=path,
        values=({"compressor": 120.0, "outputProduced": 350.0},),
        metadata=metadata,
    )
    current = Resource(
        path=path,
        values=({"compressor": 2.0, "outputProduced": 3.0},),
        metadata=metadata,
    )
    coordinator.resources = {path: previous}
    coordinator.data = {path: _snapshot(previous)}
    coordinator._paths_by_group = {PollGroup.ENERGY: (path,)}
    coordinator._next_update = {PollGroup.ENERGY: 0.0}
    client.get_resources_bulk.return_value = (
        BatchItemResult("gateway-one", path, 200, resource=current),
    )

    result = await coordinator._async_update_data()

    assert result[path].resource is current
    summary = coordinator.diagnostics_summary()
    assert summary["energy_counter_resets_detected"] == 1
    assert summary["produced_heat_decreases_detected"] == 1


async def test_confirmed_write_updates_coordinator_without_batch_refresh(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    path = "/heatingCircuits/hc1/operationMode"
    current = Resource(
        path=path,
        value="manual",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("off", "manual", "auto"),
            writable=True,
        ),
    )
    confirmed = Resource(
        path=path,
        value="auto",
        has_value=True,
        metadata=current.metadata,
    )
    coordinator.resources = {path: current}
    coordinator.data = {path: _snapshot(current)}
    coordinator.last_update_success = True
    coordinator._write_service = AsyncMock()
    # D25: the deadline reads the (synchronous) read-back schedule.
    coordinator._write_service.read_back_delays = Mock(return_value=())
    coordinator._write_service.async_write_enum.return_value = WriteResult(
        WriteRequest("gateway-one", path, "auto"), confirmed
    )

    result = await coordinator.async_write_control(
        path, "auto", HEATING_CIRCUIT_OPERATION_MODE_POLICY
    )

    assert result is confirmed
    assert coordinator.resources[path] is confirmed
    assert coordinator.data[path].resource is confirmed
    assert coordinator.data[path].source is SnapshotSource.WRITE
    assert coordinator.capability_metrics(path)["attempts_by_source"] == {"write": 1}


async def test_confirmed_number_write_updates_coordinator(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    path = "/heatingCircuits/hc1/manualRoomSetpoint"
    metadata = ResourceMetadata(
        resource_type="floatValue",
        unit="C",
        minimum=5,
        maximum=30,
        writable=True,
    )
    current = Resource(path=path, value=20.0, has_value=True, metadata=metadata)
    confirmed = Resource(path=path, value=20.5, has_value=True, metadata=metadata)
    policy = number_policy_for_resource(current)
    assert policy is not None
    coordinator.resources = {path: current}
    coordinator.data = {path: _snapshot(current)}
    coordinator.last_update_success = True
    coordinator._write_service = AsyncMock()
    # D25: the deadline reads the (synchronous) read-back schedule.
    coordinator._write_service.read_back_delays = Mock(return_value=())
    coordinator._write_service.async_write_number.return_value = WriteResult(
        WriteRequest("gateway-one", path, 20.5), confirmed
    )
    # L16: the setting is read live before the write.
    coordinator.client.get_resource = AsyncMock(return_value=current)

    result = await coordinator.async_write_control(path, 20.5, policy)

    assert result is confirmed
    # The control type rule of the circuit compares with the current readings.
    coordinator._write_service.async_write_number.assert_awaited_once_with(
        "gateway-one", current, 20.5, policy, current=current, related={path: current}
    )


def _holiday_resources() -> tuple[Resource, Resource]:
    periods = Resource(
        path=HOLIDAY_LIST_PATH,
        value=[],
        has_value=True,
        metadata=ResourceMetadata(writable=True),
    )
    configuration = Resource(
        path=HOLIDAY_CONFIGURATION_PATH,
        value={
            "values": {
                "date": {"allowedValues": ["dateTime"]},
                "heatingMode": {"allowedValues": ["FIX_TEMPERATURE", "OFF"]},
                "dhwMode": {"allowedValues": ["OFF"]},
                "assignedTo": {"allowedValues": ["hc1", "dhw1"]},
            }
        },
        has_value=True,
    )
    return periods, configuration


async def test_holiday_writes_publish_confirmed_list_snapshot(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    periods, configuration = _holiday_resources()
    coordinator.resources = {
        periods.path: periods,
        configuration.path: configuration,
    }
    coordinator.data = {
        periods.path: _snapshot(periods),
        configuration.path: _snapshot(configuration),
    }
    coordinator.last_update_success = True
    coordinator._holiday_write_service = AsyncMock()
    confirmed = Resource(
        path=HOLIDAY_LIST_PATH,
        value=[{"id": 7}],
        has_value=True,
        metadata=periods.metadata,
    )
    coordinator._holiday_write_service.async_create.return_value = confirmed
    coordinator._holiday_write_service.async_update.return_value = confirmed
    coordinator._holiday_write_service.async_delete.return_value = confirmed
    values = HolidayWriteValues(
        start_date="2030-08-01T08:00:00",
        end_date="2030-08-08T18:00:00",
        heating_mode="FIX_TEMPERATURE",
        dhw_mode="OFF",
        ventilation_mode=None,
        assigned_to=("hc1", "dhw1"),
        name=None,
        thermal_disinfection=None,
        fix_temperature=17.0,
    )

    assert await coordinator.async_create_holiday(values) is confirmed
    assert await coordinator.async_update_holiday(7, values) is confirmed
    assert await coordinator.async_delete_holiday(7, expected=values) is confirmed

    coordinator._holiday_write_service.async_create.assert_awaited_once()
    coordinator._holiday_write_service.async_update.assert_awaited_once()
    coordinator._holiday_write_service.async_delete.assert_awaited_once()
    assert (
        coordinator._holiday_write_service.async_delete.await_args.kwargs["expected"]
        is values
    )
    assert coordinator.resources[HOLIDAY_LIST_PATH] is confirmed
    assert coordinator.data[HOLIDAY_LIST_PATH].source is SnapshotSource.WRITE
    assert coordinator.capability_metrics(HOLIDAY_LIST_PATH)["attempts_by_source"] == {
        "write": 3
    }


@pytest.mark.parametrize("outcome", ["adjusted", "unavailable", "duplicate"])
async def test_holiday_error_publishes_only_valid_actual_state(hass, outcome):
    coordinator = _coordinator(hass, AsyncMock())
    periods, configuration = _holiday_resources()
    coordinator.resources = {r.path: r for r in (periods, configuration)}
    coordinator.data = {r.path: _snapshot(r) for r in (periods, configuration)}
    configuration_snapshot = coordinator.data[configuration.path]
    actual = replace(
        periods,
        value=[
            {
                "id": 7,
                "startDate": "2030-08-01T00:00:00",
                "endDate": "2030-08-08T23:45:00",
            }
        ],
    )
    coordinator._holiday_write_service = AsyncMock()
    error = (
        HolidayAlreadyExists(actual)
        if outcome == "duplicate"
        else HolidayWriteNotConfirmed(actual if outcome == "adjusted" else None)
    )
    coordinator._holiday_write_service.async_delete.side_effect = error
    with pytest.raises(type(error)):
        await coordinator.async_delete_holiday(7)
    expected = periods if outcome == "unavailable" else actual
    assert coordinator.resources[HOLIDAY_LIST_PATH] is expected
    assert coordinator.data[HOLIDAY_LIST_PATH].resource is expected
    assert coordinator.data[HOLIDAY_LIST_PATH].available
    assert coordinator.data[configuration.path] is configuration_snapshot
    metrics = coordinator.capability_metrics(HOLIDAY_LIST_PATH)
    assert metrics["successful"] == 0
    assert metrics["attempts_by_source"] == (
        {} if outcome == "duplicate" else {"write": 1}
    )


@pytest.mark.parametrize("outcome", ["success", "adjusted", "duplicate"])
async def test_holiday_readback_prepares_new_zones_before_notifying_listeners(
    hass, outcome
):
    from datetime import timedelta

    from custom_components.bosch_buderus_heating.holidays import parse_holiday_state

    coordinator = _coordinator(hass, AsyncMock())
    periods, configuration = _holiday_resources()
    coordinator.resources = {r.path: r for r in (periods, configuration)}
    coordinator.data = {r.path: _snapshot(r) for r in (periods, configuration)}
    actual = replace(
        periods,
        value=[
            {
                "id": 7,
                "startDate": "2030-08-01T00:00:00",
                "endDate": "2030-08-08T23:45:00",
                "timeZone": "Asia/Kathmandu",
            }
        ],
    )
    writer = coordinator._holiday_write_service = AsyncMock()
    writer.async_delete.return_value = actual
    if outcome != "success":
        writer.async_delete.side_effect = (
            HolidayAlreadyExists(actual)
            if outcome == "duplicate"
            else HolidayWriteNotConfirmed(actual)
        )
    seen = []

    def publish(data):
        state = parse_holiday_state(
            {HOLIDAY_LIST_PATH: data[HOLIDAY_LIST_PATH].resource},
            timezones=coordinator.holiday_timezones,
        )
        seen.append(state.periods[0].start.utcoffset())

    with patch.object(coordinator, "async_set_updated_data", side_effect=publish):
        if outcome == "success":
            await coordinator.async_delete_holiday(7)
        else:
            with pytest.raises((HolidayAlreadyExists, HolidayWriteNotConfirmed)):
                await coordinator.async_delete_holiday(7)
    assert seen == [timedelta(hours=5, minutes=45)]


async def test_concurrent_holiday_creation_uses_one_post(hass):
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    periods, configuration = _holiday_resources()
    coordinator.resources = {r.path: r for r in (periods, configuration)}
    coordinator.data = {r.path: _snapshot(r) for r in (periods, configuration)}
    coordinator._holiday_write_service = HolidayWriteService(client, sleep=AsyncMock())
    values = HolidayWriteValues(
        start_date="2030-08-01T00:00:00",
        end_date="2030-08-09T00:00:00",
        heating_mode="FIX_TEMPERATURE",
        dhw_mode="OFF",
        ventilation_mode=None,
        assigned_to=("hc1", "dhw1"),
        name=None,
        thermal_disinfection=None,
        fix_temperature=17,
    )
    actual = replace(periods, value=[{"id": 7, **values.as_payload()}])
    posted = asyncio.Event()
    release = asyncio.Event()

    async def post(*args):
        posted.set()
        await release.wait()

    client.create_holiday_period.side_effect = post
    client.get_resource.side_effect = [periods, actual, actual]
    first = asyncio.create_task(coordinator.async_create_holiday(values))
    await posted.wait()
    second = asyncio.create_task(coordinator.async_create_holiday(values))
    release.set()
    result = await asyncio.gather(first, second, return_exceptions=True)
    assert result[0] is actual
    assert isinstance(result[1], HolidayAlreadyExists)
    client.create_holiday_period.assert_awaited_once()
    assert coordinator.data[HOLIDAY_LIST_PATH].resource is actual


async def test_holiday_write_rejects_stale_capabilities(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    periods, configuration = _holiday_resources()
    coordinator.data = {
        periods.path: ResourceSnapshot(
            periods,
            True,
            datetime.now(UTC),
            freshness=Freshness.STALE,
        ),
        configuration.path: _snapshot(configuration),
    }
    coordinator._holiday_write_service = AsyncMock()

    with pytest.raises(WriteValidationError, match="not current"):
        await coordinator.async_delete_holiday(7)

    coordinator._holiday_write_service.async_delete.assert_not_awaited()


async def test_number_policy_rejects_non_numeric_value(hass: HomeAssistant) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    path = "/heatingCircuits/hc1/manualRoomSetpoint"
    resource = Resource(
        path=path,
        value=20.0,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit="C",
            minimum=5,
            maximum=30,
            writable=True,
        ),
    )
    policy = number_policy_for_resource(resource)
    assert policy is not None
    coordinator.data = {path: _snapshot(resource)}
    coordinator._write_service = AsyncMock()
    # D25: the deadline reads the (synchronous) read-back schedule.
    coordinator._write_service.read_back_delays = Mock(return_value=())

    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(path, True, policy)  # type: ignore[arg-type]
    coordinator._write_service.async_write_number.assert_not_awaited()


async def test_write_rejects_stale_resource_before_cloud_call(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    path = "/heatingCircuits/hc1/operationMode"
    resource = Resource(path=path, value="manual", has_value=True)
    coordinator.resources = {path: resource}
    coordinator.data = {
        path: ResourceSnapshot(
            resource,
            True,
            datetime.now(UTC),
            freshness=Freshness.STALE,
        )
    }
    coordinator._write_service = AsyncMock()
    # D25: the deadline reads the (synchronous) read-back schedule.
    coordinator._write_service.read_back_delays = Mock(return_value=())

    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            path, "auto", HEATING_CIRCUIT_OPERATION_MODE_POLICY
        )
    coordinator._write_service.async_write_enum.assert_not_awaited()


async def test_write_rate_limit_activates_global_backoff(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    path = "/heatingCircuits/hc1/operationMode"
    resource = Resource(path=path, value="manual", has_value=True)
    coordinator.resources = {path: resource}
    coordinator.data = {path: _snapshot(resource)}
    coordinator._write_service = AsyncMock()
    # D25: the deadline reads the (synchronous) read-back schedule.
    coordinator._write_service.read_back_delays = Mock(return_value=())
    coordinator._write_service.async_write_enum.side_effect = RateLimited(30)

    with pytest.raises(RateLimited):
        await coordinator.async_write_control(
            path, "auto", HEATING_CIRCUIT_OPERATION_MODE_POLICY
        )

    assert coordinator._cloud_backoff_until > 0
    assert coordinator.capability_metrics(path)["results"] == {"rate_limited": 1}


async def test_write_respects_existing_backoff_without_cloud_call(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    coordinator._cloud_backoff_until = 10**20
    coordinator._write_service = AsyncMock()
    # D25: the deadline reads the (synchronous) read-back schedule.
    coordinator._write_service.read_back_delays = Mock(return_value=())

    with pytest.raises(RateLimited):
        await coordinator.async_write_control(
            "/heatingCircuits/hc1/operationMode",
            "auto",
            HEATING_CIRCUIT_OPERATION_MODE_POLICY,
        )
    coordinator._write_service.async_write_enum.assert_not_awaited()

    coordinator._cloud_backoff_until = 0
    coordinator._circuit_open_until = 10**20
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            "/heatingCircuits/hc1/operationMode",
            "auto",
            HEATING_CIRCUIT_OPERATION_MODE_POLICY,
        )


async def test_write_auth_failure_starts_reauthentication(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    path = "/heatingCircuits/hc1/operationMode"
    resource = Resource(path=path, value="manual", has_value=True)
    coordinator.resources = {path: resource}
    coordinator.data = {path: _snapshot(resource)}
    coordinator._write_service = AsyncMock()
    # D25: the deadline reads the (synchronous) read-back schedule.
    coordinator._write_service.read_back_delays = Mock(return_value=())
    coordinator._write_service.async_write_enum.side_effect = AuthenticationError()
    coordinator._config_entry.async_start_reauth = Mock()

    with pytest.raises(AuthenticationError):
        await coordinator.async_write_control(
            path, "auto", HEATING_CIRCUIT_OPERATION_MODE_POLICY
        )

    coordinator._config_entry.async_start_reauth.assert_called_once_with(hass)


def test_snapshot_compatibility_and_sanitized_error_categories() -> None:
    snapshot = _snapshot(_resource("/path", 1.0))

    assert snapshot.updated_at == snapshot.last_success
    assert _error_category(ServiceUnavailable(), None) == "serviceunavailable"


def test_cloud_friendly_profile_uses_longer_intervals(hass: HomeAssistant) -> None:
    client = AsyncMock()
    client.metrics = RequestMetrics()
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass,
        client,
        Gateway("gateway-one"),
        entry,
        PollingProfile.CLOUD_FRIENDLY,
    )

    assert coordinator._poll_intervals == APP_READ_PLAN_CLOUD_FRIENDLY.intervals
    assert coordinator.update_interval == APP_READ_PLAN.wake_interval
    coordinator._advance_groups((PollGroup.CONTROL,), 100.0)
    assert coordinator._next_update[PollGroup.CONTROL] == 700.0
    assert coordinator.diagnostics_summary()["polling_profile"] == "cloud_friendly"


async def test_manual_refresh_forces_dynamic_groups_due(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    future = monotonic() + 3_600
    coordinator._next_update = {group: future for group in coordinator._poll_intervals}
    refresh = AsyncMock()

    with patch.object(coordinator._debounced_refresh, "async_call", refresh):
        before = monotonic()
        await coordinator.async_request_refresh()

    refresh.assert_awaited_once_with()
    assert all(
        before <= coordinator._next_update[group] <= monotonic()
        for group in coordinator._poll_intervals
    )


def test_repeated_rate_limits_create_repair_issue(hass: HomeAssistant) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    for _ in range(APP_READ_PLAN.rate_limit_repair):
        coordinator._activate_rate_limit_backoff(RateLimited(retry_after=10), 100.0)

    issue = ir.async_get(hass).async_get_issue(
        DOMAIN,
        f"{RATE_LIMIT_ISSUE_PREFIX}{coordinator._config_entry.entry_id}",
    )
    assert issue is not None
    assert issue.is_fixable
    assert issue.translation_key == "repeated_rate_limit"
    assert coordinator.diagnostics_summary()["rate_limit_events"] == 3
    assert _error_category(None, None) == "unknown"


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (AuthenticationError("expired"), ConfigEntryAuthFailed),
        (ServiceUnavailable(), UpdateFailed),
    ],
)
async def test_coordinator_maps_discovery_failures(
    hass: HomeAssistant,
    error: Exception,
    expected: type[Exception],
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    with (
        patch(
            "custom_components.bosch_buderus_heating.coordinator."
            "async_discover_resources",
            AsyncMock(side_effect=error),
        ),
        pytest.raises(expected),
    ):
        await coordinator._async_update_data()


async def test_coordinator_rejects_empty_discovery(hass: HomeAssistant) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    with (
        patch(
            "custom_components.bosch_buderus_heating.coordinator."
            "async_discover_resources",
            AsyncMock(return_value={}),
        ),
        pytest.raises(UpdateFailed, match="no resources"),
    ):
        await coordinator._async_update_data()


async def test_discovery_rate_limit_activates_backoff(hass: HomeAssistant) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    with (
        patch(
            "custom_components.bosch_buderus_heating.coordinator."
            "async_discover_resources",
            AsyncMock(side_effect=RateLimited(None)),
        ),
        pytest.raises(UpdateFailed, match="rate limit"),
    ):
        await coordinator._async_update_data()

    assert coordinator._cloud_backoff_until > 0


async def test_coordinator_keeps_resource_scoped_failure_local(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    path = "/heatSources/actualModulation"
    coordinator = _coordinator(hass, client)
    coordinator.resources = {path: _resource(path, 1.0)}
    coordinator.data = {path: _snapshot(coordinator.resources[path])}
    coordinator._paths_by_group = {PollGroup.FAST: (path,)}
    coordinator._next_update = {PollGroup.FAST: 0.0}
    client.get_resources_bulk.return_value = (
        BatchItemResult(
            gateway_id="gateway-one",
            path=path,
            status=404,
            error=ResourceNotFound(path, 404),
        ),
    )

    result = await coordinator._async_update_data()

    assert not result[path].available
    assert result[path].last_error_category == "http_404"


async def test_polling_recovers_malformed_bulk_item_with_bounded_get(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    path = "/heatSources/actualModulation"
    coordinator = _coordinator(hass, client)
    previous = _resource(path, 1.0)
    coordinator.resources = {path: previous}
    coordinator.data = {path: _snapshot(previous)}
    coordinator._paths_by_group = {PollGroup.FAST: (path,)}
    coordinator._next_update = {PollGroup.FAST: 0.0}
    client.get_resources_bulk.return_value = (
        BatchItemResult(
            gateway_id="gateway-one",
            path=path,
            status=200,
            error=InvalidPayload("Expected a string field"),
        ),
    )
    client.get_resource.return_value = _resource(path, 2.0)

    result = await coordinator._async_update_data()

    client.get_resource.assert_awaited_once_with(
        "gateway-one", path, fallback_reason="malformed"
    )
    assert result[path].resource.value == 2.0
    assert result[path].available
    assert result[path].source is SnapshotSource.FALLBACK


async def test_bulk_item_fallback_is_limited_and_skips_nonrecoverable_http_errors(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    malformed_paths = tuple(f"/system/test{index}" for index in range(6))
    forbidden = "/system/forbidden"
    results = (
        *(
            BatchItemResult(
                "gateway-one",
                path,
                200,
                error=InvalidPayload("Unexpected resource shape"),
            )
            for path in malformed_paths
        ),
        BatchItemResult(
            "gateway-one",
            forbidden,
            403,
            error=ResourceForbidden(forbidden, 403),
        ),
    )
    client.get_resource.side_effect = lambda gateway, path, **kwargs: _resource(
        path, 2.0
    )

    recovered = await coordinator._async_bulk_item_fallback(results)

    assert tuple(item.path for item in recovered) == malformed_paths[:5]
    assert client.get_resource.await_count == 5
    assert all(
        call.args[1] != forbidden for call in client.get_resource.await_args_list
    )
    assert all(
        call.kwargs == {"fallback_reason": "malformed"}
        for call in client.get_resource.await_args_list
    )


async def test_polling_recovers_bulk_item_5xx_with_bounded_get(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    path = "/heatSources/actualModulation"
    coordinator = _coordinator(hass, client)
    previous = _resource(path, 1.0)
    coordinator.resources = {path: previous}
    coordinator.data = {path: _snapshot(previous)}
    coordinator._paths_by_group = {PollGroup.FAST: (path,)}
    coordinator._next_update = {PollGroup.FAST: 0.0}
    client.get_resources_bulk.return_value = (
        BatchItemResult(
            gateway_id="gateway-one",
            path=path,
            status=503,
            error=ResourceError(path, 503),
            server_status=200,
            gateway_status=503,
        ),
    )
    client.get_resource.return_value = _resource(path, 2.0)

    result = await coordinator._async_update_data()

    client.get_resource.assert_awaited_once_with(
        "gateway-one", path, fallback_reason="gateway_5xx"
    )
    assert result[path].resource.value == 2.0
    assert result[path].available
    assert result[path].source is SnapshotSource.FALLBACK


async def test_polling_chunks_large_cycles_and_preserves_partial_success(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    paths = tuple(f"/heatSources/value{index}" for index in range(31))
    coordinator = _coordinator(hass, client)
    coordinator.resources = {path: _resource(path, 1.0) for path in paths}
    coordinator.data = {
        path: _snapshot(resource) for path, resource in coordinator.resources.items()
    }
    coordinator._paths_by_group = {PollGroup.FAST: paths}
    coordinator._next_update = {PollGroup.FAST: 0.0}

    first_chunk = tuple(_success(path, 2.0) for path in paths[:30])
    client.get_resources_bulk.side_effect = (first_chunk, ServiceUnavailable())

    result = await coordinator._async_update_data()

    assert client.get_resources_bulk.await_count == 2
    assert result[paths[0]].resource.value == 2.0
    assert result[paths[-1]].resource.value == 1.0


@pytest.mark.parametrize("failure", ["service", "item", "rate_limit"])
async def test_interrupted_poll_marks_deferred_paths_stale_and_resumes_them(
    hass: HomeAssistant,
    failure: str,
) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    paths = tuple(f"/heatSources/value{index}" for index in range(61))
    coordinator.resources = {path: _resource(path, 1.0) for path in paths}
    coordinator.data = {
        path: _snapshot(resource) for path, resource in coordinator.resources.items()
    }
    coordinator._paths_by_group = {PollGroup.FAST: paths}
    coordinator._next_update = {PollGroup.FAST: 0.0}
    original = coordinator.data[paths[-1]]

    async def read(gateway, requested):
        if paths[30] in requested:
            if failure == "service":
                raise ServiceUnavailable()
            if failure == "rate_limit":
                raise RateLimited(60)
            return tuple(BatchItemResult(gateway, path, 503) for path in requested)
        return tuple(_success(path, 2.0) for path in requested)

    client.get_resources_bulk.side_effect = read
    client.get_resource.side_effect = ServiceUnavailable()
    coordinator.data = await coordinator._async_update_data()
    deferred = coordinator.data[paths[-1]]
    assert not deferred.available
    assert deferred.freshness is Freshness.STALE
    assert deferred.resource.value == 1.0
    assert deferred.last_success == original.last_success
    assert deferred.last_attempt == original.last_attempt
    assert deferred.consecutive_failures == original.consecutive_failures
    assert coordinator.capability_metrics(paths[-1])["attempts_total"] == 0
    assert coordinator._deferred_poll_paths == paths[60:]

    coordinator._cloud_backoff_until = 0
    client.get_resources_bulk.reset_mock()
    coordinator.data = await coordinator._async_update_data()
    assert client.get_resources_bulk.await_args_list[0].args[1][0] == paths[-1]
    assert coordinator.data[paths[-1]].available
    assert coordinator.data[paths[-1]].resource.value == 2.0
    assert all(
        len(call.args[1]) <= 30 for call in client.get_resources_bulk.await_args_list
    )


@pytest.mark.parametrize("status", [403, 404, 406, 503])
async def test_local_path_errors_do_not_accelerate_control_polling(hass, status):
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    paths = tuple(f"/heatingCircuits/hc{index}/operationMode" for index in (1, 2))
    coordinator.resources = {path: _resource(path, 1.0) for path in paths}
    coordinator.data = {
        path: _snapshot(resource) for path, resource in coordinator.resources.items()
    }
    coordinator._paths_by_group = {PollGroup.CONTROL: paths}
    coordinator._next_update = {group: 0.0 for group in APP_READ_PLAN.intervals}
    client.get_resources_bulk.return_value = (
        _success(paths[0], 2.0),
        BatchItemResult("gateway-one", paths[1], status),
    )
    client.get_resource.side_effect = ServiceUnavailable()
    await coordinator._async_update_data()
    assert coordinator._next_update[PollGroup.CONTROL] >= (
        monotonic() + APP_READ_PLAN.intervals[PollGroup.CONTROL].total_seconds() - 1
    )
    await coordinator._async_update_data()
    client.get_resources_bulk.assert_awaited_once()


async def test_partial_poll_advances_completed_groups_only(hass: HomeAssistant):
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    fast = tuple(f"/heatSources/value{index}" for index in range(30))
    control = "/heatingCircuits/hc1/operationMode"
    energy = "/heatSources/emon/totalConsumption"
    resources = {path: _resource(path, 1.0) for path in (*fast, control, energy)}
    coordinator.resources = resources
    coordinator.data = {path: _snapshot(value) for path, value in resources.items()}
    coordinator._paths_by_group = {
        PollGroup.FAST: fast,
        PollGroup.CONTROL: (control,),
        PollGroup.ENERGY: (energy,),
    }
    coordinator._next_update = {group: 0.0 for group in APP_READ_PLAN.intervals}
    client.get_resources_bulk.side_effect = [
        tuple(_success(path, 2.0) for path in fast),
        ServiceUnavailable(),
    ]
    await coordinator._async_update_data()
    assert coordinator._next_update[PollGroup.FAST] > monotonic()
    assert coordinator._next_update[PollGroup.CONTROL] == 0
    assert coordinator._next_update[PollGroup.ENERGY] == 0


async def test_rate_limit_starts_bounded_no_request_backoff(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    path = "/heatSources/actualModulation"
    coordinator = _coordinator(hass, client)
    coordinator.resources = {path: _resource(path, 1.0)}
    coordinator.data = {path: _snapshot(coordinator.resources[path])}
    coordinator._paths_by_group = {PollGroup.FAST: (path,)}
    coordinator._next_update = {PollGroup.FAST: 0.0}
    client.get_resources_bulk.side_effect = RateLimited(120)

    with pytest.raises(UpdateFailed, match="no usable resources"):
        await coordinator._async_update_data()
    with pytest.raises(UpdateFailed, match="rate-limit pause"):
        await coordinator._async_update_data()

    assert client.get_resources_bulk.await_count == 1


async def test_bulk_item_rate_limit_stops_chunks_and_starts_backoff(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    paths = tuple(f"/heatSources/value{index}" for index in range(31))
    coordinator.resources = {path: Resource(path=path) for path in paths}
    coordinator.data = {path: _snapshot(Resource(path=path)) for path in paths}
    coordinator._paths_by_group = {PollGroup.FAST: paths}
    coordinator._next_update = {PollGroup.FAST: 0.0}
    client.get_resources_bulk.return_value = (
        BatchItemResult("gateway-one", paths[0], 429),
    )

    with pytest.raises(UpdateFailed, match="no usable resources"):
        await coordinator._async_update_data()

    assert client.get_resources_bulk.await_count == 1
    assert coordinator._cloud_backoff_until > monotonic()
    assert coordinator.diagnostics_summary()["rate_limit_events"] == 1


async def test_bulk_item_server_failure_marks_the_poll_failed(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    path = "/notifications"
    coordinator.resources = {path: Resource(path=path)}
    coordinator.data = {path: _snapshot(Resource(path=path))}
    coordinator._paths_by_group = {PollGroup.NOTIFICATIONS: (path,)}
    coordinator._next_update = {PollGroup.NOTIFICATIONS: 0.0}
    client.get_resources_bulk.return_value = (
        BatchItemResult("gateway-one", path, 503),
    )
    client.get_resource.side_effect = ServiceUnavailable(503)

    with pytest.raises(UpdateFailed, match="no usable resources"):
        await coordinator._async_update_data()

    client.get_resource.assert_awaited_once_with(
        "gateway-one", path, fallback_reason="item_5xx"
    )

    assert coordinator._gateway_failure_count == 1
    assert coordinator.faults.diagnostics()["resource_results"] == {path: "503"}


async def test_not_found_resource_recovers_at_next_group_poll_without_blocking_others(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    missing = "/heatSources/missing"
    healthy = "/heatSources/actualModulation"
    coordinator = _coordinator(hass, client)
    coordinator.resources = {
        missing: _resource(missing, 1.0),
        healthy: _resource(healthy, 2.0),
    }
    coordinator.data = {
        path: _snapshot(resource) for path, resource in coordinator.resources.items()
    }
    coordinator._paths_by_group = {PollGroup.FAST: (missing, healthy)}
    coordinator._next_update = {PollGroup.FAST: 0.0}
    client.get_resources_bulk.side_effect = (
        (
            BatchItemResult(
                "gateway-one",
                missing,
                404,
                error=ResourceNotFound(missing, 404),
            ),
            _success(healthy, 3.0),
        ),
        (_success(missing, 5.0), _success(healthy, 4.0)),
    )

    coordinator.data = await coordinator._async_update_data()
    assert not coordinator.data[missing].available
    assert coordinator.data[missing].freshness is Freshness.STALE
    assert coordinator.data[missing].resource.value == 1.0
    assert missing not in coordinator._negative_until
    assert coordinator._next_update[PollGroup.FAST] > monotonic()
    await coordinator._async_update_data()
    client.get_resources_bulk.assert_awaited_once()
    coordinator._next_update[PollGroup.FAST] = 0.0
    result = await coordinator._async_update_data()

    assert client.get_resources_bulk.await_args.args[1] == (missing, healthy)
    assert result[missing].resource.value == 5.0
    assert result[missing].available
    assert result[missing].freshness is Freshness.FRESH
    assert result[missing].consecutive_failures == 0
    assert result[healthy].resource.value == 4.0
    client.get_resource.assert_not_awaited()


async def test_repeated_forbidden_and_gateway_timeout_pause_resources(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    forbidden = "/heatSources/forbidden"
    timeout = "/heatSources/timeout"
    coordinator = _coordinator(hass, client)
    coordinator.resources = {
        forbidden: _resource(forbidden, 1.0),
        timeout: _resource(timeout, 2.0),
    }
    coordinator.data = {
        path: _snapshot(resource) for path, resource in coordinator.resources.items()
    }
    coordinator._paths_by_group = {PollGroup.SLOW: (forbidden, timeout)}
    coordinator._next_update = {PollGroup.SLOW: 0.0}
    client.get_resources_bulk.return_value = (
        BatchItemResult(
            "gateway-one",
            forbidden,
            403,
            error=ResourceForbidden(forbidden, 403),
        ),
        BatchItemResult(
            "gateway-one",
            timeout,
            504,
            error=ResourceError(timeout, 504),
        ),
    )

    for _ in range(FORBIDDEN_PAUSE_THRESHOLD):
        coordinator._next_update[PollGroup.SLOW] = 0.0
        coordinator.data = await coordinator._async_update_data()
        coordinator._negative_until.pop(timeout, None)

    assert forbidden in coordinator._negative_until
    assert timeout not in coordinator._negative_until


async def test_batch_failure_uses_bounded_core_fallback(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    path = "/heatSources/actualSupplyTemperature"
    coordinator = _coordinator(hass, client)
    coordinator.resources = {path: _resource(path, 20.0)}
    coordinator.data = {path: _snapshot(coordinator.resources[path])}
    coordinator._paths_by_group = {PollGroup.FAST: (path,)}
    coordinator._next_update = {PollGroup.FAST: 0.0}
    client.get_resources_bulk.side_effect = ServiceUnavailable()
    client.get_resource.return_value = _resource(path, 21.5)

    result = await coordinator._async_update_data()

    assert client.get_resource.await_count == 1
    assert result[path].resource.value == 21.5
    assert result[path].source is SnapshotSource.FALLBACK
    assert result[path].freshness is Freshness.FRESH
    assert coordinator.capability_metrics(path) == {
        "attempts_total": 2,
        "successful": 1,
        "failed": 1,
        "success_rate_percent": 50.0,
        "results": {"service_unavailable": 1, "success": 1},
        "attempts_by_source": {"batch": 1, "fallback": 1},
        "last_result": "success",
    }


async def test_bulk_failure_marks_unrecovered_paths_stale(hass: HomeAssistant) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    core = "/heatSources/actualSupplyTemperature"
    other = "/heatSources/noncritical"
    coordinator.resources = {path: _resource(path, 20.0) for path in (core, other)}
    coordinator.data = {
        path: _snapshot(item) for path, item in coordinator.resources.items()
    }
    coordinator._paths_by_group = {PollGroup.FAST: (core, other)}
    client.get_resources_bulk.side_effect = ServiceUnavailable()
    client.get_resource.return_value = _resource(core, 21.0)
    result = await coordinator._async_update_data()
    assert result[core].available
    assert not result[other].available
    assert result[other].freshness is Freshness.STALE
    assert result[other].resource.value == 20.0
    assert result[other].consecutive_failures == 1


async def test_bulk_rate_limit_stops_fallback(hass: HomeAssistant) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    path = "/heatSources/actualSupplyTemperature"
    coordinator.resources = {path: _resource(path, 20.0)}
    coordinator.data = {path: _snapshot(coordinator.resources[path])}
    coordinator._paths_by_group = {PollGroup.FAST: (path,)}
    client.get_resources_bulk.return_value = (
        BatchItemResult("gateway-one", path, 503, error=ServiceUnavailable()),
        BatchItemResult("gateway-one", "/notifications", 429),
    )
    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()
    client.get_resource.assert_not_awaited()


def test_unavailable_resource_log_redacts_device_identifier(
    hass: HomeAssistant, caplog
) -> None:
    import logging

    coordinator = _coordinator(hass, AsyncMock())
    path = "/devices/private-device-123/errors"
    with caplog.at_level(logging.DEBUG):
        coordinator._apply_results(
            {},
            (BatchItemResult("gateway-one", path, 404),),
            attempted_at=datetime.now(UTC),
            now_monotonic=monotonic(),
            source=SnapshotSource.BATCH,
        )
    assert "PointT resource unavailable" in caplog.text
    assert "private-device-123" not in caplog.text


async def test_fully_failed_poll_cannot_revive_snapshots_during_pause(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    path = "/heatSources/actualSupplyTemperature"
    resource = _resource(path, 20.0)
    coordinator.resources = {path: resource}
    coordinator.data = {path: _snapshot(resource)}
    coordinator._paths_by_group = {PollGroup.FAST: (path,)}
    client.get_resources_bulk.return_value = (
        BatchItemResult("gateway-one", path, 504, error=ResourceError(path, 504)),
    )
    client.get_resource.side_effect = ServiceUnavailable()
    await coordinator.async_refresh()
    assert not coordinator.last_update_success
    assert coordinator.data[path].freshness is Freshness.STALE
    await coordinator.async_refresh()
    assert not coordinator.data[path].available
    assert coordinator.data[path].resource.value == 20.0
    client.get_resources_bulk.assert_awaited_once()


async def test_repeated_gateway_failure_opens_circuit_breaker(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    path = "/heatSources/noncritical"
    coordinator = _coordinator(hass, client)
    coordinator.resources = {path: _resource(path, 1.0)}
    coordinator.data = {path: _snapshot(coordinator.resources[path])}
    coordinator._paths_by_group = {PollGroup.SLOW: (path,)}
    coordinator._next_update = {PollGroup.SLOW: 0.0}
    client.get_resources_bulk.side_effect = ServiceUnavailable()

    for _ in range(APP_READ_PLAN.circuit_failures):
        with pytest.raises(UpdateFailed, match="no usable resources"):
            await coordinator._async_update_data()

    with pytest.raises(UpdateFailed, match="protection pause"):
        await coordinator._async_update_data()

    assert client.get_resources_bulk.await_count == APP_READ_PLAN.circuit_failures


async def test_poll_auth_failure_and_empty_due_cycle(hass: HomeAssistant) -> None:
    client = AsyncMock()
    path = "/heatSources/actualModulation"
    coordinator = _coordinator(hass, client)
    coordinator.resources = {path: _resource(path, 1.0)}
    coordinator.data = {path: _snapshot(coordinator.resources[path])}
    coordinator._paths_by_group = {PollGroup.FAST: (path,)}
    coordinator._next_update = {PollGroup.FAST: 0.0}
    client.get_resources_bulk.side_effect = AuthenticationError("expired")

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_update_data()

    coordinator._paths_by_group = {}
    coordinator._next_update = {PollGroup.FAST: 0.0}
    assert await coordinator._async_update_data() == coordinator.data


async def test_fallback_maps_scoped_errors_and_stops_on_rate_limit(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    paths = (
        "/heatSources/actualSupplyTemperature",
        "/heatSources/returnTemperature",
        "/heatSources/actualModulation",
    )
    client.get_resource.side_effect = (
        ResourceNotFound(paths[0], 404),
        ServiceUnavailable(503),  # an HTTP answer; no status = no connection
        RateLimited(90),
    )

    results = await coordinator._async_core_fallback(paths)

    assert len(results) == 1
    assert results[0].status == 404
    assert coordinator._cloud_backoff_until > 0


async def test_fallback_auth_failure_requests_reauthentication(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    client.get_resource.side_effect = AuthenticationError("expired")

    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_core_fallback(
            ("/heatSources/actualSupplyTemperature",)
        )


def test_expired_negative_pause_and_unknown_result_are_safe(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    coordinator._negative_until["/expired"] = 1.0

    assert not coordinator._resource_is_paused("/expired", 2.0)
    assert "/expired" not in coordinator._negative_until
    assert (
        coordinator._apply_results(
            {},
            (BatchItemResult("gateway-one", "/unknown", None),),
            attempted_at=datetime.now(UTC),
            now_monotonic=2.0,
            source=SnapshotSource.BATCH,
        )
        == 0
    )


async def test_manual_setpoint_recovery_queued_after_confirmed_mode_write(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    mode_path = "/heatingCircuits/hc1/operationMode"
    target_path = "/heatingCircuits/hc1/manualRoomSetpoint"
    metadata = ResourceMetadata(
        resource_type="stringValue", allowed_values=("auto", "manual"), writable=True
    )
    old_mode = Resource(path=mode_path, value="auto", has_value=True, metadata=metadata)
    new_mode = Resource(
        path=mode_path, value="manual", has_value=True, metadata=metadata
    )
    target = _resource(target_path, 20.0)
    coordinator.data = {
        mode_path: _snapshot(old_mode),
        target_path: ResourceSnapshot(
            target, False, datetime.now(UTC), freshness=Freshness.STALE
        ),
    }
    coordinator.last_update_success = True
    coordinator._write_service = AsyncMock()
    # D25: the deadline reads the (synchronous) read-back schedule.
    coordinator._write_service.read_back_delays = Mock(return_value=())
    coordinator._write_service.async_write_enum.return_value = WriteResult(
        WriteRequest("gateway-one", mode_path, "manual"), new_mode
    )
    with patch.object(coordinator, "_queue_manual_setpoint_recovery") as queue:
        await coordinator.async_write_control(
            mode_path, "manual", HEATING_CIRCUIT_OPERATION_MODE_POLICY
        )
    queue.assert_called_once_with(mode_path, coordinator.data)


async def test_manual_setpoint_recovery_reads_only_missing_target(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    mode_path = "/heatingCircuits/hc1/operationMode"
    target_path = "/heatingCircuits/hc1/manualRoomSetpoint"
    mode = Resource(path=mode_path, value="manual", has_value=True)
    target = _resource(target_path, 21.0)
    coordinator.data = {
        mode_path: _snapshot(mode),
        target_path: ResourceSnapshot(
            target, False, datetime.now(UTC), freshness=Freshness.STALE
        ),
    }
    coordinator.last_update_success = True
    client.get_resources_bulk.return_value = (_success(target_path, 22.0),)
    with patch(
        "custom_components.bosch_buderus_heating.coordinator.asyncio.sleep",
        AsyncMock(),
    ):
        coordinator._queue_manual_setpoint_recovery(mode_path, coordinator.data)
        await coordinator._manual_setpoint_tasks[target_path]
    client.get_resources_bulk.assert_awaited_once_with(
        "gateway-one", (target_path,), retryable=False
    )
    assert coordinator.data[target_path].available
    assert coordinator.data[target_path].resource.value == 22.0


async def test_manual_setpoint_recovery_stops_in_auto_mode(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    mode_path = "/heatingCircuits/hc1/operationMode"
    target_path = "/heatingCircuits/hc1/manualRoomSetpoint"
    mode = Resource(path=mode_path, value="auto", has_value=True)
    target = _resource(target_path, 21.0)
    coordinator.data = {
        mode_path: _snapshot(mode),
        target_path: ResourceSnapshot(
            target, False, datetime.now(UTC), freshness=Freshness.STALE
        ),
    }
    with patch(
        "custom_components.bosch_buderus_heating.coordinator.asyncio.sleep",
        AsyncMock(),
    ):
        await coordinator._async_recover_manual_setpoint(mode_path, target_path)
    client.get_resources_bulk.assert_not_awaited()


async def test_manual_setpoint_recovery_queued_after_polled_mode_change(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    mode_path = "/heatingCircuits/hc1/operationMode"
    target_path = "/heatingCircuits/hc1/manualRoomSetpoint"
    old_mode = Resource(path=mode_path, value="auto", has_value=True)
    new_mode = Resource(path=mode_path, value="manual", has_value=True)
    target = _resource(target_path, 21.0)
    snapshots = {
        mode_path: _snapshot(old_mode),
        target_path: ResourceSnapshot(
            target, False, datetime.now(UTC), freshness=Freshness.STALE
        ),
    }
    with patch.object(coordinator, "_queue_manual_setpoint_recovery") as queue:
        coordinator._apply_results(
            snapshots,
            (BatchItemResult("gateway-one", mode_path, 200, resource=new_mode),),
            attempted_at=datetime.now(UTC),
            now_monotonic=monotonic(),
            source=SnapshotSource.BATCH,
        )
    queue.assert_called_once_with(mode_path, snapshots)


async def test_manual_setpoint_404_queues_recovery_when_mode_already_manual(
    hass: HomeAssistant,
) -> None:
    coordinator = _coordinator(hass, AsyncMock())
    mode_path = "/heatingCircuits/hc1/operationMode"
    target_path = "/heatingCircuits/hc1/manualRoomSetpoint"
    mode = Resource(path=mode_path, value="manual", has_value=True)
    target = _resource(target_path, 20.0)
    snapshots = {
        mode_path: _snapshot(mode),
        target_path: _snapshot(target),
    }
    with patch.object(coordinator, "_queue_manual_setpoint_recovery") as queue:
        coordinator._apply_results(
            snapshots,
            (
                BatchItemResult(
                    "gateway-one",
                    target_path,
                    404,
                    error=ResourceNotFound(target_path, 404),
                ),
            ),
            attempted_at=datetime.now(UTC),
            now_monotonic=monotonic(),
            source=SnapshotSource.BATCH,
        )
    assert not snapshots[target_path].available
    queue.assert_called_once_with(mode_path, snapshots)


async def test_missing_manual_setpoint_can_be_recovered_and_polled(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    mode_path = "/heatingCircuits/hc1/operationMode"
    target_path = "/heatingCircuits/hc1/manualRoomSetpoint"
    mode = Resource(path=mode_path, value="manual", has_value=True)
    coordinator.data = {mode_path: _snapshot(mode)}
    coordinator.resources = {mode_path: mode}
    coordinator._paths_by_group = {PollGroup.CONTROL: (mode_path,)}
    coordinator.last_update_success = True

    with patch(
        "custom_components.bosch_buderus_heating.coordinator.asyncio.sleep",
        AsyncMock(),
    ):
        metadata = ResourceMetadata(
            resource_type="floatValue",
            unit="C",
            minimum=5.0,
            maximum=30.0,
            writable=True,
        )
        recovered = Resource(
            path=target_path, value=21.0, has_value=True, metadata=metadata
        )
        client.get_resources_bulk.return_value = (
            BatchItemResult("gateway-one", target_path, 200, resource=recovered),
        )
        coordinator._queue_manual_setpoint_recovery(mode_path, coordinator.data)
        await coordinator._manual_setpoint_tasks[target_path]

    assert coordinator.data[target_path].resource is recovered
    assert coordinator.data[target_path].available
    assert target_path in coordinator._paths_by_group[PollGroup.CONTROL]
    client.get_resources_bulk.assert_awaited_once_with(
        "gateway-one", (target_path,), retryable=False
    )


async def test_missing_manual_setpoint_initial_404_does_not_block_retry(
    hass: HomeAssistant,
) -> None:
    client = AsyncMock()
    coordinator = _coordinator(hass, client)
    mode_path = "/heatingCircuits/hc1/operationMode"
    target_path = "/heatingCircuits/hc1/manualRoomSetpoint"
    mode = Resource(path=mode_path, value="manual", has_value=True)
    coordinator.data = {mode_path: _snapshot(mode)}
    coordinator.last_update_success = True
    metadata = ResourceMetadata(
        resource_type="floatValue",
        unit="C",
        minimum=5.0,
        maximum=30.0,
        writable=True,
    )
    recovered = Resource(
        path=target_path, value=21.0, has_value=True, metadata=metadata
    )
    client.get_resources_bulk.side_effect = [
        (BatchItemResult("gateway-one", target_path, 404),),
        (BatchItemResult("gateway-one", target_path, 200, resource=recovered),),
    ]
    with patch(
        "custom_components.bosch_buderus_heating.coordinator.asyncio.sleep",
        AsyncMock(),
    ):
        coordinator._queue_manual_setpoint_recovery(mode_path, coordinator.data)
        await coordinator._manual_setpoint_tasks[target_path]

    assert client.get_resources_bulk.await_count == 2
    assert target_path not in coordinator._negative_until
    assert coordinator.data[target_path].available
