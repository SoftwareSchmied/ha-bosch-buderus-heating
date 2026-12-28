"""Tests for bounded discovery, privacy, polling, and naming rules."""

from __future__ import annotations

from unittest.mock import AsyncMock, call

import pytest

from custom_components.bosch_buderus_heating.discovery import (
    ROOT_RESOURCE_PATHS,
    DiscoveryDiagnostics,
    _optional_children,
    async_discover_resources,
)
from custom_components.bosch_buderus_heating.holidays import HOLIDAY_RESOURCE_PATHS
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    InvalidBatchEnvelope,
    InvalidPayload,
    RateLimited,
    RequestMetrics,
    Resource,
    ResourceError,
    ResourceForbidden,
    ResourceMetadata,
    ResourceNotFound,
    ResourceReference,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    CapabilityMaturity,
    PollGroup,
    capability_maturity,
    configured_device_name,
    entity_enabled_by_default,
    is_opt_in_diagnostic_resource,
    is_private_resource,
    logical_device_for_path,
    poll_group,
    resource_name,
    supports_entity,
)


async def test_malformed_reference_is_dropped_without_losing_other_roots():
    """X91: an invalid reference names nothing to read; the root stays
    readable without a fallback read, and the other roots stay."""
    from custom_components.bosch_buderus_heating.pointt.parsers import (
        parse_batch_response,
    )

    client = AsyncMock()
    payload = [
        {
            "gatewayId": "gateway",
            "resourcePaths": [
                {
                    "resourcePath": "/heatingCircuits",
                    "serverStatus": 200,
                    "gatewayResponse": {
                        "status": 200,
                        "payload": {
                            "references": ["../broken"],
                        },
                    },
                },
                {
                    "resourcePath": "/notifications",
                    "serverStatus": 200,
                    "gatewayResponse": {"status": 200, "payload": {"values": []}},
                },
            ],
        }
    ]
    client.get_resources_bulk.side_effect = lambda gateway, paths: parse_batch_response(
        payload,
        gateway_id=gateway,
        requested_paths=paths,
    )
    client.get_resource.return_value = Resource("/heatingCircuits")
    report = DiscoveryDiagnostics()
    result = await async_discover_resources(
        client,
        "gateway",
        roots=("/heatingCircuits", "/notifications"),
        diagnostics=report,
    )
    assert "/notifications" in result
    assert result.get("/heatingCircuits", Resource("/heatingCircuits")).references == ()
    assert report.completed
    client.get_resource.assert_not_awaited()


async def test_discovery_stops_on_item_rate_limit_before_fallback() -> None:
    client = AsyncMock()
    client.get_resources_bulk.return_value = (
        BatchItemResult("gateway", "/notifications", 429),
        BatchItemResult("gateway", "/system", 200, error=InvalidPayload()),
    )
    with pytest.raises(RateLimited):
        await async_discover_resources(client, "gateway")
    client.get_resources_bulk.assert_awaited_once()
    client.get_resource.assert_not_awaited()


async def test_discovery_follows_references_once_and_stays_in_roots() -> None:
    client = AsyncMock()
    resources = {
        "/heatingCircuits": Resource(
            path="/heatingCircuits",
            references=(
                ResourceReference("/heatingCircuits/hc1"),
                ResourceReference("/outside"),
            ),
        ),
        "/heatingCircuits/hc1": Resource(
            path="/heatingCircuits/hc1",
            references=(
                ResourceReference("/heatingCircuits/hc1/operationMode"),
                ResourceReference("/heatingCircuits"),
            ),
        ),
        "/heatingCircuits/hc1/operationMode": Resource(
            path="/heatingCircuits/hc1/operationMode", value="auto", has_value=True
        ),
    }
    client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
        (
            BatchItemResult(
                gateway_id=gateway,
                path=path,
                status=200,
                resource=resources[path],
            )
            if path in resources
            else BatchItemResult(
                gateway_id=gateway,
                path=path,
                status=404,
                error=ResourceNotFound(path, 404),
            )
        )
        for path in paths
    )

    result = await async_discover_resources(
        client, "gateway", roots=("/heatingCircuits",)
    )

    assert set(result) == set(resources)
    assert client.get_resources_bulk.await_count == 5
    assert client.get_resources_bulk.await_args_list[2] == call(
        "gateway", ("/heatingCircuits/hc1/operationMode",)
    )


async def test_discovery_skips_missing_optional_nodes_and_validates_bounds() -> None:
    client = AsyncMock()
    client.get_resources_bulk.return_value = (
        BatchItemResult(
            gateway_id="gateway",
            path="/system",
            status=404,
            error=ResourceNotFound("/system", 404),
        ),
    )
    assert await async_discover_resources(client, "gateway", roots=("/system",)) == {}
    client.get_resource.assert_not_awaited()
    with pytest.raises(ValueError):
        await async_discover_resources(client, "gateway", maximum_resources=0)


