"""The prices of the variable tariff of a K30/K40 (F-07, L-44, L-45) and the
hint of a refused hybrid strategy (L-03).

Every value is synthetic (prices, times and entries are made up). The price
list of the day is read in real coordinator cycles with a client that
answers or fails.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import tbso_hours, variable_tariff_day
from custom_components.bosch_buderus_heating import variable_tariff_prices as prices
from custom_components.bosch_buderus_heating.circuit_control_writes import (
    circuit_control_diagnostics,
)
from custom_components.bosch_buderus_heating.pointt import (
    PointTClient,
    RateLimited,
    ResourceNotFound,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.models import BatchItemResult
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    build_sensor_descriptions,
)
from tests.circuit_control_helpers import coordinator_for
from tests.test_pointt_transport_and_client import serve

INFO = prices.PRICE_INFO_PATH
LEVEL = prices.PRICE_LEVEL_PATH
SUPPORT = prices.SUPPORT_STATUS_PATH
NOW = datetime(2026, 11, 20, 13, 30)
COMPONENT = Path(__file__).parents[1] / "custom_components/bosch_buderus_heating"


def entry(hour, price, indication=0, status="ok", day="2026-11-20"):
    return {
        "validFrom": f"{day}T{hour:02d}:00:00",
        "validTo": f"{day}T{hour:02d}:59:59"
        if hour == 23
        else f"{day}T{hour + 1:02d}:00:00",
        "price": price,
        "indication": indication,
        "status": status,
    }


def price_list(values=None, day="2026-11-20", **extra):
    items = (
        values
        if values is not None
        else [
            entry(
                hour,
                round(0.1 + hour / 100, 2),
                -1 if hour < 6 else 1 if hour > 17 else 0,
            )
            for hour in range(24)
        ]
    )
    return parse_resource(
        {
            "id": INFO,
            "type": "stringMap",
            "values": items,
            "unitOfMeasure": "SEK/kWh",
            "writeable": 0,
            **extra,
        }
    )


def level_reading(value):
    return parse_resource({"id": LEVEL, "type": "floatValue", "value": value})


def support(*values):
    return parse_resource(
        {
            "id": SUPPORT,
            "type": "arrayData",
            "values": list(values),
            "allowedValues": [
                "not_supported",
                "vta_gateway",
                "blocked",
                "in_evaluation",
            ],
        }
    )


def sensors(resources):
    return {item.key: item for item in build_sensor_descriptions(resources)}


@pytest.fixture
def now(hass, freezer):
    freezer.move_to(dt_util.as_utc(NOW.replace(tzinfo=dt_util.get_default_time_zone())))
    return freezer


# --- L-44: the price level -----------------------------------------------------


@pytest.mark.parametrize(
    ("value", "level"),
    [
        (-1, "low"),
        (-1.0, "low"),
        ("-1", "low"),
        (1, "high"),
        (0, "neutral"),
        (2.0, "neutral"),
        (-2, "neutral"),
        (None, None),
        (True, None),
        ("x", None),
        (float("nan"), None),
    ],
)
def test_the_level_is_read_like_the_app(value, level):
    assert prices.level(value) == level


def test_the_level_is_a_sensor_next_to_the_number():
    chosen = sensors({LEVEL: level_reading(-1.0)})
    assert set(chosen) == {
        "system:variableTariff:currentPriceCatagorization",
        "system:variableTariff:currentPriceCatagorization:price_level",
    }
    item = chosen["system:variableTariff:currentPriceCatagorization:price_level"]
    assert item.device_class is SensorDeviceClass.ENUM
    assert item.options == ["low", "neutral", "high"]
    assert item.translation_key == "price_level"
    assert item.state_class is None
    # The number keeps its statistics.
    number = chosen["system:variableTariff:currentPriceCatagorization"]
    assert number.device_class is None


@pytest.mark.parametrize(
    ("value", "state"), [(-1.0, "low"), (1.0, "high"), (0.0, "neutral"), ("x", None)]
)
async def test_the_level_sensor_shows_the_level(hass, value, state):
    reading = (
        parse_resource({"id": LEVEL, "type": "floatValue", "value": value})
        if not isinstance(value, str)
        else parse_resource({"id": LEVEL, "type": "stringValue", "value": value})
    )
    coordinator = coordinator_for(hass, {LEVEL: reading}, device_type="K40")
    description = sensors({LEVEL: level_reading(0.0)})[
        "system:variableTariff:currentPriceCatagorization:price_level"
    ]
    entity = BoschBuderusSensor(coordinator, description)
    entity.hass = hass
    assert entity.native_value == state


# --- F-07: the entry valid now -------------------------------------------------


def test_the_price_list_gives_one_sensor_per_part():
    chosen = sensors({INFO: price_list()})
    keys = {f"system:variableTariff:priceInfo:{key}" for key in prices.ENTRY_KEYS}
    assert set(chosen) == keys
    price = chosen["system:variableTariff:priceInfo:price"]
    assert price.entity_registry_enabled_default is True
    assert price.state_class is SensorStateClass.MEASUREMENT
    assert price.native_unit_of_measurement == "SEK/kWh"
    for key in ("indication", "status", "validFrom", "validTo"):
        assert (
            chosen[
                f"system:variableTariff:priceInfo:{key}"
            ].entity_registry_enabled_default
            is False
        )
    assert chosen["system:variableTariff:priceInfo:indication"].options == list(
        prices.LEVELS
    )
    assert chosen["system:variableTariff:priceInfo:status"].options == list(
        prices.STATUSES
    )
    assert (
        chosen["system:variableTariff:priceInfo:validFrom"].device_class
        is SensorDeviceClass.TIMESTAMP
    )
    # A plain text of another shape stays one reading.
    text = parse_resource({"id": INFO, "type": "stringValue", "value": "x"})
    assert set(sensors({INFO: text})) == {"system:variableTariff:priceInfo"}


def _entities(hass, coordinator):
    chosen = sensors({INFO: price_list()})
    result = {}
    for key in prices.ENTRY_KEYS:
        entity = BoschBuderusSensor(
            coordinator, chosen[f"system:variableTariff:priceInfo:{key}"]
        )
        entity.hass = hass
        result[key] = entity
    return result


@pytest.mark.usefixtures("now")
async def test_the_sensors_show_the_entry_valid_now(hass):
    coordinator = coordinator_for(hass, {INFO: price_list()}, device_type="K40")
    shown = _entities(hass, coordinator)
    zone = dt_util.get_default_time_zone()
    assert shown["price"].native_value == 0.23
    assert shown["indication"].native_value == "neutral"
    assert shown["status"].native_value == "ok"
    assert shown["validFrom"].native_value == datetime(2026, 11, 20, 13, tzinfo=zone)
    assert shown["validTo"].native_value == datetime(2026, 11, 20, 14, tzinfo=zone)
    attributes = shown["price"].extra_state_attributes
    assert len(attributes["prices_today"]) == 24
    assert attributes["prices_today"][0]["price"] == 0.1
    assert "prices_today" in shown["price"]._unrecorded_attributes
    assert shown["status"].extra_state_attributes in (None, {}) or (
        "prices_today" not in shown["status"].extra_state_attributes
    )


@pytest.mark.usefixtures("now")
async def test_no_entry_valid_now_gives_no_value(hass):
    morning = price_list([entry(hour, 0.2) for hour in range(6)])
    coordinator = coordinator_for(hass, {INFO: morning}, device_type="K40")
    shown = _entities(hass, coordinator)
    assert all(entity.native_value is None for entity in shown.values())


@pytest.mark.usefixtures("now")
async def test_odd_entries_give_no_value_or_unknown(hass):
    odd = price_list(
        [
            {**entry(13, "x"), "indication": "y", "status": "strange"},
            entry(14, 0.3),
        ]
    )
    coordinator = coordinator_for(hass, {INFO: odd}, device_type="K40")
    shown = _entities(hass, coordinator)
    assert shown["price"].native_value is None
    assert shown["indication"].native_value is None
    assert shown["status"].native_value == "unknown"


def test_the_parts_of_an_entry():
    zone = dt_util.get_default_time_zone()
    item = entry(13, "0.25", -1, " missing ")
    assert prices.part_value(item, "price", zone) == 0.25
    assert prices.part_value(item, "indication", zone) == "low"
    assert prices.part_value(item, "status", zone) == "missing"
    assert prices.part_value(None, "price", zone) is None
    assert prices.part_value({"other": [1]}, "other", zone) is None
    assert prices.part_value({"other": "a"}, "other", zone) == "a"
    assert prices.status("") is None and prices.status(3) is None
    assert prices.parse_time("2026-11-20T13:00:00Z", zone) == datetime(
        2026, 11, 20, 13, tzinfo=dt_util.UTC
    )
    assert prices.parse_time("later", zone) is None
    assert prices.parse_time(None, zone) is None
    assert prices.entries(None) == ()
    assert prices.current_entry([{"validFrom": "x"}], dt_util.now(), zone) is None
    assert prices.day_list([{"price": True}], zone) == [
        {"start": None, "end": None, "price": None}
    ]


# --- F-07: the list of the day, read once a day ------------------------------


def _k40(hass, readings):
    coordinator = coordinator_for(hass, readings, device_type="K40")
    coordinator._rebuild_poll_groups()
    client = coordinator.client
    client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
        BatchItemResult(gateway, path, 200, resource=readings[path])
        for path in paths
        if path in readings
    )
    return coordinator


async def _cycle(coordinator):
    coordinator._next_update = {}
    await coordinator.async_refresh()


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock(monkeypatch):
    item = Clock()
    monkeypatch.setattr(variable_tariff_day, "monotonic", item)
    return item


@pytest.mark.usefixtures("now")
async def test_the_list_of_today_is_read_once_a_day(hass, clock, now):
    stale = price_list([entry(hour, 9.0) for hour in range(24)])
    coordinator = _k40(hass, {INFO: stale})
    client = coordinator.client
    client.get_price_info.return_value = price_list()
    await _cycle(coordinator)
    assert client.get_price_info.await_args.args[1:] == (date(2026, 11, 20),)
    shown = _entities(hass, coordinator)
    assert shown["price"].native_value == 0.23  # the list of today counts
    await _cycle(coordinator)
    assert client.get_price_info.await_count == 1
    report = circuit_control_diagnostics(coordinator)["price_day"]
    assert report == {"outcome": "ok", "attempts": 1, "entries": 24}
    # The next day: asked again; until then the regular reading counts.
    now.tick(timedelta(days=1))
    client.get_price_info.return_value = price_list(day="2026-11-21")
    assert shown["price"].native_value is None  # the stale list has no entry
    await _cycle(coordinator)
    assert client.get_price_info.await_count == 2


@pytest.mark.parametrize(
    ("error", "outcome", "retry"),
    [
        (ServiceUnavailable(500), "server_error", True),
        (ResourceNotFound(INFO, 404), "refused", False),
    ],
    ids=["server_error", "refused"],
)
@pytest.mark.usefixtures("now")
async def test_a_failed_list_keeps_the_regular_reading(
    hass, clock, error, outcome, retry
):
    coordinator = _k40(hass, {INFO: price_list()})
    client = coordinator.client
    client.get_price_info.side_effect = error
    await _cycle(coordinator)
    assert coordinator.last_update_success
    assert _entities(hass, coordinator)["price"].native_value == 0.23
    report = circuit_control_diagnostics(coordinator)["price_day"]
    assert report == {"outcome": outcome, "attempts": 1, "entries": None}
    clock.now += 3599
    await _cycle(coordinator)
    assert client.get_price_info.await_count == 1
    clock.now += 2
    client.get_price_info.side_effect = None
    client.get_price_info.return_value = price_list()
    await _cycle(coordinator)
    assert client.get_price_info.await_count == (2 if retry else 1)


@pytest.mark.parametrize(
    "answer",
    [
        price_list([]),
        parse_resource({"id": INFO, "type": "stringValue", "value": "constructed"}),
    ],
    ids=["empty list", "text"],
)
async def test_an_empty_list_or_another_form_is_asked_once_a_day(
    hass, clock, now, answer
):
    """A valid empty list or a text counts as the answer of the day: the
    regular reading stays, and the list is asked once a day only."""
    coordinator = _k40(hass, {INFO: price_list()})
    client = coordinator.client
    client.get_price_info.return_value = answer
    await _cycle(coordinator)
    report = circuit_control_diagnostics(coordinator)["price_day"]
    assert report == {"outcome": "unexpected_form", "attempts": 1, "entries": None}
    assert _entities(hass, coordinator)["price"].native_value == 0.23
    # Hourly cycles for the rest of the day (both clocks move on).
    for _ in range(10):
        clock.now += 3601
        now.tick(timedelta(hours=1))
        await _cycle(coordinator)
    assert dt_util.now().date() == date(2026, 11, 20)
    assert client.get_price_info.await_count == 1
    # The next day: asked once again.
    now.tick(timedelta(days=1))
    await _cycle(coordinator)
    await _cycle(coordinator)
    assert client.get_price_info.await_count == 2


@pytest.mark.usefixtures("now")
async def test_a_rate_limit_pauses_the_cloud_access(hass, clock):
    coordinator = _k40(hass, {INFO: price_list()})
    coordinator.client.get_price_info.side_effect = RateLimited(retry_after=600)
    await _cycle(coordinator)
    assert coordinator._cloud_backoff_until > 0
    assert (
        circuit_control_diagnostics(coordinator)["price_day"]["outcome"]
        == "rate_limited"
    )


@pytest.mark.usefixtures("now")
async def test_no_request_without_the_path_or_on_an_icom_gateway(hass, clock):
    coordinator = _k40(hass, {LEVEL: level_reading(0.0)})
    await _cycle(coordinator)
    coordinator.client.get_price_info.assert_not_awaited()
    icom = coordinator_for(hass, {INFO: price_list()}, device_type="icom")
    assert not variable_tariff_day.applies(icom)
    assert circuit_control_diagnostics(icom)["price_day"] is None


@pytest.mark.usefixtures("socket_enabled")
async def test_the_client_asks_the_list_with_the_day():
    seen: list[tuple[str, str]] = []

    async def handle(request: web.Request) -> web.Response:
        seen.append((request.path, request.query_string))
        return web.json_response(
            {"id": INFO, "type": "stringMap", "values": [entry(1, 0.2)]}
        )

    routes = [("GET", "/gateways/{id}/resource/{tail:.*}", handle)]
    async with serve(routes) as url, aiohttp.ClientSession() as session:
        client = PointTClient(session, "token", base_url=url)
        answer = await client.get_price_info("gw", date(2026, 11, 20))
        with pytest.raises(ValueError):
            await client.get_price_info("gw", datetime(2026, 11, 20))  # type: ignore[arg-type]
    assert answer.path == INFO and len(prices.entries(answer)) == 1
    assert seen == [
        ("/gateways/gw/resource/system/variableTariff/priceInfo", "interval=2026-11-20")
    ]


# --- L-45: the support status ----------------------------------------------------


@pytest.mark.parametrize(
    ("values", "state", "offered"),
    [
        (("vta_gateway",), "vta_gateway", True),
        (("not_supported", "blocked"), "blocked", True),
        (("in_evaluation",), "in_evaluation", False),
        (("not_supported",), "not_supported", False),
        (("in_evaluation", "vta_gateway"), "vta_gateway", True),
        (("blocked", "vta_gateway"), "vta_gateway", True),
        (("in_evaluation", "blocked"), "blocked", True),
        (("supported",), "supported", False),
        (("newState",), "newState", False),
        ((), None, False),
    ],
)
def test_the_support_status(values, state, offered):
    resource = support(*values)
    assert prices.support_state(resource) == state
    assert prices.support_attributes(resource)["offered"] is offered


async def test_the_support_sensor_shows_the_state_and_the_entries(hass):
    resource = support("not_supported", "blocked")
    coordinator = coordinator_for(hass, {SUPPORT: resource}, device_type="K40")
    (description,) = build_sensor_descriptions({SUPPORT: resource})
    assert {"vta_gateway", "blocked", "in_evaluation", "not_supported"} <= set(
        description.options
    )
    entity = BoschBuderusSensor(coordinator, description)
    entity.hass = hass
    assert entity.native_value == "blocked"
    assert entity.extra_state_attributes["offered"] is True
    assert entity.extra_state_attributes["entries"] == ["not_supported", "blocked"]


# --- translations ------------------------------------------------------------------


def test_the_new_texts_exist_in_every_language():
    for path in sorted((COMPONENT / "translations").glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        entity = data["entity"]
        assert set(entity["sensor"]["price_level"]["state"]) == set(prices.LEVELS)
        assert set(entity["sensor"]["price_status"]["state"]) == set(prices.STATUSES)
        assert set(prices.SUPPORT_ORDER) <= set(
            entity["sensor"]["support_status"]["state"]
        )
        assert entity["date"]["hybrid_price_reminder_date"]["name"]
        for key in (
            "tbso_no_tariff",
            "tbso_circuits_not_manual",
            "hybrid_reminder_date_required",
            "hybrid_reminder_date_too_early",
        ):
            assert data["exceptions"][key]["message"]


def test_the_precondition_hint_names_the_price_entities():
    """L-03: the refused hybrid strategy names the app and the price
    entities of the integration (disabled by default)."""
    data = json.loads((COMPONENT / "strings.json").read_text(encoding="utf-8"))
    message = data["exceptions"]["write_refused_precondition"]["message"]
    assert "app" in message and "energy price entities" in message
    assert "disabled by default" in message
    german = json.loads(
        (COMPONENT / "translations/de.json").read_text(encoding="utf-8")
    )
    assert (
        "Energiepreis-Entitäten"
        in german["exceptions"]["write_refused_precondition"]["message"]
    )


def test_the_hours_module_reads_the_prices_shape():
    assert tbso_hours.parse_prices({"recording": [{"y": 1, "c": 2}]}) == (0.5,)
