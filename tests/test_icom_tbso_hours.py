"""The optimised hours of the tariff optimisation of an iCom heat pump (P11.5).

The tariff readings follow ``fixtures/contracts/icom/tbso.json``; the answer
of the tariff service is constructed (``fixtures/contracts/icom/tbso-hours.json``,
synthetic: hours like a recording, no prices). Every request runs through a
real coordinator cycle (``async_refresh``) with a client that answers or
fails. Nothing here confirms behaviour on a real installation or that the
cloud access answers this path at all.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from homeassistant.const import EntityCategory
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import tbso_hours
from custom_components.bosch_buderus_heating.circuit_control_writes import (
    circuit_control_diagnostics,
)
from custom_components.bosch_buderus_heating.plant_detection import PlantResult
from custom_components.bosch_buderus_heating.pointt import (
    AccessTokenRejected,
    Gateway,
    InvalidPayload,
    PointTClient,
    RateLimited,
    RequestTimeout,
    ResourceError,
    ResourceForbidden,
    ResourceNotFound,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.models import BatchItemResult
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.variable_tariff import (
    ICOM_TARIFF_PATHS,
    TARIFF_ENABLE_PATH,
    TARIFF_ID_PATH,
)
from custom_components.bosch_buderus_heating.variable_tariff_entities import (
    OptimisedHourBinarySensor,
    track_optimised_hour_sensor,
)
from tests.circuit_control_helpers import coordinator_for, variant
from tests.test_pointt_transport_and_client import serve
from tests.test_write_guards import _Lifecycle

ICOM = "icom/tbso.json"
HOURS = json.loads(
    (Path(__file__).parent / "fixtures/contracts/icom/tbso-hours.json").read_text(
        encoding="utf-8"
    )
)
# 2026-11-20 13:30 local time: hour 13 is optimised in the fixture.
NOW = datetime(2026, 11, 20, 13, 30)
OPTIMISED = [2, 3, 13, 14]


class Clock:
    """The monotonic clock of the module (retry after an hour)."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    item = Clock()
    monkeypatch.setattr(tbso_hours, "monotonic", item)
    return item


def _heat_pump(monkeypatch: pytest.MonkeyPatch, kind: str | None = "heat_pump") -> None:
    monkeypatch.setattr(
        "custom_components.bosch_buderus_heating.plant_inputs.current_plant",
        lambda _coordinator: None if kind is None else PlantResult(kind),
    )


def _plant(hass, resources=None, *, device_type: str = "icom"):
    """A coordinator whose cycle reads the two tariff paths (hourly group)."""
    readings = dict(resources if resources is not None else variant(ICOM, "on"))
    coordinator = coordinator_for(hass, readings, device_type=device_type)
    coordinator._rebuild_poll_groups()
    client = coordinator.client
    client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
        BatchItemResult(gateway, path, 200, resource=readings[path])
        for path in paths
        if path in readings
    )
    client.get_tariff_hours.return_value = HOURS["answer"]
    # F-08: the bridge way is refused here, so the resource way answers.
    client.get_tariff_bridge.side_effect = ResourceNotFound("/hcRetroBridge", 404)
    return coordinator


async def _cycle(coordinator) -> None:
    coordinator._next_update = {}
    await coordinator.async_refresh()


def _requests(coordinator) -> list[tuple]:
    return [call.args for call in coordinator.client.get_tariff_hours.await_args_list]


def _sensor(hass, coordinator) -> OptimisedHourBinarySensor:
    entity = OptimisedHourBinarySensor(coordinator)
    entity.hass = hass
    return entity


# --- the answer ---------------------------------------------------------------------


