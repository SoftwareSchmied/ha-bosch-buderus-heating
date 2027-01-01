"""ON-2 units: the gap filler of the local access under a cloud (P1, 0f
no. 26), the hand-over of a view to the next source of a plant (P5,
INV-28/AK-07) and the schema of a reading the local plant view serves alone
(P8, plan 3.16): which readings fill a gap, when the gap gives way, what the
source that took a view over shows until its first own cycle, and which
unit and classes a local reading without its own keeps."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.components.sensor import SensorDeviceClass, SensorStateClass
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.update_coordinator import UpdateFailed
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import local_gap_fill
from custom_components.bosch_buderus_heating.control import refuse_in_hold
from custom_components.bosch_buderus_heating.coordinator import (
    ResourceSnapshot,
    SnapshotSource,
)
from custom_components.bosch_buderus_heating.local_gap_fill import (
    fills_gap,
    gap_snapshots,
)
from custom_components.bosch_buderus_heating.local_plant_view import (
    from_template,
    template_compatible,
)
from custom_components.bosch_buderus_heating.managed_local_plant import _fits
from custom_components.bosch_buderus_heating.managed_pointt import (
    ManagedPointTCoordinator,
)
from custom_components.bosch_buderus_heating.pointt.models import (
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions

MOD = "/heatSources/actualModulation"
HOT_WATER = "/dhwCircuits/dhw1/actualTemp"
COUNTER = "/heatSources/emon/chConsumption"
NOT_PAIRED = "/heatSources/hs1/refrigerant/hotGasTemp"
OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
AT = datetime(2026, 12, 30, 6, 0, tzinfo=UTC)


def _observation(path: str, value: float) -> Any:
    return SimpleNamespace(path=path, value=value, observed_at=AT)


def _local_form(observation: Any) -> tuple[Resource, None]:
    """The cloud form of a local reading (as cloud_form builds it)."""
    return (
        Resource(
            path=observation.path,
            value=observation.value,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue", unit="%"),
        ),
        None,
    )


def _plant(
    observations: dict[str, Any],
    *,
    resources: dict[str, Resource] | None = None,
    data: dict[str, ResourceSnapshot] | None = None,
    templates: dict[str, Resource] | None = None,
    read_only: bool = False,
) -> Any:
    known = {"/system/sensors/temperatures/outdoor_t1": Resource(path="/x")}
    return SimpleNamespace(
        local_selection=SimpleNamespace(local_observations=lambda: observations),
        resources=known if resources is None else resources,
        data=data or {},
        read_only_view=read_only,
        inventory=SimpleNamespace(
            templates=lambda gateway_id: templates or {},
            resources=lambda gateway_id: {},
        ),
        gateway=SimpleNamespace(gateway_id="gw"),
    )


def test_oa_on_2_s04_which_readings_fill_a_gap() -> None:
    """OA-ON-2-S04 (P1, 0f no. 26): a paired reading that is no counter
    fills a gap of the cloud; a counter (its rule needs the cloud's count)
    and a reading without a pair (a local single entity keeps it) do not."""
    assert fills_gap(MOD)
    assert fills_gap(HOT_WATER)
    assert not fills_gap(COUNTER)
    assert not fills_gap(NOT_PAIRED)


def test_oa_on_2_s05_a_gap_is_filled_until_the_cloud_delivers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-ON-2-S05 (P1, 5b): the current local reading of a path the cloud
    does not deliver becomes a snapshot of its cloud entity (source local,
    read-only, with the stored description where it fits); a path the cloud
    delivers or has gives way; before the cloud's paths are known, in a
    read-only view and for a counter nothing fills a gap; the memo keeps a
    snapshot per reading and forgets a reading that went."""
    monkeypatch.setattr(local_gap_fill, "cloud_form", _local_form)
    observations = {MOD: _observation(MOD, 42.0), COUNTER: _observation(COUNTER, 9.0)}
    template = Resource(
        path=MOD,
        value=1.0,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue", unit="%", maximum=100.0, writable=True
        ),
    )
    memo: local_gap_fill.GapMemo = {}
    found = gap_snapshots(_plant(observations, templates={MOD: template}), memo)
    assert list(found) == [MOD]
    snapshot = found[MOD]
    assert snapshot.available and snapshot.source is SnapshotSource.LOCAL
    assert snapshot.resource.value == 42.0
    assert snapshot.resource.metadata.maximum == 100.0
    assert snapshot.resource.metadata.writable is False
    # The same reading: the same snapshot (memo).
    again = gap_snapshots(_plant(observations, templates={MOD: template}), memo)
    assert again[MOD] is snapshot
    # The cloud delivers the path (or has it): the gap gives way.
    delivered = ResourceSnapshot(template, True, AT, AT)
    assert gap_snapshots(_plant(observations, data={MOD: delivered}), {}) == {}
    assert gap_snapshots(_plant(observations, resources={MOD: template}), {}) == {}
    # The cloud's paths unknown, a read-only view: nothing.
    assert gap_snapshots(_plant(observations, resources={}), {}) == {}
    assert gap_snapshots(_plant(observations, read_only=True), {}) == {}
    # The reading went: the memo forgets it.
    assert gap_snapshots(_plant({}), memo) == {}
    assert memo == {}


