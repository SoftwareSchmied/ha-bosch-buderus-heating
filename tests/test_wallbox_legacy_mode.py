"""P19.2: the charging mode of a wallbox with software below 4.0.0.

Boost is a mode of its own there, beside manual and solar charging. These
tests play the wallbox with synthetic data and record every request and every
wait; they show the order of the requests, not that a real wallbox behaves
like this (expected, untested on a real wallbox).
"""

from functools import partial
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating.pointt.exceptions import (
    UnexpectedHttpStatus,
    WriteNotConfirmed,
    WriteRejected,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.wallbox_control import (
    COMMAND_SPACING,
    WallboxLimitSkipped,
    WallboxModeIncomplete,
    WallboxRejected,
    async_set_legacy_mode,
    legacy_mode,
)
from custom_components.bosch_buderus_heating.wallbox_entities import (
    SPECS,
    WallboxSelect,
    async_wallbox_call,
    cached_view,
)
from tests.test_wallbox_controls import fixture, wallbox


def _spec(key):
    return next(spec for spec in SPECS if spec.key == key)


def legacy_data(**leaves):
    data = fixture()
    data["info"]["values"]["softwareVersion"] = "3.9.0"
    values = {
        "telemetry/forceActive": "off",
        "conf/chargingStrategy": "default",
        "telemetry/extmeterState": "CONNECTED",
        **leaves,
    }
    for path, value in values.items():
        data["leaves"][path]["value"] = value
    data["conf"]["values"]["chargingStrategy"] = values["conf/chargingStrategy"]
    return data


def play(fake):
    """A wallbox that applies every request at once (also in its objects)."""

    def react(method, target, body):
        if method == "PUT":
            fake.leaf(target, body)
            if target == "conf/chargingStrategy":
                fake.conf(chargingStrategy=body)
        elif target == "limit":
            fake.telemetry(limit=str(body["limit"]))
        elif target == "force/limit":
            fake.leaf("telemetry/forceActive", "on")
        elif target == "force/limitReset":
            fake.leaf("telemetry/forceActive", "off")

    fake.react = react


def recorder(fake):
    async def sleep(seconds):
        fake.calls.append(("SLEEP", seconds))

    return AsyncMock(side_effect=sleep)


def waits_between_requests(fake):
    """The waits between two requests, one sum per gap."""
    gaps = []
    current = None
    for call in fake.calls:
        if call[0] in ("POST", "PUT"):
            if current is not None:
                gaps.append(current)
            current = 0.0
        elif call[0] == "SLEEP" and current is not None:
            current += call[1]
    return gaps


async def legacy(hass, **leaves):
    coordinator, fake = await wallbox(hass, legacy_data(**leaves))
    play(fake)
    return coordinator, fake


# Display ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("leaves", "conf", "expected"),
    [
        ({"telemetry/forceActive": "on"}, {}, "boost"),
        (
            {"telemetry/forceActive": "on", "conf/chargingStrategy": "solar-eco"},
            {"chargingStrategy": "solar-eco"},
            "boost",
        ),
        (
            {"conf/chargingStrategy": "solar-eco"},
            {"chargingStrategy": "solar-eco"},
            "solar",
        ),
        (
            {
                "conf/chargingStrategy": "solar-eco",
                "telemetry/extmeterState": "DISCONNECTED",
            },
            {"chargingStrategy": "solar-eco"},
            "manual",
        ),
        ({}, {}, "manual"),
        ({"telemetry/forceActive": "unknown"}, {}, None),
    ],
)
async def test_the_shown_mode_puts_boost_first(hass, leaves, conf, expected):
    coordinator, fake = await legacy(hass, **leaves)
    fake.conf(**conf)
    await coordinator.async_refresh()
    select = WallboxSelect(coordinator, _spec("charging_mode"))
    assert select.current_option == expected
    assert legacy_mode(cached_view(coordinator)) == expected


async def test_the_selection_exists_below_4_only_and_is_enabled(hass):
    coordinator, _ = await legacy(hass)
    view = cached_view(coordinator)
    spec = _spec("charging_mode")
    assert spec.creatable(view)
    # X67: the charging mode is an everyday control and enabled by default.
    assert spec.enabled is True
    # Below 4.0.0 the boost switch and the mode selection from 4.0.0 stay away,
    # while both values are read now.
    assert not _spec("boost").creatable(view)
    assert not _spec("charging_strategy").creatable(view)
    assert coordinator.leaves["telemetry/forceActive"].value == "off"
    assert coordinator.leaves["conf/chargingStrategy"].value == "default"
    data = fixture()
    data["info"]["values"]["softwareVersion"] = "4.0.0"
    newer, _ = await wallbox(hass, data)
    view = cached_view(newer)
    assert not spec.creatable(view)
    assert _spec("boost").creatable(view)
    assert _spec("charging_strategy").creatable(view)