def test_the_hours_are_read_like_the_app():
    hours = tbso_hours.parse_hours(HOURS["answer"])
    assert len(hours) == 24
    assert [
        hour for hour, value in enumerate(hours) if tbso_hours.is_optimised(value)
    ] == (OPTIMISED)
    # c 0 counts 0 (whatever y says); otherwise y / c.
    assert tbso_hours.parse_hours({"recording": [{"y": 5, "c": 0}]}) == (0.0,)
    assert tbso_hours.parse_hours({"recording": [{"y": 3, "c": 3}]}) == (1.0,)
    assert tbso_hours.parse_hours({"recording": [{"y": 1, "c": 2}]}) == (0.5,)
    # At most 25 hours (the day the summer time ends); an unreadable hour
    # has no value, the others stay.
    long = {"recording": [{"y": 1, "c": 1}] * 30}
    assert len(tbso_hours.parse_hours(long)) == 25
    mixed = {"recording": [{"y": 1, "c": 1}, {"y": "x", "c": 1}, "x", {"y": 1}]}
    assert tbso_hours.parse_hours(mixed) == (1.0, None, None, None)
    for other in (None, [], "x", {"recording": None}, {"values": []}):
        assert tbso_hours.parse_hours(other) is None
    assert tbso_hours.is_optimised(None) is None
    assert tbso_hours.is_optimised(0.0) is False


# --- requests and the sensor over real cycles -----------------------------------------


async def test_one_request_a_day_and_the_current_hour(
    hass, freezer, clock, monkeypatch
):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    await _cycle(coordinator)
    assert _requests(coordinator) == [("gateway", 3, date(2026, 11, 20))]
    sensor = _sensor(hass, coordinator)
    assert sensor.available and sensor.is_on is True
    assert sensor.extra_state_attributes == {"optimised_hours": OPTIMISED}
    # The same day: no further request, also an hour later.
    clock.now += 3600
    freezer.tick(timedelta(hours=2))
    await _cycle(coordinator)
    assert len(_requests(coordinator)) == 1
    assert sensor.is_on is False  # 15:30 is not optimised
    # The next day: one request for it.
    freezer.tick(timedelta(hours=12))
    await _cycle(coordinator)
    assert _requests(coordinator)[-1] == ("gateway", 3, date(2026, 11, 21))
    assert len(_requests(coordinator)) == 2


async def test_the_hour_follows_the_gateway_clock(hass, freezer, clock, monkeypatch):
    zone = dt_util.get_default_time_zone()
    freezer.move_to(dt_util.as_utc(datetime(2026, 11, 20, 12, 30, tzinfo=zone)))
    _heat_pump(monkeypatch)
    readings = dict(variant(ICOM, "on"))
    readings["/gateway/DateTime"] = parse_resource(
        {
            "id": "/gateway/DateTime",
            "type": "stringValue",
            "value": "2026-11-20T13:30:00",
            "writeable": 0,
        }
    )
    coordinator = _plant(hass, readings)
    await _cycle(coordinator)
    # Home Assistant: 12:30 (not optimised); the gateway: 13:30 (optimised).
    assert _sensor(hass, coordinator).is_on is True
    del coordinator.data["/gateway/DateTime"]
    assert _sensor(hass, coordinator).is_on is False


def _answer(count: int, *optimised: int) -> dict:
    """A synthetic answer of ``count`` hours, ``optimised`` at these places."""
    return {
        "recording": [
            {"y": 1 if index in optimised else 0, "c": 1} for index in range(count)
        ]
    }


async def _berlin_at(hass, freezer, utc: str) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(utc)


