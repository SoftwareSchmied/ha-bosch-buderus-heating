"""Tests for conservatively released heating controls."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    Freshness,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.pointt import (
    AuthenticationError,
    Gateway,
    PointTError,
    RateLimited,
    Resource,
    ResourceMetadata,
    WriteNotConfirmed,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.select import (
    BoschBuderusOperationModeSelect,
    async_setup_entry,
    build_select_descriptions,
)
from custom_components.bosch_buderus_heating.writes import (
    AUXILIARY_HEATER_OPERATION_MODE_POLICY,
    HEATING_CIRCUIT_OPERATION_MODE_POLICY,
    SILENT_MODE_POLICY,
)
from tests.ha_test_helpers import MockConfigEntry, device_info_dict

PATH = "/heatingCircuits/hc1/operationMode"
SILENT_MODE_PATH = "/system/silentMode/enabled"
AUXILIARY_HEATER_MODE_PATH = "/heatSources/additionalHeater/operationMode"


def _resource(**changes: object) -> Resource:
    values = {
        "path": PATH,
        "value": "manual",
        "has_value": True,
        "metadata": ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("off", "manual", "auto"),
            writable=True,
        ),
    }
    values.update(changes)
    return Resource(**values)  # type: ignore[arg-type]


def _select(
    hass: HomeAssistant, resource: Resource | None = None
) -> BoschBuderusOperationModeSelect:
    current = resource or _resource()
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("gateway-one", device_type="K40"), entry
    )
    coordinator.resources = {current.path: current}
    coordinator.data = {
        current.path: ResourceSnapshot(current, True, datetime.now(UTC))
    }
    coordinator.last_update_success = True
    description = build_select_descriptions(coordinator.resources)[0]
    return BoschBuderusOperationModeSelect(coordinator, description)


def test_control_shape_and_identity(hass: HomeAssistant) -> None:
    entity = _select(hass)

    assert entity.available
    assert entity.current_option == "manual"
    assert entity.options == ["off", "manual", "auto"]
    assert entity.name == "Heating circuit 1 \N{EN DASH} Operating mode"
    assert entity.suggested_object_id == entity.name
    assert entity.unique_id == ("gateway-one:heatingCircuits:hc1:operationMode:control")
    assert device_info_dict(entity.device_info)["identifiers"] == {
        (DOMAIN, "gateway-one")
    }
    assert entity.entity_description.entity_registry_enabled_default


def test_control_requires_exact_current_capability_shape() -> None:
    invalid = (
        _resource(path="/system/operationMode"),
        _resource(metadata=ResourceMetadata(resource_type="stringValue")),
        _resource(
            metadata=ResourceMetadata(
                resource_type="floatValue",
                allowed_values=("off", "manual", "auto"),
                writable=True,
            )
        ),
    )

    assert all(build_select_descriptions({item.path: item}) == () for item in invalid)


def test_hot_water_operation_mode_is_dynamic() -> None:
    path = "/dhwCircuits/dhw1/operationMode"
    resource = Resource(
        path=path,
        value="eco",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("Off", "low", "high", "ownprogram", "eco"),
            writable=True,
        ),
    )

    description = build_select_descriptions({path: resource})[0]

    assert description.translation_key == "hot_water_operation_mode"
    assert description.options == ["off", "low", "high", "ownprogram", "eco"]


def test_hot_water_mode_follow_heating_program_is_a_known_option() -> None:
    """A KM200 advertises "HCprogram" (follow the heating program): a known
    option with its own state in every language, none unrecognized."""
    import json
    from pathlib import Path

    from custom_components.bosch_buderus_heating.diagnostics import (
        _control_diagnostics,
    )

    path = "/dhwCircuits/dhw1/operationMode"
    resource = Resource(
        path=path,
        value="HCprogram",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("Off", "high", "HCprogram", "ownprogram"),
            writable=True,
        ),
    )

    description = build_select_descriptions({path: resource})[0]

    assert description.translation_key == "hot_water_operation_mode"
    assert description.options == [
        "off",
        "high",
        "ownprogram",
        "follow_heating_program",
    ]
    report = _control_diagnostics(resource)
    assert report["unrecognized_option_count"] == 0
    assert "HCprogram" in report["advertised_known_options"]
    component = Path(__file__).parents[1] / "custom_components/bosch_buderus_heating"
    for name in (
        "strings.json",
        *sorted(
            str(item.relative_to(component))
            for item in (component / "translations").glob("*.json")
        ),
    ):
        texts = json.loads((component / name).read_text(encoding="utf-8"))
        entity = texts["entity"]
        select = entity["select"]["hot_water_operation_mode"]["state"]
        sensor = entity["sensor"]["hot_water_operation_mode"]["state"]
        assert select["follow_heating_program"] == sensor["follow_heating_program"], (
            name
        )


def test_silent_mode_select_requires_exact_live_capability() -> None:
    resource = Resource(
        path=SILENT_MODE_PATH,
        value="auto",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("off", "auto", "on"),
            writable=True,
        ),
    )

    description = build_select_descriptions({resource.path: resource})[0]

    assert description.translation_key == "silent_mode"
    assert description.options == ["off", "auto", "on"]
    assert description.write_policy is SILENT_MODE_POLICY

    incomplete = Resource(
        path=SILENT_MODE_PATH,
        value="auto",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("off", "auto"),
            writable=True,
        ),
    )
    assert build_select_descriptions({incomplete.path: incomplete})[0].options == [
        "off",
        "auto",
    ]


async def test_silent_mode_select_uses_confirmed_write(hass: HomeAssistant) -> None:
    resource = Resource(
        path=SILENT_MODE_PATH,
        value="auto",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("off", "auto", "on"),
            writable=True,
        ),
    )
    entity = _select(hass, resource)
    writer = AsyncMock()
    entity.coordinator.async_write_control = writer

    assert entity.current_option == "auto"
    assert entity.name == "System \N{EN DASH} Silent mode"

    await entity.async_select_option("on")

    writer.assert_awaited_once_with(SILENT_MODE_PATH, "on", SILENT_MODE_POLICY)


def test_auxiliary_heater_select_requires_exact_live_capability() -> None:
    resource = Resource(
        path=AUXILIARY_HEATER_MODE_PATH,
        value="off",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("off", "manual", "auto"),
            writable=True,
        ),
    )

    description = build_select_descriptions({resource.path: resource})[0]

    assert description.translation_key == "auxiliary_heater_operation_mode"
    assert description.options == ["off", "manual", "auto"]
    assert description.write_policy is AUXILIARY_HEATER_OPERATION_MODE_POLICY

    not_writable = Resource(
        path=AUXILIARY_HEATER_MODE_PATH,
        value="off",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("off", "manual", "auto"),
            writable=False,
        ),
    )
    assert build_select_descriptions({not_writable.path: not_writable}) == ()


async def test_auxiliary_heater_select_uses_confirmed_write(
    hass: HomeAssistant,
) -> None:
    resource = Resource(
        path=AUXILIARY_HEATER_MODE_PATH,
        value="off",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("off", "manual", "auto"),
            writable=True,
        ),
    )
    entity = _select(hass, resource)
    writer = AsyncMock()
    entity.coordinator.async_write_control = writer

    assert entity.current_option == "off"
    assert entity.name == ("Heat generator \N{EN DASH} Auxiliary heater operation mode")

    await entity.async_select_option("auto")

    writer.assert_awaited_once_with(
        AUXILIARY_HEATER_MODE_PATH,
        "auto",
        AUXILIARY_HEATER_OPERATION_MODE_POLICY,
    )


async def test_hot_water_off_uses_ha_safe_option_and_raw_pointt_write(
    hass: HomeAssistant,
) -> None:
    path = "/dhwCircuits/dhw1/operationMode"
    resource = Resource(
        path=path,
        value="Off",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("Off", "low", "high", "ownprogram", "eco"),
            writable=True,
        ),
    )
    entity = _select(hass, resource)
    writer = AsyncMock()
    entity.coordinator.async_write_control = writer

    assert entity.current_option == "off"

    await entity.async_select_option("off")

    writer.assert_awaited_once_with(path, "Off", entity.entity_description.write_policy)


def test_hot_water_mode_read_as_off_is_the_current_option(
    hass: HomeAssistant,
) -> None:
    """P09.8: on every gateway a mode read as "off" is Off, so the select has
    a current option."""
    path = "/dhwCircuits/dhw1/operationMode"
    resource = Resource(
        path=path,
        value="off",
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue",
            allowed_values=("Off", "high", "ownprogram"),
            writable=True,
        ),
    )
    entity = _select(hass, resource)
    assert entity.available
    assert entity.current_option == "off"
    assert entity.options == ["off", "high", "ownprogram"]


def test_control_becomes_unavailable_for_stale_resource(hass: HomeAssistant) -> None:
    entity = _select(hass)
    snapshot = entity.coordinator.data[PATH]
    entity.coordinator.data[PATH] = ResourceSnapshot(
        snapshot.resource,
        True,
        snapshot.last_success,
        freshness=Freshness.STALE,
    )

    assert not entity.available


async def test_select_calls_confirmed_coordinator_write(hass: HomeAssistant) -> None:
    entity = _select(hass)
    writer = AsyncMock()
    entity.coordinator.async_write_control = writer

    await entity.async_select_option("auto")

    # The mode is read again with its write (fresh read before the change).
    writer.assert_awaited_once_with(
        PATH,
        "auto",
        HEATING_CIRCUIT_OPERATION_MODE_POLICY,
        expected=(),
        fresh=(entity.coordinator.data[PATH].resource,),
    )


@pytest.mark.parametrize(
    ("error", "expected_type", "translation_key"),
    [
        (
            WriteValidationError(),
            ServiceValidationError,
            "write_validation_failed",
        ),
        (WriteNotConfirmed(), HomeAssistantError, "write_not_confirmed"),
        (
            AuthenticationError(),
            HomeAssistantError,
            "write_authentication_failed",
        ),
        (RateLimited(None), HomeAssistantError, "write_rate_limited"),
        (PointTError(), HomeAssistantError, "write_failed"),
    ],
)
async def test_select_translates_write_failures(
    hass: HomeAssistant,
    error: Exception,
    expected_type: type[Exception],
    translation_key: str,
) -> None:
    entity = _select(hass)
    entity.coordinator.async_write_control = AsyncMock(side_effect=error)

    with pytest.raises(expected_type) as caught:
        await entity.async_select_option("auto")
    assert caught.value.translation_key == translation_key


async def test_platform_adds_dynamic_controls(hass: HomeAssistant) -> None:
    entity = _select(hass)
    entry = SimpleNamespace(
        async_on_unload=Mock(),
        runtime_data=SimpleNamespace(bacon=None, coordinators=(entity.coordinator,)),
    )
    added: list[BoschBuderusOperationModeSelect] = []

    await async_setup_entry(hass, entry, added.extend)
    entry.async_on_unload.call_args.args[0]()

    assert len(added) == 1
    await entity.coordinator.async_shutdown()


async def test_two_circuits_keep_independent_operation_mode_options(
    hass: HomeAssistant,
) -> None:
    first = _resource()
    second = replace(
        first,
        path="/heatingCircuits/hc2/operationMode",
        metadata=replace(first.metadata, allowed_values=("manual", "auto")),
    )
    coordinator = _select(hass).coordinator
    coordinator.resources[second.path] = second
    coordinator.data[second.path] = ResourceSnapshot(second, True, datetime.now(UTC))
    entry = SimpleNamespace(
        async_on_unload=Mock(),
        runtime_data=SimpleNamespace(bacon=None, coordinators=(coordinator,)),
    )
    added: list[BoschBuderusOperationModeSelect] = []

    await async_setup_entry(hass, entry, added.extend)
    entry.async_on_unload.call_args.args[0]()

    assert len(added) == 2
    hc1, hc2 = added
    assert hc1.options == ["off", "manual", "auto"]
    assert hc2.options == ["manual", "auto"]
    assert hc2.available
    assert hc2.current_option == "manual"
    assert hc2.name == "Heating circuit 2 \N{EN DASH} Operating mode"
    assert hc2.suggested_object_id == hc2.name
    assert hc2.unique_id == "gateway-one:heatingCircuits:hc2:operationMode:control"
    writer = AsyncMock()
    coordinator.async_write_control = writer
    await hc2.async_select_option("auto")
    writer.assert_awaited_once_with(
        second.path,
        "auto",
        HEATING_CIRCUIT_OPERATION_MODE_POLICY,
        expected=(),
        fresh=(second,),
    )
    await coordinator.async_shutdown()


@pytest.mark.parametrize(
    ("advertised", "expected"),
    [
        (("manual",), ["manual"]),
        (("manual", "off"), ["off", "manual"]),
        (
            ("auto", "manual", "future-private-option"),
            ["manual", "auto", "future-private-option"],
        ),
        (("manual", "manual", "auto"), ["manual", "auto"]),
    ],
)
def test_heating_mode_subsets_expose_all_advertised_string_options(
    hass: HomeAssistant, advertised: tuple[object, ...], expected: list[str]
) -> None:
    original = _resource()
    resource = replace(
        original,
        metadata=replace(original.metadata, allowed_values=advertised),
    )
    entity = _select(hass, resource)
    assert entity.options == expected
    assert entity.entity_description.options == expected
    assert entity.available


def test_heating_options_follow_current_metadata_without_changing_identity(
    hass: HomeAssistant,
) -> None:
    entity = _select(hass)
    original = entity.coordinator.data[PATH].resource
    unique_id = entity.unique_id
    for advertised, expected in (
        (("manual", "auto"), ["manual", "auto"]),
        (("off", "manual", "auto"), ["off", "manual", "auto"]),
        (("manual", "future-private-option"), ["manual", "future-private-option"]),
    ):
        current = replace(
            original,
            metadata=replace(original.metadata, allowed_values=advertised),
        )
        entity.coordinator.data[PATH] = ResourceSnapshot(
            current, True, datetime.now(UTC)
        )
        assert entity.options == expected
        assert entity.available
        assert entity.unique_id == unique_id
    entity.coordinator.data = {}
    assert entity.options == []
    assert entity.current_option is None
    assert not entity.available
