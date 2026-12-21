"""L-09: the outdoor temperature recording of an iCom system on CAN.

An iCom gateway on the CAN bus shows its outdoor temperature under
``/system/sensors/outdoorTemperatures/t1`` and records it under the same
path below ``/recordings``. It is read from the cloud for an iCom gateway
that shows that reading (also without any other reading a recording
belongs to), as a mean like the outdoor temperature of other plants, on the
outdoor reading's device. Other plants are never asked for it. Synthetic
answers; expected, untested on a real installation.
"""

from __future__ import annotations

from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.recordings import gating
from custom_components.bosch_buderus_heating.recordings.measures import (
    entity_name,
    measures,
)
from custom_components.bosch_buderus_heating.recordings.series import (
    BY_KEY,
    CAN_OUTDOOR_KEY,
    CAN_OUTDOOR_SERIES,
    OUTDOOR_PATH,
)
from tests.test_icom_heat_pump_recordings import (
    ANCHOR,
    NOW,
    plant,
    recording,
    recordings,
)
from tests.test_plant_inputs import _coordinator as plant_coordinator
from tests.test_plant_inputs import _start
from tests.test_recordings_manager import Clock

CAN_OUTDOOR = "/system/sensors/outdoorTemperatures/t1"


def _case(device_type: str = "icom", bus: str = "CAN") -> dict[str, Any]:
    return {
        "header": {"case": "synthetic"},
        "gateway": {"device_type": device_type, "firmware": "4.1.2"},
        "cloud": None,
        "local": None,
        "values": {"/system/bus": bus},
        "expected": {},
    }


async def _can_plant(
    hass: HomeAssistant, *, device_type: str = "icom", outdoor: bool = True
) -> Any:
    coordinator = plant_coordinator(hass, _case(device_type))
    if outdoor:
        coordinator.resources[CAN_OUTDOOR] = Resource(
            CAN_OUTDOOR,
            value=4.5,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
        )
    coordinator.local_selection.running_sources = lambda: ()
    await _start(hass, coordinator)
    return coordinator


def _outdoor(interval: str) -> dict[str, Any]:
    return recording(interval, 48.0, count=12, unit="C")


def test_the_series_is_a_cloud_mean_on_the_outdoor_reading() -> None:
    assert BY_KEY[CAN_OUTDOOR_KEY] is CAN_OUTDOOR_SERIES
    assert CAN_OUTDOOR_SERIES.path == "/recordings" + CAN_OUTDOOR
    assert CAN_OUTDOOR_SERIES.path != OUTDOOR_PATH
    assert CAN_OUTDOOR_SERIES.cloud_only and CAN_OUTDOOR_SERIES.mean
    (measure,) = measures({CAN_OUTDOOR_KEY})
    assert measure.anchor == CAN_OUTDOOR
    assert measure.kind == "outdoor"
    assert measure.counter is not None
    assert measure.counter.suffixes == ("system:sensors:outdoorTemperatures:t1",)


@pytest.mark.parametrize(
    ("icom", "paths", "asked"),
    [
        (True, (CAN_OUTDOOR,), True),
        (True, ("/system/sensors/temperatures/outdoor_t1",), False),
        (True, (), False),
        (False, (CAN_OUTDOOR,), False),
    ],
)
def test_the_gate(icom: bool, paths: tuple[str, ...], asked: bool) -> None:
    assert gating.allowed(CAN_OUTDOOR_SERIES, paths, icom=icom) is asked


async def test_a_can_plant_reads_its_outdoor_recording(hass: HomeAssistant) -> None:
    coordinator = await _can_plant(hass)
    assert gating.icom_can_outdoor(coordinator)
    manager, calls = await recordings(
        hass, coordinator, Clock(NOW), {CAN_OUTDOOR_SERIES.path: _outdoor}
    )
    await manager.async_run("start")
    asked = {path for path, _ in calls}
    assert CAN_OUTDOOR_SERIES.path in asked
    # Never the outdoor path of an EMS system.
    assert OUTDOOR_PATH not in asked
    assert CAN_OUTDOOR_KEY in manager.available()
    spec = next(spec for spec in manager.specs() if spec.measure.key == CAN_OUTDOOR_KEY)
    assert spec.key.startswith("system:sensors:outdoorTemperatures:t1:")
    assert spec.measure.anchor == CAN_OUTDOOR
    assert "(system recording)" in entity_name("en", spec)
    report = manager.diagnostics()["series"][CAN_OUTDOOR_KEY]  # type: ignore[index]
    assert report["cloud"] == "ok"
    await coordinator.async_shutdown()


async def test_a_missing_recording_gives_no_entity(hass: HomeAssistant) -> None:
    coordinator = await _can_plant(hass)
    manager, calls = await recordings(hass, coordinator, Clock(NOW), {})
    await manager.async_run("start")
    assert CAN_OUTDOOR_SERIES.path in {path for path, _ in calls}
    assert CAN_OUTDOOR_KEY not in manager.available()
    report = manager.diagnostics()["series"][CAN_OUTDOOR_KEY]  # type: ignore[index]
    assert report["cloud"] == "missing"
    await coordinator.async_shutdown()


async def test_an_icom_plant_without_the_can_reading_is_not_asked(
    hass: HomeAssistant,
) -> None:
    coordinator = await plant(hass, "issue_104_icom_boiler")
    assert ANCHOR in coordinator.resources
    manager, calls = await recordings(
        hass, coordinator, Clock(NOW), {CAN_OUTDOOR_SERIES.path: _outdoor}
    )
    await manager.async_run("start")
    assert CAN_OUTDOOR_SERIES.path not in {path for path, _ in calls}
    await coordinator.async_shutdown()


async def test_another_gateway_is_never_asked(hass: HomeAssistant) -> None:
    coordinator = await _can_plant(hass, device_type="MX400")
    assert not gating.icom_can_outdoor(coordinator)
    manager, calls = await recordings(
        hass, coordinator, Clock(NOW), {CAN_OUTDOOR_SERIES.path: _outdoor}
    )
    await manager.async_run("start")
    assert CAN_OUTDOOR_SERIES.path not in {path for path, _ in calls}
    await coordinator.async_shutdown()
