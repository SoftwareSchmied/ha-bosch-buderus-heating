"""FW16: a K30/K40 gateway after its update from firmware 15.00.01 to 16.00.01.

Synthetic trees in the shapes both firmware versions answer, without values
or identifiers of a real installation. Firmware 16.00.01 adds
``/gateway/internetTimeStatus`` (refused with 403), reports
``/system/dateTime`` read-only, answers the status of the primary auxiliary
heater with 404 instead of 403 and adds the supply target of a heating circuit
and the auxiliary heater modulation. One installation no longer listed
``/system/country``, and its local signal list lost 16 signals for a while.
None of it is an error: the refused and missing paths give no entity, no
repair notice and no write, and the readings that come back are shown again.
"""

from __future__ import annotations

from datetime import UTC, datetime

from custom_components.bosch_buderus_heating.compatibility import (
    incompatible_capabilities,
)
from custom_components.bosch_buderus_heating.local_api.catalog import make_request
from custom_components.bosch_buderus_heating.local_api.models import ScalarValue
from custom_components.bosch_buderus_heating.local_polling.inventory import (
    ResourceInventory,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.resource_catalog import supports_entity
from custom_components.bosch_buderus_heating.startup_data import (
    StartupRead,
    is_startup_entity_path,
)
from tests.test_discovery_recovery import (
    OUTDOOR,
    Cloud,
    _coordinator,
    _inventory,
    container,
    leaf,
)
from tests.test_discovery_recovery import clock as clock
from tests.test_local_polling import signals, success
from tests.test_local_probe import CONTEXT

CLOCK = "/gateway/dateTime"
TIME_STATUS = "/gateway/internetTimeStatus"
SYSTEM_CLOCK = "/system/dateTime"
COUNTRY = "/system/country"
HEATER = "/heatSources/additionalHeater"
HEATER_STATUS = "/heatSources/additionalHeater/primary/status"
HEATER_MODULATION = "/heatSources/additionalHeater/powerElecActualModulation"
SERVICE_REMINDER = "/heatSources/serviceReminder"
MODULATION = "/heatSources/actualModulation"
TARGET = "/heatingCircuits/hc1/targetSupplyTemp"
# The 16 signals of the outdoor unit that a K40 gateway stopped listing.
HP1_SIGNALS = tuple(
    f"SRC.CUHP.HP1.{name}"
    for name in (
        "G3Relay",
        "DHWHeater",
        "ElectricalHeaterStep4",
        "HighestPermittedSupplyTemp",
    )
)
OTHER_SIGNALS = ("SRC.IntFlowTemp", "SRC.OutdoorTemp")


def _text(path: str, value: str, *, writable: bool = False) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue", writable=writable),
    )


def _tree(firmware: int) -> dict[str, Resource]:
    """The answers of one firmware version; values are made up."""
    new = firmware >= 16
    gateway = (CLOCK, TIME_STATUS) if new else (CLOCK,)
    system = (
        (SYSTEM_CLOCK, "/system/sensors")
        if new
        else (
            COUNTRY,
            SYSTEM_CLOCK,
            "/system/sensors",
        )
    )
    sources = (MODULATION, HEATER, SERVICE_REMINDER) if new else (MODULATION, HEATER)
    tree = {
        "/gateway": container("/gateway", *gateway),
        CLOCK: _text(CLOCK, "2026-12-11T09:00:00"),
        "/system": container("/system", *system),
        SYSTEM_CLOCK: _text(SYSTEM_CLOCK, "2026-12-11T09:00:00", writable=not new),
        "/system/sensors": container("/system/sensors", "/system/sensors/temperatures"),
        "/system/sensors/temperatures": container(
            "/system/sensors/temperatures", OUTDOOR
        ),
        OUTDOOR: leaf(OUTDOOR, 4.5),
        "/heatSources": container("/heatSources", *sources),
        MODULATION: leaf(MODULATION, 30.0, "%"),
        "/heatingCircuits": container("/heatingCircuits", "/heatingCircuits/hc1"),
        "/heatingCircuits/hc1": container(
            "/heatingCircuits/hc1", *((TARGET,) if new else ())
        ),
    }
    if new:
        tree[TARGET] = leaf(TARGET, 31.5)
        tree[HEATER_MODULATION] = Resource(
            HEATER_MODULATION,
            value=0,
            has_value=True,
            metadata=ResourceMetadata(resource_type="integerValue", unit="%"),
        )
    else:
        tree[COUNTRY] = _text(COUNTRY, "DE")
    return tree


