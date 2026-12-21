"""P13.1: the action set_gateway_clock, through the real write flow.

Every case runs the registered action on a device of the integration
against the real coordinator, its write transaction and the read-back on
the fake gateway of tests/helpers/write_contract.py (one PUT at most, the
refusals and the open outcomes as the real client raises them). Home
Assistant runs in Europe/Berlin with a frozen clock: 09:05:00 UTC is
10:05:00 local time. Every value is synthetic; the write is expected and
untested on a real installation.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import MagicMock
from zoneinfo import ZoneInfo

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.bosch_buderus_heating import gateway_clock
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.gateway_clock_action import (
    SERVICE_SET_GATEWAY_CLOCK,
    async_setup_actions,
)
from custom_components.bosch_buderus_heating.pointt import Gateway, Resource
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.runtime import BoschBuderusRuntimeData
from tests.helpers.rrc_cloud import load_tree
from tests.helpers.write_contract import (
    CONFIRMED,
    DEVIATING,
    MISSING,
    TIMEOUT,
    UNREADABLE,
    ContractGateway,
    contract_coordinator,
)

CLOCK = "/gateway/DateTime"
LOWER = "/gateway/dateTime"
NOW = "2026-11-24T09:05:00+00:00"
LOCAL_NOW = "2026-11-24T10:05:00"
BERLIN = ZoneInfo("Europe/Berlin")

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


def clock(value: object, *, path: str = CLOCK, writeable: int = 1) -> Resource:
    return parse_resource(
        {"id": path, "type": "stringValue", "value": value, "writeable": writeable}
    )


def k40_tree(reading: Resource) -> tuple[Resource, ...]:
    """The K40 capture with its own clock replaced by the given reading."""
    tree = load_tree("captures/k40-cloud-2026-11-05.json")
    tree.pop(LOWER)
    tree[reading.path] = reading
    return tuple(tree.values())


@pytest.fixture
async def berlin(hass, freezer):
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to(NOW)
    async_setup_actions(hass)


def plant(hass, *resources: Resource, device_type: str | None = None):
    """A gateway with these readings, its coordinator and its device."""
    gateway = ContractGateway(*resources)
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    entry = coordinator.config_entry
    entry.runtime_data = BoschBuderusRuntimeData(
        client=gateway.client,
        token_manager=MagicMock(),
        gateways=(Gateway(gateway.gateway_id, device_type=device_type),),
        coordinators=(coordinator,),
    )
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, coordinator.plant_model.gateway_device.identifier)},
    )
    return gateway, coordinator, device.id


async def set_clock(hass, device_id: str, **data):
    return await hass.services.async_call(
        DOMAIN,
        SERVICE_SET_GATEWAY_CLOCK,
        {"device_id": device_id, **data},
        blocking=True,
        return_response=True,
    )


async def refused(hass, device_id: str, key: str, **data) -> None:
    with pytest.raises(ServiceValidationError) as raised:
        await set_clock(hass, device_id, **data)
    assert raised.value.translation_key == key


# ------------------------------------------------------------- pure rules


def test_only_local_time_without_anything_else_is_the_set_form() -> None:
    assert gateway_clock.plain_clock("2026-11-24T10:00:00")
    for value in (
        "2026-11-24T10:00:00+01:00",
        "2026-11-24T10:00:00Z",
        "2026-11-24T10:00:00 Tu",
        "2026-11-24T10:00:00.5",
        "2026-11-24 10:00:00",
        "2026-11-24T10:00",
        " 2026-11-24T10:00:00",
        "2026-13-24T10:00:00",
        "2026-02-30T10:00:00",
        "",
        None,
        1,
    ):
        assert not gateway_clock.plain_clock(value), value


@pytest.mark.parametrize(
    ("seconds", "convention"),
    [
        (0, False),
        (300, False),
        (1800, False),
        (58 * 60, False),
        (59 * 60, True),
        (3600 - 60, True),
        (3600, True),
        (3600 + 120, True),
        (3600 + 121, False),
        (-3600, True),
        (7200 + 60, True),
        (7200 + 300, False),
    ],
)
def test_a_deviation_of_nearly_whole_hours_is_another_convention(
    seconds: int, convention: bool
) -> None:
    assert gateway_clock.hour_convention(seconds) is convention


@pytest.mark.parametrize(
    ("utc", "local"),
    [
        # The night the summer time starts: 02:00 does not exist.
        ("2026-03-29T00:59:30+00:00", "2026-03-29T01:59:30"),
        ("2026-03-29T01:00:30+00:00", "2026-03-29T03:00:30"),
        # The night it ends: 02:30 comes twice.
        ("2026-10-25T00:30:00+00:00", "2026-10-25T02:30:00"),
        ("2026-10-25T01:30:00+00:00", "2026-10-25T02:30:00"),
    ],
)
def test_the_value_is_the_local_time_in_the_set_form(utc: str, local: str) -> None:
    text = gateway_clock.clock_text(datetime.fromisoformat(utc), BERLIN)
    assert text == local
    assert gateway_clock.plain_clock(text)


def test_the_difference_has_no_year_limit_but_needs_the_set_form() -> None:
    at = datetime(2026, 11, 24, 9, 5, tzinfo=UTC)
    assert gateway_clock.difference_seconds("2026-11-24T10:00:00", at, BERLIN) == -300
    old = gateway_clock.difference_seconds("2000-01-01T00:00:00", at, BERLIN)
    assert old is not None and old < -366 * 86400
    assert gateway_clock.difference_seconds("2026-11-24T10:00:00Z", at, BERLIN) is None


@pytest.mark.parametrize(
    "utc",
    [
        # 02:30 comes twice in the night the summer time ends: a clock that
        # is right shows it both times.
        "2026-10-25T00:30:00+00:00",
        "2026-10-25T01:30:00+00:00",
        # The hours before and after.
        "2026-10-24T23:30:00+00:00",
        "2026-10-25T02:30:00+00:00",
        # The night it starts.
        "2026-03-29T00:59:30+00:00",
        "2026-03-29T01:00:30+00:00",
    ],
)
def test_a_right_clock_deviates_by_nothing_at_the_changes(utc: str) -> None:
    at = datetime.fromisoformat(utc)
    text = gateway_clock.clock_text(at, BERLIN)
    assert gateway_clock.difference_seconds(text, at, BERLIN) == 0
    assert gateway_clock.deviation_seconds(text, at, BERLIN) == 0


def test_the_repeated_hour_is_read_the_way_closer_to_the_time() -> None:
    # 01:35 UTC is 02:35 winter time; a gateway at the second 02:30 is 300 s
    # behind, and the first 02:30 (an hour earlier) is not taken.
    at = datetime(2026, 10, 25, 1, 35, tzinfo=UTC)
    assert gateway_clock.difference_seconds("2026-10-25T02:30:00", at, BERLIN) == -300
    assert gateway_clock.deviation_seconds("2026-10-25T02:30:00", at, BERLIN) == -300
    # 00:25 UTC is the first 02:25; a gateway at 02:30 is 300 s ahead.
    at = datetime(2026, 10, 25, 0, 25, tzinfo=UTC)
    assert gateway_clock.difference_seconds("2026-10-25T02:30:00", at, BERLIN) == 300
    # A time of Home Assistant given in local time counts as that moment.
    local = datetime(2026, 10, 25, 2, 5, tzinfo=BERLIN)
    assert gateway_clock.difference_seconds("2026-10-25T03:10:00", local, BERLIN) == (
        7500
    )
    # A reading with its own offset keeps it.
    assert (
        gateway_clock.deviation_seconds("2026-10-25T02:30:00+02:00", at, BERLIN) == 300
    )
    assert (
        gateway_clock.deviation_seconds("2026-10-25T02:30:00+01:00", at, BERLIN) == 3900
    )


# ------------------------------------------------------------- the write


async def test_the_clock_is_set_in_the_repeated_hour_of_the_autumn_change(
    hass, freezer
) -> None:
    """The second 02:30 of the night the summer time ends: a check and a
    change work as at any other time."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    freezer.move_to("2026-10-25T01:30:00+00:00")
    async_setup_actions(hass)
    gateway, _coordinator, device = plant(hass, *k40_tree(clock("2026-10-25T02:30:00")))
    response = await set_clock(hass, device, validate_only=True)
    assert response[device]["deviation_before"] == 0
    assert gateway.write_count() == 0
    gateway.state[CLOCK] = clock("2026-10-25T02:25:00")
    gateway.read_back(CONFIRMED)
    response = await set_clock(hass, device, confirm=True)
    assert gateway.write_count("PUT", CLOCK) == 1
    assert gateway.sent[0].value == "2026-10-25T02:30:00"
    assert response[device]["deviation_before"] == -300
    assert response[device]["deviation_after"] == 0


