"""P12.6: the action ``start_room_boost`` of an RRC 2.0 room controller.

The action targets the boost switch and starts the boost for the chosen zone
climate entities, with an optional duration and temperature. Real coordinator
cycles against the fake cloud of ``tests/helpers/rrc_cloud.py`` cover the
single PUT, the read-back, HTTP 400 and 403 and the limits (reported, or 1 to
8 hours and 5 to 30 °C in steps of 0.5 without them). Expected, untested on a
real controller.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
import yaml
from homeassistant.core import HomeAssistant, SupportsResponse
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import rrc_boost
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.pointt import ResourceError
from custom_components.bosch_buderus_heating.rrc_boost_action import (
    SERVICE_SCHEMA,
    SERVICE_START_ROOM_BOOST,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.rrc_absence import (
    BOOST,
    absence_tree,
    entity_id,
    set_value,
    setup,
    teardown,
    variants,
    wire,
)
from tests.helpers.rrc_cloud import RrcCloud

PACKAGE = "custom_components.bosch_buderus_heating"
COMPONENT = Path(__file__).parents[1] / "custom_components" / DOMAIN
SWITCH = "gateway-one:heatingCircuits:hc1:boostShortcut:switch"
AWAY_SWITCH = "gateway-one:system:awayMode:enabled:control"
TEMPERATURE = rrc_boost.BOOST_TEMPERATURE_PATH
DURATION = rrc_boost.BOOST_DURATION_PATH

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def legacy_setup_path():
    with patch(f"{PACKAGE}.async_migrate_entry", AsyncMock(return_value=True)):
        yield


class BoostCloud(RrcCloud):
    """The shared fake with an error for a PUT (after recording it) and a
    controller that stores other zones than written."""

    def __init__(self, resources, **kwargs: Any) -> None:
        super().__init__(resources, **kwargs)
        self.put_errors: dict[str, Exception] = {}
        self.stored_zones: list[int] | None = None

    async def put_resource_value(self, gateway_id, path, value, **kwargs):
        if path in self.put_errors:
            self._write("PUT", path, value)
            raise self.put_errors[path]
        if path == BOOST and self.stored_zones is not None:
            value = [{**value[0], "zones": self.stored_zones}]
        return await super().put_resource_value(gateway_id, path, value, **kwargs)


def _zone(number: int) -> str:
    return f"gateway-one:zones:zn{number}:climate"


def _leaf(path: str, unit: str, minimum: float, maximum: float, step: float):
    return wire(
        path,
        type="floatValue",
        writeable=1,
        unitOfMeasure=unit,
        minValue=minimum,
        maxValue=maximum,
        stepSize=step,
        value=minimum,
    )


async def _start(hass: HomeAssistant, **data: Any) -> dict[str, Any]:
    zones = data.pop("zones")
    response = await hass.services.async_call(
        DOMAIN,
        SERVICE_START_ROOM_BOOST,
        {
            "entity_id": entity_id(hass, "switch", SWITCH),
            "zones": [entity_id(hass, "climate", _zone(zone)) for zone in zones],
            **data,
        },
        blocking=True,
        return_response=True,
    )
    assert isinstance(response, dict)
    return response


async def _refused(hass: HomeAssistant, key: str, **data: Any) -> Exception:
    with pytest.raises(ServiceValidationError) as refused:
        await _start(hass, **data)
    assert refused.value.translation_key == key
    return refused.value


# ------------------------------------------------------------------ rules


def _boost(**fields: Any) -> rrc_boost.Boost:
    values = {
        "temperature": 20.0,
        "duration": 2,
        "mode": "off",
        "zones": (1, 2),
        "allowed_zones": (1, 2, 3, 4),
        **fields,
    }
    return rrc_boost.Boost(**values)


APP_T = rrc_boost.FALLBACK_LIMITS["temperature"]
APP_D = rrc_boost.FALLBACK_LIMITS["duration"]


def test_a_room_start_names_its_rooms_and_values() -> None:
    target = rrc_boost.room_start(
        _boost(),
        (3, 1, 3),
        (1, 2, 3, 4, 5),
        temperature=23.0,
        duration=1,
        temperature_limits=APP_T,
        duration_limits=APP_D,
    )
    assert target.body() == [
        {"temperature": 23.0, "duration": 1, "mode": "on", "zones": [1, 3]}
    ]
    # Without values: 8 hours where allowed, the controller's temperature.
    default = rrc_boost.room_start(
        _boost(),
        (2,),
        (1, 2),
        temperature=None,
        duration=None,
        temperature_limits=APP_T,
        duration_limits=APP_D,
    )
    assert (default.duration, default.temperature) == (8, 20.0)
    short = rrc_boost.room_start(
        _boost(),
        (2,),
        (1, 2),
        temperature=None,
        duration=None,
        temperature_limits=APP_T,
        duration_limits=rrc_boost.Limits(1.0, 4.0, 1.0),
    )
    assert short.duration == 2


@pytest.mark.parametrize(
    ("boost", "zones", "existing", "key", "named"),
    [
        (_boost(mode="on"), (1,), (1, 2), rrc_boost.ROOM_RUNNING, ()),
        (_boost(), (), (1, 2), rrc_boost.ROOM_NO_ZONES, ()),
        (_boost(), (1, 5), (1, 2, 5), rrc_boost.ZONE_NOT_ALLOWED, (5,)),
        # A deleted zone, and no allowedZones at all.
        (_boost(), (1, 3), (1, 2), rrc_boost.ZONE_NOT_ALLOWED, (3,)),
        (_boost(allowed_zones=None), (1,), (1, 2), rrc_boost.ZONE_NOT_ALLOWED, (1,)),
    ],
)
def test_a_room_start_refuses_before_sending(
    boost: rrc_boost.Boost,
    zones: tuple[int, ...],
    existing: tuple[int, ...],
    key: str,
    named: tuple[int, ...],
) -> None:
    with pytest.raises(rrc_boost.RoomBoostRefused) as refused:
        rrc_boost.room_start(
            boost,
            zones,
            existing,
            temperature=None,
            duration=None,
            temperature_limits=APP_T,
            duration_limits=APP_D,
        )
    assert refused.value.key == key
    assert refused.value.zones == named


def test_without_reported_limits_the_action_uses_the_fixed_ones() -> None:
    assert rrc_boost.action_limits(None, "temperature") == rrc_boost.Limits(
        5.0, 30.0, 0.5
    )
    assert rrc_boost.action_limits(None, "duration") == rrc_boost.Limits(1.0, 8.0, 1.0)
    reported = _leaf(DURATION, "hour", 1.0, 4.0, 1.0)
    assert rrc_boost.action_limits(reported, "duration") == rrc_boost.Limits(
        1.0, 4.0, 1.0
    )


# ------------------------------------------------------------ the action


async def test_the_action_is_registered_and_described(hass: HomeAssistant) -> None:
    cloud = BoostCloud(absence_tree())
    entry, _coordinator, _clock, _sleeps, stack = await setup(hass, cloud)
    try:
        assert hass.services.has_service(DOMAIN, SERVICE_START_ROOM_BOOST)
        assert (
            hass.services.supports_response(DOMAIN, SERVICE_START_ROOM_BOOST)
            is SupportsResponse.OPTIONAL
        )
    finally:
        await teardown(hass, entry, stack)
    services = yaml.safe_load((COMPONENT / "services.yaml").read_text("utf-8"))
    fields = services[SERVICE_START_ROOM_BOOST]["fields"]
    assert set(fields) == {str(key) for key in SERVICE_SCHEMA}
    assert services[SERVICE_START_ROOM_BOOST]["target"]["entity"] == {
        "integration": DOMAIN,
        "domain": "switch",
    }
    import json

    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        data = json.loads((COMPONENT / name).read_text("utf-8"))
        texts = data["services"][SERVICE_START_ROOM_BOOST]
        assert set(texts["fields"]) == set(fields), name
        assert texts["name"] and texts["description"], name
        for key in (
            rrc_boost.ROOM_NO_ZONES,
            rrc_boost.ROOM_RUNNING,
            rrc_boost.ZONE_NOT_ALLOWED,
            *rrc_boost.VALUE_NOT_ALLOWED.values(),
            "rrc_boost_action_target",
            "rrc_boost_not_a_zone",
        ):
            assert data["exceptions"][key]["message"], (name, key)


async def test_one_put_for_the_chosen_room(hass: HomeAssistant) -> None:
    """Criterion 1: one room, 1 h, 23 °C: one PUT of the whole structure."""
    cloud = BoostCloud(absence_tree())
    entry, _coordinator, _clock, sleeps, stack = await setup(hass, cloud)
    try:
        switch = entity_id(hass, "switch", SWITCH)
        bath = entity_id(hass, "climate", _zone(2))
        before = cloud.requested(BOOST)
        response = await _start(hass, zones=[2], duration=1, temperature=23)
        assert cloud.written() == [
            (
                "PUT",
                BOOST,
                [{"temperature": 23.0, "duration": 1, "mode": "on", "zones": [2]}],
            )
        ]
        # S5: read in one bulk request with the zone list and the limits.
        assert any(
            {BOOST, "/zones/list", TEMPERATURE, DURATION} <= set(paths)
            for paths in cloud.requests
        )
        assert cloud.requested(BOOST) >= before + 2  # fresh read and read-back
        assert sleeps[-1:] == [1.0]
        assert response == {
            switch: {
                "zones": [bath],
                "duration": 1,
                "temperature": 23.0,
                "confirmed": True,
            }
        }
        assert hass.states.get(switch).state == "on"
        assert hass.states.get(switch).attributes["zones"] == [2]
        # Criterion 4: a running boost is never changed.
        await _refused(hass, rrc_boost.ROOM_RUNNING, zones=[1])
        assert len(cloud.written()) == 1
    finally:
        await teardown(hass, entry, stack)


async def test_refusals_send_nothing(hass: HomeAssistant) -> None:
    """Criteria 2 and 3, a foreign entity and a wrong target."""
    cloud = BoostCloud(absence_tree())
    entry, _coordinator, _clock, _sleeps, stack = await setup(hass, cloud)
    try:
        refused = await _refused(
            hass, rrc_boost.ZONE_NOT_ALLOWED, zones=[1, 5], duration=2
        )
        assert refused.translation_placeholders == {
            "zones": entity_id(hass, "climate", _zone(5))
        }
        await _refused(hass, rrc_boost.ROOM_NO_ZONES, zones=[])
        switch = entity_id(hass, "switch", SWITCH)
        with pytest.raises(ServiceValidationError) as foreign:
            await hass.services.async_call(
                DOMAIN,
                SERVICE_START_ROOM_BOOST,
                {"entity_id": switch, "zones": [switch]},
                blocking=True,
                return_response=True,
            )
        assert foreign.value.translation_key == "rrc_boost_not_a_zone"
        with pytest.raises(ServiceValidationError) as target:
            await hass.services.async_call(
                DOMAIN,
                SERVICE_START_ROOM_BOOST,
                {
                    "entity_id": entity_id(hass, "switch", AWAY_SWITCH),
                    "zones": [entity_id(hass, "climate", _zone(1))],
                },
                blocking=True,
                return_response=True,
            )
        assert target.value.translation_key == "rrc_boost_action_target"
        # A zone of the same gateway in another entry is not this one's.
        other = MockConfigEntry(domain=DOMAIN)
        other.add_to_hass(hass)
        stranger = er.async_get(hass).async_get_or_create(
            "climate", DOMAIN, _zone(12), config_entry=other
        )
        with pytest.raises(ServiceValidationError) as strange:
            await hass.services.async_call(
                DOMAIN,
                SERVICE_START_ROOM_BOOST,
                {"entity_id": switch, "zones": [stranger.entity_id]},
                blocking=True,
                return_response=True,
            )
        assert strange.value.translation_key == "rrc_boost_not_a_zone"
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


async def test_only_checking_sends_nothing(hass: HomeAssistant) -> None:
    cloud = BoostCloud(absence_tree())
    entry, _coordinator, _clock, _sleeps, stack = await setup(hass, cloud)
    try:
        response = await _start(hass, zones=[1, 2], validate_only=True)
        (answer,) = response.values()
        assert answer == {
            "zones": [
                entity_id(hass, "climate", _zone(1)),
                entity_id(hass, "climate", _zone(2)),
            ],
            "duration": 8,
            "temperature": 20.0,
            "confirmed": False,
        }
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


async def test_other_zones_in_the_read_back_are_not_confirmed(
    hass: HomeAssistant,
) -> None:
    """Criterion 5: the controller stores other rooms: not confirmed, never
    sent again."""
    cloud = BoostCloud(absence_tree())
    cloud.stored_zones = [1]
    entry, _coordinator, _clock, _sleeps, stack = await setup(hass, cloud)
    try:
        with pytest.raises(HomeAssistantError) as unconfirmed:
            await _start(hass, zones=[2], duration=2)
        assert unconfirmed.value.translation_key == "rrc_write_pending_confirmation"
        assert cloud.calls["PUT", BOOST] == 1
    finally:
        await teardown(hass, entry, stack)


async def test_http_400_names_the_rooms_and_reads_the_boost_again(
    hass: HomeAssistant,
) -> None:
    cloud = BoostCloud(absence_tree())
    cloud.put_errors[BOOST] = ResourceError(BOOST, 400)
    entry, coordinator, clock, _sleeps, stack = await setup(hass, cloud)
    try:
        refused = await _refused(hass, rrc_boost.ZONE_NOT_ALLOWED, zones=[2, 1])
        assert refused.translation_placeholders == {
            "zones": ", ".join(
                entity_id(hass, "climate", _zone(zone)) for zone in (1, 2)
            )
        }
        assert cloud.calls["PUT", BOOST] == 1
        # The controller lets only room 1 boost now; the next cycle reads it.
        set_value(
            cloud,
            BOOST,
            [{**variants()["boost_on"][0], "mode": "off", "allowedZones": [1]}],
        )
        before = cloud.requested(BOOST)
        clock.now += 60
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert cloud.requested(BOOST) == before + 1
        assert coordinator.data[BOOST].resource.value[0]["allowedZones"] == [1]
        # 403: refused as every write (P03), not sent again.
        cloud.put_errors[BOOST] = ResourceError(BOOST, 403)
        with pytest.raises(HomeAssistantError) as forbidden:
            await _start(hass, zones=[1])
        assert forbidden.value.translation_key == "write_refused"
        assert cloud.calls["PUT", BOOST] == 2
    finally:
        await teardown(hass, entry, stack)


async def test_without_reported_limits_the_fixed_ones_apply(
    hass: HomeAssistant,
) -> None:
    """Criterion 7: 1 to 8 hours, 5 to 30 °C in steps of 0.5."""
    tree = absence_tree()
    del tree[TEMPERATURE], tree[DURATION]
    cloud = BoostCloud(tree)
    entry, _coordinator, _clock, _sleeps, stack = await setup(hass, cloud)
    try:
        for key, values in (
            ("rrc_boost_duration_not_allowed", {"duration": 0}),
            ("rrc_boost_duration_not_allowed", {"duration": 9}),
            ("rrc_boost_duration_not_allowed", {"duration": 1.5}),
            ("rrc_boost_temperature_not_allowed", {"temperature": 4.5}),
            ("rrc_boost_temperature_not_allowed", {"temperature": 30.5}),
            ("rrc_boost_temperature_not_allowed", {"temperature": 22.3}),
        ):
            refused = await _refused(hass, key, zones=[1], **values)
            assert set(refused.translation_placeholders) == {
                "minimum",
                "maximum",
                "step",
            }
        assert cloud.written() == []
        await _start(hass, zones=[1], duration=2, temperature=22.5)
        assert cloud.written() == [
            (
                "PUT",
                BOOST,
                [{"temperature": 22.5, "duration": 2, "mode": "on", "zones": [1]}],
            )
        ]
    finally:
        await teardown(hass, entry, stack)


async def test_reported_limits_come_first(hass: HomeAssistant) -> None:
    """Criteria 8 and 9: a reported duration of 1 to 4 hours refuses 6 hours;
    the temperature without limits keeps the fixed ones."""
    tree = absence_tree()
    del tree[TEMPERATURE]
    tree[DURATION] = _leaf(DURATION, "hour", 1.0, 4.0, 1.0)
    cloud = BoostCloud(tree)
    entry, _coordinator, _clock, _sleeps, stack = await setup(hass, cloud)
    try:
        refused = await _refused(
            hass, "rrc_boost_duration_not_allowed", zones=[1], duration=6
        )
        assert refused.translation_placeholders == {
            "minimum": "1",
            "maximum": "4",
            "step": "1",
        }
        assert cloud.written() == []
        # Without a duration: the controller's 2 hours, as 8 is not allowed.
        response = await _start(hass, zones=[1], temperature=30)
        (answer,) = response.values()
        assert (answer["duration"], answer["temperature"]) == (2, 30.0)
        assert len(cloud.written()) == 1
    finally:
        await teardown(hass, entry, stack)
