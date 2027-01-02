"""L-07 and L-14: further temperature levels of an iCom system on EMS1.

L-07: the levels of the permanent modes of a heating circuit (``frost``,
``low``, ``high``) are writable like ``day`` and ``night``.
L-14: the hot water levels (``temperatureLevels/on`` and, where reported,
``off``) are writable as well. Each only on an iCom gateway on the EMS1
bus, only where the gateway reports the path as writable with its limits,
with the limits and step it reports. The levels of the permanent modes are
disabled by default where the circuit also reports day or night (a circuit
without both: test_icom_ems1_permanent_levels), the hot water levels enabled
like day and night. A change is
read fresh, sent once and read back on the iCom schedule. Synthetic values;
expected, untested on a real installation.
"""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating import legacy_bus_controls as legacy
from custom_components.bosch_buderus_heating.icom_profile import ICOM_READ_BACK_DELAYS
from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.pointt import (
    PointTError,
    Resource,
    ResourceMetadata,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.writes import assess_control
from tests.helpers.write_contract import (
    CONFIRMED,
    DEVIATING,
    RATE_LIMIT_STATUS,
    REFUSED_STATUSES,
    SERVER_ERROR_STATUSES,
    TIMEOUT,
    reads_back_after,
)
from tests.test_icom_legacy_bus import (
    CAN,
    EMS1,
    UNCHANGED,
    by_path,
    coordinator_for,
    level,
    number,
)

HC = "/heatingCircuits/hc1/temperatureLevels/"
DHW = "/dhwCircuits/dhw1/temperatureLevels/"


def dhw_level(name: str, value: float = 50.0, **kwargs) -> Resource:
    kwargs.setdefault("minimum", 30.0)
    kwargs.setdefault("maximum", 60.0)
    return number(f"{DHW}{name}", value, **kwargs)


def _all() -> dict[str, Resource]:
    items = (
        *(level(name) for name in ("day", "night", "frost", "low", "high")),
        dhw_level("on"),
        dhw_level("off", 10.0, minimum=5.0, maximum=30.0),
    )
    return {item.path: item for item in items}


def test_the_ems1_levels_are_numbers_with_their_default() -> None:
    numbers = by_path(build_number_descriptions(_all(), EMS1))
    assert set(numbers) == set(_all())
    for name in ("frost", "low", "high"):
        description = numbers[f"{HC}{name}"]
        assert description.translation_key == f"legacy_bus_level_{name}"
        assert description.write_policy is legacy.HC_LEVEL_POLICIES[name]
        assert description.entity_registry_enabled_default is False
    for name in ("on", "off"):
        description = numbers[f"{DHW}{name}"]
        assert description.translation_key == f"legacy_bus_dhw_level_{name}"
        assert description.write_policy is legacy.EMS1_DHW_LEVEL_POLICIES[name]
        assert description.entity_registry_enabled_default is True
    # Day and night stay enabled.
    assert numbers[f"{HC}day"].entity_registry_enabled_default is True
    assert numbers[f"{HC}night"].entity_registry_enabled_default is True


def test_the_limits_and_step_come_from_the_gateway() -> None:
    resources = {
        item.path: item
        for item in (
            level("frost", 5.0, minimum=2.0, maximum=10.0, step=1.0),
            dhw_level("on", 52.0, minimum=35.0, maximum=65.0),
        )
    }
    numbers = by_path(build_number_descriptions(resources, EMS1))
    frost = numbers[f"{HC}frost"]
    assert (frost.native_min_value, frost.native_max_value) == (2.0, 10.0)
    assert frost.native_step == 1.0
    on = numbers[f"{DHW}on"]
    assert (on.native_min_value, on.native_max_value) == (35.0, 65.0)
    assert on.native_step == 0.5


@pytest.mark.parametrize(
    ("resource", "reason"),
    [
        (level("low", minimum=None), "missing_bounds"),
        (dhw_level("on", maximum=None), "missing_bounds"),
        (dhw_level("on", unit="%"), "unsupported_unit"),
    ],
)
def test_without_limits_or_in_another_unit_there_is_no_control(
    resource: Resource, reason: str
) -> None:
    assessment = assess_control(resource, EMS1)
    assert not assessment.eligible
    assert assessment.rejection_reason == reason
    assert not build_number_descriptions({resource.path: resource}, EMS1)


def test_a_level_not_reported_writable_is_no_control() -> None:
    resource = Resource(
        f"{DHW}on",
        value=50.0,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit="C",
            minimum=30.0,
            maximum=60.0,
            writable=False,
        ),
    )
    assert assess_control(resource, EMS1).rejection_reason == "not_writable"
    assert not build_number_descriptions({resource.path: resource}, EMS1)


@pytest.mark.parametrize("context", [*UNCHANGED, CAN])
def test_other_systems_keep_them_as_readings(context) -> None:
    assert not build_number_descriptions(_all(), context)


async def test_a_level_is_written_once_on_the_icom_schedule(hass) -> None:
    coordinator, gateway = coordinator_for(hass, level("high", 22.0), value="EMS1_0")
    gateway.read_back(CONFIRMED)
    await coordinator.async_write_control(
        f"{HC}high", 23.5, legacy.HC_LEVEL_POLICIES["high"]
    )
    assert [(item.path, item.value) for item in gateway.sent] == [(f"{HC}high", 23.5)]
    assert set(gateway.sleeps) <= set(ICOM_READ_BACK_DELAYS)


async def test_a_hot_water_level_is_written_within_its_limits(hass) -> None:
    coordinator, gateway = coordinator_for(hass, dhw_level("on"), value="EMS1_0")
    policy = legacy.EMS1_DHW_LEVEL_POLICIES["on"]
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(f"{DHW}on", 61.0, policy)
    assert gateway.write_count() == 0
    gateway.read_back(CONFIRMED)
    await coordinator.async_write_control(f"{DHW}on", 55.0, policy)
    assert [item.value for item in gateway.sent] == [55.0]


async def test_an_ems2_system_cannot_write_them(hass) -> None:
    coordinator, gateway = coordinator_for(hass, dhw_level("on"), value="EMS2_0")
    with pytest.raises(WriteValidationError):
        await coordinator.async_write_control(
            f"{DHW}on", 55.0, legacy.EMS1_DHW_LEVEL_POLICIES["on"]
        )
    assert gateway.write_count() == 0


@pytest.mark.parametrize(
    "failure",
    [*REFUSED_STATUSES[:3], RATE_LIMIT_STATUS, *SERVER_ERROR_STATUSES, TIMEOUT],
)
async def test_a_failed_write_is_never_sent_again(hass, failure) -> None:
    coordinator, gateway = coordinator_for(
        hass, level("frost", 5.0, minimum=2.0), value="EMS1_0"
    )
    gateway.fail_next_write(failure)
    with pytest.raises(PointTError):
        await coordinator.async_write_control(
            f"{HC}frost", 6.0, legacy.HC_LEVEL_POLICIES["frost"]
        )
    assert gateway.write_count() == 1
    assert (gateway.read_back_count() > 0) is reads_back_after(failure)


async def test_a_read_back_with_another_value_is_not_confirmed(hass) -> None:
    coordinator, gateway = coordinator_for(hass, dhw_level("on"), value="EMS1_0")
    gateway.read_back(DEVIATING)
    with pytest.raises(PointTError):
        await coordinator.async_write_control(
            f"{DHW}on", 55.0, legacy.EMS1_DHW_LEVEL_POLICIES["on"]
        )
    assert gateway.write_count() == 1