@pytest.mark.usefixtures("berlin")
@pytest.mark.parametrize("path", [CLOCK, LOWER])
async def test_the_clock_is_set_once_to_the_local_time_and_read_back(
    hass, path: str, caplog
) -> None:
    """Criteria 1 and 2: the K40 tree with a writable clock 300 s behind."""
    gateway, coordinator, device = plant(
        hass, *k40_tree(clock("2026-11-24T10:00:00", path=path))
    )
    gateway.read_back(CONFIRMED)
    response = await set_clock(hass, device, confirm=True)
    assert gateway.write_count() == 1
    assert gateway.write_count("PUT", path) == 1
    assert gateway.sent[0].value == LOCAL_NOW
    assert response == {
        device: {
            "result": "sent",
            "value": LOCAL_NOW,
            "deviation_before": -300,
            "deviation_after": 0,
        }
    }
    # The fresh reading before the write and the read-back.
    assert gateway.reads.count(path) == 2
    assert gateway.read_back_count(path) == 1
    assert coordinator.data[path].resource.value == LOCAL_NOW
    # The device is found without the deprecated set of config entries.
    assert "DeviceEntry.config_entries" not in caplog.text


@pytest.mark.usefixtures("berlin")
async def test_half_an_hour_is_no_other_convention(hass) -> None:
    """Criterion 4."""
    gateway, _, device = plant(hass, clock("2026-11-24T10:35:00"))
    response = await set_clock(hass, device, confirm=True)
    assert response[device]["deviation_before"] == 1800
    assert gateway.write_count("PUT", CLOCK) == 1


