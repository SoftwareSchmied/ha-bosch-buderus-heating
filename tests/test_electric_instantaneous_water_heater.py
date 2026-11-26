"""An electric instantaneous water heater: every value it reports becomes an
entity.

The fixture ``electric-dhw/instantaneous.json`` is synthetic: the resource
shapes such a heater (model code ``ewi-dna-hpp``) is expected to report,
with constructed values and without any identifier. The setup and one
refresh cycle follow the procedure of ``tests/test_x40_golden.py`` on a
gateway without a device type; nothing is written.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.pointt import Gateway
from tests import test_x40_golden as golden
from tests.helpers.rrc_cloud import FIXTURES, RrcCloud, load_tree, with_containers

FIXTURE = "electric-dhw/instantaneous.json"
GW = golden.GATEWAY_ID
MONITOR = "/dhwCircuits/dhw1/monitorValues"


def _payloads() -> dict[str, dict[str, Any]]:
    data = json.loads((FIXTURES / FIXTURE).read_text(encoding="utf-8"))
    return {item["id"]: item for item in data["resources"]}


def _expected() -> dict[str, Any]:
    """The unique ID of each reported value and its value: one per field of a
    text map, one per other value; the monitor collection only lists the
    values it carries."""
    expected: dict[str, Any] = {}
    for path, item in _payloads().items():
        if path == MONITOR:
            continue
        semantic = f"{GW}:{path.strip('/').replace('/', ':')}"
        if item["type"] == "stringMap":
            for key, value in item["values"].items():
                expected[f"{semantic}:{key}"] = value
        else:
            expected[semantic] = item["value"]
    return expected


async def _snapshot(hass: HomeAssistant, freezer: Any) -> dict[str, Any]:
    freezer.move_to(golden.FROZEN)
    tree = with_containers(load_tree(FIXTURE))
    plant = golden.Plant(
        "electric_instantaneous",
        "pointt",
        "electric instantaneous water heater, synthetic shapes",
        FIXTURE,
        lambda: RrcCloud(dict(tree), forbidden=set(), missing_as_500=False),
        Gateway(GW),
    )
    return await golden.build_snapshot(hass, plant)


def test_the_fixture_carries_no_identifier() -> None:
    text = (FIXTURES / FIXTURE).read_text(encoding="utf-8")
    data = json.loads(text)
    assert data["provenance"]["kind"] == "synthetic"
    assert data["provenance"]["physical_device_verified"] is False
    for word in ("serial", "gatewayId", "uuid", "mac", "ssid", "@"):
        assert word not in text
    # The monitor collection carries the three readings that are also read
    # one by one.
    monitor = _payloads()[MONITOR]
    assert monitor["type"] == "bulk"
    assert {item["id"] for item in monitor["references"]} <= set(_payloads())


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_every_value_becomes_an_entity(hass: HomeAssistant, freezer: Any) -> None:
    snapshot = await _snapshot(hass, freezer)
    rows = {row["unique_id"]: row for row in snapshot["entities"]}
    expected = _expected()
    assert len(expected) == 16
    missing = sorted(set(expected) - set(rows))
    assert missing == []
    # The collection itself gives no entity.
    assert not [key for key in rows if "monitorValues" in key]
    # The values of the enabled entities show as reported.
    for unique_id, value in expected.items():
        row = rows[unique_id]
        state = snapshot["states"].get(f"{row['platform']} {unique_id}")
        if row["disabled_by"] is not None:
            continue
        assert state is not None, unique_id
        if isinstance(value, int | float):
            assert float(state["state"]) == pytest.approx(value), unique_id
        else:
            assert state["state"] == value, unique_id
    # Temperatures, flow, power, counters and consumption are enabled; the
    # setpoint table, the safety temperature and the model start disabled.
    disabled = sorted(
        unique_id for unique_id in expected if rows[unique_id]["disabled_by"]
    )
    assert disabled == sorted(
        [
            f"{GW}:dhwCircuits:dhw1:operationSetpoints:bath",
            f"{GW}:dhwCircuits:dhw1:operationSetpoints:dishWash",
            f"{GW}:dhwCircuits:dhw1:operationSetpoints:handWash",
            f"{GW}:dhwCircuits:dhw1:operationSetpoints:shower",
            f"{GW}:dhwCircuits:dhw1:safetyTemperature",
            f"{GW}:system:appliance:model",
        ]
    )
    # Reading only: nothing is written to the gateway.
    cloud = snapshot["requests"]["cloud"]
    assert cloud["setup"]["writes"] == cloud["cycle"]["writes"] == 0