@pytest.mark.parametrize(
    ("utc", "answer", "on", "shown"),
    [
        # The day the summer time starts has 23 hours: the fourth place is
        # 04:00 local time, the last one 23:00.
        ("2026-03-29T02:30:00+00:00", _answer(23, 3, 22), True, [4, 23]),
        ("2026-03-29T01:30:00+00:00", _answer(23, 3, 22), False, [4, 23]),
        ("2026-03-29T21:30:00+00:00", _answer(23, 3, 22), True, [4, 23]),
        # The day it ends has 25 hours: the fourth place is the second hour
        # from 02:00, the last one 23:00.
        ("2026-10-25T01:30:00+00:00", _answer(25, 3, 24), True, [2, 23]),
        ("2026-10-25T00:30:00+00:00", _answer(25, 3, 24), False, [2, 23]),
        ("2026-10-25T22:30:00+00:00", _answer(25, 3, 24), True, [2, 23]),
        # The hour that comes twice is shown once.
        ("2026-10-25T00:30:00+00:00", _answer(25, 2, 3), True, [2]),
    ],
)
async def test_the_hours_follow_the_length_of_the_day_at_the_changes(
    hass, freezer, clock, monkeypatch, utc, answer, on, shown
):
    await _berlin_at(hass, freezer, utc)
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    coordinator.client.get_tariff_hours.return_value = answer
    await _cycle(coordinator)
    sensor = _sensor(hass, coordinator)
    assert sensor.is_on is on
    assert sensor.extra_state_attributes == {"optimised_hours": shown}


@pytest.mark.parametrize(
    ("utc", "optimised", "on"),
    [
        # 24 places on a 23-hour day: before the change both readings agree.
        ("2026-03-29T00:30:00+00:00", (1,), True),
        # 04:30 is the fourth or the fifth place; they differ: no value.
        ("2026-03-29T02:30:00+00:00", (3,), None),
        ("2026-03-29T02:30:00+00:00", (4,), None),
        # Both places say the same: that value.
        ("2026-03-29T02:30:00+00:00", (3, 4), True),
        ("2026-03-29T02:30:00+00:00", (), False),
        # 24 places on a 25-hour day: the second 02:30 is unclear, the last
        # hour as well.
        ("2026-10-25T00:30:00+00:00", (2,), True),
        ("2026-10-25T01:30:00+00:00", (2,), None),
        ("2026-10-25T22:30:00+00:00", (23,), None),
    ],
)
async def test_an_unclear_hour_at_the_changes_has_no_value(
    hass, freezer, clock, monkeypatch, utc, optimised, on
):
    await _berlin_at(hass, freezer, utc)
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    coordinator.client.get_tariff_hours.return_value = _answer(24, *optimised)
    await _cycle(coordinator)
    assert _sensor(hass, coordinator).is_on is on


def test_an_hour_of_another_day_has_no_value():
    zone = dt_util.get_time_zone("Europe/Berlin")
    hours = tuple([1.0] * 24)
    day = date(2026, 11, 20)
    assert tbso_hours.optimised_at(
        hours, day, datetime(2026, 11, 20, 23, 30, tzinfo=zone), zone
    )
    for other in (datetime(2026, 11, 21, 0, 30), datetime(2026, 11, 19, 23, 30)):
        moment = other.replace(tzinfo=zone)
        assert tbso_hours.optimised_at(hours, day, moment, zone) is None


async def test_the_day_and_the_hour_come_from_the_gateway_clock(
    hass, freezer, clock, monkeypatch
):
    """Five minutes before midnight the gateway, five minutes ahead, is in
    the next day already: the hours of today say nothing about it."""
    zone = dt_util.get_default_time_zone()
    freezer.move_to(dt_util.as_utc(datetime(2026, 11, 20, 23, 55, tzinfo=zone)))
    _heat_pump(monkeypatch)
    readings = dict(variant(ICOM, "on"))
    readings["/gateway/DateTime"] = parse_resource(
        {
            "id": "/gateway/DateTime",
            "type": "stringValue",
            "value": "2026-11-21T00:00:00",
            "writeable": 0,
        }
    )
    coordinator = _plant(hass, readings)
    coordinator.client.get_tariff_hours.return_value = _answer(24, 0, 23)
    await _cycle(coordinator)
    sensor = _sensor(hass, coordinator)
    assert sensor.is_on is None and not sensor.available
    # Without the gateway clock the hour of Home Assistant counts.
    del coordinator.data["/gateway/DateTime"]
    assert sensor.is_on is True