@pytest.mark.usefixtures("berlin")
async def test_a_clock_years_off_is_set(hass) -> None:
    """A clock reset to an old date keeps the set form; no rule refuses it."""
    gateway, _, device = plant(hass, clock("2000-01-01T00:00:00"))
    response = await set_clock(hass, device, confirm=True)
    assert gateway.write_count("PUT", CLOCK) == 1
    assert response[device]["deviation_after"] == 0


@pytest.mark.usefixtures("berlin")
@pytest.mark.parametrize(
    ("reading", "key"),
    [
        (clock("2026-11-24T10:00:00", writeable=0), "gateway_clock_not_writable"),
        (clock("2026-11-24T10:00:00+01:00"), "gateway_clock_format_unknown"),
        (clock("2026-11-24T10:00:00 Tu"), "gateway_clock_format_unknown"),
        (clock("2026-11-24T10:00"), "gateway_clock_format_unknown"),
        (clock(42), "gateway_clock_format_unknown"),
        (clock("2026-11-24T11:05:00"), "gateway_clock_convention"),
        (clock("2026-11-24T11:06:00"), "gateway_clock_convention"),
        (clock("2026-11-24T11:04:00"), "gateway_clock_convention"),
        (clock("2026-11-24T09:05:00"), "gateway_clock_convention"),
        (clock("2026-11-24T12:06:00"), "gateway_clock_convention"),
    ],
)
async def test_unclear_clocks_are_refused_without_a_request(
    hass, reading: Resource, key: str
) -> None:
    """Criterion 3: not writable, an offset, a weekday, an hour off."""
    gateway, _, device = plant(hass, reading)
    await refused(hass, device, key, confirm=True)
    assert gateway.write_count() == 0


@pytest.mark.usefixtures("berlin")
async def test_the_real_k40_shape_is_not_offered(hass) -> None:
    """The K40 capture reports its clock with an offset and not writable."""
    tree = load_tree("captures/k40-cloud-2026-11-05.json")
    gateway, _, device = plant(hass, *tree.values())
    await refused(hass, device, "gateway_clock_not_writable", confirm=True)
    assert gateway.write_count() == 0
    # Refused by the reading shown: not even the clock is read again.
    assert gateway.reads == []


@pytest.mark.usefixtures("berlin")
async def test_the_fresh_reading_decides_not_the_last_poll(hass) -> None:
    gateway, _, device = plant(hass, clock("2026-11-24T10:00:00"))
    gateway.state[CLOCK] = clock("2026-11-24T10:00:00+01:00")
    await refused(hass, device, "gateway_clock_format_unknown", confirm=True)
    gateway.state[CLOCK] = clock("2026-11-24T11:05:30")
    await refused(hass, device, "gateway_clock_convention", confirm=True)
    gateway.state[CLOCK] = clock("2026-11-24T10:00:00", writeable=0)
    await refused(hass, device, "gateway_clock_not_writable", confirm=True)
    assert gateway.write_count() == 0
    assert gateway.reads.count(CLOCK) == 3


# --------------------------------------------- R-17: room controller clock


