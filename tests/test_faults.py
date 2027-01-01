"""Tests for tolerant PointT notification handling."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import fault_texts
from custom_components.bosch_buderus_heating.faults import (
    FAULT_CODE_SEARCH_URL,
    FaultEventType,
    FaultFamily,
    FaultSeverity,
    FaultTracker,
    _serialize_fault,
    _source_key,
    fault_code_search_url,
    fault_family,
    fault_resource_candidates,
    fault_severity_label,
    fault_store_key,
    fault_summary,
    no_active_faults_label,
    parse_fault_resource,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    Resource,
    ResourceReference,
)

NOW = datetime(2026, 8, 19, 0, 2, tzinfo=UTC)


@pytest.mark.parametrize("broken", [None, {"active": "invalid"}, OSError("unreadable")])
async def test_closing_uninitialized_source_does_not_overwrite_fault_store(
    hass, broken
):
    tracker = FaultTracker(hass, "entry", "gateway")
    tracker._store.async_load = (
        AsyncMock(side_effect=broken)
        if isinstance(broken, Exception)
        else AsyncMock(return_value=broken)
    )
    tracker._store.async_save = AsyncMock()
    await tracker.async_load()
    await tracker.async_close()
    tracker._store.async_save.assert_not_awaited()


def _notifications(*values: object) -> Resource:
    return Resource(path="/notifications", values=values, has_values=True)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("values", "status"),
    [((), "empty"), (({"ccd": "6249", "fc": "12"},), "ok"), (("invalid",), "partial")],
)
def test_unrelated_reads_preserve_last_parser_result(hass, values, status):
    tracker = FaultTracker(hass, "entry", "gateway")
    assert tracker.diagnostics()["parser_status"] == "not_run"
    tracker.process_resources({})
    assert tracker.diagnostics()["parser_status"] == "not_run"
    notifications = _notifications(*values)
    tracker.process_resources({notifications.path: notifications}, observed_at=NOW)
    before = tracker.diagnostics()
    assert before["parser_status"] == status
    active = tracker.active
    known = tracker.has_known_state

    tracker.process_resources(
        {},
        successful_paths={"/heatingCircuits/hc1/currentRoomSetpoint"},
        observed_at=NOW.replace(minute=3),
    )
    after = tracker.diagnostics()
    assert after["parser_status"] == status
    assert after["last_successful_update"] == before["last_successful_update"]
    assert after["parser_errors"] == before["parser_errors"]
    assert tracker.active == active
    assert tracker.has_known_state == known
    empty = _notifications()
    tracker.process_resources({empty.path: empty}, observed_at=NOW.replace(minute=4))
    assert tracker.diagnostics()["parser_status"] == "empty"
    assert (
        tracker.diagnostics()["last_successful_update"]
        == NOW.replace(minute=4).isoformat()
    )


def test_preserved_empty_parser_result_does_not_hide_read_failure(hass):
    tracker = FaultTracker(hass, "entry", "gateway")
    empty = _notifications()
    tracker.process_resources({empty.path: empty}, observed_at=NOW)
    assert tracker.has_known_state
    tracker.record_results((BatchItemResult("gateway", empty.path, 503),))
    tracker.process_resources({}, observed_at=NOW.replace(minute=3))
    assert tracker.diagnostics()["parser_status"] == "empty"
    assert tracker.diagnostics()["last_successful_update"] == NOW.isoformat()
    assert tracker.diagnostics()["resource_results"][empty.path] == "503"
    assert not tracker.has_known_state


def test_deferred_fault_poll_invalidates_health_and_resets_absence(hass):
    tracker = FaultTracker(hass, "entry", "gateway")
    empty = _notifications()
    tracker.process_resources({empty.path: empty})
    assert tracker.has_known_state
    tracker.record_deferred_paths(("/system/healthStatus",))
    assert tracker.has_known_state
    tracker.record_deferred_paths((empty.path,))
    tracker.process_resources({})
    assert not tracker.has_known_state
    assert tracker.diagnostics()["resource_results"][empty.path] == "deferred"
    tracker.process_resources({empty.path: empty})
    assert tracker.has_known_state

    active = _notifications({"ccd": "6249", "fc": "12"})
    tracker.process_resources({active.path: active})
    tracker.process_resources({empty.path: empty})
    tracker.record_deferred_paths((empty.path,))
    tracker.process_resources({empty.path: empty})
    assert len(tracker.active_faults) == 1
    assert tracker.has_known_state
    tracker.process_resources({empty.path: empty})
    assert not tracker.active_faults


@pytest.mark.parametrize("status", [403, 404])
def test_lost_fault_source_cannot_resolve_active_faults(
    hass: HomeAssistant, status: int
) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    active = _notifications({"ccd": "6249", "fc": "12"})
    other = Resource(path="/heatSources/hs1/activefailure", has_values=True)
    tracker.process_resources({active.path: active, other.path: other})
    tracker.record_results((BatchItemResult("gateway", active.path, status),))
    for _ in range(3):
        assert tracker.process_resources({other.path: other}) == ()
    assert len(tracker.active_faults) == 1


@pytest.mark.parametrize(
    "payload", [{}, {"type": "notification"}, {"values": None}, {"value": None}]
)
def test_missing_fault_list_is_not_an_empty_confirmation(
    hass: HomeAssistant, payload: dict
) -> None:
    from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource

    tracker = FaultTracker(hass, "entry", "gateway")
    active = _notifications({"ccd": "6249", "fc": "12"})
    tracker.process_resources({active.path: active})
    malformed = parse_resource(payload, path=active.path)
    for _ in range(3):
        assert tracker.process_resources({active.path: malformed}) == ()
    assert len(tracker.active_faults) == 1
    empty = parse_resource({"values": []}, path=active.path)
    tracker.process_resources({active.path: empty})
    assert (
        tracker.process_resources({active.path: empty})[0].event_type
        is FaultEventType.RESOLVED
    )


@pytest.mark.parametrize("status", [403, 404, 503])
async def test_restart_retains_required_fault_sources(
    hass: HomeAssistant, status: int
) -> None:
    source = FaultTracker(hass, "source", "gateway")
    active = _notifications({"ccd": "6249", "fc": "12"})
    other = Resource(path="/devices/private-device/errors", has_values=True)
    source.process_resources({active.path: active, other.path: other})
    stored = source._serialize()
    assert "private-device" not in str(stored)
    restored = FaultTracker(hass, "restored", "gateway")
    restored._store.async_load = AsyncMock(return_value=stored)
    await restored.async_load()
    restored.record_results((BatchItemResult("gateway", active.path, status),))
    for _ in range(3):
        assert restored.process_resources({other.path: other}) == ()
    assert len(restored.active_faults) == 1
    empty = _notifications()
    restored.process_resources({empty.path: empty, other.path: other})
    assert (
        restored.process_resources({empty.path: empty, other.path: other})[0].event_type
        is FaultEventType.RESOLVED
    )


@pytest.mark.parametrize("failure", ["http", "malformed", "partial"])
def test_failed_notification_cycle_restarts_absence_confirmation(
    hass: HomeAssistant, failure: str
) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    active = _notifications({"ccd": "6249", "fc": "12"})
    empty = _notifications()
    other = Resource(path="/heatSources/hs1/activefailure", has_values=True)
    tracker.process_resources({active.path: active, other.path: other})
    tracker.process_resources({empty.path: empty, other.path: other})
    if failure == "http":
        tracker.record_results((BatchItemResult("gateway", active.path, 503),))
        tracker.process_resources({})
    elif failure == "malformed":
        tracker.process_resources(
            {empty.path: Resource(path=empty.path), other.path: other}
        )
    else:
        tracker.process_resources({other.path: other})
    assert tracker.process_resources({empty.path: empty, other.path: other}) == ()
    assert (
        tracker.process_resources({empty.path: empty, other.path: other})[0].event_type
        is FaultEventType.RESOLVED
    )


def test_unrelated_poll_does_not_break_notification_confirmation(
    hass: HomeAssistant,
) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    active = _notifications({"ccd": "6249", "fc": "12"})
    empty = _notifications()
    tracker.process_resources({active.path: active})
    tracker.process_resources({empty.path: empty})
    tracker.process_resources({})
    assert (
        tracker.process_resources({empty.path: empty})[0].event_type
        is FaultEventType.RESOLVED
    )


@pytest.mark.parametrize("source_keys", [None, [], ["invalid"]])
async def test_legacy_baseline_needs_reobservation_before_resolution(
    hass: HomeAssistant, source_keys
) -> None:
    source = FaultTracker(hass, "source", "gateway")
    active = _notifications({"ccd": "6249", "fc": "12"})
    source.process_resources({active.path: active})
    stored = {
        "active": source._serialize()["active"],
        "required_source_keys": source_keys,
    }
    restored = FaultTracker(hass, "restored", "gateway")
    restored._store.async_load = AsyncMock(return_value=stored)
    await restored.async_load()
    empty = _notifications()
    for _ in range(3):
        assert restored.process_resources({empty.path: empty}) == ()
    # A second restart must not turn the newly collected source evidence into
    # permission to clear a legacy fault that was never reobserved.
    pending = restored._serialize()
    restored._store.async_load = AsyncMock(return_value=pending)
    await restored.async_load()
    assert restored.process_resources({empty.path: empty}) == ()
    restored.process_resources({active.path: active})
    restored.process_resources({empty.path: empty})
    assert (
        restored.process_resources({empty.path: empty})[0].event_type
        is FaultEventType.RESOLVED
    )


def test_real_k40_fault_is_normalized_without_inventing_time() -> None:
    parsed = parse_fault_resource(
        _notifications({"ccd": 6249, "dcd": "", "fc": "12", "orig": "8", "dlv": "4"}),
        observed_at=NOW,
    )

    assert parsed.invalid_entries == 0
    assert len(parsed.faults) == 1
    fault = parsed.faults[0]
    assert fault.code == "6249"
    assert fault.subcode is None
    assert fault.pointt_class == "blocking"
    assert fault.severity is FaultSeverity.FAULT
    assert fault.occurred_at is None
    assert fault.first_seen_at == NOW
    assert fault_summary(fault, "de-DE") == (
        "Kommunikation zwischen Innen- und Außeneinheit gestört"
    )


def test_named_classes_and_unknown_fields_are_tolerated() -> None:
    parsed = parse_fault_resource(
        _notifications(
            {"ccd": "W1", "fc": "WARNING", "future": {"ignored": True}},
            {"ccd": "F1", "fc": "FATAL"},
            {"ccd": "M1", "fc": "MAINTENANCE"},
            {"ccd": "I1", "fc": "new-vendor-class"},
            {"ccd": "F2", "fc": "generic-error"},
            {"ccd": "F3", "fc": 12.0},
        ),
        observed_at=NOW,
    )

    assert [item.severity for item in parsed.faults] == [
        FaultSeverity.WARNING,
        FaultSeverity.CRITICAL,
        FaultSeverity.MAINTENANCE,
        FaultSeverity.WARNING,
        FaultSeverity.WARNING,  # R-33: a general message
        FaultSeverity.FAULT,
    ]
    # U-02: only the class that is no known name and no number is marked.
    assert [item.class_unknown for item in parsed.faults] == [
        False,
        False,
        False,
        True,
        False,
        False,
    ]


def test_explicitly_inactive_entries_are_not_reported_as_current_faults() -> None:
    parsed = parse_fault_resource(
        _notifications(
            {"ccd": "A", "fc": "FAULT", "active": False},
            {"ccd": "B", "fc": "FAULT", "isActive": "inactive"},
            {"ccd": "C", "fc": "FAULT", "resolved": True},
            {"ccd": "D", "fc": "FAULT", "status": "cleared"},
            {"ccd": "E", "fc": "FAULT", "active": True},
        ),
        observed_at=NOW,
    )

    assert parsed.invalid_entries == 0
    assert [item.code for item in parsed.faults] == ["E"]


def test_malformed_entries_are_isolated_and_timestamps_are_validated() -> None:
    parsed = parse_fault_resource(
        _notifications(
            "not-an-object",
            {"unrelated": True},
            {"ccd": 1000, "dcd": "A11", "t": "2060-08-01T10:52:00Z"},
            {"ccd": 1038, "t": "2026-08-18T23:59:00Z"},
        ),
        observed_at=NOW,
    )

    assert parsed.invalid_entries == 2
    assert parsed.faults[0].occurred_at is None
    assert parsed.faults[1].occurred_at == datetime(2026, 8, 18, 23, 59, tzinfo=UTC)


def test_fault_candidates_use_only_discovered_component_ids() -> None:
    resources = {
        "/heatSources": Resource(
            path="/heatSources",
            references=(
                ResourceReference("/heatSources/hs2"),
                ResourceReference("/heatSources/actualModulation"),
                ResourceReference("/heatSources/.."),
            ),
        ),
        "/heatSources/hs2": Resource(path="/heatSources/hs2"),
        "/devices/list": Resource(
            path="/devices/list",
            values=({"deviceId": "device7"}, {"deviceId": "../unsafe"}),
        ),
    }

    assert fault_resource_candidates(resources) == (
        "/devices/device7/errors",
        "/heatSources/hs2/activefailure",
        "/heatSources/hs2/failurelist",
        "/notifications",
    )
    assert not any(
        "actualModulation" in path for path in fault_resource_candidates(resources)
    )


def test_tracker_requires_two_complete_empty_reads_before_resolution(
    hass: HomeAssistant,
) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    active = _notifications({"ccd": 6249, "fc": "12"})
    empty = _notifications()

    assert tracker.process_resources({active.path: active}, observed_at=NOW) == ()
    assert len(tracker.active_faults) == 1

    events = []
    tracker.async_add_listener(events.append)
    assert (
        tracker.process_resources(
            {empty.path: empty}, observed_at=NOW.replace(minute=3)
        )
        == ()
    )
    assert len(tracker.active_faults) == 1

    resolved = tracker.process_resources(
        {empty.path: empty}, observed_at=NOW.replace(minute=4)
    )
    assert [item.event_type for item in resolved] == [FaultEventType.RESOLVED]
    assert events == list(resolved)
    assert tracker.active_faults == ()


def test_tracker_deduplicates_and_does_not_resolve_on_partial_parse(
    hass: HomeAssistant,
) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    duplicate = _notifications(
        {"ccd": 6249, "fc": "12"},
        {"ccd": 6249, "fc": "12"},
    )
    tracker.process_resources({duplicate.path: duplicate}, observed_at=NOW)
    assert len(tracker.active) == 1

    partial = _notifications("malformed")
    tracker.process_resources({partial.path: partial}, observed_at=NOW)
    tracker.process_resources({partial.path: partial}, observed_at=NOW)

    assert len(tracker.active) == 1
    assert tracker.diagnostics()["parser_errors"] == 2


def test_occurrence_id_deduplicates_the_same_fault_across_resources(
    hass: HomeAssistant,
) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    system = _notifications({"ccd": 6249, "fc": "12", "occurrenceId": "incident-1"})
    component = Resource(
        path="/heatSources/hs1/activefailure",
        value={"ccd": 6249, "fc": "12", "occurrenceId": "incident-1"},
        has_value=True,
    )

    tracker.process_resources(
        {system.path: system, component.path: component}, observed_at=NOW
    )

    assert len(tracker.active) == 1
    assert tracker.active[0].component_type == "heat_source"
    assert tracker.active[0].component_id == "hs1"
    assert tracker.active[0].source_resources == (
        "/heatSources/hs1/activefailure",
        "/notifications",
    )


async def test_restored_empty_baseline_emits_a_new_fault_after_restart(
    hass: HomeAssistant,
) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    tracker._store.async_load = AsyncMock(return_value={"active": []})
    await tracker.async_load()

    active = _notifications({"ccd": 6249, "fc": "12"})
    appeared = tracker.process_resources({active.path: active}, observed_at=NOW)
    assert [item.event_type for item in appeared] == [FaultEventType.APPEARED]

    received = []
    tracker.async_add_listener(received.append)
    assert received == list(appeared)


def test_capability_failures_do_not_turn_existing_faults_off(
    hass: HomeAssistant,
) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    active = _notifications({"ccd": 6249, "fc": "12"})
    tracker.process_resources({active.path: active}, observed_at=NOW)
    tracker.record_results(
        (
            BatchItemResult(
                gateway_id="gateway",
                path="/notifications",
                status=500,
            ),
        )
    )
    tracker.process_resources({}, successful_paths=set(), observed_at=NOW)

    assert len(tracker.active_faults) == 1
    assert tracker.diagnostics()["resource_results"] == {"/notifications": "500"}


def test_all_supported_wire_shapes_and_component_paths_are_bounded() -> None:
    active_failure = Resource(
        path="/heatSources/hs7/activefailure",
        value={"ccd": "HS", "fc": "LOCKING"},
        has_value=True,
    )
    device_errors = Resource(
        path="/devices/device2/errors",
        value=[{"value": "active", "errorType": "GENERIC_ERROR"}],
        has_value=True,
    )

    heat_source_fault = parse_fault_resource(active_failure, observed_at=NOW).faults[0]
    device_fault = parse_fault_resource(device_errors, observed_at=NOW).faults[0]

    assert (heat_source_fault.component_type, heat_source_fault.component_id) == (
        "heat_source",
        "hs7",
    )
    assert (device_fault.component_type, device_fault.component_id) == (
        "device",
        "device2",
    )
    assert parse_fault_resource(Resource(path="/system/brand")).faults == ()
    assert (
        parse_fault_resource(Resource(path="/heatSources/hs7/failurelist")).faults == ()
    )
    assert parse_fault_resource(Resource(path="/notifications")).faults == ()
    scalar = Resource(path="/heatSources/hs7/activefailure", value=6249, has_value=True)
    assert parse_fault_resource(scalar, observed_at=NOW).faults[0].code == "6249"


def test_inactive_device_error_rows_are_no_faults() -> None:
    """Device error rows marked inactive (documented shape) are not counted."""
    rows = Resource(
        path="/devices/device2/errors",
        values=(
            {"type": "eTRVBatteryLow", "occurrenceId": 1, "value": "inactive"},
            {"type": "eTRVValveBlocked", "occurrenceId": 2, "value": " Inactive "},
            {"type": "eTRVCommunication", "occurrenceId": 3, "value": "active"},
        ),
        has_values=True,
    )
    parsed = parse_fault_resource(rows, observed_at=NOW)

    assert parsed.invalid_entries == 0
    assert len(parsed.faults) == 1
    assert parsed.faults[0].component_id == "device2"
    # The error is named by its type, not by its state.
    assert parsed.faults[0].code == "eTRVCommunication"
    # The same marker outside a device error list keeps its existing meaning.
    other = Resource(
        path="/heatSources/hs7/activefailure",
        value={"ccd": "HS", "value": "inactive"},
        has_value=True,
    )
    assert len(parse_fault_resource(other, observed_at=NOW).faults) == 1


def test_unknown_summaries_and_numeric_timestamps() -> None:
    seconds = int(datetime(2026, 8, 18, 23, 58, tzinfo=UTC).timestamp())
    parsed = parse_fault_resource(
        _notifications(
            {"ccd": "X1", "t": seconds},
            {"ccd": "X2", "t": seconds * 1000},
            {"ccd": {}, "fc": "INFO"},
        ),
        observed_at=NOW,
    )

    assert parsed.faults[0].occurred_at == parsed.faults[1].occurred_at
    # U-02: without a class a warning that says so.
    assert fault_summary(parsed.faults[0], "de") == (
        "Warnung, Klasse unbekannt (Code X1)"
    )
    assert fault_summary(parsed.faults[0], "en") == ("Warning, class unknown (code X1)")
    # SYSTEM-06: information without a code is named by its severity.
    no_code = parsed.faults[2]
    assert fault_summary(no_code, "de") == "Information"
    assert fault_summary(no_code, None) == "Information"
    # S-23: a room controller entry without a display level is information.
    unknown = parse_fault_resource(
        _notifications({"occurrenceId": "o1"}), observed_at=NOW, room_controller=True
    ).faults[0]
    assert fault_summary(unknown, "de") == "Information"
    assert fault_summary(unknown, None) == "Information"
    unknown = parse_fault_resource(
        _notifications({"occurrenceId": "o1", "dlv": 8}),
        observed_at=NOW,
        room_controller=True,
    ).faults[0]
    assert fault_summary(unknown, "de") == "Unbekannte Störung"
    assert fault_summary(unknown, None) == "Unknown fault"
    marked = parse_fault_resource(
        _notifications({"occurrenceId": "o1"}), observed_at=NOW
    ).faults[0]
    assert fault_summary(marked, "de") == "Warnung, Klasse unbekannt"
    assert fault_summary(marked, None) == "Warning, class unknown"
    assert fault_severity_label(FaultSeverity.WARNING, "de") == "Warnung"
    assert fault_severity_label(FaultSeverity.CRITICAL, "en") == "Critical fault"
    assert no_active_faults_label("de") == "Keine aktiven Störungen"
    assert no_active_faults_label("en") == "No active faults"

    known = parse_fault_resource(
        _notifications({"ccd": 1000, "dcd": "a11", "fc": "12"}),
        observed_at=NOW,
    ).faults[0]
    assert fault_summary(known, "en") == "System configuration not confirmed"


def test_candidate_discovery_accepts_direct_device_paths_and_skips_noise() -> None:
    resources = {
        "/devices/device9": Resource(path="/devices/device9"),
        "/devices/..": Resource(path="/devices/.."),
        "/devices/list": Resource(
            path="/devices/list",
            values=(
                "ignored",
                {"id": "device8"},
                {"device": "device10"},
                {"deviceId": ".."},
            ),
        ),
        "/heatSources/emon": Resource(path="/heatSources/emon"),
    }

    candidates = fault_resource_candidates(resources)

    assert "/devices/device8/errors" in candidates
    assert "/devices/device9/errors" in candidates
    assert "/devices/device10/errors" in candidates
    assert not any("emon" in item for item in candidates)

    value_list = {
        "/devices/list": Resource(
            path="/devices/list",
            value=[{"deviceId": "device11"}],
            has_value=True,
        )
    }
    assert "/devices/device11/errors" in fault_resource_candidates(value_list)


async def test_tracker_restores_a_valid_fault_and_ignores_invalid_storage(
    hass: HomeAssistant,
) -> None:
    source = FaultTracker(hass, "source", "gateway")
    active = _notifications(
        {
            "ccd": 1038,
            "dcd": "A11",
            "fc": "BLOCKING",
            "t": "2026-08-18T23:59:00Z",
        }
    )
    source.process_resources({active.path: active}, observed_at=NOW)
    stored = source._serialize()
    serialized = stored["active"][0]

    assert "component_id" not in serialized
    assert "occurrence_id" not in serialized
    assert "origin_raw" not in serialized
    assert "source_resources" not in serialized

    restored = FaultTracker(hass, "restored", "gateway")
    restored._store.async_load = AsyncMock(
        return_value={"active": [None, {"severity": "bad"}, *stored["active"]]}
    )
    await restored.async_load()

    assert len(restored.active) == 1
    assert restored.active[0].subcode == "A11"
    assert restored.active[0].occurred_at == datetime(2026, 8, 18, 23, 59, tzinfo=UTC)
    assert restored.active[0].component_id is None
    assert restored.active[0].source_resources == ()
    invalid = FaultTracker(hass, "invalid", "gateway")
    invalid._store.async_load = AsyncMock(return_value={"active": "wrong"})
    await invalid.async_load()
    assert invalid.active == ()


def test_listener_removal_and_capability_result_categories(
    hass: HomeAssistant,
) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    received = []
    remove = tracker.async_add_listener(received.append)
    remove()
    success = _notifications()
    tracker.record_results(
        (
            BatchItemResult("gateway", "/system/brand", 200),
            BatchItemResult("gateway", "/notifications", 200, resource=success),
            BatchItemResult("gateway", "/notifications", 403),
            BatchItemResult("gateway", "/notifications", None),
        )
    )

    assert tracker.has_supported_source
    assert tracker.highest_severity is None
    assert tracker.diagnostics()["resource_results"] == {"/notifications": "error"}


def test_listener_failure_cannot_block_fault_tracking(hass: HomeAssistant) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    empty = _notifications()
    active = _notifications({"ccd": 6249, "fc": "12"})
    tracker.process_resources({empty.path: empty}, observed_at=NOW)
    received = []

    def broken_listener(event: object) -> None:
        raise RuntimeError("test listener failure")

    tracker.async_add_listener(broken_listener)
    tracker.async_add_listener(received.append)

    appeared = tracker.process_resources({active.path: active}, observed_at=NOW)

    assert received == list(appeared)
    assert len(tracker.active_faults) == 1


def test_existing_fault_is_refreshed_without_duplicate_event(
    hass: HomeAssistant,
) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    active = _notifications({"ccd": 6249, "fc": "12"})
    tracker.process_resources({active.path: active}, observed_at=NOW)

    assert (
        tracker.process_resources(
            {active.path: active}, observed_at=NOW.replace(minute=3)
        )
        == ()
    )
    assert tracker.active[0].first_seen_at == NOW
    assert tracker.active[0].last_seen_at == NOW.replace(minute=3)


# ------------------------------------------- P01.1: classes per app family

HOMECOM_FAMILIES = [
    FaultFamily.HOMECOM,
    FaultFamily.ICOM,
    FaultFamily.WATER_HEATER,
    FaultFamily.WATER_SOFTENER,
]


@pytest.mark.parametrize("family", HOMECOM_FAMILIES)
@pytest.mark.parametrize("level", [{"dlv": "8"}, {"dlv": "4"}, {"dlv": 0}, {}])
@pytest.mark.parametrize(
    ("fc", "pointt_class", "severity"),
    [
        ("1", "locking", FaultSeverity.FAULT),
        (6, "locking", FaultSeverity.FAULT),
        ("7", "blocking", FaultSeverity.FAULT),
        ("12", "blocking", FaultSeverity.FAULT),
        ("12.0", "blocking", FaultSeverity.FAULT),
        ("13", "warning", FaultSeverity.WARNING),
        ("15", "warning", FaultSeverity.WARNING),
        ("16", "warning", FaultSeverity.WARNING),
        ("17", "maintenance", FaultSeverity.MAINTENANCE),
        ("19", "maintenance", FaultSeverity.MAINTENANCE),
        (20, "maintenance", FaultSeverity.MAINTENANCE),
        # R-33: class 21 and above is a general message, a warning.
        ("21", "generic_error", FaultSeverity.WARNING),
        ("21.0", "generic_error", FaultSeverity.WARNING),
        (250, "generic_error", FaultSeverity.WARNING),
    ],
)
def test_numeric_classes_of_the_homecom_family(
    family, level, fc, pointt_class, severity
) -> None:
    """Every gateway but a room controller, at every display level."""
    (fault,) = parse_fault_resource(
        _notifications({"ccd": "4711", "fc": fc, **level}),
        observed_at=NOW,
        family=family,
    ).faults
    assert (fault.pointt_class, fault.severity) == (pointt_class, severity)
    assert not fault.class_unknown
    assert fault.family is family


@pytest.mark.parametrize("family", HOMECOM_FAMILIES)
@pytest.mark.parametrize(
    "item",
    [{}, {"fc": "0"}, {"fc": "-3"}, {"fc": "abc"}, {"fc": 0}, {"fc": "4.5"}],
)
def test_an_unusable_class_is_a_marked_warning(family, item) -> None:
    """U-02: shown and counted as a warning, never as a fault."""
    for level in ({"dlv": "8"}, {"dlv": "4"}, {}):
        (fault,) = parse_fault_resource(
            _notifications({"ccd": "4711", **item, **level}),
            observed_at=NOW,
            family=family,
        ).faults
        assert fault.severity is FaultSeverity.WARNING
        assert fault.class_unknown
        assert fault.pointt_class is None


@pytest.mark.parametrize("item", [{}, {"fc": "-3"}, {"fc": "abc"}])
def test_a_room_controller_reads_an_unusable_class_at_level_8_as_a_fault(
    item,
) -> None:
    """S-23: like the controller app (a missing class is a minor fault)."""
    (fault,) = parse_fault_resource(
        _notifications({"ccd": "4711", "dlv": "8", **item}),
        observed_at=NOW,
        family=FaultFamily.ROOM_CONTROLLER,
    ).faults
    assert fault.severity is FaultSeverity.FAULT
    assert not fault.class_unknown
    (below,) = parse_fault_resource(
        _notifications({"ccd": "4711", "dlv": "4", **item}),
        observed_at=NOW,
        family=FaultFamily.ROOM_CONTROLLER,
    ).faults
    assert below.severity is FaultSeverity.INFO


@pytest.mark.parametrize(
    ("gateway", "family"),
    [
        (Gateway("g", device_type="K40"), FaultFamily.HOMECOM),
        (Gateway("g", device_type="k30"), FaultFamily.HOMECOM),
        (Gateway("g", device_type=" ICOM "), FaultFamily.ICOM),
        (Gateway("g", device_type="rrc2"), FaultFamily.ROOM_CONTROLLER),
        (Gateway("g", device_type="wddw2"), FaultFamily.WATER_HEATER),
        (Gateway("g", device_type="rac"), FaultFamily.AIR_CONDITIONER),
        (Gateway("g", device_type="watersoftener"), FaultFamily.WATER_SOFTENER),
        (Gateway("g", model="Logawater WE500"), FaultFamily.WATER_SOFTENER),
        (Gateway("g"), FaultFamily.HOMECOM),
        (None, FaultFamily.HOMECOM),
    ],
)
def test_the_family_of_a_gateway(gateway, family) -> None:
    assert fault_family(gateway) is family


def test_the_tracker_reads_by_its_family_and_a_learnt_room_controller(
    hass: HomeAssistant,
) -> None:
    tracker = FaultTracker(hass, "entry", "gateway", FaultFamily.ICOM)
    item = {"ccd": "4711", "fc": "19", "dlv": "8"}
    tracker.process_resources({"/notifications": _notifications(item)})
    (fault,) = tracker.active
    assert fault.severity is FaultSeverity.MAINTENANCE
    assert fault.family is FaultFamily.ICOM
    assert not tracker.active_faults
    # A room controller learnt from the readings reads its own way.
    tracker.room_controller = True
    tracker.process_resources({"/notifications": _notifications(item)})
    (fault,) = tracker.active
    assert fault.severity is FaultSeverity.FAULT
    assert fault.family is FaultFamily.ROOM_CONTROLLER
    assert FaultTracker(
        hass, "entry", "gateway", FaultFamily.ROOM_CONTROLLER
    ).room_controller


async def test_a_stored_notification_is_read_anew_without_an_event(
    hass: HomeAssistant, hass_storage
) -> None:
    """P01.1: a notification stored by 0.9.3-beta.6 as an unknown fault takes
    its new class with the first complete read; same identity, no event."""
    item = {"ccd": "4711", "fc": "15", "dlv": "8"}
    (parsed,) = parse_fault_resource(_notifications(item), observed_at=NOW).faults
    stored = _serialize_fault(
        replace(parsed, severity=FaultSeverity.UNKNOWN, pointt_class=None)
    )
    del stored["family"]  # as beta.6 stored it
    key = fault_store_key("entry", "gateway")
    hass_storage[key] = {
        "version": 1,
        "minor_version": 1,
        "key": key,
        "data": {
            "active": [stored],
            "required_source_keys": [_source_key("/notifications")],
            "unverified_faults": [],
        },
    }
    tracker = FaultTracker(hass, "entry", "gateway")
    await tracker.async_load()
    (restored,) = tracker.active_faults
    assert restored.severity is FaultSeverity.UNKNOWN
    observed: list = []
    tracker.async_add_event_observer(observed.append)
    events = tracker.process_resources(
        {"/notifications": _notifications(item)}, observed_at=NOW
    )
    assert events == () and observed == []
    (fault,) = tracker.active
    assert fault.fingerprint == restored.fingerprint
    assert fault.severity is FaultSeverity.WARNING
    assert fault.first_seen_at == restored.first_seen_at
    assert not tracker.active_faults


# --------------------------------- P01.2: history entries and display levels

ACT_CASES = [
    # (family, act item, history, unknown_act)
    *(
        (FaultFamily.ICOM, act, history, None)
        for act, history in (
            ({"act": "A"}, False),
            ({"act": " A "}, False),
            ({"act": "H"}, True),
            ({"act": "X"}, True),
            ({"act": "a"}, True),
            ({"act": 7}, True),
            ({}, False),
            ({"act": None}, False),
        )
    ),
    *(
        (family, act, history, unknown)
        for family in (
            FaultFamily.HOMECOM,
            FaultFamily.WATER_SOFTENER,
            FaultFamily.WATER_HEATER,
        )
        for act, history, unknown in (
            ({"act": "A"}, False, None),
            ({"act": "H"}, True, None),
            ({"act": " H "}, True, None),
            ({}, False, None),
            ({"act": "X"}, False, "X"),
            ({"act": "a"}, False, "a"),
            ({"act": 7}, False, "7"),
            ({"act": {"x": 1}}, False, "other"),
            ({"act": ["A"]}, False, "other"),
            ({"act": ""}, False, "other"),
            ({"act": "far too long a flag"}, False, "other"),
        )
    ),
    *(
        (FaultFamily.ROOM_CONTROLLER, act, False, None)
        for act in ({"act": "H"}, {"act": "X"}, {"act": "A"}, {})
    ),
]


@pytest.mark.parametrize(("family", "act", "history", "unknown_act"), ACT_CASES)
def test_the_activity_flag_per_family(family, act, history, unknown_act) -> None:
    (fault,) = parse_fault_resource(
        _notifications({"ccd": "4711", "fc": "3", "dlv": "8", **act}),
        observed_at=NOW,
        family=family,
    ).faults
    assert fault.history is history
    assert fault.unknown_act == unknown_act


def test_an_explicitly_inactive_entry_is_still_left_out() -> None:
    parsed = parse_fault_resource(
        _notifications({"ccd": "4711", "fc": "3", "act": "H", "active": False}),
        observed_at=NOW,
        family=FaultFamily.ICOM,
    )
    assert parsed.faults == ()


@pytest.mark.parametrize(
    ("item", "level"),
    [
        ({"dlv": "8"}, "user"),
        ({"dlv": 4}, "installer"),
        ({"dlv": "2"}, "expert"),
        ({"dlv": "0"}, "hidden"),
        ({}, "unknown"),
        ({"dlv": "7"}, "unknown"),
        ({"dlv": "x"}, "unknown"),
    ],
)
def test_the_display_level_by_name(item, level) -> None:
    (fault,) = parse_fault_resource(
        _notifications({"ccd": "4711", "fc": "3", **item}), observed_at=NOW
    ).faults
    assert fault.display_level == level


def _cycle(tracker: FaultTracker, *items: object, minute: int = 0):
    resource = _notifications(*items)
    return tracker.process_resources(
        {resource.path: resource},
        observed_at=NOW.replace(minute=NOW.minute + minute),
    )


async def test_history_entries_are_listed_but_not_active(
    hass: HomeAssistant, hass_storage
) -> None:
    """A history entry seen first raises no event; a current entry that
    becomes history ends once; one that is current again appears again."""
    current = {"ccd": "4711", "fc": "3", "dlv": "8", "act": "A"}
    old = {"ccd": "4712", "fc": "3", "dlv": "8", "act": "H"}
    tracker2 = FaultTracker(hass, "entry", "gateway", FaultFamily.ICOM)
    assert _cycle(tracker2) == ()
    events = _cycle(tracker2, current, old, minute=1)
    assert [(event.event_type, event.fault.code) for event in events] == [
        (FaultEventType.APPEARED, "4711")
    ]
    assert [item.code for item in tracker2.active] == ["4711"]
    assert [item.code for item in tracker2.history] == ["4712"]
    assert [item.code for item in tracker2.listed] == ["4711", "4712"]
    assert [item.code for item in tracker2.active_faults] == ["4711"]
    assert tracker2.diagnostics()["history"] == 1
    assert tracker2.diagnostics()["active_notifications"] == 1
    # The current entry becomes history: one resolved event, same identity.
    (ended,) = _cycle(tracker2, {**current, "act": "H"}, old, minute=2)
    assert ended.event_type is FaultEventType.RESOLVED
    assert ended.fault.code == "4711" and ended.fault.history
    assert not tracker2.active
    assert _cycle(tracker2, {**current, "act": "H"}, old, minute=3) == ()
    # Current again: it appears again.
    (again,) = _cycle(tracker2, current, old, minute=4)
    assert again.event_type is FaultEventType.APPEARED
    # A history entry that leaves the list ends without an event.
    assert _cycle(tracker2, current, minute=5) == ()
    assert _cycle(tracker2, current, minute=6) == ()
    assert [item.code for item in tracker2.listed] == ["4711"]
    await tracker2.async_close()


async def test_history_flags_survive_a_restart(
    hass: HomeAssistant, hass_storage
) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    _cycle(tracker)
    _cycle(
        tracker,
        {"ccd": "4711", "fc": "3", "dlv": "4", "act": "H"},
        {"ccd": "4712", "fc": "3", "dlv": "8", "act": "X"},
        minute=1,
    )
    await tracker.async_flush()
    restarted = FaultTracker(hass, "entry", "gateway")
    await restarted.async_load()
    (history,) = restarted.history
    assert history.code == "4711" and history.display_level == "installer"
    (current,) = restarted.active
    assert current.unknown_act == "X" and current.display_level == "user"
    # An entry stored by 0.9.3-beta.6 has none of these fields: current.
    stored = hass_storage[restarted._store.key]["data"]["active"]
    for item in stored:
        for key in ("history", "unknown_act", "display_level", "family"):
            item.pop(key, None)
    older = FaultTracker(hass, "entry", "gateway")
    await older.async_load()
    assert len(older.active) == 2 and not older.history
    assert {item.display_level for item in older.active} == {"unknown"}


# --------------------------------------- P01.3, P01.4, P01.6: own summaries


def _one(item: dict, family: FaultFamily = FaultFamily.HOMECOM):
    (fault,) = parse_fault_resource(
        _notifications(item), observed_at=NOW, family=family
    ).faults
    return fault


SAFETY_EN = (
    "Critical safety fault of the heat pump: leave the installation room, do "
    "not switch electrical devices there, keep vents clear and call a "
    "qualified installer at once"
)


@pytest.mark.parametrize("family", list(FaultFamily))
@pytest.mark.parametrize(
    "fc", [{}, {"fc": "3"}, {"fc": 15}, {"fc": "19"}, {"fc": "25"}]
)
@pytest.mark.parametrize("dlv", [{"dlv": "8"}, {"dlv": 4}, {}])
@pytest.mark.parametrize("ccd", ["5061", 5061, " 5061 "])
def test_5061_is_always_critical(family, fc, dlv, ccd) -> None:
    fault = _one({"ccd": ccd, **fc, **dlv}, family)
    assert fault.severity is FaultSeverity.CRITICAL
    assert fault.pointt_class == "fatal"
    assert not fault.class_unknown
    assert fault_summary(fault, "en") == SAFETY_EN
    assert fault_summary(fault, "de").startswith("Kritische Sicherheitsstörung")
    # U-06: the summary keeps the link to the code search.
    assert fault_code_search_url(fault) == FAULT_CODE_SEARCH_URL


@pytest.mark.parametrize("ccd", ["50610", "5062", "506"])
def test_only_5061_is_the_safety_fault(ccd) -> None:
    fault = _one({"ccd": ccd, "fc": "15"})
    assert fault.severity is FaultSeverity.WARNING
    assert fault_summary(fault, "en") != SAFETY_EN


@pytest.mark.parametrize("family", [FaultFamily.HOMECOM, FaultFamily.ICOM])
@pytest.mark.parametrize("code", sorted(fault_texts.ORIGIN_8))
def test_heat_pump_codes_of_origin_8(family, code) -> None:
    texts = fault_texts.ORIGIN_8[code]
    fault = _one({"ccd": code, "orig": "8", "fc": "12"}, family)
    assert fault_summary(fault, "en") == texts["en"]
    assert fault_summary(fault, "de") == texts["de"]
    assert fault_code_search_url(fault) == FAULT_CODE_SEARCH_URL
    assert fault.severity is FaultSeverity.FAULT  # the class decides
    # Another origin, or a room controller, water heater or softener: none.
    for item, other in (
        ({"orig": "9"}, family),
        ({}, family),
        ({"orig": "8"}, FaultFamily.ROOM_CONTROLLER),
        ({"orig": "8"}, FaultFamily.WATER_HEATER),
        ({"orig": "8"}, FaultFamily.WATER_SOFTENER),
    ):
        unrelated = _one({"ccd": code, "fc": "12", **item}, other)
        assert fault_summary(unrelated, "en") != texts["en"]


@pytest.mark.parametrize("code", sorted(fault_texts.ROOM_CONTROLLER))
def test_room_controller_codes(code) -> None:
    texts = fault_texts.ROOM_CONTROLLER[code]
    fault = _one(
        {"ccd": code, "dcd": "H01", "fc": "4", "dlv": "8"},
        FaultFamily.ROOM_CONTROLLER,
    )
    hint = code != "5489"
    assert fault_summary(fault, "en") == (
        f"{texts['en']}; contact a qualified installer if needed"
        if hint
        else texts["en"]
    )
    assert fault_summary(fault, "de") == (
        f"{texts['de']}; ggf. Fachbetrieb hinzuziehen" if hint else texts["de"]
    )
    assert fault_code_search_url(fault) == FAULT_CODE_SEARCH_URL
    # The same code on a K40, or as a radio device code: none.
    k40 = _one({"ccd": code, "fc": "4"})
    assert texts["en"] not in fault_summary(k40, "en")
    radio = _one(
        {"ccd": code, "dcd": "A84", "fc": "4", "dlv": "8"},
        FaultFamily.ROOM_CONTROLLER,
    )
    assert texts["en"] not in fault_summary(radio, "en")


@pytest.mark.parametrize("family", [FaultFamily.HOMECOM, FaultFamily.ICOM])
@pytest.mark.parametrize(
    ("code", "start"),
    [
        (1300, "Single-room control: thermostat or repeater"),
        (1304, "Single-room control: thermostat or repeater"),
        (1311, "Single-room control: no thermostat"),
        (1324, "Single-room control: heat pump stopped"),
        (1331, "Single-room control: flow temperature"),
        (1344, "Single-room control: set room temperature"),
        (1351, "Single-room control: thermostat battery"),
        (1354, "Single-room control: thermostat battery"),
    ],
)
@pytest.mark.parametrize("fc", ["3", "15", "21", None])
def test_single_room_groups_are_warnings_with_a_summary(
    family, code, start, fc
) -> None:
    """U-04: a warning with a summary whatever the class."""
    fault = _one({"ccd": code, **({"fc": fc} if fc else {})}, family)
    assert fault.severity is FaultSeverity.WARNING
    assert fault_summary(fault, "en").startswith(start)
    assert fault_summary(fault, "de").startswith("Einzelraumregelung: ")
    assert fault_code_search_url(fault) == FAULT_CODE_SEARCH_URL


@pytest.mark.parametrize("code", [1305, 1310, 1315, 1320, 1325, 1335, 1345, 1350])
@pytest.mark.parametrize("fc", ["3", "15", "21", None])
def test_codes_between_the_single_room_groups_are_warnings_on_a_k40(code, fc) -> None:
    """S-32: on the HomeCom family the whole range 1300-1354 is a warning;
    a code between the groups has a summary without a text of its own."""
    fault = _one({"ccd": code, **({"fc": fc} if fc else {})})
    assert fault.severity is FaultSeverity.WARNING
    assert fault_summary(fault, "en") == f"Single-room control: message (code {code})"
    assert fault_summary(fault, "de") == f"Einzelraumregelung: Meldung (Code {code})"
    assert fault_summary(fault, "cs").endswith(f"{code})")
    assert fault_summary(fault, "cs") != fault_summary(fault, "en")


@pytest.mark.parametrize("code", [1305, 1310, 1315, 1325, 1345])
def test_codes_between_the_single_room_groups_keep_their_class_on_icom(code) -> None:
    fault = _one({"ccd": code, "fc": "3"}, FaultFamily.ICOM)
    assert fault.severity is FaultSeverity.FAULT
    assert fault_summary(fault, "en") == f"Unknown fault (code {code})"


@pytest.mark.parametrize("code", [1299, 1355, 13050])
@pytest.mark.parametrize("family", [FaultFamily.HOMECOM, FaultFamily.ICOM])
def test_codes_outside_the_single_room_range_keep_their_class(code, family) -> None:
    fault = _one({"ccd": code, "fc": "3"}, family)
    assert fault.severity is FaultSeverity.FAULT
    assert fault_summary(fault, "en") == f"Unknown fault (code {code})"


def test_single_room_groups_only_on_heating_gateways() -> None:
    for family in (FaultFamily.ROOM_CONTROLLER, FaultFamily.WATER_HEATER):
        for code in (1351, 1310):
            fault = _one({"ccd": code, "fc": "3", "dlv": "8"}, family)
            assert fault.severity is FaultSeverity.FAULT
            assert "Single-room" not in fault_summary(fault, "en")


@pytest.mark.parametrize("display", sorted(fault_texts.WATER_SOFTENER))
def test_water_softener_codes(display) -> None:
    texts = fault_texts.WATER_SOFTENER[display]
    fault = _one(
        {"ccd": "100", "dcd": display.lower(), "fc": "18"}, FaultFamily.WATER_SOFTENER
    )
    assert fault_summary(fault, "en") == texts["en"]
    assert fault_summary(fault, "de") == texts["de"]
    assert fault_code_search_url(fault) == FAULT_CODE_SEARCH_URL
    # The same display code on a K40 or a water heater: not this text.
    for family in (FaultFamily.HOMECOM, FaultFamily.WATER_HEATER):
        other = _one({"ccd": "100", "dcd": display, "fc": "18"}, family)
        assert fault_summary(other, "en") != texts["en"]


def test_an_unknown_softener_code_keeps_the_generic_text() -> None:
    fault = _one({"ccd": "100", "dcd": "W006", "fc": "3"}, FaultFamily.WATER_SOFTENER)
    assert fault_summary(fault, "en") == "Unknown fault (code 100)"
    assert fault_code_search_url(fault) == FAULT_CODE_SEARCH_URL


@pytest.mark.parametrize("display", sorted(fault_texts.WATER_HEATER))
def test_water_heater_codes(display) -> None:
    texts = fault_texts.WATER_HEATER[display]
    fault = _one(
        {"ccd": "200", "dcd": f" {display} ", "fc": "3"}, FaultFamily.WATER_HEATER
    )
    assert fault_summary(fault, "en") == texts["en"]
    assert fault_code_search_url(fault) == FAULT_CODE_SEARCH_URL
    for family in (FaultFamily.HOMECOM, FaultFamily.WATER_SOFTENER):
        other = _one({"ccd": "200", "dcd": display, "fc": "3"}, family)
        assert fault_summary(other, "en") != texts["en"]


@pytest.mark.parametrize("display", ["E1", "E2", "E3", "E4", "A1", "A7", "EC", "F7"])
def test_water_heater_codes_of_several_meanings_have_none(display) -> None:
    fault = _one({"ccd": "200", "dcd": display, "fc": "3"}, FaultFamily.WATER_HEATER)
    assert fault_summary(fault, "en") == "Unknown fault (code 200)"


def test_the_earlier_summaries_keep_no_link() -> None:
    fault = _one({"ccd": "6249", "fc": "12", "orig": "8"})
    assert fault_code_search_url(fault) is None


async def test_the_origin_survives_a_restart(hass: HomeAssistant, hass_storage) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    _cycle(tracker, {"ccd": "5059", "orig": "8", "fc": "3"})
    await tracker.async_flush()
    restarted = FaultTracker(hass, "entry", "gateway")
    await restarted.async_load()
    (fault,) = restarted.active
    assert fault_summary(fault, "en") == fault_texts.ORIGIN_8["5059"]["en"]


def test_an_entry_current_in_one_source_stays_current(hass: HomeAssistant) -> None:
    """P01.2: the same incident from two sources is history only when both
    report it as history."""
    tracker = FaultTracker(hass, "entry", "gateway")
    item = {"occurrenceId": "o1", "ccd": "4711", "fc": "3"}
    failure = "/heatSources/hs1/activefailure"
    tracker.process_resources(
        {
            "/notifications": _notifications({**item, "act": "H"}),
            failure: Resource(path=failure, values=(item,), has_values=True),
        },
        observed_at=NOW,
    )
    (fault,) = tracker.listed
    assert not fault.history
    assert tracker.active_faults == (fault,)


async def test_the_coordinator_reads_by_the_family_of_its_gateway(
    hass: HomeAssistant,
) -> None:
    from custom_components.bosch_buderus_heating.const import DOMAIN
    from custom_components.bosch_buderus_heating.coordinator import (
        BoschBuderusDataUpdateCoordinator,
    )
    from tests.ha_test_helpers import MockConfigEntry

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass, AsyncMock(), Gateway("gateway-one", device_type="icom"), entry
    )
    assert coordinator.faults.family is FaultFamily.ICOM
    coordinator.faults.process_resources(
        {"/notifications": _notifications({"ccd": "1", "fc": "3", "act": "X"})}
    )
    assert coordinator.faults.history and not coordinator.faults.active
    await coordinator.async_shutdown()


# ------------------------------------- P17b (P17.2 c): the CAN summary alarm

_ALARM = "/systemStates/summaryAlarm"


def _alarm(value: object) -> Resource:
    return Resource(path=_ALARM, value=value, has_value=True)


def test_only_an_exact_on_of_the_summary_alarm_is_one_fault() -> None:
    (fault,) = parse_fault_resource(_alarm("ON"), observed_at=NOW).faults
    assert (fault.code, fault.subcode) == (None, None)
    assert fault.severity is FaultSeverity.FAULT
    assert fault.component_type == "summary_alarm"
    assert fault.family is FaultFamily.ICOM
    assert fault.source_resources == (_ALARM,)
    assert fault_summary(fault, "de") == (
        "Sammelalarm der Anlage: die Details zeigt das Display des Reglers"
    )
    assert fault_summary(fault, None) == (
        "Summary alarm of the system: the details are on the controller's display"
    )
    for value in ("on", "On", "OFF", "", " ON", None, 1, True):
        assert parse_fault_resource(_alarm(value), observed_at=NOW).faults == ()
    assert parse_fault_resource(Resource(path=_ALARM), observed_at=NOW).faults == ()


def _bus(value: str) -> dict[str, Resource]:
    return {"/system/bus": Resource("/system/bus", value=value, has_value=True)}


@pytest.mark.parametrize(
    ("device_type", "bus", "read"),
    [
        ("icom", "CAN", True),
        ("icom", "can", True),
        ("icom", "EMS2_0", False),
        ("icom", "EMS1_0", False),
        ("k40", "CAN", False),
        (None, "CAN", False),
    ],
)
def test_the_summary_alarm_is_read_on_an_icom_can_system_only(
    device_type: str | None, bus: str, read: bool
) -> None:
    candidates = fault_resource_candidates(_bus(bus), device_type=device_type)
    assert (_ALARM in candidates) is read
    assert "/notifications" in candidates
    assert _ALARM not in fault_resource_candidates({}, device_type="icom")


def test_the_summary_alarm_ends_after_two_readings_without_it(
    hass: HomeAssistant,
) -> None:
    tracker = FaultTracker(hass, "entry", "gateway")
    tracker.process_resources({_ALARM: _alarm("ON")}, observed_at=NOW)
    assert len(tracker.active_faults) == 1
    tracker.process_resources(
        {_ALARM: _alarm("OFF")}, observed_at=NOW.replace(minute=3)
    )
    assert len(tracker.active_faults) == 1
    resolved = tracker.process_resources(
        {_ALARM: _alarm("OFF")}, observed_at=NOW.replace(minute=4)
    )
    assert [item.event_type for item in resolved] == [FaultEventType.RESOLVED]
    assert tracker.active_faults == ()


# RV-OA-LL round 19: the described paths of a wave (X150) beside the list of
# the faults; a wave needs at least three of them answering 404.
_WAVE_PATHS = (
    "/heatSources/actualSupplyTemperature",
    "/heatingCircuits/hc1/roomTemperature",
    "/system/sensors/temperatures/outdoor_t1",
)


async def _loaded(hass: HomeAssistant, stored: object = None) -> FaultTracker:
    """A tracker of the gateway with a validity limit of an hour, loaded
    from ``stored``."""
    tracker = FaultTracker(hass, "entry", "gateway")
    tracker.state_limit = lambda _at: timedelta(hours=1)
    tracker._store.async_load = AsyncMock(return_value=stored)
    tracker._store.async_save = AsyncMock()
    await tracker.async_load()
    return tracker


async def _confirmed(hass: HomeAssistant) -> FaultTracker:
    """A loaded tracker that confirmed one fault of the list of the faults
    now."""
    tracker = await _loaded(hass)
    active = _notifications({"ccd": "6249", "fc": "12"})
    tracker.process_resources({active.path: active}, observed_at=datetime.now(UTC))
    assert len(tracker.active_faults) == 1
    return tracker


@pytest.mark.parametrize("ended", [False, True])
async def test_oa_ll_s40_an_ended_fault_state_goes_to_no_next_source(
    hass: HomeAssistant, ended: bool
) -> None:
    """OA-LL-S40 (RV-OA-LL round 19 H-4, 0f Nr. 27, P2, P4): a hand-over
    passes the confirmed state of the faults to the next source of the
    gateway, which holds it within its validity (round 18 F-1). A state an
    explicit answer ended (a 404 of the list of the faults) is not handed
    over: the next source holds nothing and shows no state until its own
    read of the faults. Neither does a source after a new start of Home
    Assistant (P47, test_p86_icom_handover_outage): the stored baseline
    carries no held state."""
    source = await _confirmed(hass)
    if ended:
        source.record_results(
            (BatchItemResult("gateway", "/notifications", 404),),
            observed_at=datetime.now(UTC),
        )
        assert not source.held
    await source.async_hand_over()
    stored = source._serialize()
    taking = await _loaded(hass, stored)
    assert taking.held is not ended
    assert taking.has_supported_source is not ended
    # A new start: the same baseline, no hand-over in this run.
    assert not (await _loaded(hass, stored)).held


@pytest.mark.parametrize("data", [False, True])
async def test_oa_ll_s41_a_404_of_the_faults_in_a_wave_is_no_answer(
    hass: HomeAssistant, data: bool
) -> None:
    """OA-LL-S41 (RV-OA-LL round 19 (a), X150, P4, P8): a 404 of the list of
    the faults together with 404 for at least three described paths and no
    data in the whole read is a wave (the rule of ``without_waves``): it
    is no answer, the confirmed state stays held within its validity (the
    fault entities show it). With data in the same read the 404 is an
    explicit answer and ends the state as before."""
    tracker = await _confirmed(hass)
    described = {"/notifications", *_WAVE_PATHS}
    results = [
        BatchItemResult("gateway", path, 404)
        for path in ("/notifications", *_WAVE_PATHS)
    ]
    if data:
        outdoor = Resource(path="/system/sensors/temperatures/outdoor_t1", value=1.5)
        results[-1] = BatchItemResult("gateway", outdoor.path, 200, resource=outdoor)
    tracker.record_results(results, observed_at=datetime.now(UTC), held=described)
    assert tracker.held is not data
    assert len(tracker.active_faults) == 1


async def test_oa_ll_s43_a_confirmation_never_loaded_ends_with_the_state(
    hass: HomeAssistant,
) -> None:
    """OA-LL-S43 (RV-OA-LL round 20 A-1, M-RV20-1; P4): a hand-over whose
    taking source never loaded the baseline (its start failed, the source
    took the baseline back) left its confirmation for the next source. An
    explicit answer then ends the state; the next hand-over replaces that
    confirmation, so the source after it holds nothing."""
    owner = object()
    source = await _confirmed(hass)
    await source.async_hand_over(owner)
    await source.async_resume(owner)
    source.record_results(
        (BatchItemResult("gateway", "/notifications", 404),),
        observed_at=datetime.now(UTC),
    )
    assert not source.held
    await source.async_hand_over()
    taking = await _loaded(hass, source._serialize())
    assert not taking.held
    assert not taking.has_supported_source


async def test_oa_ll_s44_a_held_state_goes_on_along_a_chain_of_sources(
    hass: HomeAssistant,
) -> None:
    """OA-LL-S44 (RV-OA-LL round 20 A-1, M-RV20-2; 0f Nr. 27, K-4): a source
    that took a confirmed state over holds it (no read of its own yet) and
    hands over again before its first read of the faults: the state goes on
    to the next source, still within the validity of the first
    confirmation."""
    first = await _confirmed(hass)
    await first.async_hand_over()
    second = await _loaded(hass, first._serialize())
    assert second.held
    await second.async_hand_over()
    third = await _loaded(hass, second._serialize())
    assert third.held
    assert third.held_until() == second.held_until()
    assert third.has_supported_source


async def test_oa_ll_s45_a_404_of_the_faults_without_a_state_is_an_answer(
    hass: HomeAssistant,
) -> None:
    """OA-LL-S45 (RV-OA-LL round 20 A-1, M-RV20-3; X150, P4): the wave rule
    of the faults (S41) applies only while the tracker has a state to hold.
    A source without one takes the 404 of the list of the faults as the
    answer it is, also in a read that is a wave for the described paths."""
    tracker = await _loaded(hass)
    assert not tracker.has_known_state
    described = {"/notifications", *_WAVE_PATHS}
    tracker.record_results(
        [
            BatchItemResult("gateway", path, 404)
            for path in ("/notifications", *_WAVE_PATHS)
        ],
        observed_at=datetime.now(UTC),
        held=described,
    )
    assert tracker.diagnostics()["resource_results"]["/notifications"] == "404"