@pytest.mark.parametrize(
    ("error", "outcome", "status", "retry"),
    [
        (AccessTokenRejected("rejected"), "sign_in_required", 401, False),
        (ResourceForbidden(tbso_hours.__name__, 403), "refused", 403, False),
        (ResourceNotFound(tbso_hours.__name__, 404), "refused", 404, False),
        (ServiceUnavailable(500), "server_error", 500, True),
        (RequestTimeout("PointT request timed out"), "no_answer", None, True),
        (InvalidPayload("not json"), "unexpected_form", None, True),
        (ResourceError("/x", 418), "error", 418, True),
    ],
)
async def test_a_failed_request_gives_no_value_and_its_code(
    hass, freezer, clock, monkeypatch, error, outcome, status, retry
):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    coordinator.client.get_tariff_hours.side_effect = error
    await _cycle(coordinator)
    assert coordinator.last_update_success  # the cycle itself is fine
    sensor = _sensor(hass, coordinator)
    assert not sensor.available and sensor.is_on is None
    report = circuit_control_diagnostics(coordinator)["optimised_hours"]
    assert {key: report[key] for key in ("outcome", "status", "hours", "attempts")} == {
        "outcome": outcome,
        "status": status,
        "hours": None,
        "attempts": 1,
    }
    assert report["routes"]["bridge"] == {"outcome": "refused", "status": 404}
    assert report["routes"]["resource"] == {"outcome": outcome, "status": status}
    # Within the hour: nothing more.
    clock.now += 3599
    await _cycle(coordinator)
    assert len(_requests(coordinator)) == 1
    # After an hour: one more only after a failure that may pass; a refusal
    # waits for the next day.
    clock.now += 2
    coordinator.client.get_tariff_hours.side_effect = None
    await _cycle(coordinator)
    assert len(_requests(coordinator)) == (2 if retry else 1)
    assert (sensor.is_on is True) is retry
    freezer.tick(timedelta(hours=11))
    await _cycle(coordinator)
    # The next day: one request for it in any case.
    assert len(_requests(coordinator)) == (3 if retry else 2)
    assert _requests(coordinator)[-1][2] == date(2026, 11, 21)
    assert sensor.available


async def test_an_answer_of_another_form_gives_no_value(
    hass, freezer, clock, monkeypatch
):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    coordinator.client.get_tariff_hours.return_value = {"values": [1.0] * 24}
    await _cycle(coordinator)
    assert _sensor(hass, coordinator).is_on is None
    assert circuit_control_diagnostics(coordinator)["optimised_hours"]["outcome"] == (
        "unexpected_form"
    )


async def test_a_rate_limit_holds_the_cloud_access(hass, freezer, clock, monkeypatch):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    coordinator.client.get_tariff_hours.side_effect = RateLimited(retry_after=600)
    await _cycle(coordinator)
    assert circuit_control_diagnostics(coordinator)["optimised_hours"]["status"] == 429
    assert coordinator._cloud_backoff_until > 0


def _with(**values: object) -> dict:
    readings = dict(variant(ICOM, "on"))
    for path, value in values.items():
        readings[path] = replace(readings[path], value=value)
    return readings


