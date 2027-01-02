"""ON-4: acceptance tests of the Open Web API at runtime (OA-ON-A T5 to
T8; AK-11, AK-60, AENDERUNGEN 0f Nr. 11).

Real cycles of the mode harness with the matrix plant of
tests/helpers/oa_on4_matrix.py (the source of the Open Web API switched on
for the test, Home Assistant's time on the test clock):

- OA-T-24 at runtime: a cloud change back to the app in a 429 pause of the
  Open Web API access leaves the pause behind, the app serves at once;
- the new read plan of the Open Web API on a change between O and OL
  (connection_runtime._rebuild_read_plan, reason LOCAL_READINGS_CHANGED);
- the failure cases OA-F-06, OA-F-15, OA-F-20, OA-F-22, OA-I-16 and OA-I-29
  (OA-F-21 is the substitute matrix, tests/test_oa_on4_substitute_matrix.py);
- the counters on a change from A to O: the same contract of type and unit
  in both clouds, the same value and unit at runtime, no jump.
"""

from __future__ import annotations

import itertools
import json
import logging
from collections.abc import Mapping
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final

import pytest
from homeassistant.const import (
    EVENT_HOMEASSISTANT_FINAL_WRITE,
    STATE_UNAVAILABLE,
    STATE_UNKNOWN,
)
from homeassistant.core import Event, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating import managed_open_web_api
from custom_components.bosch_buderus_heating.cloud_pauses import (
    GATE_SERVICE,
    cloud_pause_store,
    service_key,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import SnapshotSource
from custom_components.bosch_buderus_heating.discovery_inventory import (
    _INVENTORIES,
    RECOVERY_SCHEDULE,
)
from custom_components.bosch_buderus_heating.discovery_inventory import (
    discovery_inventory as inventory_of,
)
from custom_components.bosch_buderus_heating.open_web_api.discovery import (
    MAX_WAVE_RUNS,
    OpenWebApiDiscovery,
)
from custom_components.bosch_buderus_heating.open_web_api.provider import (
    OpenWebApiProvider,
)
from custom_components.bosch_buderus_heating.request_gate import Level, Purpose
from custom_components.bosch_buderus_heating.target_views import (
    LOCAL_READINGS_CHANGED,
)
from tests.helpers.mode_harness import GATEWAY_ID, ModeHarness, mode_harness
from tests.helpers.oa_on4_matrix import (
    PAIRED,
    PAIRED_ENTITY,
    PRESSURE,
    PRESSURE_ENTITY,
    SHOWN_LOCAL,
    STEP,
    MatrixLocal,
    Run,
    cloud_down,
    cloud_value,
    couple_gate_clock,
    main_interval,
    matrix_harness,
    plant_coordinator,
)
from tests.models.configuration_model import WEB
from tests.test_oa_on4_substitute_matrix import (
    LARGE_QUOTA,
    SETTLE_LIMIT,
    local_expiry,
    settled,
)

pytestmark = pytest.mark.usefixtures("socket_enabled")

FIXTURES: Final = Path(__file__).parent / "fixtures"
# The app's answers of a K40 plant (anonymised capture) and the examples of
# the Open Web API (k40-web profile of the published contract).
APP_CAPTURE: Final = FIXTURES / "contracts" / "captures" / "k40-cloud-2026-11-05.json"
OPEN_WEB_API_EXAMPLES: Final = FIXTURES / "open_web_api_examples.json"
# The readings of a main cycle of the Open Web API (FAST group of the plan).
MAIN_READINGS: Final = (
    "/dhwCircuits/dhw1/actualTemp",
    "/heatSources/returnTemperature",
    "/heatSources/systemPressure",
    "/heatSources/hs1/refrigerant/compressorElecPowerActual",
)
SETPOINT: Final = "number.heating_heating_circuit_1_manual_setpoint"
# OA-ON-4-S15: the counters lost in a change from the app (unique IDs without
# the gateway): the refused paths of the matrix plant.
MISSING_COUNTERS: Final = frozenset(
    {
        "heatSources:hs1:numberOfStarts:ch",
        "heatSources:hs1:numberOfStarts:cooling",
        "heatSources:hs1:numberOfStarts:dhw",
        "heatSources:hs1:numberOfStarts:total",
        "heatSources:emon:chConsumption:compressor",
        "heatSources:emon:chConsumption:eheater",
        "heatSources:emon:dhwConsumption:compressor",
        "heatSources:emon:dhwConsumption:eheater",
        "gateway:heating_electricity",
        "gateway:hot_water_electricity",
    }
)
NOTIFICATIONS: Final = "/notifications"
NOTIFICATION_ENTITIES: Final = (
    "event.heating_system_notifications",
    "binary_sensor.heating_system_fault",
    "sensor.heating_active_faults",
    "sensor.heating_active_notifications",
)
# A fault the integration cannot explain (it gets the link to the official
# code search).
FAULT: Final[dict[str, Any]] = {"ccd": 4711, "dcd": "Z1", "fc": "3"}
# The answers of a slow server (OA-F-15: 3 to 8 s).
SLOW: Final = 5.0
# Main readings at most their interval and 10 % old (AK-16).
AGE_TOLERANCE: Final = 1.1
# Counters both clouds answer, with the unit a unitless answer of the app
# stands for (energy in kWh, working time in seconds, starts without unit).
COUNTER_CONTRACT: Final = {
    "/heatSources/emon/chConsumption": "kWh",
    "/heatSources/emon/coolingConsumption": "kWh",
    "/heatSources/emon/dhwConsumption": "kWh",
    "/heatSources/emon/totalConsumption": "kWh",
    "/heatSources/numberOfStarts": None,
    "/heatSources/workingTime/totalSystem": "s",
    "/heatSources/hs1/workingTime": "s",
}


async def steady(run: Run) -> Any:
    """Run until one and the same cloud coordinator ran for three steps in a
    row (after the first complete discovery); returns it."""
    seen: list[int] = []

    def same() -> bool:
        try:
            seen.append(id(plant_coordinator(run.harness)))
        except AssertionError:  # a new source starts
            seen.clear()
            return False
        return len(seen) >= 3 and len(set(seen[-3:])) == 1

    await run.run_until(same, SETTLE_LIMIT, "the cloud coordinator never settled")
    return plant_coordinator(run.harness)


def web_binding(harness: ModeHarness) -> str:
    assert harness.entry is not None
    snapshot = harness.entry.runtime_data.connections.snapshot
    (binding_id,) = [
        key for key, item in snapshot.bindings.items() if item.connection_id == WEB
    ]
    return str(binding_id)


def integration_lines(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [
        record
        for record in caplog.records
        if record.name.startswith(f"custom_components.{DOMAIN}")
        and record.levelno >= logging.WARNING
    ]


async def test_oa_on_4_s07_a_change_in_a_429_pause_leaves_the_pause_behind(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-ON-4-S07 (OA-T-24 at runtime, FR-04, NFR-ZU-02): an OL entry; the
    Open Web API answers a main cycle with 429, its access pauses (the row of
    the access in cloud_pauses). The plant changes back to the app within the
    pause: the pause stays with the Open Web API access, the app access
    carries none and asks the app within the change (no wait), and the Open
    Web API is not asked again."""
    local = MatrixLocal()
    async with matrix_harness(
        hass,
        "OL",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
    ) as harness:
        couple_gate_clock(hass, harness, monkeypatch)
        run = Run.watch(hass, harness, [PAIRED_ENTITY], [PAIRED])
        coordinator = await settled(run)
        assert harness.entry is not None and harness.app is not None
        entry_id = harness.entry.entry_id
        pauses = cloud_pause_store(hass)
        web = service_key((entry_id, WEB), GATE_SERVICE)
        assert not pauses.diagnostics(web)["active"]
        harness.simulator.status_next = [429]
        await run.run_until(
            lambda: pauses.diagnostics(web)["active"],
            main_interval(coordinator) + 2 * STEP,
            "no access pause after the 429",
        )
        journal = len(harness.simulator.journal)
        asked = sum(harness.app.calls.values())
        changed_at = harness.clock.monotonic()
        await harness.run_step("cloud_change_to_app")
        assert harness.current_mode() == "AL"
        # The app is asked within the change itself, in no test time.
        assert sum(harness.app.calls.values()) > asked
        assert harness.clock.monotonic() == changed_at
        assert pauses.diagnostics(web)["active"]
        connections = harness.management().current().connections
        assert WEB in connections
        for connection_id in connections:
            if connection_id == WEB:
                continue
            for key in (
                (entry_id, connection_id),
                service_key((entry_id, connection_id), GATE_SERVICE),
            ):
                assert not pauses.diagnostics(key)["active"], connection_id
        await run.run_for(10 * STEP)
        assert len(harness.simulator.journal) == journal
        assert run.last(PAIRED_ENTITY).source == "local"


async def test_oa_on_4_s08_a_change_between_o_and_ol_computes_the_read_plan_anew(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-ON-4-S08 (plan 3.9, connection_runtime._rebuild_read_plan against
    OpenWebApiConnection): the local access of an OL entry is removed, then
    added again. Each change asks the Open Web API connection once for a new
    read plan of its binding with the reason LOCAL_READINGS_CHANGED; a new
    coordinator runs the new plan: under O the gate scope has no local
    readings and the shorter main interval, under OL the local readings and
    the longer one again, with the paired reading shown locally."""
    calls: list[tuple[str, str]] = []
    original = managed_open_web_api.OpenWebApiConnection.rebuild_read_plan

    def spy(self: Any, binding_id: str, reason: str) -> bool:
        calls.append((binding_id, reason))
        return original(self, binding_id, reason)

    monkeypatch.setattr(
        managed_open_web_api.OpenWebApiConnection, "rebuild_read_plan", spy
    )
    local = MatrixLocal()
    async with matrix_harness(
        hass,
        "OL",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
    ) as harness:
        run = Run.watch(hass, harness, [PAIRED_ENTITY], [PAIRED])
        ol = await settled(run)
        binding_id = web_binding(harness)
        scopes = hass.data[managed_open_web_api.GATE]._scopes
        assert LOCAL_READINGS_CHANGED not in {reason for _id, reason in calls}
        assert scopes[GATEWAY_ID].local_readings is True
        before = len(calls)
        await harness.run_step("remove_local")
        assert harness.current_mode() == "O"
        assert calls[before:] == [(binding_id, LOCAL_READINGS_CHANGED)]
        o = await steady(run)
        assert o is not ol
        assert scopes[GATEWAY_ID].local_readings is False
        assert main_interval(o) < main_interval(ol)
        before = len(calls)
        await harness.run_step("add_local")
        assert harness.current_mode() == "OL"
        assert calls[before:] == [(binding_id, LOCAL_READINGS_CHANGED)]
        back = await settled(run)
        assert back is not o
        assert scopes[GATEWAY_ID].local_readings is True
        assert main_interval(back) == main_interval(ol)
        assert run.last(PAIRED_ENTITY).source == "local"


async def test_oa_on_4_s09_a_reading_not_found_in_the_bulk_leaves_the_others(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-ON-4-S09 (OA-F-06, FR-14): an O entry; the bulk answer of a main
    cycle carries statusCode 404 for the system pressure. The pressure is
    unavailable from that cycle (not-found rule, http_404), the return
    temperature of the same answer shows its new value, and the mirror of the
    gate stands where the RateLimit header of the answer put it."""
    local = MatrixLocal()
    async with matrix_harness(
        hass,
        "O",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
    ) as harness:
        run = Run.watch(hass, harness, [PAIRED_ENTITY, PRESSURE_ENTITY], [PAIRED])
        coordinator = await steady(run)
        assert run.last(PRESSURE_ENTITY).state == cloud_value(harness, PRESSURE)
        gateway = harness.simulator.gateway
        gateway.entry_status[PRESSURE] = 404
        gateway.value(PAIRED, 23.5)
        start = harness.clock.monotonic()
        await run.run_until(
            lambda: run.read_times(PAIRED, start) != [],
            main_interval(coordinator) + STEP,
            "no main cycle",
        )
        assert run.last(PAIRED_ENTITY).state == "23.5"
        assert run.last(PRESSURE_ENTITY).unavailable, run.last(PRESSURE_ENTITY)
        snapshot = coordinator.data[PRESSURE]
        assert not snapshot.available
        assert snapshot.last_error_category == "http_404"
        scopes: Any = hass.data[managed_open_web_api.GATE].diagnostics()["scopes"]
        (scope,) = scopes
        available, _wait = gateway.buckets["default"].state(
            harness.simulator.clock.monotonic()
        )
        assert abs(scope["available"] - available) <= 1, (scope, available)


async def test_oa_on_4_s10_slow_answers_never_overlap_and_keep_the_main_readings(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-ON-4-S10 (OA-F-15, FR-13, NFR-ZU-06): an O entry whose Open Web
    API answers every request after 5 s. Over two main intervals no request
    starts before the one before it was answered, and no main reading is
    ever older than its interval and 10 %."""
    local = MatrixLocal()
    async with matrix_harness(
        hass,
        "O",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
    ) as harness:
        run = Run.watch(hass, harness, [PAIRED_ENTITY], [PAIRED])
        coordinator = await steady(run)
        main = main_interval(coordinator)
        harness.simulator.latency = SLOW
        journal = len(harness.simulator.journal)
        ages: list[float] = []
        for _ in range(int(2 * main // STEP)):
            await run.run_for(STEP)
            now = dt_util.utcnow()
            ages.extend(
                (now - coordinator.data[path].last_success).total_seconds()
                for path in MAIN_READINGS
                if path in coordinator.data
            )
        starts = [entry.monotonic for entry in harness.simulator.journal[journal:]]
        assert len(starts) >= 2, starts
        assert all(
            later - earlier >= SLOW - 1e-6
            for earlier, later in itertools.pairwise(starts)
        ), starts
        assert ages and max(ages) <= main * AGE_TOLERANCE, (max(ages), main)


async def test_oa_on_4_s11_the_open_web_api_fails_local_values_go_on_controls_locked(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-ON-4-S11 (OA-F-20, FR-28, NFR-ZU-02, NFR-ZU-08): the Open Web API of
    an OL entry fails. The return temperature goes on with the local value
    in every step; from the first failed main cycle the controls are locked
    with the reason cloud_unreachable: a change is refused with that reason
    and nothing is sent."""
    local = MatrixLocal()
    async with matrix_harness(
        hass,
        "OL",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
    ) as harness:
        run = Run.watch(hass, harness, [PAIRED_ENTITY], [PAIRED])
        coordinator = await settled(run)
        assert coordinator.control_status() == (None, None)
        cloud_down(harness, True)
        down = harness.clock.monotonic()
        await run.run_until(
            lambda: coordinator.control_status()[0] is not None,
            main_interval(coordinator) + 2 * STEP,
            "the controls were never locked",
        )
        assert coordinator.control_status()[0] == "cloud_unreachable"
        shown = run.since(PAIRED_ENTITY, down)
        assert shown and [(item.state, item.source) for item in shown] == [
            (SHOWN_LOCAL[PAIRED], "local")
        ] * len(shown), shown
        journal = len(harness.simulator.journal)
        with pytest.raises(HomeAssistantError) as refused:
            await hass.services.async_call(
                "number",
                "set_value",
                {"entity_id": SETPOINT, "value": 19.5},
                blocking=True,
            )
        assert refused.value.translation_key == "command_cloud_unreachable"
        assert [
            entry.method
            for entry in harness.simulator.journal[journal:]
            if entry.method != "GET"
        ] == []


async def test_oa_on_4_s12_both_fail_unavailable_after_the_age_limit_one_message(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-ON-4-S12 (OA-F-22, FR-44): the local access and the Open Web API of
    an OL entry fail at once. The return temperature shows the local value
    until it expires, then the last cloud value; it turns unavailable once
    that outlived its validity and the hold over failed refreshes, never
    before the local value expired. The integration reports the outage
    without a flood: no line twice, at most one error."""
    caplog.set_level(logging.WARNING)
    local = MatrixLocal()
    async with matrix_harness(
        hass,
        "OL",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
        quota=LARGE_QUOTA,
    ) as harness:
        run = Run.watch(hass, harness, [PAIRED_ENTITY], [PAIRED])
        coordinator = await settled(run)
        main = main_interval(coordinator)
        limit = coordinator.validity_limit(coordinator.data[PAIRED])
        assert limit is not None
        expiry = local_expiry(harness, PAIRED)
        hold = coordinator.read_plan.hold_max.total_seconds()
        caplog.clear()
        cloud_down(harness, True)
        local.down = True
        down = harness.clock.monotonic()
        gone = await run.run_until(
            lambda: run.last(PAIRED_ENTITY).unavailable,
            expiry + limit.total_seconds() + hold + main + STEP,
            "the reading outlived the age limit",
        )
        assert gone - down > expiry, (gone - down, expiry)
        shown = run.since(PAIRED_ENTITY, down)[:-1]
        assert shown and not [item for item in shown if item.unavailable], shown
        assert {item.source for item in shown} == {"local", "cloud"}, shown
        lines = integration_lines(caplog)
        messages = [record.getMessage() for record in lines]
        assert lines, "the outage was not reported"
        assert len(messages) == len(set(messages)), messages
        assert len([r for r in lines if r.levelno >= logging.ERROR]) <= 1, messages


async def test_oa_on_4_s13_a_change_with_an_active_fault_one_event_same_identity(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-ON-4-S13 (OA-I-16, OA-I-29, FR-16): an A entry with an active fault
    the integration cannot explain, which both clouds report. The change to
    the Open Web API keeps the event entity, the fault binary sensor and the
    fault sensors (same entity and unique IDs, same states), the event is
    fired exactly once over both clouds, and the event and the fault binary
    sensor carry the link to the code search."""
    local = MatrixLocal()
    async with matrix_harness(
        hass,
        "A",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
    ) as harness:
        assert harness.app is not None
        resource = harness.app.tree[NOTIFICATIONS]
        harness.app.tree[NOTIFICATIONS] = replace(resource, values=(dict(FAULT),))
        harness.simulator.gateway.documents[NOTIFICATIONS]["values"] = [dict(FAULT)]
        fired: list[str] = []

        def note(event: Event[Any]) -> None:
            new = event.data.get("new_state")
            if (
                event.data.get("entity_id") == NOTIFICATION_ENTITIES[0]
                and new is not None
                and new.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
            ):
                fired.append(new.state)

        hass.bus.async_listen("state_changed", note)
        run = Run.watch(hass, harness, [], [])
        await run.run_until(
            lambda: bool(fired), 2 * SETTLE_LIMIT, "the fault was never reported"
        )
        await run.run_for(5 * STEP)
        registry = er.async_get(hass)

        def identity() -> dict[str, tuple[str | None, str | None]]:
            found = {}
            for entity_id in NOTIFICATION_ENTITIES:
                entry = registry.async_get(entity_id)
                state = hass.states.get(entity_id)
                found[entity_id] = (
                    None if entry is None else entry.unique_id,
                    None if state is None else state.state,
                )
            return found

        via_app = identity()
        assert all(item[0] and item[1] for item in via_app.values()), via_app
        await harness.run_step("cloud_change_to_open_web_api")
        assert harness.current_mode() == "O"
        await run.run_for(1800.0)
        assert identity() == via_app
        assert len(set(fired)) == 1, fired
        for entity_id in NOTIFICATION_ENTITIES[:2]:
            state = hass.states.get(entity_id)
            assert state is not None
            assert str(state.attributes.get("code_search_url", "")).startswith(
                "https://"
            ), (entity_id, state.attributes)


def test_oa_on_4_s14_counters_carry_the_same_type_and_unit_in_both_clouds() -> None:
    """OA-ON-4-S14 (0f Nr. 11, risk A to O): every counter that the app of a
    K40 plant (anonymised capture) and the Open Web API (examples of the
    published contract) both answer has the same type in both, and the same
    unit: where the app answers without a unit, the Open Web API names the
    unit the integration takes for it (energy kWh, working time seconds,
    starts none). Same unit, same scale: a change counts nothing twice."""
    app = json.loads(APP_CAPTURE.read_text(encoding="utf-8"))["resources"]
    examples = json.loads(OPEN_WEB_API_EXAMPLES.read_text(encoding="utf-8"))
    web = {
        item["response"]["id"]: item["response"]
        for item in examples["profiles"]["k40-web"]["examples"]
        if isinstance(item.get("response"), dict) and "id" in item["response"]
    }
    compared = {}
    for path, unit in COUNTER_CONTRACT.items():
        answer, resource = web[path], app[path]
        metadata = resource["metadata"]
        assert answer["type"] == metadata["resource_type"], path
        web_unit = answer.get("unit", answer.get("unitOfMeasure"))
        assert web_unit == (
            metadata["unit"] if metadata["unit"] is not None else unit
        ), (
            path,
            web_unit,
            metadata["unit"],
        )
        compared[path] = web_unit
    assert compared == COUNTER_CONTRACT


async def test_oa_on_4_s15_a_change_from_the_app_to_the_open_web_api_keeps_counters(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-ON-4-S15 (0f Nr. 11, NFR-ZU-04): an A entry changes to the Open Web
    API (the simulator answers the app's counts, working times in seconds
    with a unit, energy in kWh). Every total_increasing counter the Open Web
    API answers shows the same value in the same unit as via the app, never
    lower on the way: no jump that would count as consumption. Only the
    counters of the paths the Open Web API refused stay unavailable, exactly
    the ten of MISSING_COUNTERS: the starts of the heat pump (the simulator
    has no such document, a gap of the test plant) and the counters of the
    gateway's collections of heating and hot water (404 there, the simulator
    as the capture; OA-ON-2-S03: before, the app's stored description stood
    for a discovery and showed the app's last value as a fresh reading,
    against P12; the energy comes from the recordings). RV-OA-LL round 10
    W-1: the exception is what the source noted as refused, each path of it
    without a document of the simulator, not every stored path without one
    (that held the roots as well and excused every counter)."""
    local = MatrixLocal()
    async with matrix_harness(
        hass,
        "A",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=local,
    ) as harness:
        registry = er.async_get(hass)
        run = Run.watch(hass, harness, [], [])
        await steady(run)

        def counters() -> dict[str, tuple[str, Any]]:
            found = {}
            for entry in registry.entities.values():
                state = hass.states.get(entry.entity_id)
                if (
                    entry.platform == DOMAIN
                    and state is not None
                    and state.attributes.get("state_class") == "total_increasing"
                ):
                    found[entry.unique_id] = (
                        state.state,
                        state.attributes.get("unit_of_measurement"),
                    )
            return found

        via_app = {
            key: item
            for key, item in counters().items()
            if item[0] not in (STATE_UNAVAILABLE, STATE_UNKNOWN)
        }
        assert len(via_app) >= 10, via_app
        history: dict[str, list[float]] = {key: [] for key in via_app}
        await harness.run_step("cloud_change_to_open_web_api")
        assert harness.current_mode() == "O"
        for _ in range(30):
            await run.run_for(STEP)
            for key, (state, _unit) in counters().items():
                if key in history and state not in (STATE_UNAVAILABLE, STATE_UNKNOWN):
                    history[key].append(float(state))
        via_web = {key: item for key, item in counters().items() if key in via_app}
        assert via_web.keys() == via_app.keys()
        missing = {
            key for key, (state, _unit) in via_web.items() if state == STATE_UNAVAILABLE
        }
        assert {key.split(":", 1)[1] for key in missing} == MISSING_COUNTERS
        refused = hass.data[managed_open_web_api.REFUSED][GATEWAY_ID]
        data = plant_coordinator(harness).data

        def unanswered(key: str) -> bool:
            """A counter of a path the Open Web API refused (404)."""
            unique = key.split(":", 1)[1]
            return any(
                unique == prefix or unique.startswith(f"{prefix}:")
                for path in refused
                for prefix in managed_open_web_api._path_keys(path)
            )

        assert {key for key in missing if not unanswered(key)} == set()
        assert {
            "/heatSources/emon/chConsumption",
            "/heatSources/emon/dhwConsumption",
            "/heatSources/hs1/numberOfStarts",
        } <= refused
        # Only what the Open Web API refused: no reading of it came in.
        assert {
            path for path in refused if path in data and data[path].available
        } == set()
        assert (
            "/heatSources/hs1/numberOfStarts" not in harness.simulator.gateway.documents
        )
        for key, (state, unit) in via_web.items():
            if key in missing:
                continue
            assert (state, unit) == via_app[key], key
            values = [float(via_app[key][0]), *history[key]]
            assert all(
                later >= earlier for earlier, later in itertools.pairwise(values)
            ), (key, values)


async def test_oa_on_4_s16_a_new_source_holds_refused_paths_from_its_first_cycle(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-ON-4-S16 (OA-ON-2-S03, RV-OA-LL round 10 W-2): an A entry changes
    to the Open Web API. The first source reads the paths of the app's
    description the Open Web API refuses (404) once and notes them; after its
    first complete discovery (which looks for them again: a find would take
    the refusal back) a new source is built in the same Home Assistant. It
    holds the refused paths from its first cycle on (its start from the
    inventory leaves them out, the hold before its first cycle pauses them,
    OA-LL-S19), so each is asked at most twice in the change, by the first
    cycle and by the discovery (before, the new source asked for all of them
    again after about 82 s: a third series of 404 and more counted
    requests)."""
    async with matrix_harness(
        hass,
        "A",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=MatrixLocal(),
    ) as harness:
        run = Run.watch(hass, harness, [], [])
        await steady(run)
        start = len(harness.simulator.journal)
        await harness.run_step("cloud_change_to_open_web_api")
        assert harness.current_mode() == "O"
        built: list[int] = []
        for _ in range(30):
            await run.run_for(STEP)
            coordinator = plant_coordinator(harness)
            if not built or built[-1] != id(coordinator):
                built.append(id(coordinator))
        assert len(built) >= 2, built
        refused = hass.data[managed_open_web_api.REFUSED][GATEWAY_ID]
        assert len(refused) >= 10, refused
        journal = harness.simulator.journal[start:]
        asked = {
            path: sum(
                path == entry.resource or path in entry.paths for entry in journal
            )
            for path in refused
        }
        assert {path: count for path, count in asked.items() if count > 2} == {}


# RV-OA-LL round 12: a path of the app's description the Open Web API of the
# test plant refuses (no document of the simulator) and its entity, which
# shows the reading of the cloud. A calculation reads its cloud copy (the
# calculated supply overshoot), so every read plan asks it, in OL as well:
# the first cycle of the Open Web API sees its refusal.
SUPPLY: Final = "/heatSources/actualSupplyTemperature"
SUPPLY_ENTITY: Final = "sensor.heating_heat_pump_system_supply_temperature_t0"
# The calculated sensor of the supply temperature.
OVERSHOOT_KEY: Final = ":heatSources:calculated_supply_overshoot"
# The heat demand, a paired reading: in OL the cloud does not ask it while
# the local access gives it. Without a document of the simulator, whether
# its refusal came within the first hour hung on the order of the local
# inventory and the read plans, that is on the load of the test machine
# (RV-OA-T1d-N7 part 2 point 7; with every timer at its own time it is
# never asked); OA-ON-4-S19 lets the Open Web API answer it.
DEMAND: Final = "/heatSources/actualHeatDemand"
DEMAND_DOCUMENT: Final[dict[str, Any]] = {
    "id": DEMAND,
    "type": "arrayData",
    "writeable": 0,
    "values": ["ch"],
    "allowedValues": ["", "ch", "dhw", "frost"],
}

# RV-OA-LL round 10 point 3: a control and a sensor of paths outside the
# positive list of the Open Web API, and their paths.
OUTSIDE: Final = {
    "number.heating_heating_circuit_1_heating_temperature": (
        "/heatingCircuits/hc1/temperatureLevels/comfort2"
    ),
    "sensor.heating_heat_pump_compressor_status": "/heatSources/compressor/status",
}


async def test_oa_on_4_s17_values_outside_the_positive_list_stay_unavailable(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-ON-4-S17 (P12, RV-OA-LL round 10 point 3): an A entry changes to
    the Open Web API. A control and a sensor whose paths the Open Web API
    does not offer keep their entities but are unavailable from the first
    cycle on, also after a new source and a reload of the entry: the app's
    stored description no longer stands for a find (it showed the app's last
    value as a fresh reading, and the control the old value with every
    change refused). They are never asked; a control of the positive list
    shows its value as before. The device keeps the model the app read from
    /system/info, which the Open Web API does not offer either (P11)."""
    async with matrix_harness(
        hass,
        "A",
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        monkeypatch=monkeypatch,
        local=MatrixLocal(),
    ) as harness:
        registry = er.async_get(hass)
        devices = dr.async_get(hass)
        run = Run.watch(hass, harness, [], [])
        await steady(run)
        assert harness.entry is not None
        entry_id = harness.entry.entry_id

        def shown() -> dict[str, str | None]:
            return {
                entity_id: getattr(hass.states.get(entity_id), "state", None)
                for entity_id in (*OUTSIDE, SETPOINT)
            }

        via_app = shown()
        assert STATE_UNAVAILABLE not in via_app.values(), via_app
        start = len(harness.simulator.journal)
        await harness.run_step("cloud_change_to_open_web_api")
        assert harness.current_mode() == "O"
        # ON-2-T2 (merge of N11 into ON-2): up to the first publication of the
        # new source its entities still belong to the view of the app that
        # hands over (INV-28, OA-ON-2-S01); "from the first cycle on" begins
        # with that publication, within the first step.
        if not plant_coordinator(harness).last_update_success:
            await run.run_for(STEP)
        assert plant_coordinator(harness).last_update_success
        # The model the app read (the matrix plant has no model in its
        # /system/info), set once the view of the app that hands over added
        # its entities again (ON-2: it writes what it read, "Heating
        # system"); from here on only the Open Web API runs.
        for device in dr.async_entries_for_config_entry(devices, entry_id):
            devices.async_update_device(device.id, model="Test model")
        seen: list[dict[str, str | None]] = [shown()]
        for _ in range(30):
            await run.run_for(STEP)
            seen.append(shown())
        await hass.config_entries.async_reload(entry_id)
        await hass.async_block_till_done()
        reloaded = len(seen)
        for _ in range(10):
            await run.run_for(STEP)
            seen.append(shown())
        for entity_id in OUTSIDE:
            assert {states[entity_id] for states in seen} == {STATE_UNAVAILABLE}, (
                entity_id,
                [states[entity_id] for states in seen],
            )
            assert registry.async_get(entity_id) is not None, entity_id
        assert seen[reloaded - 1][SETPOINT] == via_app[SETPOINT]
        assert seen[-1][SETPOINT] == via_app[SETPOINT]
        assert {
            device.model
            for device in dr.async_entries_for_config_entry(devices, entry_id)
        } == {"Test model"}
        journal = harness.simulator.journal[start:]
        assert [
            path
            for path in OUTSIDE.values()
            for entry in journal
            if path == entry.resource or path in entry.paths
        ] == []


async def test_oa_on_4_s18_a_start_from_the_inventory_takes_only_offered_paths(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-ON-4-S18 (P12, RV-OA-LL round 10 point 3, round 12): after a change
    from AL to OL the stored inventory keeps the app's paths. A reload and a
    new start of OL start the Open Web API from it with the refused paths and
    the paths outside its positive list only where an entity shows them (it
    keeps its object, unavailable; P10: the supply temperature, refused by
    the Open Web API of the test plant). The app's description of the supply
    temperature gave the calculated supply overshoot a row the live view
    never makes: it stays away, as no calculated sensor comes from an input
    the source withholds (P10a)."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    started: list[tuple[set[str], set[str], Any]] = []
    original = coordinator_module.BoschBuderusDataUpdateCoordinator.start_from_inventory

    def start(self: Any, resources: dict[str, Any], **options: Any) -> None:
        if isinstance(self, managed_open_web_api.OpenWebApiCoordinator):
            started.append((set(resources), set(self._refused()), self))
        original(self, resources, **options)

    monkeypatch.setattr(
        coordinator_module.BoschBuderusDataUpdateCoordinator,
        "start_from_inventory",
        start,
    )
    harness = mode_harness(
        hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    async with harness:
        assert harness.entry is not None
        entry_id = harness.entry.entry_id
        await harness.advance(300, step=60)
        await harness.run_step("cloud_change_to_open_web_api")
        assert harness.current_mode() == "OL"
        await harness.advance(3600, step=60)
        registry = er.async_get(hass)

        def overshoot() -> list[str]:
            return [
                entry.entity_id
                for entry in registry.entities.values()
                if entry.unique_id.endswith(":heatSources:calculated_supply_overshoot")
            ]

        assert overshoot() == []
        before = len(started)
        await harness.reload_and_restart()
        assert overshoot() == []
        assert len(started) > before
        for resources, refused, coordinator in started[before:]:
            offers = coordinator.view_capabilities.gateway.offers
            outside = {path for path in resources if not offers(path)}
            shown = managed_open_web_api.registered_paths(
                hass, entry_id, GATEWAY_ID, outside
            )
            assert outside == set(shown), outside - set(shown)
            assert SUPPLY in refused
            kept = resources & refused
            assert kept == set(
                managed_open_web_api.registered_paths(hass, entry_id, GATEWAY_ID, kept)
            ), kept
            assert SUPPLY in kept
        assert registry.async_get(SUPPLY_ENTITY) is not None
        assert hass.states.get(SUPPLY_ENTITY) is not None


async def test_oa_on_4_s19_refused_paths_hold_over_a_new_start_and_come_back_once_a_day(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-ON-4-S19 (0f Nr. 33, RV-OA-LL round 12): after a change from AL to
    OL the paths the Open Web API refused are kept in the inventory with the
    time of their refusal. A new start of Home Assistant (last writes, empty
    memory) takes them over: none is asked before a day has passed, and the
    calculated supply overshoot does not come back. A day after its refusal
    each refused path of the positive list is asked once more, in the normal
    cycles; the supply temperature, which the simulator now has, is no longer
    refused and its entity shows a value without a new start; the others are
    refused again and wait another day (no further question)."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    harness = mode_harness(
        hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    # The refused paths do not hang on the load of the test machine (DEMAND).
    harness.simulator.gateway.add(DEMAND_DOCUMENT)
    async with harness:
        assert harness.entry is not None
        entry_id = harness.entry.entry_id
        await harness.advance(300, step=60)
        await harness.run_step("cloud_change_to_open_web_api")
        assert harness.current_mode() == "OL"
        await harness.advance(3600, step=60)
        registry = er.async_get(hass)
        refused = set(hass.data[managed_open_web_api.REFUSED][GATEWAY_ID])
        assert SUPPLY in refused
        assert DEMAND not in refused
        # A refusal in a cycle without any answer is in doubt and waits for a
        # cycle with answers (RV-OA-LL round 12), here one after the new start:
        # the firmware version, a paired reading the local access gives (the
        # start reads of OL skip it; ON-N5: the local test plant answers it as
        # text, as a K40 does), whose own reading met only refusals.
        doubtful = set(
            harness.sources()[f"binding_open_web_api_{GATEWAY_ID}"]._doubtful
        )
        # A new start of Home Assistant: the last writes, then an empty memory.
        await hass.config_entries.async_unload(entry_id)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
        await hass.async_block_till_done()
        stored = hass_storage[f"{DOMAIN}.discovery_inventory.{entry_id}"]["data"]
        assert set(stored["gateways"][GATEWAY_ID].get("refused", ())) == refused
        hass.data.pop(managed_open_web_api.REFUSED)
        hass.data.pop(_INVENTORIES)
        await harness.fresh_budget()
        start = len(harness.simulator.journal)
        mark = harness.counts()
        assert await hass.config_entries.async_setup(entry_id)
        await harness.settle(mark)
        # The refusals are taken over; a path in doubt is refused by the first
        # cycle with answers, which may come while the start settles.
        taken = hass.data[managed_open_web_api.REFUSED][GATEWAY_ID]
        assert refused <= taken <= refused | doubtful
        await harness.advance(3600, step=300)

        def asked(since: int) -> dict[str, int]:
            journal = harness.simulator.journal[since:]
            counts = {
                path: sum(
                    path == entry.resource or path in entry.paths for entry in journal
                )
                for path in refused
            }
            return {path: count for path, count in counts.items() if count}

        assert asked(start) == {}
        assert [
            entry.entity_id
            for entry in registry.entities.values()
            if entry.unique_id.endswith(OVERSHOOT_KEY)
        ] == []
        assert registry.async_get(SUPPLY_ENTITY) is not None
        # A day later (the inventory's times are moved back by a day; the
        # harness moves only its test clock); the simulator now has the
        # supply temperature.
        inventory = inventory_of(hass, entry_id)
        day_ago = dt_util.utcnow() - timedelta(days=1, minutes=1)
        inventory.note_refused(GATEWAY_ID, refused, at=day_ago)
        gateway = harness.simulator.gateway
        gateway.add({**gateway.documents[MAIN_READINGS[1]], "id": SUPPLY})
        again = len(harness.simulator.journal)
        await harness.advance(4 * 3600, step=300)
        once = asked(again)
        coordinator = harness.sources()[f"binding_open_web_api_{GATEWAY_ID}"]
        offered = coordinator.offered_path
        assert SUPPLY in once  # read as usual since its answer
        assert {
            path: count for path, count in once.items() if count > 1 and path != SUPPLY
        } == {}
        # Every refused path a cycle reads (a container only the discovery).
        described = inventory.resources(GATEWAY_ID)
        assert {
            path
            for path in refused
            if path in described
            and offered(path)
            and coordinator._poll_group(described[path]) in coordinator._poll_intervals
        } == set(once)
        assert len(once) >= 20, once
        still = hass.data[managed_open_web_api.REFUSED][GATEWAY_ID]
        assert refused - still == {SUPPLY}
        assert still - refused <= doubtful
        assert coordinator.data[SUPPLY].available  # the cloud's reading
        assert hass.states.get(SUPPLY_ENTITY).state not in (
            STATE_UNAVAILABLE,
            STATE_UNKNOWN,
        )
        times = inventory.refused(GATEWAY_ID)
        assert SUPPLY not in times
        assert {path for path in once if path != SUPPLY} == {
            path for path, at in times.items() if at > day_ago and path in refused
        }
        # Refused again: no further question within the next day.
        later = len(harness.simulator.journal)
        await harness.advance(3600, step=300)
        assert {path: n for path, n in asked(later).items() if path != SUPPLY} == {}


def plan_after_first_discovery(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[list[Any], list[bool]]:
    """The order of OA-ON-4-S20: after a change (``changed``) the source of
    the Open Web API sees the local inventory only from its second source on
    (after the first complete discovery), and then as it was when that source
    built its read plan. ON-N4: the paired readings the local access gives by
    its inventory change with the reads of OL; the first look of the plan
    (W-1) then rightly computes a third one, or not, by the time the AL phase
    took. Returns the coordinators built after the change and the mark of the
    change."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    sources: list[Any] = []
    changed: list[bool] = []
    seen: list[frozenset[str]] = []
    built = managed_open_web_api.OpenWebApiCoordinator.__init__

    def build(self: Any, *args: Any, **kwargs: Any) -> None:
        if changed:
            sources.append(self)
        built(self, *args, **kwargs)

    monkeypatch.setattr(managed_open_web_api.OpenWebApiCoordinator, "__init__", build)
    access = managed_open_web_api.OpenWebApiSource
    published, skipped = access.local_published, access.local_skipped

    def held() -> bool:
        return bool(changed) and len(sources) < 2

    def local_skipped(self: Any, gateway: Any, resources: Any = None) -> frozenset[str]:
        if held():
            return frozenset()
        if not seen:
            seen.append(skipped(self, gateway, resources))
        return seen[0].intersection(self._resources(gateway, resources))

    monkeypatch.setattr(
        access, "local_published", lambda self: not held() and published(self)
    )
    monkeypatch.setattr(access, "local_skipped", local_skipped)
    return sources, changed


# ON-N4 (S20, S21): the least time in AL before the change. The order must
# not hang on it (with DEV-NAME option A the search of the local access reads
# the facts of the types first, the heat demand later).
AL_PHASES: Final = (300, 1200)
# The step in AL and the longest wait for a local reading of the heat demand.
AL_STEP: Final = 60
LOCAL_DEMAND_LIMIT: Final = 3600


async def change_with_local_demand(
    harness: ModeHarness, changed: list[bool], at_least: int
) -> int:
    """The change from AL to OL of S20 and S21: after at least ``at_least``
    seconds and once the local access has a current reading of the heat
    demand (a state, not a time: the start reads skip it, only the discovery
    asks it). Returns the mark of the journal before the change."""
    await harness.advance(at_least, step=AL_STEP)
    waited = 0
    while DEMAND not in plant_coordinator(harness).local_selection.local_observations():
        assert waited < LOCAL_DEMAND_LIMIT, "no local reading of the heat demand"
        await harness.advance(AL_STEP, step=AL_STEP)
        waited += AL_STEP
    start = len(harness.simulator.journal)
    changed.append(True)
    await harness.run_step("cloud_change_to_open_web_api")
    return start


@pytest.mark.parametrize("al_phase", AL_PHASES)
async def test_oa_on_4_s20_a_paired_reading_is_refused_by_the_404_of_the_discovery(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    al_phase: int,
) -> None:
    """OA-ON-4-S20 (0f Nr. 26, 31, 33, P12; RV-OA-LL rounds 13 and 14):
    after a change from AL to OL the start reads skip the heat demand, a
    paired reading the local access gives, which the Open Web API of the test
    plant refuses. The order is fixed: the source sees the local inventory
    only from its second source on (after the first complete discovery), as
    it was when that source built its read plan (before round 13, whether its
    refusal was seen within the hour hung on that order); the change comes
    once the local access has a current reading of the heat demand, whatever
    time the AL phase took (ON-N4: a state, not a time). The refusal the
    discovery gets refuses it: it is asked once, by the discovery, then no
    more, and from then on its entity never shows the app's stored
    description as an available reading (before round 14 it did for about 40
    minutes, until the first refusal of its own reading); a current local
    reading is shown (Nr. 26). The refusal is kept over a new start of Home
    Assistant and nothing asks it before a day has passed. A day later it is
    asked again; the simulator now has it: it is no longer refused and the
    cloud's reading is there. (After the new start the local service of the
    harness reads nothing any more, so the local value is asserted before
    it; OA-LL-S29 asserts it on the view.)"""
    sources, changed = plan_after_first_discovery(monkeypatch)
    harness = mode_harness(
        hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    # The Open Web API of the harness offers the heat demand (OA-ON P1b):
    # here it refuses it first.
    harness.simulator.gateway.drop(DEMAND)
    async with harness:
        assert harness.entry is not None
        entry_id = harness.entry.entry_id
        start = await change_with_local_demand(harness, changed, al_phase)
        assert harness.current_mode() == "OL"

        def asked(since: int) -> list[float]:
            return [
                entry.monotonic
                for entry in harness.simulator.journal[since:]
                if entry.resource == DEMAND or DEMAND in entry.paths
            ]

        await harness.advance(180, step=60)
        assert DEMAND in hass.data[managed_open_web_api.REFUSED][GATEWAY_ID]
        assert len(asked(start)) == 1, asked(start)
        local_shown = 0
        for _ in range(57):
            await harness.advance(60, step=60)
            source = harness.sources()[f"binding_open_web_api_{GATEWAY_ID}"]
            shown = source.display_snapshot(DEMAND)
            selection = source.local_selection
            local = selection.local_observations() if selection is not None else {}
            if DEMAND in local:
                assert shown is not None and shown.source is SnapshotSource.LOCAL
                local_shown += 1
            else:  # never the app's stored description as a reading (P12)
                assert shown is None or not shown.available, shown
        assert len(sources) == 2  # the order is fixed: no third plan
        assert DEMAND in hass.data[managed_open_web_api.REFUSED][GATEWAY_ID]
        assert len(asked(start)) == 1, asked(start)
        assert local_shown  # a current local reading was there and shown (Nr. 26)
        inventory = inventory_of(hass, entry_id)
        assert DEMAND in inventory.refused(GATEWAY_ID)
        # A new start of Home Assistant: the last writes, then an empty memory.
        await hass.config_entries.async_unload(entry_id)
        hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
        await hass.async_block_till_done()
        hass.data.pop(managed_open_web_api.REFUSED)
        hass.data.pop(_INVENTORIES)
        await harness.fresh_budget()
        restart = len(harness.simulator.journal)
        mark = harness.counts()
        assert await hass.config_entries.async_setup(entry_id)
        await harness.settle(mark)
        assert DEMAND in hass.data[managed_open_web_api.REFUSED][GATEWAY_ID]
        await harness.advance(3 * 3600, step=300)
        assert asked(restart) == []
        # A day later (the inventory's times are moved back by a day); the
        # simulator now has the heat demand.
        inventory = inventory_of(hass, entry_id)
        day_ago = dt_util.utcnow() - timedelta(days=1, minutes=1)
        inventory.note_refused(GATEWAY_ID, inventory.refused(GATEWAY_ID), at=day_ago)
        harness.simulator.gateway.add(DEMAND_DOCUMENT)
        again = len(harness.simulator.journal)
        await harness.advance(4 * 3600, step=300)
        assert asked(again)
        assert DEMAND not in hass.data[managed_open_web_api.REFUSED][GATEWAY_ID]
        assert DEMAND not in inventory.refused(GATEWAY_ID)
        coordinator = harness.sources()[f"binding_open_web_api_{GATEWAY_ID}"]
        assert coordinator.data[DEMAND].available  # the cloud's reading


@pytest.mark.parametrize("al_phase", AL_PHASES)
async def test_oa_on_4_s21_a_paired_reading_in_a_wave_holds_the_app_value_one_validity(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    al_phase: int,
) -> None:
    """OA-ON-4-S21 (0f Nr. 26, 27, 31, P12; RV-OA-LL rounds 16 and 17): as
    S20, but the refusal the discovery gets lies in a wave (X150, judged
    like a power cut): it refuses nothing, the heat demand waits in doubt,
    also for the second source of the binding. Like a value held in a wave
    its entity shows the app's value (the one carried over, else the stored
    description) at most one validity from the beginning of the doubt, never
    later (before round 16 it did for about 40 minutes, until the refusal of
    its own reading); a current local reading comes first (Nr. 26). The
    first refusal of its own reading refuses it, with no request more than
    before."""
    sources, changed = plan_after_first_discovery(monkeypatch)
    judged = managed_open_web_api.judged_refusals

    def in_a_wave(result: Any, held: Any) -> tuple[set[str], set[str]]:
        refused, waved = judged(result, held)
        return set(), refused | waved

    monkeypatch.setattr(managed_open_web_api, "judged_refusals", in_a_wave)
    harness = mode_harness(
        hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    # As in S20: the Open Web API of the harness offers the heat demand (OA-ON
    # P1b); here it refuses it.
    harness.simulator.gateway.drop(DEMAND)
    async with harness:
        start = await change_with_local_demand(harness, changed, al_phase)
        assert harness.current_mode() == "OL"

        def asked() -> list[float]:
            return [
                entry.monotonic
                for entry in harness.simulator.journal[start:]
                if entry.resource == DEMAND or DEMAND in entry.paths
            ]

        refused = hass.data[managed_open_web_api.REFUSED]
        await harness.advance(180, step=60)
        assert len(asked()) == 1, asked()  # by the discovery, in the wave
        assert DEMAND not in refused.get(GATEWAY_ID, set())
        local_shown = 0
        for _ in range(57):
            await harness.advance(60, step=60)
            source = harness.sources()[f"binding_open_web_api_{GATEWAY_ID}"]
            shown = source.display_snapshot(DEMAND)
            selection = source.local_selection
            local = selection.local_observations() if selection is not None else {}
            if DEMAND in local:
                assert shown is not None and shown.source is SnapshotSource.LOCAL
                local_shown += 1
            elif shown is not None and shown.available:
                # The app's value, held from the doubt on within its validity.
                doubts = hass.data.get(managed_open_web_api.DOUBTFUL, {})
                since = doubts.get(GATEWAY_ID, {}).get(DEMAND)
                assert since is not None, shown
                limit = source.validity_limit(replace(shown, last_success=since))
                assert limit is not None, shown
                assert dt_util.utcnow() - since <= limit, (shown, since, limit)
        assert len(sources) == 2
        assert local_shown
        # Its own reading asked it once and refused it.
        assert len(asked()) == 2, asked()
        assert DEMAND in refused[GATEWAY_ID]


# The entities of the faults (FaultTracker: the state of the faults and the
# events of their changes).
FAULT_ENTITIES: Final = (
    "binary_sensor.heating_system_fault",
    "event.heating_system_notifications",
    "sensor.heating_active_faults",
)


# The entities a wave in the first discovery after a cloud change from A or AL
# left without a value (RV-OA-LL round 17, W-1: up to 63 minutes in O, 38 in
# OL), though the Open Web API of the harness offers their paths.
WAVE_HELD: Final = (
    "climate.heating_heating_circuit_1",
    "water_heater.heating_hot_water_1",
    "number.heating_heating_circuit_1_manual_setpoint",
    "number.heating_hot_water_1_extra_hot_water_duration",
    "select.heating_heat_pump_auxiliary_heater_operation_mode",
    "select.heating_heating_circuit_1_operating_mode",
    "select.heating_hot_water_1_operating_mode",
    "switch.heating_hot_water_1_extra_hot_water",
    "switch.heating_system_away_mode",
    "sensor.heating_system_outdoor_temperature",
    "sensor.heating_hot_water_1_hot_water_temperature",
    "sensor.heating_heat_pump_return_to_the_heat_source",
    "sensor.heating_heat_pump_system_pressure",
    "sensor.heating_heat_pump_current_heat_demand",
    "sensor.heating_heat_pump_operating_time_cooling",
    "sensor.heating_heat_pump_operating_time_heating",
    "sensor.heating_heat_pump_operating_time_hot_water",
    "sensor.heating_heat_pump_operating_time_total",
    "sensor.heating_heat_pump_total_electric_auxiliary_heater_consumption",
    "sensor.heating_heat_pump_total_electricity_consumption",
    "sensor.heating_heat_pump_total_environmental_energy_calculated",
    "sensor.heating_heat_pump_total_heat_produced",
    "sensor.heating_heat_pump_total_heat_pump_electricity_consumption",
)


@pytest.mark.parametrize("start", ["A", "AL"])
async def test_oa_on_4_s22_a_wave_at_the_cloud_change_leaves_no_new_gap(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    start: str,
) -> None:
    """OA-ON-4-S22 (X150, K-4, 0f Nr. 27 and 31; RV-OA-LL round 17): a wave
    of 404 answers (every document of the gateway but the basic information
    and the recordings) for the first five minutes of a cloud change from A
    to O and from AL to OL. The first discovery judges the refusals of the
    wave as doubtful, not as refused: a doubtful path keeps its value (the
    app's view carried over, else the stored description) until the end of
    its validity from the beginning of the doubt, and the second source of
    the binding takes the carried values of the first on. None of the
    entities that showed a value before the change goes unavailable in the
    90 minutes after it (before round 17's fix none of WAVE_HELD showed one
    for 18 to 63 minutes). Neither do the fault entities: a 404 of the
    faults in the wave is no answer, the state they hold stays within its
    validity (RV-OA-LL round 19 (a), S41; at the start of a source without
    a wave: S25). Not part of the check: the readings of the Open Web API
    alone (the wave hides them from the first discovery until the search of
    missing parts finds them: S24)."""
    harness = mode_harness(
        hass, start, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    async with harness:
        await harness.advance(300, step=60)

        def gaps() -> set[str]:
            return {
                entity_id
                for entity_id in (*WAVE_HELD, *FAULT_ENTITIES)
                if (state := hass.states.get(entity_id)) is None
                or state.state == STATE_UNAVAILABLE
            }

        assert not gaps(), gaps()
        gateway = harness.simulator.gateway
        saved = set(gateway.missing)
        gateway.missing |= {
            path
            for path in gateway.documents
            if not path.startswith("/recordings") and path != "/system/basicInfo"
        }
        await harness.run_step("cloud_change_to_open_web_api")
        assert harness.current_mode() == ("O" if start == "A" else "OL")
        doubted: set[str] = set()
        found: dict[str, list[int]] = {}
        for minute in range(1, 91):
            await harness.advance(60, step=60)
            if minute == 5:
                gateway.missing = saved
            doubted |= set(hass.data[managed_open_web_api.DOUBTFUL][GATEWAY_ID])
            for entity_id in gaps():
                found.setdefault(entity_id, []).append(minute)
        assert PRESSURE in doubted, sorted(doubted)
        assert not found, found


# The readings the Open Web API of the harness lacks (404) that the app's view
# carries over (OA-ON-3 finding B3).
LACKED: Final = (
    "/heatSources/actualModulation",
    "/heatSources/actualSupplyTemperature",
    "/dhwCircuits/dhw1/overallStatus",
)


async def test_oa_on_4_s23_a_carried_value_ends_with_the_first_refusal(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
) -> None:
    """OA-ON-4-S23 (0f Nr. 27, K-4; OA-ON-3 finding B3): a plant had the
    Open Web API beside the local access, then the local access alone, then
    the app beside it, then the app alone, and Home Assistant reloaded the
    entry. On the cloud change to the Open
    Web API the discovery is not due (the inventory of the plant is
    complete), so the refusals of the readings its gateway lacks come from
    the first cycle. The app's values carried over show until then and not
    a cycle longer: every refusal (of the discovery or of a cycle) ends the
    carried value of its path (before, the app's value stayed up to seven
    minutes, to the end of its validity)."""
    harness = mode_harness(
        hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    async with harness:
        await harness.advance(300, step=60)
        for step in ("remove_open_web_api", "add_app", "remove_local"):
            await harness.run_step(step)
            await harness.advance(120, step=60)
        await harness.reload_and_restart(("reload",))
        await harness.advance(120, step=60)
        assert harness.current_mode() == "A"
        await harness.run_step("cloud_change_to_open_web_api")
        source = harness.sources()[f"binding_open_web_api_{GATEWAY_ID}"]
        for path in LACKED:
            shown = source.display_snapshot(path)
            assert shown is not None and shown.available, (path, shown)
            assert shown.source is SnapshotSource.BATCH, (path, shown)
        refused = hass.data[managed_open_web_api.REFUSED]
        for _ in range(10):
            await harness.advance(60, step=60)
            source = harness.sources()[f"binding_open_web_api_{GATEWAY_ID}"]
            for path in LACKED:
                assert path in refused[GATEWAY_ID], path
                shown = source.display_snapshot(path)
                assert shown is None or not shown.available, (path, shown)


# The leaves of the heat source the Open Web API of the harness offers: a wave
# in the first discovery hid them (RV-OA-LL round 18 F-2) until the weekly
# discovery.
HEAT_SOURCE_LEAVES: Final = (
    "/heatSources/hs1/refrigerant/hotGasTemp",
    "/heatSources/hs1/pumpVolumeFlow",
)


@pytest.mark.parametrize(("start", "wave"), [("A", True), ("AL", True), ("AL", False)])
async def test_oa_on_4_s24_a_wave_in_the_first_discovery_hides_no_path_for_a_week(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    start: str,
    wave: bool,
) -> None:
    """OA-ON-4-S24 (RV-OA-LL round 18 F-2, X150, P46): the wave of S22 in the
    first discovery after a cloud change from A to O and from AL to OL. The
    folders and parts it refused stay open: the bounded search of missing
    parts asks them again (purpose ``discovery`` as the first run, E-U5,
    RV-OA-LL round 19 W-1; five minutes after the discovery, then on its
    schedule) and finds the heat source and its
    leaves without a new start of Home Assistant; their entity shows a
    value, and the read plan counts them (a new start of the source after
    the find). Without a wave the plan is computed anew once: a run of the
    search that finds nothing counts nothing (no new start after new
    start; S24-TAKT: the wave ends only once a run after the first discovery
    ended without a find, and no new start comes before the search finds
    the leaves, whatever the pace of the test machine; before, the wave
    ended in minute 5, and under load no run ended without a find before
    it: M-OA-LL-114 survived). The warning of the search names
    the parts the wave left open as parts that could not be read during
    discovery, not as previously
    known (they were never read, round 19 (c))."""
    asked: list[tuple[int, Purpose]] = []
    minute = 0
    original = OpenWebApiProvider.query

    async def counted(
        self: OpenWebApiProvider, *args: Any, purpose: Purpose | None = None, **kw: Any
    ) -> Any:
        # The bulk queries of the discovery and of a probe after an outage.
        if purpose in (Purpose.DISCOVERY, Purpose.PROBE_RECOVERY):
            asked.append((minute, purpose))
        return await original(self, *args, purpose=purpose, **kw)

    monkeypatch.setattr(OpenWebApiProvider, "query", counted)
    # Per run of the discovery (the first one, its continuation, the search):
    # its minute and whether it found parts.
    runs: list[tuple[int, bool]] = []
    run = OpenWebApiDiscovery.async_run

    async def recorded(self: OpenWebApiDiscovery, *args: Any, **kw: Any) -> Any:
        result = await run(self, *args, **kw)
        runs.append((minute, result.state == "complete" and bool(result.found)))
        return result

    monkeypatch.setattr(OpenWebApiDiscovery, "async_run", recorded)
    harness = mode_harness(
        hass, start, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    binding = f"binding_open_web_api_{GATEWAY_ID}"
    async with harness:
        await harness.advance(300, step=60)
        gateway = harness.simulator.gateway
        saved = set(gateway.missing)
        if wave:
            gateway.missing |= {
                path
                for path in gateway.documents
                if not path.startswith("/recordings") and path != "/system/basicInfo"
            }
        await harness.run_step("cloud_change_to_open_web_api")
        source = harness.sources()[binding]
        starts: list[int] = []
        back: int | None = None
        lifted: int | None = None
        for minute in range(1, 91):
            await harness.advance(60, step=60)
            if lifted is None and any(not found for _, found in runs[1:]):
                gateway.missing = saved
                lifted = minute
            current = harness.sources().get(binding)
            if current is not None and current is not source:
                source = current
                starts.append(minute)
            if back is None and set(HEAT_SOURCE_LEAVES) <= source.resources.keys():
                back = minute
        entity_id = er.async_get(hass).async_get_entity_id(
            "sensor",
            DOMAIN,
            f"{GATEWAY_ID}:local_only:heatSources:hs1:refrigerant:hotGasTemp",
        )
        state = hass.states.get(entity_id or "")
        assert state is not None and state.state != STATE_UNAVAILABLE, state
    assert back is not None
    # The first discovery runs in the first cycle after the change.
    first = asked[0][0]
    assert {purpose for at, purpose in asked if at == first} == {Purpose.DISCOVERY}
    later = [purpose for at, purpose in asked if at > first]
    if not wave:
        # The leaves come with the first discovery (its minute hangs on the
        # load of the test machine).
        assert back == first and len(starts) <= 2, (back, first, starts)
        assert not later, asked
        return
    warned = [
        record.getMessage()
        for record in caplog.records
        if record.levelno == logging.WARNING
        and "PointT resources" in record.getMessage()
    ]
    assert any("could not be read during discovery" in text for text in warned), warned
    assert not any("previously known" in text for text in warned), warned
    # The search finds the parts at its first run after the wave, five
    # minutes after the run the wave held (RECOVERY_SCHEDULE).
    assert lifted is not None
    assert lifted < back <= lifted + RECOVERY_SCHEDULE[0] // 60 + 1, (lifted, back)
    assert [at for at in starts if at > back], (back, starts)
    # A run without a find counts nothing: no new start of the source while
    # the wave held the parts (after the start with the find of the first
    # discovery, before the search found the leaves).
    assert not [at for at in starts[1:] if at < back], (starts, back, runs)
    assert later and set(later) == {Purpose.DISCOVERY}
    # At most MAX_WAVE_RUNS - 1 runs of the search, each with the leaves of
    # one run at most.
    assert len({at for at, _ in asked if at > first}) <= MAX_WAVE_RUNS - 1, asked
    assert len(later) <= (MAX_WAVE_RUNS - 1) * sum(1 for at, _ in asked if at == first)


# RV-OA-LL round 20 H-R20-1: the share of q another program leaves the plant
# for a day, so the gate stays in a level (critical 0.05 to 0.15 q, low 0.15
# to 0.30 q, a better level only 0.05 q above its floor; Thresholds); the
# clock step of that day, and the longest time for the share to refill to
# level normal (0.35 q at q per 24 h) once the other program stops.
HELD_SHARE: Final = {Level.CRITICAL: 0.08, Level.LOW: 0.22}
HELD_STEP: Final = 1800
RELEASE_LIMIT: Final = 12 * 3600
# A part outside the core of the discovery (level low holds it back) the Open
# Web API of the harness offers for this test (an example of its contract).
LATE_PART: Final[Mapping[str, Any]] = MappingProxyType(
    {
        "id": "/gateway/internetTimeStatus",
        "type": "stringValue",
        "writeable": 0,
        "value": "available",
        "allowedValues": ["not_available", "available"],
    }
)


@pytest.mark.parametrize("level", [Level.CRITICAL, Level.LOW])
async def test_oa_ll_s47_a_search_the_gate_holds_back_waits_for_it_a_day(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    level: Level,
) -> None:
    """OA-LL-S47 (RV-OA-LL round 20 H-R20-1; P7, P1, P4): the wave of S24 in
    the first discovery after a cloud change from A to O leaves parts open;
    then another program leaves the plant a share of q that keeps the gate
    in level critical or low for longer than the day of the schedule of the
    search (RECOVERY_SCHEDULE). In critical the gate holds every search back,
    in low all but the core parts (the search keeps the core parts its run
    found before the gate held it back: the leaves of the heat source). A
    held search is no attempt and no search without an answer: the search
    does not give up (before, each held search used a step of the schedule,
    and the search gave up after the day) and the parts still open are found
    once the gate lets the search go (the share of the plant refilled to
    level normal after the other program stopped)."""
    harness = mode_harness(
        hass, "A", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    binding = f"binding_open_web_api_{GATEWAY_ID}"
    late = LATE_PART["id"]
    async with harness:
        simulator = harness.simulator
        gateway = simulator.gateway
        gateway.add(LATE_PART)
        await harness.advance(300, step=60)
        saved = set(gateway.missing)
        gateway.missing |= {
            path
            for path in gateway.documents
            if not path.startswith("/recordings") and path != "/system/basicInfo"
        }
        await harness.run_step("cloud_change_to_open_web_api")
        for _minute in range(5):
            await harness.advance(60, step=60)
        gateway.missing = saved
        gate = hass.data[managed_open_web_api.GATE]
        quota = gateway.buckets["default"].quota

        def leave_share() -> None:
            available, _wait = simulator.default_state()
            simulator.consume_foreign(
                max(0, available - round(HELD_SHARE[level] * quota))
            )

        source = harness.sources()[binding]
        recovery = source.discovery_recovery
        assert recovery.state == "pending"
        assert late not in source.resources
        # The gate learns the share from the answer to a probe of a dialog,
        # before the first search is due.
        leave_share()
        await source.client.get_resource(
            GATEWAY_ID, "/system/basicInfo", purpose=Purpose.PROBE_USER
        )
        assert gate.level(GATEWAY_ID) is level
        end = harness.clock.monotonic() + RECOVERY_SCHEDULE[-1] + HELD_STEP
        while harness.clock.monotonic() < end:
            await harness.advance(HELD_STEP, step=HELD_STEP)
            leave_share()
            assert gate.level(GATEWAY_ID) is level
            assert harness.sources()[binding] is source
            assert recovery.state == "pending"
            assert late not in source.resources
        core = set(HEAT_SOURCE_LEAVES) <= source.resources.keys()
        assert core is (level is Level.LOW)
        # Only a search that found core parts in low was an attempt.
        assert recovery.attempts == (level is Level.LOW)
        # The other program stops: the share of the plant refills; the gate
        # lets the search go once its level is normal again.
        released = harness.clock.monotonic()
        while harness.clock.monotonic() - released < RELEASE_LIMIT:
            await harness.advance(HELD_STEP, step=HELD_STEP)
            current = harness.sources().get(binding)
            if current is not None and late in current.resources:
                break
        else:
            report = recovery.diagnostics(harness.clock.monotonic())
            pytest.fail(f"not found after the release: {report}")
        assert gate.level(GATEWAY_ID) is Level.NORMAL
        assert set(HEAT_SOURCE_LEAVES) <= current.resources.keys()


@pytest.mark.parametrize(("start", "wave"), [("A", False), ("AL", False), ("A", True)])
async def test_oa_on_4_s25_the_fault_entities_keep_their_state_at_a_new_source(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    start: str,
    wave: bool,
) -> None:
    """OA-ON-4-S25 (0f Nr. 27, K-4; RV-OA-LL round 18 F-1): at a cloud change
    from A to O and from AL to OL (and at the new start of the source after
    the first discovery) the fault entities are added anew for the new
    source. They show the state the old source confirmed (handed over with
    the baseline of the faults, held within its validity) until the new
    source reads the faults itself: after each second of the first half
    minute and each half minute up to two minutes none of them is
    unavailable (before, they were from their new start to the first read
    of the faults of the new source, about four seconds, also without a
    wave). The states Home Assistant writes in the instant it adds an entity
    anew (every entity of the plant, not only the fault entities) are not
    part of this. With the wave of S22 (RV-OA-LL round 19 (a)) the 404 of
    /notifications in the wave is no answer either (P4, P8): it does not end
    the held state (before, the three entities were unavailable for about
    two seconds)."""
    harness = mode_harness(
        hass, start, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    async with harness:
        await harness.advance(300, step=60)
        faults = sorted(
            state.entity_id
            for state in hass.states.async_all(("binary_sensor", "event", "sensor"))
            if state.entity_id in FAULT_ENTITIES and state.state != STATE_UNAVAILABLE
        )
        assert faults == sorted(FAULT_ENTITIES), faults
        gateway = harness.simulator.gateway
        if wave:
            gateway.missing |= {
                path
                for path in gateway.documents
                if not path.startswith("/recordings") and path != "/system/basicInfo"
            }
        await harness.run_step("cloud_change_to_open_web_api")
        gaps: dict[str, list[int]] = {}
        for second in [*range(1, 31), *range(60, 121, 30)]:
            await harness.advance(
                1 if second <= 30 else 30, step=1 if second <= 30 else 30
            )
            for entity_id in faults:
                state = hass.states.get(entity_id)
                if state is None or state.state == STATE_UNAVAILABLE:
                    gaps.setdefault(entity_id, []).append(second)
        assert not gaps, gaps
