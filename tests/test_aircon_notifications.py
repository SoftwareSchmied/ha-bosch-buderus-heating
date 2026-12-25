"""P01.7: notifications of an air conditioner on a PointT gateway.

Real cycles: an air conditioner coordinator refreshes against a synthetic
unit whose bulk answer carries the notification list (or a 404).
"""

from __future__ import annotations

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from custom_components.bosch_buderus_heating.aircon_entity import _aircon_entry
from custom_components.bosch_buderus_heating.aircon_faults import (
    EVENT_KEY,
    FAULT_KEY,
    AirconFaultBinarySensor,
    AirconNotificationEvent,
    track_aircon_fault_sensor,
    track_aircon_notification_event,
)
from custom_components.bosch_buderus_heating.aircon_policies import (
    NOTIFICATIONS,
    POLL_PATHS,
)
from custom_components.bosch_buderus_heating.faults import (
    FaultFamily,
    FaultSeverity,
    parse_fault_resource,
)
from custom_components.bosch_buderus_heating.pointt import Resource
from tests.aircon_helpers import (  # noqa: F401
    GATEWAY,
    FakeUnit,
    aircon_cleanup,
    make_coordinator,
)

LEAK_EN = (
    "Refrigerant leak reported by the air conditioner: contact a qualified installer"
)


def _with_list(unit: FakeUnit, *items: dict) -> FakeUnit:
    unit.resources[NOTIFICATIONS] = {
        "id": NOTIFICATIONS,
        "type": "errorList",
        "values": list(items),
    }
    return unit


def _scope(coordinator):
    unloads: list = []
    return SimpleNamespace(
        aircons=(coordinator,), current=lambda: True, async_on_unload=unloads.append
    )


def test_the_notifications_are_part_of_the_bulk_request() -> None:
    assert NOTIFICATIONS in POLL_PATHS
    assert len(POLL_PATHS) <= 30


async def test_an_empty_list_adds_both_entities_switched_off(hass) -> None:
    coordinator, unit, _ = await make_coordinator(hass, _with_list(FakeUnit()))
    assert coordinator.last_update_success
    assert coordinator.notifications_read
    # One bulk request per cycle, with the list in it.
    # Detection, then the cycle (with the list in it), then the members this
    # unit's function lists carry without a value (#187).
    assert len(unit.bulk_calls) == 3
    assert NOTIFICATIONS in unit.bulk_calls[1]
    added: list = []
    scope = _scope(coordinator)
    track_aircon_fault_sensor(scope, added.extend)
    track_aircon_notification_event(scope, added.extend)
    sensor, event = added
    assert isinstance(sensor, AirconFaultBinarySensor)
    assert isinstance(event, AirconNotificationEvent)
    assert sensor.unique_id == f"{GATEWAY}:{FAULT_KEY}"
    assert event.unique_id == f"{GATEWAY}:{EVENT_KEY}"
    sensor.hass = hass
    assert sensor.available and sensor.is_on is False
    assert sensor.entity_registry_enabled_default
    assert sensor.extra_state_attributes["summary"] == "No active faults"
    assert event.available
    assert event.event_types == ["appeared", "resolved"]
    # The clean-up of heating leftovers keeps both.
    assert _aircon_entry("binary_sensor", FAULT_KEY)
    assert _aircon_entry("event", EVENT_KEY)


async def test_a_refrigerant_leak_is_critical(hass) -> None:
    unit = _with_list(FakeUnit())
    coordinator, unit, _ = await make_coordinator(hass, unit)
    event = AirconNotificationEvent(coordinator)
    event.hass = hass
    event._trigger_event = Mock()  # type: ignore[method-assign]
    event.async_write_ha_state = Mock()  # type: ignore[method-assign]
    await event.async_added_to_hass()
    sensor = AirconFaultBinarySensor(coordinator)
    sensor.hass = hass
    _with_list(unit, {"ccd": "0", "dcd": "EHC1", "fc": "3", "dlv": "8"})
    await coordinator.async_refresh()
    assert sensor.is_on
    attributes = sensor.extra_state_attributes
    assert attributes["highest_severity"] == "critical"
    assert attributes["summary"] == LEAK_EN
    assert "code_search_url" in attributes
    event_type, details = event._trigger_event.call_args.args
    assert event_type == "appeared"
    assert details["severity"] == "critical" and details["summary"] == LEAK_EN
    # It ends after two complete reads without it.
    _with_list(unit)
    await coordinator.async_refresh()
    await coordinator.async_refresh()
    assert not sensor.is_on
    assert event._trigger_event.call_args.args[0] == "resolved"
    await event.async_will_remove_from_hass()