async def test_solar_is_offered_with_a_connected_meter_only(hass):
    coordinator, fake = await legacy(hass)
    select = WallboxSelect(coordinator, _spec("charging_mode"))
    assert select.options == ["manual", "boost", "solar"]
    fake.leaf("telemetry/extmeterState", "ERROR")
    await coordinator.async_refresh()
    coordinator.leaves.pop("telemetry/extmeterState")
    for _ in range(8):
        await coordinator.async_refresh()
    assert select.options == ["manual", "boost"]
    with pytest.raises(WallboxRejected) as caught:
        await async_set_legacy_mode(coordinator, "solar", sleep=recorder(fake))
    assert caught.value.translation_key == "wallbox_meter_missing"
    assert fake.writes() == []


async def test_solar_needs_a_writeable_strategy(hass):
    data = legacy_data()
    data["leaves"]["conf/chargingStrategy"]["writeable"] = 0
    coordinator, fake = await wallbox(hass, data)
    assert WallboxSelect(coordinator, _spec("charging_mode")).options == [
        "manual",
        "boost",
    ]
    with pytest.raises(WallboxRejected) as caught:
        await async_set_legacy_mode(coordinator, "solar", sleep=recorder(fake))
    assert caught.value.translation_key == "wallbox_not_writeable"
    assert fake.writes() == []


# The six changes ----------------------------------------------------------------


async def test_manual_to_boost_reads_info_and_sends_the_hardware_limit(hass):
    coordinator, fake = await legacy(hass)
    await async_set_legacy_mode(coordinator, "boost", sleep=recorder(fake))
    assert fake.writes() == [("POST", "force/limit", {"limit": 16})]
    sent = fake.calls.index(("POST", "force/limit", {"limit": 16}))
    # The info object is read once more right before the request.
    assert fake.calls[sent - 1] == ("GET", "info")
    assert fake.calls[sent + 1 :] == [
        ("SLEEP", 2.0),
        ("GET", "telemetry/forceActive"),
    ]
    assert coordinator.write_counts == {"mode_confirmed": 1}


async def test_boost_to_manual_resets_and_sets_the_reported_current(hass):
    coordinator, fake = await legacy(hass, **{"telemetry/forceActive": "on"})
    fake.telemetry(limit="10")
    await async_set_legacy_mode(coordinator, "manual", sleep=recorder(fake))
    assert fake.writes() == [
        ("POST", "force/limitReset", {}),
        ("POST", "limit", {"limit": 10}),
    ]
    (gap,) = waits_between_requests(fake)
    assert gap >= COMMAND_SPACING
    # The telemetry is read after the five seconds, right before the limit.
    sent = fake.calls.index(("POST", "limit", {"limit": 10}))
    assert fake.calls[sent - 1] == ("GET", "telemetry")
    assert fake.calls[sent - 2][0] == "SLEEP"


async def test_manual_to_solar_and_back(hass):
    coordinator, fake = await legacy(hass)
    await async_set_legacy_mode(coordinator, "solar", sleep=recorder(fake))
    assert fake.writes() == [("PUT", "conf/chargingStrategy", "solar-eco")]
    assert legacy_mode(cached_view(coordinator)) == "solar"
    fake.calls.clear()
    coordinator.last_command = None
    await async_set_legacy_mode(coordinator, "manual", sleep=recorder(fake))
    assert fake.writes() == [
        ("PUT", "conf/chargingStrategy", "default"),
        ("POST", "limit", {"limit": 16}),
    ]
    (gap,) = waits_between_requests(fake)
    assert gap >= COMMAND_SPACING


async def test_boost_to_solar_resets_then_sets_the_strategy(hass):
    coordinator, fake = await legacy(hass, **{"telemetry/forceActive": "on"})
    await async_set_legacy_mode(coordinator, "solar", sleep=recorder(fake))
    assert fake.writes() == [
        ("POST", "force/limitReset", {}),
        ("PUT", "conf/chargingStrategy", "solar-eco"),
    ]
    (gap,) = waits_between_requests(fake)
    assert gap >= COMMAND_SPACING
    assert legacy_mode(cached_view(coordinator)) == "solar"


async def test_solar_to_boost_sets_normal_then_boosts(hass):
    coordinator, fake = await legacy(hass, **{"conf/chargingStrategy": "solar-eco"})
    await async_set_legacy_mode(coordinator, "boost", sleep=recorder(fake))
    assert fake.writes() == [
        ("PUT", "conf/chargingStrategy", "default"),
        ("POST", "force/limit", {"limit": 16}),
    ]
    (gap,) = waits_between_requests(fake)
    assert gap >= COMMAND_SPACING
    sent = fake.calls.index(("POST", "force/limit", {"limit": 16}))
    assert fake.calls[sent - 1] == ("GET", "info")