async def test_discovery_recovers_malformed_bulk_item_with_individual_get() -> None:
    client = AsyncMock()
    client.metrics = RequestMetrics()
    client.get_resources_bulk.return_value = (
        BatchItemResult(
            gateway_id="gateway",
            path="/notifications",
            status=200,
            error=InvalidPayload("Resource references must be an array"),
        ),
    )
    notifications = Resource(path="/notifications")
    client.get_resource.return_value = notifications

    resources = await async_discover_resources(
        client, "gateway", roots=("/notifications",)
    )

    assert resources == {"/notifications": notifications}
    client.get_resource.assert_awaited_once_with(
        "gateway", "/notifications", fallback_reason="malformed"
    )


async def test_discovery_recovers_server_and_gateway_5xx_items() -> None:
    client = AsyncMock()
    client.metrics = RequestMetrics()
    client.get_resources_bulk.return_value = (
        BatchItemResult(
            gateway_id="gateway",
            path="/system",
            status=503,
            error=ResourceError("/system", 503),
            server_status=503,
        ),
        BatchItemResult(
            gateway_id="gateway",
            path="/gateway",
            status=502,
            error=ResourceError("/gateway", 502),
            server_status=200,
            gateway_status=502,
        ),
    )
    client.get_resource.side_effect = (
        Resource(path="/system"),
        Resource(path="/gateway"),
    )

    resources = await async_discover_resources(
        client, "gateway", roots=("/system", "/gateway"), maximum_depth=0
    )

    assert tuple(resources) == ("/system", "/gateway")
    assert client.get_resource.await_args_list == [
        call("gateway", "/system", fallback_reason="server_5xx"),
        call("gateway", "/gateway", fallback_reason="gateway_5xx"),
    ]


async def test_discovery_recovers_unreadable_bulk_envelope_with_individual_get() -> (
    None
):
    client = AsyncMock()
    client.metrics = RequestMetrics()
    client.get_resources_bulk.side_effect = InvalidBatchEnvelope(
        "Bulk response did not contain the requested gateway"
    )
    root = Resource(
        path="/root",
        references=(ResourceReference("/root/brand"),),
    )
    brand = Resource(path="/root/brand", value="buderus", has_value=True)
    client.get_resource.side_effect = (root, brand)

    resources = await async_discover_resources(client, "gateway", roots=("/root",))

    assert resources == {"/root": root, "/root/brand": brand}
    assert client.get_resource.await_args_list == [
        call("gateway", "/root", fallback_reason="malformed"),
        call("gateway", "/root/brand", fallback_reason="malformed"),
    ]


async def test_discovery_recovers_all_bounded_roots_without_a_global_fallback_cap() -> (
    None
):
    client = AsyncMock()
    client.metrics = RequestMetrics()
    client.get_resources_bulk.side_effect = InvalidBatchEnvelope(
        "Bulk response did not contain the requested gateway"
    )
    client.get_resource.side_effect = lambda gateway, path, **kwargs: Resource(
        path=path
    )
    roots = tuple(f"/root{index}" for index in range(40))

    resources = await async_discover_resources(client, "gateway", roots=roots)

    assert len(resources) == len(roots)
    assert client.get_resource.await_count == len(roots)
    assert all(
        call.kwargs == {"fallback_reason": "malformed"}
        for call in client.get_resource.await_args_list
    )


# 7: the roots, /system/info (read in the first batch) and the circuits.
@pytest.mark.parametrize("maximum_resources", [7, 512])
async def test_discovery_prioritizes_circuits_before_optional_fallbacks(
    maximum_resources: int,
) -> None:
    client = AsyncMock()
    client.metrics = RequestMetrics()
    hc1 = "/heatingCircuits/hc1"
    hc2 = "/heatingCircuits/hc2"
    hc1_mode = f"{hc1}/operationMode"
    hc2_mode = f"{hc2}/operationMode"
    resources = {
        "/system": Resource("/system"),
        "/heatingCircuits": Resource(
            "/heatingCircuits",
            references=(ResourceReference(hc1), ResourceReference(hc2)),
        ),
        hc1: Resource(hc1, references=(ResourceReference(hc1_mode),)),
        hc2: Resource(hc2, references=(ResourceReference(hc2_mode),)),
        hc1_mode: Resource(hc1_mode, value="off", has_value=True),
        hc2_mode: Resource(hc2_mode, value="off", has_value=True),
    }
    noisy_optional_paths = {
        *_optional_children("/system"),
        *_optional_children(hc1),
    }

    def response(gateway: str, paths: tuple[str, ...]):
        results = []
        for path in paths:
            if path == hc2 or path in noisy_optional_paths:
                results.append(
                    BatchItemResult(
                        gateway,
                        path,
                        502,
                        error=ResourceError(path, 502),
                        server_status=200,
                        gateway_status=502,
                    )
                )
            elif path in resources:
                results.append(BatchItemResult(gateway, path, 200, resources[path]))
            else:
                results.append(
                    BatchItemResult(
                        gateway, path, 404, error=ResourceNotFound(path, 404)
                    )
                )
        return tuple(results)

    async def individual(_gateway: str, path: str, **_kwargs: object) -> Resource:
        if path == hc2:
            return resources[path]
        raise ResourceNotFound(path, 404)

    client.get_resources_bulk.side_effect = response
    client.get_resource.side_effect = individual
    diagnostics = DiscoveryDiagnostics()

    discovered = await async_discover_resources(
        client,
        "gateway",
        roots=("/system", "/heatingCircuits"),
        diagnostics=diagnostics,
        maximum_resources=maximum_resources,
    )

    assert hc2_mode in discovered
    assert client.get_resource.await_args_list[0] == call(
        "gateway", hc2, fallback_reason="gateway_5xx"
    )
    assert client.get_resources_bulk.await_args_list[:3] == [
        call("gateway", ("/system", "/heatingCircuits", "/system/info")),
        call("gateway", (hc1, hc2)),
        call("gateway", (hc1_mode, hc2_mode)),
    ]
    assert diagnostics.paths[hc2].fallback_result == "success"
    if maximum_resources == 512:
        assert client.get_resource.await_count > 30
        assert diagnostics.snapshot()["fallback_attempts"] > 30
        assert diagnostics.completed
    else:
        assert client.get_resource.await_count == 1
        assert diagnostics.stop_reason == "resource_limit"