@pytest.mark.parametrize("status", [404, 403])
async def test_a_refused_list_adds_nothing(hass, status) -> None:
    unit = FakeUnit()
    unit.status[NOTIFICATIONS] = status
    coordinator, unit, _ = await make_coordinator(hass, unit)
    assert coordinator.last_update_success  # the other readings stay
    assert not coordinator.notifications_read
    assert coordinator.data.missing[NOTIFICATIONS] == f"http_{status}"
    added: list = []
    track_aircon_fault_sensor(_scope(coordinator), added.extend)
    track_aircon_notification_event(_scope(coordinator), added.extend)
    assert added == []
    assert len(unit.bulk_calls) == 3


async def test_the_entities_follow_once_the_list_answers(hass) -> None:
    unit = FakeUnit()
    unit.status[NOTIFICATIONS] = 503
    coordinator, unit, _ = await make_coordinator(hass, unit)
    added: list = []
    scope = _scope(coordinator)
    track_aircon_fault_sensor(scope, added.extend)
    assert added == []
    del unit.status[NOTIFICATIONS]
    _with_list(unit)
    await coordinator.async_refresh()
    assert [entity.unique_id for entity in added] == [f"{GATEWAY}:{FAULT_KEY}"]


@pytest.mark.parametrize(
    ("fc", "severity"),
    [
        ("3", FaultSeverity.FAULT),
        ("12", FaultSeverity.FAULT),
        ("15", FaultSeverity.WARNING),
        ("17", FaultSeverity.MAINTENANCE),
        ("18", FaultSeverity.MAINTENANCE),
        ("19", FaultSeverity.FAULT),
        ("20", FaultSeverity.FAULT),
        ("21", FaultSeverity.WARNING),  # R-33: a general message
        ("25", FaultSeverity.WARNING),
    ],
)
def test_the_classes_of_an_air_conditioner(fc, severity) -> None:
    (fault,) = parse_fault_resource(
        Resource(path=NOTIFICATIONS, values=({"ccd": "1", "fc": fc},)),
        family=FaultFamily.AIR_CONDITIONER,
    ).faults
    assert fault.severity is severity


@pytest.mark.parametrize("display", ["EHC1", "ehc2", " EHC2 "])
def test_both_leak_codes_and_only_on_air_conditioners(display) -> None:
    item = {"ccd": "1", "dcd": display, "fc": "18"}
    (leak,) = parse_fault_resource(
        Resource(path=NOTIFICATIONS, values=(item,)),
        family=FaultFamily.AIR_CONDITIONER,
    ).faults
    assert leak.severity is FaultSeverity.CRITICAL
    (other,) = parse_fault_resource(Resource(path=NOTIFICATIONS, values=(item,))).faults
    assert other.severity is FaultSeverity.MAINTENANCE


async def test_the_baseline_is_saved_on_shutdown(hass, hass_storage) -> None:
    unit = _with_list(FakeUnit(), {"ccd": "7", "fc": "3"})
    coordinator, _, _ = await make_coordinator(hass, unit)
    await coordinator.async_shutdown()
    stored = hass_storage[coordinator.faults._store.key]["data"]["active"]
    assert [item["code"] for item in stored] == ["7"]
    assert stored[0]["family"] == "air_conditioner"


# ------------------------------------------- the bell after a restart (P01.7)


class _Connections:
    """The connection state as the notification service reads it: one
    binding whose source data is the air conditioner, once it runs."""

    def __init__(self):
        self.data = None
        self.snapshot = SimpleNamespace(
            bindings={"rac": object()}, connections={}, to_options=dict
        )

    def subscribe(self, _listener, *, local_values=True):
        return lambda: None

    def source_data(self, _binding):
        return self.data

    def retained_data(self, _binding):
        return None

    def target_views(self):
        return {}


