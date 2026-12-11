"""GA96 (Q5, Q6, F5): the pace of the local iCom reads, the room influence
"off" and the marker of a missing sensor.

* Q5: a reading of the list the cloud refuses is read by its use in Home
  Assistant: one an enabled entity shows at the period of its kind
  (measured values every two minutes, never faster than the local access
  reads anything; texts, counters in minutes or kWh and settings every five
  minutes), also one disabled by default that was enabled; one only
  disabled entities show every 15 minutes; one no entity shows yet at its
  default period. Enabling or disabling an entity changes the pace without
  a restart (a real cycle against the simulated gateway). A reading a
  calculated value combines is used, also while its own entity is
  disabled, until the use changes; the calculation takes no answer older
  than three periods of a used path. Without a finished cloud discovery the
  plan is tried at most once a minute.
* Q6: a room influence of 0 is "off": unknown with ``reported_state: off``,
  a current value of its own in the controls dialog, written only within the
  limits the gateway reports.
* F5: the local marker of a sensor that is not there counts as
  ``sensor_missing`` in the diagnostics, not as ``local_invalid``.

Every value here is made up.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import icom_source
from custom_components.bosch_buderus_heating import icom_supplements as supplements
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.controls_flow import controls
from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
from custom_components.bosch_buderus_heating.derived_inputs import read
from custom_components.bosch_buderus_heating.entity_use import entity_use
from custom_components.bosch_buderus_heating.hc_controls_extra import (
    room_influence_off,
)
from custom_components.bosch_buderus_heating.icom_supplements import (
    LIVE,
    RARE,
    SLOW,
    SupplementReadings,
    paced,
)
from custom_components.bosch_buderus_heating.local_selection import LocalSelection
from custom_components.bosch_buderus_heating.observations import (
    missing_sensor_marker,
)
from custom_components.bosch_buderus_heating.pointt import WriteValidationError
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.setpoint_off import reported_off
from custom_components.bosch_buderus_heating.writes import assess_control
from tests.circuit_control_helpers import number_entity
from tests.test_heating_controls import flow
from tests.test_icom_source import (  # noqa: F401 - fixtures
    build,
    fast,
    gateway,
    source,
    until,
)
from tests.test_local_selection import TARGET, FakeRuntime, cloud, local
from tests.test_p69_icom_supplement_reads import _document
from tests.test_p90_circuit_curve_control_type import (
    INFLUENCE,
    _float,
    _plant,
    _setup,
)

PUMP = "/heatingCircuits/hc1/pumpModulation"
STATUS = "/heatingCircuits/hc1/status"
WORKING = "/heatSources/workingTime/centralHeating"
NOMINAL = "/heatSources/nominalCHPower"
ACCESS = "/gateway/instAccess"
HOLIDAY = "/heatingCircuits/hc1/holidayMode/activated"
PRIMARY = supplements.PRIMARY_PUMP
DEFAULTS = {
    PUMP: LIVE,
    STATUS: SLOW,
    WORKING: SLOW,
    NOMINAL: RARE,
    ACCESS: RARE,
    HOLIDAY: RARE,
    PRIMARY: LIVE,
}


# ------------------------------------------------------------------ Q5 pace


def test_a_measured_value_is_read_no_faster_than_the_local_access() -> None:
    assert icom_source.MIN_INTERVAL <= LIVE == 120.0
    assert (SLOW, RARE) == (300.0, 900.0)


def test_without_noted_entities_the_default_periods_stay() -> None:
    assert paced(DEFAULTS, unused=(), noted=()) == DEFAULTS


def test_a_used_reading_is_read_at_the_period_of_its_kind() -> None:
    """Enabled entities show every path: measured values every two minutes,
    texts, counters and settings (also the nominal power, disabled by
    default) every five minutes, the fixed periods stay."""
    assert paced(DEFAULTS, unused=(), noted=DEFAULTS) == {
        PUMP: LIVE,
        STATUS: SLOW,
        WORKING: SLOW,
        NOMINAL: SLOW,
        ACCESS: RARE,
        HOLIDAY: RARE,
        PRIMARY: LIVE,
    }


@pytest.mark.parametrize(
    ("path", "period"),
    [
        # Counters: operating times in minutes, energy in kWh.
        (WORKING, SLOW),
        ("/heatSources/energyMonitoring/consumption", SLOW),
        ("/heatSources/energyMonitoring/tankLevel", SLOW),
        ("/heatSources/energyMonitoring/minTankLevel", SLOW),
        ("/heatSources/energyMonitoring/maxTankLevel", SLOW),
        # Settings shown as readings.
        (NOMINAL, SLOW),
        ("/heatSources/nominalDHWPower", SLOW),
        ("/system/minOutdoorTemp", SLOW),
        ("/heatSources/energyMonitoring/correctionFactor", SLOW),
        ("/heatingCircuits/hc1/fastHeatupFactor", SLOW),
        # Texts.
        (STATUS, SLOW),
        ("/system/systemType", SLOW),
        # Measured values, also those disabled by default.
        (PUMP, LIVE),
        ("/heatSources/actualPower", LIVE),
        ("/heatSources/burnerModulationSetpoint", LIVE),
        ("/system/appliance/actualSupplyTemperature", LIVE),
        # Fixed periods.
        (ACCESS, RARE),
        (HOLIDAY, RARE),
        (PRIMARY, LIVE),
    ],
)
def test_an_enabled_reading_is_read_at_the_period_of_its_kind(
    path: str, period: float
) -> None:
    """Also one disabled by default that was enabled."""
    assert paced({path: RARE}, unused=(), noted={path}) == {path: period}


def test_an_input_of_a_calculated_value_is_used() -> None:
    """A path a calculated value combined is read like a used one, also
    while its own entity is disabled or before it has one; the other paths
    keep their pace."""
    assert paced(DEFAULTS, unused=DEFAULTS, noted=DEFAULTS, inputs={PUMP, WORKING}) == {
        **dict.fromkeys(DEFAULTS, RARE),
        PUMP: LIVE,
        WORKING: SLOW,
    }
    assert paced({NOMINAL: RARE}, unused=(), noted=(), inputs={NOMINAL}) == {
        NOMINAL: SLOW
    }
    # The fixed periods stay.
    assert paced({ACCESS: RARE}, unused=(), noted=(), inputs={ACCESS}) == {ACCESS: RARE}


def test_an_unused_reading_is_read_every_15_minutes() -> None:
    assert paced(DEFAULTS, unused=DEFAULTS, noted=DEFAULTS) == dict.fromkeys(
        DEFAULTS, RARE
    )
    # Only the unused one slows down; one not noted keeps its default.
    assert paced(DEFAULTS, unused={PUMP}, noted={PUMP, NOMINAL}) == {
        **DEFAULTS,
        PUMP: RARE,
        NOMINAL: SLOW,
    }


def test_a_shorter_period_counts_from_the_last_answer() -> None:
    readings = SupplementReadings()
    readings.plan({NOMINAL: RARE}, 0.0)
    assert readings.due(0.0) == [NOMINAL]
    resource = parse_resource(_document(NOMINAL, 12.0, "kW"), path=NOMINAL)
    readings.answered(NOMINAL, resource, 0.0, supplements_now())
    assert readings.due(400.0) == []
    # Enabled 400 s after the answer: due at once, then every 120 s.
    readings.plan({NOMINAL: LIVE}, 400.0)
    assert readings.due(400.0) == [NOMINAL]
    readings.answered(NOMINAL, resource, 400.0, supplements_now())
    assert readings.due(519.0) == []
    assert readings.due(520.0) == [NOMINAL]
    # Disabled again: the next read keeps its time, then every 15 minutes.
    readings.answered(NOMINAL, resource, 520.0, supplements_now())
    readings.plan({NOMINAL: RARE}, 530.0)
    assert readings.due(639.0) == []
    assert readings.due(640.0) == [NOMINAL]
    readings.answered(NOMINAL, resource, 640.0, supplements_now())
    assert readings.due(1539.0) == []
    assert readings.due(1540.0) == [NOMINAL]


def test_a_shorter_period_keeps_a_refused_path_waiting() -> None:
    readings = SupplementReadings()
    readings.plan({NOMINAL: RARE}, 0.0)
    readings.refused(NOMINAL, "http_403", 0.0)
    readings.plan({NOMINAL: LIVE}, 10.0)
    assert readings.due(10.0) == []


def test_an_answer_is_an_input_only_within_the_validity_of_a_used_path() -> None:
    """A calculation takes the answer of a path it starts to use only while
    it is younger than three periods of a used path (the nominal power,
    disabled: read every 15 minutes, used: every five), never one up to 45
    minutes old; its own entity still shows it for three of its periods."""
    readings = SupplementReadings()
    readings.plan({NOMINAL: RARE}, 0.0)
    resource = parse_resource(_document(NOMINAL, 12.0, "kW"), path=NOMINAL)
    readings.answered(NOMINAL, resource, 0.0, supplements_now())
    assert readings.current_as_input(NOMINAL, 899.0) is True
    assert readings.current_as_input(NOMINAL, 900.0) is False
    assert NOMINAL in readings.current(900.0)
    # No current answer at all, or no such path: nothing to tell.
    assert readings.current_as_input(NOMINAL, 2700.0) is None
    assert readings.current_as_input(PUMP, 0.0) is None


def supplements_now():
    from datetime import UTC, datetime

    return datetime.now(UTC)


def _entity(path: str) -> SimpleNamespace:
    """An entity of the local view's gateway that shows ``path``."""
    return SimpleNamespace(
        unique_id="000123:" + path.strip("/").replace("/", ":"),
        coordinator=SimpleNamespace(gateway=SimpleNamespace(gateway_id="000123")),
        resource_path=path,
    )


