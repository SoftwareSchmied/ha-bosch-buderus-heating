"""X120: a cloud cycle without news notifies only the clock listeners."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.binary_sensor import (
    BoschBuderusCircuitHolidayBinarySensor,
    BoschBuderusHolidayActiveBinarySensor,
)
from custom_components.bosch_buderus_heating.calendar import (
    BoschBuderusHolidayCalendar,
)
from custom_components.bosch_buderus_heating.const import DOMAIN, PollingProfile
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.derived_defrost import DefrostMonitor
from custom_components.bosch_buderus_heating.derived_store import derived_store
from custom_components.bosch_buderus_heating.dhw_charge import DhwChargeMonitor
from custom_components.bosch_buderus_heating.holidays import HOLIDAY_LIST_PATH
from custom_components.bosch_buderus_heating.icom_plant import IcomTreeClient
from custom_components.bosch_buderus_heating.performance_sensors import (
    CurrentCopSensor,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    PointTClient,
    RequestMetrics,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from custom_components.bosch_buderus_heating.rrc_dhw_entities import (
    RrcDhwSensor,
    RrcDhwSensorDescription,
)
from custom_components.bosch_buderus_heating.rrc_event_calendar import (
    RrcEventCalendar,
)
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusNextHolidaySensor,
)
from custom_components.bosch_buderus_heating.update_gate import follow_clock
from custom_components.bosch_buderus_heating.variable_tariff_entities import (
    OptimisedHourBinarySensor,
)
from tests.ha_test_helpers import MockConfigEntry

PATH = "/heatingCircuits/hc1/actualSupplyTemperature"
_MONOTONIC = "custom_components.bosch_buderus_heating.coordinator.monotonic"


def _resource(value: float = 30.0) -> Resource:
    return Resource(
        PATH,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
    )


def _coordinator(
    hass: HomeAssistant, *, counted: bool = True
) -> tuple[BoschBuderusDataUpdateCoordinator, AsyncMock]:
    """A cloud-friendly coordinator whose one reading is read every 2 min."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.requests_sent = 0 if counted else None

    async def bulk(*_args: object, **_kwargs: object) -> tuple[BatchItemResult, ...]:
        if counted:
            client.requests_sent += 1
        return (BatchItemResult("gw0", PATH, 200, _resource()),)

    client.get_resources_bulk.side_effect = bulk
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("gw0"), entry, PollingProfile.CLOUD_FRIENDLY
    )
    coordinator.resources = {PATH: _resource()}
    coordinator.data = {PATH: ResourceSnapshot(_resource(), True, datetime.now(UTC))}
    coordinator._paths_by_group = {PollGroup.FAST: (PATH,)}
    coordinator._next_update = {group: 0.0 for group in coordinator._poll_intervals}
    return coordinator, client


class _Passes:
    """Counts the calls of an ordinary and of a clock listener."""

    def __init__(self, coordinator: BoschBuderusDataUpdateCoordinator) -> None:
        self.all = 0
        self.clock = 0
        self._remove = (
            coordinator.async_add_listener(self._all),
            coordinator.async_add_clock_listener(self._clock),
        )

    def _all(self) -> None:
        self.all += 1

    def _clock(self) -> None:
        self.clock += 1

    def close(self) -> None:
        for remove in self._remove:
            remove()


async def _refreshed(
    coordinator: BoschBuderusDataUpdateCoordinator, clock: list[float]
) -> None:
    """One cycle the way Home Assistant runs it, at ``clock``."""
    with patch(_MONOTONIC, side_effect=lambda: clock[0]):
        await coordinator.async_refresh()


async def test_a_cycle_without_news_notifies_only_the_clock_listeners(
    hass: HomeAssistant,
) -> None:
    coordinator, client = _coordinator(hass)
    passes = _Passes(coordinator)
    clock = [1000.0]

    await _refreshed(coordinator, clock)  # due: one request, every listener
    assert client.get_resources_bulk.await_count == 1
    assert (passes.all, passes.clock) == (1, 0)
    assert coordinator.always_update

    clock[0] += 60  # nothing due in the cloud-friendly profile
    await _refreshed(coordinator, clock)
    assert client.get_resources_bulk.await_count == 1
    assert coordinator.last_update_success
    assert (passes.all, passes.clock) == (1, 1)
    assert not coordinator.always_update

    clock[0] += 60  # due again: every listener, the clock ones once
    await _refreshed(coordinator, clock)
    assert client.get_resources_bulk.await_count == 2
    assert (passes.all, passes.clock) == (2, 1)
    assert coordinator.always_update

    # A pass of another source (a timer, local readings) reaches everyone.
    coordinator.async_update_listeners()
    assert (passes.all, passes.clock) == (3, 1)
    passes.close()
    await coordinator.async_shutdown()