@pytest.mark.parametrize(
    ("readings", "device_type", "kind"),
    [
        pytest.param(lambda: variant(ICOM, "off"), "icom", "heat_pump", id="off"),
        pytest.param(
            lambda: _with(**{TARIFF_ID_PATH: 0.0}), "icom", "heat_pump", id="tariff_0"
        ),
        pytest.param(
            lambda: _with(**{TARIFF_ENABLE_PATH: "undefined"}),
            "icom",
            "heat_pump",
            id="undefined",
        ),
        pytest.param(
            lambda: variant(ICOM, "missing"), "icom", "heat_pump", id="missing"
        ),
        pytest.param(lambda: variant(ICOM, "on"), "icom", "boiler", id="boiler"),
        pytest.param(lambda: variant(ICOM, "on"), "icom", None, id="plant_unknown"),
        pytest.param(lambda: variant(ICOM, "on"), "K40", "heat_pump", id="K40"),
        pytest.param(lambda: variant(ICOM, "on"), "rrc2", "heat_pump", id="rrc2"),
    ],
)
async def test_no_entity_and_no_request_without_a_tariff(
    hass, freezer, clock, monkeypatch, readings, device_type, kind
):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch, kind)
    coordinator = _plant(hass, readings(), device_type=device_type)
    await _cycle(coordinator)
    assert _requests(coordinator) == []
    added: list = []
    lifecycle = _Lifecycle()
    track_optimised_hour_sensor(lifecycle, coordinator, added.extend)
    assert added == []
    lifecycle.unload()


async def test_switching_the_tariff_off_ends_the_value(
    hass, freezer, clock, monkeypatch
):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    await _cycle(coordinator)
    sensor = _sensor(hass, coordinator)
    assert sensor.is_on is True
    off = variant(ICOM, "off")
    coordinator.client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
        BatchItemResult(gateway, path, 200, resource=off[path]) for path in paths
    )
    freezer.tick(timedelta(hours=1, minutes=1))
    await _cycle(coordinator)
    assert sensor.is_on is None and not sensor.available
    assert len(_requests(coordinator)) == 1


OUTDOOR = "/system/sensors/temperatures/outdoor_t1"


def _tariff_reads(coordinator, readings, failing: dict[str, int]) -> None:
    """The cycle's batch: the tariff paths fail with these statuses (also
    when a path is asked on its own after a server error)."""
    coordinator.client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
        BatchItemResult(gateway, path, failing[path])
        if path in failing
        else BatchItemResult(gateway, path, 200, resource=readings[path])
        for path in paths
        if path in readings
    )

    async def single(gateway, path, **_kwargs):
        if path in failing:
            raise ServiceUnavailable(failing[path])
        return readings[path]

    coordinator.client.get_resource.side_effect = single


@pytest.mark.parametrize("status", [500, 504, 409])
async def test_a_failed_hourly_read_of_the_tariff_keeps_the_hours(
    hass, freezer, clock, monkeypatch, status
):
    # X76: one failed read of the tariff readings does not drop the hours of
    # the day; they stay within the validity limit of those readings.
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    readings = dict(variant(ICOM, "on"))
    # Another reading of the cycle that keeps answering.
    readings[OUTDOOR] = parse_resource(
        {"id": OUTDOOR, "type": "floatValue", "value": 4.5, "unitOfMeasure": "C"}
    )
    coordinator = _plant(hass, readings)
    await _cycle(coordinator)
    sensor = _sensor(hass, coordinator)
    assert sensor.is_on is True
    _tariff_reads(
        coordinator, readings, {TARIFF_ENABLE_PATH: status, TARIFF_ID_PATH: status}
    )
    freezer.tick(timedelta(hours=2, minutes=1))
    clock.now += 7260
    await _cycle(coordinator)
    assert coordinator.last_update_success
    assert coordinator.data[TARIFF_ENABLE_PATH].available is False
    assert sensor.available and sensor.is_on is False  # 15:31 is not optimised
    assert sensor.extra_state_attributes == {"optimised_hours": OPTIMISED}
    # No further request of the tariff service for the same day.
    assert len(_requests(coordinator)) == 1
    # The reads keep failing: past the validity limit the hours end.
    for _ in range(3):
        freezer.tick(timedelta(hours=1, minutes=1))
        clock.now += 3660
        await _cycle(coordinator)
    assert not sensor.available and sensor.is_on is None
    assert coordinator.tbso_hours.hours is None
    assert len(_requests(coordinator)) == 1


