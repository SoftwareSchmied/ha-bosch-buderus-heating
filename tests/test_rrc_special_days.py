"""P07.5: special days of a room controller in the options dialog.

A new special day starts as an absence, like the app; it can also run like
a weekday (``Mo`` to ``Su``), and an existing one can change its type. The
dialog writes through the calendar's write: fresh lists, no overlap, one
POST or PUT, read back by the fields. Every value is synthetic.
"""

from __future__ import annotations

import base64
from dataclasses import replace

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.config_flow import BoschBuderusOptionsFlow
from tests.helpers.options_menu import outcome
from tests.helpers.rrc_absence import EventCloud, setup, teardown
from tests.test_rrc_events import legacy_setup_path, today  # noqa: F401

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


def make_flow(hass: HomeAssistant, entry) -> BoschBuderusOptionsFlow:
    flow = BoschBuderusOptionsFlow(entry)
    flow.hass = hass
    return flow


async def open_special_days(flow):
    first = await flow.async_step_rrc_programs()
    options = first["data_schema"].schema["program"].config["options"]
    key = next(item["value"] for item in options if item["value"].startswith("events:"))
    days = await flow.async_step_rrc_programs({"program": key})
    assert days["step_id"] == "rrc_special_days"
    return days


async def open_day(flow, event="new"):
    await open_special_days(flow)
    form = await flow.async_step_rrc_special_days({"event": event})
    assert form["step_id"] == "rrc_special_day"
    return form


def entry_values(**values):
    return {
        "type": "away",
        "name": "Feiertag",
        "start": "2027-05-01",
        "end": "2027-05-01",
        **values,
    }


@pytest.fixture
async def system(hass: HomeAssistant):
    cloud = EventCloud()
    entry, coordinator, _clock, _sleeps, stack = await setup(hass, cloud)
    try:
        yield cloud, entry, coordinator
    finally:
        await teardown(hass, entry, stack)


async def test_a_holiday_run_like_sunday_is_created_with_one_post(hass, system):
    cloud, entry, _coordinator = system
    flow = make_flow(hass, entry)
    form = await open_day(flow)
    defaults = {str(key): key.default() for key in form["data_schema"].schema}
    # A new special day starts as an absence, like the app.
    assert defaults["type"] == "away"
    confirm = await flow.async_step_rrc_special_day(entry_values(type="su"))
    assert confirm["step_id"] == "rrc_special_day_confirm"
    assert confirm["description_placeholders"]["before"] == "∅"
    assert "Like Sunday" in confirm["description_placeholders"]["after"]
    assert cloud.written() == []
    result = await flow.async_step_rrc_special_day_confirm({})
    assert await outcome(hass, result) == "rrc_special_day_saved"
    assert cloud.written() == [
        (
            "POST",
            "/events",
            [
                {
                    "name": base64.b64encode(b"Feiertag").decode(),
                    "start": "2027-05-01",
                    "end": "2027-05-01",
                    "type": "Su",
                }
            ],
        )
    ]


@pytest.mark.parametrize(
    ("key", "wire"),
    [
        ("mo", "Mo"),
        ("tu", "Tu"),
        ("we", "We"),
        ("th", "Th"),
        ("fr", "Fr"),
        ("sa", "Sa"),
        ("su", "Su"),
        ("away", "away"),
    ],
)
async def test_every_type_is_sent_as_the_controller_names_it(hass, system, key, wire):
    cloud, entry, _coordinator = system
    flow = make_flow(hass, entry)
    await open_day(flow)
    await flow.async_step_rrc_special_day(entry_values(type=key))
    result = await flow.async_step_rrc_special_day_confirm({})
    assert await outcome(hass, result) == "rrc_special_day_saved"
    ((method, path, body),) = cloud.written()
    assert (method, path, body[0]["type"]) == ("POST", "/events", wire)


async def test_the_type_of_an_absence_changes_with_one_put(hass, system):
    cloud, entry, coordinator = system
    flow = make_flow(hass, entry)
    await open_special_days(flow)
    days = await flow.async_step_rrc_programs({"program": "events:1"})
    options = days["data_schema"].schema["event"].config["options"]
    assert [item["value"] for item in options][:2] == ["back", "new"]
    away = next(
        item["value"]
        for item in options
        if item["value"] not in ("back", "new") and "Away" in item["label"]
    )
    form = await flow.async_step_rrc_special_days({"event": away})
    defaults = {str(key): key.default() for key in form["data_schema"].schema}
    assert defaults["type"] == "away"
    unchanged = await flow.async_step_rrc_special_day(defaults)
    assert unchanged["errors"] == {"base": "switch_program_no_changes"}
    confirm = await flow.async_step_rrc_special_day({**defaults, "type": "mo"})
    assert "Like Monday" in confirm["description_placeholders"]["after"]
    result = await flow.async_step_rrc_special_day_confirm({})
    assert await outcome(hass, result) == "rrc_special_day_saved"
    ((method, path, body),) = cloud.written()
    assert (method, path) == ("PUT", f"/events/{away}")
    assert body[0]["type"] == "Mo"
    # The name stays as read when it was not changed.
    listed = coordinator.data["/events/list1"].resource.value
    assert body[0]["name"] in [item["name"] for item in listed]