async def test_discovery_stops_cleanly_at_resource_limit() -> None:
    client = AsyncMock()
    client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
        BatchItemResult(gateway, path, 200, Resource(path=path)) for path in paths
    )

    resources = await async_discover_resources(
        client,
        "gateway",
        roots=("/system", "/gateway"),
        maximum_resources=1,
    )

    assert tuple(resources) == ("/system",)
    assert client.get_resources_bulk.await_count == 1


def test_discovery_includes_exact_optional_holiday_paths() -> None:
    assert set(HOLIDAY_RESOURCE_PATHS).issubset(ROOT_RESOURCE_PATHS)


async def test_discovery_expands_known_opaque_energy_container() -> None:
    client = AsyncMock()
    root = Resource(
        path="/heatSources",
        references=(ResourceReference("/heatSources/emon"),),
    )
    energy_paths = (
        "/heatSources/emon/totalConsumption",
        "/heatSources/emon/chConsumption",
        "/heatSources/emon/dhwConsumption",
        "/heatSources/emon/coolingConsumption",
    )

    def response(gateway: str, paths: tuple[str, ...]):
        results = []
        for path in paths:
            if path == root.path:
                results.append(BatchItemResult(gateway, path, 200, root))
            elif path == "/heatSources/emon":
                results.append(
                    BatchItemResult(
                        gateway,
                        path,
                        403,
                        error=ResourceForbidden(path, 403),
                    )
                )
            else:
                results.append(
                    BatchItemResult(
                        gateway,
                        path,
                        200,
                        Resource(path=path, values=({"compressor": 1.0},)),
                    )
                )
        return tuple(results)

    client.get_resources_bulk.side_effect = response

    resources = await async_discover_resources(
        client, "gateway", roots=("/heatSources",)
    )

    assert set(energy_paths).issubset(resources)


async def test_discovery_probes_known_unadvertised_status_resources() -> None:
    client = AsyncMock()
    roots = (
        Resource(path="/gateway"),
        Resource(path="/system"),
        Resource(path="/heatSources"),
    )
    expected = {
        "/gateway/dataProcessing/status",
        "/system/globalSeasonOptimizer/currentMode",
        "/system/iSRC/supportStatus",
        "/heatSources/additionalHeater/operationMode",
        "/heatSources/additionalHeater/primary/status",
        "/heatSources/additionalHeater/primary/type",
        "/heatSources/chStatus",
        "/heatSources/compressor/status",
        "/heatSources/currentEmergencyMode",
        "/heatSources/Source/eHeater/status",
        "/heatSources/passiveCooling/inflowTemp",
        "/heatSources/pvContactState",
        "/heatSources/smartFunction/active",
        "/heatSources/smartFunction/enabled",
        "/heatSources/standbyMode",
    }

    def response(gateway: str, paths: tuple[str, ...]):
        return tuple(
            BatchItemResult(
                gateway,
                path,
                200,
                next((item for item in roots if item.path == path), None)
                or Resource(path=path, value="off", has_value=True),
            )
            for path in paths
        )

    client.get_resources_bulk.side_effect = response

    resources = await async_discover_resources(
        client,
        "gateway",
        roots=tuple(item.path for item in roots),
    )

    assert expected.issubset(resources)


