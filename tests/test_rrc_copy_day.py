"""P07.3: copy a day of an RRC heating schedule to other days.

Like the app, the target days are replaced locally and the whole week goes
out once as ``PUT /programs/pgN/week`` with ``{d, t, Th}`` for every point,
sorted, without ``name``; the week is read fresh before and read back after.
Every value is synthetic (``rrc/day-programs.json``).
"""

# Fixtures are imported from the module that defines them.
# ruff: noqa: F811

from __future__ import annotations

from time import monotonic

import pytest

from custom_components.bosch_buderus_heating.pointt import (
    RateLimited,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.rrc_programs import (
    DAYS,
    SwitchPoint,
    copy_day,
    parse_schedule,
    sorted_week,
    week_body,
)
from custom_components.bosch_buderus_heating.write_policies import ContractRejected
from tests.helpers.options_menu import outcome
from tests.helpers.write_contract import (
    ALL_FAILURES,
    RATE_LIMIT_STATUS,
    REFUSED_STATUSES,
    reads_back_after,
    write_error,
)
from tests.program_kind_helpers import resource
from tests.test_rrc_point_add_delete import (  # noqa: F401 - fixtures
    ITEMS,
    WEEK,
    environment,
    gateway,
    make_flow,
    schedule,
)

WEEKDAYS = ("Tu", "We", "Th", "Fr")


def monday_to_friday():
    return copy_day(schedule(), "Mo", WEEKDAYS)


def test_copy_replaces_the_target_days_and_keeps_the_others():
    week = monday_to_friday()
    monday = [(point.minute, point.temperature) for point in week if point.day == "Mo"]
    assert monday == [(360, 21.0), (480, 17.0), (1320, 16.0)]
    for day in WEEKDAYS:
        assert [(p.minute, p.temperature) for p in week if p.day == day] == monday
    assert [p for p in week if p.day in ("Sa", "Su")] == [
        p for p in schedule().points if p.day in ("Sa", "Su")
    ]
    assert week == sorted_week(week)


def test_an_empty_source_day_empties_the_targets():
    week = copy_day(schedule(), "Th", ("Mo", "Tu"))
    assert not [point for point in week if point.day in ("Mo", "Tu", "Th")]


def test_six_points_stay_six_points():
    week = copy_day(schedule(), "Tu", ("Mo",))
    assert len([point for point in week if point.day == "Mo"]) == 6
    week_body(schedule(), week)


@pytest.mark.parametrize("targets", [(), ("Mo",), ("Xx",)])
def test_invalid_targets_are_refused(targets):
    with pytest.raises(WriteValidationError):
        copy_day(schedule(), "Mo", targets)


def test_body_is_sorted_without_names_and_keeps_temperatures_as_read():
    body = week_body(schedule(), monday_to_friday())
    assert all(set(item) == {"d", "t", "Th"} for item in body)
    keys = [(DAYS.index(item["d"]), item["t"]) for item in body]
    assert keys == sorted(keys)
    # Thursday had no points; now every day has some.
    assert {item["d"] for item in body} == set(DAYS)
    # Friday had points with integer names; the copied points have none.
    assert [item for item in body if item["d"] == "Fr"] == [
        {"d": "Fr", "t": 360, "Th": 21.0},
        {"d": "Fr", "t": 480, "Th": 17.0},
        {"d": "Fr", "t": 1320, "Th": 16.0},
    ]


def test_a_seventh_point_on_a_day_is_refused():
    crowded = (*schedule().points, SwitchPoint("Tu", 900, 20.0))
    with pytest.raises(ContractRejected, match="rrc_point_limit"):
        week_body(schedule(), crowded)


async def test_copy_sends_the_whole_week_once(gateway):
    await gateway.coordinator.async_write_rrc_week(
        gateway.read(WEEK), monday_to_friday()
    )
    ((path, body),) = gateway.value_puts
    assert path == WEEK
    assert len(body) == 5 * 3 + 2 + 2
    assert body == week_body(schedule(), monday_to_friday())
    # Read back: the week now shows the copied days.
    shown = parse_schedule(gateway.coordinator.data[WEEK].resource)
    assert sorted_week(shown.points) == monday_to_friday()


async def test_a_week_changed_in_the_app_sends_nothing(gateway):
    shown = gateway.read(WEEK)
    gateway.change(WEEK, value=[{"d": "Sa", "t": 480, "Th": 22.0}])
    with pytest.raises(WriteValidationError):
        await gateway.coordinator.async_write_rrc_week(shown, monday_to_friday())
    assert gateway.puts == 0


@pytest.mark.parametrize(
    "point",
    [
        {"d": "Sa", "t": 1440, "Th": 22.0},
        {"d": "Sa", "t": 480.0, "Th": 22.0},
        {"d": "Sa", "t": 480, "Th": 31.0},
    ],
    ids=["minute_clamped", "minute_not_integer", "temperature_range"],
)
async def test_a_tolerated_week_is_shown_but_never_written(gateway, point):
    """S-18/S-24: the week is read tolerantly, writing stays strict."""
    gateway.change(WEEK, value=[{"d": "Mo", "t": 360, "Th": 21.0}, point])
    shown = gateway.read(WEEK)
    parsed = parse_schedule(shown)
    assert parsed is not None and not parsed.editable
    with pytest.raises(WriteValidationError):
        await gateway.coordinator.async_write_rrc_week(shown, parsed.points)
    with pytest.raises(WriteValidationError):
        await gateway.coordinator.async_write_rrc_day(shown, "Mo", [(360, 20.0)])
    with pytest.raises(WriteValidationError):
        copy_day(parsed, "Mo", ("Tu",))
    assert gateway.puts == 0


async def test_a_week_that_is_not_writable_sends_nothing(gateway):
    gateway.change(WEEK, writeable=False)
    shown = resource(ITEMS[WEEK])
    with pytest.raises(WriteValidationError):
        await gateway.coordinator.async_write_rrc_week(shown, monday_to_friday())
    assert gateway.puts == 0


async def test_an_unconfirmed_week_is_not_sent_again_and_confirms_later(gateway):
    gateway.ignore_writes = True
    coordinator = gateway.coordinator
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_write_rrc_week(gateway.read(WEEK), monday_to_friday())
    assert len(gateway.value_puts) == 1
    assert coordinator.data[WEEK].available is False
    # A later regular reading that shows the week confirms it (late_check).
    assert coordinator.rrc_write_stats.awaiting() == 1
    gateway.payloads[WEEK]["value"] = gateway.value_puts[0][1]
    coordinator.rrc_write_stats.observe(gateway.read(WEEK), monotonic())
    assert coordinator.rrc_write_stats.awaiting() == 0


@pytest.mark.parametrize("failure", ALL_FAILURES)
async def test_the_week_is_sent_once_whatever_the_answer(gateway, failure):
    gateway.client.put_resource_value.side_effect = write_error(failure, WEEK)
    expected = (
        WriteRefused
        if isinstance(failure, int) and failure in REFUSED_STATUSES
        else RateLimited
        if failure == RATE_LIMIT_STATUS
        else WriteNotConfirmed
    )
    with pytest.raises(expected):
        await gateway.coordinator.async_write_rrc_week(
            gateway.read(WEEK), monday_to_friday()
        )
    assert gateway.client.put_resource_value.await_count == 1
    # The fresh week before; a read-back only where the contract reads.
    assert (len(gateway.gets) > 1) is reads_back_after(failure)


# The dialog --------------------------------------------------------------------


async def open_schedule(flow):
    first = await flow.async_step_rrc_programs()
    options = next(iter(first["data_schema"].schema.values())).config["options"]
    return await flow.async_step_rrc_programs({"program": options[1]["value"]})


async def test_dialog_copies_a_day_after_before_and_after(hass, gateway):
    flow = make_flow(hass, gateway)
    week = await open_schedule(flow)
    actions = week["data_schema"].schema["action"].config
    assert actions["options"] == ["edit", "copy"]
    assert actions["translation_key"] == "rrc_schedule_action"
    copy = await flow.async_step_rrc_schedule({"action": "copy", "day": "mo"})
    assert copy["step_id"] == "rrc_copy"
    targets = copy["data_schema"].schema["days"].config
    assert targets["multiple"] is True
    assert "mo" not in targets["options"]
    refused = await flow.async_step_rrc_copy({"days": []})
    assert refused["errors"] == {"days": "switch_program_day_required"}
    confirm = await flow.async_step_rrc_copy({"days": ["tu", "we", "th", "fr"]})
    assert confirm["step_id"] == "rrc_copy_confirm"
    placeholders = confirm["description_placeholders"]
    assert "**Thursday:** ∅" in placeholders["before"]
    assert "Saturday" not in placeholders["after"]
    assert gateway.puts == 0
    result = await flow.async_step_rrc_copy_confirm({})
    assert await outcome(hass, result) == "rrc_schedule_saved"
    ((path, _body),) = gateway.value_puts
    assert path == WEEK


async def test_dialog_copying_an_empty_day_notes_it(hass, gateway):
    flow = make_flow(hass, gateway)
    await open_schedule(flow)
    await flow.async_step_rrc_schedule({"action": "copy", "day": "th"})
    confirm = await flow.async_step_rrc_copy({"days": ["sa"]})
    assert "not confirmed" in confirm["description_placeholders"]["note"]


async def test_dialog_copy_without_a_change_sends_nothing(hass, gateway):
    flow = make_flow(hass, gateway)
    await open_schedule(flow)
    await flow.async_step_rrc_schedule({"action": "copy", "day": "sa"})
    shown = await flow.async_step_rrc_copy({"days": ["su"]})
    assert shown["errors"] == {"base": "switch_program_no_changes"}
    assert gateway.puts == 0


@pytest.mark.parametrize(
    ("status", "key"),
    [
        (400, "switch_program_rejected"),
        (403, "switch_program_rejected"),
        (412, "write_refused_precondition"),
    ],
)
async def test_dialog_shows_a_refused_week(hass, gateway, status, key):
    """A refused week names a missing precondition (HTTP 412) like the other
    write paths."""
    flow = make_flow(hass, gateway)
    await open_schedule(flow)
    await flow.async_step_rrc_schedule({"action": "copy", "day": "mo"})
    await flow.async_step_rrc_copy({"days": ["tu"]})
    gateway.client.put_resource_value.side_effect = write_error(status, WEEK)
    result = await flow.async_step_rrc_copy_confirm({})
    assert result["step_id"] == "rrc_copy_confirm"
    assert result["errors"] == {"base": key}
    assert gateway.client.put_resource_value.await_count == 1


async def test_a_read_only_week_offers_no_copy(hass, gateway):
    gateway.change(WEEK, writeable=False)
    gateway.refresh()
    flow = make_flow(hass, gateway)
    week = await open_schedule(flow)
    assert week["step_id"] == "rrc_readonly"
    assert "action" not in {str(key) for key in week["data_schema"].schema}