@pytest.mark.parametrize(
    ("values", "errors"),
    [
        ({"name": ""}, {"name": "rrc_event_invalid_name"}),
        ({"name": "x" * 33}, {"name": "rrc_event_invalid_name"}),
        ({"name": "ä" * 16 + "a"}, {"name": "rrc_event_invalid_name"}),
        ({"name": "bell\x07"}, {"name": "rrc_event_invalid_name"}),
        (
            {"start": "2026-11-01", "end": "2026-11-02"},
            {"base": "rrc_event_invalid_dates"},
        ),
        (
            {"start": "2027-05-03", "end": "2027-05-01"},
            {"base": "rrc_event_invalid_dates"},
        ),
        (
            {"start": "2099-12-31", "end": "2100-01-01"},
            {"base": "rrc_event_invalid_dates"},
        ),
        ({"type": "holiday"}, {"type": "rrc_event_type_invalid"}),
    ],
)
async def test_invalid_entries_are_refused_before_sending(hass, system, values, errors):
    cloud, entry, _coordinator = system
    flow = make_flow(hass, entry)
    await open_day(flow)
    shown = await flow.async_step_rrc_special_day(entry_values(**values))
    assert shown["step_id"] == "rrc_special_day"
    assert shown["errors"] == errors
    assert cloud.written() == []


async def test_a_name_of_32_bytes_with_umlauts_is_sent(hass, system):
    cloud, entry, _coordinator = system
    flow = make_flow(hass, entry)
    await open_day(flow)
    await flow.async_step_rrc_special_day(entry_values(name="ä" * 16))
    await flow.async_step_rrc_special_day_confirm({})
    ((_method, _path, body),) = cloud.written()
    assert base64.b64decode(body[0]["name"]).decode("utf-8") == "ä" * 16


async def test_an_overlap_is_refused_in_the_form(hass, system):
    """The days can be corrected where they were entered; nothing is read
    from the cloud or sent for the check."""
    cloud, entry, _coordinator = system
    flow = make_flow(hass, entry)
    await open_day(flow)
    reads = len(cloud.single)
    result = await flow.async_step_rrc_special_day(
        entry_values(start="2026-12-26", end="2026-12-28")
    )
    assert result["step_id"] == "rrc_special_day"
    assert result["errors"] == {"base": "rrc_event_overlap"}
    assert len(cloud.single) == reads
    fixed = await flow.async_step_rrc_special_day(
        entry_values(start="2026-12-29", end="2026-12-30")
    )
    assert fixed["step_id"] == "rrc_special_day_confirm"
    assert await outcome(hass, await flow.async_step_rrc_special_day_confirm({})) == (
        "rrc_special_day_saved"
    )
    assert cloud.calls["POST", "/events"] == 1


async def test_an_overlap_found_only_when_sending_returns_to_the_filled_form(
    hass, system
):
    """Another event appeared after the form: the write refuses it unsent,
    and the dialog shows the entered values again to correct them."""
    cloud, entry, _coordinator = system
    flow = make_flow(hass, entry)
    await open_day(flow)
    values = entry_values(name="Ostern", start="2027-04-01", end="2027-04-03")
    confirm = await flow.async_step_rrc_special_day(values)
    assert confirm["step_id"] == "rrc_special_day_confirm"
    cloud._create(
        [
            {
                "name": base64.b64encode(b"Fremd").decode(),
                "start": "2027-04-03",
                "end": "2027-04-04",
                "type": "away",
            }
        ]
    )
    result = await flow.async_step_rrc_special_day_confirm({})
    assert result["errors"] == {"base": "rrc_event_overlap"}
    assert result["step_id"] == "rrc_special_day"
    shown = {
        str(key): key.description["suggested_value"]
        for key in result["data_schema"].schema
        if str(key) != "back"
    }
    assert shown == values
    assert cloud.written() == []
    fixed = await flow.async_step_rrc_special_day({**values, "end": "2027-04-02"})
    assert fixed["step_id"] == "rrc_special_day_confirm"
    await flow.async_step_rrc_special_day_confirm({})
    assert cloud.calls["POST", "/events"] == 1