def test_oa_on_3_s05_a_withheld_stored_path_takes_the_local_reading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-ON-3-S05 (0f no. 26 with no. 31): a stored path the cloud withholds
    (refused, or outside the positive list of the Open Web API) stays in its
    resources only for the object of its entity (P10, start from the
    inventory); the cloud does not deliver it, so the current local reading
    fills the gap. A stored path the cloud does not withhold gives way as
    before."""
    monkeypatch.setattr(local_gap_fill, "cloud_form", _local_form)
    observations = {MOD: _observation(MOD, 42.0)}
    stored = {MOD: Resource(path=MOD)}
    plant = _plant(observations, resources=stored)
    plant.withholds = lambda path: path == MOD
    found = gap_snapshots(plant, {})
    assert list(found) == [MOD] and found[MOD].resource.value == 42.0
    plant.withholds = lambda path: False
    assert gap_snapshots(plant, {}) == {}


def _coordinator(**attributes: Any) -> Any:
    coordinator = object.__new__(ManagedPointTCoordinator)
    defaults: dict[str, Any] = {
        "last_update_success": False,
        "cloud_hold": SimpleNamespace(holding=lambda now: False),
        "_cloud_auth_required": lambda: False,
        "_cloud_source_stopped": lambda: False,
        "gateway": SimpleNamespace(gateway_id="gw"),
        "data": {},
        "local_selection": None,
        "_remove_local_listener": None,
        "local_only_forms": {},
    }
    for name, value in {**defaults, **attributes}.items():
        setattr(coordinator, name, value)
    return coordinator


def _snapshot() -> ResourceSnapshot:
    return ResourceSnapshot(Resource(path=MOD, value=1.0, has_value=True), True, AT, AT)


async def test_oa_on_2_s06_the_controls_hold_until_the_first_own_cycle() -> None:
    """OA-ON-2-S06 (P5, INV-28): a source that took a view over counts as
    usable for the display (its controls show the carried values) until its
    first own cycle ended, also one that failed; never without a carried
    view, after a success (then the cycle decides) or with a sign-in to
    repeat."""
    valid = {MOD: dt_util.utcnow() + timedelta(minutes=5)}
    taken = _coordinator(_carried={MOD: _snapshot()}, _carried_ends=valid)
    assert taken.cloud_holding()
    assert not _coordinator().cloud_holding()
    assert not _coordinator(
        _carried={MOD: _snapshot()},
        _carried_ends=valid,
        _cloud_auth_required=lambda: True,
    ).cloud_holding()
    # RV-ON-2 K-2: not beyond the validity of the values carried over.
    assert not _coordinator(
        _carried={MOD: _snapshot()},
        _carried_ends={MOD: dt_util.utcnow() - timedelta(seconds=1)},
    ).cloud_holding()

    async def fails(update: Any) -> Any:
        raise UpdateFailed("no answer")

    taken._updates = SimpleNamespace(run=fails)
    with pytest.raises(UpdateFailed):
        await ManagedPointTCoordinator._async_update_data(taken)
    assert not taken.cloud_holding()


def test_oa_on_2_s07_only_a_view_handed_over_is_carried() -> None:
    """OA-ON-2-S07 (P5, K-4): the new source carries the values of a view
    of the same gateway that hands over (also from the other cloud); a view
    that does not hand over, one of another gateway or anything else gives
    nothing. Handing over keeps the view after the stop also without a
    local access."""
    previous = _coordinator(
        data={MOD: _snapshot()}, validity_limit=lambda snapshot: timedelta(minutes=5)
    )
    assert not previous.retain_for_local()
    new = _coordinator()
    new.carry_over(previous)
    assert dict(new._carried) == {}
    previous.hand_over()
    assert previous.retain_for_local()
    other = _coordinator(gateway=SimpleNamespace(gateway_id="other"))
    other.carry_over(previous)
    assert dict(other._carried) == {}
    new.carry_over(object())
    assert dict(new._carried) == {}
    new.carry_over(previous)
    assert list(new._carried) == [MOD]
    # RV-ON-2 K-2: up to the end of its validity in the view it came from.
    assert new._carried_ends == {MOD: AT + timedelta(minutes=5)}


def test_on_n4_s04_a_view_handed_over_carries_its_local_single_entities() -> None:
    """ON-N4-S04 (P3, P4; K-4): the new source takes over the local single
    entities the view that hands over built, with their form, so it builds
    them as well while no reading of them is current; a view that does not
    hand over, or one of another gateway, gives none."""
    form = object()
    previous = _coordinator(local_only_forms={NOT_PAIRED: form})
    new = _coordinator()
    new.carry_over(previous)
    assert dict(new.carried_local_only) == {}
    previous.hand_over()
    other = _coordinator(gateway=SimpleNamespace(gateway_id="other"))
    other.carry_over(previous)
    assert dict(other.carried_local_only) == {}
    new.carry_over(previous)
    assert dict(new.carried_local_only) == {NOT_PAIRED: form}


def test_oa_on_2_s08_a_view_that_hands_over_takes_no_change() -> None:
    """OA-ON-2-S08 (P5, INV-28, plan 8.5 P9): the view of the old cloud
    shows its controls until the next source publishes, but a change is
    refused as with a stopped cloud (it never reaches the old cloud); the
    running source of a view handed over writes as before."""
    view = _coordinator(
        source=SimpleNamespace(current=lambda: False),
        client=SimpleNamespace(backoff=None),
        _cloud_backoff_until=0.0,
        _circuit_open_until=0.0,
        last_update_success=True,
    )
    assert view._cloud_down() == (None, None)
    assert not view.cloud_holding()
    view.hand_over()
    # Shown (the display hold), every change refused (refuse_in_hold).
    assert view._cloud_down() == ("cloud_stopped", None)
    assert view.cloud_holding()
    with pytest.raises(HomeAssistantError):
        refuse_in_hold(view)
    view.source = SimpleNamespace(current=lambda: True)
    assert view._cloud_down() == (None, None)
    assert not view.cloud_holding()


def _temperature(
    unit: str | None = "C", kind: str | None = "floatValue", value: float = 21
) -> Resource:
    return Resource(
        path=OUTDOOR,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type=kind, unit=unit),
    )


def test_oa_on_2_s09_a_local_reading_without_unit_takes_the_stored_one() -> None:
    """OA-ON-2-S09 (P8, plan 3.16, _LOST_SCHEMA): a local document without a
    unit or a type of its own takes those of the stored cloud description,
    so the sensor the local plant view serves alone keeps unit, device class
    and state class; a unit or type of its own must match it."""
    stored = _temperature()
    for local in (_temperature(unit=None), _temperature(unit=None, kind=None)):
        assert template_compatible(local, stored)
        taken = from_template(local, stored)
        (description,) = build_sensor_descriptions({OUTDOOR: taken})
        assert description.native_unit_of_measurement == "°C"
        assert description.device_class is SensorDeviceClass.TEMPERATURE
        assert description.state_class is SensorStateClass.MEASUREMENT
        assert taken.value == 21
    assert template_compatible(_temperature(), stored)
    assert not template_compatible(_temperature(unit="K"), stored)
    assert not template_compatible(_temperature(kind="integerValue"), stored)
    # Without a stored description the reading keeps its own (no) unit.
    (bare,) = build_sensor_descriptions({OUTDOOR: _temperature(unit=None)})
    assert bare.native_unit_of_measurement is None
    assert bare.device_class is None


def test_oa_on_2_s10_a_later_reading_without_unit_fits_the_entity() -> None:
    """OA-ON-2-S10 (P8): a later local reading without a unit or type of its
    own fits the entity whose shape took the stored description (the value
    stays shown with the stored unit); one with another unit or type of its
    own does not."""
    shape = _temperature()
    assert _fits(_temperature(unit=None, value=4.5), shape)
    assert _fits(_temperature(unit=None, kind=None), shape)
    assert _fits(_temperature(), shape)
    assert not _fits(_temperature(unit="K"), shape)
    assert not _fits(_temperature(kind="integerValue"), shape)
    # A shape without a unit takes no reading with a unit of its own.
    assert not _fits(_temperature(), _temperature(unit=None))