@pytest.mark.parametrize(
    ("value", "form"),
    [
        ("2026-11-24T10:00:00", gateway_clock.ClockForm(None, False)),
        ("2026-11-24T10:00:00+01:00", gateway_clock.ClockForm("+01:00", False)),
        ("2026-11-24T10:00:00Z Tu", gateway_clock.ClockForm("Z", True)),
        ("2026-11-24T10:00:00-03:30 Tu", gateway_clock.ClockForm("-03:30", True)),
        ("2026-11-24T10:00:00 Tu", gateway_clock.ClockForm(None, True)),
        # A weekday that does not match the date, another form: refused.
        ("2026-11-24T10:00:00+01:00 We", None),
        ("2026-11-24T10:00:00+01:00 Tue", None),
        ("2026-11-24 10:00:00+01:00", None),
        ("2026-02-30T10:00:00+01:00", None),
        ("", None),
        (None, None),
    ],
)
def test_a_room_controller_clock_form_is_read_exactly(value, form) -> None:
    assert gateway_clock.clock_form(value) == form


@pytest.mark.parametrize(
    ("form", "text"),
    [
        (gateway_clock.ClockForm(None, False), "2026-11-24T10:05:00"),
        (gateway_clock.ClockForm(None, True), "2026-11-24T10:05:00 Tu"),
        (gateway_clock.ClockForm("+01:00", True), "2026-11-24T10:05:00+01:00 Tu"),
        # The offset the controller reports is kept, the time follows it.
        (gateway_clock.ClockForm("+02:00", False), "2026-11-24T11:05:00+02:00"),
        (gateway_clock.ClockForm("Z", True), "2026-11-24T09:05:00Z Tu"),
        (gateway_clock.ClockForm("-10:00", True), "2026-11-23T23:05:00-10:00 Mo"),
    ],
)
def test_a_room_controller_clock_is_written_in_its_form(form, text) -> None:
    at = datetime(2026, 11, 24, 9, 5, tzinfo=UTC)
    assert gateway_clock.form_clock_text(at, BERLIN, form) == text
    assert gateway_clock.form_difference_seconds(text, at, BERLIN) == 0


def test_the_clock_of_a_room_controller_is_datetime_before_time_current() -> None:
    assert gateway_clock.rrc_clock_path(["/gateway/time/current", CLOCK]) == CLOCK
    assert (
        gateway_clock.rrc_clock_path(["/gateway/time/current"])
        == "/gateway/time/current"
    )
    assert gateway_clock.rrc_clock_path(["/gateway/other"]) is None


@pytest.mark.usefixtures("berlin")
@pytest.mark.parametrize(
    ("path", "reading", "sent"),
    [
        (CLOCK, "2026-11-24T10:00:00+01:00 Tu", "2026-11-24T10:05:00+01:00 Tu"),
        (CLOCK, "2026-11-24T10:00:00", LOCAL_NOW),
        (
            "/gateway/time/current",
            "2026-11-24T10:00:00+01:00",
            "2026-11-24T10:05:00+01:00",
        ),
    ],
)
async def test_a_room_controller_clock_is_set_once_in_its_form(
    hass, path: str, reading: str, sent: str
) -> None:
    gateway, coordinator, device = plant(
        hass, clock(reading, path=path), device_type="rrc2"
    )
    gateway.read_back(CONFIRMED)
    response = await set_clock(hass, device, confirm=True)
    assert gateway.write_count() == 1
    assert gateway.write_count("PUT", path) == 1
    assert gateway.sent[0].value == sent
    assert response[device]["result"] == "sent"
    assert response[device]["deviation_before"] == -300
    assert response[device]["deviation_after"] == 0
    assert gateway.reads.count(path) >= 2
    assert coordinator.data[path].resource.value == sent


@pytest.mark.usefixtures("berlin")
async def test_a_room_controller_validates_in_its_form_without_a_write(hass) -> None:
    gateway, _, device = plant(
        hass, clock("2026-11-24T10:00:00+01:00 Tu"), device_type="rrc2"
    )
    response = await set_clock(hass, device, validate_only=True)
    assert response[device] == {
        "result": "validated",
        "value": "2026-11-24T10:05:00+01:00 Tu",
        "deviation_before": -300,
    }
    assert gateway.write_count() == 0