@pytest.fixture
def fast_paces(monkeypatch, gateway):  # noqa: F811
    """The cloud refused the pump and the nominal power; the periods of the
    kinds on a short time scale."""
    view = supplements.CloudView(
        offered=frozenset(),
        results={PUMP: "http_403", NOMINAL: "http_403"},
    )
    monkeypatch.setattr(icom_source.IcomSource, "_cloud_view", lambda self: view)
    monkeypatch.setattr(icom_source, "SUPPLEMENT_PLAN_PERIOD", 600.0)
    monkeypatch.setattr(supplements, "LIVE", 0.2)
    monkeypatch.setattr(supplements, "SLOW", 1.0)
    monkeypatch.setattr(supplements, "RARE", 30.0)
    monkeypatch.setattr(
        icom_source, "expand", lambda circuits: {PUMP: 0.2, NOMINAL: 30.0}
    )
    gateway.documents[PUMP] = _document(PUMP, 40.0, "%")
    gateway.documents[NOMINAL] = _document(NOMINAL, 12.0, "kW")


@pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")
async def test_enabling_and_disabling_changes_the_pace_without_a_restart(
    hass,
    gateway,  # noqa: F811
    fast,  # noqa: F811
    fast_paces,
):
    """A real cycle: the nominal power, disabled by default, is read once
    and then waits 30 s; enabled, it is read at once and then like a setting
    (every second here); the pump, disabled, waits 30 s as well. The plan
    follows the registry at once, although it is worked out again only every
    10 minutes otherwise."""
    p = build(hass, gateway)
    registry = er.async_get(hass)
    use = entity_use(hass, p.entry)
    entries = {
        path: registry.async_get_or_create(
            "sensor",
            DOMAIN,
            _entity(path).unique_id,
            config_entry=p.entry,
            disabled_by=er.RegistryEntryDisabler.INTEGRATION
            if path == NOMINAL
            else None,
        )
        for path in (PUMP, NOMINAL)
    }
    for path in (PUMP, NOMINAL):
        use.note("sensor", _entity(path))
    use.refresh()
    p.runtime.start()
    try:
        await until(hass, lambda: gateway.count(PUMP) >= 6)
        assert gateway.count(NOMINAL) == 1
        src = source(p)
        assert src.supplements._items[NOMINAL].period == 30.0
        assert src.supplements._items[PUMP].period == 0.2
        # Enabled: read again at once, then at the pace of a setting.
        registry.async_update_entity(entries[NOMINAL].entity_id, disabled_by=None)
        use.refresh()
        await until(hass, lambda: gateway.count(NOMINAL) >= 4)
        assert src.supplements._items[NOMINAL].period == 1.0
        # The pump disabled: every 30 s from its last read on.
        registry.async_update_entity(
            entries[PUMP].entity_id, disabled_by=er.RegistryEntryDisabler.USER
        )
        use.refresh()
        await until(hass, lambda: src.supplements._items[PUMP].period == 30.0)
        pumped, nominal = gateway.count(PUMP), gateway.count(NOMINAL)
        await until(hass, lambda: gateway.count(NOMINAL) >= nominal + 4)
        assert gateway.count(PUMP) <= pumped + 1
        assert gateway.max_concurrent == 1
    finally:
        await p.runtime.close()


@pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")
async def test_an_input_of_a_calculated_value_is_read_while_its_entity_is_disabled(
    hass,
    gateway,  # noqa: F811
    fast,  # noqa: F811
    fast_paces,
):
    """A real cycle: the pump's own entity is disabled, so it is read every
    30 s; once a calculated value (the activity of the circuit) combines its
    local answer, it is read at the pace of a used pump at once, while the
    entity stays disabled."""
    p = build(hass, gateway)
    registry = er.async_get(hass)
    use = entity_use(hass, p.entry)
    registry.async_get_or_create(
        "sensor",
        DOMAIN,
        _entity(PUMP).unique_id,
        config_entry=p.entry,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    use.note("sensor", _entity(PUMP))
    use.refresh()
    p.runtime.start()
    try:
        selection = LocalSelection(p.runtime, p.target)
        await until(hass, lambda: PUMP in selection.supplement_snapshots())
        src = source(p)
        assert src.supplements._items[PUMP].period == 30.0
        reads = gateway.count(PUMP)
        # A calculation reads the local answer of the pump.
        reading = read(SimpleNamespace(data={}, local_selection=selection), PUMP)
        assert reading is not None and reading.value == 40.0
        await until(hass, lambda: gateway.count(PUMP) >= reads + 4)
        assert src.supplements._items[PUMP].period == 0.2
        assert PUMP in use.disabled_paths("000123")
        assert gateway.max_concurrent == 1
    finally:
        await p.runtime.close()


async def _pump_and_nominal_disabled(hass, gateway):  # noqa: F811
    """The pump and the nominal power, both with a disabled entity: read
    every 30 s; returns the parts once the pump has a local answer."""
    p = build(hass, gateway)
    registry = er.async_get(hass)
    use = entity_use(hass, p.entry)
    entries = {}
    for path in (PUMP, NOMINAL):
        entries[path] = registry.async_get_or_create(
            "sensor",
            DOMAIN,
            _entity(path).unique_id,
            config_entry=p.entry,
            disabled_by=er.RegistryEntryDisabler.USER,
        )
        use.note("sensor", _entity(path))
    use.refresh()
    p.runtime.start()
    await until(
        hass, lambda: PUMP in LocalSelection(p.runtime, p.target).supplement_snapshots()
    )
    return p, registry, use, entries


def _calculation(p) -> SimpleNamespace:
    """A coordinator of a calculated value, with a new local view (one
    update pass)."""
    return SimpleNamespace(data={}, local_selection=LocalSelection(p.runtime, p.target))


@pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")
async def test_an_input_of_a_calculated_value_is_released_with_a_change_of_the_use(
    hass,
    gateway,  # noqa: F811
    fast,  # noqa: F811
    fast_paces,
):
    """A real cycle: once the use changes (here the nominal power enabled;
    in practice the calculated entities disabled) the pump counts as an
    input no more and is read every 30 s again, without a restart and
    although the plan is worked out again only every 10 minutes otherwise.
    A calculation that still reads it makes it used again with its next
    read."""
    p, registry, use, entries = await _pump_and_nominal_disabled(hass, gateway)
    try:
        src = source(p)
        assert src.supplements._items[PUMP].period == 30.0
        read(_calculation(p), PUMP)
        await until(hass, lambda: src.supplements._items[PUMP].period == 0.2)
        registry.async_update_entity(entries[NOMINAL].entity_id, disabled_by=None)
        use.refresh()
        await until(hass, lambda: src.supplements._items[NOMINAL].period == 1.0)
        await until(hass, lambda: src.supplements._items[PUMP].period == 30.0)
        assert PUMP not in src._calculation_inputs
        # Still combined by a calculation: used again at once.
        read(_calculation(p), PUMP)
        await until(hass, lambda: src.supplements._items[PUMP].period == 0.2)
        assert gateway.max_concurrent == 1
    finally:
        await p.runtime.close()


@pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")
async def test_a_calculation_never_takes_an_answer_older_than_a_used_one(
    hass,
    gateway,  # noqa: F811
    fast,  # noqa: F811
    fast_paces,
):
    """A real cycle: the pump, its entity disabled, is read every 30 s. The
    first calculation that reads it gets no answer older than three periods
    of a used pump (0.6 s here), although its entity would still show it;
    the pump is read again at once, and the calculation gets that answer."""
    p, _registry, _use, _entries = await _pump_and_nominal_disabled(hass, gateway)
    try:
        src = source(p)
        assert src.supplements._items[PUMP].period == 30.0
        await asyncio.sleep(1.5)
        assert PUMP in _calculation(p).local_selection.supplement_snapshots()
        reads = gateway.count(PUMP)
        assert read(_calculation(p), PUMP) is None
        await until(hass, lambda: gateway.count(PUMP) > reads)
        await until(hass, lambda: read(_calculation(p), PUMP) is not None)
        assert read(_calculation(p), PUMP).value == 40.0
    finally:
        await p.runtime.close()


@pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")
async def test_without_a_finished_discovery_the_plan_is_tried_once_a_minute(
    hass,
    gateway,  # noqa: F811
    fast,  # noqa: F811
    monkeypatch,
):
    """While the cloud's discovery runs, the plan of the list is worked out
    at most once a minute, not on every turn of the access."""
    asked: list[int] = []

    def cloud_view(self):
        asked.append(1)

    monkeypatch.setattr(icom_source.IcomSource, "_cloud_view", cloud_view)
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(
            hass, lambda: gateway.count("/system/sensors/temperatures/outdoor_t1") >= 5
        )
        assert len(asked) == 1
    finally:
        await p.runtime.close()


# ------------------------------------------------------------ Q6 room influence


def _influence(value, low=1, high=10):
    return parse_resource(_float(INFLUENCE, value, low, high, unitOfMeasure="K"))


@pytest.mark.parametrize(
    ("resource", "expected"),
    [
        (_influence(0), True),
        (_influence(0.0), True),
        (_influence(0, 0, 10), True),
        (_influence(3), False),
        (_influence(-1, -5, 5), False),
        (parse_resource(_float("/heatingCircuits/hc1/heatCurveMin", 0, 0, 40)), False),
        (parse_resource(_float("/heatingCircuits/hc1/roomInfluenceX", 0, 0, 9)), False),
    ],
)
def test_a_room_influence_of_0_is_off(resource, expected: bool) -> None:
    assert room_influence_off(resource) is expected
    assert reported_off(resource) is expected


def test_a_room_influence_of_0_has_no_value_issue() -> None:
    assert assess_control(_influence(0)).current_value_issue is None
    assert assess_control(_influence(11)).current_value_issue == "value_out_of_bounds"


def _influence_plant(value, low=1, high=10):
    return _plant(_float(INFLUENCE, value, low, high, unitOfMeasure="K"))


async def test_the_number_shows_off_and_comes_back_into_the_dialog(hass) -> None:
    coordinator, _cloud = _setup(hass, _influence_plant(0))
    entity = number_entity(hass, coordinator, INFLUENCE)
    assert entity.native_value is None
    assert entity.extra_state_attributes == {"reported_state": "off"}
    assert entity.native_min_value == 1
    assert INFLUENCE in controls(coordinator)


async def test_0_is_never_written_below_the_minimum(hass) -> None:
    coordinator, cloud = _setup(hass, _influence_plant(3))
    entity = number_entity(hass, coordinator, INFLUENCE)
    with pytest.raises((ServiceValidationError, WriteValidationError)):
        await entity.async_set_native_value(0)
    assert cloud.puts == []


async def test_0_is_written_where_the_gateway_offers_it(hass) -> None:
    coordinator, cloud = _setup(hass, _influence_plant(3, 0, 10))
    entity = number_entity(hass, coordinator, INFLUENCE)
    await entity.async_set_native_value(0)
    assert cloud.puts == [(INFLUENCE, 0.0)]


async def test_the_dialog_shows_off_for_a_room_influence_of_0(hass) -> None:
    options, coordinator, _, _ = await flow(hass)
    rows = {}
    for value in (0, 3):
        resource = _influence(value)
        coordinator.resources[INFLUENCE] = resource
        coordinator.data[INFLUENCE] = ResourceSnapshot(
            resource, True, supplements_now()
        )
        shown = await options._control_rows(
            {INFLUENCE: resource}, current={INFLUENCE: resource}
        )
        (rows[value],) = [row for row in shown if row["key"] == INFLUENCE]
    assert rows[0]["value"] is None and rows[0]["off"] is True
    assert (rows[0]["minimum"], rows[0]["maximum"]) == (1, 10)
    assert rows[3]["value"] == 3 and "off" not in rows[3]


# --------------------------------------------------- F5 missing sensor marker

RETURN = "/heatSources/returnTemperature"
PRESSURE = "/heatSources/systemPressure"


@pytest.mark.parametrize(
    ("path", "value", "state", "expected"),
    [
        (RETURN, -32768, {"open": -32768}, True),
        # The tenth of the marker, as some devices report an open sensor.
        (RETURN, -3276.8, {"open": -32768}, True),
        (RETURN, -32768, {"short": -32768}, False),
        (RETURN, 30.5, {"open": -32768}, False),
        (PRESSURE, 255, {"na": 255}, True),
        (RETURN, 255, {"na": 255}, False),
    ],
)
def test_the_marker_of_a_missing_sensor(path, value, state, expected) -> None:
    data = local(path, value, state=[state]).data
    assert missing_sensor_marker(data, path) is expected


def test_another_answer_is_no_marker_of_a_missing_sensor() -> None:
    assert not missing_sensor_marker(object(), RETURN)
    assert not missing_sensor_marker(None, RETURN)


@pytest.mark.parametrize(
    ("value", "state", "reason"),
    [
        (-3276.8, {"open": -32768}, "sensor_missing"),
        (-32768, {"open": -32768}, "sensor_missing"),
        (-32768, {"short": -32768}, "local_invalid"),
    ],
)
def test_the_diagnostics_tell_a_missing_sensor_apart(value, state, reason) -> None:
    snapshot = cloud(RETURN, 30.0)
    selection = LocalSelection(
        FakeRuntime([local(RETURN, value, state=[state])]), TARGET
    )
    # Never shown locally, as before.
    assert selection.select(RETURN, snapshot) is snapshot
    summary = selection.summary({RETURN: snapshot})
    assert summary["cloud_reasons"] == {reason: 1}
    assert summary["cloud_reason_measurements"] == {reason: ["return_temperature"]}


def test_the_missing_pressure_sensor_counts_as_missing() -> None:
    snapshot = cloud(PRESSURE, 1.5, unit="bar")
    selection = LocalSelection(
        FakeRuntime([local(PRESSURE, 255, unitOfMeasure="bar", state=[{"na": 255}])]),
        TARGET,
    )
    assert selection.select(PRESSURE, snapshot) is snapshot
    assert selection.summary({PRESSURE: snapshot})["cloud_reasons"] == {
        "sensor_missing": 1
    }
