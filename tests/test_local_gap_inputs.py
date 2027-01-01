"""Readings only the local access has, as inputs of the calculated values.

Under a cloud that does not deliver a path the local access reads, the
cloud's view shows the local value (``local_gaps``, ``local_gap_fill``).
The calculations read it as well: a heat pump type the local access read
decides the kind of heat source (and with it the defrost entities) under
the Open Web API already, so switching to the local access alone adds no
row it decides (P3, DEV-NAME).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from custom_components.bosch_buderus_heating.coordinator import (
    Freshness,
    ResourceSnapshot,
    SnapshotSource,
)
from custom_components.bosch_buderus_heating.derived_activity import (
    defrost_capable,
)
from custom_components.bosch_buderus_heating.derived_inputs import LOCAL, read
from custom_components.bosch_buderus_heating.heat_source_kind import AIR, classify
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata

NOW = datetime.now(UTC)
TYPE = "/heatSources/hs1/heatPumpType"


def _type(
    value: str = "air_water", *, freshness: Freshness = Freshness.FRESH
) -> ResourceSnapshot:
    resource = Resource(
        path=TYPE,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("air_water", "liquid_water"),
        ),
    )
    return ResourceSnapshot(
        resource, True, NOW, NOW, source=SnapshotSource.LOCAL, freshness=freshness
    )


class _CloudView:
    """A view of a cloud that does not deliver the heat pump type; the
    local access read it (``local_gaps``)."""

    def __init__(self, gaps: dict[str, ResourceSnapshot]) -> None:
        self.data: dict[str, ResourceSnapshot] = {}
        self.local_selection = None
        self.gaps = gaps

    def local_gaps(self) -> dict[str, ResourceSnapshot]:
        return self.gaps

    def display_snapshot(self, path: str) -> ResourceSnapshot | None:
        return self.data.get(path)


def test_local_a_type_only_the_local_access_read_decides_the_kind() -> None:
    view: Any = _CloudView({TYPE: _type()})

    reading = read(view, TYPE)
    assert reading is not None
    assert (reading.value, reading.origin) == ("air_water", LOCAL)
    assert classify(view).kind == AIR
    assert classify(view).evidence == (TYPE,)
    assert defrost_capable(view) is True


def test_local_no_gap_reading_no_kind() -> None:
    """Without a current local reading nothing decides the kind."""
    empty: Any = _CloudView({})
    assert classify(empty).kind is None
    stale: Any = _CloudView({TYPE: _type(freshness=Freshness.STALE)})
    assert read(stale, TYPE) is None
    assert classify(stale).kind is None


def test_local_the_cloud_reading_goes_first() -> None:
    """Once the cloud delivers the path, its entity's reading counts."""
    view: Any = _CloudView({TYPE: _type()})
    cloud = _type("liquid_water")
    view.data[TYPE] = ResourceSnapshot(
        cloud.resource, True, NOW, NOW, freshness=Freshness.FRESH
    )
    reading = read(view, TYPE)
    assert reading is not None and reading.value == "liquid_water"
    assert classify(view).kind == "brine"