async def test_the_same_mode_sends_nothing(hass):
    coordinator, fake = await legacy(hass)
    await async_set_legacy_mode(coordinator, "manual", sleep=recorder(fake))
    assert fake.writes() == []
    assert coordinator.write_counts == {"mode_unchanged": 1}


# Refusals and failures ----------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "key"),
    [
        ({"telemetry": {"energymanager": "emma"}}, "wallbox_energy_manager"),
        ({"conf": {"wallboxMode": "follower"}}, "wallbox_group_controlled"),
        ({"conf": {"wallboxMode": "leader"}}, "wallbox_group_controlled"),
        ({"leaf": "unknown"}, "wallbox_value_unavailable"),
    ],
)
async def test_refused_without_sending(hass, change, key):
    coordinator, fake = await legacy(hass)
    fake.telemetry(**change.get("telemetry", {}))
    fake.conf(**change.get("conf", {}))
    if "leaf" in change:
        fake.leaf("telemetry/forceActive", change["leaf"])
    with pytest.raises(WallboxRejected) as caught:
        await async_set_legacy_mode(coordinator, "boost", sleep=recorder(fake))
    assert caught.value.translation_key == key
    assert fake.writes() == []
    await coordinator.async_refresh()
    select = WallboxSelect(coordinator, _spec("charging_mode"))
    assert select._usable(cached_view(coordinator)) is False


async def test_software_4_is_refused_here(hass):
    data = fixture()
    data["info"]["values"]["softwareVersion"] = "4.0.0"
    coordinator, fake = await wallbox(hass, data)
    with pytest.raises(WallboxRejected) as caught:
        await async_set_legacy_mode(coordinator, "boost", sleep=recorder(fake))
    assert caught.value.translation_key == "wallbox_firmware"
    assert fake.writes() == []


async def test_unknown_mode_is_refused(hass):
    coordinator, fake = await legacy(hass)
    with pytest.raises(WriteValidationError):
        await async_set_legacy_mode(coordinator, "eco", sleep=recorder(fake))
    assert fake.calls == []


async def test_boost_without_a_hardware_limit_is_refused_before_sending(hass):
    coordinator, fake = await legacy(hass)
    fake.info(hwCurrentLimit="64")
    with pytest.raises(WallboxRejected) as caught:
        await async_set_legacy_mode(coordinator, "boost", sleep=recorder(fake))
    assert caught.value.translation_key == "wallbox_value_unavailable"
    assert fake.writes() == []


async def test_a_failed_first_step_is_reported_as_itself(hass):
    coordinator, fake = await legacy(hass, **{"telemetry/forceActive": "on"})
    fake.errors["POST force/limitReset"] = UnexpectedHttpStatus(400)
    with pytest.raises(WriteRejected) as caught:
        await async_set_legacy_mode(coordinator, "manual", sleep=recorder(fake))
    assert not isinstance(caught.value, WallboxModeIncomplete)
    assert fake.writes() == [("POST", "force/limitReset", {})]


async def test_an_unconfirmed_first_step_sends_nothing_more(hass):
    coordinator, fake = await legacy(hass, **{"telemetry/forceActive": "on"})
    fake.react = None
    with pytest.raises(WriteNotConfirmed):
        await async_set_legacy_mode(coordinator, "manual", sleep=recorder(fake))
    assert fake.writes() == [("POST", "force/limitReset", {})]


async def test_a_failure_after_the_reset_names_the_state_reached(hass):
    coordinator, fake = await legacy(hass, **{"telemetry/forceActive": "on"})
    fake.errors["POST limit"] = UnexpectedHttpStatus(400)
    with pytest.raises(WallboxModeIncomplete) as caught:
        await async_set_legacy_mode(coordinator, "manual", sleep=recorder(fake))
    assert isinstance(caught.value.__cause__, WriteRejected)
    # Nothing goes back on its own.
    assert fake.writes() == [
        ("POST", "force/limitReset", {}),
        ("POST", "limit", {"limit": 16}),
    ]
    assert coordinator.write_counts == {"mode_incomplete": 1}
    assert legacy_mode(cached_view(coordinator)) == "manual"


