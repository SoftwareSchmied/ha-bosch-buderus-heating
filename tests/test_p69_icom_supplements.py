"""P69 (#157): the readings an iCom gateway answers locally while the cloud
refuses them: the list, its schedule, the entities and the display.

The list (``icom_supplements``) is read by the local access only for paths
the cloud's last discovery refused (403, 404) or never reached. Each value
feeds the entity the cloud's reading of the same path would have: the same
unique ID, name, unit and default; a cloud that offers the reading later
continues that entity, so nothing is created twice.
"""

from __future__ import annotations

import re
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
    DISPLAY_CODES,
    EXPIRY_PERIODS,
    LIVE,
    PRIMARY_PUMP,
    RARE,
    RETRY,
    SEEN_NOT_FOUND_RETRY,
    SLOW,
    TEMPLATES,
    CloudView,
    SupplementReadings,
    display,
    expand,
    wanted,
)
from custom_components.bosch_buderus_heating.local_polling import (
    inventory as polling_inventory,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.resource_catalog import (
    GAP_READINGS,
    ICOM_LOCAL_READINGS,
    ICOM_NAMED_READINGS,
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
GATEWAY_READINGS = (
    "/gateway/instAccess",
    "/gateway/instWriteAccess",
    "/gateway/logging/userAcceptance",
)
# The holiday state each circuit reports: a binary sensor of its own.
HOLIDAY = {
    "/heatingCircuits/hc1/holidayMode/activated",
    "/dhwCircuits/dhw1/holidayMode/activated",
}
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
    # The installer access and logging readings of the gateway, every 15
    # minutes.
    *GATEWAY_READINGS,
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
    # P98: the readings named in 0.9.4 belong to the list (their own tests).
    named = set(expand(CIRCUITS)) - ENABLED - DISABLED - HOLIDAY
    assert all(
        any(re.fullmatch(reading.pattern, path) for reading in ICOM_NAMED_READINGS)
        for path in named
    )
    assert len(named) == len(ICOM_NAMED_READINGS)
    assert set(paths) == ENABLED | DISABLED | named | HOLIDAY
    for path in HOLIDAY:
        assert paths[path] == RARE
        assert capability_maturity(path) is CapabilityMaturity.UNDERSTOOD, path
        assert not supports_entity(_text(path, "hm1")), path
    for path in ENABLED:
        assert entity_enabled_by_default(path), path
    for path in DISABLED:
        assert not entity_enabled_by_default(path), path
        assert paths[path] == RARE
    for path in (*ENABLED, *DISABLED):
        assert capability_maturity(path) is CapabilityMaturity.UNDERSTOOD, path


def test_the_periods() -> None:
    """Measured values every two minutes (GA96 Q5: never faster than the
    local access reads anything), counters and texts every five minutes, the
    readings disabled by default every 15 minutes."""
    paths = expand(CIRCUITS)
    assert paths[PUMP] == paths[SUPPLY] == paths[PRIMARY_PUMP] == LIVE
    assert paths["/dhwCircuits/dhw1/waterFlow"] == LIVE
    assert paths[STATUS] == paths[HEATING_TIME] == paths[DHW_TIME] == SLOW
    # Enabled, yet every 15 minutes: the gateway's access readings.
    assert {paths[path] for path in GATEWAY_READINGS} == {RARE}
    assert (LIVE, SLOW, RARE) == (120.0, 300.0, 900.0)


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
    assert readings.due(LIVE) == []
    assert readings.due(1.0 + LIVE) == [PUMP]
    assert set(readings.current(100.0)) == {PUMP, NOMINAL}
    assert set(readings.current(1.0 + EXPIRY_PERIODS * LIVE)) == {NOMINAL}
    assert readings.expiries(1.0) == [EXPIRY_PERIODS * LIVE, 2.0 + 3 * RARE - 1.0]


def test_a_refusal_waits_for_the_next_survey() -> None:
    readings = SupplementReadings()
    readings.plan({PUMP: LIVE, SUPPLY: LIVE, STATUS: SLOW}, 0.0)
    # Neither was answered before (X153: one that was is missing only for now).
    readings.refused(PUMP, "http_403", 0.0)
    readings.refused(SUPPLY, "http_404", 0.0)
    assert PUMP not in readings.current(1.0)
    assert readings.due(10_000.0) == [STATUS]
    assert readings.next_due() == 0.0
    # The survey answers the pump, refuses the supply temperature and
    # answers the status with 403: only the pump is asked again.
    readings.survey({PUMP: "ok", SUPPLY: "http_404", STATUS: "http_403"}, 20_000.0)
    assert readings.due(20_000.0) == [PUMP]
    # A survey that did not read a refused path lets it be asked once more.
    readings.survey({}, 30_000.0)
    assert readings.due(30_000.0) == [PUMP, SUPPLY, STATUS]


def test_a_reading_answered_before_is_refused_only_for_now() -> None:
    """X153 (#166): a reading the gateway answered and now refuses (403,
    404) is asked again after 5 and 15 minutes, then hourly, not only after
    the next survey; its last value stays until it expires, and a survey's
    refusal does not stop its reads. A reading never answered still waits."""
    readings = SupplementReadings()
    readings.plan({PUMP: LIVE, SUPPLY: LIVE}, 0.0)
    readings.answered(PUMP, _number(PUMP, 40, "%"), 0.0, NOW)
    readings.refused(PUMP, "http_404", 10.0)
    readings.refused(SUPPLY, "http_404", 10.0)
    assert PUMP in readings.current(11.0)  # until it expires
    assert PUMP not in readings.current(EXPIRY_PERIODS * LIVE)
    shown = {item["path"]: item for item in readings.diagnostics(10.0)}
    assert shown[PUMP]["transient_not_found"] == {"stage": 1, "next_in_seconds": 300}
    assert shown[PUMP]["state"] == "current" and shown[PUMP]["problem"] == "http_404"
    assert shown[SUPPLY]["transient_not_found"] is None
    assert shown[SUPPLY]["state"] == "refused"
    now, waits = 10.0, []
    for _ in range(4):
        due = readings.next_due()
        assert due is not None
        waits.append(due - now)
        now = due
        assert readings.due(now) == [PUMP]
        readings.refused(PUMP, "http_403", now)
    assert waits == [300.0, 900.0, 3600.0, 3600.0]
    # A survey that refuses it does not stop its reads.
    readings.survey({PUMP: "http_404", SUPPLY: "http_404"}, now)
    assert readings.due(now + 3600.0) == [PUMP]
    # It answers again: its period and no stage.
    readings.answered(PUMP, _number(PUMP, 41, "%"), now + 3600.0, NOW)
    assert readings.next_due() == now + 3600.0 + LIVE
    shown = {item["path"]: item for item in readings.diagnostics(now + 3600.0)}
    assert shown[PUMP]["transient_not_found"] is None
    assert SEEN_NOT_FOUND_RETRY == polling_inventory.SEEN_NOT_FOUND_RETRY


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
    readings.refused(SUPPLY, "http_403", 5.0)
    shown = {item["path"]: item for item in readings.diagnostics(10.0)}
    assert shown[PUMP]["state"] == "current" and shown[PUMP]["age_seconds"] == 10
    assert shown[SUPPLY]["state"] == "refused"
    assert shown[SUPPLY]["problem"] == "http_403"
    assert "47.25" not in repr(shown)


# ------------------------------------- P72: why an entity shows no value


FAST = "/heatingCircuits/hc1/fastHeatupFactor"
MIN_OUTDOOR = "/system/minOutdoorTemp"


def _answer(path: str, value, unit: str | None, *, kind="floatValue", **extra):
    """An answer as the gateway sends it, through the parser of the access."""
    document = {"id": path, "type": kind, "value": value, "writeable": 0}
    if unit is not None:
        document["unitOfMeasure"] = unit
    document.update(extra)
    return parse_resource(document, path=path)


@pytest.mark.parametrize(
    ("resource", "code"),
    [
        (_answer(FAST, 50, "%"), "shown"),
        (_answer(FAST, 0, "%"), "shown"),
        (_answer(FAST, -1, "%"), "negative"),
        (_answer(FAST, -0.5, "%"), "negative"),
        (_answer(FAST, None, "%"), "null"),
        (_answer(FAST, -1, "%", state=[{"off": -1}]), "off_marker"),
        (_answer(FAST, 255, "%", state=[{"invalid": 255}]), "error_marker"),
        (_answer(FAST, 0, "%", state=[{"na": 0}]), "shown"),
        (_answer(FAST, 32767.0, "%"), "placeholder"),
        (_answer(FAST, "high", "%"), "type_mismatch"),
        (_answer(FAST, 50, "kW"), "unit_mismatch"),
        (_answer(FAST, "50", None, kind="stringValue"), "type_mismatch"),
        (_answer(SUPPLY, 41.5, "C"), "shown"),
        (_answer(SUPPLY, 41.5, None), "shown"),  # an iCom temperature in °C
        (_answer(SUPPLY, -1, "C"), "shown"),
        (_answer(SUPPLY, 255, "C"), "out_of_range"),
        (_answer(SUPPLY, -3276.8, "C"), "placeholder"),
        (_answer(MIN_OUTDOOR, -12, None), "unit_mismatch"),
        (_answer(HEATING_TIME, 0, "mins"), "shown"),
        (_answer(DHW_TIME, 1500, "min"), "shown"),
        (_answer(HEATING_TIME, -1, "mins"), "negative"),
        (_answer(HEATING_TIME, None, "mins"), "null"),
        (_answer(HEATING_TIME, 0, "mins", state=[{"off": 0}]), "off_marker"),
        (
            _answer(HEATING_TIME, 65535, "mins", state=[{"invalid": 65535}]),
            "error_marker",
        ),
        (_answer(HEATING_TIME, 10, "mins", state={"invalid": 1}), "invalid_markers"),
        (_answer(HEATING_TIME, 2.0**60, "mins"), "out_of_range"),
        (_answer(HEATING_TIME, 10, "kWh"), "unit_mismatch"),
        (_answer(HEATING_TIME, 10, None), "unit_mismatch"),
        (_answer(HEATING_TIME, "ten", "mins", kind="stringValue"), "type_mismatch"),
        (_answer(STATUS, "ACTIVE", None, kind="stringValue"), "shown"),
        (_answer(STATUS, None, None, kind="stringValue"), "null"),
        (_answer(STATUS, 1, None), "type_mismatch"),
        (_answer(PRIMARY_PUMP, 12, "%"), "shown"),
        (_answer(PRIMARY_PUMP, -2, "%"), "negative"),
        (_answer(NOMINAL, -1, "kW"), "shown"),  # no range for a power
    ],
    ids=lambda item: (
        f"{item.path.rsplit('/', 1)[-1]}:{item.value!r}:{item.metadata.unit}"
        if isinstance(item, Resource)
        else str(item)
    ),
)
def test_the_display_code_tells_why_no_value_is_shown(resource, code) -> None:
    assert display(resource) == code
    assert code in DISPLAY_CODES


def test_the_diagnostics_tell_the_display_code_never_the_value() -> None:
    readings = SupplementReadings()
    readings.plan(
        {FAST: RARE, PUMP: LIVE, SUPPLY: LIVE, STATUS: SLOW, NOMINAL: RARE}, 0.0
    )
    readings.answered(FAST, _answer(FAST, -7.25, "%"), 0.0, NOW)
    readings.answered(PUMP, _answer(PUMP, 47.25, "%"), 0.0, NOW)
    readings.answered(
        STATUS, _answer(STATUS, "QX7", None, kind="stringValue"), 0.0, NOW
    )
    readings.answered(NOMINAL, _answer(NOMINAL, 12.75, "kW"), 0.0, NOW)
    readings.failed(NOMINAL, "request_timeout", 10.0)
    readings.refused(SUPPLY, "http_403", 5.0)
    shown = {item["path"]: item for item in readings.diagnostics(10.0)}
    assert shown[FAST]["display"] == "negative"
    assert shown[PUMP]["display"] == "shown"
    assert shown[STATUS]["display"] == "shown"
    assert shown[SUPPLY]["display"] == "no_answer"
    # The last value stays while it is valid, with its code.
    assert shown[NOMINAL]["display"] == "shown"
    # An answer older than three periods: expired.
    late = {
        item["path"]: item for item in readings.diagnostics(EXPIRY_PERIODS * LIVE + 1)
    }
    assert late[PUMP]["state"] == "waiting" and late[PUMP]["display"] == "expired"
    assert late[FAST]["display"] == "negative"
    text = repr([shown, late])
    for value in ("7.25", "47.25", "QX7", "12.75"):
        assert value not in text
    assert {item["display"] for item in shown.values()} <= DISPLAY_CODES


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
