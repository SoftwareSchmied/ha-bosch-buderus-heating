"""P69 (#157): the readings an iCom gateway answers locally while the cloud
refuses them: the list, its schedule, the entities and the display.

The list (``icom_supplements``) is read by the local access only for paths
the cloud's last discovery refused (403, 404) or never reached. Each value
feeds the entity the cloud's reading of the same path would have: the same
unique ID, name, unit and default; a cloud that offers the reading later
continues that entity, so nothing is created twice.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from custom_components.bosch_buderus_heating import i18n
from custom_components.bosch_buderus_heating.coordinator import (
    Freshness,
    ResourceSnapshot,
    SnapshotSource,
)
from custom_components.bosch_buderus_heating.i18n import localize
from custom_components.bosch_buderus_heating.icom_inventory import (
    COMPLETE,
    TreeInventory,
)
from custom_components.bosch_buderus_heating.icom_supplements import (
    EXPIRY_PERIODS,
    LIVE,
    PRIMARY_PUMP,
    RARE,
    RETRY,
    SLOW,
    TEMPLATES,
    CloudView,
    SupplementReadings,
    expand,
    wanted,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.resource_catalog import (
    GAP_READINGS,
    ICOM_LOCAL_READINGS,
    CapabilityMaturity,
    capability_maturity,
    entity_enabled_by_default,
    icom_local_reading,
    resource_name,
    supports_entity,
    unknown_entity_kind,
)
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from tests.helpers.write_contract import ContractGateway, contract_coordinator

CIRCUITS = {"hc": ("hc1",), "dhw": ("dhw1",), "hs": ("hs1",)}
PUMP = "/heatingCircuits/hc1/pumpModulation"
SUPPLY = "/heatSources/applianceSupplyTemperature"
HEATING_TIME = "/heatSources/workingTime/centralHeating"
DHW_TIME = "/dhwCircuits/dhw1/workingTime"
STATUS = "/heatingCircuits/hc1/status"
NOMINAL = "/heatSources/nominalCHPower"
ENERGY = "/heatSources/energyMonitoring/consumption"
FAN = "/heatSources/fanSpeed_setpoint"
# The rows of the report G157 (1 to 22, two of them with two paths), and the
# primary pump of the cloud.
ENABLED = {
    PUMP,
    SUPPLY,
    "/heatSources/supplyTemperatureSetpoint",
    "/system/sensors/temperatures/switch",
    STATUS,
    "/dhwCircuits/dhw1/status",
    DHW_TIME,
    "/dhwCircuits/dhw1/waterFlow",
    HEATING_TIME,
    "/heatSources/workingTime/secondBurner",
    PRIMARY_PUMP,
}
DISABLED = {
    "/system/appliance/actualSupplyTemperature",
    "/heatSources/burnerModulationSetpoint",
    "/heatSources/powerSetpoint",
    FAN,
    NOMINAL,
    "/heatSources/nominalDHWPower",
    "/heatSources/ChimneySweeper",
    "/heatSources/hs1/actualModulation",
    "/heatSources/hs1/flameStatus",
    "/heatingCircuits/hc1/fastHeatupFactor",
    "/heatingCircuits/hc1/temperatureRoomSetpoint",
    "/system/minOutdoorTemp",
    "/system/systemType",
    ENERGY,
}
NOW = datetime(2026, 12, 2, 6, 0, tzinfo=UTC)


def _number(
    path: str, value: float, unit: str | None, *, writable: bool = False
) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue", unit=unit, writable=writable
        ),
    )


def _text(path: str, value: str = "ACTIVE") -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )


def _only(resource: Resource):
    (description,) = build_sensor_descriptions({resource.path: resource}, icom=True)
    return description


# ------------------------------------------------------------- the list


def test_the_list_holds_every_row_of_the_report() -> None:
    paths = expand(CIRCUITS)
    assert set(paths) == ENABLED | DISABLED
    for path in ENABLED:
        assert entity_enabled_by_default(path), path
    for path in DISABLED:
        assert not entity_enabled_by_default(path), path
        assert paths[path] == RARE
    for path in (*ENABLED, *DISABLED):
        assert capability_maturity(path) is CapabilityMaturity.UNDERSTOOD, path


def test_the_periods() -> None:
    """Measured values every minute, counters and texts every five minutes,
    the readings disabled by default every 15 minutes."""
    paths = expand(CIRCUITS)
    assert paths[PUMP] == paths[SUPPLY] == paths[PRIMARY_PUMP] == LIVE
    assert paths["/dhwCircuits/dhw1/waterFlow"] == LIVE
    assert paths[STATUS] == paths[HEATING_TIME] == paths[DHW_TIME] == SLOW
    assert (LIVE, SLOW, RARE) == (60.0, 300.0, 900.0)


def test_circuits_come_from_the_gateway() -> None:
    """One path per circuit the gateway lists; none for a kind it lacks."""
    two = expand({"hc": ("hc1", "hc2"), "dhw": (), "hs": ("hs1",)})
    assert "/heatingCircuits/hc2/pumpModulation" in two
    assert not any(path.startswith("/dhwCircuits/") for path in two)
    alone = {path for path in expand({}) if "*" not in path}
    assert alone == {
        path
        for path, _ in TEMPLATES
        if not path.startswith(("/heatingCircuits/", "/dhwCircuits/"))
        and "/hs*/" not in path
    }


def test_only_what_the_cloud_does_not_get_is_read_locally() -> None:
    paths = expand(CIRCUITS)
    cloud = CloudView(
        offered=frozenset(
            {
                PRIMARY_PUMP,
                "/heatSources/actualSupplyTemperature",
                # Read by a later cloud cycle without a discovery result.
                "/heatSources/workingTime/secondBurner",
            }
        ),
        results={
            PRIMARY_PUMP: "success",
            PUMP: "http_403",
            SUPPLY: "http_404",
            STATUS: "request_timeout",
        },
    )
    found = wanted(paths, cloud)
    assert PRIMARY_PUMP not in found  # the cloud reads it
    assert "/heatSources/workingTime/secondBurner" not in found
    assert PUMP in found and SUPPLY in found  # refused by the cloud
    assert HEATING_TIME in found  # never reached by the cloud
    assert STATUS not in found  # no answer: the cloud may get it next time


# ---------------------------------------------------------- the schedule


def test_a_reading_is_read_in_its_period_and_shown_three_periods() -> None:
    readings = SupplementReadings()
    readings.plan({PUMP: LIVE, NOMINAL: RARE}, 0.0)
    assert set(readings.due(0.0)) == {PUMP, NOMINAL}
    readings.answered(PUMP, _number(PUMP, 40, "%"), 1.0, NOW)
    assert readings.due(2.0) == [NOMINAL]
    assert readings.next_due() == 0.0
    readings.answered(NOMINAL, _number(NOMINAL, 12, "kW"), 2.0, NOW)
    assert readings.due(60.0) == []
    assert readings.due(61.0) == [PUMP]
    assert set(readings.current(100.0)) == {PUMP, NOMINAL}
    assert set(readings.current(1.0 + EXPIRY_PERIODS * LIVE)) == {NOMINAL}
    assert readings.expiries(1.0) == [EXPIRY_PERIODS * LIVE, 2.0 + 3 * RARE - 1.0]


def test_a_refusal_waits_for_the_next_survey() -> None:
    readings = SupplementReadings()
    readings.plan({PUMP: LIVE, SUPPLY: LIVE, STATUS: SLOW}, 0.0)
    readings.answered(PUMP, _number(PUMP, 40, "%"), 0.0, NOW)
    readings.refused(PUMP, "http_403")
    readings.refused(SUPPLY, "http_404")
    assert PUMP not in readings.current(1.0)  # its value goes at once
    assert readings.due(10_000.0) == [STATUS]
    assert readings.next_due() == 0.0
    # The survey answers the pump, refuses the supply temperature and
    # answers the status with 403: only the pump is asked again.
    readings.survey({PUMP: "ok", SUPPLY: "http_404", STATUS: "http_403"}, 20_000.0)
    assert readings.due(20_000.0) == [PUMP]
    # A survey that did not read a refused path lets it be asked once more.
    readings.survey({}, 30_000.0)
    assert readings.due(30_000.0) == [PUMP, SUPPLY, STATUS]


def test_a_failed_request_is_asked_again_within_a_minute() -> None:
    readings = SupplementReadings()
    readings.plan({NOMINAL: RARE}, 0.0)
    readings.answered(NOMINAL, _number(NOMINAL, 12, "kW"), 0.0, NOW)
    readings.failed(NOMINAL, "request_timeout", 900.0)
    assert readings.due(900.0 + RETRY - 1) == []
    assert readings.due(900.0 + RETRY) == [NOMINAL]
    # The last value stays until it expires.
    assert NOMINAL in readings.current(901.0)
    readings.undecodable(NOMINAL, 1000.0)
    assert NOMINAL not in readings.current(1001.0)


def test_a_path_that_leaves_the_list_is_forgotten() -> None:
    readings = SupplementReadings()
    readings.plan({PUMP: LIVE, SUPPLY: LIVE}, 0.0)
    readings.answered(PUMP, _number(PUMP, 40, "%"), 0.0, NOW)
    readings.plan({SUPPLY: LIVE}, 1.0)  # the cloud offers the pump now
    assert readings.paths == (SUPPLY,)
    assert readings.current(1.0) == {}


def test_the_diagnostics_hold_no_value() -> None:
    readings = SupplementReadings()
    readings.plan({PUMP: LIVE, SUPPLY: LIVE}, 0.0)
    readings.answered(PUMP, _number(PUMP, 47.25, "%"), 0.0, NOW)
    readings.refused(SUPPLY, "http_403")
    shown = {item["path"]: item for item in readings.diagnostics(10.0)}
    assert shown[PUMP]["state"] == "current" and shown[PUMP]["age_seconds"] == 10
    assert shown[SUPPLY]["state"] == "refused"
    assert shown[SUPPLY]["problem"] == "http_403"
    assert "47.25" not in repr(shown)


def test_the_survey_answers_the_list_and_counts_finished_runs() -> None:
    inventory = TreeInventory()
    inventory.begin(0.0, "2026-12-02T06:00:00+00:00", extra_candidates=(PUMP,))
    while (path := inventory.next_path(1.0)) is not None:
        if path == PUMP:
            inventory.answered(PUMP, {"id": PUMP, "type": "floatValue"})
        else:
            inventory.refused(path, "http_404")
    assert inventory.completed == 1
    results = inventory.results()
    assert results[PUMP] == "ok"
    # The new roots of public tree lists are asked as well; 404 is an answer.
    for root in ("/application", "/gservice-tariff", "/devices", "/systemStates"):
        assert results[root] == "http_404"
    assert inventory.diagnostics(2.0)["last_run"]["end_reason"] == COMPLETE


def test_a_path_read_before_its_directory_counts_as_listed() -> None:
    """The fix of the diagnostics: a candidate the directory names later is
    shown as listed (before, ``listed`` kept the state at its own read)."""
    inventory = TreeInventory()
    inventory.begin(0.0, "2026-12-02T06:00:00+00:00", extra_candidates=())
    while (path := inventory.next_path(0.0)) is not None:
        if path == "/heatSources":
            inventory.answered(
                path,
                {"references": [{"id": PRIMARY_PUMP}, {"id": "/heatSources/x"}]},
            )
        elif path == PRIMARY_PUMP:
            inventory.answered(path, {"type": "floatValue", "unitOfMeasure": "%"})
        else:
            inventory.refused(path, "http_404")
    shown = {item["path"]: item for item in inventory.diagnostics(1.0)["paths"]}
    assert shown[PRIMARY_PUMP]["candidate"] and shown[PRIMARY_PUMP]["listed"]
    assert not shown["/heatSources/sensors/compressorTemp"]["listed"]


# ------------------------------------------------------------- the names


@pytest.mark.parametrize("reading", [*ICOM_LOCAL_READINGS, GAP_READINGS[-1]])
def test_a_reading_has_its_name_in_every_language(reading) -> None:
    german, english = reading.names
    path = next(path for path in expand(CIRCUITS) if _matches(reading, path))
    assert resource_name(path, language="de") == german
    assert resource_name(path, language="en") == english
    for language in i18n.CATALOGS:
        assert english in i18n.CATALOGS[language], (language, english)
        assert resource_name(path, language=language) == localize(
            language, german, english
        )


def _matches(reading, path: str) -> bool:
    import re

    return re.fullmatch(reading.pattern, path) is not None


def test_a_heat_source_reading_takes_only_a_heat_source() -> None:
    assert icom_local_reading("/heatSources/hs1/actualModulation") is not None
    assert icom_local_reading("/heatSources/hybrid/actualModulation") is None
    assert icom_local_reading("/heatingCircuits/hc1/x/status") is None


# ---------------------------------------------------------- the entities


@pytest.mark.parametrize(
    ("resource", "unit", "device_class", "state_class"),
    [
        (_number(PUMP, 40, "%"), "%", None, "measurement"),
        (_number(SUPPLY, 41.5, "C"), "°C", "temperature", "measurement"),
        (_number(SUPPLY, 41.5, None), "°C", "temperature", "measurement"),
        (
            _number("/dhwCircuits/dhw1/waterFlow", 6.5, "l/min"),
            "L/min",
            "volume_flow_rate",
            "measurement",
        ),
        (_number(HEATING_TIME, 600_000, "min"), "h", "duration", "total_increasing"),
        (_number(DHW_TIME, 1_200, "min"), "h", "duration", "total_increasing"),
        (_number(NOMINAL, 12, "kW"), "kW", "power", "measurement"),
        (_number(FAN, 1500, "rpm"), "rpm", None, "measurement"),
        (_number(ENERGY, 1234.5, "kWh", writable=True), "kWh", "energy", None),
    ],
    ids=lambda item: item.path if isinstance(item, Resource) else str(item),
)
def test_a_number_becomes_a_named_reading(
    resource, unit, device_class, state_class
) -> None:
    description = _only(resource)
    assert not description.value_kind.startswith("unknown_")
    assert description.name == icom_local_reading(resource.path).names[0]
    assert description.native_unit_of_measurement == unit
    assert description.device_class == device_class
    assert description.state_class == state_class
    assert description.entity_registry_enabled_default is (resource.path in ENABLED)


def test_an_operating_time_in_minutes_is_shown_in_hours() -> None:
    description = _only(_number(HEATING_TIME, 600, "min"))
    assert description.value_scale == pytest.approx(1 / 60)


def test_a_status_is_shown_as_reported() -> None:
    description = _only(_text(STATUS, "ACTIVE"))
    assert description.value_kind == "value"
    assert description.device_class is None and description.options is None
    assert description.entity_registry_enabled_default


@pytest.mark.parametrize(
    "resource",
    [
        _number(PUMP, 1500.0, "W"),
        _number(SUPPLY, 41.5, "%"),
        _number(HEATING_TIME, 600, "kWh"),
        _number(NOMINAL, 12, "%"),
        _number(FAN, 1500, "%"),
        _text(SUPPLY, "41"),
        _number(STATUS, 1.0, None),
    ],
    ids=lambda item: f"{item.path}-{item.metadata.unit}",
)
def test_a_reading_in_another_shape_gives_no_entity(resource: Resource) -> None:
    assert not supports_entity(resource)
    assert unknown_entity_kind(resource) is None
    assert build_sensor_descriptions({resource.path: resource}, icom=True) == ()


# ------------------------------------------------- one entity, two ways


class _Selection:
    """The local view of the coordinator, with answers of the refused list."""

    def __init__(self, supplements: dict[str, ResourceSnapshot]) -> None:
        self.supplements = supplements

    def supplement_snapshots(self) -> dict[str, ResourceSnapshot]:
        return self.supplements

    def _cached(self, key, compute):
        return compute()

    def select(self, path, snapshot, *, without_cloud):
        return snapshot


def _local(resource: Resource) -> ResourceSnapshot:
    return ResourceSnapshot(
        resource,
        True,
        NOW,
        NOW,
        source=SnapshotSource.LOCAL,
        freshness=Freshness.FRESH,
    )


async def test_a_local_answer_feeds_the_cloud_entity_of_its_path(hass) -> None:
    gateway = ContractGateway()
    coordinator = contract_coordinator(hass, gateway, device_type="icom")
    local = _local(_number(PUMP, 40, "%"))
    coordinator.local_selection = _Selection({PUMP: local})
    assert PUMP not in coordinator.data
    assert coordinator.display_snapshot(PUMP) is local
    assert coordinator.icom_supplement_resources() == {PUMP: local.resource}
    # The cloud offers the reading later: its value, the same entity.
    cloud = _number(PUMP, 41, "%")
    coordinator.data[PUMP] = ResourceSnapshot(cloud, True, NOW)
    assert coordinator.display_snapshot(PUMP).resource.value == 41
    assert coordinator.icom_supplement_resources() == {}
    assert _only(local.resource).unique_key == _only(cloud).unique_key
    # Without a local view nothing is added.
    coordinator.local_selection = None
    assert coordinator.icom_supplement(SUPPLY) is None
    assert coordinator.icom_supplement_resources() == {}