async def test_a_refusal_in_the_second_step_is_incomplete_too(hass):
    coordinator, fake = await legacy(hass, **{"conf/chargingStrategy": "solar-eco"})
    # The hardware limit is gone when the info object is read for the boost.
    original = fake.react

    def react(method, target, body):
        original(method, target, body)
        fake.info(hwCurrentLimit=None)

    fake.react = react
    with pytest.raises(WallboxModeIncomplete) as caught:
        await async_set_legacy_mode(coordinator, "boost", sleep=recorder(fake))
    assert isinstance(caught.value.__cause__, WallboxRejected)
    assert fake.writes() == [("PUT", "conf/chargingStrategy", "default")]


@pytest.mark.parametrize("limit", ["0", "5", "64", "10.5", None])
async def test_an_unusable_current_is_left_out_and_reported(hass, limit):
    coordinator, fake = await legacy(hass, **{"telemetry/forceActive": "on"})
    fake.telemetry(limit=limit)
    with pytest.raises(WallboxLimitSkipped):
        await async_set_legacy_mode(coordinator, "manual", sleep=recorder(fake))
    assert fake.writes() == [("POST", "force/limitReset", {})]
    # P63: the first step was confirmed, the second left out.
    assert coordinator.write_counts == {"mode_incomplete": 1}
    (trace,) = coordinator.write_traces.as_dict()["recent"]
    assert trace["result"] == "incomplete"
    assert trace["error"] == "WallboxLimitSkipped"


async def test_a_complete_mode_change_is_traced_as_confirmed(hass):
    coordinator, fake = await legacy(hass, **{"telemetry/forceActive": "on"})
    fake.telemetry(limit="16")
    await async_set_legacy_mode(coordinator, "manual", sleep=recorder(fake))
    assert coordinator.write_counts == {"mode_confirmed": 1}
    (trace,) = coordinator.write_traces.as_dict()["recent"]
    assert trace["result"] == "confirmed"


async def test_the_messages_of_the_selection(hass):
    coordinator, fake = await legacy(hass, **{"telemetry/forceActive": "on"})
    select = WallboxSelect(coordinator, _spec("charging_mode"))
    fake.telemetry(limit=None)
    with (
        patch(
            "custom_components.bosch_buderus_heating.wallbox_entities"
            ".async_set_legacy_mode",
            partial(async_set_legacy_mode, sleep=recorder(fake)),
        ),
        pytest.raises(HomeAssistantError) as caught,
    ):
        await select.async_select_option("manual")
    assert caught.value.translation_key == "wallbox_charging_mode_limit_skipped"
    assert fake.writes() == [("POST", "force/limitReset", {})]
    coordinator.last_command = None
    fake.leaf("telemetry/forceActive", "on")
    fake.telemetry(limit="16")
    fake.errors["POST limit"] = UnexpectedHttpStatus(400)
    with pytest.raises(HomeAssistantError) as caught:
        await async_wallbox_call(
            coordinator,
            async_set_legacy_mode(coordinator, "manual", sleep=recorder(fake)),
        )
    assert caught.value.translation_key == "wallbox_charging_mode_incomplete"
    coordinator.last_command = None
    fake.telemetry(energymanager="emma")
    with pytest.raises(ServiceValidationError) as caught:
        await select.async_select_option("boost")
    assert caught.value.translation_key == "wallbox_energy_manager"


async def test_a_boost_the_wallbox_does_not_show_is_not_confirmed(hass):
    coordinator, fake = await legacy(hass)
    fake.react = None
    with pytest.raises(WriteNotConfirmed):
        await async_set_legacy_mode(coordinator, "boost", sleep=recorder(fake))
    assert fake.writes() == [("POST", "force/limit", {"limit": 16})]


async def test_solar_stays_shown_while_the_strategy_is_not_writeable(hass):
    """A wallbox charging by solar whose strategy is not reported writeable:
    the selection shows solar; no change can be sent from there."""
    data = legacy_data(**{"conf/chargingStrategy": "solar-eco"})
    data["leaves"]["conf/chargingStrategy"]["writeable"] = 0
    coordinator, fake = await wallbox(hass, data)
    select = WallboxSelect(coordinator, _spec("charging_mode"))
    assert select.current_option == "solar"
    assert select.options == ["manual", "boost", "solar"]
    assert select.state == "solar"
    with pytest.raises(WallboxRejected) as caught:
        await async_set_legacy_mode(coordinator, "manual", sleep=recorder(fake))
    assert caught.value.translation_key == "wallbox_not_writeable"
    assert fake.writes() == []


async def test_a_manual_mode_offers_no_solar_without_a_writeable_strategy(hass):
    data = legacy_data()
    data["leaves"]["conf/chargingStrategy"]["writeable"] = 0
    coordinator, _ = await wallbox(hass, data)
    select = WallboxSelect(coordinator, _spec("charging_mode"))
    assert select.current_option == "manual"
    assert "solar" not in select.options