async def test_discovery_probes_catalog_paths_for_each_reported_heat_source() -> None:
    client = AsyncMock()
    heat_source = "/heatSources/hs7"
    expected = {
        f"{heat_source}/actualPower",
        f"{heat_source}/brineCircuit/collectorInflowTemp",
        f"{heat_source}/brineCircuit/collectorOutflowTemp",
        f"{heat_source}/defrostActive",
        f"{heat_source}/powerPercentage",
    }
    resources = {
        "/heatSources": Resource(
            path="/heatSources",
            references=(ResourceReference(heat_source),),
        ),
        heat_source: Resource(path=heat_source),
    }

    def response(gateway: str, paths: tuple[str, ...]):
        return tuple(
            BatchItemResult(
                gateway,
                path,
                200,
                resources.get(path)
                or Resource(
                    path=path,
                    value=False,
                    has_value=True,
                ),
            )
            for path in paths
        )

    client.get_resources_bulk.side_effect = response

    discovered = await async_discover_resources(
        client, "gateway", roots=("/heatSources",)
    )

    assert expected.issubset(discovered)
    assert not any(path.startswith("/heatSources/hs1/") for path in discovered)


async def test_discovery_probes_optional_families_only_after_container_exists() -> None:
    client = AsyncMock()
    roots = {
        "/heatingCircuits": Resource(
            "/heatingCircuits",
            references=(ResourceReference("/heatingCircuits/hc4"),),
        ),
        "/heatingCircuits/hc4": Resource("/heatingCircuits/hc4"),
        "/dhwCircuits": Resource(
            "/dhwCircuits",
            references=(ResourceReference("/dhwCircuits/dhw2"),),
        ),
        "/dhwCircuits/dhw2": Resource("/dhwCircuits/dhw2"),
        "/solarCircuits": Resource("/solarCircuits"),
        "/solarCircuits/sc1": Resource("/solarCircuits/sc1"),
        "/ventilation": Resource("/ventilation"),
        "/ventilation/zone1": Resource("/ventilation/zone1"),
        "/zones": Resource("/zones", references=(ResourceReference("/zones/zone3"),)),
        "/zones/zone3": Resource("/zones/zone3"),
        "/devices": Resource(
            "/devices", references=(ResourceReference("/devices/device9"),)
        ),
        "/devices/device9": Resource("/devices/device9"),
    }
    requested: set[str] = set()

    def response(gateway: str, paths: tuple[str, ...]):
        requested.update(paths)
        return tuple(
            (
                BatchItemResult(gateway, path, 200, roots[path])
                if path in roots
                else BatchItemResult(
                    gateway,
                    path,
                    404,
                    error=ResourceNotFound(path, 404),
                )
            )
            for path in paths
        )

    client.get_resources_bulk.side_effect = response

    await async_discover_resources(
        client,
        "gateway",
        roots=(
            "/heatingCircuits",
            "/dhwCircuits",
            "/solarCircuits",
            "/ventilation",
            "/zones",
            "/devices",
        ),
    )

    assert "/heatingCircuits/hc4/boostMode" in requested
    assert "/dhwCircuits/dhw2/volumeFlow" in requested
    assert "/solarCircuits/sc1/solarYield" in requested
    assert "/ventilation/zone1/sensors/supplyTemp" in requested
    assert "/zones/zone3/averageCurrentTemperature" in requested
    assert "/devices/device9/battery" in requested
    assert "/heatingCircuits/hc1/boostMode" not in requested