async def test_a_special_day_changed_elsewhere_names_the_special_day(hass, system):
    cloud, entry, _coordinator = system
    flow = make_flow(hass, entry)
    days = await open_special_days(flow)
    listed = [
        item["value"]
        for item in days["data_schema"].schema["event"].config["options"]
        if item["value"] not in ("back", "new")
    ]
    await flow.async_step_rrc_special_days({"event": listed[0]})
    original = flow._rrc_event_original
    await flow.async_step_rrc_special_day(
        {
            **entry_values(),
            "name": "Anders",
            "start": original.fields.start.isoformat(),
            "end": original.fields.end.isoformat(),
        }
    )
    # The event is changed elsewhere before sending.
    path = next(
        list_path
        for list_path in ("/events/list1", "/events/list2", "/events/list3")
        if any(
            item.get("id") == original.identifier
            for item in cloud.tree[list_path].value or ()
        )
    )
    cloud.tree[path] = replace(
        cloud.tree[path],
        value=[
            {**item, "end": "2099-12-31"}
            if item.get("id") == original.identifier
            else item
            for item in cloud.tree[path].value
        ],
    )
    result = await flow.async_step_rrc_special_day_confirm({})
    assert result["step_id"] == "rrc_special_day_confirm"
    assert result["errors"] == {"base": "rrc_event_changed"}
    assert cloud.written() == []


async def test_the_days_of_a_special_day_are_shown_in_the_language(hass, system):
    _cloud, entry, _coordinator = system
    await hass.config.async_update(language="de")
    flow = make_flow(hass, entry)
    await open_day(flow)
    confirm = await flow.async_step_rrc_special_day(
        entry_values(start="2027-05-01", end="2027-05-03")
    )
    assert confirm["description_placeholders"]["after"] == (
        r"Feiertag \(2027-05-01 bis 2027-05-03, Abwesend\)"
    )
    single = make_flow(hass, entry)
    await open_day(single)
    one_day = await single.async_step_rrc_special_day(entry_values())
    assert one_day["description_placeholders"]["after"] == (
        r"Feiertag \(2027-05-01, Abwesend\)"
    )


async def test_an_open_earlier_write_blocks_the_next_one(hass, system):
    cloud, entry, _coordinator = system
    cloud.timeout_after_write["/events"] = True
    cloud.adopt_after["/events/list1"] = 99
    flow = make_flow(hass, entry)
    await open_day(flow)
    await flow.async_step_rrc_special_day(entry_values())
    first = await flow.async_step_rrc_special_day_confirm({})
    assert first["errors"] == {"base": "rrc_not_confirmed"}
    flow = make_flow(hass, entry)
    await open_day(flow)
    await flow.async_step_rrc_special_day(
        entry_values(name="Ostern", start="2027-04-01", end="2027-04-01")
    )
    second = await flow.async_step_rrc_special_day_confirm({})
    assert second["errors"] == {"base": "rrc_event_pending"}
    assert cloud.calls["POST", "/events"] == 1


async def test_an_unreadable_list_sends_nothing(hass, system):
    cloud, entry, _coordinator = system
    flow = make_flow(hass, entry)
    await open_day(flow)
    await flow.async_step_rrc_special_day(entry_values())
    cloud.down["/events/list2"] = 500
    result = await flow.async_step_rrc_special_day_confirm({})
    assert result["errors"] == {"base": "rrc_event_lists_unreadable"}
    assert cloud.written() == []


async def test_a_refused_post_is_shown_and_not_repeated(hass, system):
    from tests.helpers.write_contract import write_error

    cloud, entry, _coordinator = system
    cloud.post_error = write_error(400, "/events")
    flow = make_flow(hass, entry)
    await open_day(flow)
    await flow.async_step_rrc_special_day(entry_values())
    result = await flow.async_step_rrc_special_day_confirm({})
    assert result["errors"] == {"base": "rrc_event_rejected"}
    assert cloud.calls["POST", "/events"] == 1


async def test_no_special_days_without_readable_lists(hass, system):
    cloud, entry, coordinator = system
    cloud.down["/events/list2"] = 500
    coordinator.data = {
        path: snapshot
        for path, snapshot in coordinator.data.items()
        if path != "/events/list2"
    }
    flow = make_flow(hass, entry)
    assert flow._rrc_event_choices() == {}
