"""Readings of a room controller with the value "true" or "false".

Every entity of the room controller plants of the golden master is enabled,
also the ones disabled by default; none may show the raw value "true" or
"false" (they show on or off, see test_rrc_device_settings).
"""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from tests import test_x40_golden as golden

RRC_PLANTS = (
    "rrc_absence",
    "rrc_circuit",
    "rrc_ct200",
    "rrc_device_settings",
    "rrc_dhw",
    "rrc_dhw_week_program",
    "rrc_extras",
    "rrc_readings",
    "rrc_system",
    "rrc_tc100",
    "rrc_zone_climate",
    "rrc_zones_programs",
)


@pytest.mark.usefixtures("enable_custom_integrations")
@pytest.mark.parametrize("plant", RRC_PLANTS)
async def test_no_reading_of_a_room_controller_shows_true_or_false(
    hass: HomeAssistant, freezer, monkeypatch: pytest.MonkeyPatch, plant: str
) -> None:
    """Every entity of the room controller plants enabled (also the ones
    disabled by default): none shows the raw value "true" or "false"."""
    create = er.EntityRegistry.async_get_or_create

    def enabled(self, *args, **kwargs):
        kwargs["disabled_by"] = None
        return create(self, *args, **kwargs)

    monkeypatch.setattr(er.EntityRegistry, "async_get_or_create", enabled)
    freezer.move_to(golden.FROZEN)
    snapshot = await golden.build_snapshot(hass, golden.PLANTS[plant])
    assert snapshot["states"]
    raw = sorted(
        key
        for key, state in snapshot["states"].items()
        if str(state["state"]).strip().casefold() in ("true", "false")
    )
    assert raw == []
