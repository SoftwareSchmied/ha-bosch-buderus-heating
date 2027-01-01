"""CH-07: status line, diagnostics and repairs show what they showed before R9.

Recorded with the code before the display facets and ``REPAIR_SPECS``
(tests/fixtures/characterization/display_ch07.json; record again only on
purpose with BBH_RECORD_CH07=1 on the code of before):

- repairs: which flow each issue opens, over prefixes, entry versions, issue
  data and issue IDs (the old chain of ``startswith``);
- status line: the state, label and text of an access over cloud phases,
  pauses, source phases and local conditions (times masked);
- diagnostics: the access and source reports of a running entry in several
  runtime situations (times and counters of starts masked).
"""

from __future__ import annotations

import json
import os
import re
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Final

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import connection_status as status
from custom_components.bosch_buderus_heating import diagnostics, repairs
from custom_components.bosch_buderus_heating.connection_runtime import ConnectionPhase
from custom_components.bosch_buderus_heating.const import (
    DOMAIN,
    FIRMWARE_ISSUE_PREFIX,
    GATEWAY_EXCHANGE_ISSUE_PREFIX,
    LOCAL_ADDRESS_ISSUE_PREFIX,
    LOCAL_START_ISSUE_PREFIX,
    RATE_LIMIT_ISSUE_PREFIX,
)
from custom_components.bosch_buderus_heating.icom_address import (
    ISSUE_PREFIX as ICOM_ADDRESS_PREFIX,
)
from custom_components.bosch_buderus_heating.icom_private_passcode import (
    ISSUE_PREFIX as ICOM_RESET_PREFIX,
)
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from custom_components.bosch_buderus_heating.pointt import RefreshTokenRejected
from custom_components.bosch_buderus_heating.recordings.manager import (
    ISSUE_PREFIX as RECORDINGS_PREFIX,
)
from custom_components.bosch_buderus_heating.recordings.manager import (
    statistics_issue_id,
)
from custom_components.bosch_buderus_heating.repair_scope import repair_id
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.cloud_kind import open_web_api_row
from tests.test_connection_runtime import build, settle
from tests.test_connection_status import CLOUD, LAN, Runtime, entry_with, ready_local


@pytest.fixture(autouse=True, params=(False, True), ids=("one_cloud", "choice"))
def offered(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> bool:
    """The texts and repairs of before with one kind of cloud (the Open Web API
    switched dark) and, as shipped, with a choice of clouds (the Open Web API
    offered): OA-UX-21 then adds the mode of each system to the status line
    (RV-ON-3 K5)."""
    open_web_api_row(monkeypatch, offered=request.param)
    return bool(request.param)


RECORDED = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "characterization"
    / "display_ch07.json"
)
RECORD = os.environ.get("BBH_RECORD_CH07") == "1"

# ----------------------------------------------------------------- repairs

PREFIXES = (
    RECORDINGS_PREFIX,
    GATEWAY_EXCHANGE_ISSUE_PREFIX,
    LOCAL_START_ISSUE_PREFIX,
    ICOM_RESET_PREFIX,
    ICOM_ADDRESS_PREFIX,
    LOCAL_ADDRESS_ISSUE_PREFIX,
    FIRMWARE_ISSUE_PREFIX,
    RATE_LIMIT_ISSUE_PREFIX,
    "cloud_targets_not_found_",
    "unknown_note_",
)
ENTRIES = {"v4": ("entry-four", 4), "v3": ("entry-three", 3), "gone": ("entry-gone", 3)}


def _data_variants() -> list[dict[str, Any] | None]:
    variants: list[dict[str, Any] | None] = [None, {}]
    for connection, binding, extras in product(
        ("c1", None, 7), ("b1", None), (True, False)
    ):
        data: dict[str, Any] = {}
        if connection is not None:
            data["connection_id"] = connection
        if binding is not None:
            data["binding_id"] = binding
        if extras:
            data |= {"new_gateway": "gw-new", "problem": "timeout", "digest": "d1"}
        variants.append(data)
    return variants


def _issue_ids(prefix: str, entry: Any, data: dict[str, Any] | None) -> list[str]:
    connection = (data or {}).get("connection_id")
    binding = (data or {}).get("binding_id")
    found = [prefix + "zzz", prefix + entry.entry_id, statistics_issue_id("d1")]
    if isinstance(connection, str):
        found.append(f"{prefix}{entry.entry_id}_{connection}")
        found.append(repair_id(prefix, entry, connection))
        if isinstance(binding, str):
            found.append(repair_id(prefix, entry, connection, binding))
    return list(dict.fromkeys(found))


