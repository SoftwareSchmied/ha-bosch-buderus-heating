"""Chaos: the actions of the integration with random and broken data.

The actions of ``services.yaml`` and the actions of Home Assistant on the
entities of the integration (set a value, choose an option, set a
temperature ...) are called on running plants of the golden master with
random targets and data: wrong types, empty, long and odd texts, numbers
beyond every limit, NaN, missing and extra fields. Every call either works
or is refused with a message one can read in every language; nothing ends
in an unexpected error or a traceback in the log; a refused call and a call
that only checks (``validate_only``) send nothing; and nothing sent holds a
number that is no number (NaN, infinity).
"""

from __future__ import annotations

import asyncio
import traceback
from datetime import date, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from hypothesis import HealthCheck, Phase, example, given, settings
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.ha_schema import validation as vol
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from tests import test_x40_golden as golden
from tests.helpers.chaos_external import captured_logs, tracebacks
from tests.helpers.chaos_inputs import (
    OUTCOME,
    PACKAGE_FILES,
    finite,
    junk,
    message_problem,
    numbers,
    running,
    running_wallbox,
    texts,
)
from tests.helpers.rrc_absence import EventCloud
from tests.helpers.rrc_absence import setup as setup_events
from tests.helpers.rrc_absence import teardown as teardown_events
from tests.helpers.rrc_cloud import RrcCloud, with_containers
from tests.test_wallbox_charge_log_action import GW, cloud, started

__all__ = ("cloud",)

pytestmark = [pytest.mark.chaos, pytest.mark.usefixtures("enable_custom_integrations")]

