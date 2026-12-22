"""Tests for the privacy-safe capability inventory exporter."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.diagnostics import (
    DIAGNOSTICS_SCHEMA_VERSION,
    async_get_config_entry_diagnostics,
)
from custom_components.bosch_buderus_heating.inventory import (
    InventoryError,
    build_anonymized_inventory,
    main,
)
from custom_components.bosch_buderus_heating.pointt import Gateway, PointTClient
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.runtime import BoschBuderusRuntimeData
from tests.ha_test_helpers import MockConfigEntry


def _diagnostics() -> dict[str, object]:
    return {
        "diagnostics_schema": 2,
        "privacy": {
            "contains_raw_resource_values": False,
            "contains_credentials": False,
            "contains_stable_identifiers": False,
            "contains_user_defined_names": False,
        },
        "config": {"secret": "must-not-survive"},
        "gateways": [
            {
                "label": "ignored-label",
                "device_class": "k40",
                "runtime": {"private": "ignored"},
                "inventory": {
                    "resource_count": 1,
                    "writable_count": 1,
                    "entity_supported_count": 1,
                    "resource_types": {"floatValue": 1},
                    "polling_groups": {"control": 1},
                    "maturity_levels": {"understood": 1},
                    "current_error_categories": {},
                },
                "capabilities": [
                    {
                        "path_template": ("/dhwCircuits/{dhw}/temperatureLevels/eco"),
                        "name": "must-not-survive",
                        "resource_type": "floatValue",
                        "unit": "C",
                        "poll_group": "control",
                        "entity_supported": True,
                        "maturity": "understood",
                        "entity_enabled_by_default": False,
                        "writable": True,
                        "has_value": True,
                        "value_shape": "number",
                        "values_count": 0,
                        "references_count": 0,
                        "allowed_values_count": 0,
                        "has_minimum": True,
                        "has_maximum": True,
                        "calls": {"ignored": "raw-runtime-data"},
                    }
                ],
            }
        ],
    }


@pytest.mark.parametrize(
    "schema",
    [*range(14, 30), *range(44, DIAGNOSTICS_SCHEMA_VERSION + 1)],
)
def test_reviewed_schemas_drop_technical_and_counter_details(schema: int) -> None:
    diagnostics = _diagnostics()
    diagnostics["diagnostics_schema"] = schema
    diagnostics["privacy"].update(
        contains_raw_resource_values=True,
        raw_resource_values_scope="allowlisted_technical_metadata",
    )
    gateway = diagnostics["gateways"][0]
    gateway["technical_metadata"] = [{"value": "synthetic-private-product"}]
    gateway["capabilities"][0]["start_counter"] = {"unexpected": "private-counter"}
    serialized = json.dumps(build_anonymized_inventory(diagnostics))
    assert "synthetic-private-product" not in serialized
    assert "private-counter" not in serialized


async def test_current_diagnostics_give_an_inventory(hass: HomeAssistant) -> None:
    """The diagnostics of this version, with reviewed technical values, pass."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    client = PointTClient(AsyncMock(), "synthetic-access")
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, client, Gateway("synthetic-gateway"), entry
    )
    firmware = parse_resource(
        {"id": "/gateway/versionFirmware", "type": "stringValue", "value": "9.8.7"}
    )
    coordinator.resources = {firmware.path: firmware}
    entry.runtime_data = BoschBuderusRuntimeData(
        client, AsyncMock(), (coordinator.gateway,), (coordinator,)
    )
    diagnostics = await async_get_config_entry_diagnostics(hass, entry)
    assert diagnostics["diagnostics_schema"] == DIAGNOSTICS_SCHEMA_VERSION
    assert diagnostics["privacy"]["contains_raw_resource_values"] is True
    inventory = build_anonymized_inventory(diagnostics)
    assert inventory["source_diagnostics_schema"] == DIAGNOSTICS_SCHEMA_VERSION
    assert inventory["gateway_count"] == 1
    assert inventory["privacy"]["contains_raw_resource_values"] is False
    assert "9.8.7" not in json.dumps(inventory)
    # Wrapped as Home Assistant downloads it.
    wrapped = build_anonymized_inventory({"data": diagnostics})
    assert wrapped["gateway_count"] == 1


