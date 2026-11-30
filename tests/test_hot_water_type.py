"""The kind of hot water of a circuit: cylinder, fresh water station or
combination boiler (synthetic component lists, no real installation)."""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating.component_rows import ComponentRow
from custom_components.bosch_buderus_heating.hot_water_type import (
    COMBINATION_BOILER,
    CYLINDER,
    FRESH_WATER_STATION,
    component_rows,
    hot_water_type,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource

STATION = (ComponentRow(type_id=160, tok=42), ComponentRow(type_id=8, tok=8))
NO_STATION = (ComponentRow(type_id=8, tok=8), ComponentRow(type_id=231, tok=48))


@pytest.mark.parametrize(
    ("circuit", "rows", "dhw_type", "expected"),
    [
        ("dhw1", STATION, None, FRESH_WATER_STATION),
        ("/dhwCircuits/dhw1", STATION, "CYL", FRESH_WATER_STATION),
        ("/dhwCircuits/dhw1", STATION, "COMBI", FRESH_WATER_STATION),
        # A second circuit follows its own type, also with a station.
        ("/dhwCircuits/dhw2", STATION, None, CYLINDER),
        ("/dhwCircuits/dhw2", STATION, "COMBI", COMBINATION_BOILER),
        ("/dhwCircuits/dhw1", NO_STATION, "COMBI", COMBINATION_BOILER),
        ("/dhwCircuits/dhw1", (), "combi", COMBINATION_BOILER),
        ("/dhwCircuits/dhw1", (), " Combi ", COMBINATION_BOILER),
        ("/dhwCircuits/dhw1", (), "CYL", CYLINDER),
        ("/dhwCircuits/dhw1", (), "SLS", CYLINDER),
        ("/dhwCircuits/dhw1", (), "STORAGE_COMBI", CYLINDER),
        ("/dhwCircuits/dhw1", (), "unknown", CYLINDER),
        ("/dhwCircuits/dhw1", (), None, CYLINDER),
        ("/dhwCircuits/dhw1", (), 1, CYLINDER),
        ("/dhwCircuits/dhw1", NO_STATION, None, CYLINDER),
    ],
)
def test_hot_water_type(circuit, rows, dhw_type, expected):
    assert hot_water_type(circuit, rows, dhw_type) == expected


def test_component_rows_of_a_read_component_list():
    resource = parse_resource(
        {
            "id": "/system/info",
            "type": "arrayData",
            "values": [{"Id": 160, "Tok": "42"}, {"Id": 8, "Tok": 8}, "text"],
        }
    )
    rows = component_rows(resource)
    assert [row.tok for row in rows] == [42, 8]
    assert hot_water_type("dhw1", rows, None) == FRESH_WATER_STATION
    assert component_rows(None) == ()
    empty = parse_resource({"id": "/system/info", "type": "arrayData", "values": []})
    assert component_rows(empty) == ()