def test_catalog_privacy_polling_devices_and_names() -> None:
    assert is_private_resource("/gateway/wifi/mac")
    assert is_private_resource("/devices/device1/sgtin")
    assert is_private_resource("/pv/commissioning")
    assert is_private_resource("/pv/commissioning/params")
    assert is_private_resource("/pv/commissioning/params/inverterIp")
    assert is_private_resource("/pv/commissioning/inverterInfo")
    assert not is_private_resource("/pv/commissioning/state")
    assert not is_private_resource("/pv/commissioning/enable")
    assert is_opt_in_diagnostic_resource("/gateway/serialId")
    assert is_opt_in_diagnostic_resource("/gateway/uuid")
    assert is_opt_in_diagnostic_resource("/system/country")
    assert is_opt_in_diagnostic_resource("/system/info")
    assert not is_opt_in_diagnostic_resource("/gateway/wifi/ssid")
    assert is_opt_in_diagnostic_resource("/gateway/wifi/mac")  # R-39
    assert not supports_entity(
        Resource(path="/gateway/serialId", value="secret", has_value=True)
    )
    writable = Resource(
        path="/heatingCircuits/hc2/operationMode",
        metadata=ResourceMetadata(writable=True),
    )
    assert poll_group(writable) is PollGroup.CONTROL
    logical = logical_device_for_path(writable.path)
    assert logical is not None and logical.logical_id == "hc2"
    assert resource_name(writable.path) == "Betriebsart"
    assert resource_name(writable.path, language="en") == "Operation mode"
    assert resource_name("/heatingCircuits/hc2/currentRoomSetpoint") == (
        "Wunschtemperatur"
    )
    assert resource_name("/heatSources/actualModulation") == "Aktuelle Modulation"
    assert resource_name("/heatSources/systemPressure") == "Systemdruck"
    assert resource_name("/heatSources/compressor/status") == "Status Kompressor"
    # I201 (#201): the inlet is the brine coming back from the collector.
    assert resource_name("/heatSources/hs1/collectorInflowTemp") == (
        "Sole-Eintrittstemperatur"
    )
    assert (
        resource_name(
            "/heatSources/hs1/brineCircuit/collectorOutflowTemp", language="en"
        )
        == "Brine outlet temperature"
    )
    assert resource_name("/heatSources/hs1/defrostActive") == "Abtauvorgang"
    assert resource_name("/solarCircuits/sc1/solarYield") == "Solarertrag"
    assert resource_name("/pool/currentTemp", language="en") == "Current temperature"
    assert resource_name("/heatSources/hs1/actualPower", language="en") == (
        "Current power"
    )
    assert (
        resource_name("/heatSources/Source/eHeater/status", language="en")
        == "Auxiliary heater status"
    )
    assert resource_name("/system/type", language="en") == "System type"
    assert (
        resource_name(
            "/system/sensors/temperatures/outdoorTemperatureSource", language="en"
        )
        == "Outdoor temperature source"
    )
    assert (
        resource_name("/system/variableTariff/supportStatus", language="en")
        == "Variable tariff \N{EN DASH} support"
    )
    assert (
        resource_name("/heatingCircuits/hc1/temperatureLevels/comfort2")
        == "Heiztemperatur"
    )
    assert (
        resource_name("/heatingCircuits/hc1/temperatureLevels/eco")
        == "Absenktemperatur"
    )
    assert resource_name("/dhwCircuits/dhw1/temperatureLevels/high") == (
        "Startschwelle Komfort"
    )
    assert resource_name("/dhwCircuits/dhw1/temperatureLevels/low") == (
        "Startschwelle Eco"
    )
    assert resource_name("/dhwCircuits/dhw1/temperatureLevels/eco") == (
        "Startschwelle Eco+"
    )
    assert resource_name("/dhwCircuits/dhw1/temperatureLevels/off") == (
        "Sollwert Stufe Aus"
    )
    assert (
        resource_name("/heatingCircuits/hc1/switchPrograms/nameA")
        == "Name des Zeitprogramms A"
    )
    assert (
        resource_name("/gateway/update/status", "progress.cur_step")
        == "Softwareupdate Aktueller Schritt"
    )
    assert resource_name("/heatSources/hs1/workingTime", "total") == (
        "Betriebszeit Gesamt"
    )
    assert resource_name("/heatSources/hs1/numberOfStarts", "pool") == (
        "Anzahl der Starts Poolheizung"
    )
    assert (
        resource_name("/heatSources/hs1/numberOfStarts", "pool", language="en")
        == "Number of starts Pool heating"
    )
    assert (
        resource_name("/heatSources/emon/coolingConsumption", "outputProduced")
        == "Kühlung \N{EN DASH} Erzeugte Kühlenergie"
    )
    assert (
        resource_name("/heatSources/emon/totalConsumption", "electricity")
        == "Gesamt \N{EN DASH} Stromverbrauch"
    )
    assert (
        resource_name(
            "/heatSources/emon/totalConsumption",
            "environmental_energy",
        )
        == "Gesamt \N{EN DASH} Umweltenergie (berechnet)"
    )
    assert (
        resource_name(
            "/heatSources/emon/dhwConsumption",
            "compressor",
            language="en",
        )
        == "Hot water \N{EN DASH} Heat pump electricity consumption"
    )
    assert (
        poll_group(
            Resource(
                path="/heatSources/emon/totalConsumption",
                metadata=ResourceMetadata(resource_type="emonValue"),
            )
        )
        is PollGroup.ENERGY
    )
    assert (
        poll_group(Resource(path="/heatSources/systemPressureRange"))
        is PollGroup.STATIC
    )
    assert (
        poll_group(Resource(path="/gateway/dataProcessing/status")) is PollGroup.STATIC
    )
    assert poll_group(Resource(path="/heatSources/hs1/failurelist")) is PollGroup.STATIC
    assert poll_group(Resource(path="/holidayMode/list")) is PollGroup.CONTROL
    assert (
        poll_group(Resource(path="/solarCircuits/sc1/solarYield")) is PollGroup.ENERGY
    )
    assert (
        poll_group(
            Resource(
                path="/heatSources/additionalHeater/operationMode",
                metadata=ResourceMetadata(resource_type="stringValue"),
            )
        )
        is PollGroup.CONTROL
    )
    assert (
        poll_group(
            Resource(
                path="/heatSources/smartFunction/active",
                metadata=ResourceMetadata(resource_type="booleanValue"),
            )
        )
        is PollGroup.FAST
    )
    assert not supports_entity(
        Resource(path="/holidayMode/list", value=[], has_value=True)
    )