async def test_the_bell_follows_the_air_conditioner_after_a_restart(hass) -> None:
    from homeassistant.components import persistent_notification as pn
    from homeassistant.core import callback

    from custom_components.bosch_buderus_heating.aircon import AirconCoordinator
    from custom_components.bosch_buderus_heating.managed_services import (
        ManagedServices,
    )
    from custom_components.bosch_buderus_heating.pointt import Gateway
    from tests.aircon_helpers import CREATED

    leak = {"ccd": "0", "dcd": "EHC1", "fc": "3", "dlv": "8"}
    unit = _with_list(FakeUnit(), leak)
    first, unit, _ = await make_coordinator(hass, unit)
    assert first.faults.active
    await first.async_shutdown()  # Home Assistant stops; the faults are saved

    shown: dict = {}

    @callback
    def record(kind, notifications):
        for key, value in notifications.items():
            if kind is pn.UpdateType.REMOVED:
                shown.pop(key, None)
            else:
                shown[key] = value

    remove = pn.async_register_callback(hass, record)
    connections = _Connections()
    owner = SimpleNamespace(
        hass=hass, entry=first.config_entry, connections=connections
    )
    services = ManagedServices(owner)
    try:
        # Started again: the unit is not polled yet, the bell shows the
        # saved fault as not confirmed.
        services.changed()
        await hass.async_block_till_done()
        (message,) = (item["message"] for item in shown.values())
        assert "EHC1" in message and "not yet been confirmed" in message
        # The saved fault names the air conditioner before it is read again.
        (title,) = (item["title"] for item in shown.values())
        assert title == "Air conditioner 1: air conditioner fault"
        second = AirconCoordinator(
            hass, unit, Gateway(GATEWAY, device_type="rac"), first.config_entry
        )
        CREATED.append(second)
        connections.data = second
        services.changed()
        await hass.async_block_till_done()
        # The unit still reports the leak: the bell confirms it.
        await second.async_refresh()
        await hass.async_block_till_done()
        (message,) = (item["message"] for item in shown.values())
        assert "Active faults: 1" in message and "EHC1" in message
        assert "not yet been confirmed" not in message
        # The leak ends on the unit: the bell follows like on a heating system.
        _with_list(unit)
        await second.async_refresh()
        await second.async_refresh()
        await hass.async_block_till_done()
        assert not second.faults.active
        (message,) = (item["message"] for item in shown.values())
        assert "Active faults" not in message
        assert "no longer active" in message
        # The resolved fault still names the air conditioner.
        (title,) = (item["title"] for item in shown.values())
        assert title == "Air conditioner 1: faults resolved"
    finally:
        await services.close()
        remove()


# ------------------------------------- the bell of an air conditioner outage


async def _bell(hass, coordinator):
    """The bell notification of the unit, recorded as Home Assistant shows it."""
    from homeassistant.components import persistent_notification as pn
    from homeassistant.core import callback

    from custom_components.bosch_buderus_heating.notifications import (
        FaultNotifications,
    )

    shown: dict = {}

    @callback
    def record(kind, notifications):
        for key, value in notifications.items():
            if kind is pn.UpdateType.REMOVED:
                shown.pop(key, None)
            else:
                shown[key] = value

    remove = pn.async_register_callback(hass, record)
    manager = FaultNotifications(hass, coordinator.config_entry, coordinator)
    await manager.async_start()
    await hass.async_block_till_done()

    async def close() -> None:
        await manager.async_close()
        remove()

    return shown, close


def _only(shown: dict) -> dict:
    (notification,) = shown.values()
    return notification


LEAK = {"ccd": "0", "dcd": "EHC1", "fc": "3", "dlv": "8"}


def _outage(unit: FakeUnit, kind: str) -> None:
    from custom_components.bosch_buderus_heating.pointt import ServiceUnavailable
    from custom_components.bosch_buderus_heating.pointt.exceptions import (
        RequestTimeout,
    )

    if kind == "request_timeout":
        unit.bulk_error = RequestTimeout("synthetic timeout")
    elif kind == "server_error":
        unit.bulk_error = ServiceUnavailable(503)
    elif kind == "unit_offline":
        unit.status = {path: 503 for path in (*unit.resources, NOTIFICATIONS)}
    else:  # only the notification list does not answer
        unit.status = {NOTIFICATIONS: 503}