def _cloud(firmware: int) -> Cloud:
    cloud = Cloud(_tree(firmware))
    # The directory of the auxiliary heater is refused; its readings are
    # asked one by one.
    cloud.down[HEATER] = 403
    cloud.down[HEATER_STATUS] = 404 if firmware >= 16 else 403
    if firmware >= 16:
        cloud.down[TIME_STATUS] = 403
        cloud.down[SERVICE_REMINDER] = 403
    return cloud


async def test_the_update_to_16_needs_no_repair_and_searches_nothing_refused(
    hass, clock
) -> None:
    inventory = _inventory(hass)
    before = _coordinator(hass, _cloud(15), inventory)
    await before.async_refresh()
    assert before.last_update_success
    assert COUNTRY in before.resources

    cloud = _cloud(16)
    coordinator = _coordinator(hass, cloud, inventory)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    resources = coordinator.resources
    # The refused and missing paths give no resource, so no entity.
    for path in (TIME_STATUS, SERVICE_REMINDER, HEATER_STATUS):
        assert cloud.requested(path)
        assert path not in resources
        assert path not in coordinator.discovery_recovery.missing
    # The country, known before and no longer listed, is only searched again
    # within the bounded schedule; nothing depends on it.
    assert coordinator.discovery_recovery.missing == {COUNTRY: "not_referenced"}
    # The new readings are read; none of the known shapes changed.
    assert resources[TARGET].value == 31.5
    assert resources[HEATER_MODULATION].value == 0
    assert supports_entity(resources[TARGET])
    assert supports_entity(resources[HEATER_MODULATION])
    assert incompatible_capabilities(resources) == ()
    # The clocks are only read; no write is ever sent by a cycle.
    assert not resources[CLOCK].metadata.writable
    assert SYSTEM_CLOCK not in resources


def test_a_read_only_system_clock_is_a_start_up_value_without_an_entity() -> None:
    now = datetime(2026, 12, 11, tzinfo=UTC)
    read_only = _text(SYSTEM_CLOCK, "2026-12-11T09:00:00")
    writable = _text(SYSTEM_CLOCK, "2026-12-11T09:00:00", writable=True)
    assert StartupRead(SYSTEM_CLOCK, 1).received(read_only, 0, now).result == (
        "success"
    )
    # The writable form of 15.00.01 follows normal discovery, as before.
    assert StartupRead(SYSTEM_CLOCK, 1).received(writable, 0, now).result == (
        "normal_resource"
    )
    assert not is_startup_entity_path(SYSTEM_CLOCK)
    assert not supports_entity(read_only)
    assert not supports_entity(writable)


def _signal(inventory: ResourceInventory, name: str):
    request = make_request(
        "/signals/{signalId}",
        parameters={"signalId": name},
        signal_ids=inventory.signal_ids,
    )
    return request, inventory.records[request.target]


def _read(inventory: ResourceInventory, request, now: float) -> None:
    value = ScalarValue(0, None, (), None, None, None, (), (), None, ())
    assert inventory.accept(success(request, now, data=value), now)


def test_signals_that_stay_away_for_days_come_back_by_themselves() -> None:
    day = 86400
    inventory = ResourceInventory(CONTEXT.identity)
    assert signals(inventory, [*HP1_SIGNALS, *OTHER_SIGNALS], 0)
    gone = {name: _signal(inventory, name) for name in HP1_SIGNALS}
    for request, _record in gone.values():
        _read(inventory, request, 1)
    # The gateway lists only the other signals, with every new list.
    for now in (900, 1800):
        assert signals(inventory, list(OTHER_SIGNALS), now)
    for _request, record in gone.values():
        assert not record.active
        assert not inventory.view(record, 1800, source_ready=True).available
    # After a day their records are dropped (the entities stay registered).
    inventory.prune(1800 + day)
    assert not {request.target for request, _ in gone.values()} & set(inventory.records)
    # The list is read again every 15 minutes; once it names them again,
    # they are read and shown without a restart.
    back = 2 * day
    assert signals(inventory, [*HP1_SIGNALS, *OTHER_SIGNALS], back)
    for name in HP1_SIGNALS:
        request, record = _signal(inventory, name)
        assert record.active
        assert record.due <= back
        _read(inventory, request, back + 1)
        assert inventory.view(record, back + 1, source_ready=True).available