async def test_the_entity_and_its_diagnostics(hass, freezer, clock, monkeypatch):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    _heat_pump(monkeypatch)
    coordinator = _plant(hass)
    added: list = []
    lifecycle = _Lifecycle()
    track_optimised_hour_sensor(lifecycle, coordinator, added.extend)
    (sensor,) = added
    lifecycle.unload()
    assert sensor.unique_id == "gateway:tbso:optimised_hour"
    assert sensor.translation_key == "tbso_optimised_hour"
    assert sensor.entity_category is EntityCategory.DIAGNOSTIC
    assert sensor.entity_registry_enabled_default is False
    await _cycle(coordinator)
    report = circuit_control_diagnostics(coordinator)
    assert report["optimised_hours"] == {
        "outcome": "ok",
        "status": None,
        "hours": 24,
        "attempts": 1,
        "route": "resource",
        "routes": {
            "bridge": {"outcome": "refused", "status": 404},
            "resource": {"outcome": "ok", "status": None},
        },
        "prices": {
            "wanted": False,
            "outcome": None,
            "status": None,
            "count": None,
            "attempts": 0,
        },
    }
    # No values, no tariff number, no prices.
    text = json.dumps(report["optimised_hours"])
    assert "3" not in text.replace("24", "") and "0.5" not in text
    other = coordinator_for(hass, variant(ICOM, "on"), device_type="K40")
    assert circuit_control_diagnostics(other)["optimised_hours"] is None
    assert set(ICOM_TARIFF_PATHS) <= set(coordinator.resources)


# --- the client ---------------------------------------------------------------

pytestmark_socket = pytest.mark.usefixtures("socket_enabled")


@pytestmark_socket
async def test_the_client_asks_the_path_with_the_day():
    seen: list[tuple[str, str]] = []

    async def handle(request: web.Request) -> web.Response:
        seen.append((request.path, request.query_string))
        return web.json_response(HOURS["answer"])

    routes = [("GET", "/gateways/{id}/resource/{tail:.*}", handle)]
    async with serve(routes) as url, aiohttp.ClientSession() as session:
        client = PointTClient(session, "token", base_url=url)
        answer = await client.get_tariff_hours("gw", 3, date(2026, 11, 20))
        for tariff, day in ((0, date(2026, 11, 20)), (True, date(2026, 11, 20))):
            with pytest.raises(ValueError):
                await client.get_tariff_hours("gw", tariff, day)
        with pytest.raises(ValueError):
            await client.get_tariff_hours("gw", 3, datetime(2026, 11, 20))  # type: ignore[arg-type]
    assert answer == HOURS["answer"]
    assert seen == [
        ("/gateways/gw/resource/gservice_tariff/relativePrice/3", "interval=2026-11-20")
    ]


# --- the set-up integration ---------------------------------------------------


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_set_up_plant_reads_the_hours_from_the_simulated_cloud(
    hass, freezer, monkeypatch
):
    """The harness of the golden master answers the tariff service: a plant
    with the optimisation on is set up and runs its cycle without the real
    transport, and the hours of the day are asked once."""
    from tests import test_x40_golden as golden
    from tests.helpers.rrc_cloud import RrcCloud, with_containers

    _heat_pump(monkeypatch)
    freezer.move_to(golden.FROZEN)
    clouds: list[RrcCloud] = []

    def build() -> RrcCloud:
        clouds.append(
            RrcCloud(
                with_containers(variant(ICOM, "on")),
                forbidden=set(),
                missing_as_500=False,
            )
        )
        return clouds[-1]

    plant = golden.Plant(
        "icom_tbso_on",
        "pointt",
        "the tariff optimisation on",
        ICOM,
        build,
        Gateway(golden.GATEWAY_ID, device_type="icom"),
    )
    snapshot = await golden.build_snapshot(hass, plant)
    (cloud,) = clouds
    assert cloud.tariff_requests == [(3, "2026-11-20")]
    assert any(
        row["unique_id"] == f"{golden.GATEWAY_ID}:tbso:optimised_hour"
        for row in snapshot["entities"]
    )
