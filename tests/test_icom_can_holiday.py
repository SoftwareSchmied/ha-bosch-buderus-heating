"""P17b (P17.2 k, U-39): the holiday of a heating circuit on a CAN bus.

Setting a holiday is two writes, one after the other, over the real write
flow: the period first, read back, and only then the switch `ON`, read
back. A failed first step sends nothing more; a failed second step keeps
the period and says so. Expected, untested on a real installation; every
value is synthetic.
"""

from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import pytest
import yaml
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import can_holiday
from custom_components.bosch_buderus_heating.action_targets import (
    OTHER_TARGET_FIELD_NAMES,
)
from custom_components.bosch_buderus_heating.binary_sensor import (
    BoschBuderusCircuitHolidayBinarySensor,
    BoschBuderusHolidayActiveBinarySensor,
)
from custom_components.bosch_buderus_heating.can_holiday_action import (
    SERVICE_SCHEMA,
    SERVICE_SET_CAN_BUS_HOLIDAY,
    async_set_holiday,
    async_setup_actions,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.holidays import (
    circuit_holiday_state,
    parse_holiday_state,
)
from custom_components.bosch_buderus_heating.icom_profile import ICOM_READ_BACK_DELAYS
from custom_components.bosch_buderus_heating.legacy_holidays import (
    is_legacy_holiday_path,
    legacy_active,
)
from custom_components.bosch_buderus_heating.pointt import (
    Resource,
    ResourceMetadata,
)
from tests.helpers.write_contract import (
    REFUSED_STATUSES,
    TIMEOUT,
    UNREADABLE,
    ContractGateway,
    contract_coordinator,
)
from tests.test_icom_legacy_bus_readings import Run, plant

COMPONENT = Path(__file__).parents[1] / "custom_components" / DOMAIN
PERIOD = "/heatingCircuits/hc1/holidayMode/startStop"
SWITCH = "/heatingCircuits/hc1/holidayMode/activated"
OLD = "2030-01-01/2030-01-10"
NEW = "2031-07-01/2031-07-14"
START, END = date(2031, 7, 1), date(2031, 7, 14)


def text(path: str, value: str, *, writable: bool = True) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue", writable=writable),
    )


def gateway_for(bus: str = "CAN", *, switch: str = "OFF", writable: bool = True):
    return ContractGateway(
        text(PERIOD, OLD, writable=writable),
        text(SWITCH, switch, writable=writable),
        text("/system/bus", bus, writable=False),
    )


def puts(gateway: ContractGateway) -> list[tuple[str, object]]:
    return [(item.path, item.value) for item in gateway.sent]


# --- the reading ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("start", "end", "expected"),
    [
        (START, END, NEW),
        (START, START, "2031-07-01/2031-07-01"),
        (END, START, None),
        (date(2011, 12, 31), END, None),
        (START, date(2101, 1, 1), None),
        (date(2016, 1, 1), date(2016, 1, 1), None),
    ],
)
def test_the_period_text(start: date, end: date, expected: str | None) -> None:
    assert can_holiday.period_text(start, end) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [("ON", True), ("on", True), (" Off ", False), ("OFF", False), ("hm1", None)],
)
def test_the_switch_is_read_in_any_case(value: str, expected: bool | None) -> None:
    assert can_holiday.switched_on(text(SWITCH, value)) is expected
    assert can_holiday.switched_on(None) is None
    assert can_holiday.switched_on(Resource(SWITCH)) is None


def circuit(switch: str, period: str = NEW) -> dict[str, Resource]:
    return {SWITCH: text(SWITCH, switch), PERIOD: text(PERIOD, period)}


@pytest.mark.parametrize(
    ("now", "switch", "active"),
    [
        (datetime(2031, 7, 1, 0, 0, tzinfo=UTC), "ON", True),
        (datetime(2031, 7, 13, 23, 59, tzinfo=UTC), "on", True),
        # The last day is not extended to its end (like the app).
        (datetime(2031, 7, 14, 0, 0, tzinfo=UTC), "ON", False),
        (datetime(2031, 6, 30, 23, 59, tzinfo=UTC), "ON", False),
        (datetime(2031, 7, 5, tzinfo=UTC), "OFF", False),
        (datetime(2031, 7, 5, tzinfo=UTC), "maybe", None),
    ],
)
def test_the_holiday_of_a_circuit(
    now: datetime, switch: str, active: bool | None
) -> None:
    state = circuit_holiday_state(circuit(switch), "hc1", now=now)
    assert state.active is active
    if active:
        assert state.period is not None
        assert (state.period.start, state.period.end) == (
            datetime(2031, 7, 1, tzinfo=UTC),
            datetime(2031, 7, 14, tzinfo=UTC),
        )
    else:
        assert state.period is None
    # Without its period the switch alone says nothing more than before.
    alone = circuit_holiday_state({SWITCH: text(SWITCH, switch)}, "hc1", now=now)
    assert alone.active is (False if switch == "OFF" else None)
    assert is_legacy_holiday_path(PERIOD)
    assert not is_legacy_holiday_path("/dhwCircuits/dhw1/holidayMode/startStop")


