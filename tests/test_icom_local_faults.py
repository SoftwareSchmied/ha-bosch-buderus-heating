"""P16.4: the error list of a local iCom gateway as a second fault source.

The iCom list has the cloud's form (text numbers, the flag `act` and the
time `t`); it is passed on as it is, so the same fault from both sources is
one fault and a history entry stays history. The real cycles run against the
simulated gateway (real HTTP and encryption).
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating.faults import (
    FaultFamily,
    FaultTracker,
    local_fault_resource,
)
from custom_components.bosch_buderus_heating.icom_plan import (
    FAULT_PATH,
    IcomFaultList,
    fault_list,
    readings,
)
from custom_components.bosch_buderus_heating.local_api.catalog import request_for_path
from custom_components.bosch_buderus_heating.local_polling.inventory import (
    NOT_FOUND_RETRY,
)
from custom_components.bosch_buderus_heating.local_selection import LocalSelection
from custom_components.bosch_buderus_heating.pointt import Resource
from tests.test_icom_source import build, fast, gateway, source, state, until

__all__ = ("fast", "gateway")
pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")
NOW = datetime(2026, 11, 25, 3, 0, tzinfo=UTC)
ACTIVE = {
    "cat": "1",
    "act": "A",
    "dcd": "A11",
    "ccd": "1010",
    "orig": "1",
    "t": "2026-11-24T21:10:00",
    "dlv": "8",
    "fc": "4",
}
HISTORY = {**ACTIVE, "act": "H", "dcd": "EA", "ccd": "227"}


def observation(*entries):
    return SimpleNamespace(
        request=request_for_path(FAULT_PATH),
        data=fault_list({"id": FAULT_PATH, "values": list(entries)}),
    )


def tracker(hass):
    item = FaultTracker(hass, "entry", "gateway", family=FaultFamily.ICOM)
    item._clock = lambda: 0.0
    return item


# ------------------------------------------------------------- the form


def test_the_list_keeps_every_field_of_an_entry_as_the_gateway_sends_it():
    document = {
        "id": FAULT_PATH,
        "type": "errorList",
        "values": [
            {**ACTIVE, "extra": "x", "nested": {"a": 1}, "fc": True},
            "not an entry",
        ],
    }
    found = fault_list(document)
    assert isinstance(found, IcomFaultList)
    first, second = found.entries
    # Unknown fields and a value that is no text or number are left out.
    assert first == {key: value for key, value in ACTIVE.items() if key != "fc"}
    # An unusable entry stays as an empty one: the list counts as incomplete.
    assert second == {}
    assert fault_list({"id": FAULT_PATH}) is None
    assert fault_list(["x"]) is None


def test_the_local_list_has_the_cloud_form_with_flag_and_time():
    resource = local_fault_resource(observation(ACTIVE, HISTORY))
    assert resource == Resource(
        FAULT_PATH, values=(dict(ACTIVE), dict(HISTORY)), has_values=True
    )
    # Another path never becomes an error list.
    other = SimpleNamespace(
        request=SimpleNamespace(path="/system/info"), data=IcomFaultList(())
    )
    assert local_fault_resource(other) is None


def test_the_same_fault_from_cloud_and_gateway_is_one_fault(hass):
    faults = tracker(hass)
    events = []
    faults.async_add_listener(events.append)
    cloud = Resource(FAULT_PATH, values=(dict(ACTIVE),), has_values=True)
    faults.process_resources({FAULT_PATH: cloud}, observed_at=NOW)
    faults.process_local(
        local_fault_resource(observation(ACTIVE)),
        reading=1.0,
        ready=True,
        interval=120,
        observed_at=NOW + timedelta(minutes=1),
    )
    assert len(faults.active) == 1 and events == []
    # An empty local list alone does not end it while the cloud reports it.
    for reading in (2.0, 3.0, 4.0):
        faults.process_local(
            local_fault_resource(observation()),
            reading=reading,
            ready=True,
            interval=120,
            observed_at=NOW + timedelta(minutes=reading),
        )
    assert len(faults.active) == 1


def test_a_history_entry_is_listed_but_never_active(hass):
    faults = tracker(hass)
    faults.local_authority = True
    faults.process_local(
        local_fault_resource(observation(ACTIVE, HISTORY)),
        reading=1.0,
        ready=True,
        interval=120,
        observed_at=NOW,
    )
    assert [item.code for item in faults.active] == ["1010"]
    assert [item.code for item in faults.history] == ["227"]


def test_the_plan_reads_the_error_list_once():
    paths = [request.path for request in readings(("hc1",), (), ()).requests]
    assert paths.count(FAULT_PATH) == 1


def test_an_answer_of_another_path_is_no_error_list():
    from custom_components.bosch_buderus_heating.icom_source import (
        _fault_observation,
    )

    with pytest.raises(ValueError):
        _fault_observation(
            request_for_path(FAULT_PATH), {"id": "/system", "values": []}, None
        )


# ---------------------------------------------------------- real cycles


async def test_the_gateway_s_list_reaches_the_fault_tracking_without_a_cloud(
    hass, gateway, fast
):
    gateway.documents[FAULT_PATH] = {
        "id": FAULT_PATH,
        "type": "errorList",
        "values": [ACTIVE, HISTORY],
    }
    p = build(hass, gateway)
    p.runtime.start()
    try:
        selection = LocalSelection(p.runtime, p.target)
        await until(hass, lambda: selection.fault_reading()[1] is not None)
        record = source(p)._records[FAULT_PATH]
        assert record.problem is None
        ready, reading, _interval = selection.fault_reading()
        assert ready
        # Without a cloud the local list decides: the active entry appears,
        # the history entry is listed only.
        faults = tracker(hass)
        faults.local_authority = True
        faults.process_local(
            local_fault_resource(reading),
            reading=reading.observed_monotonic,
            ready=ready,
            interval=120,
        )
        assert [item.code for item in faults.active] == ["1010"]
        assert [item.code for item in faults.history] == ["227"]
        # Published as the view of a fault list.
        assert any(view.request.path == FAULT_PATH for view in state(p).fault_views)
    finally:
        await p.runtime.close()


async def test_a_gateway_without_the_list_is_asked_again_after_a_week(
    hass, gateway, fast
):
    gateway.path_status[FAULT_PATH] = 404
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: (
                p.runtime.connection_driver("local") is not None
                and FAULT_PATH in source(p)._records
                and source(p)._records[FAULT_PATH].absent
            ),
        )
        record = source(p)._records[FAULT_PATH]
        assert record.observation is None and record.problem == "not_found"
        assert record.due == pytest.approx(record.last_attempt + NOT_FOUND_RETRY)
        assert gateway.count(FAULT_PATH) == 1
    finally:
        await p.runtime.close()


async def test_an_unusable_list_fails_alone(hass, gateway, fast):
    gateway.documents[FAULT_PATH] = {"id": FAULT_PATH, "type": "errorList"}
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: (
                p.runtime.connection_driver("local") is not None
                and FAULT_PATH in source(p)._records
                and source(p)._records[FAULT_PATH].problem is not None
            ),
        )
        assert source(p)._records[FAULT_PATH].problem == "local_decode_failed"
        assert LocalSelection(p.runtime, p.target).fault_reading()[1] is None
    finally:
        await p.runtime.close()