@pytest.mark.parametrize(
    "kind", ["request_timeout", "server_error", "unit_offline", "list_only"]
)
async def test_the_bell_of_an_air_conditioner_is_unconfirmed_during_an_outage(
    hass, kind
) -> None:
    """Like on a heating system: without an answer the bell keeps the fault
    but says that its current status is not confirmed; the next answered list
    confirms it again."""
    unit = _with_list(FakeUnit(), LEAK)
    coordinator, unit, _ = await make_coordinator(hass, unit)
    shown, close = await _bell(hass, coordinator)
    try:
        message = _only(shown)["message"]
        assert "EHC1" in message and "not yet been confirmed" not in message
        _outage(unit, kind)
        for _ in range(3):
            await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert not coordinator.faults.current_state_confirmed
        assert coordinator.faults.active  # nothing is resolved meanwhile
        message = _only(shown)["message"]
        assert "EHC1" in message and "not yet been confirmed" in message
        # The unit answers again.
        unit.bulk_error = None
        unit.status = {}
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert coordinator.faults.current_state_confirmed
        message = _only(shown)["message"]
        assert "EHC1" in message and "not yet been confirmed" not in message
    finally:
        await close()


@pytest.mark.parametrize(
    ("outage", "held"),
    [
        ("server_error", True),
        ("list_only", True),
        ("refused", False),
        ("sign_in", False),
    ],
)
async def test_an_air_conditioner_outage_holds_its_fault_state(
    hass, outage, held
) -> None:
    """No answer keeps the last confirmed state within its validity limit; an
    explicit refusal of the request or a rejected sign-in ends it at once."""
    from custom_components.bosch_buderus_heating.pointt import (
        AuthenticationError,
        ServiceUnavailable,
    )
    from custom_components.bosch_buderus_heating.pointt.exceptions import (
        ResourceForbidden,
    )

    unit = _with_list(FakeUnit(), LEAK)
    coordinator, unit, _ = await make_coordinator(hass, unit)
    coordinator.faults.state_limit = lambda _confirmed: timedelta(minutes=15)
    if outage == "list_only":
        unit.status = {NOTIFICATIONS: 503}
    else:
        unit.bulk_error = {
            "server_error": ServiceUnavailable(503),
            "refused": ResourceForbidden(NOTIFICATIONS, 403),
            "sign_in": AuthenticationError("synthetic rejection"),
        }[outage]
    with patch.object(coordinator.config_entry, "async_start_reauth"):
        await coordinator.async_refresh()
    assert coordinator.faults.held is held
    assert not coordinator.faults.current_state_confirmed


@pytest.mark.parametrize(
    ("language", "title", "dismiss"),
    [
        (
            "en",
            "Living room: air conditioner fault",
            "does not acknowledge or reset a fault on the air conditioner.",
        ),
        (
            "de",
            "Living room: Störung des Klimageräts",
            "quittiert oder setzt keine Störung am Klimagerät zurück.",
        ),
        (
            "cs",
            "Living room: porucha klimatizace",
            "nepotvrzuje ani neresetuje poruchu na klimatizaci.",
        ),
    ],
)
async def test_the_bell_of_an_air_conditioner_names_the_air_conditioner(
    hass, language, title, dismiss
) -> None:
    from homeassistant.helpers import device_registry as dr

    from custom_components.bosch_buderus_heating.const import DOMAIN

    hass.config.language = language
    unit = _with_list(FakeUnit(), LEAK)
    coordinator, unit, _ = await make_coordinator(hass, unit)
    dr.async_get(hass).async_get_or_create(
        config_entry_id=coordinator.config_entry.entry_id,
        identifiers={(DOMAIN, GATEWAY)},
        name="Living room",
    )
    shown, close = await _bell(hass, coordinator)
    try:
        notification = _only(shown)
        assert notification["title"] == title
        assert dismiss in notification["message"]
        assert "heating" not in notification["message"].casefold()
    finally:
        await close()


@pytest.mark.parametrize(
    ("notices", "title"),
    [
        (False, "Air conditioner 1: air conditioner fault"),
        (True, "Air conditioner 1: air conditioner notifications"),
    ],
)
async def test_the_bell_of_an_unnamed_air_conditioner(hass, notices, title) -> None:
    """Without a device name the unit is named by its number; with warnings
    in the bell its title speaks of notifications."""
    from custom_components.bosch_buderus_heating.const import CONF_NOTIFY_NOTICES

    warning = {"ccd": "7", "fc": "15"}
    unit = _with_list(FakeUnit(), LEAK, warning)
    coordinator, unit, _ = await make_coordinator(hass, unit)
    hass.config_entries.async_update_entry(
        coordinator.config_entry,
        options={**coordinator.config_entry.options, CONF_NOTIFY_NOTICES: notices},
    )
    shown, close = await _bell(hass, coordinator)
    try:
        assert _only(shown)["title"] == title
    finally:
        await close()
