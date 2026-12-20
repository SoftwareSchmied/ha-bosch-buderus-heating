"""P19.3: the action get_wallbox_charge_log in a running Home Assistant.

Synthetic data only; no real wallbox was involved. The client is patched; the
tests record every charge log request with its period.
"""

import copy
import json
import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import pytest
import yaml
from homeassistant.core import SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import wallbox_history
from custom_components.bosch_buderus_heating.action_targets import (
    OTHER_TARGET_FIELD_NAMES,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.bosch_buderus_heating.pointt import AuthenticationError, Gateway
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ResourceNotFound,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.wallbox_charge_log_action import (
    SERVICE_GET_WALLBOX_CHARGE_LOG,
    SERVICE_SCHEMA,
    months_before,
)
from tests.helpers.managed_runtime import wait_for_sources, wallbox_coordinators
from tests.test_wallbox_history import CHARGELOG, ENERGY, PRIVATE, entry

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

ROOT = "custom_components.bosch_buderus_heating"
COMPONENT = Path(__file__).parent.parent / "custom_components" / DOMAIN
FIXTURE = Path(__file__).parent / "fixtures/contracts/pointt-wallbox/cp0-control.json"
GW = "wallbox-A"
NOW = "2026-11-20T10:00:00+00:00"
BERLIN = ZoneInfo("Europe/Berlin")
# R-22: with the cost of the session and its currency.
ALLOWED = {
    "start",
    "end",
    "duration_seconds",
    "energy_kwh",
    "average_power_kw",
    "cost",
    "currency",
}


@pytest.fixture
def cloud():
    data = json.loads(FIXTURE.read_text())
    served = {"chargelog": copy.deepcopy(CHARGELOG), "energyhistory": ENERGY}
    requests = []

    async def section(gateway, name):
        return copy.deepcopy(data[name])

    async def leaf(gateway, path):
        if path not in data["leaves"]:
            raise ResourceNotFound(path, 404)
        return copy.deepcopy(data["leaves"][path])

    async def history(gateway, kind, start, end):
        requests.append((kind, start, end))
        reply = served[kind]
        if isinstance(reply, Exception):
            raise reply
        return copy.deepcopy(reply)

    with (
        patch(
            ROOT + ".PointTClient.get_gateways",
            AsyncMock(return_value=(Gateway(GW, device_type="commodule"),)),
        ),
        patch(ROOT + ".PointTClient.get_wallbox_section", side_effect=section),
        patch(ROOT + ".PointTClient.get_wallbox_leaf", side_effect=leaf),
        patch(
            ROOT + ".PointTClient.get_wallbox_gateway_state",
            AsyncMock(side_effect=ResourceNotFound("gateway", 404)),
        ),
        patch(ROOT + ".PointTClient.get_wallbox_history", side_effect=history),
        patch(ROOT + "._async_load_startup_data", AsyncMock()),
        patch(ROOT + ".async_setup_notifications", AsyncMock(return_value=())),
    ):
        yield requests, served


async def started(hass, freezer, *, history=True):
    freezer.move_to(NOW)
    await hass.config.async_set_time_zone("Europe/Berlin")
    config = entry(hass, history=history)
    assert await hass.config_entries.async_setup(config.entry_id)
    await wait_for_sources(hass, config, 1)
    await hass.async_block_till_done()
    coordinator = wallbox_coordinators(config)[0]
    for _ in range(8):
        await coordinator.async_refresh()
        await hass.async_block_till_done()
    (device,) = [
        item
        for item in dr.async_entries_for_config_entry(
            dr.async_get(hass), config.entry_id
        )
        if (DOMAIN, GW) in item.identifiers
    ]
    return config, coordinator, device.id


async def call(hass, device_id, **fields):
    return await hass.services.async_call(
        DOMAIN,
        SERVICE_GET_WALLBOX_CHARGE_LOG,
        {"device_id": device_id, **fields},
        blocking=True,
        return_response=True,
    )


def charge_log_requests(requests):
    return [item for item in requests if item[0] == "chargelog"]


async def test_the_option_off_refuses_without_a_request(hass, freezer, cloud):
    requests, _ = cloud
    config, _, device_id = await started(hass, freezer, history=False)
    with pytest.raises(ServiceValidationError) as caught:
        await call(hass, device_id)
    assert caught.value.translation_key == "wallbox_history_disabled"
    assert requests == []
    assert await hass.config_entries.async_unload(config.entry_id)


@pytest.mark.parametrize(
    "fields",
    [
        {"start": "2026-05-19", "end": "2026-11-20"},
        {"start": "2026-11-10", "end": "2026-11-09"},
        {"start": "2026-01-01"},
    ],
)
async def test_a_wrong_period_is_refused_without_a_request(
    hass, freezer, cloud, fields
):
    requests, _ = cloud
    config, _, device_id = await started(hass, freezer)
    requests.clear()
    with pytest.raises(ServiceValidationError) as caught:
        await call(hass, device_id, **fields)
    assert caught.value.translation_key == "wallbox_charge_log_range"
    assert requests == []
    assert await hass.config_entries.async_unload(config.entry_id)


async def test_six_months_are_allowed_and_one_request_is_sent(hass, freezer, cloud):
    requests, _ = cloud
    config, coordinator, device_id = await started(hass, freezer)
    requests.clear()
    before = coordinator.history.requests
    response = await call(hass, device_id, start="2026-05-20", end="2026-11-20")
    ((kind, after, until),) = requests
    assert kind == "chargelog"
    assert after == datetime(2026, 5, 20, tzinfo=BERLIN)
    assert until == datetime(2026, 11, 21, tzinfo=BERLIN)
    assert response[device_id]["start"] == "2026-05-20"
    assert response[device_id]["end"] == "2026-11-20"
    assert coordinator.history.requests == before + 1
    assert await hass.config_entries.async_unload(config.entry_id)


async def test_without_dates_the_last_30_days(hass, freezer, cloud):
    requests, _ = cloud
    config, _, device_id = await started(hass, freezer)
    requests.clear()
    await call(hass, device_id)
    ((_, after, until),) = requests
    assert after == datetime(2026, 10, 21, tzinfo=BERLIN)
    assert until == datetime(2026, 11, 21, tzinfo=BERLIN)
    assert await hass.config_entries.async_unload(config.entry_id)


async def test_the_answer_holds_the_allowed_fields_only(hass, freezer, cloud, caplog):
    caplog.set_level(logging.DEBUG)
    config, _, device_id = await started(hass, freezer)
    response = await call(hass, device_id)
    answer = response[device_id]
    assert set(answer) == {"start", "end", "sessions", "truncated", "currency"}
    assert answer["truncated"] is False
    first, second = answer["sessions"]
    assert set(first) == ALLOWED
    assert set(second) == ALLOWED
    assert first == {
        "start": "2026-11-10T08:05:00+01:00",
        "end": "2026-11-10T17:55:00+01:00",
        "duration_seconds": 30000,
        "energy_kwh": 40.5,
        "average_power_kw": 4.86,
        "cost": 11.4,
        "currency": "EUR",
    }
    assert second["average_power_kw"] == round(11.25 / (12000 / 3600), 3)
    # No card, user, session or meter data in the answer, a log or the
    # diagnostics; the diagnostics name the other fields only.
    diagnostics = await async_get_config_entry_diagnostics(hass, config)
    everything = json.dumps([response, diagnostics], default=str) + caplog.text
    for secret in PRIVATE:
        assert secret not in everything
    names = diagnostics["wallboxes"][0]["history"]["chargelog_field_names"]
    assert {"authentication", "guid", "meter"} <= set(names)
    assert "cost" not in names
    assert "11.4" not in json.dumps(diagnostics["wallboxes"][0]["history"])
    assert await hass.config_entries.async_unload(config.entry_id)


@pytest.mark.parametrize(
    ("entry_fields", "expected"),
    [
        ({"chargingDuration": 0, "energy": 5.0}, None),
        ({"energy": 5.0}, None),
        ({"chargingDuration": 1800}, None),
        ({"chargingDuration": 1800, "energy": 5.0}, 10.0),
        ({"chargingDuration": 3600, "energy": 7400, "unitOfMeasure": "Wh"}, 7.4),
    ],
)
async def test_the_average_power_is_energy_by_hours(
    hass, freezer, cloud, entry_fields, expected
):
    _, served = cloud
    served["chargelog"] = {"values": [{"begin": "2026-11-15T10:00:00", **entry_fields}]}
    config, _, device_id = await started(hass, freezer)
    (session,) = (await call(hass, device_id))[device_id]["sessions"]
    assert session["average_power_kw"] == expected
    # A time without an offset is local time of Home Assistant.
    assert session["start"] == "2026-11-15T10:00:00+01:00"
    assert session["end"] is None
    assert await hass.config_entries.async_unload(config.entry_id)


async def test_at_most_2000_sessions_oldest_first(hass, freezer, cloud):
    _, served = cloud
    first = datetime(2026, 6, 1, tzinfo=BERLIN)
    served["chargelog"] = {
        "values": [
            {"begin": (first + timedelta(hours=index)).isoformat(), "energy": 1.0}
            for index in reversed(range(2001))
        ]
        + ["not an entry", {"end": "2026-11-01T10:00:00+01:00"}]
    }
    config, _, device_id = await started(hass, freezer)
    answer = (await call(hass, device_id, start="2026-06-01"))[device_id]
    assert len(answer["sessions"]) == 2000
    assert answer["truncated"] is True
    starts = [session["start"] for session in answer["sessions"]]
    assert starts == sorted(starts)
    assert await hass.config_entries.async_unload(config.entry_id)


@pytest.mark.parametrize(
    ("failure", "key"),
    [
        (ResourceNotFound("x", 404), "wallbox_charge_log_failed"),
        (ServiceUnavailable(503), "wallbox_charge_log_failed"),
        ({"values": "garbled"}, "wallbox_charge_log_failed"),
        (AuthenticationError("expired"), "write_authentication_failed"),
    ],
)
async def test_a_failed_read_is_reported_and_not_repeated(
    hass, freezer, cloud, failure, key
):
    requests, served = cloud
    config, _, device_id = await started(hass, freezer)
    requests.clear()
    served["chargelog"] = failure
    with pytest.raises(HomeAssistantError) as caught:
        await call(hass, device_id)
    assert caught.value.translation_key == key
    assert len(charge_log_requests(requests)) == 1
    assert await hass.config_entries.async_unload(config.entry_id)


async def test_nothing_is_requested_while_the_cloud_is_paused(hass, freezer, cloud):
    requests, _ = cloud
    config, coordinator, device_id = await started(hass, freezer)
    requests.clear()
    with (
        patch.object(
            type(coordinator), "control_status", return_value=("rate_limited", None)
        ),
        pytest.raises(HomeAssistantError) as caught,
    ):
        await call(hass, device_id)
    # The reason of the paused cloud, not a failed read.
    assert caught.value.translation_key == "command_cloud_rate_limited"
    assert requests == []
    assert await hass.config_entries.async_unload(config.entry_id)


async def test_another_device_is_refused(hass, freezer, cloud):
    config, _, _ = await started(hass, freezer)
    with pytest.raises(ServiceValidationError) as caught:
        await call(hass, "not-a-device")
    assert caught.value.translation_key == "wallbox_charge_log_no_target"
    assert await hass.config_entries.async_unload(config.entry_id)


async def test_without_a_known_cost_field_no_cost_anywhere(
    hass, freezer, cloud, monkeypatch
):
    monkeypatch.setattr(wallbox_history, "CHARGELOG_COST_FIELD", None)
    config, _, device_id = await started(hass, freezer)
    answer = (await call(hass, device_id))[device_id]
    assert "currency" not in answer
    assert all("cost" not in session for session in answer["sessions"])
    assert not [
        item
        for item in er.async_get(hass).entities.values()
        if item.unique_id.endswith(":last_session_cost")
    ]
    assert await hass.config_entries.async_unload(config.entry_id)


async def test_with_a_known_cost_field_the_cost_is_shown(hass, freezer, cloud):
    # R-22: cost.total is the cost field.
    config, _, device_id = await started(hass, freezer)
    answer = (await call(hass, device_id))[device_id]
    first, second = answer["sessions"]
    assert first["cost"] == 11.4
    assert second["cost"] is None
    assert answer["currency"] == "EUR"
    (item,) = [
        item
        for item in er.async_get(hass).entities.values()
        if item.unique_id.endswith(":last_session_cost")
    ]
    assert item.disabled_by is not None
    assert item.translation_key == "wallbox_last_session_cost"
    assert await hass.config_entries.async_unload(config.entry_id)


async def test_the_action_is_registered_with_a_required_response(hass, cloud, freezer):
    config, _, _ = await started(hass, freezer)
    assert (
        hass.services.supports_response(DOMAIN, SERVICE_GET_WALLBOX_CHARGE_LOG)
        is SupportsResponse.ONLY
    )
    assert await hass.config_entries.async_unload(config.entry_id)


def test_services_yaml_matches_the_schema_and_translations():
    services = yaml.safe_load((COMPONENT / "services.yaml").read_text("utf-8"))
    action = services[SERVICE_GET_WALLBOX_CHARGE_LOG]
    fields = {str(key) for key in SERVICE_SCHEMA.schema} - set(OTHER_TARGET_FIELD_NAMES)
    assert set(action["fields"]) == fields
    assert "target" not in action
    assert action["fields"]["device_id"]["selector"]["device"]["integration"] == DOMAIN
    icons = json.loads((COMPONENT / "icons.json").read_text("utf-8"))
    assert icons["services"][SERVICE_GET_WALLBOX_CHARGE_LOG]["service"]
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        data = json.loads((COMPONENT / name).read_text("utf-8"))
        texts = data["services"][SERVICE_GET_WALLBOX_CHARGE_LOG]
        assert set(texts["fields"]) == fields, name
        assert texts["name"] and texts["description"], name
        for key in (
            "wallbox_history_disabled",
            "wallbox_charge_log_range",
            "wallbox_charge_log_no_target",
            "wallbox_charge_log_failed",
        ):
            assert data["exceptions"][key]["message"], (name, key)


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        (date(2026, 11, 20), date(2026, 5, 20)),
        (date(2026, 8, 31), date(2026, 2, 28)),
        (date(2026, 3, 31), date(2025, 9, 30)),
        (date(2026, 6, 15), date(2025, 12, 15)),
    ],
)
def test_six_months_before(day, expected):
    assert months_before(day, 6) == expected


async def test_the_action_adds_the_names_of_unread_fields(hass, freezer, cloud):
    _, served = cloud
    config, _, device_id = await started(hass, freezer)
    served["chargelog"] = {
        "values": [{"begin": "2026-11-15T10:00:00", "tariffZone": "zone-private"}]
    }
    await call(hass, device_id)
    diagnostics = await async_get_config_entry_diagnostics(hass, config)
    history = diagnostics["wallboxes"][0]["history"]
    assert "tariffZone" in history["chargelog_field_names"]
    assert "zone-private" not in json.dumps(diagnostics)
    assert await hass.config_entries.async_unload(config.entry_id)