def test_future_schema_cannot_bypass_raw_value_restrictions() -> None:
    diagnostics = _diagnostics()
    diagnostics["diagnostics_schema"] = DIAGNOSTICS_SCHEMA_VERSION + 1
    diagnostics["privacy"].update(
        contains_raw_resource_values=True,
        raw_resource_values_scope="allowlisted_technical_metadata",
    )
    with pytest.raises(InventoryError, match="unrestricted"):
        build_anonymized_inventory(diagnostics)


def test_inventory_contains_structure_but_no_runtime_or_names() -> None:
    inventory = build_anonymized_inventory(
        _diagnostics(), captured_at=datetime(2026, 8, 16, 12, tzinfo=UTC)
    )
    rendered = repr(inventory)

    assert inventory["captured_at"] == "2026-08-16T12:00:00+00:00"
    assert inventory["gateway_count"] == 1
    assert "must-not-survive" not in rendered
    assert "raw-runtime-data" not in rendered
    capability = inventory["gateways"][0]["capabilities"][0]  # type: ignore[index]
    assert capability["path_template"] == ("/dhwCircuits/{dhw}/temperatureLevels/eco")
    assert capability["writable"] is True

    wrapped = build_anonymized_inventory(
        {"home_assistant": {"version": "ignored"}, "data": _diagnostics()},
        captured_at=datetime(2026, 8, 16, 12, tzinfo=UTC),
    )
    assert wrapped == inventory


def test_inventory_rejects_unsafe_privacy_and_concrete_dynamic_ids() -> None:
    unsafe = _diagnostics()
    unsafe["privacy"]["contains_credentials"] = True  # type: ignore[index]
    with pytest.raises(InventoryError, match="not declared safe"):
        build_anonymized_inventory(unsafe)

    concrete = _diagnostics()
    concrete["gateways"][0]["capabilities"][0]["path_template"] = (  # type: ignore[index]
        "/dhwCircuits/dhw7/temperatureLevels/eco"
    )
    with pytest.raises(InventoryError, match="installation identifier"):
        build_anonymized_inventory(concrete)


def test_inventory_accepts_central_heat_source_paths() -> None:
    diagnostics = _diagnostics()
    capability = diagnostics["gateways"][0]["capabilities"][0]  # type: ignore[index]
    capability["path_template"] = "/heatSources/emon/totalConsumption"

    inventory = build_anonymized_inventory(diagnostics)

    exported = inventory["gateways"][0]["capabilities"][0]  # type: ignore[index]
    assert exported["path_template"] == "/heatSources/emon/totalConsumption"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda data: data.pop("privacy"), "privacy declaration"),
        (lambda data: data.pop("diagnostics_schema"), "schema version"),
        (lambda data: data.pop("gateways"), "gateway list"),
        (lambda data: data["gateways"].append("invalid"), "Gateway inventory"),
        (
            lambda data: data["gateways"][0].pop("capabilities"),
            "capabilities or summary",
        ),
        (
            lambda data: data["gateways"][0]["capabilities"].append("invalid"),
            "Capability entry",
        ),
    ],
)
def test_inventory_rejects_incomplete_structures(change, message: str) -> None:
    diagnostics = _diagnostics()
    change(diagnostics)

    with pytest.raises(InventoryError, match=message):
        build_anonymized_inventory(diagnostics)


def test_inventory_requires_timezone_and_safe_names() -> None:
    with pytest.raises(InventoryError, match="timezone"):
        build_anonymized_inventory(
            _diagnostics(), captured_at=datetime(2026, 8, 16, 12)
        )
    diagnostics = _diagnostics()
    diagnostics["gateways"][0]["device_class"] = "unsafe private value"  # type: ignore[index]
    with pytest.raises(InventoryError, match="device class"):
        build_anonymized_inventory(diagnostics)


def test_inventory_cli_writes_and_protects_existing_output(tmp_path: Path) -> None:
    source = tmp_path / "diagnostics.json"
    output = tmp_path / "inventory.json"
    source.write_text(json.dumps({"data": _diagnostics()}), encoding="utf-8")

    assert main([str(source), str(output)]) == 0
    assert json.loads(output.read_text(encoding="utf-8"))["inventory_schema"] == 1
    with pytest.raises(SystemExit):
        main([str(source), str(output)])
    assert main([str(source), str(output), "--force"]) == 0


def test_inventory_cli_rejects_invalid_json(tmp_path: Path) -> None:
    source = tmp_path / "invalid.json"
    source.write_text("not-json", encoding="utf-8")

    with pytest.raises(SystemExit):
        main([str(source), str(tmp_path / "output.json")])