@pytest.mark.usefixtures("berlin")
@pytest.mark.parametrize(
    ("reading", "key"),
    [
        ("2026-11-24T10:00:00+01:00 We", "gateway_clock_format_unknown"),
        ("2026-11-24 10:00:00+01:00", "gateway_clock_format_unknown"),
        # Local time reported with UTC's offset: an hour off, refused.
        ("2026-11-24T10:05:00Z Tu", "gateway_clock_convention"),
    ],
)
async def test_a_room_controller_clock_in_another_form_is_refused(
    hass, reading: str, key: str
) -> None:
    gateway, _, device = plant(hass, clock(reading), device_type="rrc2")
    await refused(hass, device, key, confirm=True)
    assert gateway.write_count() == 0


@pytest.mark.usefixtures("berlin")
async def test_a_room_controller_clock_not_writable_is_refused(hass) -> None:
    gateway, _, device = plant(
        hass, clock("2026-11-24T10:00:00+01:00 Tu", writeable=0), device_type="rrc2"
    )
    await refused(hass, device, "gateway_clock_not_writable", confirm=True)
    assert gateway.write_count() == 0
    assert gateway.reads == []


@pytest.mark.usefixtures("berlin")
@pytest.mark.parametrize("mode", [DEVIATING, MISSING])
async def test_a_room_controller_clock_not_read_back_is_not_confirmed(
    hass, mode
) -> None:
    gateway, _coordinator, device = plant(
        hass, clock("2026-11-24T10:00:00+01:00 Tu"), device_type="rrc2"
    )
    gateway.read_back(mode)
    with pytest.raises(HomeAssistantError) as raised:
        await set_clock(hass, device, confirm=True)
    assert raised.value.translation_key == "write_not_confirmed"
    assert gateway.write_count() == 1


@pytest.mark.usefixtures("berlin")
@pytest.mark.parametrize(
    ("failure", "key"),
    [(403, "write_refused"), (429, "write_rate_limited"), (TIMEOUT, None)],
)
async def test_a_room_controller_clock_failure_is_reported_once(
    hass, failure, key
) -> None:
    gateway, _, device = plant(
        hass, clock("2026-11-24T10:00:00+01:00 Tu"), device_type="rrc2"
    )
    gateway.fail_next_write(failure)
    with pytest.raises(HomeAssistantError) as raised:
        await set_clock(hass, device, confirm=True)
    if key is not None:
        assert raised.value.translation_key == key
    assert gateway.write_count() == 1


@pytest.mark.usefixtures("berlin")
async def test_a_gateway_without_a_clock_or_a_known_device_is_refused(hass) -> None:
    gateway, coordinator, device = plant(hass, clock("x", path="/gateway/other"))
    await refused(hass, device, "gateway_clock_not_writable", confirm=True)
    await refused(hass, "no-such-device", "gateway_clock_no_target", confirm=True)
    other = dr.async_get(hass).async_get_or_create(
        config_entry_id=coordinator.config_entry.entry_id,
        identifiers={(DOMAIN, "another-device")},
    )
    await refused(hass, other.id, "gateway_clock_no_target", confirm=True)
    assert gateway.write_count() == 0


@pytest.mark.usefixtures("berlin")
@pytest.mark.parametrize("data", [{}, {"confirm": False}])
async def test_without_confirm_nothing_is_sent(hass, data) -> None:
    gateway, _, device = plant(hass, clock("2026-11-24T10:00:00"))
    await refused(hass, device, "gateway_clock_confirm_required", **data)
    assert gateway.write_count() == 0
    assert gateway.reads == []


@pytest.mark.usefixtures("berlin")
async def test_a_clock_reading_that_is_not_current_is_refused(hass) -> None:
    gateway, coordinator, device = plant(hass, clock("2026-11-24T10:00:00"))
    coordinator.data[CLOCK] = replace(coordinator.data[CLOCK], available=False)
    await refused(hass, device, "gateway_clock_not_readable", confirm=True)
    assert gateway.write_count() == 0


@pytest.mark.usefixtures("berlin")
async def test_validate_only_reads_checks_and_sends_nothing(hass) -> None:
    """Criterion 5."""
    gateway, _, device = plant(hass, clock("2026-11-24T10:00:00"))
    response = await set_clock(hass, device, validate_only=True)
    assert response == {
        device: {
            "result": "validated",
            "value": LOCAL_NOW,
            "deviation_before": -300,
        }
    }
    assert gateway.write_count() == 0
    assert gateway.reads == [CLOCK]
    gateway.state[CLOCK] = clock("2026-11-24T10:00:00+01:00")
    await refused(
        hass, device, "gateway_clock_format_unknown", validate_only=True, confirm=True
    )
    assert gateway.write_count() == 0