def _flow_shape(flow: Any) -> dict[str, Any]:
    shape: dict[str, Any] = {"flow": type(flow).__name__}
    for name in sorted(vars(flow)):
        value = getattr(flow, name)
        if value is None or isinstance(value, str | int | bool):
            shape[name] = value
    return shape


async def _repair_cases(hass: HomeAssistant) -> dict[str, Any]:
    entries: dict[str, Any] = {}
    for label, (entry_id, version) in ENTRIES.items():
        entry = MockConfigEntry(
            domain=DOMAIN, entry_id=entry_id, version=version, data={}, options={}
        )
        if label != "gone":
            entry.add_to_hass(hass)
        entries[label] = entry
    cases: dict[str, Any] = {}
    for prefix, label, data in product(PREFIXES, ENTRIES, _data_variants()):
        entry = entries[label]
        for issue_id in _issue_ids(prefix, entry, data):
            payload = None if data is None else {**data, "entry_id": entry.entry_id}
            for with_entry in (True, False):
                if not with_entry and payload is not None:
                    payload = {k: v for k, v in payload.items() if k != "entry_id"}
                elif not with_entry:
                    continue
                key = json.dumps(
                    [prefix, label, issue_id, payload], sort_keys=True, default=str
                )
                flow = await repairs.async_create_fix_flow(hass, issue_id, payload)
                cases[key] = _flow_shape(flow)
    return cases


# ------------------------------------------------------------- status line

_TIME = re.compile(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}|\d{2}:\d{2}")


def _masked(text: str) -> str:
    return _TIME.sub("<time>", text)


def _status_shape(hass: HomeAssistant, entry: Any, key: str) -> dict[str, Any]:
    found = status.access_status(entry, key)
    shape: dict[str, Any] = {
        "state": found.state,
        "until": found.until is not None,
        "last_success": found.last_success is not None,
        "available": found.available,
        "known": found.known,
        "reads_tree": found.reads_tree,
    }
    connection = entry.runtime_data.connections.snapshot.connections[key]
    for language in ("de", "en"):
        hass.config.language = language
        shape[f"label_{language}"] = _masked(
            status.connection_label(hass, entry, key, connection, 1)
        )
        shape[f"text_{language}"] = _masked(
            status.connection_description(hass, entry, key)
        )
    return shape


def _status_cases(hass: HomeAssistant) -> dict[str, Any]:
    cases: dict[str, Any] = {}
    phases = list(ConnectionPhase)
    for phase, paused, enabled, source, success in product(
        phases,
        (0.0, 600.0),
        (True, False),
        (
            ConnectionPhase.READY,
            ConnectionPhase.UNAVAILABLE,
            ConnectionPhase.AUTH_REQUIRED,
            ConnectionPhase.DISABLED,
            ConnectionPhase.CONNECTING,
        ),
        (True, False),
    ):
        runtime = Runtime(hass, cloud_phase=phase, paused=paused, local=ready_local())
        runtime.source_phases["b-cloud"] = source
        runtime.coordinator.last_update_success = success
        entry = entry_with(runtime, cloud_enabled=enabled)
        key = json.dumps(["cloud", phase.value, paused, enabled, source.value, success])
        cases[key] = _status_shape(hass, entry, CLOUD)
    for condition, problem, local_values in product(
        list(LocalCondition), (None, "resource_forbidden"), (True, False)
    ):
        local = ready_local()
        local.condition = condition
        local.problem = problem
        runtime = Runtime(hass, local=local)
        entry = entry_with(runtime, local_values=local_values)
        key = json.dumps(["lan", condition.value, problem, local_values])
        cases[key] = _status_shape(hass, entry, LAN)
    for phase in phases:
        runtime = Runtime(hass, local=None)
        runtime.phases[LAN] = phase
        entry = entry_with(runtime)
        key = json.dumps(["lan-without-state", phase.value])
        cases[key] = _status_shape(hass, entry, LAN)
    return cases


# ------------------------------------------------------------- diagnostics


def _scrubbed(value: Any) -> Any:
    if isinstance(value, dict):
        return {
            key: "<masked>" if key in ("starts", "failures") else _scrubbed(item)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_scrubbed(item) for item in value]
    return value


