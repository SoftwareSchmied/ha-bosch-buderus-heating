"""P69 (#157): the local access reads the readings the cloud refuses.

Real HTTP, real encryption, the real runtime and scheduler against a
simulated gateway (as in test_icom_source); only the time scale is shorter.
The cloud's discovery is given as a view (what it read, what it refused).
"""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating import icom_source
from custom_components.bosch_buderus_heating.icom_supplements import CloudView
from custom_components.bosch_buderus_heating.local_selection import LocalSelection
from tests.test_icom_source import (  # noqa: F401 - fixtures
    build,
    fast,
    gateway,
    source,
    state,
    until,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")

PUMP = "/heatingCircuits/hc1/pumpModulation"
SUPPLY = "/heatSources/applianceSupplyTemperature"
SWITCH = "/system/sensors/temperatures/switch"
NOMINAL = "/heatSources/nominalCHPower"
PRIMARY = "/heatSources/CHpumpModulation"
LIVE, RARE = 0.3, 3.0


def _document(path: str, value, unit: str) -> dict:
    return {
        "id": path,
        "type": "floatValue",
        "value": value,
        "unitOfMeasure": unit,
        "writeable": 0,
        "recordable": 0,
    }


@pytest.fixture
def refused_by_cloud(monkeypatch, gateway):  # noqa: F811
    """The cloud refused the pump and the supply temperature, never reached
    the low loss header and reads the primary pump itself."""
    view = CloudView(
        offered=frozenset({PRIMARY}),
        results={
            PRIMARY: "success",
            PUMP: "http_403",
            SUPPLY: "http_403",
            NOMINAL: "http_403",
        },
    )
    monkeypatch.setattr(icom_source.IcomSource, "_cloud_view", lambda self: view)
    monkeypatch.setattr(icom_source, "SUPPLEMENT_PLAN_PERIOD", 0.0)
    monkeypatch.setattr(
        icom_source,
        "expand",
        lambda circuits: {
            PUMP: LIVE,
            SUPPLY: LIVE,
            SWITCH: LIVE,
            PRIMARY: LIVE,
            NOMINAL: RARE,
        },
    )
    gateway.documents[PUMP] = _document(PUMP, 40.0, "%")
    gateway.documents[SUPPLY] = _document(SUPPLY, 41.5, "C")
    gateway.documents[PRIMARY] = _document(PRIMARY, 12.0, "%")
    gateway.documents[NOMINAL] = _document(NOMINAL, 12.0, "kW")
    # The gateway refuses the low loss header locally as well.
    gateway.path_status[SWITCH] = 403
    return view


def _readings(p) -> dict:
    driver = p.runtime.connection_driver("local")
    if driver is None or "local" not in driver.sources:
        return {}
    return dict(source(p).supplement_readings())


async def test_what_the_cloud_refuses_is_read_locally(
    hass,
    gateway,  # noqa: F811
    fast,  # noqa: F811
    refused_by_cloud,
):
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: {PUMP, SUPPLY, NOMINAL} <= set(_readings(p)))
        readings = _readings(p)
        assert readings[PUMP].resource.value == 40.0
        assert readings[SUPPLY].resource.metadata.unit == "C"
        # A new value follows in the next period.
        gateway.documents[PUMP] = _document(PUMP, 55.0, "%")
        await until(hass, lambda: _readings(p)[PUMP].resource.value == 55.0)
        # Several periods of the fast readings: the disabled one is read
        # less often, the one the gateway refuses only once (until the next
        # survey), the one the cloud reads never.
        await until(hass, lambda: gateway.count(PUMP) >= 6)
        assert gateway.count(NOMINAL) < gateway.count(PUMP)
        assert gateway.count(SWITCH) == 1
        assert SWITCH not in _readings(p)
        assert gateway.count(PRIMARY) == 0
        shown = {
            item["path"]: item for item in source(p).diagnostics()["local_supplements"]
        }
        assert shown[SWITCH]["state"] == "refused"
        assert shown[SWITCH]["problem"] == "http_403"
        assert shown[PUMP]["state"] == "current"
        assert "55.0" not in repr(shown)
        # One request at a time, ever.
        assert gateway.max_concurrent == 1
    finally:
        await p.runtime.close()


async def test_the_local_view_shows_them_and_tells_new_answers(
    hass,
    gateway,  # noqa: F811
    fast,  # noqa: F811
    refused_by_cloud,
):
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: {PUMP, SUPPLY} <= set(_readings(p)))
        selection = LocalSelection(p.runtime, p.target)
        await until(hass, lambda: PUMP in selection.supplement_snapshots())
        snapshot = selection.supplement_snapshots()[PUMP]
        assert snapshot.available and snapshot.source == "local"
        assert snapshot.resource.value == 40.0
        selection.changed()
        gateway.documents[PUMP] = _document(PUMP, 61.0, "%")
        await until(
            hass, lambda: selection.supplement_snapshots()[PUMP].resource.value == 61.0
        )
        assert selection.changed()
        assert selection.changed_paths is None or PUMP in selection.changed_paths
    finally:
        await p.runtime.close()


async def test_without_a_finished_cloud_discovery_nothing_is_read(
    hass,
    gateway,  # noqa: F811
    fast,  # noqa: F811
    monkeypatch,
):
    """Before the cloud's discovery ends, the list is not read (the
    cloud may offer every reading)."""
    monkeypatch.setattr(icom_source.IcomSource, "_cloud_view", lambda self: None)
    monkeypatch.setattr(icom_source, "SUPPLEMENT_PLAN_PERIOD", 0.0)
    gateway.documents[PUMP] = _document(PUMP, 40.0, "%")
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(hass, lambda: state(p) and state(p).current_observations)
        await until(
            hass, lambda: gateway.count("/system/sensors/temperatures/outdoor_t1") >= 3
        )
        assert gateway.count(PUMP) == 0
        assert _readings(p) == {}
    finally:
        await p.runtime.close()


async def test_the_cloud_view_reads_the_cloud_discovery(hass, gateway, fast):  # noqa: F811
    """The view of the access comes from the cloud coordinator's last
    discovery that ran through; one still running gives none."""
    from types import SimpleNamespace

    p = build(hass, gateway)
    driver_source = icom_source.IcomSource.__new__(icom_source.IcomSource)
    item = SimpleNamespace(bulk_result="http_403", fallback_result=None)
    report = SimpleNamespace(stop_reason="complete", paths={PUMP: item})
    data = SimpleNamespace(discovery_diagnostics=report, resources={PRIMARY: object()})
    binding = SimpleNamespace(target_id=p.target, adapter="pointt")
    runtime = SimpleNamespace(
        snapshot=SimpleNamespace(bindings={"cloud": binding}),
        source_data=lambda key: data,
    )
    driver_source.context = SimpleNamespace(runtime=runtime)
    driver_source.binding = SimpleNamespace(target_id=p.target)
    view = driver_source._cloud_view()
    assert view is not None
    assert view.offered == frozenset({PRIMARY})
    assert view.results == {PUMP: "http_403"}
    report.stop_reason = "running"
    assert driver_source._cloud_view() is None
