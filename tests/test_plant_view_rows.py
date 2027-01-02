"""Guards of the inventory rows of a plant view (OA-11c, KL-R3-2 of RV-OA-11b)."""

from __future__ import annotations

from types import SimpleNamespace

from custom_components.bosch_buderus_heating.connection_inventory import (
    ConnectionInventory,
    RetainedEntity,
)
from custom_components.bosch_buderus_heating.managed_platforms import _plant_view_of
from tests.test_connection_runtime import build, settle

UID = "gateway-one:local_only:heatingCircuits:hc2:currentRoomSetpoint"


def _row(target: str, binding: str) -> RetainedEntity:
    return RetainedEntity(
        "sensor", UID, target, binding, "pointt", UID, "/heatingCircuits/hc2"
    )


async def test_a_plant_view_never_takes_over_a_row_another_binding_wrote(
    hass,
) -> None:
    """OA-11c-S13 (KL-R3-2 of RV-OA-11b, plan 3.14): the view of a plant
    records a row only while none exists; a row another binding wrote stays
    as it was (binding and all), a new one is written."""
    entry, _, target, _harness, runtime = build(hass)
    inventory = ConnectionInventory(hass, entry)
    runtime.start()
    await settle(hass)
    try:
        assert inventory.record_view(_row(target, "binding-cloud"))
        assert not inventory.record_view(_row(target, "binding-local"))
        (row,) = [item for item in inventory.entities if item.unique_id == UID]
        assert row.binding_id == "binding-cloud"
    finally:
        await runtime.close()


def test_only_the_view_of_a_plant_records_rows() -> None:
    """OA-11c-S14 (KL-R3-2 of RV-OA-11b): only the view of a plant from its
    local readings (``target_views``) records inventory rows; a gateway
    tree another source hands over records none, nor a runtime without
    views."""
    view, tree = object(), object()
    runtime = SimpleNamespace(target_views=lambda: {"target-one": view})
    assert _plant_view_of(runtime, "target-one", view) == "target-one"
    assert _plant_view_of(runtime, "target-one", tree) is None
    assert _plant_view_of(runtime, "target-two", view) is None
    assert _plant_view_of(SimpleNamespace(), "target-one", view) is None