@pytest.mark.parametrize("change", ["request", "reading", "cloud", "zones"])
async def test_a_cycle_with_news_notifies_every_listener(
    hass: HomeAssistant, change: str
) -> None:
    """A request (also of another gateway of the account), a new reading, an
    unusable cloud or new holiday time zones: every listener, as before."""
    coordinator, client = _coordinator(hass)
    passes = _Passes(coordinator)
    clock = [1000.0]
    await _refreshed(coordinator, clock)
    assert (passes.all, passes.clock) == (1, 0)

    async def news(snapshots: dict[str, ResourceSnapshot]) -> None:
        if change == "request":
            client.requests_sent += 1
        elif change == "reading":
            snapshots[PATH] = replace(snapshots[PATH], resource=_resource(31.0))
        elif change == "zones":
            coordinator.holiday_timezones = {"Europe/Berlin": UTC}

    coordinator._async_note_icom_holiday_marker = news  # type: ignore[method-assign]
    if change == "cloud":
        coordinator._cloud_down = Mock(  # type: ignore[method-assign]
            return_value=("protection_pause", None)
        )
    clock[0] += 60
    await _refreshed(coordinator, clock)

    assert client.get_resources_bulk.await_count == 1  # nothing was due
    assert (passes.all, passes.clock) == (2, 0)
    assert coordinator.always_update
    passes.close()
    await coordinator.async_shutdown()


async def test_a_client_that_counts_no_requests_notifies_every_listener(
    hass: HomeAssistant,
) -> None:
    """An iCom plant reads through its gateway: nothing tells the cycle that
    no request went out, so every cycle notifies everyone as before."""
    coordinator, _client = _coordinator(hass, counted=False)
    passes = _Passes(coordinator)
    clock = [1000.0]
    await _refreshed(coordinator, clock)
    clock[0] += 60
    await _refreshed(coordinator, clock)

    assert (passes.all, passes.clock) == (2, 0)
    passes.close()
    await coordinator.async_shutdown()


async def test_a_failed_cycle_and_the_idle_one_after_it_stay_as_before(
    hass: HomeAssistant,
) -> None:
    coordinator, client = _coordinator(hass)
    passes = _Passes(coordinator)
    clock = [1000.0]
    await _refreshed(coordinator, clock)
    client.get_resources_bulk.side_effect = TimeoutError
    clock[0] += 120
    await _refreshed(coordinator, clock)
    assert not coordinator.last_update_success
    assert (passes.all, passes.clock) == (2, 0)  # Home Assistant: failed

    clock[0] += 60  # nothing due after the failure: still failed, no pass
    await _refreshed(coordinator, clock)
    assert not coordinator.last_update_success
    assert (passes.all, passes.clock) == (2, 0)
    passes.close()
    await coordinator.async_shutdown()


async def test_a_removed_clock_listener_is_not_called(hass: HomeAssistant) -> None:
    coordinator, _client = _coordinator(hass)
    called = Mock()
    remove = follow_clock(coordinator, called)
    coordinator._clock_only = True
    coordinator.async_update_listeners()
    remove()
    remove()  # twice does no harm
    coordinator.async_update_listeners()
    coordinator._clock_only = False
    assert called.call_count == 1
    # Without such cycles (a test double, another coordinator): nothing.
    follow_clock(SimpleNamespace(), called)()
    await coordinator.async_shutdown()


def test_the_cloud_client_counts_its_requests_the_icom_one_does_not() -> None:
    metrics = RequestMetrics()
    client = PointTClient(Mock(), "token", metrics=metrics)
    assert client.requests_sent == 0
    metrics.requests_total = 7
    assert client.requests_sent == 7
    icom = IcomTreeClient.__new__(IcomTreeClient)
    assert icom.requests_sent is None


