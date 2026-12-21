"""TP-19: changing the hot water week program of an RRC room controller."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from time import monotonic
from unittest.mock import AsyncMock

import pytest

from custom_components.bosch_buderus_heating.config_flow import BoschBuderusOptionsFlow
from custom_components.bosch_buderus_heating.pointt import (
    RateLimited,
    UnexpectedHttpStatus,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.rrc_dhw_program import (
    edit_issue,
    editable,
    encode_week,
)
from custom_components.bosch_buderus_heating.rrc_programs import RrcProgramService
from custom_components.bosch_buderus_heating.runtime import BoschBuderusRuntimeData
from custom_components.bosch_buderus_heating.switch_program_edit import (
    replace_day,
    week_issue,
)
from custom_components.bosch_buderus_heating.switch_programs import SwitchPoint
from custom_components.bosch_buderus_heating.write_policies import ContractRejected
from tests import test_dynamic_controls
from tests.helpers.options_menu import outcome
from tests.helpers.write_contract import (
    ALL_FAILURES,
    RATE_LIMIT_STATUS,
    REFUSED_STATUSES,
    TIMEOUT,
    reads_back_after,
    write_error,
)
from tests.program_kind_helpers import CountingGateway, payloads, resource

PATH = "/dhwCircuits/dhw1/programs/pg1/week"
ITEMS = payloads("rrc/dhw-week-program.json")
COMPONENT = Path(__file__).parents[1] / "custom_components/bosch_buderus_heating"


@pytest.fixture
def environment(hass, enable_custom_integrations):
    yield from test_dynamic_controls.environment.__wrapped__(hass)


@pytest.fixture
def gateway(environment):
    coordinator, client, _ = environment
    coordinator._rrc_program_service = RrcProgramService(client, sleep=AsyncMock())
    return CountingGateway(coordinator, client, ITEMS)


def program(item=None):
    shown = editable(resource(item or ITEMS[PATH]))
    assert shown is not None
    return shown


def with_point(week, day, minute, level):
    return replace_day(
        week,
        day,
        [
            *(point for point in week if point.day == day),
            SwitchPoint(day, minute, level),
        ],
    )


def test_program_is_offered_with_program_levels():
    shown = program()
    assert shown.levels == ("high", "off", "low")
    assert shown.max_switch_points_per_day == 6 and shown.time_raster == 5


async def test_changed_point_writes_the_whole_week_once(gateway):
    shown = program()
    week = tuple(
        SwitchPoint(point.day, point.minute, "off")
        if (point.day, point.minute) == (0, 330)
        else point
        for point in shown.points
    )
    await gateway.coordinator.async_write_rrc_dhw_program(gateway.read(PATH), week)
    ((path, body),) = gateway.value_puts
    assert path == PATH
    assert len(body) == 28
    assert body[0] == {"d": "Mo", "t": 330, "dhw": "off"}
    days = [item["d"] for item in body]
    assert days == sorted(days, key=["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"].index)


async def test_a_week_read_out_of_order_is_changed_sorted(gateway):
    """S-14: the week is sorted when read; a change sends it sorted once and
    the read-back confirms it."""
    shuffled = list(reversed(ITEMS[PATH]["value"]))
    gateway.payloads[PATH]["value"] = copy.deepcopy(shuffled)
    gateway.refresh()
    expected = gateway.read(PATH)
    shown = editable(expected)
    assert shown is not None
    week = tuple(
        SwitchPoint(point.day, point.minute, "off")
        if (point.day, point.minute) == (0, 330)
        else point
        for point in shown.points
    )
    await gateway.coordinator.async_write_rrc_dhw_program(expected, week)
    ((path, body),) = gateway.value_puts
    assert path == PATH and len(body) == len(shuffled)
    assert body[0] == {"d": "Mo", "t": 330, "dhw": "off"}
    days = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
    order = [(days.index(i["d"]), i["t"]) for i in body]
    assert order == sorted(order)


async def test_a_week_with_two_points_at_one_time_sends_nothing(gateway):
    """S-14: two points of a day at the same time keep the week read-only."""
    value = copy.deepcopy(ITEMS[PATH]["value"])
    value.append(dict(value[0]))
    gateway.payloads[PATH]["value"] = value
    gateway.refresh()
    expected = gateway.read(PATH)
    assert edit_issue(expected) == "duplicate_time"
    with pytest.raises(WriteValidationError):
        await gateway.coordinator.async_write_rrc_dhw_program(expected, ())
    assert gateway.puts == 0


async def test_add_and_delete_within_six_points(gateway):
    shown = program()
    week = with_point(shown.points, 1, 720, "off")
    week = tuple(point for point in week if (point.day, point.minute) != (2, 1020))
    assert week_issue(week, shown) is None
    await gateway.coordinator.async_write_rrc_dhw_program(gateway.read(PATH), week)
    assert gateway.puts == 1


def test_seventh_point_is_refused():
    shown = program()
    week = shown.points
    for minute in (600, 660, 700):
        week = with_point(week, 0, minute, "off")
    assert week_issue(week, shown) == "too_many_per_day"


def test_eco_is_not_offered_when_the_program_does_not_use_it():
    shown = program()
    week = with_point(shown.points, 0, 600, "eco")
    assert week_issue(week, shown) == "level_not_allowed"


async def test_low_and_off_spellings_stay_as_read(gateway):
    shown = program()
    week = with_point(shown.points, 0, 600, "high")
    body = encode_week(gateway.read(PATH), week)
    assert {"d": "Sa", "t": 480, "dhw": "low"} in body
    assert {"d": "Su", "t": 1320, "dhw": "Off"} in body


def test_unknown_level_or_extra_field_is_read_only():
    item = copy.deepcopy(ITEMS[PATH])
    item["value"][0]["dhw"] = "boost"
    assert edit_issue(resource(item)) == "unknown_levels"
    item = copy.deepcopy(ITEMS[PATH])
    item["value"][0]["x"] = 1
    assert edit_issue(resource(item)) == "unknown_fields"


async def test_week_changed_in_the_app_sends_nothing(gateway):
    shown = gateway.read(PATH)
    gateway.change(PATH, value=[{"d": "Mo", "t": 0, "dhw": "high"}])
    with pytest.raises(ContractRejected, match="program_changed"):
        await gateway.coordinator.async_write_rrc_dhw_program(
            shown, with_point(program().points, 0, 600, "off")
        )
    assert gateway.puts == 0


@pytest.mark.parametrize(
    ("change", "issue"),
    [
        ({"writeable": False}, "not_writable"),
        ({"used": False}, "program_unreadable"),
        ({"available": "false"}, "program_unreadable"),
    ],
)
def test_flags_lock_the_program(change, issue):
    item = {**copy.deepcopy(ITEMS[PATH]), **change}
    assert edit_issue(resource(item)) == issue


def test_other_program_ids_are_not_changed():
    item = {**copy.deepcopy(ITEMS[PATH]), "id": "/dhwCircuits/dhw1/programs/pg2/week"}
    assert edit_issue(resource(item)) == "program_id_unexpected"


def test_a_day_may_be_left_without_points():
    """P07.2 (U-16): like the heating schedules; only an empty week stays
    refused."""
    shown = program()
    assert shown.keep_days == frozenset()
    week = tuple(point for point in shown.points if point.day != 3)
    assert week_issue(week, shown) is None
    assert week_issue((), shown) == "empty_week"


async def test_an_empty_day_writes_the_whole_week_once(gateway):
    week = tuple(point for point in program().points if point.day != 3)
    await gateway.coordinator.async_write_rrc_dhw_program(gateway.read(PATH), week)
    ((path, body),) = gateway.value_puts
    assert path == PATH
    assert body and all(item["d"] != "Th" for item in body)
    # Read back: confirmed by the week without Thursday's points.
    assert gateway.coordinator.data[PATH].resource.value == body


async def test_an_empty_day_not_read_back_is_not_confirmed(gateway):
    gateway.ignore_writes = True
    week = tuple(point for point in program().points if point.day != 3)
    with pytest.raises(WriteNotConfirmed):
        await gateway.coordinator.async_write_rrc_dhw_program(gateway.read(PATH), week)
    assert len(gateway.value_puts) == 1


@pytest.mark.parametrize("status", [400, 403, 404, 500])
async def test_failed_put_is_not_repeated(gateway, status):
    gateway.client.put_resource_value.side_effect = UnexpectedHttpStatus(status)
    # P03.3: a 4xx answer is a refusal, a 5xx answer stays unconfirmed.
    with pytest.raises(WriteRefused if status < 500 else WriteNotConfirmed):
        await gateway.coordinator.async_write_rrc_dhw_program(
            gateway.read(PATH), with_point(program().points, 0, 600, "off")
        )
    assert gateway.client.put_resource_value.await_count == 1


async def test_read_back_mismatch_is_not_confirmed(gateway):
    gateway.ignore_writes = True
    with pytest.raises(WriteNotConfirmed):
        await gateway.coordinator.async_write_rrc_dhw_program(
            gateway.read(PATH), with_point(program().points, 0, 600, "off")
        )
    assert len(gateway.value_puts) == 1


async def test_cloud_pause_sends_nothing(gateway):
    gateway.coordinator._cloud_backoff_until = monotonic() + 600
    with pytest.raises((RateLimited, WriteValidationError)):
        await gateway.coordinator.async_write_rrc_dhw_program(
            gateway.read(PATH), with_point(program().points, 0, 600, "off")
        )
    assert gateway.puts == 0


def test_level_names_are_program_levels_never_temperatures():
    for path in [
        COMPONENT / "strings.json",
        *(COMPONENT / "translations").glob("*.json"),
    ]:
        options = json.loads(path.read_text(encoding="utf-8"))["selector"][
            "rrc_dhw_level"
        ]["options"]
        assert set(options) == {"high", "off", "low", "eco"}, path
        assert not any("°" in text for text in options.values()), path


async def test_dialog_edits_the_week_and_sends_once(hass, gateway):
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
    menu = await flow.async_step_init()
    assert "rrc_programs" in menu["menu_options"]
    first = await flow.async_step_rrc_programs()
    options = next(iter(first["data_schema"].schema.values())).config["options"]
    dhw = next(item["value"] for item in options if item["value"].startswith("dhw:"))
    week = await flow.async_step_rrc_programs({"program": dhw})
    assert week["step_id"] == "switch_program_week_rrc_dhw"
    day = await flow.async_step_switch_program_week({"action": "edit", "day": "mo"})
    point = await flow.async_step_switch_program_day({"point": "0"})
    levels = [
        item["value"] for item in point["data_schema"].schema["level"].config["options"]
    ]
    assert levels == ["high", "off", "low"]
    await flow.async_step_switch_program_point({"time": "05:30", "level": "off"})
    await flow.async_step_switch_program_day({"point": "done"})
    confirm = await flow.async_step_switch_program_week({"action": "review"})
    assert confirm["step_id"] == "switch_program_confirm"
    assert gateway.puts == 0
    result = await flow.async_step_switch_program_confirm({})
    assert await outcome(hass, result) == "switch_program_saved"
    ((_path, body),) = gateway.value_puts
    assert body[0] == {"d": "Mo", "t": 330, "dhw": "off"}
    del day


# P07.1: Eco and Eco+ for new points with a heat pump alone -------------------

HEAT_SOURCE = "/heatSources/type"
HEAT_PUMP_ALONE = ["heatPump", "heatpump", "HEAT_PUMP"]
NO_HEAT_PUMP_ALONE = ["hybrid", "hybridGas", "hybridOil", "boiler", None]


def with_heat_source(gateway, value):
    """The heat source type the controller reports (``None``: none)."""
    if value is not None:
        gateway.payloads[HEAT_SOURCE] = {
            "id": HEAT_SOURCE,
            "type": "stringValue",
            "value": value,
        }
        gateway.refresh()
    return gateway.coordinator.rrc_heat_source_is_heat_pump()


@pytest.mark.parametrize("value", HEAT_PUMP_ALONE)
async def test_a_heat_pump_alone_offers_every_level(gateway, value):
    assert with_heat_source(gateway, value) is True
    shown = editable(gateway.read(PATH), heat_pump=True)
    assert shown.levels == ("off", "low", "eco", "high")
    assert week_issue(with_point(shown.points, 0, 600, "eco"), shown) is None


@pytest.mark.parametrize("value", NO_HEAT_PUMP_ALONE)
async def test_hybrid_boiler_or_unknown_keep_high_and_off(gateway, value):
    assert with_heat_source(gateway, value) is False
    shown = editable(gateway.read(PATH), heat_pump=False)
    # ``low`` only because the program uses it already.
    assert shown.levels == ("high", "off", "low")
    assert week_issue(with_point(shown.points, 0, 600, "eco"), shown) == (
        "level_not_allowed"
    )


async def test_eco_and_eco_plus_are_written_as_read_once(gateway):
    with_heat_source(gateway, "heatPump")
    shown = editable(gateway.read(PATH), heat_pump=True)
    week = with_point(with_point(shown.points, 0, 600, "eco"), 1, 600, "low")
    await gateway.coordinator.async_write_rrc_dhw_program(gateway.read(PATH), week)
    ((path, body),) = gateway.value_puts
    assert path == PATH
    assert {"d": "Mo", "t": 600, "dhw": "eco"} in body
    assert {"d": "Tu", "t": 600, "dhw": "low"} in body
    # Read back unchanged: the reading shows the week as written.
    assert gateway.coordinator.data[PATH].resource.value == body


@pytest.mark.parametrize("value", NO_HEAT_PUMP_ALONE)
async def test_a_new_eco_point_is_refused_without_a_heat_pump_alone(gateway, value):
    with_heat_source(gateway, value)
    week = with_point(program().points, 0, 600, "eco")
    with pytest.raises(ContractRejected, match="program_level_not_allowed"):
        await gateway.coordinator.async_write_rrc_dhw_program(gateway.read(PATH), week)
    assert gateway.puts == 0


async def open_dhw_point(hass, gateway):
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
    await flow.async_step_init()
    first = await flow.async_step_rrc_programs()
    options = next(iter(first["data_schema"].schema.values())).config["options"]
    dhw = next(item["value"] for item in options if item["value"].startswith("dhw:"))
    await flow.async_step_rrc_programs({"program": dhw})
    await flow.async_step_switch_program_week({"action": "edit", "day": "mo"})
    point = await flow.async_step_switch_program_day({"point": "add"})
    return flow, {
        item["value"]: item["label"]
        for item in point["data_schema"].schema["level"].config["options"]
    }


async def test_dialog_offers_the_app_level_names_with_a_heat_pump(hass, gateway):
    with_heat_source(gateway, "heatPump")
    flow, levels = await open_dhw_point(hass, gateway)
    assert levels == {"off": "Off", "low": "Eco", "eco": "Eco+", "high": "Comfort"}
    assert flow._sp_choice.labels_key == "selector.rrc_dhw_level_heat_pump.options"
    await flow.async_step_switch_program_point({"time": "10:00", "level": "eco"})
    await flow.async_step_switch_program_day({"point": "done"})
    await flow.async_step_switch_program_week({"action": "review"})
    result = await flow.async_step_switch_program_confirm({})
    assert await outcome(hass, result) == "switch_program_saved"
    ((_path, body),) = gateway.value_puts
    assert {"d": "Mo", "t": 600, "dhw": "eco"} in body


@pytest.mark.parametrize("value", ["hybridGas", None])
async def test_dialog_keeps_the_levels_without_a_heat_pump_alone(hass, gateway, value):
    with_heat_source(gateway, value)
    flow, levels = await open_dhw_point(hass, gateway)
    assert levels == {"high": "High", "off": "Off", "low": "Low"}
    assert flow._sp_choice.labels_key == "selector.rrc_dhw_level.options"


def test_heat_pump_level_names_follow_the_app():
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        options = json.loads((COMPONENT / name).read_text(encoding="utf-8"))[
            "selector"
        ]["rrc_dhw_level_heat_pump"]["options"]
        assert list(options) == ["off", "low", "eco", "high"], name
        assert options["low"] == "Eco" and options["eco"] == "Eco+", name


# P07.4: reset to the controller's default program ------------------------------

DEFAULT_WEEK = [
    {"d": day, "t": minute, "dhw": level}
    for day in ("Mo", "Tu", "We", "Th", "Fr", "Sa", "Su")
    for minute, level in ((300, "high"), (1320, "off"))
]


def resets_to_default(gateway, week=None):
    """The controller replaces the week with its default program."""

    async def delete(_gateway_id, path, **_kwargs):
        gateway.deletes.append(path)
        gateway.payloads[path]["value"] = copy.deepcopy(
            DEFAULT_WEEK if week is None else week
        )

    gateway.deletes = []
    gateway.client.delete_resource.side_effect = delete


async def test_reset_sends_one_delete_and_reads_the_new_week(gateway):
    resets_to_default(gateway)
    changed = await gateway.coordinator.async_reset_rrc_dhw_program(gateway.read(PATH))
    assert changed is True
    assert gateway.deletes == [PATH]
    assert gateway.puts == 0
    assert gateway.coordinator.data[PATH].resource.value == DEFAULT_WEEK


async def test_reset_of_a_week_changed_meanwhile_sends_nothing(gateway):
    resets_to_default(gateway)
    shown = gateway.read(PATH)
    gateway.change(PATH, value=[{"d": "Mo", "t": 0, "dhw": "high"}])
    with pytest.raises(ContractRejected, match="program_changed"):
        await gateway.coordinator.async_reset_rrc_dhw_program(shown)
    assert gateway.deletes == []


async def test_reset_to_an_unchanged_week_is_confirmed_as_unchanged(gateway):
    """U-17: answered and read back validly, but the same week: probably the
    default program already; no error, no second request."""
    resets_to_default(gateway, week=copy.deepcopy(ITEMS[PATH]["value"]))
    before = len(gateway.gets)
    changed = await gateway.coordinator.async_reset_rrc_dhw_program(gateway.read(PATH))
    assert changed is False
    assert gateway.deletes == [PATH]
    # The fresh week, then every read-back of the RRC schedule.
    assert len(gateway.gets) - before == 1 + 4


async def test_reset_without_a_valid_week_afterwards_is_not_confirmed(gateway):
    resets_to_default(gateway, week="no week")
    with pytest.raises(WriteNotConfirmed):
        await gateway.coordinator.async_reset_rrc_dhw_program(gateway.read(PATH))
    assert gateway.deletes == [PATH]


async def test_reset_with_an_unreadable_week_afterwards_is_not_confirmed(gateway):
    resets_to_default(gateway)
    reads = {"count": 0}
    original = gateway.client.get_resource.side_effect

    async def get(gateway_id, path, **kwargs):
        reads["count"] += 1
        if gateway.deletes:
            raise write_error(TIMEOUT, path)
        return await original(gateway_id, path, **kwargs)

    gateway.client.get_resource.side_effect = get
    with pytest.raises(WriteNotConfirmed):
        await gateway.coordinator.async_reset_rrc_dhw_program(gateway.read(PATH))
    assert gateway.deletes == [PATH]


@pytest.mark.parametrize("failure", ALL_FAILURES)
async def test_reset_is_sent_once_whatever_the_answer(gateway, failure):
    """A refusal changes nothing; without an answer an unchanged week is
    never taken as "already the default"; never a second DELETE."""
    gateway.client.delete_resource.side_effect = write_error(failure, PATH)
    expected = (
        WriteRefused
        if isinstance(failure, int) and failure in REFUSED_STATUSES
        else RateLimited
        if failure == RATE_LIMIT_STATUS
        else WriteNotConfirmed
    )
    before = len(gateway.gets)
    with pytest.raises(expected):
        await gateway.coordinator.async_reset_rrc_dhw_program(gateway.read(PATH))
    assert gateway.client.delete_resource.await_count == 1
    assert (len(gateway.gets) - before > 1) is reads_back_after(failure)


async def open_dhw_week(hass, gateway):
    flow, _levels = await open_dhw_point(hass, gateway)
    return flow, await flow.async_step_switch_program_day({"point": "done"})


async def test_dialog_resets_only_after_the_confirmation(hass, gateway):
    resets_to_default(gateway)
    flow, week = await open_dhw_week(hass, gateway)
    actions = week["data_schema"].schema["action"].config["options"]
    assert actions == ["edit", "copy", "review", "reset"]
    # A draft is discarded by the reset.
    flow._sp_draft = flow._sp_draft[1:]
    ask = await flow.async_step_switch_program_week({"action": "reset"})
    assert ask["step_id"] == "switch_program_reset_rrc_dhw"
    refused = await flow.async_step_switch_program_reset_rrc_dhw({"confirm": False})
    assert refused["errors"] == {"confirm": "switch_program_reset_confirm_required"}
    assert gateway.deletes == []
    result = await flow.async_step_switch_program_reset_rrc_dhw({"confirm": True})
    assert await outcome(hass, result) == "rrc_dhw_program_reset"
    assert gateway.deletes == [PATH]
    assert gateway.puts == 0
    assert flow._sp_draft == ()


async def test_dialog_says_when_the_week_stayed_as_it_was(hass, gateway):
    resets_to_default(gateway, week=copy.deepcopy(ITEMS[PATH]["value"]))
    flow, _week = await open_dhw_week(hass, gateway)
    await flow.async_step_switch_program_week({"action": "reset"})
    result = await flow.async_step_switch_program_reset_rrc_dhw({"confirm": True})
    assert await outcome(hass, result) == "rrc_dhw_program_unchanged"


async def test_dialog_shows_a_refused_reset(hass, gateway):
    gateway.client.delete_resource.side_effect = write_error(403, PATH)
    flow, _week = await open_dhw_week(hass, gateway)
    await flow.async_step_switch_program_week({"action": "reset"})
    result = await flow.async_step_switch_program_reset_rrc_dhw({"confirm": True})
    assert result["errors"] == {"base": "switch_program_rejected"}
    assert gateway.client.delete_resource.await_count == 1