async def _diagnostics_shape(hass: HomeAssistant, entry: Any, runtime: Any) -> Any:
    owner = SimpleNamespace(
        connections=runtime,
        hass=hass,
        entry=entry,
        inventory=SimpleNamespace(healthy=True, entities=()),
    )
    base = {"privacy": {}, "config": {"brand": "unknown"}}
    report = diagnostics._managed_diagnostics(base, owner)  # type: ignore[arg-type]
    return _scrubbed(
        {name: report[name] for name in ("connections", "targets", "sources")}
    )


async def _diagnostics_cases(hass: HomeAssistant) -> dict[str, Any]:
    cases: dict[str, Any] = {}
    entry, cloud, _target, harness, runtime = build(hass)
    runtime.start()
    await settle(hass)
    try:
        cases["running"] = await _diagnostics_shape(hass, entry, runtime)
        binding = next(
            key
            for key, item in runtime.snapshot.bindings.items()
            if item.connection_id == cloud and item.adapter == "pointt"
        )
        runtime.management.set_binding_enabled(
            runtime.management.edit(cloud), binding, False
        )
        await settle(hass)
        cases["binding_off"] = await _diagnostics_shape(hass, entry, runtime)
        runtime.management.set_enabled(runtime.management.edit(cloud), False)
        await settle(hass)
        cases["access_off"] = await _diagnostics_shape(hass, entry, runtime)
    finally:
        await runtime.close()
    entry, cloud, _target, harness, runtime = build(hass, second_cloud=True)
    harness.errors[cloud] = RefreshTokenRejected()
    runtime.start()
    await settle(hass)
    try:
        cases["sign_in_required"] = await _diagnostics_shape(hass, entry, runtime)
    finally:
        await runtime.close()
    return cases


# ------------------------------------------------------------------ record


async def _all_cases(hass: HomeAssistant) -> dict[str, Any]:
    return {
        "repairs": await _repair_cases(hass),
        "status": _status_cases(hass),
        "diagnostics": await _diagnostics_cases(hass),
    }


def _recorded() -> dict[str, Any]:
    return json.loads(RECORDED.read_text("utf-8"))


@pytest.mark.skipif(not RECORD, reason="records the characterization on purpose only")
async def test_ch07_record(hass: HomeAssistant, offered: bool) -> None:
    """CH-07: write the characterization (only with BBH_RECORD_CH07=1), with
    one kind of cloud as recorded."""
    if offered:
        pytest.skip("recorded with one kind of cloud")
    RECORDED.write_text(
        json.dumps(await _all_cases(hass), indent=1, sort_keys=True) + "\n", "utf-8"
    )


async def test_ch07_repairs_open_the_flows_of_before(hass: HomeAssistant) -> None:
    """CH-07: every recorded issue opens the same flow with the same data."""
    recorded = _recorded()["repairs"]
    current = await _repair_cases(hass)
    assert len(recorded) > 1000
    assert current == recorded


# OA-UX-21: the mode of the plant of the doubles at the end of each status text
# with a choice of clouds (app account and local, or local alone while the
# cloud access is switched off).
PLANT_MODES: Final = {
    "de": re.compile(r" Betriebsart: …0123: (App-Konto und lokal|nur lokal)\.$"),
    "en": re.compile(r" Operating mode: …0123: (app account and local|local only)\.$"),
}


def _without_mode(shape: dict[str, Any]) -> dict[str, Any]:
    """The shape of a status with the mode of OA-UX-21 taken off the end of
    each text; it must be there, once."""
    found = dict(shape)
    for language, mode in PLANT_MODES.items():
        text, count = mode.subn("", found[f"text_{language}"])
        assert count == 1, found[f"text_{language}"]
        found[f"text_{language}"] = text
    return found


def test_ch07_the_status_line_reads_as_before(
    hass: HomeAssistant, offered: bool
) -> None:
    """CH-07: state, label and status text of every recorded situation; with
    a choice of clouds each text ends with the mode of the system as well
    (OA-UX-21, RV-ON-3 K5)."""
    recorded = _recorded()["status"]
    current = _status_cases(hass)
    assert len(recorded) > 300
    if offered:
        current = {key: _without_mode(shape) for key, shape in current.items()}
    assert current == recorded


async def test_ch07_diagnostics_report_accesses_as_before(hass: HomeAssistant) -> None:
    """CH-07: the access and source reports of every recorded situation."""
    recorded = _recorded()["diagnostics"]
    current = await _diagnostics_cases(hass)
    assert set(recorded) == {"running", "binding_off", "access_off", "sign_in_required"}
    assert current == recorded
