"""TP-17: add and delete switch points of an RRC heating program.

One day is written at a time ({d, t, Th} for every point of the day), at
most six points per day (a fixed limit), read-back of the week. P07.2: one
or several points are deleted at once, down to an empty day. Every test
counts the PUT requests.
"""

from __future__ import annotations

import copy
from time import monotonic
from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating.config_flow import BoschBuderusOptionsFlow
from custom_components.bosch_buderus_heating.pointt import (
    RateLimited,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.rrc_programs import (
    APP_MAX_POINTS_PER_DAY,
    DAY_PATHS,
    DAYS,
    RrcProgramService,
    day_body,
    day_change,
    parse_schedule,
)
from custom_components.bosch_buderus_heating.runtime import BoschBuderusRuntimeData
from custom_components.bosch_buderus_heating.write_policies import ContractRejected
from tests import test_dynamic_controls
from tests.helpers.options_menu import outcome
from tests.helpers.write_contract import (
    ALL_FAILURES,
    RATE_LIMIT_STATUS,
    REFUSED_STATUSES,
    reads_back_after,
    write_error,
)
from tests.program_kind_helpers import CountingGateway, payloads, resource

WEEK = "/programs/pg3/week"
ITEMS = payloads("rrc/day-programs.json")


@pytest.fixture
def environment(hass, enable_custom_integrations):
    yield from test_dynamic_controls.environment.__wrapped__(hass)


class RrcGateway(CountingGateway):
    """A day write also changes the week, as on the controller."""

    async def put_value(self, gateway, path, value):
        await super().put_value(gateway, path, value)
        if (
            path.startswith("/programs/pg3/")
            and path != WEEK
            and not self.ignore_writes
        ):
            # The weekday of the path; an empty day has no point to tell it.
            day = DAYS[DAY_PATHS.index(path.rsplit("/", 1)[1])]
            others = [item for item in self.payloads[WEEK]["value"] if item["d"] != day]
            self.payloads[WEEK]["value"] = others + copy.deepcopy(value)


@pytest.fixture
def gateway(environment):
    coordinator, client, _ = environment
    coordinator._rrc_program_service = RrcProgramService(client, sleep=AsyncMock())
    return RrcGateway(coordinator, client, ITEMS)


def schedule():
    parsed = parse_schedule(resource(ITEMS[WEEK]))
    assert parsed is not None and parsed.editable
    return parsed


def test_fixture_is_synthetic():
    from tests.program_kind_helpers import load

    assert load("rrc/day-programs.json")["provenance"]["kind"] == "synthetic"


async def test_adding_a_point_writes_the_whole_day_once(gateway):
    points = day_change(schedule(), "Mo", add=(720, 15.0))
    await gateway.coordinator.async_write_rrc_day(gateway.read(WEEK), "Mo", points)
    ((path, body),) = gateway.value_puts
    assert path == "/programs/pg3/monday"
    assert body == [
        {"d": "Mo", "t": 360, "Th": 21.0},
        {"d": "Mo", "t": 480, "Th": 17.0},
        {"d": "Mo", "t": 720, "Th": 15.0},
        {"d": "Mo", "t": 1320, "Th": 16.0},
    ]
    week = parse_schedule(gateway.coordinator.data[WEEK].resource)
    assert [point.minute for point in week.day_points("Mo")] == [360, 480, 720, 1320]


def test_seventh_point_is_refused_before_anything_is_read():
    with pytest.raises(ContractRejected, match="rrc_point_limit"):
        day_change(schedule(), "Tu", add=(900, 20.0))
    assert APP_MAX_POINTS_PER_DAY == 6
    too_many = [(minute, 20.0) for minute in range(0, 35, 5)]
    with pytest.raises(ContractRejected, match="rrc_point_limit"):
        day_body(schedule(), "Th", too_many)


@pytest.mark.parametrize(
    ("point", "error"),
    [
        ((722, 15.0), WriteValidationError),
        ((480, 15.0), ContractRejected),
        ((720, 4.5), WriteValidationError),
        ((720, 30.5), WriteValidationError),
        ((720, 21.2), WriteValidationError),
        ((720, float("nan")), WriteValidationError),
    ],
)
async def test_invalid_new_points_send_nothing(gateway, point, error):
    with pytest.raises(error):
        await gateway.coordinator.async_write_rrc_day(
            gateway.read(WEEK), "Mo", day_change(schedule(), "Mo", add=point)
        )
    assert gateway.puts == 0


async def test_deleting_a_point_writes_the_rest_of_the_day(gateway):
    index = next(
        position
        for position, point in enumerate(schedule().points)
        if point.day == "Mo" and point.minute == 480
    )
    points = day_change(schedule(), "Mo", delete=index)
    await gateway.coordinator.async_write_rrc_day(gateway.read(WEEK), "Mo", points)
    ((_path, body),) = gateway.value_puts
    assert body == [
        {"d": "Mo", "t": 360, "Th": 21.0},
        {"d": "Mo", "t": 1320, "Th": 16.0},
    ]


async def test_the_last_point_of_a_day_is_deleted_to_an_empty_day(gateway):
    """P07.2: like the app, ``{"value": []}``; confirmed when the week shows
    the day without points."""
    index = next(
        position
        for position, point in enumerate(schedule().points)
        if point.day == "We"
    )
    await gateway.coordinator.async_write_rrc_day(
        gateway.read(WEEK), "We", day_change(schedule(), "We", delete=index)
    )
    assert gateway.value_puts == [("/programs/pg3/wednesday", [])]
    week = parse_schedule(gateway.coordinator.data[WEEK].resource)
    assert week.day_points("We") == ()


async def test_two_of_three_points_are_deleted_with_one_put(gateway):
    indexes = frozenset(
        position
        for position, point in enumerate(schedule().points)
        if point.day == "Mo" and point.minute in (360, 1320)
    )
    assert len(indexes) == 2
    points = day_change(schedule(), "Mo", delete=indexes)
    await gateway.coordinator.async_write_rrc_day(gateway.read(WEEK), "Mo", points)
    assert gateway.value_puts == [
        ("/programs/pg3/monday", [{"d": "Mo", "t": 480, "Th": 17.0}])
    ]


async def test_every_point_of_a_day_is_deleted_with_one_empty_put(gateway):
    indexes = [
        position
        for position, point in enumerate(schedule().points)
        if point.day == "Tu"
    ]
    points = day_change(schedule(), "Tu", delete=indexes)
    assert points == []
    await gateway.coordinator.async_write_rrc_day(gateway.read(WEEK), "Tu", points)
    assert gateway.value_puts == [("/programs/pg3/tuesday", [])]


def test_points_of_another_day_are_not_deleted():
    other = next(
        position
        for position, point in enumerate(schedule().points)
        if point.day == "Tu"
    )
    with pytest.raises(WriteValidationError):
        day_change(schedule(), "Mo", delete=frozenset({other}))
    with pytest.raises(WriteValidationError):
        day_change(schedule(), "Mo", delete=frozenset({999}))


async def test_an_emptied_day_not_read_back_is_not_confirmed(gateway):
    gateway.ignore_writes = True
    indexes = [i for i, point in enumerate(schedule().points) if point.day == "Mo"]
    with pytest.raises(WriteNotConfirmed):
        await gateway.coordinator.async_write_rrc_day(
            gateway.read(WEEK), "Mo", day_change(schedule(), "Mo", delete=indexes)
        )
    assert len(gateway.value_puts) == 1


async def test_a_day_changed_meanwhile_sends_no_empty_day(gateway):
    shown = gateway.read(WEEK)
    gateway.change(WEEK, value=[{"d": "Mo", "t": 365, "Th": 21.0}])
    indexes = [i for i, point in enumerate(schedule().points) if point.day == "Mo"]
    with pytest.raises(WriteValidationError):
        await gateway.coordinator.async_write_rrc_day(
            shown, "Mo", day_change(schedule(), "Mo", delete=indexes)
        )
    assert gateway.puts == 0


async def test_a_day_without_points_gets_its_first_point(gateway):
    await gateway.coordinator.async_write_rrc_day(
        gateway.read(WEEK), "Th", day_change(schedule(), "Th", add=(720, 15.0))
    )
    assert gateway.value_puts == [
        ("/programs/pg3/thursday", [{"d": "Th", "t": 720, "Th": 15.0}])
    ]


async def test_names_are_left_out_and_ignored(gateway):
    points = day_change(schedule(), "Fr", add=(720, 15.0))
    await gateway.coordinator.async_write_rrc_day(gateway.read(WEEK), "Fr", points)
    ((_path, body),) = gateway.value_puts
    assert all(set(item) == {"d", "t", "Th"} for item in body)


async def test_day_changed_in_the_app_sends_nothing(gateway):
    shown = gateway.read(WEEK)
    gateway.change(
        "/programs/pg3/monday",
        value=[{"d": "Mo", "t": 365, "Th": 21.0}],
    )
    with pytest.raises(WriteValidationError):
        await gateway.coordinator.async_write_rrc_day(
            shown, "Mo", day_change(schedule(), "Mo", add=(720, 15.0))
        )
    assert gateway.puts == 0


def test_not_editable_program_offers_no_change():
    item = copy.deepcopy(ITEMS[WEEK])
    item["value"][0]["t"] = 362
    parsed = parse_schedule(resource(item))
    assert parsed is not None and not parsed.editable
    with pytest.raises(WriteValidationError):
        day_body(parsed, "Mo", [(720, 15.0)])


@pytest.mark.parametrize("status", [400, 403, 404, 409, 412])
async def test_refused_day_is_not_sent_again(gateway, status):
    gateway.client.put_resource_value.side_effect = write_error(status, "/")
    # P03.3: a refusal; nothing changed, nothing read back or sent again.
    with pytest.raises(WriteRefused):
        await gateway.coordinator.async_write_rrc_day(
            gateway.read(WEEK), "Mo", day_change(schedule(), "Mo", add=(720, 15.0))
        )
    assert gateway.client.put_resource_value.await_count == 1


@pytest.mark.parametrize("failure", ALL_FAILURES)
async def test_an_emptied_day_is_sent_once_whatever_the_answer(gateway, failure):
    """P07.2 with the write contract: a refusal changes nothing and reads
    nothing back, no answer or a server error leaves it unconfirmed, a rate
    limit stays one; never a second PUT."""
    gateway.client.put_resource_value.side_effect = write_error(failure, "/")
    indexes = [i for i, point in enumerate(schedule().points) if point.day == "Mo"]
    expected = (
        WriteRefused
        if isinstance(failure, int) and failure in REFUSED_STATUSES
        else RateLimited
        if failure == RATE_LIMIT_STATUS
        else WriteNotConfirmed
    )
    reads = len(gateway.gets)
    with pytest.raises(expected):
        await gateway.coordinator.async_write_rrc_day(
            gateway.read(WEEK), "Mo", day_change(schedule(), "Mo", delete=indexes)
        )
    assert gateway.client.put_resource_value.await_count == 1
    # Preflight: the week and the day; a read-back only where the contract
    # resolves the outcome by reading.
    assert (len(gateway.gets) - reads > 2) is reads_back_after(failure)


async def test_server_error_and_mismatch_are_not_confirmed(gateway):
    gateway.ignore_writes = True
    with pytest.raises(WriteNotConfirmed):
        await gateway.coordinator.async_write_rrc_day(
            gateway.read(WEEK), "Mo", day_change(schedule(), "Mo", add=(720, 15.0))
        )
    assert len(gateway.value_puts) == 1
    # Not current until the next reading; a later reading may still confirm.
    assert gateway.coordinator.data[WEEK].available is False


async def test_cloud_pause_sends_no_day(gateway):
    gateway.coordinator._cloud_backoff_until = monotonic() + 600
    with pytest.raises(RateLimited):
        await gateway.coordinator.async_write_rrc_day(
            gateway.read(WEEK), "Mo", day_change(schedule(), "Mo", add=(720, 15.0))
        )
    assert gateway.puts == 0


# The dialog --------------------------------------------------------------------


def make_flow(hass, gateway):
    coordinator = gateway.coordinator
    entry = coordinator.config_entry
    entry.runtime_data = BoschBuderusRuntimeData(
        client=gateway.client,
        token_manager=AsyncMock(),
        gateways=(coordinator.gateway,),
        coordinators=(coordinator,),
    )
    flow = BoschBuderusOptionsFlow(entry)
    flow.hass = hass
    return flow


async def open_day(flow, day="mo"):
    first = await flow.async_step_rrc_programs()
    options = next(iter(first["data_schema"].schema.values())).config["options"]
    week = await flow.async_step_rrc_programs({"program": options[1]["value"]})
    assert week["step_id"] == "rrc_schedule"
    assert "week_view" in {str(key) for key in week["data_schema"].schema}
    return await flow.async_step_rrc_schedule({"day": day})


async def test_dialog_adds_a_point_after_before_and_after(hass, gateway):
    flow = make_flow(hass, gateway)
    day = await open_day(flow)
    options = [
        item["value"] for item in day["data_schema"].schema["point"].config["options"]
    ]
    assert options[-1] == "add"
    add = await flow.async_step_rrc_day({"point": "add"})
    assert add["step_id"] == "rrc_add"
    defaults = {str(key): key.default() for key in add["data_schema"].schema}
    assert defaults == {"time": "12:00", "temperature": 15.0, "back": False}
    confirm = await flow.async_step_rrc_add({"time": "12:00", "temperature": 15.0})
    assert confirm["step_id"] == "rrc_confirm"
    assert "12:00" in confirm["description_placeholders"]["after"]
    assert "12:00" not in confirm["description_placeholders"]["before"]
    assert gateway.puts == 0
    result = await flow.async_step_rrc_confirm({})
    assert await outcome(hass, result) == "rrc_program_saved"
    assert len(gateway.value_puts) == 1


async def test_dialog_offers_no_add_on_a_full_day(hass, gateway):
    flow = make_flow(hass, gateway)
    day = await open_day(flow, "tu")
    options = [
        item["value"] for item in day["data_schema"].schema["point"].config["options"]
    ]
    assert "add" not in options
    refused = await flow.async_step_rrc_day({"point": "add"})
    assert refused["errors"] == {"base": "rrc_point_limit"}
    assert gateway.puts == 0


async def test_dialog_deletes_a_point_and_also_the_last(hass, gateway):
    flow = make_flow(hass, gateway)
    await open_day(flow)
    point = await flow.async_step_rrc_day({"point": "1"})
    assert "delete" in {str(key) for key in point["data_schema"].schema}
    confirm = await flow.async_step_rrc_point(
        {"time": "08:00", "temperature": 17, "delete": True}
    )
    assert confirm["step_id"] == "rrc_confirm"
    assert confirm["description_placeholders"]["note"] == ""
    result = await flow.async_step_rrc_confirm({})
    assert await outcome(hass, result) == "rrc_program_saved"
    ((_path, body),) = gateway.value_puts
    assert [item["t"] for item in body] == [360, 1320]
    # P07.2: a single point offers the delete field too.
    flow = make_flow(hass, gateway)
    await open_day(flow, "we")
    index = next(
        str(position)
        for position, point in enumerate(
            parse_schedule(gateway.coordinator.data[WEEK].resource).points
        )
        if point.day == "We"
    )
    point = await flow.async_step_rrc_day({"point": index})
    assert "delete" in {str(key) for key in point["data_schema"].schema}
    confirm = await flow.async_step_rrc_point(
        {"time": "06:30", "temperature": 21, "delete": True}
    )
    assert confirm["description_placeholders"]["after"] == "∅"
    assert confirm["description_placeholders"]["note"] == (
        "What the controller does on a day without switch points is not confirmed."
    )
    result = await flow.async_step_rrc_confirm({})
    assert await outcome(hass, result) == "rrc_program_saved"
    assert gateway.value_puts[-1] == ("/programs/pg3/wednesday", [])


async def test_dialog_deletes_several_points_at_once(hass, gateway):
    flow = make_flow(hass, gateway)
    day = await open_day(flow)
    options = [
        item["value"] for item in day["data_schema"].schema["point"].config["options"]
    ]
    assert options[-2:] == ["delete", "add"]
    choose = await flow.async_step_rrc_day({"point": "delete"})
    assert choose["step_id"] == "rrc_delete"
    field = choose["data_schema"].schema["points"]
    assert field.config["multiple"] is True
    keys = [item["value"] for item in field.config["options"]]
    assert len(keys) == 3
    refused = await flow.async_step_rrc_delete({"points": []})
    assert refused["errors"] == {"points": "rrc_points_required"}
    confirm = await flow.async_step_rrc_delete({"points": [keys[0], keys[2]]})
    assert confirm["step_id"] == "rrc_confirm"
    assert "08:00" in confirm["description_placeholders"]["after"]
    assert "06:00" not in confirm["description_placeholders"]["after"]
    assert gateway.puts == 0
    result = await flow.async_step_rrc_confirm({})
    assert await outcome(hass, result) == "rrc_program_saved"
    assert gateway.value_puts == [
        ("/programs/pg3/monday", [{"d": "Mo", "t": 480, "Th": 17.0}])
    ]


@pytest.mark.parametrize(
    ("status", "key"),
    [(400, "switch_program_rejected"), (412, "write_refused_precondition")],
)
async def test_dialog_shows_a_refusal_and_sends_once(hass, gateway, status, key):
    flow = make_flow(hass, gateway)
    await open_day(flow)
    gateway.client.put_resource_value.side_effect = write_error(status, "/")
    await flow.async_step_rrc_day({"point": "delete"})
    keys = [i for i, p in enumerate(schedule().points) if p.day == "Mo"]
    await flow.async_step_rrc_delete({"points": [str(key) for key in keys]})
    result = await flow.async_step_rrc_confirm({})
    assert result["step_id"] == "rrc_confirm"
    assert result["errors"] == {"base": key}
    assert gateway.client.put_resource_value.await_count == 1


async def test_an_empty_day_and_an_empty_week_stay_editable(hass, gateway):
    gateway.payloads[WEEK]["value"] = []
    for day in ("monday", "tuesday", "wednesday", "friday"):
        gateway.payloads[f"/programs/pg3/{day}"]["value"] = []
    gateway.refresh()
    flow = make_flow(hass, gateway)
    day = await open_day(flow, "mo")
    options = [
        item["value"] for item in day["data_schema"].schema["point"].config["options"]
    ]
    assert options == ["back", "add"]
    await flow.async_step_rrc_day({"point": "add"})
    await flow.async_step_rrc_add({"time": "06:00", "temperature": 21})
    result = await flow.async_step_rrc_confirm({})
    assert await outcome(hass, result) == "rrc_program_saved"
    assert gateway.value_puts == [
        ("/programs/pg3/monday", [{"d": "Mo", "t": 360, "Th": 21.0}])
    ]