def test_optional_catalog_paths_require_the_expected_live_schema() -> None:
    assert supports_entity(
        Resource(
            path="/heatSources/hs1/actualPower",
            value=4.2,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue", unit="kW"),
        )
    )
    assert not supports_entity(
        Resource(
            path="/heatSources/hs1/actualPower",
            value=4.2,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
        )
    )
    assert (
        poll_group(
            Resource(
                path="/heatSources/hs1/actualPower",
                value=4.2,
                has_value=True,
                metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
            )
        )
        # Strictness A4: read on, once an hour, instead of never again.
        is PollGroup.HOURLY
    )
    assert supports_entity(
        Resource(
            path="/heatSources/hs2/defrostActive",
            value=False,
            has_value=True,
            metadata=ResourceMetadata(resource_type="booleanValue"),
        )
    )
    assert not supports_entity(
        Resource(
            path="/heatSources/passiveCooling/inflowTemp",
            value="cold",
            has_value=True,
            metadata=ResourceMetadata(resource_type="stringValue"),
        )
    )
    assert resource_name("/holidayMode/list", language="en") == "Holiday periods"
    assert not supports_entity(
        Resource(path="/heatSources/numberOfStarts", value=13, has_value=True)
    )


def test_capability_maturity_controls_entity_publication() -> None:
    assert (
        capability_maturity("/heatSources/actualSupplyTemperature")
        is CapabilityMaturity.VERIFIED
    )
    assert (
        capability_maturity("/heatingCircuits/hc7/operationMode")
        is CapabilityMaturity.WRITE_VERIFIED
    )
    assert (
        capability_maturity("/heatSources/hs2/workingTime")
        is CapabilityMaturity.UNDERSTOOD
    )
    assert (
        capability_maturity("/heatingCircuits/hc2/suWiSwitchMode")
        is CapabilityMaturity.UNDERSTOOD
    )
    assert (
        capability_maturity("/system/powerLimitation/active")
        is CapabilityMaturity.VERIFIED
    )
    assert (
        capability_maturity("/system/silentMode/enabled")
        is CapabilityMaturity.WRITE_VERIFIED
    )
    assert (
        capability_maturity("/heatSources/additionalHeater/operationMode")
        is CapabilityMaturity.WRITE_VERIFIED
    )
    assert (
        capability_maturity("/heatingCircuits/hc2/maxFlowTemp")
        is CapabilityMaturity.WRITE_VERIFIED
    )
    assert (
        capability_maturity("/heatSources/vendorExtension")
        is CapabilityMaturity.OBSERVED
    )
    assert entity_enabled_by_default("/dhwCircuits/dhw2/actualTemp")
    assert entity_enabled_by_default("/heatSources/hs2/workingTime")
    assert entity_enabled_by_default("/heatSources/hs2/numberOfStarts")
    assert entity_enabled_by_default("/heatSources/hs2/supplyFlowCondenserTemp")
    assert entity_enabled_by_default("/heatSources/emon/coolingConsumption")
    assert entity_enabled_by_default("/heatSources/emStatus")
    assert entity_enabled_by_default("/heatSources/compressor/status")
    assert entity_enabled_by_default("/solarCircuits/sc1/collectorTemperature")
    assert entity_enabled_by_default("/pool/currentTemp")
    assert entity_enabled_by_default("/devices/device2/battery")
    assert entity_enabled_by_default("/heatSources/Source/eHeater/status")
    assert not entity_enabled_by_default("/gateway/dataProcessing/status")
    assert not entity_enabled_by_default("/gateway/versionFirmware")
    assert not entity_enabled_by_default("/gateway/serialId")
    assert not entity_enabled_by_default("/system/info")
    assert not entity_enabled_by_default("/system/silentMode/enabled")
    assert not entity_enabled_by_default("/gateway/update/status")
    assert not entity_enabled_by_default("/heatingCircuits/hc2/manualRoomSetpoint")
    assert not entity_enabled_by_default("/heatingCircuits/hc2/maxFlowTemp")
    assert not entity_enabled_by_default("/heatSources/additionalHeater/operationMode")
    assert not entity_enabled_by_default("/dhwCircuits/dhw2/operationMode")
    assert not supports_entity(
        Resource(
            path="/heatSources/vendorExtension",
            value=1,
            has_value=True,
        )
    )
    assert not supports_entity(
        Resource(
            path="/zones/zone1/averageCurrentTemperature",
            value="warm",
            has_value=True,
            metadata=ResourceMetadata(resource_type="stringValue", unit="C"),
        )
    )


def test_configured_device_name_decodes_observed_pointt_format() -> None:
    assert configured_device_name("AFcAYQByAG0AdwBhAHMAcwBlAHI=") == "Warmwasser"
    assert configured_device_name("Obergeschoss") == "Obergeschoss"
    assert configured_device_name("  ") is None
    assert configured_device_name("bad\x00name") is None


