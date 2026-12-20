"""An iCom heating circuit whose pump value only the local access reads.

The cloud of an iCom gateway refuses ``pumpModulation`` of a heating circuit;
the local access reads it (``icom_supplements``) and feeds its sensor. The
calculated values combine the same reading: the circuit's activity sees the
pump, the diagnostics no longer report it as missing, and the activity sensor
is added as soon as the local answer is there, without a reload.
"""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime
from types import SimpleNamespace

from custom_components.bosch_buderus_heating.coordinator import (
    Freshness,
    ResourceSnapshot,
    SnapshotSource,
)
from custom_components.bosch_buderus_heating.derived_activity import (
    activity_inputs_missing,
    circuit_pump,
)
from custom_components.bosch_buderus_heating.derived_inputs import (
    LOCAL,
    Trace,
    read,
)
from custom_components.bosch_buderus_heating.derived_sensors import (
    CircuitActivitySensor,
    track_calculated_sensors,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from tests.helpers.write_contract import ContractGateway, contract_coordinator

NOW = datetime.now(UTC)
ROOT = "/heatingCircuits/hc1"
MODE = ROOT + "/operationMode"
PUMP = ROOT + "/pumpModulation"


class _Selection:
    """The local view of a system with a cloud: answers of the refused list
    only (no local-only readings, no pairs)."""

    def __init__(self, supplements: dict[str, ResourceSnapshot]) -> None:
        self.supplements = supplements

    def supplement_snapshots(self) -> dict[str, ResourceSnapshot]:
        return self.supplements

    def local_only_observations(self) -> dict[str, object]:
        return {}

    def local_only_reading(self, path: str) -> None:
        return None

    def _cached(self, key, compute):
        return compute()

    def update_pass(self):
        return nullcontext()

    def check_writes(self, now) -> None:
        return None

    def select(self, path, snapshot, *, without_cloud):
        return snapshot


def _mode() -> Resource:
    return Resource(
        path=MODE,
        value="auto",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("manual", "auto"),
            writable=True,
        ),
    )


def _pump(value: float) -> ResourceSnapshot:
    resource = Resource(
        path=PUMP,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit="%"),
    )
    return ResourceSnapshot(
        resource, True, NOW, NOW, source=SnapshotSource.LOCAL, freshness=Freshness.FRESH
    )


def _coordinator(hass, supplements: dict[str, ResourceSnapshot]):
    coordinator = contract_coordinator(
        hass, ContractGateway(_mode()), device_type="icom"
    )
    coordinator.local_selection = _Selection(supplements)
    return coordinator


async def test_the_local_pump_value_is_an_input_of_the_activity(hass) -> None:
    coordinator = _coordinator(hass, {PUMP: _pump(40.0)})
    assert PUMP not in coordinator.data

    reading = read(coordinator, PUMP)
    assert reading is not None
    assert (reading.value, reading.origin) == (40.0, LOCAL)
    trace = Trace()
    assert circuit_pump(coordinator, ROOT, trace) is True
    assert trace.attribute() == {PUMP: LOCAL}
    assert activity_inputs_missing(coordinator) == {}
    coordinator.local_selection = _Selection({PUMP: _pump(0.0)})
    assert circuit_pump(coordinator, ROOT) is False


class _NotingSelection(_Selection):
    """The local view that records which answers a calculation combined."""

    def __init__(self, supplements: dict[str, ResourceSnapshot]) -> None:
        super().__init__(supplements)
        self.noted: list[str] = []

    def note_calculation_input(self, path: str) -> None:
        self.noted.append(path)


async def test_a_calculation_notes_the_local_answers_it_combines(hass) -> None:
    """The local access then reads them as used, also while their own
    entities are disabled; a reading the cloud has is not noted."""
    coordinator = _coordinator(hass, {})
    selection = _NotingSelection({PUMP: _pump(40.0)})
    coordinator.local_selection = selection
    assert circuit_pump(coordinator, ROOT) is True
    assert set(selection.noted) == {PUMP}

    selection.noted.clear()
    coordinator.data[PUMP] = ResourceSnapshot(_pump(55.0).resource, True, NOW)
    read(coordinator, PUMP)
    assert selection.noted == []


class _TooOldSelection(_NotingSelection):
    """A local view whose answer is too old for an input of a calculation
    (older than three periods of a used path)."""

    def note_calculation_input(self, path: str) -> bool:
        super().note_calculation_input(path)
        return False


async def test_an_answer_too_old_for_a_calculation_is_left_out(hass) -> None:
    """Noted all the same, so the local access reads it at once."""
    coordinator = _coordinator(hass, {})
    selection = _TooOldSelection({PUMP: _pump(40.0)})
    coordinator.local_selection = selection
    assert read(coordinator, PUMP) is None
    assert selection.noted == [PUMP]
    assert activity_inputs_missing(coordinator) == {}


async def test_without_a_local_answer_the_pump_stays_missing(hass) -> None:
    coordinator = _coordinator(hass, {})
    assert read(coordinator, PUMP) is None
    assert activity_inputs_missing(coordinator) == {"hc1": ["pump"]}


async def test_a_cloud_reading_of_the_pump_goes_first(hass) -> None:
    coordinator = _coordinator(hass, {PUMP: _pump(40.0)})
    cloud = _pump(55.0).resource
    # Read now (a cloud reading past its validity limit would not count).
    coordinator.data[PUMP] = ResourceSnapshot(cloud, True, datetime.now(UTC))
    reading = read(coordinator, PUMP)
    assert reading is not None and reading.value == 55.0


async def test_the_activity_sensor_is_added_when_the_local_answer_comes(hass) -> None:
    coordinator = _coordinator(hass, {})
    added: list[object] = []
    unloads: list[object] = []
    entry = SimpleNamespace(async_on_unload=unloads.append)
    track_calculated_sensors(entry, coordinator, added.extend)
    assert not any(isinstance(item, CircuitActivitySensor) for item in added)

    coordinator.local_selection = _Selection({PUMP: _pump(40.0)})
    coordinator.async_update_listeners()

    activity = [item for item in added if isinstance(item, CircuitActivitySensor)]
    assert len(activity) == 1
    # Added once: a further update adds nothing again.
    coordinator.async_update_listeners()
    assert len([i for i in added if isinstance(i, CircuitActivitySensor)]) == 1