async def test_the_next_holiday_follows_the_clock_in_a_cycle_without_news(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """A holiday starts while nothing is due: shown at once, not with the
    next request."""
    await hass.config.async_set_time_zone("UTC")
    freezer.move_to("2026-08-01 07:59:00+00:00")
    coordinator, client = _coordinator(hass)
    row = {
        "id": 1,
        "startDate": "2026-08-01T08:00:00",
        "endDate": "2026-08-31T00:00:00",
        "heatingMode": "OFF",
        "dhwMode": "OFF",
        "assignedTo": ["hc1"],
    }
    period = Resource(path=HOLIDAY_LIST_PATH, value=[row], has_value=True)
    coordinator.resources[HOLIDAY_LIST_PATH] = period
    coordinator.data = {
        **(coordinator.data or {}),
        HOLIDAY_LIST_PATH: ResourceSnapshot(period, True, datetime.now(UTC)),
    }
    sensor = BoschBuderusNextHolidaySensor(coordinator)
    sensor.hass = hass
    sensor.entity_id = "sensor.next_holiday"
    sensor.async_write_ha_state = Mock()  # type: ignore[method-assign]
    passes = _Passes(coordinator)

    await coordinator.async_refresh()  # due: the reading is read
    await sensor.async_added_to_hass()
    assert sensor.extra_state_attributes["active"] is False
    written = sensor.async_write_ha_state.call_count

    freezer.tick(timedelta(seconds=90))  # 08:00:30, nothing due
    await coordinator.async_refresh()
    assert client.get_resources_bulk.await_count == 1
    assert passes.all == 1
    assert sensor.async_write_ha_state.call_count == written + 1
    assert sensor.extra_state_attributes["active"] is True

    sensor._call_on_remove_callbacks()
    assert _added(coordinator) == 1  # only the counting one is left
    passes.close()
    assert _added(coordinator) == 0
    await coordinator.async_shutdown()


def _added(coordinator: BoschBuderusDataUpdateCoordinator) -> int:
    return len(coordinator._clock_listeners)


@pytest.mark.parametrize(
    "build",
    [
        BoschBuderusHolidayActiveBinarySensor,
        lambda coordinator: BoschBuderusCircuitHolidayBinarySensor(coordinator, "hc1"),
        BoschBuderusNextHolidaySensor,
        BoschBuderusHolidayCalendar,
        RrcEventCalendar,
        OptimisedHourBinarySensor,
        CurrentCopSensor,
    ],
)
async def test_the_entities_that_follow_the_clock_listen_until_removed(
    hass: HomeAssistant, build
) -> None:
    coordinator, _client = _coordinator(hass)
    entity = build(coordinator)
    entity.hass = hass
    with patch.object(
        type(entity), "_async_resolve_timezone", AsyncMock(), create=True
    ):
        await entity.async_added_to_hass()
    assert _added(coordinator) == 1
    entity._call_on_remove_callbacks()
    assert _added(coordinator) == 0
    await coordinator.async_shutdown()


@pytest.mark.parametrize(("role", "listeners"), [("level", 1), ("result", 0)])
async def test_only_the_level_of_a_hot_water_program_follows_the_clock(
    hass: HomeAssistant, role: str, listeners: int
) -> None:
    coordinator, _client = _coordinator(hass)
    path = (
        "/dhwCircuits/dhw1/programs/pg1/week"
        if role == "level"
        else "/dhwCircuits/dhw1/thermalDisinfect/lastResult"
    )
    entity = RrcDhwSensor(
        coordinator,
        RrcDhwSensorDescription(key=role, resource_path=path, role=role),
    )
    entity.hass = hass
    await entity.async_added_to_hass()
    assert _added(coordinator) == listeners
    entity._call_on_remove_callbacks()
    assert _added(coordinator) == 0
    await coordinator.async_shutdown()


@pytest.mark.parametrize("kind", ["defrost", "charge"])
async def test_the_time_window_monitors_follow_the_clock(
    hass: HomeAssistant, kind: str
) -> None:
    coordinator, _client = _coordinator(hass)
    kind_of = DefrostMonitor if kind == "defrost" else DhwChargeMonitor
    releases: list = []
    lifecycle = SimpleNamespace(async_on_unload=releases.append)
    with patch.object(kind_of, "update") as update:
        monitor = (
            DefrostMonitor(coordinator, derived_store(hass))
            if kind == "defrost"
            else DhwChargeMonitor(coordinator)
        )
        monitor.subscribe(lifecycle)  # type: ignore[arg-type]
        monitor.subscribe(lifecycle)  # type: ignore[arg-type]
        assert _added(coordinator) == 1
        # A cycle without news reaches the monitor through its clock listener.
        coordinator._clock_only = True
        coordinator.async_update_listeners()
        coordinator._clock_only = False
        assert update.call_count == 1
    releases[0]()
    assert _added(coordinator) == 1  # still used by the other platform
    releases[1]()
    assert _added(coordinator) == 0
    await coordinator.async_shutdown()