# ------------------------------------------------------ failures (criterion 6)


@pytest.mark.usefixtures("berlin")
@pytest.mark.parametrize("deviating", ["2026-11-24T10:06:01", "2026-11-24T10:00:00"])
async def test_a_read_back_beyond_a_minute_is_not_confirmed(hass, deviating) -> None:
    gateway, coordinator, device = plant(hass, clock("2026-11-24T10:00:00"))
    gateway.read_back(DEVIATING, value=deviating)
    with pytest.raises(HomeAssistantError) as raised:
        await set_clock(hass, device, confirm=True)
    assert raised.value.translation_key == "write_not_confirmed"
    assert gateway.write_count() == 1
    assert gateway.read_back_count(CLOCK) == len(coordinator.write_read_back_delays())


@pytest.mark.usefixtures("berlin")
async def test_a_read_back_within_a_minute_is_confirmed(hass) -> None:
    gateway, _, device = plant(hass, clock("2026-11-24T10:00:00"))
    gateway.read_back(DEVIATING, value="2026-11-24T10:05:59")
    response = await set_clock(hass, device, confirm=True)
    assert response[device]["deviation_after"] == 59
    assert gateway.write_count() == 1


@pytest.mark.usefixtures("berlin")
@pytest.mark.parametrize(
    ("status", "key"),
    [
        (400, "write_refused"),
        (403, "write_refused"),
        (412, "write_refused_precondition"),
    ],
)
async def test_a_refusal_is_reported_and_not_read_back(hass, status, key) -> None:
    gateway, _, device = plant(hass, clock("2026-11-24T10:00:00"))
    gateway.fail_next_write(status)
    with pytest.raises(HomeAssistantError) as raised:
        await set_clock(hass, device, confirm=True)
    assert raised.value.translation_key == key
    assert gateway.write_count() == 1
    assert gateway.read_back_count() == 0


@pytest.mark.usefixtures("berlin")
@pytest.mark.parametrize("failure", [TIMEOUT, 408, 500, UNREADABLE])
async def test_an_open_outcome_is_decided_by_the_read_back(hass, failure) -> None:
    gateway, _, device = plant(hass, clock("2026-11-24T10:00:00"))
    gateway.fail_next_write(failure, applied=True)
    response = await set_clock(hass, device, confirm=True)
    assert response[device]["deviation_after"] == 0
    assert gateway.write_count() == 1


@pytest.mark.usefixtures("berlin")
@pytest.mark.parametrize("failure", [TIMEOUT, UNREADABLE])
async def test_a_timeout_not_applied_is_never_sent_again(hass, failure) -> None:
    gateway, coordinator, device = plant(hass, clock("2026-11-24T10:00:00"))
    gateway.fail_next_write(failure, applied=False)
    with pytest.raises(HomeAssistantError) as raised:
        await set_clock(hass, device, confirm=True)
    assert raised.value.translation_key == "write_not_confirmed"
    assert gateway.write_count() == 1
    assert gateway.read_back_count(CLOCK) == len(coordinator.write_read_back_delays())


@pytest.mark.usefixtures("berlin")
async def test_a_failed_read_back_is_not_confirmed(hass) -> None:
    gateway, _, device = plant(hass, clock("2026-11-24T10:00:00"))
    gateway.read_back(MISSING)
    with pytest.raises(HomeAssistantError) as raised:
        await set_clock(hass, device, confirm=True)
    assert raised.value.translation_key == "write_not_confirmed"
    assert gateway.write_count() == 1


@pytest.mark.usefixtures("berlin")
async def test_a_rate_limit_stays_a_rate_limit(hass) -> None:
    gateway, _, device = plant(hass, clock("2026-11-24T10:00:00"))
    gateway.fail_next_write(429)
    with pytest.raises(HomeAssistantError) as raised:
        await set_clock(hass, device, confirm=True)
    assert raised.value.translation_key == "write_rate_limited"
    assert gateway.write_count() == 1
    assert gateway.read_back_count() == 0


@pytest.mark.usefixtures("berlin")
async def test_an_icom_gateway_reads_back_with_its_own_schedule(hass) -> None:
    gateway, coordinator, device = plant(
        hass, clock("2026-11-24T10:00:00"), device_type="icom"
    )
    gateway.read_back(DEVIATING)
    with pytest.raises(HomeAssistantError):
        await set_clock(hass, device, confirm=True)
    assert gateway.sleeps == list(coordinator.write_read_back_delays())
    assert gateway.write_count() == 1