@pytest.mark.parametrize(
    ("resource_type", "supported"),
    [
        ("floatValue", True),
        ("emonValue", False),
        ("stringValue", False),
    ],
)
def test_global_number_of_starts_requires_scalar_schema(
    resource_type: str, supported: bool
) -> None:
    resource = Resource(
        path="/heatSources/numberOfStarts",
        value=1234,
        has_value=True,
        metadata=ResourceMetadata(resource_type=resource_type, unit="other"),
    )
    assert supports_entity(resource) is supported
    assert entity_enabled_by_default(resource.path)
    assert poll_group(resource) is PollGroup.SLOW


@pytest.mark.parametrize(
    "path",
    [
        "/heatSources/hybrid/activeHeatSource",
        "/ventilation/zone1/exhaustFanLevel",
        "/ventilation/zone2/maxIndoorAirQuality",
        "/ventilation/zone1/maxRelativeHumidity",
        "/system/powerLimitation/active",
    ],
)
@pytest.mark.parametrize("writable", [False, True])
def test_live_values_are_read_every_minute(path, writable):
    """P03.5 (F-06): also when the gateway reports them as writable."""
    resource = Resource(
        path,
        value="on",
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue", writable=writable),
    )
    assert poll_group(resource) is PollGroup.FAST


@pytest.mark.parametrize(
    "path",
    [
        "/system/powerLimitation/reminderLapsed",
        "/ventilation/zone1/exhaustFanLevelX",
        "/heatSources/hybrid/activeHeatSources",
    ],
)
def test_neighbours_of_the_live_values_keep_their_group(path):
    resource = Resource(
        path,
        value="on",
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )
    assert poll_group(resource) is PollGroup.SLOW


def _solar_reading(path: str, value: object = 47.5, **metadata: object) -> Resource:
    fields: dict = {"resource_type": "floatValue", "unit": "C", **metadata}
    return Resource(path, value, True, metadata=ResourceMetadata(**fields))


def test_solar_tank_temperature_is_a_named_enabled_sensor():
    """The tank temperature of a solar circuit: read optionally, named,
    enabled and polled like the collector temperature."""
    path = "/solarCircuits/sc1/dhwTankTemperature"
    collector = "/solarCircuits/sc1/collectorTemperature"

    assert path in _optional_children("/solarCircuits/sc1")
    assert "/solarCircuits/sc2/dhwTankTemperature" in _optional_children(
        "/solarCircuits/sc2"
    )
    assert capability_maturity(path) is CapabilityMaturity.UNDERSTOOD
    assert entity_enabled_by_default(path)
    assert resource_name(path) == "Speichertemperatur Solar"
    assert resource_name(path, language="en") == "Solar tank temperature"
    assert supports_entity(_solar_reading(path))
    assert supports_entity(_solar_reading(path, 48))
    assert poll_group(_solar_reading(path)) is poll_group(_solar_reading(collector))
    # Without a unit or with another unit: no temperature entity.
    assert not supports_entity(_solar_reading(path, unit=None))
    assert not supports_entity(_solar_reading(path, unit="%"))
    assert not supports_entity(
        _solar_reading(path, "warm", resource_type="stringValue")
    )
    # The neighbours keep their names and their activation.
    assert resource_name(collector) == "Kollektortemperatur"
    assert entity_enabled_by_default(collector)
    bottom = "/solarCircuits/sc1/dhwTankBottomTemperature"
    assert resource_name(bottom, language="en") == "Tank bottom temperature"
    assert entity_enabled_by_default(bottom)
    # Only the solar circuit's leaf.
    assert resource_name("/dhwCircuits/dhw1/dhwTankTemperature", language="en") != (
        "Solar tank temperature"
    )


@pytest.mark.parametrize("status", [404, 403])
async def test_solar_tank_temperature_not_found_creates_nothing(status):
    """404 or 403: no resource, no repeat within the discovery."""
    sc1 = "/solarCircuits/sc1"
    path = f"{sc1}/dhwTankTemperature"
    collector = f"{sc1}/collectorTemperature"
    resources = {
        "/solarCircuits": Resource(
            "/solarCircuits", references=(ResourceReference(sc1),)
        ),
        sc1: Resource(sc1, references=(ResourceReference(collector),)),
        collector: _solar_reading(collector),
    }
    client = AsyncMock()
    client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
        BatchItemResult(gateway, item, 200, resource=resources[item])
        if item in resources
        else BatchItemResult(gateway, item, status)
        for item in paths
    )
    report = DiscoveryDiagnostics()

    found = await async_discover_resources(
        client, "gateway", roots=("/solarCircuits",), diagnostics=report
    )

    sent = [
        item
        for request in client.get_resources_bulk.await_args_list
        for item in request.args[1]
    ]
    assert sent.count(path) == 1
    assert path not in found
    assert not report.paths[path].discovered
    client.get_resource.assert_not_awaited()


# ------------------------------------------- Wi-Fi and HmIP module versions