# One example sets up a whole plant and makes several calls: a few in the
# normal run, a hundred per plant in the long run (2000 // 20).
EXAMPLES = max(3, settings.default.max_examples // 20)
SETTINGS = settings(
    max_examples=EXAMPLES,
    # Each example sets up the entry and unloads it again; between examples
    # Home Assistant holds only the unloaded entry and its registry entries.
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
    # An example takes seconds: a problem is reported as found (each call
    # names its data), not shrunk for minutes.
    phases=(Phase.explicit, Phase.reuse, Phase.generate),
)


def _icom_can() -> RrcCloud:
    """The iCom plant of the golden master on a CAN bus, with the holiday of
    its first heating circuit (synthetic)."""
    tree, forbidden = golden._icom_tree()
    for path, value in (
        ("/system/bus", "CAN"),
        ("/heatingCircuits/hc1/holidayMode/startStop", "2030-01-01/2030-01-10"),
        ("/heatingCircuits/hc1/holidayMode/activated", "OFF"),
    ):
        tree[path] = parse_resource(
            {
                "id": path,
                "type": "stringValue",
                "value": value,
                "writeable": int(path != "/system/bus"),
            }
        )
    return RrcCloud(with_containers(tree), forbidden=forbidden, missing_as_500=False)


def _golden(name: str) -> tuple[Any, Gateway]:
    return golden.PLANTS[name].build, golden.PLANTS[name].gateway


PLANTS: dict[str, tuple[Any, Gateway]] = {
    **{
        name: _golden(name)
        for name in (
            "k40_cloud",
            "connectkey_programs_ab",
            "connectkey_zone_climate",
            "rrc_ct200",
            "rrc_tc100",
            "pointt_air_conditioner",
            "icom_gateway",
            "holidays_legacy",
            "wddw2_switch_program",
        )
    },
    "icom_can_holiday": (_icom_can, Gateway(golden.GATEWAY_ID, device_type="icom")),
}

# The normal run: a plant of each kind of action; the long run: all of them.
LONG_RUN = settings.default.max_examples > 100
ACTION_PLANTS = (
    tuple(sorted(PLANTS))
    if LONG_RUN
    else ("icom_can_holiday", "k40_cloud", "pointt_air_conditioner", "rrc_ct200")
)
ENTITY_PLANTS = (
    tuple(sorted(PLANTS))
    if LONG_RUN
    else (
        "connectkey_zone_climate",
        "holidays_legacy",
        "k40_cloud",
        "pointt_air_conditioner",
        "rrc_ct200",
    )
)

ACTIONS = (
    "set_switch_points",
    "start_room_boost",
    "set_gateway_clock",
    "get_wallbox_charge_log",
    "set_can_bus_holiday",
    "create_room_zone",
    "delete_room_zone",
    "remove_room_device",
)
RESPONSE = {
    "set_switch_points": True,
    "start_room_boost": True,
    "set_gateway_clock": True,
    "get_wallbox_charge_log": True,
    "set_can_bus_holiday": False,
    "create_room_zone": True,
    "delete_room_zone": True,
    "remove_room_device": True,
}
DAYS = ("mo", "tu", "we", "th", "fr", "sa", "su")


class Plant:
    """What the calls of a running plant can name."""

    def __init__(self, hass: HomeAssistant, entry: Any) -> None:
        registry = er.async_get(hass)
        self.entities: dict[str, list[str]] = {}
        for item in er.async_entries_for_config_entry(registry, entry.entry_id):
            if item.disabled_by is None:
                self.entities.setdefault(item.domain, []).append(item.entity_id)
        for ids in self.entities.values():
            ids.sort()
        self.devices = sorted(
            device.id
            for device in dr.async_entries_for_config_entry(
                dr.async_get(hass), entry.entry_id
            )
        )
        self.hass = hass

    def ids(self, domain: str) -> list[str]:
        return self.entities.get(domain, [])


# The strategies below draw the same way whatever the plant holds (an index
# picks an entity, an option or a device), so that Hypothesis can replay
# and shrink an example on a plant set up again.
_INDEX = st.integers(0, 2**16)


def _pick(draw: st.DrawFn, items: list[Any], other: Any) -> Any:
    index = draw(_INDEX)
    return items[index % len(items)] if items else other


def _maybe(draw: st.DrawFn, data: dict[str, Any], key: str, value: Any) -> None:
    if draw(st.booleans()):
        data[key] = value


_TIMES = st.one_of(
    st.builds(
        lambda hour, minute: f"{hour:02d}:{minute:02d}",
        st.integers(0, 23),
        st.integers(0, 59),
    ),
    st.integers(-5, 1500),
    texts,
)
_LEVELS = st.one_of(
    st.sampled_from(["eco", "comfort", "comfort2", "on", "off", "Eco", "high"]),
    st.booleans(),
    numbers,
    texts,
)


@st.composite
def _point(draw: st.DrawFn) -> Any:
    if draw(st.integers(0, 4)) == 0:
        return draw(junk)
    point: dict[str, Any] = {}
    _maybe(draw, point, "day", draw(st.sampled_from(DAYS) | texts))
    _maybe(draw, point, "time", draw(_TIMES))
    _maybe(draw, point, "level", draw(_LEVELS))
    if draw(st.integers(0, 6)) == 0:
        point[draw(texts)] = draw(junk)
    return point


_DATES = st.one_of(
    st.dates(min_value=date(1, 1, 1), max_value=date(9999, 12, 31)).map(date.isoformat),
    st.dates(min_value=date(2026, 1, 1), max_value=date(2027, 12, 31)).map(
        date.isoformat
    ),
    st.sampled_from(["0001-01-01", "0001-01-05", "9999-12-31", "2026-11-20"]),
    junk,
)


def _targets(draw: st.DrawFn, plant: Plant, domain: str | None) -> dict[str, Any]:
    kind = draw(st.integers(0, 7))
    other = draw(st.sampled_from(["area_id", "label_id", "floor_id"]))
    wrong = draw(st.sampled_from(["sensor.nowhere", "all", "none"]))
    count = draw(st.integers(0, 2))
    devices = [_pick(draw, plant.devices, "unknown") for _ in range(count)]
    entities = [
        _pick(draw, plant.ids(domain or ""), "sensor.nowhere")
        for _ in range(max(1, count))
    ]
    if kind == 0:
        return {}
    if kind == 1:
        return {other: "x"}
    if kind == 2:
        return {"entity_id": wrong}
    if kind == 3 or domain is None:
        return {"device_id": devices}
    return {"entity_id": entities}


@st.composite
def _action(
    draw: st.DrawFn, plant: Plant
) -> tuple[str, dict[str, Any], dict[str, Any]]:
    """An action of the integration with a target and its data."""
    action = draw(st.sampled_from(ACTIONS))
    data: dict[str, Any] = {}
    flag = st.booleans() | junk
    if action == "set_switch_points":
        target = _targets(draw, plant, "sensor")
        points = st.lists(_point(), max_size=8) | junk
        _maybe(draw, data, "switch_points", draw(points))
        modes = st.sampled_from(["replace_week", "replace_days"]) | texts
        _maybe(draw, data, "mode", draw(modes))
        _maybe(draw, data, "expected", draw(st.lists(_point(), max_size=4) | junk))
        _maybe(draw, data, "validate_only", draw(flag))
    elif action == "start_room_boost":
        target = _targets(draw, plant, "switch")
        zones = [
            _pick(draw, plant.ids("climate"), "climate.nowhere")
            for _ in range(draw(st.integers(0, 3)))
        ]
        _maybe(draw, data, "zones", zones if draw(st.booleans()) else draw(junk))
        _maybe(draw, data, "duration", draw(numbers | texts))
        _maybe(draw, data, "temperature", draw(numbers | texts))
        _maybe(draw, data, "validate_only", draw(flag))
    elif action == "set_gateway_clock":
        target = _targets(draw, plant, None)
        _maybe(draw, data, "confirm", draw(flag))
        _maybe(draw, data, "validate_only", draw(flag))
    elif action == "get_wallbox_charge_log":
        target = _targets(draw, plant, None)
        _maybe(draw, data, "start", draw(_DATES))
        _maybe(draw, data, "end", draw(_DATES))
    elif action in ("create_room_zone", "delete_room_zone", "remove_room_device"):
        # R-19: the single-room control of a zone controller.
        target = _targets(draw, plant, None)
        _maybe(draw, data, "confirm", draw(flag))
        _maybe(draw, data, "name", draw(texts | junk))
        _maybe(draw, data, "icon", draw(texts | junk))
        _maybe(draw, data, "zone", draw(st.integers(-5, 120) | numbers | texts))
        _maybe(draw, data, "radio_device", draw(st.just("device1") | texts | junk))
    else:
        target = _targets(draw, plant, None)
        circuits = st.sampled_from(["hc1", "hc2", " hc1 "]) | texts | junk
        _maybe(draw, data, "circuit", draw(circuits))
        _maybe(draw, data, "start_date", draw(_DATES))
        _maybe(draw, data, "end_date", draw(_DATES))
        _maybe(draw, data, "active", draw(flag))
    if draw(st.integers(0, 9)) == 0:
        data[draw(texts)] = draw(junk)
    return action, target, data


async def _call(
    hass: HomeAssistant,
    cloud: Any,
    domain: str,
    action: str,
    data: dict[str, Any],
    target: dict[str, Any],
    response: bool,
) -> list[str]:
    """One call; the problems it showed."""
    sent = len(cloud.writes)
    problems: list[str] = []
    refused: str | None = None
    try:
        async with asyncio.timeout(30):
            await hass.services.async_call(
                domain,
                action,
                # Home Assistant adds the target to the data it is given.
                dict(data),
                target=target,
                blocking=True,
                return_response=response,
            )
    except TimeoutError:
        problems.append("no answer within 30 s")
        refused = "timeout"
    except vol.Invalid:
        refused = "invalid"
    except HomeAssistantError as err:
        if (problem := message_problem(err)) is not None:
            problems.append(problem)
        refused = str(err.translation_key)
    except Exception as err:
        frames = traceback.extract_tb(err.__traceback__)
        ours = [frame for frame in frames if frame.filename.startswith(PACKAGE_FILES)]
        if ours:
            problems.append(
                f"{type(err).__name__}: {err} ({ours[-1].filename}:{ours[-1].lineno})"
            )
        # Without a step of the integration Home Assistant refused the data
        # itself (such as a moment its calendar cannot convert to local
        # time): not the integration's error.
        refused = type(err).__name__
    new = cloud.writes[sent:]
    if new and refused is not None and not OUTCOME.fullmatch(refused):
        problems.append(f"refused ({refused}) but sent {new}")
    if new and data.get("validate_only") is True:
        problems.append(f"validate_only sent {new}")
    problems.extend(f"sent no number: {item}" for item in new if not finite(item[2]))
    return [f"{domain}.{action} {target} {data!r}: {problem}" for problem in problems]


@pytest.mark.parametrize("name", ACTION_PLANTS)
@SETTINGS
@given(data=st.data())
async def test_the_actions_of_the_integration_with_random_data(
    hass: HomeAssistant, name: str, data: st.DataObject
) -> None:
    build, gateway = PLANTS[name]
    cloud = build()
    problems: list[str] = []
    with captured_logs() as records:
        async with running(hass, cloud, gateway) as entry:
            plant = Plant(hass, entry)
            for _ in range(data.draw(st.integers(1, 6), label="calls")):
                action, target, fields = data.draw(_action(plant), label="call")
                problems += await _call(
                    hass, cloud, DOMAIN, action, fields, target, RESPONSE[action]
                )
    problems += tracebacks(records)
    assert problems == []


# --- the actions of Home Assistant on the entities of the integration --------


ENTITY_DOMAINS = (
    "calendar",
    "number",
    "select",
    "text",
    "time",
    "switch",
    "climate",
    "water_heater",
    "fan",
    "humidifier",
    "button",
)
_ENTITY_ACTIONS: dict[str, tuple[str, ...]] = {
    "calendar": ("create_event",),
    "number": ("set_value",),
    "select": ("select_option",),
    "text": ("set_value",),
    "time": ("set_value",),
    "switch": ("turn_on", "turn_off", "toggle"),
    "button": ("press",),
    "climate": (
        "set_temperature",
        "set_hvac_mode",
        "set_preset_mode",
        "set_fan_mode",
        "set_swing_mode",
        "set_humidity",
        "turn_on",
        "turn_off",
    ),
    "water_heater": (
        "set_temperature",
        "set_operation_mode",
        "turn_on",
        "turn_off",
        "turn_away_mode_on",
    ),
    "fan": ("set_percentage", "set_preset_mode", "turn_on", "turn_off"),
    "humidifier": ("set_humidity", "set_mode", "turn_on", "turn_off"),
}
# The field of each action and the attribute of the entity that offers its
# values (an option list, or the range of a number).
_FIELDS: dict[tuple[str, str], tuple[tuple[str, str | None], ...]] = {
    ("number", "set_value"): (("value", "min:max"),),
    ("select", "select_option"): (("option", "options"),),
    ("text", "set_value"): (("value", None),),
    ("time", "set_value"): (("time", None),),
    ("climate", "set_temperature"): (
        ("temperature", "min_temp:max_temp"),
        ("target_temp_low", "min_temp:max_temp"),
        ("target_temp_high", "min_temp:max_temp"),
        ("hvac_mode", "hvac_modes"),
    ),
    ("climate", "set_hvac_mode"): (("hvac_mode", "hvac_modes"),),
    ("climate", "set_preset_mode"): (("preset_mode", "preset_modes"),),
    ("climate", "set_fan_mode"): (("fan_mode", "fan_modes"),),
    ("climate", "set_swing_mode"): (("swing_mode", "swing_modes"),),
    ("climate", "set_humidity"): (("humidity", "min_humidity:max_humidity"),),
    ("water_heater", "set_temperature"): (
        ("temperature", "min_temp:max_temp"),
        ("operation_mode", "operation_list"),
    ),
    ("water_heater", "set_operation_mode"): (("operation_mode", "operation_list"),),
    ("fan", "set_percentage"): (("percentage", None),),
    ("fan", "set_preset_mode"): (("preset_mode", "preset_modes"),),
    ("humidifier", "set_humidity"): (("humidity", "min_humidity:max_humidity"),),
    ("humidifier", "set_mode"): (("mode", "available_modes"),),
}


_MOMENTS = st.one_of(
    st.datetimes(min_value=datetime(1, 1, 2), max_value=datetime(9999, 12, 30)).map(
        lambda moment: moment.isoformat()
    ),
    st.datetimes(min_value=datetime(2026, 1, 1), max_value=datetime(2027, 12, 31)).map(
        lambda moment: moment.isoformat()
    ),
    st.sampled_from(
        [
            "0001-01-01T00:00:00",
            "0001-01-01T00:30:00+05:00",
            "9999-12-31T23:30:00",
            "9999-12-31T23:30:00-05:00",
            "2026-11-21T00:00:00",
        ]
    ),
)


@st.composite
def _calendar_event(draw: st.DrawFn) -> dict[str, Any]:
    """The data of a new calendar event: whole days or moments."""
    fields: dict[str, Any] = {}
    _maybe(draw, fields, "summary", draw(texts))
    if draw(st.booleans()):
        _maybe(draw, fields, "start_date", draw(_DATES))
        _maybe(draw, fields, "end_date", draw(_DATES))
    else:
        _maybe(draw, fields, "start_date_time", draw(_MOMENTS))
        _maybe(draw, fields, "end_date_time", draw(_MOMENTS))
    _maybe(draw, fields, "description", draw(texts))
    return fields


def _offered(draw: st.DrawFn, attributes: dict[str, Any], source: str | None) -> Any:
    """A value of the field: one the entity offers, near its range, or any."""
    kind = draw(st.integers(0, 2))
    share = draw(st.floats(-0.25, 1.25))
    index = draw(_INDEX)
    other = draw(numbers | texts | junk)
    if kind == 2 or source is None:
        return other
    if ":" in source:
        low, high = (attributes.get(key) for key in source.split(":"))
        if isinstance(low, int | float) and isinstance(high, int | float):
            return low + share * (high - low) if kind == 0 else high
        return other
    values = attributes.get(source)
    if isinstance(values, list) and values:
        return values[index % len(values)]
    return other


@st.composite
def _entity_action(
    draw: st.DrawFn, plant: Plant
) -> tuple[str, str, dict[str, Any], dict[str, Any]]:
    """An action of Home Assistant on an entity of the integration."""
    domains = [domain for domain in ENTITY_DOMAINS if plant.ids(domain)]
    domain = _pick(draw, domains, "sensor")
    entity_id = _pick(draw, plant.ids(domain), "sensor.nowhere")
    action = _pick(draw, list(_ENTITY_ACTIONS.get(domain, ("turn_on",))), "turn_on")
    state = plant.hass.states.get(entity_id)
    attributes = dict(state.attributes) if state is not None else {}
    fields: dict[str, Any] = {}
    for name, source in _FIELDS.get((domain, action), ()):
        _maybe(draw, fields, name, _offered(draw, attributes, source))
    event = draw(_calendar_event())
    if domain == "calendar":
        fields.update(event)
    if draw(st.integers(0, 9)) == 0:
        fields[draw(texts)] = draw(junk)
    return domain, action, {"entity_id": entity_id}, fields


@pytest.mark.parametrize("name", ENTITY_PLANTS)
@SETTINGS
@given(data=st.data())
async def test_the_actions_on_the_entities_with_random_data(
    hass: HomeAssistant, name: str, data: st.DataObject
) -> None:
    build, gateway = PLANTS[name]
    cloud = build()
    problems: list[str] = []
    with captured_logs() as records:
        async with running(hass, cloud, gateway) as entry:
            plant = Plant(hass, entry)
            for _ in range(data.draw(st.integers(1, 6), label="calls")):
                domain, action, target, fields = data.draw(
                    _entity_action(plant), label="call"
                )
                problems += await _call(
                    hass, cloud, domain, action, fields, target, False
                )
    problems += tracebacks(records)
    assert problems == []


# --- a wallbox: its actions and the actions on its entities ------------------

WALLBOXES = ("wallbox_cp0", "wallbox_cp0_control")


@pytest.mark.parametrize("name", WALLBOXES)
@SETTINGS
@given(data=st.data())
async def test_the_actions_of_a_wallbox_with_random_data(
    hass: HomeAssistant, name: str, data: st.DataObject
) -> None:
    problems: list[str] = []
    with captured_logs() as records:
        async with running_wallbox(hass, name) as (entry, cloud):
            plant = Plant(hass, entry)
            for _ in range(data.draw(st.integers(1, 6), label="calls")):
                if data.draw(st.booleans(), label="own action"):
                    fields: dict[str, Any] = {}
                    _maybe(data.draw, fields, "start", data.draw(_DATES))
                    _maybe(data.draw, fields, "end", data.draw(_DATES))
                    target = _targets(data.draw, plant, None)
                    problems += await _call(
                        hass,
                        cloud,
                        DOMAIN,
                        "get_wallbox_charge_log",
                        fields,
                        target,
                        True,
                    )
                    continue
                domain, action, target, fields = data.draw(
                    _entity_action(plant), label="call"
                )
                problems += await _call(
                    hass, cloud, domain, action, fields, target, False
                )
    problems += tracebacks(records)
    assert problems == []


# --- the charge log of a wallbox: any period ---------------------------------


async def _wallbox_device(hass: HomeAssistant, freezer: Any) -> str:
    """The device of the wallbox of ``tests/test_wallbox_charge_log_action.py``
    with its history on; set up once for all examples."""
    if not hass.config_entries.async_entries(DOMAIN):
        await started(hass, freezer)
    (device,) = (
        item
        for entry in hass.config_entries.async_entries(DOMAIN)
        for item in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
        if (DOMAIN, GW) in item.identifiers
    )
    return device.id


async def _charge_log(
    hass: HomeAssistant, freezer: Any, cloud: Any, fields: dict[str, Any]
) -> tuple[Any, list[Any]]:
    requests, _ = cloud
    device_id = await _wallbox_device(hass, freezer)
    requests.clear()
    try:
        response = await hass.services.async_call(
            DOMAIN,
            "get_wallbox_charge_log",
            {"device_id": device_id, **fields},
            blocking=True,
            return_response=True,
        )
    except (vol.Invalid, HomeAssistantError) as err:
        return err, list(requests)
    return response, list(requests)


@pytest.mark.parametrize(
    "fields",
    [
        {"end": "0001-01-05"},
        {"start": "0001-01-01", "end": "0001-02-01"},
        {"start": "9999-12-01", "end": "9999-12-31"},
        {"end": "9999-12-31"},
    ],
)
async def test_a_period_at_the_edge_of_the_calendar_is_refused_without_a_request(
    hass: HomeAssistant, freezer: Any, cloud: Any, fields: dict[str, Any]
) -> None:
    """Days at the first or last day a date holds: the period before the end
    or the day after it does not exist, so the period is refused like any
    other period it cannot read, with a message and without a request."""
    freezer.move_to("2026-11-20T10:00:00+00:00")
    error, requests = await _charge_log(hass, freezer, cloud, fields)
    assert isinstance(error, HomeAssistantError)
    assert error.translation_key == "wallbox_charge_log_range"
    assert requests == []


@settings(
    max_examples=settings.default.max_examples,
    # The wallbox is set up once for all examples of the test.
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
@given(start=st.none() | _DATES, end=st.none() | _DATES)
@example(start=None, end="0001-01-05")
@example(start="9999-12-01", end="9999-12-31")
async def test_the_charge_log_of_any_period(
    hass: HomeAssistant, freezer: Any, cloud: Any, start: Any, end: Any
) -> None:
    """Any dates: one request for a period of up to six months, or a refusal
    with a message and no request."""
    freezer.move_to("2026-11-20T10:00:00+00:00")
    fields = {
        key: value
        for key, value in (("start", start), ("end", end))
        if value is not None
    }
    with captured_logs() as records:
        answer, requests = await _charge_log(hass, freezer, cloud, fields)
    assert tracebacks(records) == []
    if isinstance(answer, BaseException):
        assert isinstance(answer, vol.Invalid) or message_problem(answer) is None
        assert requests == []
        return
    ((kind, after, before),) = requests
    assert kind == "chargelog"
    assert timedelta(days=1) <= before - after <= timedelta(days=185)


# --- the calendar of the events of a room controller: any new event ----------


@SETTINGS
@given(event=_calendar_event())
@example(
    event={
        "summary": "Ski",
        "start_date_time": "0001-01-01T00:30:00+05:00",
        "end_date_time": "0001-01-02T00:00:00+05:00",
    }
)
@example(
    event={
        "summary": "Ski",
        "start_date_time": "9999-12-30T00:00:00-05:00",
        "end_date_time": "9999-12-31T23:30:00-05:00",
    }
)
@example(event={"summary": "Ski", "start_date": "9999-12-30", "end_date": "9999-12-31"})
async def test_the_calendar_of_a_room_controller_with_any_new_event(
    hass: HomeAssistant, freezer: Any, event: dict[str, Any]
) -> None:
    """A new event of any dates or moments: sent once or refused with a
    message and nothing sent; no unexpected error, no traceback."""
    freezer.move_to("2026-12-01T12:00:00+00:00")
    cloud = EventCloud()
    with patch(
        "custom_components.bosch_buderus_heating.async_migrate_entry",
        AsyncMock(return_value=True),
    ):
        entry, _coordinator, _clock, _sleeps, stack = await setup_events(hass, cloud)
    try:
        entity_id = er.async_get(hass).async_get_entity_id(
            "calendar", DOMAIN, "gateway-one:events:calendar"
        )
        assert entity_id is not None
        with captured_logs() as records:
            problems = await _call(
                hass,
                cloud,
                "calendar",
                "create_event",
                event,
                {"entity_id": entity_id},
                False,
            )
        problems += tracebacks(records)
        assert len(cloud.written("POST")) <= 1
    finally:
        await teardown_events(hass, entry, stack)
    assert problems == []
