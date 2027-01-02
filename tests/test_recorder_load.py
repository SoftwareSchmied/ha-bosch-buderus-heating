"""Recorder load: changing attributes are not recorded (OA-11c, NFR-LE-07)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from homeassistant.components.recorder.db_schema import StateAttributes
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
from custom_components.bosch_buderus_heating.local_only_sensor import (
    BoschBuderusLocalOnlySensor,
    local_only_unique_id,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.sensor import BoschBuderusSensor
from tests.ha_test_helpers import add_without_device
from tests.test_local_only import COMPRESSOR, coordinator_with, number, track


@pytest.mark.parametrize("cls", [BoschBuderusSensor, BoschBuderusLocalOnlySensor])
def test_the_source_of_a_paired_reading_is_not_recorded(cls: type) -> None:
    """OA-11c-S11 (OA-P-22, NFR-LE-07; M-64): the attribute ``source`` of
    a paired reading (which access shows it) is among the attributes Home
    Assistant does not record, beside the ones excluded before."""
    combined = cls._Entity__combined_unrecorded_attributes  # type: ignore[attr-defined]
    assert "source" in combined
    if cls is BoschBuderusSensor:
        assert {"prices_today", "calculation_method"} <= combined


async def test_a_reading_that_changes_its_source_writes_one_attribute_row(
    hass: HomeAssistant,
) -> None:
    """OA-11c-S12 (OA-P-22, NFR-LE-07; M-64): a local single entity whose
    reading changes between the local access and the cloud (OL) shows the
    source in its state, but the attributes the recorder stores stay the
    same: one attribute row instead of one per change."""
    assert await async_setup_component(hass, "sensor", {})
    coordinator = coordinator_with(
        hass, [number(COMPRESSOR, 810.0, unit="W")], local_values=True
    )
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "sensor",
        DOMAIN,
        local_only_unique_id("gateway-one", COMPRESSOR),
        config_entry=coordinator.config_entry,
    )
    (entity,) = track(coordinator)
    await add_without_device(hass, entity)
    await hass.async_block_till_done()
    events: list[Event] = []

    @callback
    def note(event: Event) -> None:
        if event.data["entity_id"] == entity.entity_id:
            events.append(event)

    hass.bus.async_listen("state_changed", note)
    resource = Resource(
        COMPRESSOR,
        value=800.0,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="W"),
    )
    runtime = coordinator.local_selection._runtime
    local = list(runtime.observations)
    coordinator.resources[COMPRESSOR] = resource
    coordinator.data[COMPRESSOR] = ResourceSnapshot(resource, True, datetime.now(UTC))
    for step in range(4):
        runtime.observations[:] = local if step % 2 else []
        entity.async_write_ha_state()
        await hass.async_block_till_done()
    sources = [event.data["new_state"].attributes.get("source") for event in events]
    assert set(sources) == {"local", "cloud"}, sources
    recorded = {
        StateAttributes.shared_attrs_bytes_from_event(event, None) for event in events
    }
    assert len(recorded) == 1, recorded
    await coordinator.async_shutdown()