@pytest.mark.parametrize(
    ("now", "active"),
    [
        (datetime(2031, 6, 30, 23, 59, tzinfo=UTC), False),
        (datetime(2031, 7, 1, 0, 0, tzinfo=UTC), True),
        (datetime(2031, 7, 1, 23, 59, tzinfo=UTC), True),
        (datetime(2031, 7, 2, 0, 0, tzinfo=UTC), False),
    ],
)
def test_a_holiday_of_a_single_day_applies_on_that_day(
    now: datetime, active: bool
) -> None:
    """First and last day the same: the holiday applies for that whole day."""
    state = circuit_holiday_state(
        circuit("ON", "2031-07-01/2031-07-01"), "hc1", now=now
    )
    assert state.active is active
    if active:
        assert state.period is not None
        assert (state.period.start, state.period.end) == (
            datetime(2031, 7, 1, tzinfo=UTC),
            datetime(2031, 7, 2, tzinfo=UTC),
        )


# X74: the gateway's holiday state includes the holidays of the circuits.


@pytest.mark.parametrize(
    ("now", "switch", "active"),
    [
        (datetime(2031, 7, 5, tzinfo=UTC), "ON", True),
        (datetime(2031, 7, 5, tzinfo=UTC), "on", True),
        (datetime(2031, 7, 14, 0, 0, tzinfo=UTC), "ON", False),
        (datetime(2031, 7, 5, tzinfo=UTC), "OFF", False),
        (datetime(2031, 7, 5, tzinfo=UTC), "maybe", None),
    ],
)
def test_the_gateway_state_includes_a_circuit_on_a_can_bus(
    now: datetime, switch: str, active: bool | None
) -> None:
    """Without any holiday slot the gateway follows the circuits (any)."""
    state = parse_holiday_state(circuit(switch), now=now)
    assert state.active is active
    other = "/heatingCircuits/hc2/holidayMode"
    both = {
        **circuit(switch),
        f"{other}/activated": text(f"{other}/activated", "OFF"),
        f"{other}/startStop": text(f"{other}/startStop", NEW),
    }
    # hc2 is off: the gateway is on only while hc1's holiday is.
    assert parse_holiday_state(both, now=now).active is (active is True)


@pytest.mark.parametrize(
    ("value", "active"), [("HM2", True), ("hm2", True), ("OFF", False), ("Off", False)]
)
def test_the_state_of_a_circuit_is_read_in_any_case(value: str, active: bool) -> None:
    path = "/dhwCircuits/dhw1/holidayMode/activated"
    assert legacy_active({path: text(path, value)}) is active
    assert parse_holiday_state({path: text(path, value)}).active is active