WIFI_VERSION = "/gateway/wifi/versionFirmware"
WIFI_BUILD = "/gateway/wifi/versionFirmwareBuild"
HMIP_OS = "/gateway/hmip/versionOS"
HMIP_APPLICATION = "/gateway/hmip/versionApplication"
MODULE_VERSIONS = (WIFI_VERSION, WIFI_BUILD, HMIP_OS, HMIP_APPLICATION)


def _version(path: str, value: object = "1.2.3") -> Resource:
    return Resource(
        path, value, True, metadata=ResourceMetadata(resource_type="stringValue")
    )


@pytest.mark.parametrize(
    "path",
    [
        "/gateway/wifi",
        "/gateway/wifi/ssid",
        "/gateway/wifi/mac",
        "/gateway/wifi/ip",
        "/gateway/wifi/ip/ipv4",
        "/gateway/wifi/apList",
        "/gateway/wifi/pairingStatus",
        # Only the two exact paths are not private.
        "/gateway/wifi/versionFirmwareX",
        "/gateway/wifi/versionFirmware/ssid",
        "/gateway/wifi/versionfirmware",
        "/gateway/wifiversionFirmware",
    ],
)
def test_the_wifi_branch_stays_private_but_for_its_versions(path):
    assert is_private_resource(path)
    assert not supports_entity(_version(path))


def test_the_module_versions_are_disabled_diagnostic_text_sensors():
    english = {
        WIFI_VERSION: "Wi-Fi firmware version",
        WIFI_BUILD: "Wi-Fi firmware build",
        HMIP_OS: "HmIP OS version",
        HMIP_APPLICATION: "HmIP application version",
    }
    german = {
        WIFI_VERSION: "WLAN-Firmwareversion",
        WIFI_BUILD: "WLAN-Firmware-Build",
        HMIP_OS: "HmIP-Betriebssystemversion",
        HMIP_APPLICATION: "HmIP-Anwendungsversion",
    }
    for path in MODULE_VERSIONS:
        assert not is_private_resource(path), path
        assert capability_maturity(path) is CapabilityMaturity.UNDERSTOOD
        assert supports_entity(_version(path))
        assert supports_entity(_version(path, "x" * 200))
        assert not entity_enabled_by_default(path)
        assert resource_name(path, language="en") == english[path]
        assert resource_name(path) == german[path]
        # A number or no text: no entity.
        assert not supports_entity(
            Resource(
                path, 3, True, metadata=ResourceMetadata(resource_type="floatValue")
            )
        )
    for path in (WIFI_VERSION, WIFI_BUILD, HMIP_OS):
        assert poll_group(_version(path)) is PollGroup.STATIC


async def _discover_gateway(device_type: str) -> tuple[dict, list[str]]:
    resources = {
        "/gateway": Resource(
            "/gateway", references=(ResourceReference("/gateway/versionFirmware"),)
        ),
        "/gateway/versionFirmware": _version("/gateway/versionFirmware"),
        WIFI_VERSION: _version(WIFI_VERSION, "4.5"),
        HMIP_APPLICATION: _version(HMIP_APPLICATION, "2.1"),
    }
    client = AsyncMock()
    client.get_resources_bulk.side_effect = lambda gateway, paths: tuple(
        BatchItemResult(gateway, item, 200, resource=resources[item])
        if item in resources
        else BatchItemResult(gateway, item, 404)
        for item in paths
    )
    found = await async_discover_resources(
        client,
        "gateway",
        roots=("/gateway",),
        gateway=Gateway("gateway", device_type=device_type),
    )
    sent = [
        item
        for request in client.get_resources_bulk.await_args_list
        for item in request.args[1]
    ]
    return found, sent


async def test_a_room_controller_reads_its_module_versions_once():
    found, sent = await _discover_gateway("rrc2")
    for path in MODULE_VERSIONS:
        assert sent.count(path) == 1, path
    assert {WIFI_VERSION, HMIP_APPLICATION} <= set(found)
    assert WIFI_BUILD not in found and HMIP_OS not in found


async def test_other_gateways_read_no_module_versions():
    _found, sent = await _discover_gateway("MX400")
    assert not set(MODULE_VERSIONS) & set(sent)


def test_the_module_version_sensors_are_disabled_diagnostics():
    from homeassistant.const import EntityCategory

    from custom_components.bosch_buderus_heating.sensor import (
        build_sensor_descriptions,
    )

    resources = {path: _version(path) for path in MODULE_VERSIONS}
    resources["/gateway/wifi/ssid"] = _version("/gateway/wifi/ssid", "network")
    resources["/gateway/wifi/mac"] = _version("/gateway/wifi/mac", "00:00")
    descriptions = {
        item.resource_path: item for item in build_sensor_descriptions(resources)
    }
    # R-39: the MAC address is a disabled diagnostic too, the SSID never.
    assert set(descriptions) == {*MODULE_VERSIONS, "/gateway/wifi/mac"}
    for description in descriptions.values():
        assert description.entity_registry_enabled_default is False
        assert description.entity_category is EntityCategory.DIAGNOSTIC
        assert description.native_unit_of_measurement is None