def test_a_circuit_on_a_can_bus_follows_the_gateway_clock() -> None:
    """X95: the period is compared with the time on the gateway."""
    home = datetime(2031, 7, 13, 23, 30, tzinfo=UTC)
    ahead = datetime(2031, 7, 14, 0, 30, tzinfo=UTC)
    assert circuit_holiday_state(circuit("ON"), "hc1", now=home).active is True
    state = circuit_holiday_state(circuit("ON"), "hc1", now=home, gateway_now=ahead)
    assert state.active is False
    assert (
        parse_holiday_state(circuit("ON"), now=home, gateway_now=ahead).active is False
    )


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_circuit_shows_its_holiday(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    # A fixed clock on the first of a month before 08:00 UTC: in the time zone
    # of Home Assistant it is still the last day of the month before, and the
    # holiday is read in that time zone.
    freezer.move_to("2026-12-01T03:00:00+00:00")
    tree, forbidden = plant()
    today = dt_util.now().date()
    assert today == date(2026, 11, 30)
    period = can_holiday.period_text(today.replace(day=1), date(today.year + 1, 1, 1))
    assert period is not None
    tree[PERIOD] = replace(tree[PERIOD], value=period)
    tree[SWITCH] = replace(tree[SWITCH], value="ON")
    async with Run(hass, tree, forbidden) as run:
        state = run.state("heatingCircuits:hc1:holiday_active", "binary_sensor")
        assert state.state == "on"
        # X74: the gateway's sensor follows the circuit.
        assert run.state("holiday_active", "binary_sensor").state == "on"
        run.cloud.tree[SWITCH] = replace(run.cloud.tree[SWITCH], value="OFF")
        await run.cycle()
        state = run.state("heatingCircuits:hc1:holiday_active", "binary_sensor")
        assert state.state == "off"
        assert run.state("holiday_active", "binary_sensor").state == "off"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_sensors_follow_the_gateway_clock(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """X95: an hour ahead, the gateway has reached the return day already."""
    zone = dt_util.get_default_time_zone()
    freezer.move_to(datetime(2031, 7, 13, 23, 30, tzinfo=zone))
    ahead = (dt_util.utcnow() + timedelta(hours=1)).isoformat()
    gateway = ContractGateway(
        text(PERIOD, NEW),
        text(SWITCH, "ON"),
        text("/system/bus", "CAN", writable=False),
        text("/gateway/DateTime", ahead, writable=False),
    )
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    circuit_sensor = BoschBuderusCircuitHolidayBinarySensor(coordinator, "hc1")
    gateway_sensor = BoschBuderusHolidayActiveBinarySensor(coordinator)
    assert circuit_sensor.is_on is False
    assert gateway_sensor.is_on is False
    # Without a reading of the gateway clock the time of Home Assistant applies.
    del coordinator.data["/gateway/DateTime"]
    assert circuit_sensor.is_on is True
    assert gateway_sensor.is_on is True


# --- the writes over the real coordinator ----------------------------------------


async def test_the_period_first_then_the_switch(hass: HomeAssistant) -> None:
    gateway = gateway_for()
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    await async_set_holiday(coordinator, "hc1", start=START, end=END, active=True)
    assert puts(gateway) == [(PERIOD, NEW), (SWITCH, "ON")]
    # Each step read fresh before its request and read back after it.
    assert gateway.reads.index(SWITCH) > gateway.reads.index(PERIOD)
    assert gateway.read_back_count(PERIOD) >= 1
    assert gateway.read_back_count(SWITCH) >= 1
    assert set(gateway.sleeps) <= set(ICOM_READ_BACK_DELAYS)
    assert gateway.state[PERIOD].value == NEW
    assert gateway.state[SWITCH].value == "ON"


@pytest.mark.parametrize("status", REFUSED_STATUSES)
async def test_a_refused_period_sends_nothing_more(
    hass: HomeAssistant, status: int
) -> None:
    gateway = gateway_for()
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    gateway.fail_next_write(status, path=PERIOD)
    with pytest.raises(HomeAssistantError) as raised:
        await async_set_holiday(coordinator, "hc1", start=START, end=END, active=True)
    # Reported as refused (412: a missing precondition), not as a failure.
    assert raised.value.translation_key == (
        "write_refused_precondition" if status == 412 else "write_refused"
    )
    assert puts(gateway) == [(PERIOD, NEW)]
    assert gateway.read_back_count() == 0


@pytest.mark.parametrize(
    ("applied", "sent", "key"),
    [
        # The period was taken: the read-back confirms it, the switch follows.
        (True, [(PERIOD, NEW), (SWITCH, "ON")], None),
        # It was not: the read-back never shows it, nothing more is sent.
        (False, [(PERIOD, NEW)], "write_not_confirmed"),
    ],
)
async def test_an_unreadable_answer_is_decided_by_the_read_back(
    hass: HomeAssistant, applied: bool, sent: list, key: str | None
) -> None:
    gateway = gateway_for()
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    gateway.fail_next_write(UNREADABLE, applied=applied, path=PERIOD)
    if key is None:
        await async_set_holiday(coordinator, "hc1", start=START, end=END, active=True)
        assert gateway.state[SWITCH].value == "ON"
    else:
        with pytest.raises(HomeAssistantError) as raised:
            await async_set_holiday(
                coordinator, "hc1", start=START, end=END, active=True
            )
        assert raised.value.translation_key == key
    assert puts(gateway) == sent
    assert gateway.read_back_count(PERIOD) >= 1


async def test_an_unconfirmed_period_sends_nothing_more(hass: HomeAssistant) -> None:
    gateway = gateway_for()
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    gateway.fail_next_write(TIMEOUT, path=PERIOD, applied=False)
    with pytest.raises(HomeAssistantError) as raised:
        await async_set_holiday(coordinator, "hc1", start=START, end=END, active=True)
    assert raised.value.translation_key == "write_not_confirmed"
    assert puts(gateway) == [(PERIOD, NEW)]
    assert gateway.read_back_count(PERIOD) == len(ICOM_READ_BACK_DELAYS)


@pytest.mark.parametrize("failure", [403, 409, TIMEOUT, "ignored"])
async def test_a_failed_switch_keeps_the_period(
    hass: HomeAssistant, failure: int | str
) -> None:
    gateway = gateway_for()
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    if failure == "ignored":
        # Accepted, but the reading never shows it.
        put = gateway.apply
        gateway.apply = lambda method, path, value: (
            None if path == SWITCH else put(method, path, value)
        )
    else:
        gateway.fail_next_write(failure, path=SWITCH)
    with pytest.raises(HomeAssistantError) as raised:
        await async_set_holiday(coordinator, "hc1", start=START, end=END, active=True)
    assert raised.value.translation_key == "legacy_bus_holiday_not_activated"
    # One request per step; the period is not taken back.
    assert puts(gateway) == [(PERIOD, NEW), (SWITCH, "ON")]
    assert gateway.state[PERIOD].value == NEW
    assert gateway.state[SWITCH].value == "OFF"


def _read_as_not_writable(gateway: ContractGateway, path: str) -> None:
    """The gateway reports the setting as no longer writable after the poll
    (the last poll still shows it writable)."""
    current = gateway.state[path]
    gateway.state[path] = replace(
        current, metadata=replace(current.metadata, writable=False)
    )


@pytest.mark.parametrize(
    ("path", "sent", "key"),
    [
        # The period is not written, so nothing at all is sent.
        (PERIOD, [], "legacy_bus_holiday_not_writable"),
        # The period is written once; the switch is not sent.
        (SWITCH, [(PERIOD, NEW)], "legacy_bus_holiday_not_activated"),
    ],
)
async def test_a_setting_read_fresh_as_not_writable_is_not_sent(
    hass: HomeAssistant, path: str, sent: list, key: str
) -> None:
    gateway = gateway_for()
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    _read_as_not_writable(gateway, path)
    with pytest.raises(HomeAssistantError) as raised:
        await async_set_holiday(coordinator, "hc1", start=START, end=END, active=True)
    assert raised.value.translation_key == key
    assert puts(gateway) == sent
    # Each setting was read fresh before its request.
    assert path in gateway.reads


async def test_an_end_read_fresh_as_not_writable_is_not_sent(
    hass: HomeAssistant,
) -> None:
    gateway = gateway_for(switch="ON")
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    _read_as_not_writable(gateway, SWITCH)
    with pytest.raises(ServiceValidationError) as raised:
        await async_set_holiday(coordinator, "hc1", start=None, end=None, active=False)
    assert raised.value.translation_key == "legacy_bus_holiday_not_writable"
    assert gateway.sent == []
    assert gateway.state[SWITCH].value == "ON"


@pytest.mark.parametrize(
    ("period", "switch", "sent"),
    [
        # Both already as asked: nothing is sent.
        (NEW, "ON", []),
        (NEW, "on", []),
        # Only what differs is sent.
        (NEW, "OFF", [(SWITCH, "ON")]),
        (OLD, "ON", [(PERIOD, NEW)]),
    ],
)
async def test_a_value_already_set_is_not_sent_again(
    hass: HomeAssistant, period: str, switch: str, sent: list
) -> None:
    gateway = ContractGateway(
        text(PERIOD, period),
        text(SWITCH, switch),
        text("/system/bus", "CAN", writable=False),
    )
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    await async_set_holiday(coordinator, "hc1", start=START, end=END, active=True)
    assert puts(gateway) == sent
    # Each value was read fresh before the decision.
    assert PERIOD in gateway.reads and SWITCH in gateway.reads


async def test_ending_a_holiday_that_is_off_sends_nothing(hass: HomeAssistant) -> None:
    gateway = gateway_for(switch="Off")
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    await async_set_holiday(coordinator, "hc1", start=None, end=None, active=False)
    assert puts(gateway) == []
    assert SWITCH in gateway.reads


async def test_a_value_already_set_still_needs_the_right_to_write(
    hass: HomeAssistant,
) -> None:
    """The fresh reading decides: a value shown as writable that the gateway
    now reports as read only refuses the action, also when it would not
    change."""
    gateway = ContractGateway(
        text(PERIOD, NEW),
        text(SWITCH, "ON"),
        text("/system/bus", "CAN", writable=False),
    )
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    gateway.state[PERIOD] = text(PERIOD, NEW, writable=False)
    with pytest.raises(ServiceValidationError) as raised:
        await async_set_holiday(coordinator, "hc1", start=START, end=END, active=True)
    assert raised.value.translation_key == "legacy_bus_holiday_not_writable"
    assert puts(gateway) == []


async def test_ending_a_holiday_sends_only_off(hass: HomeAssistant) -> None:
    gateway = gateway_for(switch="ON")
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    await async_set_holiday(coordinator, "hc1", start=None, end=None, active=False)
    assert puts(gateway) == [(SWITCH, "OFF")]
    assert gateway.state[PERIOD].value == OLD


@pytest.mark.parametrize(
    ("bus", "device_type", "writable", "circuit", "key"),
    [
        ("EMS2_0", "icom", True, "hc1", "legacy_bus_holiday_not_supported"),
        ("CAN", "k40", True, "hc1", "legacy_bus_holiday_not_supported"),
        ("CAN", "icom", False, "hc1", "legacy_bus_holiday_not_writable"),
        ("CAN", "icom", True, "hc2", "legacy_bus_holiday_no_circuit"),
        ("CAN", "icom", True, "dhw1", "legacy_bus_holiday_no_circuit"),
    ],
)
async def test_refused_before_any_request(
    hass: HomeAssistant,
    bus: str,
    device_type: str,
    writable: bool,
    circuit: str,
    key: str,
) -> None:
    gateway = gateway_for(bus, writable=writable)
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    with pytest.raises(ServiceValidationError) as raised:
        await async_set_holiday(coordinator, circuit, start=START, end=END, active=True)
    assert raised.value.translation_key == key
    assert gateway.sent == [] and gateway.reads == []


@pytest.mark.parametrize(
    ("start", "end", "key"),
    [
        (None, END, "legacy_bus_holiday_dates_required"),
        (START, None, "legacy_bus_holiday_dates_required"),
        (END, START, "legacy_bus_holiday_invalid_dates"),
    ],
)
async def test_dates_are_checked_before_any_request(
    hass: HomeAssistant, start: date | None, end: date | None, key: str
) -> None:
    gateway = gateway_for()
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    with pytest.raises(ServiceValidationError) as raised:
        await async_set_holiday(coordinator, "hc1", start=start, end=end, active=True)
    assert raised.value.translation_key == key
    assert gateway.sent == [] and gateway.reads == []


async def test_the_action_needs_a_gateway_device(hass: HomeAssistant) -> None:
    async_setup_actions(hass)
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN,
            SERVICE_SET_CAN_BUS_HOLIDAY,
            {"device_id": "unknown", "circuit": "hc1", "active": False},
            blocking=True,
        )
    assert raised.value.translation_key == "legacy_bus_holiday_no_target"


def test_services_yaml_matches_the_schema_and_translations() -> None:
    services = yaml.safe_load((COMPONENT / "services.yaml").read_text("utf-8"))
    action = services[SERVICE_SET_CAN_BUS_HOLIDAY]
    fields = {str(key) for key in SERVICE_SCHEMA.schema} - set(OTHER_TARGET_FIELD_NAMES)
    assert set(action["fields"]) == fields
    assert "target" not in action
    assert action["fields"]["device_id"]["selector"]["device"]["integration"] == DOMAIN
    icons = json.loads((COMPONENT / "icons.json").read_text("utf-8"))
    assert icons["services"][SERVICE_SET_CAN_BUS_HOLIDAY]["service"]
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        data = json.loads((COMPONENT / name).read_text("utf-8"))
        texts = data["services"][SERVICE_SET_CAN_BUS_HOLIDAY]
        assert set(texts["fields"]) == fields, name
        assert texts["name"] and texts["description"], name
        for key in (
            "no_target",
            "not_supported",
            "no_circuit",
            "not_writable",
            "dates_required",
            "invalid_dates",
            "not_activated",
        ):
            assert data["exceptions"][f"legacy_bus_holiday_{key}"]["message"], name
