"""The mode harness, the transition table and the checks P1-P11 (package
OA-T1c; plan 4.4, 8.1, 8.5, 8.6, 8.10).

Self-tests OA-T1c-S01 to S12 and S20 to S28 check the frame; the matrix
of the 20 changes (plan 8.6, catalog OA-T-01 to OA-T-20) and OA-T-29 run
their rows through the frame: a row whose steps run today with the
commands of this version is checked with P1-P11 (P10a: the rows a reload
adds); a step of a later package (OA-7: cloud change) is a strict xfail
naming the package, and so is each check a row fails today for what a
named later package changes (FOUND_TODAY, OA-T1c-S21). The key entry that
joins the plant (T02, T04) runs with the key check of OA-4b against the
simulator.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import re
import sys
import threading
import weakref
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, time, timedelta
from http import HTTPStatus
from types import MethodType, ModuleType, SimpleNamespace
from typing import Any, Final
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_platform
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.event import (
    async_track_point_in_utc_time,
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import (
    access_commands,
    managed_open_web_api,
    writes,
)
from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating.access_types import inventory_family
from custom_components.bosch_buderus_heating.configuration import ConfigurationError
from custom_components.bosch_buderus_heating.connection_inventory import RetainedEntity
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    SnapshotSource,
)
from custom_components.bosch_buderus_heating.local_api.catalog import (
    CATALOG,
    make_request,
    request_for_path,
)
from custom_components.bosch_buderus_heating.local_api.decoder import decode_resource
from custom_components.bosch_buderus_heating.local_api.errors import Problem
from custom_components.bosch_buderus_heating.local_gap_fill import fills_gap
from custom_components.bosch_buderus_heating.local_only_sensor import (
    BoschBuderusLocalOnlySensor,
)
from custom_components.bosch_buderus_heating.local_read import ReadState
from custom_components.bosch_buderus_heating.local_selection import LocalSelection
from custom_components.bosch_buderus_heating.open_web_api.policy import BURST_QUOTA
from custom_components.bosch_buderus_heating.read_plan import OPEN_WEB_API_RECORDINGS
from custom_components.bosch_buderus_heating.request_gate import Purpose
from tests.helpers import legacy_loader
from tests.helpers.fake_clock import LoopBridge, SteadyClock
from tests.helpers.local_answers import (
    _CAPTURE,
    CAPTURED_TEXTS,
    CAPTURED_UNITS,
    HOT_GAS,
    NUMBER,
    OBSERVED_AT,
    TEXT_TYPES,
    TYPED,
    ReadClient,
    _template,
    answer,
    document_for,
    document_of,
    unit_of,
)
from tests.helpers.mode_harness import (
    AT_ONCE_REPEATS,
    AT_ONCE_SPIN_STEPS,
    CHECKS,
    CHECKS_BETWEEN,
    CLOUD_OF,
    GATEWAY_ID,
    LOST_REASONS,
    MODES,
    NAMED_KINDS,
    REGISTER_WINDOW_STEP,
    RESTART_LIMIT,
    RESTART_STEP,
    RESTARTS,
    SCAN_STEP,
    SETTLE_SECONDS,
    STEPS,
    WAKE_WINDOW,
    Counts,
    GoldenRequests,
    LocalServer,
    ModeHarness,
    Named,
    Register,
    ShortWaitBridge,
    StepMissing,
    TransitionEvidence,
    added_rows,
    base_case,
    clocked_service_wait,
    derive_entry,
    list_names,
    local_scan,
    lost_values,
    may_lose_source,
    mode_harness,
    p1,
    p5,
    recordings_read,
    sourceless,
    surplus_requests,
    transition_failures,
    transition_table,
    transition_variants,
)
from tests.helpers.open_web_api_server import (
    BASIC_INFO,
    DEFAULT_KEY,
    QUERY,
    JournalEntry,
    SimulatedOpenWebApi,
    default_gateway,
)
from tests.helpers.runtime_rule import RealWaitError
from tests.models.configuration_model import KEY
from tests.test_local_api import CONTEXT as LOCAL_CONTEXT
from tests.test_request_gate import exchange, rate

pytestmark = pytest.mark.usefixtures("socket_enabled")

TABLE = transition_table()
VARIANTS = transition_variants()
LETTERS = {"A": "singlekey_cloud", "O": "open_web_api", "L": "k40_local"}
# Rows that run today but whose checks find what a later package changes:
# the package and exactly the checks that fail today. The other checks of
# the row run normally (matrix); the found ones run in a strict xfail of
# their own (RV-OA-T1c W4). "register": no entity before the change.
# OA-11a, OA-11b, OA-T1d and ON-2 settled the entries of their packages; OA-ON
# (ON-3) the last ones, those of the source of the Open Web API, which was
# dark until the registry row offered the kind: since then the rows with the
# Open Web API at the start or the end run with its source (OA-T1d-S01 to
# S03, with the lost values of H-1 and the wanted new entities of P12 named
# in the table), the others in OA-T1c-S09. Empty: no row fails a check today.
FOUND_TODAY: dict[str, dict[str, str]] = {}
# The rows with the Open Web API at the start or the end: they run in the
# matrix of OA-T1d (the source as offered); the others in OA-T1c-S09.
SOURCE_ON_ROWS: Final = tuple(t for t in TABLE + VARIANTS if "O" in t.start + t.end)
SOURCE_OFF_ROWS: Final = tuple(t for t in TABLE + VARIANTS if t not in SOURCE_ON_ROWS)


async def _harness(hass, hass_storage, tmp_path, mode):
    return mode_harness(hass, mode, hass_storage=hass_storage, tmp_path=tmp_path)


# ------------------------------------------------------------- the modes
@pytest.mark.parametrize("mode", MODES)
async def test_every_mode_runs_with_all_three_servers_and_one_cloud(
    hass, enable_custom_integrations, hass_storage, tmp_path, mode
) -> None:
    """OA-T1c-S01: in each mode the entry loads while the local interface,
    the app cloud and the simulator of the Open Web API run side by side on
    one clock; only the servers of the mode's accesses are asked, of the
    clouds at most the one of the mode (P6), over an hour of test time (the
    waits of the request gate of the Open Web API may move the clock on top,
    at most by the time they slept: OA-ON T2)."""
    async with mode_harness(
        hass, mode, hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        assert harness.simulator.port and harness.simulator.clock is harness.clock
        assert harness.current_mode() == mode
        start = harness.clock.monotonic()
        await harness.advance(3600, step=600)
        # Each wait of the gate moves the clock at most by its own length
        # beyond the step it falls in (most end within it).
        assert (
            start + 3600
            <= harness.clock.monotonic()
            <= (start + 3600 + harness.gate_waited)
        )
        assert (harness.gate_waited > 0) <= ("O" in mode)
        found = harness.assert_one_cloud()
    assert (found.local > 0) == ("L" in mode), found
    assert (found.app > 0) == ("A" in mode), found
    # The source of the Open Web API runs as the registry row offers the
    # kind (OA-ON): only the modes of the Open Web API ask the simulator.
    assert (found.open_web_api > 0) == ("O" in mode), found


@pytest.mark.parametrize("mode", ["O", "OL"])
async def test_the_open_web_api_serves_its_modes(
    hass, enable_custom_integrations, hass_storage, tmp_path, mode
) -> None:
    """OA-T1c-S02: in O and OL the simulator is asked for the plant and the
    app cloud is not (the source runs as offered since OA-ON; the bridge
    lets a request in flight answer before a step, FIX-TH)."""
    async with mode_harness(
        hass, mode, hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(3600, step=600)
        found = harness.assert_one_cloud()
    assert found.open_web_api > 0 and found.app == 0


async def test_the_request_gate_of_the_open_web_api_runs_on_the_test_clock(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-T1c-S29 (FIX-TH part B): the request gate of the Open Web API that
    the integration builds in the harness waits on the harness's clock: a
    burst of requests that empties the burst bucket moves the test clock by
    the wait instead of sleeping in real time (before: SystemClock,
    RealWaitError from the burst wait of request_gate in the mode harness)."""
    async with mode_harness(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        gate = await managed_open_web_api.async_new_key_gate(hass)
        start = harness.clock.monotonic()
        answers = [
            await exchange(
                gate,
                scope=GATEWAY_ID,
                purpose=Purpose.PROBE_USER,
                path=BASIC_INFO,
                headers=rate(400),
            )
            for _ in range(BURST_QUOTA + 5)
        ]
        assert answers == ["admitted"] * (BURST_QUOTA + 5), answers
        # Five requests beyond the bucket wait 0.1 s each (10 per second).
        assert harness.clock.monotonic() - start == pytest.approx(0.5, abs=0.01)


class _HeldProbe(LocalServer):
    """The local interface whose first probe after ``arm`` waits for work
    in the executor that async_block_till_done does not see, as the catalogs
    a source loads before its first attempt (R2-W4). The work ends after
    three more block_till_done turns of the test, without any clock moved
    for it; the probe records the time of the harness clock it passed at."""

    def __init__(self, clock: Any) -> None:
        super().__init__()
        self.clock = clock
        self.passed: list[float] = []
        self.arm()

    def arm(self) -> None:
        self.work = threading.Event()
        self.held = False
        self.turns = 0

    def turn(self) -> None:
        if self.held and not self.work.is_set():
            self.turns += 1
            if self.turns >= 3:
                self.work.set()

    async def probe(self, *args: Any, **kwargs: Any) -> Any:
        if not self.held:
            self.held = True
            loop = asyncio.get_running_loop()
            assert await loop.run_in_executor(None, self.work.wait, 30.0)
            self.passed.append(self.clock.monotonic())
        return await LocalServer.probe(self, *args, **kwargs)


async def test_the_harness_waits_for_the_first_attempts_without_moving_the_clock(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch
) -> None:
    """OA-T0-S41 (FIX-TH, RV-FIX-TH K3): the first attempt of a source runs
    in a background task that may first wait for work in the executor that
    async_block_till_done does not see. The harness goes on only once it
    ran, after the setup and after a reload, and moves no clock before it:
    the first probe passes at the time the entry was loaded."""
    harness = mode_harness(hass, "L", hass_storage=hass_storage, tmp_path=tmp_path)
    held = harness.local = _HeldProbe(harness.clock)
    original = hass.async_block_till_done

    async def block_till_done(*args: Any, **kwargs: Any) -> None:
        await original(*args, **kwargs)
        held.turn()

    monkeypatch.setattr(hass, "async_block_till_done", block_till_done)
    start = harness.clock.monotonic()
    try:
        async with harness:
            assert held.passed == [start], (held.passed, start)
            assert harness.sources(), "the local source has no data"
            held.arm()
            await harness.reload_and_restart(("reload",))
            assert held.passed == [start, start], (held.passed, start)
    finally:
        held.work.set()


@pytest.mark.parametrize("mode", MODES)
def test_the_entry_of_each_mode_comes_from_the_base_plant(mode) -> None:
    """OA-T1c-S03: the entry of a mode has exactly its accesses, keeps the
    plant, its gateway and the bindings it keeps, raises the minor version
    to 3 only with the Open Web API (K06) and loads in the loaders of 0.9.5
    and 0.9.6-beta.1 (INV-07)."""
    (base,) = base_case()["entries"]
    stored = derive_entry(base, mode)
    kinds = sorted(item["kind"] for item in stored["data"]["connections"].values())
    assert kinds == sorted(LETTERS[letter] for letter in mode)
    assert stored["data"]["targets"].keys() == base["data"]["targets"].keys()
    assert stored["minor_version"] == (3 if "O" in mode else base["minor_version"])
    for binding_id, binding in base["data"]["bindings"].items():
        kind = base["data"]["connections"][binding["connection_id"]]["kind"]
        assert (binding_id in stored["data"]["bindings"]) == (
            kind in [LETTERS[letter] for letter in mode]
        )
    for tag in legacy_loader.TAGS:
        state, _value = legacy_loader.load_entry(
            tag,
            stored["entry_id"],
            stored["data"],
            stored["options"],
            version=4,
            minor_version=stored["minor_version"],
        )
        assert state == "ok", (tag, mode)
    with pytest.raises(ValueError, match="unknown mode"):
        derive_entry(base, "AO")


# -------------------------------------------------------- the table (4.4)
def test_the_table_holds_the_twenty_changes_of_plan_4_4() -> None:
    """OA-T1c-S04: the transition table (tests/models/transitions.json) has
    one row for each ordered pair of the five modes, plan numbers T01-T20
    and catalog IDs OA-T-01 to OA-T-20 once each; applying its steps to the
    accesses of the start gives the end; only A and O exist for a K30; a
    row that needs a later package names it through its steps."""
    assert len(TABLE) == 20
    assert {(t.start, t.end) for t in TABLE} == set(itertools.permutations(MODES, 2))
    assert [t.row for t in TABLE] == [f"T{n:02d}" for n in range(1, 21)]
    assert sorted(t.catalog for t in TABLE) == [f"OA-T-{n:02d}" for n in range(1, 21)]
    for t in TABLE:
        letters = set(t.start)
        for step in t.steps:
            assert step in STEPS, step
            verb, _, kind = step.partition("_")
            letter = {"app": "A", "local": "L", "open_web_api": "O"}.get(kind)
            if verb == "add":
                letters.add(letter)
            elif verb == "remove":
                letters.discard(letter)
            elif step == "cloud_change_to_open_web_api":
                letters = (letters - {"A"}) | {"O"}
            elif step == "cloud_change_to_app":
                letters = (letters - {"O"}) | {"A"}
        assert "".join(m for m in "AOL" if m in letters) == t.end, t.row
        assert t.k30 == ({t.start, t.end} == {"A", "O"}), t.row
        assert 1 <= t.priority <= 3 and len(t.steps) in (1, 2)
    # The key entry of OA-4b and the cloud change of OA-7 are there: no row
    # waits for a step of a later package.
    assert not [t.row for t in TABLE + VARIANTS if t.missing]
    # Plan 4.4: T09 and T18 also by switching the Open Web API off.
    assert {(v.row, v.catalog, v.start, v.end, v.steps) for v in VARIANTS} == {
        ("T09b", "OA-T-09", "OL", "L", ("off_open_web_api",)),
        ("T18b", "OA-T-17", "O", "L", ("add_local", "off_open_web_api")),
    }


# ------------------------------------------------------- P1-P11 (8.5)
ROW = ("sensor", "000123:outdoor")
CONTROL = ("number", "000123:setpoint")
COUNTER = "sensor.heating_energy"


def _register(**changes: Any) -> Register:
    entities = {
        ROW: {
            "entity_id": "sensor.heating_outdoor",
            "name": None,
            "area_id": "garden",
            "labels": ("plant",),
            "disabled_by": None,
            "hidden_by": None,
            "icon": None,
            "device": (("bosch_buderus_heating", "000123"),),
        },
        CONTROL: {
            "entity_id": "number.heating_setpoint",
            "name": None,
            "area_id": None,
            "labels": (),
            "disabled_by": None,
            "hidden_by": None,
            "icon": None,
            "device": (("bosch_buderus_heating", "000123"),),
        },
    }
    states = {
        "sensor.heating_outdoor": {
            "state": "4.5",
            "unit": "°C",
            "state_class": "measurement",
            "device_class": "temperature",
            "restored": False,
        },
        "number.heating_setpoint": {
            "state": "21.0",
            "unit": "°C",
            "state_class": None,
            "device_class": None,
            "restored": False,
        },
    }
    devices = {
        (("bosch_buderus_heating", "000123"),): {
            "model": "Heating system",
            "model_id": None,
            "sw_version": "15.00.01",
            "hw_version": "K40RF_v1",
            "serial_number": None,
        }
    }
    register = Register(entities, states, devices)
    return replace(register, **changes)


def _clean(mode: str = "AL") -> TransitionEvidence:
    register = _register()
    return TransitionEvidence(
        mode=mode,
        before=register,
        after=_register(),
        window=Counts(local=4, app=12),
        samples={COUNTER: (10.0, 10.5, 11.0)},
        channels={"states": "sensor.heating_outdoor 4.5", "log": "started"},
        writes={"number.heating_setpoint": "app"},
        reloaded=_register(),
        restarted=_register(),
    )


def _entities(**rows: Any) -> dict:
    found = dict(_register().entities)
    for key, value in rows.items():
        found[(ROW if key == "row" else CONTROL)] = {
            **found[ROW if key == "row" else CONTROL],
            **value,
        }
    return found


def _broken(check: str) -> TransitionEvidence:
    """The clean evidence with one fault that only this check covers."""
    e = _clean()
    after = _register()
    if check == "P1":
        states = {**after.states}
        states["number.heating_setpoint"] = {
            **states["number.heating_setpoint"],
            "restored": True,
        }
        e.after = replace(after, states=states)
    elif check == "P2":
        e.after = replace(after, entities=_entities(row={"area_id": "cellar"}))
        e.reloaded = e.restarted = e.after
    elif check == "P3":
        states = {**after.states}
        states["sensor.heating_outdoor"] = {
            **states["sensor.heating_outdoor"],
            "unit": "K",
        }
        e.after = replace(after, states=states)
    elif check == "P4":
        e.samples = {COUNTER: (10.0, 0.0, 11.0)}
    elif check == "P5":
        states = {**after.states}
        states["number.heating_setpoint"] = {
            **states["number.heating_setpoint"],
            "state": "unavailable",
        }
        e.after = replace(after, states=states)
    elif check == "P6":
        e.window = Counts(local=4, app=12, open_web_api=3)
    elif check == "P7":
        e.warnings = ("Something odd happened",)
    elif check == "P8":
        from tests.helpers.mode_harness import MARKERS

        e.channels = {**e.channels, "storage": f"credentials {MARKERS[0]}"}
    elif check == "P9":
        e.writes = {"number.heating_setpoint": "open_web_api"}
    elif check == "P10":
        e.restarted = replace(
            after, entities=_entities(control={"entity_id": "number.x"})
        )
    elif check == "P10a":
        rows = {**after.entities, ("sensor", "000123:new"): after.entities[ROW]}
        e.reloaded = e.restarted = replace(after, entities=rows)
    elif check == "P11":
        devices = {
            key: {**value, "sw_version": None} for key, value in after.devices.items()
        }
        e.after = replace(after, devices=devices)
        e.reloaded = e.restarted = e.after
    return e


def test_clean_evidence_passes_every_check() -> None:
    """OA-T1c-S05: evidence of a change that moved nothing passes P1-P11;
    a value a device gains (None before) is no change of P11."""
    assert transition_failures(_clean()) == {}
    e = _clean()
    e.before = replace(
        e.before,
        devices={
            key: {**value, "hw_version": None}
            for key, value in e.before.devices.items()
        },
    )
    assert transition_failures(e) == {}


@pytest.mark.parametrize("check", list(CHECKS))
def test_each_check_finds_its_own_fault(check: str) -> None:
    """OA-T1c-S06: one fault for each of P1-P11 (a restored entity, a moved
    area, a changed unit, a counter through 0, a control unavailable, a
    request to the replaced cloud, a warning, a key marker, a write to the
    wrong server, a changed register after the restart, a row a reload
    adds, a lost firmware) is found by exactly that check."""
    assert set(transition_failures(_broken(check))) == {check}


def test_p9_finds_a_planned_call_that_was_not_made() -> None:
    """OA-T1c-S28 (RV-OA-7 K-R2-7): P9 fails when a control a service call
    was planned on (the one of the start or of the end) got none, even if
    the other control's call reached the right server; a refused call with a
    translated message counts as made."""
    e = _clean()
    e.write_targets = ("number.heating_start", "number.heating_setpoint")
    assert transition_failures(e, checks=("P9",)) == {
        "P9": ["number.heating_start: no service call made"]
    }
    e.write_errors = {"number.heating_start": "ServiceValidationError:blocked"}
    assert transition_failures(e, checks=("P9",)) == {}
    # As the harness records a refused call: in the writes without a server
    # and in write_errors. With a translated message it is no finding (ON-3:
    # the write limit of the Open Web API), without one it is.
    e.writes = {**e.writes, "number.heating_start": None}
    e.write_errors = {"number.heating_start": "HomeAssistantError:write_limited"}
    assert transition_failures(e, checks=("P9",)) == {}
    e.write_errors = {"number.heating_start": "HomeAssistantError:"}
    assert transition_failures(e, checks=("P9",)) == {
        "P9": [
            "number.heating_start: reached None, expected app",
            "number.heating_start: refused without a translated message"
            " (HomeAssistantError:)",
        ]
    }


def test_on_3_k1_p9_excuses_only_the_write_limit() -> None:
    """ON-3-K K1 (RV-ON-3): P9 takes only a call the write limit of the Open
    Web API refused (write_limited, write_limited_later) for one that reached
    no server by design; any other refusal with a translated message, the
    server's write_refused too, is a call that did not reach its server."""
    e = _clean("O")
    e.writes = {"number.heating_setpoint": None}
    for key in ("write_limited", "write_limited_later"):
        e.write_errors = {"number.heating_setpoint": f"HomeAssistantError:{key}"}
        assert transition_failures(e, checks=("P9",)) == {}, key
    for key in ("write_refused", "write_refused_precondition", "write_failed"):
        e.write_errors = {"number.heating_setpoint": f"HomeAssistantError:{key}"}
        assert transition_failures(e, checks=("P9",)) == {
            "P9": ["number.heating_setpoint: reached None, expected open_web_api"]
        }, key


async def test_on_3_k1_p9_reports_a_write_the_open_web_api_refuses(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, monkeypatch
) -> None:
    """ON-3-K K1 (RV-ON-3): at T04 (L -> O) the test cloud refuses every PUT
    with 403. The product names the refusal with a translated message
    (write_refused), but the call reached no server: P9 reports each control
    (before, P9 excused every refusal with a translated message and stayed
    green with a broken way of writing to the Open Web API)."""

    async def refused(self: SimulatedOpenWebApi, *_args: Any) -> Any:
        return self._respond(self._error(403), {})

    monkeypatch.setattr(SimulatedOpenWebApi, "_put", refused)
    t = next(row for row in SOURCE_ON_ROWS if row.row == "T04")
    evidence = await _run_row(
        hass,
        hass_storage,
        tmp_path,
        caplog,
        t,
        restart=False,
        source_on=True,
        hour_between=False,
    )
    assert evidence.write_errors, evidence.writes
    assert all(
        error.endswith(":write_refused") for error in evidence.write_errors.values()
    ), evidence.write_errors
    assert transition_failures(evidence, t.named, ("P9",)) == {
        "P9": [
            f"{entity_id}: reached None, expected open_web_api"
            for entity_id in sorted(evidence.write_errors)
        ]
    }


async def test_p9_calls_the_control_of_the_start_and_of_the_end(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, monkeypatch
) -> None:
    """OA-T1c-S28 (RV-OA-7 K-R2-7): when the control of the start is another
    one than the control of the end (here AL -> A, OA-T-07, with another
    number of the plant as the control of the start), both get their service
    call, both reach the cloud of the end and P9 holds; a call left out on
    the control of the start fails P9."""
    control_write = ModeHarness.control_write
    planned: list[Any] = []

    def other_at_start(self: ModeHarness) -> Any:
        found = control_write(self)
        if planned or found is None:
            planned.append(found)
            return found
        numbers = [
            row["entity_id"]
            for (platform, _unique_id), row in sorted(self.register().entities.items())
            if platform == "number"
            and row["entity_id"] != found[0]
            and (state := hass.states.get(row["entity_id"])) is not None
            and state.state not in ("unknown", "unavailable")
        ]
        state = hass.states.get(numbers[0])
        assert state is not None
        value = float(state.state)
        step = float(state.attributes.get("step") or 1)
        high = float(state.attributes.get("max", value + step))
        changed = value + step if value + step <= high else value - step
        planned.append((numbers[0], "number.set_value", {"value": changed}))
        return planned[-1]

    monkeypatch.setattr(ModeHarness, "control_write", other_at_start)
    t = next(row for row in TABLE if row.row == "T07")
    evidence = await _run_row(hass, hass_storage, tmp_path, caplog, t, restart=False)
    start, end = planned
    assert start is not None and end is not None and start[0] != end[0]
    assert evidence.write_targets == (start[0], end[0])
    assert transition_failures(evidence, t.named, ("P9",)) == {}


def test_the_rules_of_the_follow_up_find_their_faults() -> None:
    """OA-T1c-S28 (RV-OA-T1c W1-W3, K9): a change from an empty register
    fails "register"; P6 says "not measured" for the app token when the app
    goes; P9 fails with a cloud and no checked call and with a refusal
    without a translated message; P10 finds a placeholder after the reload;
    P10a leaves the rows of the slow local reads to OA-T1c-S25."""
    empty = _clean()
    empty.before = replace(empty.before, entities={})
    assert transition_failures(empty, checks=()) == {
        "register": ["nothing to check: no entity before the change"]
    }
    gone = _clean("L")
    gone.start, gone.window = "AL", Counts(local=4)
    assert transition_failures(gone, checks=("P6",)) == {
        "P6": ["app token refresh: not measured"]
    }
    silent = _clean()
    silent.writes = {}
    assert transition_failures(silent, checks=("P9",)) == {
        "P9": ["no service call checked for app"]
    }
    silent.writes = {"number.heating_setpoint": "app"}
    silent.write_errors = {"number.heating_setpoint": "HomeAssistantError:"}
    assert set(transition_failures(silent, checks=("P9",))) == {"P9"}
    silent.write_errors = {"number.heating_setpoint": "ServiceValidationError:x"}
    assert transition_failures(silent, checks=("P9",)) == {}
    restored = _clean()
    states = {**restored.after.states}
    states["number.heating_setpoint"] = {
        **states["number.heating_setpoint"],
        "restored": True,
    }
    restored.reloaded = replace(restored.after, states=states)
    assert set(transition_failures(restored, checks=("P10",))) == {"P10"}
    scan = _clean()
    rows = {
        **scan.after.entities,
        ("sensor", "000123:local_only:x"): scan.after.entities[ROW],
        ("sensor", "000123:y"): scan.after.entities[ROW],
        ("sensor", "000123:y:source_local"): scan.after.entities[ROW],
    }
    scan.reloaded = replace(scan.after, entities=rows)
    assert transition_failures(scan, checks=("P10a",)) == {}
    assert added_rows(scan, scan=True) == [
        "reload: 3 rows added ["
        "\"('sensor', '000123:local_only:x')\", \"('sensor', '000123:y')\", "
        "\"('sensor', '000123:y:source_local')\"]"
    ]


def test_named_exceptions_and_the_state_between_two_steps() -> None:
    """OA-T1c-S07: named entities, warnings and controls without source
    are no failure; a growing change may add entities but never lose one;
    the state between two steps is checked with P1-P8 only."""
    e = _clean()
    e.warnings = ("The access was removed",)
    states = {**e.after.states}
    states["number.heating_setpoint"] = {
        **states["number.heating_setpoint"],
        "state": "unavailable",
    }
    e.after = replace(e.after, states=states)
    named = Named(warnings=(r"access was removed",), no_source=(r".*:setpoint",))
    assert transition_failures(e, named) == {}
    grown = _clean()
    grown.after = replace(
        grown.after,
        entities={
            **grown.after.entities,
            ("sensor", "000123:new"): grown.after.entities[ROW],
        },
    )
    grown.reloaded = grown.restarted = grown.after
    assert set(transition_failures(grown)) == {"P1", "P2"}
    assert set(transition_failures(grown, Named(grows=True))) == {"P2"}  # duplicate ID
    lost = _clean()
    lost.after = replace(lost.after, entities={CONTROL: lost.after.entities[CONTROL]})
    lost.reloaded = lost.restarted = lost.after
    gone = transition_failures(lost, Named(grows=True))
    assert gone.get("P1") == [f"gone: {ROW}"]
    step = _broken("P9")
    step.writes = {}
    step.reloaded = None
    e = _clean()
    e.between = (step, _broken("P5"))
    assert set(transition_failures(e)) == {"P5 (between, step 2)"}


# --------------------------------------------------- golden column (8.10)
async def _get(session: aiohttp.ClientSession, url: str, **params: Any) -> None:
    async with session.get(url, headers={"x-api-key": DEFAULT_KEY}, params=params):
        pass


async def test_the_golden_adapter_counts_each_phase_and_finds_a_request_more() -> None:
    """OA-T1c-S08 (OA-P-11 frame): the requests of the simulator become the
    golden column per phase (single reads, bulk queries with their paths,
    platform lists); a request more than the fixed column is reported, one
    less is not."""
    paths = {
        "uri1": "/system/sensors/temperatures/outdoor_t1",
        "uri2": "/heatingCircuits/hc1/currentRoomSetpoint",
    }
    async with SimulatedOpenWebApi(
        gateways=[default_gateway(gateway_id="000123")]
    ) as sim:
        fixed, more = GoldenRequests(sim), GoldenRequests(sim)
        url = sim.gateway_url()
        async with aiohttp.ClientSession() as session:
            for golden, extra in ((fixed, False), (more, True)):
                golden._start = len(sim.journal)
                await _get(session, sim.base_url + "/gateways")
                await _get(session, url + BASIC_INFO)
                golden.phase("setup")
                await _get(session, url + QUERY, **paths)
                if extra:
                    await _get(session, url + BASIC_INFO)
                golden.phase("cycle")
    column = fixed.column()["open_web_api"]
    assert column["setup"]["platform"] == 1
    assert column["setup"]["single"] == {BASIC_INFO: 1}
    assert column["cycle"]["bulk_count"] == 1
    assert column["cycle"]["bulks"] == [sorted(paths.values())]
    assert column["cycle"]["reads"] == {path: 1 for path in paths.values()}
    assert surplus_requests(fixed.column(), fixed.column()) == []
    assert surplus_requests(fixed.column(), more.column()) == [
        f"cycle {BASIC_INFO}: 1 reads, fixed 0"
    ]
    assert surplus_requests(more.column(), fixed.column()) == []
    assert surplus_requests(
        {"open_web_api": {"night": column["cycle"]}}, more.column()
    ) == ["night: phase missing"]


# ------------------------------------------------- the matrix (plan 8.6)
def _row_id(t) -> str:
    return f"{t.row}-{t.catalog}-{t.start}-{t.end}"


def _row_marks(t) -> list[Any]:
    if t.missing:
        return [
            pytest.mark.xfail(
                strict=True, raises=StepMissing, reason=f"{', '.join(t.missing)}: steps"
            )
        ]
    return []


def _found(t) -> frozenset[str]:
    return frozenset(FOUND_TODAY.get(t.row, {}))


async def _run_row(
    hass,
    hass_storage,
    tmp_path,
    caplog,
    t,
    *,
    write: bool = True,
    restart: bool | tuple[str, ...] = True,
    source_on: bool = True,
    hour_between: bool = True,
    between_only: bool = False,
    ordered: bool = False,
    register_only: bool = False,
) -> TransitionEvidence:
    harness = mode_harness(
        hass,
        t.start,
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        source_on=source_on,
    )
    # From the start on, as OA-T1d-S21 (the set-up steps in the same way).
    harness.bridge.ordered = ordered
    async with harness:
        await harness.advance(300, step=60)
        evidence = await harness.change(
            t.steps,
            caplog=caplog,
            write=write,
            restart=restart,
            hour_between=hour_between,
            between_only=between_only,
            register_only=register_only,
        )
    if not between_only:
        assert evidence.mode == t.end
    return evidence


# The checks of the register after a reload and a new start. Each row runs
# its change once for the other checks and once per half of P10 (RESTARTS):
# every run lets the change settle for an hour per step, together they took
# over 20 s on a loaded runner (TL-20, RV-OA-7); each run still does the
# whole change of the row before its checks.
RESTART_CHECKS: Final = ("P10", "P10a")
CHANGE_CHECKS: Final = tuple(name for name in CHECKS if name not in RESTART_CHECKS)


def _of_half(name: str, texts: list[str], half: str | None) -> list[str]:
    """The findings of a check that belong to a half of P10 (each text of
    P10/P10a starts with its half; "register" and the others stay)."""
    if half is None or name.split(" ")[0] not in RESTART_CHECKS:
        return texts
    return [text for text in texts if text.startswith(f"{half}:")]


@pytest.mark.parametrize(
    "t",
    [pytest.param(t, id=_row_id(t), marks=_row_marks(t)) for t in SOURCE_OFF_ROWS],
)
async def test_every_change_of_the_table_keeps_p1_to_p11(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, t
) -> None:
    """OA-T1c-S09 (matrix of plan 8.6, rows OA-T-01 to OA-T-20 and the
    variants T09b, T18b): the change of the row runs in the harness from its
    start mode through its steps; the end is the mode of the row; P1-P9 and
    P11 hold after it, P1-P8 between two steps, with the named exceptions of
    the row; service calls on a control of the start and of the end reach
    the cloud of the end (P9). P10 and P10a run in the test of each half
    below. The checks a row fails today (FOUND_TODAY) are left to the strict
    xfail of OA-T1c-S21; all others run here. The rows with the Open Web API
    at the start or the end run in OA-T1d-S01, S02 and S17 (since OA-ON its
    source runs as offered)."""
    evidence = await _run_row(hass, hass_storage, tmp_path, caplog, t, restart=False)
    found = _found(t)
    failed = {
        name: text
        for name, text in transition_failures(evidence, t.named, CHANGE_CHECKS).items()
        if name.split(" ")[0] not in found
    }
    assert not failed, failed


@pytest.mark.parametrize(
    ("t", "half"),
    [
        pytest.param(t, half, id=f"{_row_id(t)}-{half}", marks=_row_marks(t))
        for t in SOURCE_OFF_ROWS
        for half in RESTARTS
    ],
)
async def test_every_change_of_the_table_keeps_its_register_on_reload_and_restart(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, t, half
) -> None:
    """OA-T1c-S09 (P10, P10a of the matrix, one test per half): after the
    whole change of the row (its steps, the hour after each, the service
    calls of P9) a reload of the entry or a new start keeps the register and
    adds no row, once the servers of the mode were asked again; the checks a
    row fails today are left to OA-T1c-S21."""
    evidence = await _run_row(
        hass, hass_storage, tmp_path, caplog, t, restart=(half,), register_only=True
    )
    found = _found(t)
    failed = {
        name: texts
        for name, found_texts in transition_failures(
            evidence, t.named, RESTART_CHECKS
        ).items()
        if name.split(" ")[0] not in found
        and (texts := _of_half(name, found_texts, half))
    }
    assert not failed, failed


@pytest.mark.parametrize(
    ("t", "check", "half"),
    [
        pytest.param(
            t,
            check,
            half,
            id=f"{_row_id(t)}-{check}" + (f"-{half}" if half else ""),
            marks=pytest.mark.xfail(
                strict=True, raises=AssertionError, reason=f"{package}: {check}"
            ),
        )
        for t in TABLE + VARIANTS
        for check, package in sorted(FOUND_TODAY.get(t.row, {}).items())
        for half in (RESTARTS if check in RESTART_CHECKS else (None,))
    ],
)
async def test_the_checks_found_today_still_fail(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, t, check, half
) -> None:
    """OA-T1c-S21 (RV-OA-T1c W4): each check a row fails today (FOUND_TODAY)
    in a strict xfail of its own naming the package that settles it; it
    turns red here as soon as that package makes the check hold. P10 in a
    strict xfail per half (reload, new start); the change runs whole, with
    the service calls only for P9 and a reload or new start only for P10."""
    evidence = await _run_row(
        hass,
        hass_storage,
        tmp_path,
        caplog,
        t,
        write=check == "P9",
        restart=(half,) if half else False,
        register_only=check in RESTART_CHECKS,
    )
    checks = [check] if check in CHECKS else []
    failed = {
        name: texts
        for name, found_texts in transition_failures(evidence, t.named, checks).items()
        if name.split(" ")[0] == check and (texts := _of_half(name, found_texts, half))
    }
    assert not failed, failed


def test_the_found_rows_name_real_checks_and_rows() -> None:
    """OA-T1c-S22: every entry of FOUND_TODAY is a row of the table or a
    variant that runs today, its checks exist and it names a package."""
    rows = {t.row: t for t in TABLE + VARIANTS}
    for row, found in FOUND_TODAY.items():
        assert row in rows and not rows[row].missing, row
        assert found and set(found) <= set(CHECKS) | {"register"}, row
        assert all(package.startswith("OA-") for package in found.values()), row


# ------------------------------------- the matrix with the source switched on
# RV-W5 W-2: the rows with the Open Web API at the start or the end run with
# its source on (OA-T1d: switched on in the harness before OA-ON; since OA-ON
# as the registry row offers it). What a row fails then (measured,
# OA-T1d), kind by kind with the package that settles it (RV-OA-T1d W-2, as
# MATRIX_PATTERNS of the model): a finding of the check of no kind of the
# row fails, so does a check of the row without kinds.
@dataclass(frozen=True, slots=True)
class Found:
    """A kind of finding of one check with the source on: the package that
    settles it, what it is and the pattern of its findings."""

    owner: str
    what: str
    pattern: str

    def of(self, texts: Iterable[str]) -> list[str]:
        return [text for text in texts if re.search(self.pattern, text)]


# OA-ON (ON-3) settled the kinds of the source as offered: P11 names "@app"
# in no_source of T06, T08, T13 and T17 (narrowed as RV-OA-7 K4 asks, the
# app's own controls boost and boost duration), P12 the wanted new entities
# of a change of the cloud (NAMED_KINDS of the harness, "named_added" of the
# table: local single entities, primary_flow_below_range, the recordings
# sensors, the source pairs, the app's rows, the start counters of the local
# plant view; 0f no. 28; LOCAL_VIEW_ROWS went with no. 26), and H-1 the
# values a change from the app to the Open Web API loses, each with its
# reason (the lists of the table: the holiday entities, the controls and
# readings outside the positive list, the readings the gateway of the test
# plant refuses and the values calculated from them; 0f no. 31, 32): P1
# checks both ways that exactly they are unavailable in the end mode.
# ON-2 settled HEAT_DEMAND_LOST (T02, T04) for L -> OL; for L -> O the Open
# Web API of the test plant offers /heatSources/actualHeatDemand since OA-ON
# P1b (the example document of its spec), so the reading stays.
# ON-2-T2: OA-LL-N11 (48e72416, start_from_inventory: no refused path and of
# the paths outside the positive list only those with an entity of the
# plant; OA-ON-4-S18) settled INVENTORY_OF_THE_PREVIOUS_CLOUD (T06, T17
# P10a: the calculated supply overshoot of the stored inventory after a
# reload or new start of OL; 4 XPASS after the merge of N11).
# ON-N4 settled ADDED_LOCAL_STALLS (T19 P1, owner OA-T1d, taken for a limit
# of the old bridge: the hot gas temperature of a local access added to O had
# no value once the cloud changed to the app): a product fault. The view that
# handed over to the next source built its local single entities again only
# from a current reading, so one between two reads became a stand-in without
# a source (K-4, managed_pointt.carry_over, local_only_forms; ON-N4-S03/S05).
# An example kind of a lost value for OA-T1d-S04.
LOST_KIND_EXAMPLE: Final = Found(
    "OA-T1d",
    "example: the lost value of one entity",
    r"^lost its value: sensor\.heating_heat_generator_1_hot_gas_temperature_tr6$",
)
# P3 of T09 and T09b (a local reading without a unit lost the unit and
# classes of its cloud) holds since the documents of the test plant carry
# type and unitOfMeasure (OA-T1d-S32).
FOUND_WITH_SOURCE: dict[str, dict[str, tuple[Found, ...]]] = {}
# The kinds a row shows only after the hour of its state between two steps
# (the local single entities of T11 exist only in its state between): their
# strict xfail runs the change with that hour (OA-T1d-S03). T18 and T18b
# needed it for the firmware update list only, which the Open Web API no
# longer asks (OA-ON-1).
_HOUR_BETWEEN: Final = frozenset({"T11"})


def _unknown_on(t, failed: Mapping[str, list[str]]) -> dict[str, list[str]]:
    """The findings of no kind of the row (FOUND_WITH_SOURCE), by check."""
    kinds = FOUND_WITH_SOURCE.get(t.row, {})
    left = {
        name: [
            text
            for text in texts
            if not any(kind.of([text]) for kind in kinds.get(name.split(" ")[0], ()))
        ]
        for name, texts in failed.items()
    }
    return {name: texts for name, texts in left.items() if texts}


def _why_on(t, checks: Iterable[str]) -> str:
    """The reason of a strict xfail of OA-T1d-S03: package, check and kind."""
    kinds = FOUND_WITH_SOURCE.get(t.row, {})
    return "; ".join(
        f"{kind.owner}: {check} {kind.what}"
        for check in checks
        for kind in kinds.get(check, ())
    )


def _two_steps(t) -> bool:
    return len(t.steps) > 1


@pytest.mark.parametrize("t", [pytest.param(t, id=_row_id(t)) for t in SOURCE_ON_ROWS])
async def test_every_change_keeps_p1_to_p11_with_the_source_on(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, t
) -> None:
    """OA-T1d-S01 (RV-W5): the change of a row with the Open Web API at
    its start or end, with the source of the Open Web API as offered since
    OA-ON: P1-P9 and P11 hold after it but for the findings of the
    kinds the row fails today with the source on (FOUND_WITH_SOURCE, strict
    xfails of OA-T1d-S03). A state between two steps only settles here; its
    hour and P1-P8 on it are OA-T1d-S17 (TL-20, RV-OA-T1d W-5)."""
    evidence = await _run_row(
        hass,
        hass_storage,
        tmp_path,
        caplog,
        t,
        restart=False,
        source_on=True,
        hour_between=False,
    )
    failed = {
        name: texts
        for name, texts in transition_failures(evidence, t.named, CHANGE_CHECKS).items()
        if "(between" not in name
    }
    unknown = _unknown_on(t, failed)
    assert not unknown, unknown


@pytest.mark.parametrize(
    "t", [pytest.param(t, id=_row_id(t)) for t in SOURCE_ON_ROWS if _two_steps(t)]
)
async def test_every_state_between_two_steps_keeps_p1_to_p8_with_the_source_on(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, t
) -> None:
    """OA-T1d-S17 (RV-OA-T1d W-5): the state between the two steps of such a
    row, with the source switched on, after its hour: P1-P8 hold against the
    register before the change but for the findings of the kinds of
    FOUND_WITH_SOURCE (the last step does not run: OA-T1d-S01 checks the
    end)."""
    evidence = await _run_row(
        hass,
        hass_storage,
        tmp_path,
        caplog,
        t,
        write=False,
        restart=False,
        source_on=True,
        between_only=True,
    )
    assert len(evidence.between) == len(t.steps) - 1
    assert evidence.mode != t.end, evidence.mode
    failed = {
        name: texts
        for name, texts in transition_failures(
            evidence, t.named, CHECKS_BETWEEN
        ).items()
        if "(between" in name
    }
    unknown = _unknown_on(t, failed)
    assert not unknown, unknown


@pytest.mark.parametrize(
    ("t", "half"),
    [
        pytest.param(t, half, id=f"{_row_id(t)}-{half}")
        for t in SOURCE_ON_ROWS
        for half in RESTARTS
    ],
)
async def test_every_change_keeps_its_register_with_the_source_on(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, t, half
) -> None:
    """OA-T1d-S02 (RV-W5): after the whole change of such a row with the
    source switched on, a reload or a new start keeps the register and adds
    no row (P10, P10a; one half per test) but for the findings of the kinds
    of FOUND_WITH_SOURCE. A state between two steps only settles here (120 s,
    not an hour): rows its hour would add (the slow local scan) are not in
    the register then, so whether they stay after a reload or new start is
    checked with the source off only (OA-T1c-S09)."""
    # No service call and no hour in a state between two steps: P9 and the
    # state between are checks of OA-T1d-S01 and S17; with them the two-step
    # rows took nearly the 20 s of TL-20 (OA-T1d-N0).
    evidence = await _run_row(
        hass,
        hass_storage,
        tmp_path,
        caplog,
        t,
        write=False,
        restart=(half,),
        source_on=True,
        hour_between=False,
        register_only=True,
    )
    failed = {
        name: texts
        for name, found_texts in transition_failures(
            evidence, t.named, RESTART_CHECKS
        ).items()
        if (texts := _of_half(name, found_texts, half))
    }
    unknown = _unknown_on(t, failed)
    assert not unknown, unknown


def _found_parts(t) -> list[tuple[tuple[str, ...], str | None]]:
    """The runs of OA-T1d-S03 of a row: the checks of the change at once, and
    those of a reload or new start per half."""
    checks = sorted(FOUND_WITH_SOURCE.get(t.row, {}))
    change = tuple(check for check in checks if check not in RESTART_CHECKS)
    restart = tuple(check for check in checks if check in RESTART_CHECKS)
    parts: list[tuple[tuple[str, ...], str | None]] = [(change, None)] if change else []
    return parts + [(restart, half) for half in RESTARTS if restart]


@pytest.mark.parametrize(
    ("t", "checks", "half"),
    [
        pytest.param(
            t,
            checks,
            half,
            id=f"{_row_id(t)}-{'-'.join(checks)}" + (f"-{half}" if half else ""),
            marks=pytest.mark.xfail(
                strict=True, raises=AssertionError, reason=_why_on(t, checks)
            ),
        )
        for t in SOURCE_ON_ROWS
        for checks, half in _found_parts(t)
    ],
)
async def test_the_checks_found_with_the_source_on_still_fail(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, t, checks, half
) -> None:
    """OA-T1d-S03 (RV-W5, RV-OA-T1d W-2): what a row fails today with the
    source switched on, in a strict xfail per row (the checks of a reload or
    new start per half) naming each kind and the package that settles it:
    every kind of FOUND_WITH_SOURCE of the row is still found (else it fails
    outright, the kind is settled), and it turns red as soon as no finding of
    any kind is left. One run per row (TL-20, RV-OA-T1d W-5), with the
    service calls as in OA-T1d-S01; the state between two steps only
    settles but where a kind needs its hour."""
    evidence = await _run_row(
        hass,
        hass_storage,
        tmp_path,
        caplog,
        t,
        restart=(half,) if half else False,
        source_on=True,
        hour_between=t.row in _HOUR_BETWEEN,
        register_only=half is not None,
    )
    texts: dict[str, list[str]] = {}
    for name, found_texts in transition_failures(evidence, t.named, checks).items():
        texts.setdefault(name.split(" ")[0], []).extend(
            _of_half(name, found_texts, half)
        )
    kinds = FOUND_WITH_SOURCE[t.row]
    settled = [
        f"{check}: {kind.what}"
        for check in checks
        for kind in kinds[check]
        if not kind.of(texts.get(check, []))
    ]
    if settled:
        pytest.fail(f"no longer found (FOUND_WITH_SOURCE): {settled}")
    found = {
        check: [text for kind in kinds[check] for text in kind.of(texts[check])]
        for check in checks
    }
    assert not any(found.values()), found


def _shown(
    entity_ids: Iterable[str],
    *,
    sourceless: bool = False,
    local: Iterable[str] = (),
    source_local: Iterable[str] = (),
) -> Register:
    """A register of sensors with a value, or of stand-ins without a source
    (``local``: local single entities; ``source_local``: pairs with the
    local source, keyed as the product does: gateway, logical value,
    source)."""
    local, source_local = set(local), set(source_local)

    def key(entity_id: str) -> str:
        if entity_id in local:
            return f"000123:local_only:{entity_id}"
        if entity_id in source_local:
            name = entity_id.removeprefix("sensor.heating_")
            return f"000123:gateway:{name}:source_local"
        return entity_id

    return Register(
        {
            ("sensor", key(entity_id)): {"entity_id": entity_id, "disabled_by": None}
            for entity_id in entity_ids
        },
        {
            entity_id: {
                "state": "unavailable" if sourceless else "21.5",
                "restored": False,
                "sourceless": sourceless,
            }
            for entity_id in entity_ids
        },
        {},
    )


def test_oa_t1d_s18_a_value_that_loses_its_source_is_a_finding() -> None:
    """OA-T1d-S18 (RV-OA-T1d W-4, rounds 2 to 4): an entity that showed a
    value before a change and is a stand-in without a source after it is a
    finding of P1 ("lost its value"), but the app's own controls once the
    app leaves, every entity once the last cloud goes and a local single
    entity once the local access goes (their clean-up is OA-11b). A row the
    local access of the end mode feeds keeps its value when the last cloud
    goes: a pair with the local source (its key as the product makes it)
    whenever the end mode has a local access, a local single entity if its
    path was read while the change ran; one whose path the local plant does
    not offer may lose it (3.16)."""
    boost = "switch.heating_heating_circuit_1_boost"
    demand = "sensor.heating_heat_generator_current_heat_demand"
    pair = "sensor.heating_outdoor_temperature"
    room = "sensor.heating_room_device_1_room_temperature"
    shown = (boost, demand, pair, room)
    before = _shown(shown, local=(room,), source_local=(pair,))
    after = _shown(shown, sourceless=True, local=(room,), source_local=(pair,))
    assert ("sensor", "000123:gateway:outdoor_temperature:source_local") in (
        before.entities
    )
    read = frozenset({f"/{room}"})

    def lost(start: str, mode: str, read_locally: frozenset[str] = read) -> list[str]:
        evidence = TransitionEvidence(
            mode=mode,
            before=before,
            after=after,
            start=start,
            read_locally=read_locally,
        )
        return [text for text in p1(evidence, Named()) if text.startswith("lost")]

    def texts(*entity_ids: str) -> list[str]:
        return [f"lost its value: {entity_id}" for entity_id in entity_ids]

    assert lost("L", "OL") == texts(demand, pair, room, boost)
    assert lost("AL", "OL") == lost("A", "O") == texts(demand, pair, room)
    assert lost("OL", "O") == texts(demand, pair, boost)
    # Fed by the local access that stays: they keep their value.
    assert lost("OL", "L") == lost("AL", "L") == texts(pair, room)
    # A path the local plant does not offer: no source left (3.16); the pair
    # stays with the local access of the end mode.
    assert lost("OL", "L", frozenset()) == lost("AL", "L", frozenset()) == texts(pair)
    # Without a local access at the end the pair has no source left either.
    assert lost("OL", "", frozenset()) == []
    assert lost_values(TransitionEvidence(mode="OL", before=before, after=before)) == []
    assert may_lose_source(
        TransitionEvidence(mode="O", before=before, after=after, start="AL"), boost
    )


def test_the_rows_found_with_the_source_on_name_real_checks(monkeypatch) -> None:
    """OA-T1d-S04: every entry of FOUND_WITH_SOURCE is a row with the Open
    Web API at its start or end, its checks exist and each kind names a
    package of the plan, what it is and a pattern; a finding of a check of
    the row that is of no kind is reported (RV-OA-T1d W-2)."""
    rows = {t.row: t for t in SOURCE_ON_ROWS}
    for row, found in FOUND_WITH_SOURCE.items():
        assert row in rows, row
        assert found and set(found) <= set(CHECKS), row
        for kinds in found.values():
            assert kinds, row
            assert all(
                kind.owner in {"OA-ON", "OA-LL", "OA-11b", "OA-11c", "OA-T1d"}
                and kind.what
                for kind in kinds
            ), row
            for kind in kinds:
                re.compile(kind.pattern)
    t = rows["T19"]
    failed = {
        "P7": ["warning: Optional PointT fault-resource discovery failed; x"],
        "P5 (between, step 1)": [
            "switch.heating_heating_circuit_1_boost: unavailable",
            "climate.heating_heating_circuit_1: unavailable",
        ],
        "P1": ["new: ('sensor', '000123:recordings:x')"],
    }
    # The warning of the fault-resource discovery is no kind any more
    # (OA-ON-1), the boost control without a source and the recordings
    # sensors are none since OA-ON (no_source and named_added of the table):
    # findings again.
    assert _unknown_on(t, failed) == failed
    # The kinds of a lost value cover their entity in their rows only
    # (RV-OA-T1d round 3): another entity in their row and their entity in
    # another row stay findings (an example kind in T19: ON-N4 settled the
    # last kind of the table).
    own = "lost its value: sensor.heating_heat_generator_1_hot_gas_temperature_tr6"
    other = "lost its value: sensor.heating_room_device_1_room_temperature"
    monkeypatch.setitem(FOUND_WITH_SOURCE, "T19", {"P1": (LOST_KIND_EXAMPLE,)})
    for row in ("T19", "T06"):
        failed = {"P1": [own, other]}
        known = [] if row == "T19" else [own]
        assert _unknown_on(rows[row], failed) == {"P1": [*known, other]}, row


# ------------------------------------------------- OA-ON-3: with the source on
# ON-3 (H-1, 0f no. 31): after a change from the app to the Open Web API with
# the local access (T06) the source of the Open Web API took over the app's
# values of the paired readings its gateway does not offer (no document of
# the test plant) from the view of the app that hands over. Up to OA-LL-N16
# it asked each path once in its first cycle and got 404, but that refusal
# did not count (no other reading answered in that cycle), and as the local
# access gives the readings (0f no. 26) the path was never asked again: the
# snapshot stayed "fresh" with the app's value, and once the local reading
# ran out the entity showed it as the cloud's (measured with every timer at
# its own time, bridge.ordered, in each run). Since OA-LL-N15/N16 the 404 of
# the first discovery refuses such a path of the app at once.
APP_VALUES_KEPT: Final = {
    "sensor:gateway:modulation": "/heatSources/actualModulation",
    "sensor:gateway:supply_temperature": "/heatSources/actualSupplyTemperature",
    "sensor:heatingCircuits:hc1:currentRoomSetpoint": (
        "/heatingCircuits/hc1/currentRoomSetpoint"
    ),
    # ON-N1: the local plant of the harness answers the operating status as
    # a K40 does (a text, CAPTURED_TEXTS), so it is such a reading as well.
    "sensor:gateway:heating_status": "/heatingCircuits/hc1/overallStatus",
    "sensor:gateway:hot_water_status": "/dhwCircuits/dhw1/overallStatus",
}


async def test_oa_on_3_s01_no_value_of_the_app_stays_for_a_path_without_offer(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-ON-3-S01 (H-1, 0f no. 31, LL-N15/N16): after AL -> OL (T06),
    with every timer at its own time, the paired readings the local
    access gives (0f no. 26) and the gateway of the Open Web API does not
    offer are never an available reading of the source of the Open Web API
    from the change on (the app's value is not kept), and what their
    entities show is the local reading or nothing, checked each minute for
    six minutes; the local reading of each of them is shown at some point."""
    harness = mode_harness(hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path)
    harness.bridge.ordered = True
    kept: dict[str, list[float]] = {}
    shown: dict[str, list[Any]] = {}
    local_shown: set[str] = set()
    async with harness:
        await harness.advance(300, step=60)
        documents = set(harness.simulator.gateway.documents)
        assert not set(APP_VALUES_KEPT.values()) & documents
        await harness.run_step("cloud_change_to_open_web_api")
        assert harness.current_mode() == "OL"
        for _ in range(6):
            await harness.advance(60, step=60)
            (source,) = [
                coordinator
                for coordinator in harness.sources().values()
                if isinstance(coordinator, managed_open_web_api.OpenWebApiCoordinator)
            ]
            now = harness.clock.monotonic()
            for path in APP_VALUES_KEPT.values():
                snapshot = (source.data or {}).get(path)
                if snapshot is not None and snapshot.available:
                    kept.setdefault(path, []).append(now)
                display = source.display_snapshot(path)
                if display is None or not display.available:
                    continue
                if display.source is SnapshotSource.LOCAL:
                    local_shown.add(path)
                else:
                    shown.setdefault(path, []).append(display.source)
    assert kept == {}, kept
    assert shown == {}, shown
    # Each of the readings, not just one of them (RV-ON-N1 H2).
    missing = set(APP_VALUES_KEPT.values()) - local_shown
    assert not missing, f"never shown from the local access: {sorted(missing)}"


def test_oa_on_3_s02_exactly_the_values_of_the_list_are_lost() -> None:
    """OA-ON-3-S02 (H-1, RV-ON-2 round 5 (a) to (d), 0f no. 31): P1 reports
    a value that is unavailable with its object after a change
    ("unavailable"), but one of the list of the row with its reason; in the
    end mode a value of the list still shown, also as "unknown", is a finding
    ("still shown", frozen instead of lost); in a state between, a value of the list may
    still be shown. P5 leaves a control of the list to P1. Only once the
    hour of the change ran, and with the old bridge not for a reading only
    the local access gives at the end."""
    lost, other, shown = (
        "sensor.heating_lost",
        "sensor.heating_other",
        "sensor.heating_shown",
    )
    control = "number.heating_control"
    before = _shown((lost, other, shown))
    rows = {
        **before.entities,
        ("number", "000123:x:control"): {"entity_id": control, "disabled_by": None},
    }
    value = {"state": "21.5", "restored": False, "sourceless": False}
    gone = {"state": STATE_UNAVAILABLE, "restored": False, "sourceless": False}
    before = Register(rows, {**before.states, control: value}, {})
    after = Register(rows, {lost: gone, other: gone, shown: value, control: gone}, {})
    names = list_names(before)
    named = Named(
        lost=((names[control], "c"), (names[lost], "a"), (names[shown], "b")),
        lost_in="O",
    )
    evidence = TransitionEvidence(
        mode="O", before=before, after=after, start="A", window_step=60.0
    )
    assert p1(evidence, named) == [
        f"unavailable: {other}",
        f"still shown: {shown} (b)",
    ]
    # ON-N1 (B3): the list names an entity by its unique ID, not by its
    # entity ID; one under another entity ID (the device was named after the
    # heat generator) is still found and judged ...
    renamed = "sensor.heating_generator_shown"
    moved = Register(
        {
            **rows,
            ("sensor", shown): {"entity_id": renamed, "disabled_by": None},
        },
        {**{k: v for k, v in after.states.items() if k != shown}, renamed: value},
        {},
    )
    assert p1(replace(evidence, after=moved), named) == [
        f"unavailable: {other}",
        f"still shown: {renamed} (b)",
    ]
    # ... and one the end mode lacks is no value shown but a finding of its
    # own.
    lacking = Register(
        {k: v for k, v in rows.items() if k != ("sensor", shown)},
        {k: v for k, v in after.states.items() if k != shown},
        {},
    )
    assert p1(replace(evidence, after=lacking), named) == [
        f"gone: {('sensor', shown)}",
        f"unavailable: {other}",
        f"missing: {names[shown]} (b)",
    ]
    # "unknown" in the end mode is a value still shown (the strict reading,
    # RV-ON-N1 H4): the entity has an object, and the value of the list did
    # not turn unavailable as its loss asks.
    unknown = {"state": STATE_UNKNOWN, "restored": False, "sourceless": False}
    blank = replace(after, states={**after.states, shown: unknown})
    assert p1(replace(evidence, after=blank), named) == [
        f"unavailable: {other}",
        f"still shown: {shown} (b)",
    ]
    # A registered entity without a state shows no value either (P1 names it
    # as an entity without an object).
    stateless = replace(
        after, states={k: v for k, v in after.states.items() if k != shown}
    )
    assert p1(replace(evidence, after=stateless), named) == [
        f"no object: {shown}",
        f"unavailable: {other}",
    ]
    assert p5(evidence, named) == []
    assert p5(evidence, Named()) == [f"{control}: unavailable"]
    # Between two steps (another mode than the end) a value of the list may
    # still be shown.
    assert p1(replace(evidence, mode="OL"), named) == [f"unavailable: {other}"]
    # Without the list every lost value is a finding.
    assert p1(evidence, Named()) == [
        f"unavailable: {name}" for name in sorted((lost, other))
    ]
    # No change of the accesses (an outage, a reload): no loss of a change.
    assert p1(replace(evidence, start="O"), Named()) == []
    # Within minutes of the change (no hour ran) nothing is judged yet.
    assert p1(replace(evidence, window_step=0.0), Named()) == []
    # With the old bridge a reading only the local access gives at the end
    # is not judged; one a cloud of the end offers, or with every timer on
    # time, it is.
    paths = {lost: "/heatSources/lost", other: "/heatSources/other"}
    local = replace(
        evidence, mode="OL", local_on_time=False, after=replace(after, paths=paths)
    )
    assert p1(local, Named()) == []
    offered = frozenset(paths.values())
    assert p1(replace(local, cloud_paths=offered), Named()) == [
        f"unavailable: {name}" for name in sorted((lost, other))
    ]
    assert p1(replace(local, local_on_time=True), Named()) == [
        f"unavailable: {name}" for name in sorted((lost, other))
    ]


def test_oa_on_3_s03_the_lists_of_the_table_name_a_reason_each() -> None:
    """OA-ON-3-S03 (H-1, RV-ON-2 round 5 (b), (c)): the rows from the app to
    the Open Web API name their lost values with a reason each (the offer of
    the test cloud: no document of the gateway of the test plant, outside
    the positive list, calculated from such a path); with the local access
    at the end the readings only the local access has are not on the
    list (they are shown, OA-ON-3-S01); the other rows name none. The wanted
    new entities (P12) are kinds of NAMED_KINDS."""
    rows = {t.row: t for t in TABLE + VARIANTS}
    to_o = dict(rows["T08"].named.lost)
    assert dict(rows["T13"].named.lost) == to_o and len(to_o) == 47
    for row in ("T06", "T17"):
        with_local = dict(rows[row].named.lost)
        assert to_o.keys() - with_local.keys() == set(APP_VALUES_KEPT), row
        assert with_local.keys() <= to_o.keys(), row
    assert set(to_o.values()) <= set(LOST_REASONS.values())
    paths = default_gateway(gateway_id=GATEWAY_ID).documents
    assert not set(APP_VALUES_KEPT.values()) & set(paths)
    assert {row for row, t in rows.items() if t.named.lost} == {
        "T06",
        "T08",
        "T13",
        "T17",
    }
    kinds = {kind.pattern for kind in NAMED_KINDS.values()}
    assert all({kind.pattern for kind in t.named.added} <= kinds for t in rows.values())
    assert all(kind.why for kind in NAMED_KINDS.values())


def test_on_3_k2_app_rows_are_rows_of_paths_the_open_web_api_lacks() -> None:
    """ON-3-K K2 (RV-ON-3): "@APP_ROWS" names only the new rows of paths the
    Open Web API of the test plant does not offer (open_web_api_paths), rows
    calculated from one (Register.made_from) and the values on the list of
    what it lacks (the pressure status: its range is no path of the offer,
    the product names only the pressure as its reading). After a change to
    the app (T14, O -> A) a second entity of a path the Open Web API offers
    is a new row P1 reports."""
    t = next(row for row in TABLE if row.row == "T14")
    outdoor = "/system/sensors/temperatures/outdoor_t1"
    pressure = "/heatSources/systemPressure"
    compressor = "/heatSources/compressor/status"
    before = _register()
    holiday = ("sensor", "000123:holidayModes:hm1")
    double = ("sensor", "000123:system:sensors:temperatures:outdoor_t1:app")
    status = ("sensor", "000123:system_pressure_status")
    average = ("sensor", "000123:outdoor_average")
    names = {
        holiday: "sensor.heating_holiday",
        double: "sensor.heating_outdoor_2",
        status: "sensor.heating_pressure_status",
        average: "sensor.heating_outdoor_average",
    }
    row, state = before.entities[ROW], before.states["sensor.heating_outdoor"]
    after = replace(
        before,
        entities={
            **before.entities,
            **{key: {**row, "entity_id": name} for key, name in names.items()},
        },
        states={**before.states, **{name: state for name in names.values()}},
        paths={
            names[double]: outdoor,
            names[status]: pressure,
            names[average]: outdoor,
        },
        made_from={
            names[status]: frozenset({pressure}),
            names[average]: frozenset({outdoor, compressor}),
        },
    )
    e = TransitionEvidence(
        mode="A",
        before=before,
        after=after,
        start="O",
        open_web_api_paths=frozenset({outdoor, pressure}),
    )
    assert p1(e, t.named) == [f"new: {double}"]
    # With every reading of the average offered it is a second entity too.
    offered = replace(e, open_web_api_paths=e.open_web_api_paths | {compressor})
    assert p1(offered, t.named) == [f"new: {key}" for key in sorted((average, double))]


def test_oa_on_3_s04_app_names_only_controls_no_source_has() -> None:
    """OA-ON-3-S04 (P11, RV-OA-7 K4): "@app" in no_source exempts a control
    of the app from P5 once the app leaves only if no source of the end mode
    has its path: one the cloud of the end mode offers or the local access
    reads is blocked, never unavailable (3.16), so it stays a finding."""
    boost = "switch.heating_heating_circuit_1_boost"
    key = ("switch", "000123:heatingCircuits:hc1:boostMode:control")
    rows = {key: {"entity_id": boost, "disabled_by": None}}
    value = {"state": "on", "restored": False, "sourceless": False}
    gone = {"state": STATE_UNAVAILABLE, "restored": False, "sourceless": False}
    path = "/heatingCircuits/hc1/boostMode"
    before = Register(rows, {boost: value}, {}, paths={boost: path})
    after = Register(rows, {boost: gone}, {}, paths={boost: path})
    named = Named(no_source=("@app",))
    evidence = TransitionEvidence(mode="O", before=before, after=after, start="A")
    assert p5(evidence, named) == []
    found = [f"{boost}: unavailable"]
    assert p5(replace(evidence, cloud_paths=frozenset({path})), named) == found
    assert p5(replace(evidence, read_locally=frozenset({path})), named) == found
    # Only when the app leaves: from O the token exempts nothing.
    assert p5(replace(evidence, start="O"), named) == found


def test_oa_on_3_s07_p6_finds_a_request_without_a_purpose() -> None:
    """OA-ON-3-S07 (INV-36, TOR-Z2): P6 fails when a request of the Open
    Web API was asked for without a purpose (the request gates of the
    harness count them)."""
    e = _clean("OL")
    e.window = Counts()
    assert transition_failures(e, checks=("P6",)) == {}
    e.unclassified = 2
    assert transition_failures(e, checks=("P6",)) == {
        "P6": ["open_web_api: 2 requests without a purpose"]
    }


@pytest.mark.parametrize("mode", ["O", "OL"])
async def test_oa_on_3_s08_every_request_of_the_open_web_api_names_its_purpose(
    hass, enable_custom_integrations, hass_storage, tmp_path, mode
) -> None:
    """OA-ON-3-S08 (INV-36, TOR-Z2): in O and OL over an hour (the
    discovery, the probe of the fault sources, the main and slow readings)
    the request gate of the Open Web API admitted requests, none of them
    without a purpose; the rows of the table check the same in P6."""
    async with mode_harness(
        hass, mode, hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(3600, step=60)
        assert harness.gates, "no request gate of the Open Web API"
        booked = sum(
            amount
            for gate in harness.gates
            for scope in gate.diagnostics()["scopes"]
            for amount in scope["own_24h"].values()
        )
        unclassified = harness.unclassified()
    assert booked > 0, "the gate admitted nothing"
    assert unclassified == 0, unclassified


async def test_oa_on_3_s09_the_open_web_api_shows_the_heat_demand(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-ON-3-S09 (OA-ON P1b): the Open Web API of the test plant offers
    /heatSources/actualHeatDemand (the example document of its spec), so a
    plant on the Open Web API alone shows the heat demand. Without the
    document the reading is excused in the rows of the table (the offer of
    the test cloud is the yardstick of H-1), so this checks it directly."""
    demand = "sensor.heating_heat_generator_current_heat_demand"
    async with mode_harness(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(600, step=60)
        state = hass.states.get(demand)
    assert state is not None, demand
    assert state.state not in (STATE_UNAVAILABLE, STATE_UNKNOWN), state


async def test_oa_on_n1_s01_the_local_plant_view_keeps_the_enum_of_the_status(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-ON-N1-S01 (B4 of ON-3): the local plant of the harness answers the
    operating status of a circuit as the capture of a K40 has it (a text of
    its enum, ``CAPTURED_TEXTS``), so once the app leaves and the local plant
    view serves it alone (A -> AL -> L, two reloads) the sensor keeps the
    device class enum and its options and gets no state class, for the
    heating circuit and the hot water circuit (RV-ON-N1 H1). Answered as
    the number 21 it became a measurement sensor without its enum (P3), and
    a later change to the Open Web API logged an undeclared enum value (P7)."""
    statuses = (
        "sensor.heating_heating_circuit_1_operating_status",
        "sensor.heating_hot_water_1_operating_status",
    )
    harness = mode_harness(hass, "A", hass_storage=hass_storage, tmp_path=tmp_path)
    harness.bridge.ordered = True
    async with harness:
        await harness.advance(120, step=60)
        before = {}
        for status in statuses:
            entry = er.async_get(hass).async_get(status)
            assert entry is not None and entry.original_device_class == "enum", status
            before[status] = entry.capabilities
        for step in ("add_local", "remove_app"):
            await harness.run_step(step)
            await harness.advance(120, step=60)
        for _ in range(2):
            await harness.reload_and_restart(("reload",))
            await harness.advance(120, step=60)
        rows = {status: er.async_get(hass).async_get(status) for status in statuses}
        states = {status: hass.states.get(status) for status in statuses}
    assert harness.current_mode() == "L"
    for status in statuses:
        row, state = rows[status], states[status]
        assert row is not None and row.original_device_class == "enum", row
        assert row.capabilities == before[status], row.capabilities
        assert state is not None and state.state in state.attributes["options"], state
        assert "state_class" not in state.attributes, state


async def test_oa_on_n1_s04_no_value_of_the_list_is_shown_after_the_change(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-ON-N1-S04 (B3 of ON-3, N18): a plant that had the local access
    alone gets the app (OL -> L -> AL -> A, a reload) and changes to the
    Open Web API (T08). Its entities are named after the heat generator, not
    the heat pump, and P1 finds them on the list of the row by unique ID;
    from the first minute on none of them shows a value (the first refusal
    ends the app's value). Before N18 the current modulation, the supply
    temperature and the operating status of the hot water showed the app's
    value up to minute 3, eight energy values still in minute 7."""
    (t08,) = [t for t in TABLE if t.row == "T08"]
    harness = mode_harness(hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path)
    found: dict[int, list[str]] = {}
    async with harness:
        await harness.advance(300, step=60)
        for step in ("remove_open_web_api", "add_app", "remove_local"):
            await harness.run_step(step)
            await harness.advance(420, step=60)
        await harness.reload_and_restart(("reload",))
        await harness.advance(420, step=60)
        before = harness.register()
        await harness.run_step("cloud_change_to_open_web_api")
        assert harness.current_mode() == "O"
        for minute in range(1, 8):
            await harness.advance(60, step=60)
            after = harness.register()
            evidence = TransitionEvidence(
                mode="O", before=before, after=after, start="A"
            )
            if shown := [
                text
                for text in p1(evidence, t08.named)
                if text.startswith(("still shown", "missing"))
            ]:
                found[minute] = shown
    assert "sensor.heating_heat_generator_current_modulation" in after.states
    assert "sensor.heating_heat_pump_current_modulation" not in after.states
    assert not found, found


# ------------------------------------------------------ OA-T-29 (INV-28)
CLOUD_WAYS = {
    "AL-OL": ("AL", ("cloud_change_to_open_web_api",)),
    "A-O": ("A", ("cloud_change_to_open_web_api",)),
    "OL-AL": ("OL", ("cloud_change_to_app",)),
    "O-A": ("O", ("cloud_change_to_app",)),
    # The same directions through a state between two steps (B-054).
    "AL-O": ("AL", ("cloud_change_to_open_web_api", "remove_local")),
    "OL-A": ("OL", ("cloud_change_to_app", "remove_local")),
    "A-OL": ("A", ("add_local", "cloud_change_to_open_web_api")),
    "O-AL": ("O", ("add_local", "cloud_change_to_app")),
}


# OA-T-29: no value is unavailable for some time of the clock on any of the
# eight ways since ON-2 (P5, INV-28: OA-ON-2-S01 to S03, S17 to S21). The
# listener here also sees a state written for a moment: the entity platform
# removes the entity of the old source and adds that of the new one when the
# published source changes, so 38 to 46 entities (gateway reachable, system
# fault, climate, notifications, controls) write unavailable for a moment on
# every way (no time of the clock passes; ON-3 measured with OA-ON-2's
# spells: none longer than 0.5 s but the readings only the local access
# gives under the old bridge). That rest is K4_REST/P6-P7 of OA-ON-2-S02 and
# OA-5a-N4-S18, owner OA-ON (managed_platforms.py). The values a change to
# the Open Web API loses for good (H-1, the lists of the row of the way in
# the table, 0f no. 31) are unavailable by design.
CLOUD_WAYS_FOUND: dict[str, str] = dict.fromkeys(CLOUD_WAYS, "OA-ON")
CLOUD_WAYS_REASON: dict[str, str] = dict.fromkeys(
    CLOUD_WAYS,
    "K4_REST: the entity platform writes unavailable for a moment when the"
    " published source changes",
)


@pytest.mark.parametrize(
    "way",
    [
        pytest.param(
            way,
            marks=pytest.mark.xfail(
                strict=True,
                raises=AssertionError,
                reason=f"{CLOUD_WAYS_FOUND[way]} ({CLOUD_WAYS_REASON[way]})",
            ),
        )
        if way in CLOUD_WAYS_FOUND
        else way
        for way in CLOUD_WAYS
    ],
)
async def test_oa_t_29_no_value_goes_unavailable_while_the_cloud_changes(
    hass, enable_custom_integrations, hass_storage, tmp_path, way
) -> None:
    """OA-T-29 (B-054), OA-T1c-S10: over all four cloud directions (also
    O to A) and the ways through a state between two steps, no entity that
    shows a value becomes unavailable while the cloud of the plant changes
    (state listener over the whole change); exempt is only an entity that
    may lose its source in the change and stays unavailable without one
    (3.16: the app's own controls once the app leaves, RV-OA-T1d W-4), and a
    value the change to the Open Web API loses for good (H-1: the lists of
    the row of the way in the table, 0f no. 31)."""
    start, steps = CLOUD_WAYS[way]
    (row,) = [t for t in TABLE if t.start == start and t.steps == steps]
    async with mode_harness(
        hass, start, hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        evidence = await harness.change(steps, restart=False)
    # Never passed from an empty register (RV-OA-T1c W1).
    assert evidence.before.entities, "nothing to check"
    # A control without a source stays unavailable (3.16, OA-T1d), but only
    # one that may lose it (RV-OA-T1d W-4); so does a value of the lists of
    # the row (H-1, 0f no. 31).
    lost = (
        evidence.unavailable
        - {
            entity_id
            for entity_id in sourceless(evidence.after)
            if may_lose_source(evidence, entity_id)
        }
        - {
            entity_id
            for register in (evidence.before, evidence.after)
            for entity_id, name in list_names(register).items()
            if name in dict(row.named.lost)
        }
    )
    assert not lost, sorted(lost)[:5]


async def test_the_state_listener_sees_a_value_going_unavailable(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-T1c-S11: the listener of OA-T-29 is not blind: removing the app
    access of an AL plant today makes controls with a value unavailable,
    and the evidence names them."""
    async with mode_harness(
        hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        evidence = await harness.change(("remove_app",), restart=False)
    assert any(entity_id.startswith("number.") for entity_id in evidence.unavailable)


async def test_a_step_of_a_later_package_names_it(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch
) -> None:
    """OA-T1c-S12: a step that a later package builds fails with that
    package and changes nothing; the steps of today change the mode."""
    monkeypatch.setitem(STEPS, "later_step", "OA-99")  # type: ignore[arg-type]
    async with mode_harness(
        hass, "A", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        before = harness.management().current()
        with pytest.raises(StepMissing, match="OA-99") as caught:
            await harness.run_step("later_step")
        assert caught.value.package == "OA-99"
        # A key entry beside the active app access is refused (INV-03).
        with pytest.raises(ConfigurationError, match="two_cloud_accesses"):
            await harness.run_step("add_open_web_api")
        assert harness.management().current() == before
        await harness.run_step("add_local")
        assert harness.current_mode() == "AL"
        await harness.run_step("off_open_web_api")  # no such access: nothing
        assert harness.current_mode() == "AL"
    assert CLOUD_OF["AL"] == "app"


async def test_the_key_entry_joins_a_local_plant(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-T1c-S20 (OA-4b in the frame): the key entry of L checks the key
    with at least one gateway list of the simulator and reads nothing of the
    gateway but /system/basicInfo, joins the plant's gateway and gives OL;
    the key is stored only in the access. A frame proof of the key check
    and the runtime reaction, not of OA-T-02 (module check: OA-T1c-S23)."""
    async with mode_harness(
        hass, "L", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        before = len(harness.simulator.journal)
        await harness.run_step("add_open_web_api")
        asked = harness.simulator.journal[before:]
        assert harness.current_mode() == "OL"
        lists = [entry for entry in asked if entry.gateway_id is None]
        assert lists and all(
            entry.path.rstrip("/").endswith("/gateways") for entry in lists
        )
        reads = {
            entry.resource or entry.path
            for entry in asked
            if entry.gateway_id is not None
        }
        assert reads <= {BASIC_INFO}, reads
        snapshot = harness.management().current()
        (web,) = [
            item
            for item in snapshot.to_data()["connections"].values()
            if item["kind"] == "open_web_api"
        ]
        assert web["credentials"]["api_key"] == KEY


async def test_the_join_compares_the_modules_of_the_gateway(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-T1c-S23 (plan 4.5 step 3, G2): the join of an Open Web API access
    reads /system/basicInfo of the gateway once (purpose probe_user) to
    compare its modules; the frame's join reads it through check_plant of
    the cloud change (OA-7) without a stored fingerprint (UNKNOWN joins)."""
    async with mode_harness(
        hass, "L", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        before = len(harness.simulator.journal)
        await harness.run_step("add_open_web_api")
        asked = harness.simulator.journal[before:]
    basic = [
        entry
        for entry in asked
        if entry.gateway_id == "000123" and (entry.resource or entry.path) == BASIC_INFO
    ]
    assert len(basic) == 1, [entry.path for entry in asked]


async def test_oa_t_22_al_ol_al_on_one_day(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog
) -> None:
    """OA-T-22 (FR-06, FR-03): AL -> OL -> AL on the same day through the
    cloud change: the register, the statistics and the requests per server
    are as at the start (P1-P9 and P11 at the end, P1-P8 in OL between the
    steps). The reload and the new start (P10, P10a) run in the test of each
    half below: together the change took over 20 s on a loaded machine
    (TL-20, FIX-TH Laststabilität); each test still does the whole change."""
    evidence = await _oa_t_22(hass, hass_storage, tmp_path, caplog, restart=False)
    failed = transition_failures(evidence, _oa_t_22_named(), CHANGE_CHECKS)
    assert not failed, sorted(failed)


@pytest.mark.parametrize("half", RESTARTS)
async def test_oa_t_22_the_register_stays_after_a_reload_and_a_restart(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog, half
) -> None:
    """OA-T-22 (FR-06, FR-03): after AL -> OL -> AL on the same day a reload
    of the entry or a new start keeps the register and adds no row, once the
    servers of the mode were asked again (P10, P10a; one half per test)."""
    evidence = await _oa_t_22(hass, hass_storage, tmp_path, caplog, restart=(half,))
    failed = {
        name: texts
        for name, found in transition_failures(
            evidence, _oa_t_22_named(), RESTART_CHECKS
        ).items()
        if (texts := _of_half(name, found, half))
    }
    assert not failed, failed


def _oa_t_22_named() -> Named:
    """The named exceptions of OA-T-22: those of T06 (AL -> OL) for the state
    in OL (the app's own controls without a source, the values lost under the
    Open Web API, H-1, and its new entities, P12, which stay at the end: BA-1,
    E16); "still shown" is no check here, the app comes back."""
    (t06,) = [t for t in TABLE if t.row == "T06"]
    return replace(t06.named, lost_in="")


async def _oa_t_22(
    hass, hass_storage, tmp_path, caplog, *, restart: bool | tuple[str, ...]
) -> TransitionEvidence:
    """The change of OA-T-22 from AL through OL back to AL, whole."""
    async with mode_harness(
        hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        evidence = await harness.change(
            ("cloud_change_to_open_web_api", "cloud_change_to_app"),
            caplog=caplog,
            write=not restart,
            restart=restart,
            register_only=bool(restart),
        )
    assert evidence.mode == "AL" and evidence.start == "AL"
    return evidence


async def test_oa_t_26_the_climate_writes_through_the_open_web_api_after_al_ol(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-T-26 (FR-18, FR-24): after AL -> OL the climate entity of the plant
    stays; its setpoint reaches the Open Web API in manual (a clear refusal
    in auto is checked with OA-6)."""
    async with mode_harness(
        hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        await harness.run_step("cloud_change_to_open_web_api")
        await harness.advance(600, step=60)
        climates = [
            row["entity_id"]
            for (platform, _key), row in harness.register().entities.items()
            if platform == "climate" and row["disabled_by"] is None
        ]
        assert climates, "no climate entity after AL -> OL"
        state = hass.states.get(climates[0])
        assert state is not None and state.state != "unavailable", state
        target = float(state.attributes.get("temperature") or 20) + 0.5
        server, error = await harness.write(
            climates[0], "climate.set_temperature", {"temperature": target}
        )
    assert (server, error) == ("open_web_api", None)


async def test_oa_t_27_app_and_open_web_api_side_by_side(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-T-27 (FR-07, FR-56): mixed operation after AL -> OL (the plant of
    the harness keeps its local access): in the hour after the cloud change
    the Open Web API reads the K40 plant and no cloud_targets_not_found is
    raised. The way is AL -> OL, not from A (RV-OA-7 K-R2-2): the plant of
    the harness keeps its local access. What only the app reaches and the
    separate pauses of both clouds are checks of OA-ON-2 (the hand-over)."""
    from homeassistant.helpers import issue_registry as ir

    async with mode_harness(
        hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        await harness.run_step("cloud_change_to_open_web_api")
        mark = harness.counts()  # without the key check of the join
        await harness.advance(3600, step=60)
        asked = harness.counts() - mark
        notes = [
            issue_id
            for (domain, issue_id) in ir.async_get(hass).issues
            if domain == "bosch_buderus_heating"
            and issue_id.startswith("cloud_targets_not_found")
        ]
    assert not notes, notes
    assert asked.of("open_web_api") > 0, asked


def test_the_cloud_change_xfails_follow_the_product() -> None:
    """OA-T1c-S24 (RV-OA-T1c K7): the strict xfails of the cloud change come
    from STEPS, not from the product; as soon as the product has the command
    (access_commands.plan_cloud_change), STEPS must stop naming OA-7 and the
    rows run (this test turns red until then)."""
    if hasattr(access_commands, "plan_cloud_change"):
        assert STEPS["cloud_change_to_open_web_api"] is None
        assert STEPS["cloud_change_to_app"] is None
    else:
        assert STEPS["cloud_change_to_open_web_api"] == "OA-7"
        assert STEPS["cloud_change_to_app"] == "OA-7"


async def test_a_reload_adds_no_entity_of_the_slow_local_reads(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog
) -> None:
    """OA-T1c-S25: after L -> AL (OA-T-01) a reload adds no local single
    entity and no sensor of the local plant the live entry lacks. Both grow
    alike with the slow local reads (measured side by side with OA-11a:
    the same rows 0, 300, 900 and 1800 s after the change). Before OA-11a
    the reload left registered local single entities as placeholders until
    the local access read them again, so the harness waited while the scan
    went on and counted the rows it added meanwhile as added by the reload;
    since OA-11a (rule of existence, LO-3) each has an object at once.
    OA-11a-N2 (load-independent): compared with the live entry right before
    the reload, its answered local readings shown and the spacing of its
    update passes on the test clock; a path the local access reads first
    while the reload settles is read by the live entry as well, and neither
    half waits more than one step for objects once the servers answered
    (LO-3; undone, the reload waited 50 s and the restart 95 s). OA-T1d:
    settle waits, within RESTART_LIMIT, until the stand-ins without a source
    of entities that were real before are real again (measured apart from
    the wait for objects), so P10 holds after both halves."""
    t = next(row for row in TABLE if row.row == "T01")
    evidence = await _run_row(hass, hass_storage, tmp_path, caplog, t)
    assert max(evidence.held.values()) <= RESTART_STEP, evidence.held
    assert not added_rows(evidence, scan=True), added_rows(evidence, scan=True)
    # OA-T1d (RV-OA-11a W-1): the readings of the local plant view are
    # stand-ins without a source for a while after the reload and the new
    # start; settle waits until they are real again (measured 50 and 95 s),
    # within RESTART_LIMIT, so P10 holds.
    assert set(evidence.back) == set(RESTARTS), evidence.back
    # The local access reads the registered paths first after a reload and a
    # new start (read order after a start, OA-11c, AENDERUNGEN 0f no. 4): the
    # readings can be real at the first look (0 s); OA-11c-S26 shows the
    # wait with that order switched off.
    assert max(evidence.back.values()) <= RESTART_LIMIT, evidence.back
    # Settle runs each timer at its own test time: back after 0 to 15 s (on
    # the old bridge 255 to 295 s, near RESTART_LIMIT; task 4 of RV-OA-T1d
    # round 6). With the read order after a start (OA-11c) the old bridge
    # brings them back after 35 to 50 s, hence the bound of a tenth.
    assert max(evidence.back.values()) <= RESTART_LIMIT / 10, evidence.back
    assert not transition_failures(evidence, t.named, ("P10",))


async def test_settle_waits_for_the_readings_without_the_read_order_after_a_start(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog
) -> None:
    """OA-11c-S26: with the read order after a start switched off (as before
    OA-11c, AENDERUNGEN 0f no. 4) the readings of the local plant view are
    stand-ins without a source for a while after the reload and the new start
    of T01: settle waits until they are real again and counts that wait
    (both halves above 0 s, below a tenth of RESTART_LIMIT), no row is added
    and P10 holds. With the read order they can be real at the first look,
    so OA-T1c-S25 cannot show this wait."""
    from custom_components.bosch_buderus_heating.local_polling import service

    original = service.LocalPollingService.__init__

    def unordered(self: Any, *args: Any, **kwargs: Any) -> None:
        original(self, *args, **{**kwargs, "preferred": None})

    t = next(row for row in TABLE if row.row == "T01")
    with patch.object(service.LocalPollingService, "__init__", unordered):
        evidence = await _run_row(hass, hass_storage, tmp_path, caplog, t)
    assert not added_rows(evidence, scan=True), added_rows(evidence, scan=True)
    assert set(evidence.back) == set(RESTARTS), evidence.back
    assert min(evidence.back.values()) > 0, evidence.back
    assert max(evidence.back.values()) <= RESTART_LIMIT / 10, evidence.back
    assert not transition_failures(evidence, t.named, ("P10",))


# ------------------------------------------------- harness follow-up OA-T1d
def _stand_in(register: Register, entity_id: str) -> Register:
    """The register with the entity as a stand-in without a source (3.16)."""
    states = {**register.states}
    states[entity_id] = {
        **states[entity_id],
        "state": "unavailable",
        "sourceless": True,
    }
    return replace(register, states=states)


def test_a_stand_in_of_a_real_entity_is_not_back_after_a_restart() -> None:
    """OA-T1d-S05 (RV-OA-11a): after a reload or a new start a stand-in
    without a source (plan 3.16) of an entity that was a real object right
    before is not there yet: P10 names it as an entity without an object
    (settle waits for it, at most RESTART_LIMIT); a stand-in that already was
    one before (a control that lost its source in the change) is no finding,
    and neither is an entity that is real again."""
    e = _clean()
    e.restarted = _stand_in(e.after, "sensor.heating_outdoor")
    assert transition_failures(e, checks=("P10",)) == {
        "P10": ["restart: no object ['sensor.heating_outdoor']"]
    }
    # Judged against the live entry right before the reload, if there is one.
    e.live = _stand_in(e.after, "sensor.heating_outdoor")
    assert transition_failures(e, checks=("P10",)) == {}
    e.live = None
    e.after = e.reloaded = e.restarted
    assert transition_failures(e, checks=("P10",)) == {}
    assert sourceless(e.after) == {"sensor.heating_outdoor"}
    assert sourceless(_register()) == frozenset()


def _with_row(register: Register, key: tuple[str, str], entity_id: str) -> Register:
    row = {**register.entities[ROW], "entity_id": entity_id}
    state = {**register.states["sensor.heating_outdoor"]}
    return replace(
        register,
        entities={**register.entities, key: row},
        states={**register.states, entity_id: state},
    )


def test_a_local_single_entity_handed_over_keeps_its_row() -> None:
    """OA-T1d-S06 (RV-OA-11a round 2, plan 8C-c): a local single entity
    handed over to the app's sensor of its path keeps entity ID, name and
    history; the registry row gets the unique ID of the successor. P1 counts
    it neither as gone nor as new, P2 and P3 compare it with its successor
    (a moved area is found); with another entity ID, or for a row that is no
    local single entity, the old unique ID is gone and the new one new."""
    old = ("sensor", "000123:local_only:heatSources:hs1:flowTemperature")
    new = ("sensor", "000123:heatSources:hs1:flowTemperature")
    e = _clean()
    e.before = _with_row(_register(), old, "sensor.heating_flow")
    e.after = _with_row(_register(), new, "sensor.heating_flow")
    e.reloaded = e.restarted = e.after
    assert transition_failures(e, checks=("P1", "P2", "P3")) == {}
    moved = dict(e.after.entities)
    moved[new] = {**moved[new], "area_id": "cellar"}
    e.after = replace(e.after, entities=moved)
    assert transition_failures(e, checks=("P1", "P2")) == {"P2": [f"{old}: area_id"]}
    e.after = _with_row(_register(), new, "sensor.heating_flow_2")
    assert transition_failures(e, checks=("P1",)) == {
        "P1": [f"gone: {old}", f"new: {new}"]
    }
    cloud = ("sensor", "000123:heatSources:hs1:returnTemperature")
    e.before = _with_row(_register(), cloud, "sensor.heating_flow")
    e.after = _with_row(_register(), new, "sensor.heating_flow")
    assert transition_failures(e, checks=("P1",)) == {
        "P1": [f"gone: {cloud}", f"new: {new}"]
    }


def test_a_local_single_entity_of_the_slow_scan_is_no_new_row() -> None:
    """OA-T1d-S07 (RV-OA-11a round 2, T05 P1): a local single entity of a
    path the local access first read while the change ran is a row of its
    slow candidate scan (the live entry makes it without any change; the
    scan goes on after the 300 s start of the harness, OA-11a-S09): no new
    row of P1. A local single entity of a path read before the change, and
    any other new row, stays a finding."""
    key = ("sensor", "000123:local_only:system:x")
    e = _clean("L")
    e.after = _with_row(_register(), key, "sensor.heating_x")
    assert transition_failures(e, checks=("P1",)) == {"P1": [f"new: {key}"]}
    e.scanned = frozenset({"/system/x"})
    assert transition_failures(e, checks=("P1",)) == {}
    other = ("sensor", "000123:system:x")
    e.after = _with_row(_register(), other, "sensor.heating_x")
    assert transition_failures(e, checks=("P1",)) == {"P1": [f"new: {other}"]}


def test_p8_finds_a_marker_in_any_case() -> None:
    """MOD04-TEMPO: P8 folds each channel once (not once per marker) and
    still finds a key or token of the plant written in other case."""
    from tests.helpers.mode_harness import MARKERS

    marker = next(item for item in MARKERS if item.upper() != item.casefold())
    e = _clean()
    e.channels = {**e.channels, "log": f"token {marker.upper()}"}
    assert transition_failures(e, checks=("P8",)) == {"P8": ["marker in log"]}
    e.channels = {**e.channels, "log": "token none"}
    assert transition_failures(e, checks=("P8",)) == {}


def test_on_n4_s02_a_calculated_row_of_a_slow_local_read_is_one_of_its_scan() -> None:
    """ON-N4-S02: a row calculated from readings (its entity names them,
    ``Register.made_from``) is a row of the slow local reads once the local
    access read one of them first: no new row of P1 while the change ran, no
    row a reload or new start adds while it settled (a reload reads at the
    pace of the plant, the live entry only in its slow reads). A row made
    from other paths, or without inputs it names, stays a finding."""
    key = ("sensor", "000123:heatSources:calculated_primary_spread")
    entity_id = "sensor.heating_primary_spread"
    inputs = frozenset({"/heatSources/returnTemperature"})
    made = replace(
        _with_row(_register(), key, entity_id), made_from={entity_id: inputs}
    )
    plain = _with_row(_register(), key, entity_id)
    e = _clean("L")
    e.after = made
    assert transition_failures(e, checks=("P1",)) == {"P1": [f"new: {key}"]}
    e.scanned = frozenset({"/system/x"})
    assert transition_failures(e, checks=("P1",)) == {"P1": [f"new: {key}"]}
    e.scanned = inputs
    assert transition_failures(e, checks=("P1",)) == {}
    # The paths the chaos model gives as first read in its step.
    e.scanned, e.gap_reads = frozenset(), inputs
    assert transition_failures(e, checks=("P1",)) == {}
    e.after = plain
    assert transition_failures(e, checks=("P1",)) == {"P1": [f"new: {key}"]}
    # A reload and a new start.
    e = _clean("OL")
    e.reloaded = e.restarted = made
    assert len(added_rows(e)) == 2
    e.read_later = frozenset({"/system/x"})
    assert len(added_rows(e)) == 2
    e.read_later = inputs
    assert added_rows(e) == []
    e.reloaded = e.restarted = plain
    assert len(added_rows(e)) == 2
    # Only a calculated row (CALCULATED): the entity of a path of its own
    # stays a finding, though it names the path read first (a cloud path).
    other = ("sensor", "000123:heatSources:returnTemperature")
    e.reloaded = e.restarted = replace(
        _with_row(_register(), other, entity_id), made_from={entity_id: inputs}
    )
    e.cloud_paths = inputs
    assert len(added_rows(e)) == 2
    # A part of a collection read first (no object while disabled): a row of
    # the collection its unique ID names as its group, with the local access
    # alone (L).
    part = ("sensor", "000123:heatSources:emon:chConsumption:environmental_energy")
    e = _clean("L")
    e.reloaded = e.restarted = _with_row(_register(), part, "sensor.part")
    e.read_later = frozenset({"/heatSources/emon/dhwConsumption"})
    assert len(added_rows(e)) == 2
    e.read_later = frozenset({"/heatSources/emon/chConsumption"})
    assert added_rows(e) == []
    # A row with an object is a row of its object's path alone: the node of
    # its group read first makes no row of it (a setpoint of a circuit).
    setpoint = ("sensor", "000123:heatingCircuits:hc3:currentRoomSetpoint")
    e.reloaded = e.restarted = replace(
        _with_row(_register(), setpoint, "sensor.setpoint"),
        paths={"sensor.setpoint": "/heatingCircuits/hc3/currentRoomSetpoint"},
    )
    e.read_later = frozenset({"/heatingCircuits/hc3"})
    assert len(added_rows(e)) == 2
    e.read_later = frozenset({"/heatingCircuits/hc3/currentRoomSetpoint"})
    assert added_rows(e) == []
    # A defrost row is made once the kind of the heat source is known: the
    # heat pump type of any heat source (DERIVED_LOCAL_ROWS, a pattern).
    defrost = ("binary_sensor", "000123:heatSources:calculated_defrost_active")
    e = _clean("L")
    e.reloaded = e.restarted = _with_row(_register(), defrost, "binary_sensor.d")
    e.read_later = frozenset({"/heatSources/hs1/heatPumpTypeText"})
    assert len(added_rows(e)) == 2
    e.read_later = frozenset({"/heatSources/hs3/heatPumpType"})
    assert added_rows(e) == []


# ON-N4 (RV-OA-LL round 19 (d)): readings only the local access gives under
# the Open Web API (0f no. 26), by the end of their entity ID, and how long
# the change from AL to OL is watched.
ON_N4_LOCAL: Final = (
    r"_current_modulation$",
    r"_system_supply_temperature_t0$",
    r"_heating_circuit_1_target_temperature$",
    r"_hot_water_1_current_setpoint$",
)
ON_N4_MINUTES: Final = 90


@pytest.mark.multiday
@pytest.mark.timeout(900)
async def test_on_n4_s01_local_values_stay_shown_after_al_to_ol(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """ON-N4-S01 (stage deep, marker multiday; RV-OA-LL round 19 (d)): after
    AL -> OL the readings only the local access gives (ON_N4_LOCAL) show a
    value in every minute of ON_N4_MINUTES, with every timer at its own test
    time as on a running system: the local access reads them every minute
    and a value stays valid three intervals (local_polling/inventory.py),
    so none turns unavailable between two reads, and the view of the Open
    Web API names the local access as their source. On the old bridge
    (ordered=False) each was shown only some 3 min after a read: the pace of
    the test bench, not of the product."""
    harness = mode_harness(hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path)
    harness.bridge.ordered = True
    async with harness:
        await harness.advance(300, step=60)
        shown = [state.entity_id for state in hass.states.async_all("sensor")]
        entities = [
            entity_id
            for pattern in ON_N4_LOCAL
            for entity_id in shown
            if entity_id.startswith("sensor.heating_") and re.search(pattern, entity_id)
        ]
        assert len(entities) == len(ON_N4_LOCAL), entities
        await harness.run_step("cloud_change_to_open_web_api")
        assert harness.current_mode() == "OL"
        gaps: list[str] = []
        for minute in range(1, ON_N4_MINUTES + 1):
            await harness.advance(60, step=60)
            gaps += [
                f"m{minute} {entity_id}"
                for entity_id in entities
                if (state := hass.states.get(entity_id)) is None
                or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN)
            ]
        assert not gaps, gaps[:20]
        sources = {
            entity_id: hass.states.get(entity_id).attributes.get("source")
            for entity_id in entities
        }
        assert set(sources.values()) == {"local"}, sources


# ON-N4-S03: the time the local access has to build its local single entities
# in OL, and how long the new source of the binding is watched.
ON_N4_SCAN_SECONDS: Final = 300
ON_N4_NEW_SOURCE_SECONDS: Final = 60
ON_N4_STEP_SECONDS: Final = 10
# As many failed answers as the new source can ask for in that time.
ON_N4_DOWN_ANSWERS: Final = 100_000


async def test_on_n4_s03_a_new_source_keeps_the_local_single_entities(
    hass, enable_custom_integrations, hass_storage, tmp_path, monkeypatch
) -> None:
    """ON-N4-S03 (P3, P4; K-4): the source of the Open Web API starts anew
    for a new read plan (REBUILD_LOCAL_READINGS) while the cloud fails and no
    reading of the local single entities is current (between two reads):
    the new source builds them again as objects of their source, as long as
    the local access runs. They were stand-ins without a source (the chaos
    model: OL, restart, outage of the Open Web API, room device 5 and the
    solar yield)."""
    harness = mode_harness(hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path)
    harness.bridge.ordered = True
    async with harness:
        await harness.advance(ON_N4_SCAN_SECONDS, step=ON_N4_STEP_SECONDS)
        local = _local_single_objects(hass)
        assert local
        old = {entity.coordinator for entity in local.values()}
        assert len(old) == 1
        (coordinator,) = old
        harness.simulator.status_next = [
            HTTPStatus.SERVICE_UNAVAILABLE
        ] * ON_N4_DOWN_ANSWERS
        monkeypatch.setattr(LocalSelection, "local_only_observations", lambda _: {})
        assert coordinator._owa_source.rebuild_read_plan(
            managed_open_web_api.REBUILD_LOCAL_READINGS
        )
        await harness.advance(ON_N4_NEW_SOURCE_SECONDS, step=ON_N4_STEP_SECONDS)
        now = _local_single_objects(hass)
        assert set(now) == set(local), sorted(set(local) - set(now))
        assert not [e for e, entity in now.items() if entity.coordinator is coordinator]
        assert not [e for e, entity in now.items() if entity.sourceless]


def _local_single_objects(hass: HomeAssistant) -> dict[str, Any]:
    """The local single entities (their objects) by entity ID."""
    return {
        entity_id: entity
        for platform in entity_platform.async_get_platforms(hass, DOMAIN)
        for entity_id, entity in platform.entities.items()
        if isinstance(entity, BoschBuderusLocalOnlySensor)
    }


def test_oa_on_2_s22_a_reading_only_the_local_access_has_is_a_row_of_its_scan() -> None:
    """OA-ON-2-S22 (ON-2-T, 0f no. 26): the cloud entity of a reading only the
    local access has (a paired reading the clouds do not offer) is a row of
    the slow local reads: no new row of P1 once the local access first read
    its path while the change ran, no row a reload adds once it read it while
    the reload settled; and once the local access goes, its value shown from
    the local access has no source left (3.16). A path a cloud offers, a
    path not read then, a reading that is no paired one and a value shown
    from the cloud stay findings."""
    path = "/dhwCircuits/dhw2/actualTemp"
    assert fills_gap(path)
    gap = ("sensor", "000123:dhwCircuits:dhw2:actualTemp")
    plain = ("sensor", "000123:system:x")
    assert not fills_gap("/system/x")
    e = _clean("OL")
    e.after = _with_row(_register(), gap, "sensor.heating_dhw2")
    assert transition_failures(e, checks=("P1",)) == {"P1": [f"new: {gap}"]}
    e.gap_reads = frozenset({path, "/system/x"})
    assert transition_failures(e, checks=("P1",)) == {}
    e.cloud_paths = frozenset({path})
    assert transition_failures(e, checks=("P1",)) == {"P1": [f"new: {gap}"]}
    e.cloud_paths = frozenset()
    e.after = _with_row(_register(), plain, "sensor.heating_x")
    assert transition_failures(e, checks=("P1",)) == {"P1": [f"new: {plain}"]}
    # A reload: the row of a path first read while it settled.
    e = _clean("OL")
    e.reloaded = e.restarted = _with_row(_register(), gap, "sensor.heating_dhw2")
    assert len(added_rows(e)) == 2
    e.read_later = frozenset({path})
    assert added_rows(e) == []
    e.cloud_paths = frozenset({path})
    assert len(added_rows(e)) == 2
    # The local access goes: a value shown from it alone has no source left.
    entity_id = "sensor.heating_dhw2"
    before = replace(
        _with_row(_register(), gap, entity_id),
        paths={entity_id: path},
        sources={entity_id: "local"},
    )
    after = _stand_in(_with_row(_register(), gap, entity_id), entity_id)

    def lost(start: str, mode: str, **changes: Any) -> list[str]:
        evidence = TransitionEvidence(
            mode=mode, before=replace(before, **changes), after=after, start=start
        )
        return lost_values(evidence)

    assert lost("OL", "O") == []
    assert lost("OL", "OL") == [entity_id]
    assert lost("OL", "O", sources={entity_id: "cloud"}) == [entity_id]
    assert lost("OL", "O", paths={}) == [entity_id]
    offered = TransitionEvidence(
        mode="O", before=before, after=after, start="OL", cloud_paths=frozenset({path})
    )
    assert lost_values(offered) == [entity_id]


@pytest.mark.parametrize("mode", ["O", "A"])
async def test_oa_on_2_s22_the_measure_is_what_the_test_clouds_offer(
    hass, enable_custom_integrations, hass_storage, tmp_path, mode
) -> None:
    """OA-ON-2-S22 (RV-ON-2 round 3 K-1): the paths the clouds offer
    (``cloud_paths``) are what the test clouds of the mode offer, the
    documents of the gateway of the Open Web API and the tree of the app
    plant, not what the product holds: a value shown from the local access
    of a path its cloud offers that the product loses stays a finding of P1
    ("lost its value"), it is not excused as a reading only the local access
    has."""
    async with mode_harness(
        hass, mode, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    ) as harness:
        await harness.advance(300, step=60)
        if mode == "O":
            offered = frozenset(harness.simulator.gateway.documents)
        else:
            assert harness.app is not None
            offered = frozenset(harness.app.tree)
        measure = harness.cloud_paths()
    assert measure == offered
    path = next(item for item in sorted(offered) if fills_gap(item))
    key = ("sensor", "000123" + path.replace("/", ":"))
    entity_id = "sensor.heating_offered"
    before = replace(
        _with_row(_register(), key, entity_id),
        paths={entity_id: path},
        sources={entity_id: "local"},
    )
    after = _stand_in(_with_row(_register(), key, entity_id), entity_id)
    evidence = TransitionEvidence(
        mode=mode, before=before, after=after, start=f"{mode}L", cloud_paths=measure
    )
    assert lost_values(evidence) == [entity_id]
    assert not may_lose_source(evidence, entity_id)


async def test_a_write_waits_in_test_time_and_home_assistant_follows(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-T1d-S08 (RV-OA-5a-N3, the read-back wait and the offset of the
    test clock): a service call through the write way of the app cloud
    (writes.WriteService) waits before its read-backs on the test clock,
    not in real time (a real wait over 0.1 s fails this test); Home
    Assistant's time follows the moved clock (LoopBridge.elapsed, no growing
    gap per change); a wait in real time in a service call fails the test
    (RealWaitError) and is no refused call."""
    async with mode_harness(
        hass, "A", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        call = harness.control_write()
        assert call is not None
        start, elapsed = harness.clock.monotonic(), harness.bridge.elapsed
        assert await harness.write(*call) == ("app", None)
        moved = harness.clock.monotonic() - start
        assert moved > 60, moved  # the read-back waited on the test clock
        assert harness.bridge.elapsed - elapsed == pytest.approx(moved)
        assert harness.clock.monotonic() - harness.bridge.origin == pytest.approx(
            harness.bridge.elapsed
        )

        async def in_real_time(seconds: float) -> None:
            raise RealWaitError(f"asyncio.sleep({seconds}) in real time")

        again = harness.control_write()  # one step from the value it shows now
        assert again is not None
        with (
            patch.object(writes, "_read_back_wait", in_real_time),
            pytest.raises(RealWaitError),
        ):
            await harness.write(*again)


async def test_the_heat_demand_answers_as_a_list_of_texts() -> None:
    """OA-T1d-S12 (task 4): the stub of the local interface answers the heat
    demand typed, as the plant does (arrayData with its allowed values), and
    every other path with its number; local_scan names the row of the heat
    demand the slow local reads add about an hour into the local plant view."""
    client = ReadClient.counting([], lambda: 10.0)(
        SimpleNamespace(identity=LOCAL_CONTEXT), None, None
    )
    demand = await client.read(request_for_path("/heatSources/actualHeatDemand"))
    assert demand.observation.type == "arrayData", demand.observation
    assert list(demand.observation.document["values"]) == ["ch"]
    other = await client.read(request_for_path("/heatSources/actualModulation"))
    assert other.observation.type == "floatValue"
    assert local_scan(("sensor", "000123:heatSources:actualHeatDemand:values"), set())
    assert not local_scan(("sensor", "000123:heatSources:actualModulation"), set())


async def test_oa_t1d_s32_the_documents_of_the_test_plant_carry_type_and_unit() -> None:
    """OA-T1d-S32 (T05/T15 P3): every answer of the local test plant carries
    its document as a K40 sends it, with the type of its schema and, for a
    value with a unit, unitOfMeasure; a count of starts of a heat source is a
    counter of parts without a unit, as the specification and the capture of
    a K40 have it (ON-N5; before, the documents were {"id", "value": 21}:
    the local plant view showed the app's sensors it serves in L without unit
    and classes, and the count of starts a number no K40 sends). local_scan
    names the rows of the counts the slow local reads add."""
    client = ReadClient.counting([], lambda: 10.0)(
        SimpleNamespace(identity=LOCAL_CONTEXT), None, None
    )
    expected = {
        "/system/sensors/temperatures/outdoor_t1": ("floatValue", "C"),
        "/heatSources/hs1/pumpVolumeFlow": ("integerValue", "l/h"),
        "/heatSources/hs1/numberOfStarts": ("emonValue", None),
    }
    for path, (kind, unit) in expected.items():
        answer = await client.read(request_for_path(path))
        assert answer.state is ReadState.SUCCESS, (path, answer)
        document = dict(answer.observation.document)
        assert document["id"] == path, document
        assert document.get("type") == kind, document
        assert document.get("unitOfMeasure") == unit, document
        assert answer.observation.data.unit == unit, answer.observation.data
    assert local_scan(("sensor", "000123:heatSources:hs1:numberOfStarts"), set())
    assert local_scan(("sensor", "000123:heatSources:numberOfStarts"), set())


def test_on_n5_s03_rows_of_the_slow_local_reads_are_no_new_rows() -> None:
    """ON-N5-S03: P1 takes a new row of a path the local access first read
    in the step, which no cloud of the end offers, as a row of the slow
    local reads (local_gap): a recordings sensor of such a recording (the
    local test plant answers valid series since ON-N5) and, with the local
    access alone (L: the local plant view serves every reading), a counter
    (a counter of parts since ON-N5), also a part a disabled entity without
    an object shows (the pool starts): the counter its unique ID names as
    the group of the part (_part_path, ON-N4). Under
    a cloud the counter stays a new row (counters take no part in the gap
    fill, 0f no. 26), and so does every row of a path not read in the
    step."""
    recording = (
        "sensor",
        "000123:recordings:heatSources:actualSupplyTemperature:yesterday",
    )
    counter = ("sensor", "000123:heatSources:hs3:numberOfStarts:total")
    pool = ("sensor", "000123:heatSources:hs3:numberOfStarts:pool")
    rows = {
        recording: {"entity_id": "sensor.recording", "disabled_by": None},
        counter: {"entity_id": "sensor.counter", "disabled_by": None},
        pool: {"entity_id": "sensor.pool", "disabled_by": "integration"},
    }
    after = Register(
        rows, {}, {}, paths={"sensor.counter": "/heatSources/hs3/numberOfStarts"}
    )
    reads = frozenset(
        {
            "/recordings/heatSources/actualSupplyTemperature",
            "/heatSources/hs3/numberOfStarts",
        }
    )

    def new(mode: str, gap_reads: frozenset[str]) -> list[str]:
        evidence = TransitionEvidence(
            mode=mode, before=Register({}, {}, {}), after=after, gap_reads=gap_reads
        )
        return sorted(text for text in p1(evidence, Named()) if text.startswith("new"))

    assert new("L", reads) == []
    assert new("AL", reads) == [f"new: {pool}", f"new: {counter}"]
    assert new("L", frozenset()) == [
        f"new: {pool}",
        f"new: {counter}",
        f"new: {recording}",
    ]


# A signal the specification names (its example of /signals).
SIGNAL: Final = "SRC.RelativeTime"


def _one_request(definition: Any) -> Any:
    """One request of a template of the local catalog: the first value of
    each address domain, the signal SIGNAL, every sample of a recording."""
    params = [p for p in definition.parameters if p.location == "path"]
    query = (
        {"sampleRate": "all"}
        if any(p.name == "sampleRate" for p in definition.parameters)
        else {}
    )
    return make_request(
        definition.template,
        parameters={p.name: (p.options or (SIGNAL,))[0] for p in params},
        query=query,
        signal_ids=(SIGNAL,),
    )


async def test_on_n5_s01_every_answer_of_the_test_plant_passes_the_real_decoder() -> (
    None
):
    """ON-N5-S01 (RV-ON-N1 H3): the local test plant answers every template
    of the local catalog, each of the 22 schemas of the specification, with
    a document the real decoder takes (a number, the answer of BY_SCHEMA or
    the manufacturer's example of the template), and its read result
    carries what decode_resource makes of that document: no value passes
    the decoder (before, every number went past it as a ScalarValue, so the
    plant answered readings no local access can deliver, ON-N1 B4)."""
    client = ReadClient.counting([], lambda: 10.0)(
        SimpleNamespace(identity=LOCAL_CONTEXT), None, None
    )
    schemas = set()
    for definition in CATALOG:
        request = _one_request(definition)
        result = await client.read(request)
        assert result.state is ReadState.SUCCESS, (definition.template, result)
        assert result.observation == decode_resource(
            request,
            json.dumps(dict(document_for(request))).encode(),
            context=LOCAL_CONTEXT,
            observed_at=OBSERVED_AT,
            observed_monotonic=10.0,
        ), definition.template
        schemas.update(definition.response_schemas)
    assert len(schemas) == 22, schemas


async def test_on_n5_s02_the_test_plant_refuses_what_no_local_access_delivers() -> None:
    """ON-N5-S02 (RV-ON-N1 H3, ON-N1 B4): a document the real decoder
    rejects is an error of its path at the test plant, as at the real read
    client (PATH_ERROR with the decoder's problem), never a value: the
    operating status of a circuit as a number (the specification and the
    capture have a text of its enum) and the count of starts of a heat
    source as a single number (they have a counter of parts)."""
    for path in (
        "/heatingCircuits/hc1/overallStatus",
        "/heatSources/hs1/numberOfStarts",
    ):
        request = request_for_path(path)
        result = answer(request, document_of(path, NUMBER, None), 10.0, LOCAL_CONTEXT)
        assert result.state is ReadState.PATH_ERROR, (path, result)
        assert result.problem == Problem.INVALID_SCHEMA, (path, result)
        assert result.observation is None, path


def test_on_n5_s04_every_text_of_the_capture_answers_as_captured() -> None:
    """ON-N5-S04 (stage 2, RV-ON-N1 H3): the local test plant answers every
    text and list of the capture of the K40 (CAPTURED_TEXTS) as captured, the
    operating status of the circuits as well as the firmware version, the
    heat generator and the signals; only the heat demand of TYPED keeps the
    list of the scenario (a list of texts as well). Each answer passes the
    real decoder."""
    checked = set()
    for line in _CAPTURE.read_text(encoding="utf-8").splitlines():
        body = json.loads(line).get("body") or {}
        path = body.get("id")
        if body.get("type") not in TEXT_TYPES or not isinstance(path, str):
            continue
        request = request_for_path(path, signal_ids=(path.rpartition("/")[2],))
        document = document_for(request)
        expected = TYPED.get(path) or CAPTURED_TEXTS[_template(path)]
        assert document == {"id": path, **expected}, path
        assert document["type"] == body["type"], path
        result = answer(request, document, 0.0, LOCAL_CONTEXT)
        assert result.state is ReadState.SUCCESS, (path, result)
        checked.add(_template(path))
    assert checked == set(CAPTURED_TEXTS)


def _local(entry: JournalEntry) -> datetime:
    return dt_util.as_local(dt_util.utc_from_timestamp(entry.wall))


async def test_oa_t1d_s37_home_assistants_time_and_timers_follow_the_test_clock(
    hass: Any, enable_custom_integrations: Any, hass_storage: Any, tmp_path: Any
) -> None:
    """OA-T1d-S37 (N7 part 2, RV-ON-2 W-1): in every harness Home Assistant's
    time follows the test time of the bridge (dt_util.utcnow and the time the
    coordinator stamps a cloud reading with), and a point-in-time timer of
    Home Assistant fires at its moment of the test time: one set at 60 s for
    120 s later fires at 180 s (with Home Assistant's time alone it counted
    its delay from time.time and fired 60 s late, at 420 s in ON-2)."""
    harness = mode_harness(hass, "A", hass_storage=hass_storage, tmp_path=tmp_path)
    harness.bridge.ordered = True
    async with harness:
        begin = dt_util.utcnow()
        started = harness.bridge.elapsed
        await harness.advance(60, step=60)
        assert dt_util.utcnow() - begin == timedelta(seconds=60)
        assert coordinator_module.datetime.now(UTC) == dt_util.utcnow()
        fired: list[float] = []
        set_at = harness.bridge.elapsed

        @callback
        def note(_now: datetime) -> None:
            fired.append(harness.bridge.elapsed)

        async_track_point_in_utc_time(
            hass, note, dt_util.utcnow() + timedelta(seconds=120)
        )
        await harness.advance(300, step=60)
        assert set_at - started == 60
        # Within the real time between the timer's reckoning and its note by
        # the bridge (measured 0.2 ms).
        assert fired == [pytest.approx(set_at + 120, abs=0.01)], fired


async def test_oa_t1d_s11_the_recordings_run_on_the_test_clock_and_date(
    hass: Any, enable_custom_integrations: Any, hass_storage: Any, tmp_path: Any
) -> None:
    """OA-T1d-S11 (task 11): the recordings manager runs on the test clock
    and its date. Its hourly run fires as the clock passes the minute; with
    the web source the day's run at the access's hour and minute reads each
    series of the start once, for the day before, within the plan's reads
    per day, and nothing else that day; the next day the same again. A run
    started inside a step of the harness ended its request with a timeout of
    the loop: the bridge waits for it as for a request to the simulator."""
    plan = OPEN_WEB_API_RECORDINGS
    async with mode_harness(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    ) as harness:
        start = dt_util.as_local(harness.clock.now())
        first = start.date()
        until = datetime.combine(first + timedelta(days=1), time(2), start.tzinfo)
        # Steps of twenty minutes from the full hour: a run starts at the end
        # of the step its minute falls in, and the minute of the runs (20)
        # is the end of a step (TL-20: 13.9 s alone in steps of ten minutes).
        await harness.advance((until - start).total_seconds(), step=1200)
        journal = harness.simulator.journal
        series = [e.resource for e in recordings_read(journal, first)]
        assert series, "the start read no recordings"
        # The start day too stays within the reads of a day (RV-OA-T1d KL-4;
        # the 30 of the plan needs a plant of more than 20 series). These are
        # upper limits measured with the bridge that fires every timer at the
        # end of its step (steps of 600 s): they may come out too kind (a
        # timer set late fires a step later). The bridge that fires each
        # timer at its test time confirms the numbers (OA-T1d-S21: 14
        # recordings, 72 bulk queries in six hours of O); this test with it
        # would take 46 to 53 s (TL-20).
        assert len(series) <= min(plan.reads_per_day, len(set(series)) + 10)
        hourly = [
            run["reason"]
            for manager in harness.recordings_managers
            for run in manager.runs
            if run["reason"] == "hourly"
        ]
        assert len(hourly) >= 8, hourly
        for day in (first + timedelta(days=1), first + timedelta(days=2)):
            if day > until.date():
                await harness.advance(24 * 3600, step=1200)
            reads = recordings_read(journal, day)
            assert sorted(e.resource for e in reads) == sorted(set(series)), reads
            assert len(reads) <= plan.reads_per_day
            assert {(_local(e).hour, _local(e).minute) for e in reads} == {
                (plan.run_hour, plan.run_minute)
            }
            # Up to the day before (the span may begin earlier: a day the
            # stored series lacks hours of).
            before = str(day - timedelta(days=1))
            spans = {
                (dict(e.query)["startDate"], dict(e.query)["endDate"]) for e in reads
            }
            assert {end for _, end in spans} == {before}, spans
            assert all(begin <= end for begin, end in spans), spans
        assert len(recordings_read(journal, first + timedelta(days=1))) == len(
            set(series)
        )


async def test_oa_t1d_s38_the_hourly_run_of_the_recordings_starts_at_its_minute(
    hass: Any, enable_custom_integrations: Any, hass_storage: Any, tmp_path: Any
) -> None:
    """OA-T1d-S38 (N7 part 2, RV-OA-T1d-N7 b): the hourly run of the
    recordings starts at its minute of the test clock to the second (each
    timer at its own test time). Home Assistant's own tracker would plan it
    on Home Assistant's time, which starts at the real time and so lies off
    the test clock by the seconds and minutes of the start; OA-T1d-S11 runs
    in steps of twenty minutes and cannot see that."""
    harness = mode_harness(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    harness.bridge.ordered = True
    async with harness:
        await harness.advance(1800, step=60)
        hourly = [
            dt_util.as_local(dt_util.utc_from_timestamp(run["at"]))
            for manager in harness.recordings_managers
            for run in manager.runs
            if run["reason"] == "hourly"
        ]
    # One run, at its minute to the millisecond (the clock moves in float
    # seconds: it may show the moment a microsecond early).
    assert len(hourly) == 1, hourly
    (at,) = hourly
    due = at.replace(minute=OPEN_WEB_API_RECORDINGS.run_minute, second=0, microsecond=0)
    assert abs((at - due).total_seconds()) < 0.001, hourly


async def test_oa_t1d_s09_after_the_change_to_the_app_every_value_is_back(
    hass: Any, enable_custom_integrations: Any, hass_storage: Any, tmp_path: Any
) -> None:
    """OA-T1d-S09 (task 10a d): with the source switched on, every entity
    that showed a value before O -> A shows one again once the change is
    done (but those that may lose their source in the change, 3.16,
    RV-OA-T1d W-4: here the local single entity of the hot gas temperature
    the Open Web API fed, a path no access of A delivers, OA-11b). The app
    plant of the harness
    counted less than the simulator (working times 335 h against 12500 h,
    energy totals): a counter does not fall, and nine of them stayed
    unavailable for the whole hour. The simulator answers the app plant's
    numbers since (align_open_web_api, also the parts of a list)."""
    async with mode_harness(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    ) as harness:
        await harness.advance(300, step=60)
        evidence = await harness.change(("cloud_change_to_app",), restart=False)
        await harness.advance(300, step=60)
        register = harness.register()
    shown = {
        entity_id
        for entity_id, state in evidence.before.states.items()
        if state.get("state") not in (None, "unavailable", "unknown")
    }
    assert any("operating_time" in entity_id for entity_id in shown), shown
    stuck = {
        entity_id
        for entity_id in shown
        if register.states.get(entity_id, {}).get("state") == "unavailable"
    } - {
        entity_id
        for entity_id in sourceless(register)
        if may_lose_source(evidence, entity_id)
    }
    assert not stuck, sorted(stuck)


HOT_GAS_ENTITY: Final = "sensor.heating_heat_generator_1_hot_gas_temperature_tr6"
HOT_GAS_ROW: Final = (
    "sensor",
    f"{GATEWAY_ID}:local_only:heatSources:hs1:refrigerant:hotGasTemp",
)


async def _until_read(harness: ModeHarness, path: str, steps: int) -> bool:
    """Steps of a minute until the local access has read ``path`` (at most
    ``steps``); whether it did."""
    for _ in range(steps):
        mark = len(harness.local.reads)
        await harness.advance(60, step=60)
        if any(
            str(getattr(request, "path", request)) == path
            for request in harness.local.reads[mark:]
        ):
            return True
    return False


@pytest.mark.parametrize(
    ("start", "steps"),
    [
        pytest.param("O", ("add_local", "remove_open_web_api"), id="O-L"),
        pytest.param("OL", ("remove_open_web_api",), id="OL-L"),
    ],
)
async def test_oa_11b_s21_the_local_access_takes_over_a_value_of_the_open_web_api(
    hass: Any,
    enable_custom_integrations: Any,
    hass_storage: Any,
    tmp_path: Any,
    start: str,
    steps: tuple[str, ...],
) -> None:
    """OA-11b-S21 (task 2 of OA-11b, E16 rule 7, 8C-c): a local single value
    the Open Web API feeds (the hot gas temperature of hs1; its simulator
    answers 42.5 °C) is taken over by the local access of a plant that offers
    the path (the local test plant answers 41.5 °C, LOCAL_AFTER) in O -> L
    and OL -> L once the local access has read it: the same row and entity
    ID, from the last step on only the local access's value, never a stand-in
    without a source, and a real entity with that value at the end. Runs with
    the bridge that fires each timer at its test time (a measurement,
    OA-T1d-S21). The states written in the instant of the step itself may be
    unavailable: removing an access rebuilds the entities of the plant in the
    same pass, back within the same second of test time (RV-OA-11b round 2,
    owner OA-ON; outside E16)."""
    written: list[tuple[float, str, bool]] = []
    harness = mode_harness(
        hass, start, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    # A measurement (OA-T1d-S21): the local scheduler's short waits end at
    # their test time, so the added local access reads as in OL (with the
    # old bridge it read one path per step; RV-OA-11b round 2, W-R2-1).
    harness.bridge.ordered = True
    async with harness:
        # A minute after the start is enough here (TL-20, KL-R2-3).
        await harness.advance(60, step=60)

        @callback
        def note(event: Any) -> None:
            if (state := event.data.get("new_state")) is None:
                return
            entity = hass.data["entity_components"]["sensor"].get_entity(HOT_GAS_ENTITY)
            written.append(
                (
                    harness.bridge.elapsed,
                    state.state,
                    bool(getattr(entity, "sourceless", False)),
                )
            )

        for step in steps[:-1]:
            await harness.run_step(step)
        # The ordered bridge reads it within a few minutes (TL-20).
        assert await _until_read(harness, HOT_GAS, 10), "the local access never read it"
        before = harness.register()
        unsub = async_track_state_change_event(hass, [HOT_GAS_ENTITY], note)
        try:
            at = harness.bridge.elapsed
            await harness.run_step(steps[-1])
            await harness.advance(SETTLE_SECONDS, step=60)
        finally:
            unsub()
        after = harness.register()
        mode = harness.current_mode()
    assert mode == "L"
    assert before.states[HOT_GAS_ENTITY]["state"] not in ("unavailable", "unknown")
    assert before.entities[HOT_GAS_ROW]["entity_id"] == HOT_GAS_ENTITY
    assert after.entities[HOT_GAS_ROW]["entity_id"] == HOT_GAS_ENTITY
    assert written, "the entity wrote no state in the change"
    assert not [item for item in written if item[2]], written
    assert {state for when, state, _ in written if when > at} <= {"41.5"}, written
    assert {state for _, state, _ in written} - {"unavailable"} == {"41.5"}, written
    state = after.states[HOT_GAS_ENTITY]
    assert state["state"] == "41.5", state
    assert not state["sourceless"] and not state["restored"], state


SECOND_CIRCUITS: Final = (
    "sensor.heating_heating_circuit_2_target_temperature",
    "sensor.heating_hot_water_2_hot_water_temperature",
)


async def test_oa_11b_s23_sensors_the_app_plant_lacks_stay_objects(
    hass: Any, enable_custom_integrations: Any, hass_storage: Any, tmp_path: Any
) -> None:
    """OA-11b-S23 (task 3 of OA-11b, plan 3.16 rule of existence): sensors
    registered for circuits the app plant lacks (heating circuit 2, hot
    water 2; from OL, then the local plant view) stay objects when the app
    joins the local plant view and after a new start in AL: stand-ins without
    a source of the app's view, never restored placeholders (before:
    placeholders for the whole hour after add_app, OA-T1d 10a(b), and again
    after a new start)."""
    async with mode_harness(
        hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        # As the witness of OA-T1d: a new start in OL, then the local plant
        # view (its rows of the second circuits come within its hour; the
        # state between, OL with the source off, only settles: TL-20,
        # OA-T1d-N6).
        await harness.reload_and_restart(("reload",))
        await harness.change(
            ("off_open_web_api", "remove_open_web_api"),
            restart=False,
            hour_between=False,
        )
        registry = er.async_get(hass)
        assert all(registry.async_get(item) for item in SECOND_CIRCUITS)
        evidence = await harness.change(("add_app",), restart=("restart",))
    assert evidence.mode == "AL"
    for register in (evidence.after, evidence.restarted):
        assert register is not None
        for entity_id in SECOND_CIRCUITS:
            state = register.states.get(entity_id)
            assert state is not None and not state["restored"], (entity_id, state)


RETIRED: Final = {
    kind: f"{GATEWAY_ID}:oa11b:retired:{kind}" for kind in ("none", "own", "other")
}


@pytest.mark.parametrize(
    ("mode", "kept"),
    [
        pytest.param("A", {"other"}, id="A"),
        pytest.param("AL", {"other"}, id="AL"),
        pytest.param("O", {"none", "own", "other"}, id="O"),
    ],
)
async def test_oa_11b_s25_an_entry_the_app_no_longer_delivers_stays_a_placeholder(
    hass: Any,
    enable_custom_integrations: Any,
    hass_storage: Any,
    tmp_path: Any,
    mode: str,
    kept: set[str],
) -> None:
    """OA-11b-S25 (K-R2-1 of RV-OA-11b, plan 7.1 and 3.16): under the app (A,
    AL) a registered cloud entry the app no longer delivers (no inventory
    row, or the app's own binding wrote its row last) is a restored
    placeholder after a new start, without an entity object, so Home
    Assistant offers to delete it as before; only an entry whose row another
    binding of the plant wrote last (the local access in AL, a removed one in
    A; OA-T1d 10a(b)) gets a stand-in without a source. Under the Open Web
    API (O) every one of them stays an object without a source (E16, rule of
    existence; OA-11a)."""
    registry = er.async_get(hass)
    async with mode_harness(
        hass,
        mode,
        hass_storage=hass_storage,
        tmp_path=tmp_path,
        source_on=mode == "O",
    ) as harness:
        await harness.advance(300, step=60)
        entry = harness.entry
        assert entry is not None
        owner = entry.runtime_data
        cloud = CLOUD_OF[mode]
        assert cloud is not None
        # The cloud binding that delivers the entries: the app's or the Open
        # Web API's.
        own = next(
            key
            for key, source in harness.sources().items()
            if isinstance(
                source,
                (
                    BoschBuderusDataUpdateCoordinator,
                    managed_open_web_api.OpenWebApiCoordinator,
                ),
            )
        )
        bindings = owner.connections.snapshot.bindings
        binding = bindings[own]
        # Another binding of the plant: the local access in AL; in A one of a
        # removed access (the plant view's local access, OA-T1d 10a(b)).
        other = next((key for key in bindings if key != own), "removed-binding")
        ids: dict[str, str] = {}
        for kind, unique_id in RETIRED.items():
            ids[kind] = registry.async_get_or_create(
                "sensor",
                DOMAIN,
                unique_id,
                config_entry=entry,
                original_name=f"Retired {kind}",
            ).entity_id
            if kind == "none":
                continue
            # The row the inventory keeps (plan 3.14): the binding that wrote
            # it last, the cloud binding's own or another one.
            owner.inventory._entities[("sensor", unique_id)] = RetainedEntity(
                "sensor",
                unique_id,
                binding.target_id,
                own if kind == "own" else other,
                inventory_family(binding.adapter) or "",
                unique_id,
                "/system/retired",
            )
        await owner.inventory.save()
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        await harness.fresh_budget()
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await harness.sources_started()
        components = hass.data["entity_components"]
        mark = harness.counts()
        for _ in range(int(RESTART_LIMIT / RESTART_STEP)):
            if harness.counts().of(cloud) > mark.of(cloud) and components[
                "sensor"
            ].get_entity("sensor.heating_outdoor_temperature"):
                break
            await harness.advance(RESTART_STEP, step=RESTART_STEP)
        await harness.advance(60, step=RESTART_STEP)
        register = harness.register()
        objects = {kind: components["sensor"].get_entity(ids[kind]) for kind in ids}
    for kind, entity_id in ids.items():
        state = register.states.get(entity_id)
        assert state is not None, (kind, state)
        if kind in kept:
            assert state["sourceless"] and not state["restored"], (kind, state)
            continue
        assert state["restored"] and not state["sourceless"], (kind, state)
        assert objects[kind] is None, kind


async def _fired_in(
    hass: Any, step: float, *, ordered: bool
) -> list[tuple[str, float]]:
    """The loop timers of a 30 s limit and a 40 s end and an interval of
    10 s, all set late in a run (at 3000 s), with the test time each fired
    at over the next 60 s in steps of ``step``."""
    bridge = LoopBridge(hass, SteadyClock(), ordered=ordered)
    await bridge.advance(3000, step=1000)
    fired: list[tuple[str, float]] = []

    def note(name: str) -> Callable[..., None]:
        # To a tenth: a timer is noted a few microseconds of real time after
        # it was set.
        return lambda *_: fired.append((name, round(bridge.elapsed, 1)))

    loop = asyncio.get_running_loop()
    timers = [loop.call_later(30, note("limit")), loop.call_later(40, note("end"))]
    unsub = async_track_time_interval(
        hass, callback(note("tick")), timedelta(seconds=10)
    )
    try:
        await bridge.advance(60, step=step)
    finally:
        unsub()
        for timer in timers:
            timer.cancel()
    return fired


async def test_oa_t1d_s20_the_bridge_fires_each_timer_at_its_test_time(
    hass: Any,
) -> None:
    """OA-T1d-S20 (task 8): with ``ordered`` the bridge fires
    every timer due within a step at its own test time and in the order of
    its due time, so steps of a minute and of 10 s give the same; a loop
    timer set late in a run counts its delay from the test time it was set.
    Without it a step fires every timer due by its end at once, and a timer
    set late fires at the next step (the 30 s limit with the end of the
    wait)."""
    expected = [("tick", 3000.0 + 10 * n) for n in range(1, 7)]
    expected += [("limit", 3030.0), ("end", 3040.0)]
    for step in (60.0, 10.0):
        fired = await _fired_in(hass, step, ordered=True)
        assert sorted(fired, key=lambda item: (item[1], item[0])) == sorted(
            expected, key=lambda item: (item[1], item[0])
        ), (step, fired)
        assert [name for name, _ in fired if name != "tick"] == ["limit", "end"]
    jumped = await _fired_in(hass, 60.0, ordered=False)
    assert ("limit", 3060.0) in jumped and ("end", 3060.0) in jumped, jumped


async def test_oa_t1d_s22_a_coordinator_refreshes_on_the_whole_second_of_the_test_time(
    hass: Any,
) -> None:
    """OA-T1d-S22: with ``ordered`` a coordinator of Home Assistant refreshes
    at the whole second of the test time plus its own fraction, every
    interval exactly, as on a running system: it counts from the whole second
    of the loop's time, and on the real time that cut 0 to 1 s off each
    interval at random (a bulk query every 900 or 960 s, 72 to 77 in six
    hours)."""
    bridge = LoopBridge(hass, SteadyClock(), ordered=True)
    await bridge.advance(0.7)
    refreshed: list[float] = []

    async def update() -> None:
        refreshed.append(bridge.elapsed)

    coordinator = DataUpdateCoordinator(
        hass,
        logging.getLogger(__name__),
        config_entry=None,
        name="OA-T1d-S22",
        update_method=update,
        update_interval=timedelta(seconds=60),
    )
    unsub = coordinator.async_add_listener(lambda: None)
    try:
        await bridge.advance(130, step=10)
    finally:
        unsub()
    fraction = coordinator._microsecond
    assert refreshed == pytest.approx([60 + fraction, 120 + fraction], abs=1e-6)


# Three hours of O with the source on and the bridge that fires each timer at
# its test time (measured alike in steps of a minute and of 10 s): a bulk
# query every 900 s and the recordings (14 of the start). Six hours took 15 to
# 17 s and read the same per hour (72 bulk queries; TL-20, OA-T1d-N6).
THREE_HOURS_OF_O: Final = {"/gateway/query": 36, "/recordings": 14}


async def test_oa_t1d_s31_a_register_check_runs_its_hour_coarse_and_scans_ahead(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog
) -> None:
    """OA-T1d-S31 (TL-20 of the matrix, RV-OA-T1d round 7 KL-R7-2): a change
    checked for its register only (P10, P10a) runs its hour in steps of five
    minutes (a dozen refreshes of the app cloud instead of about sixty) and
    lets the local scan go on with each timer at its own test time before
    the reload, so the reload reads no path first that the live entry had
    not read (read_later stays empty; with the old hour 57 paths here, 126
    for T06 with the source off)."""
    (t,) = [t for t in SOURCE_ON_ROWS if t.row == "T06"]
    evidence = await _run_row(
        hass,
        hass_storage,
        tmp_path,
        caplog,
        t,
        write=False,
        restart=("reload",),
        source_on=True,
        hour_between=False,
        register_only=True,
    )
    assert evidence.scan_waited >= SCAN_STEP, evidence.scan_waited
    assert evidence.read_later == frozenset(), sorted(evidence.read_later)[:5]
    # The step itself: the local requests of the window follow the real time
    # with the old bridge (alone 25 in steps of five minutes, 73 in steps of
    # a minute, but 56 under load), so they are no measure of it.
    assert evidence.window_step == REGISTER_WINDOW_STEP, evidence.window_step


@pytest.mark.parametrize("step", [60.0, 10.0])
async def test_oa_t1d_s21_three_hours_read_the_same_in_any_step(
    hass: Any, enable_custom_integrations: Any, hass_storage: Any, tmp_path: Any, step
) -> None:
    """OA-T1d-S21 (task 8): three hours of O with the source on,
    with the bridge that fires each timer at its test time, read the same
    in steps of a minute and of 10 s (before, the readings in steps of a
    minute depended on the real time: 55, 66 or 67 against always 67 in
    steps of 10 s; and a coordinator's refresh lost up to a second per
    interval to the real time, OA-T1d-S22)."""
    harness = mode_harness(
        hass, "O", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    # From the start on: the set-up steps in the same way.
    harness.bridge.ordered = True
    async with harness:
        mark = len(harness.simulator.journal)
        await harness.advance(3 * 3600, step=step)
        kinds: dict[str, int] = {}
        for entry in harness.simulator.journal[mark:]:
            path = entry.template or entry.resource or entry.path
            kind = "/recordings" if path.startswith("/recordings/") else path
            kinds[kind] = kinds.get(kind, 0) + 1
    assert kinds == THREE_HOURS_OF_O, kinds


class _Run:
    """A recordings manager as recordings_busy sees it."""

    def __init__(self, running: bool) -> None:
        self.running = running


async def test_a_step_waits_for_a_recordings_run_in_flight(hass) -> None:
    """OA-T1d-S15 (task 11): a run of the recordings is a background task
    Home Assistant does not wait for; the bridge waits for it before the
    next step (its request would otherwise end with a timeout of the loop
    that step's time change fires), but not for a run that waits on the
    test clock (that wait ends only when the clock moves)."""
    harness = ModeHarness(hass, "O")
    assert harness.recordings_busy in harness.bridge.busy
    assert not harness.recordings_busy()
    run = _Run(running=True)
    harness.recordings_managers.add(run)
    assert harness.recordings_busy()
    sleeping = asyncio.ensure_future(harness.clocked.sleep(15))
    await asyncio.sleep(0)
    assert harness.clocked.waiting == 1
    assert not harness.recordings_busy()
    harness.clock.advance(15)
    await sleeping
    assert harness.clocked.waiting == 0
    assert harness.recordings_busy()
    run.running = False
    assert not harness.recordings_busy()


class _Scheduler:
    """A local scheduler as local_busy sees it: its two loops and reads."""

    def __init__(self, loop_task: asyncio.Task[None]) -> None:
        self._main = loop_task
        self._age = loop_task
        self._workers: dict[str, asyncio.Task[None]] = {}


async def test_oa_t1d_s23_a_long_phase_in_l_lets_the_bridge_move_on(
    hass, enable_custom_integrations, hass_storage, tmp_path, caplog
) -> None:
    """OA-T1d-S23 (RV-OA-T1d round 4): after an hour in L with the source
    switched on the Open Web API joins (the way of T02): the ageing loop of
    the local values wakes at once again and again while the test clock
    stands still, and the bridge moves on all the same (before, quiet()
    failed on local_busy in three of three runs)."""
    async with mode_harness(
        hass, "L", hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    ) as harness:
        await harness.advance(3600, step=60)
        evidence = await harness.change(
            ("add_open_web_api",), caplog=caplog, write=False, restart=False
        )
        # Its wakes at once never came in clock states in a row (no spin).
        assert harness.spinning == []
    assert evidence.mode == "OL"


async def test_oa_t1d_s24_a_loop_that_keeps_waking_at_once_fails_the_test(
    hass,
) -> None:
    """OA-T1d-S24 (RV-OA-T1d round 5): a loop of the local scheduler that
    wakes at once again and again, also after the test clock moved, would
    spin on a running system. Parked in AT_ONCE_SPIN_STEPS clock states in a
    row, its wait fails with the name of the loop, and the harness fails the
    next step with it; a real wait after each parking starts the count anew,
    and so does a clock state in which the loop only wakes at once a few times
    and is not parked (the clock moved on while it worked)."""
    parked: weakref.WeakKeyDictionary[Any, list[Callable[[], bool]]] = (
        weakref.WeakKeyDictionary()
    )
    spinning: list[str] = []
    clock = ModeHarness(hass, "L").clock
    wait = clocked_service_wait(clock, parked, spinning)
    forever = asyncio.ensure_future(asyncio.Event().wait())
    scheduler = _Scheduler(forever)

    async def steps(loop: asyncio.Task[None], limit: int) -> None:
        # One step of the clock each time the loop is parked on it.
        for _ in range(limit):
            for _ in range(200):
                if loop.done() or any(asleep() for asleep in parked[scheduler]):
                    break
                await asyncio.sleep(0.01)
            if loop.done():
                return
            clock.advance(5)

    async def resting() -> None:
        wake = asyncio.Event()
        for _ in range(AT_ONCE_SPIN_STEPS + 1):
            for _ in range(AT_ONCE_REPEATS):
                await wait(scheduler, wake, 0.0)
            await wait(scheduler, wake, 5.0)

    async def stuttering() -> None:
        wake = asyncio.Event()
        for _ in range(AT_ONCE_REPEATS):  # parked in this clock state
            await wait(scheduler, wake, 0.0)
        for _ in range(AT_ONCE_REPEATS - 1):  # in the next only at once ...
            await wait(scheduler, wake, 0.0)
        clock.advance(1)  # ... while the clock moves on as the loop works
        for _ in range(2 * AT_ONCE_REPEATS):  # then parked in two states
            await wait(scheduler, wake, 0.0)

    async def spin() -> None:
        wake = asyncio.Event()
        while True:
            await wait(scheduler, wake, 0.0)

    parked[scheduler] = []
    stutter = asyncio.create_task(stuttering(), name="stuttering loop")
    try:
        await steps(stutter, AT_ONCE_SPIN_STEPS + 1)
        assert stutter.done(), "the stuttering loop did not end"
        stutter.result()  # three parkings, but not in clock states in a row
    finally:
        stutter.cancel()
    assert spinning == []
    rest = asyncio.create_task(resting(), name="resting loop")
    try:
        await steps(rest, 4 * AT_ONCE_SPIN_STEPS)
        assert rest.done()
        rest.result()  # parked once per clock state, a real wait in between
    finally:
        rest.cancel()
    assert spinning == []
    spinner = asyncio.create_task(spin(), name="spinning loop")
    try:
        await steps(spinner, AT_ONCE_SPIN_STEPS + 2)
        assert spinner.done(), "a loop that keeps waking at once went on"
    finally:
        spinner.cancel()
        forever.cancel()
    message = (
        f"'spinning loop' wakes at once in {AT_ONCE_SPIN_STEPS} steps in a row"
        " - would spin in operation"
    )
    with pytest.raises(AssertionError) as raised:
        spinner.result()
    assert str(raised.value) == message
    assert spinning == [message]
    harness = ModeHarness(hass, "L")
    harness.spinning.extend(spinning)
    with pytest.raises(AssertionError, match="'spinning loop' wakes at once"):
        harness.local_busy()


async def test_oa_t1d_s25_a_loop_that_wakes_too_often_fails_the_test(hass) -> None:
    """OA-T1d-S25 (RV-OA-T1d round 6): a loop of the local scheduler whose
    last WAKE_WINDOW waits ask for too little time would wake more than
    MAX_WAKES_PER_SECOND (40) times a second in operation (the product waits
    at least 0.01 s): waits of 0 s and 0.011 s by turns (95 a second), or of
    0.02 s (50 a second), end the count of wakes at once each time and, with
    the old bridge, wake once a step; the wait fails with the name of the
    loop. Waits of 0.06 s (about 17 a second) do not, nor do the loops of the
    harness runs (at most 21 a second, measured)."""
    clock = ModeHarness(hass, "L").clock
    forever = asyncio.ensure_future(asyncio.Event().wait())

    async def run(name: str, delays: Iterator[float]) -> list[str]:
        parked: weakref.WeakKeyDictionary[Any, list[Callable[[], bool]]] = (
            weakref.WeakKeyDictionary()
        )
        spinning: list[str] = []
        wait = clocked_service_wait(clock, parked, spinning)
        scheduler = _Scheduler(forever)
        parked[scheduler] = []
        wake = asyncio.Event()

        async def loop() -> None:
            for delay in delays:
                await wait(scheduler, wake, delay)

        task = asyncio.create_task(loop(), name=name)
        try:
            for _ in range(3 * WAKE_WINDOW):
                for _ in range(200):
                    if task.done() or any(asleep() for asleep in parked[scheduler]):
                        break
                    await asyncio.sleep(0.005)
                if task.done():
                    break
                clock.advance(0.1)  # past each wait of the loop
            assert task.done(), f"{name} did not end"
        finally:
            task.cancel()
        if task.exception() is not None:
            assert spinning == [str(task.exception())]
        return spinning

    by_turns = itertools.islice(itertools.cycle((0.0, 0.011)), 2 * WAKE_WINDOW)
    found = await run("turning loop", by_turns)
    assert len(found) == 1, found
    assert re.fullmatch(
        rf"'turning loop' asks for 0\.5\d s in {WAKE_WINDOW} waits \(9\d wakes a"
        r" second\) - would spin in operation",
        found[0],
    ), found
    steady = await run("steady loop", itertools.repeat(0.02, 2 * WAKE_WINDOW))
    assert steady == [
        f"'steady loop' asks for 1.00 s in {WAKE_WINDOW} waits (50 wakes a second)"
        " - would spin in operation"
    ]
    calm = await run("calm loop", itertools.repeat(0.06, 2 * WAKE_WINDOW))
    assert calm == []
    forever.cancel()


async def test_oa_t1d_s26_a_parked_wake_at_once_ends_within_its_step(hass) -> None:
    """OA-T1d-S26 (FIX-LP): with ordered=False the bridge of the harness lets
    a parked wake at once of the local scheduler end at its own test time
    within the step, not at the end of the next step. A value at its
    freshness boundary in every step (FIX-LP measured three paths in three
    steps of 60 s) wakes the ageing loop at once, it is parked, finds the
    value expired 0.01 s later and waits for the next boundary: no spin
    (before, the parked wait ended at the next step end, where the next
    boundary stood, and the spin guard counted three single wakes)."""
    parked: weakref.WeakKeyDictionary[Any, list[Callable[[], bool]]] = (
        weakref.WeakKeyDictionary()
    )
    spinning: list[str] = []
    short: list[float] = []
    clock = ModeHarness(hass, "L").clock
    wait = clocked_service_wait(clock, parked, spinning, short)
    forever = asyncio.ensure_future(asyncio.Event().wait())
    scheduler = _Scheduler(forever)
    parked[scheduler] = []

    def busy() -> bool:
        if spinning:
            raise AssertionError(spinning[0])
        return not any(asleep() for asleep in parked[scheduler])

    bridge = ShortWaitBridge(hass, clock, short=short, busy=(busy,))
    start = clock.monotonic()
    woke: list[float] = []

    async def ageing() -> None:
        wake = asyncio.Event()
        for boundary in range(1, 2 * AT_ONCE_SPIN_STEPS + 1):
            for _ in range(AT_ONCE_REPEATS):  # at the boundary: at once
                await wait(scheduler, wake, 0.0)
            woke.append(round(clock.monotonic() - start, 6))
            # Expired now: the next value is due for renewal just before the
            # end of the step and stands on its boundary at the step end.
            await wait(
                scheduler, wake, start + 60 * boundary - 0.001 - clock.monotonic()
            )
        await wait(scheduler, wake, 3600.0)  # parked until the test ends

    task = asyncio.create_task(ageing(), name="local value expiry")
    try:
        await bridge.advance(60 * 2 * AT_ONCE_SPIN_STEPS, step=60)
        assert spinning == []
        assert woke == [round(0.01 + 60 * n, 6) for n in range(2 * AT_ONCE_SPIN_STEPS)]
        assert not short
    finally:
        task.cancel()
        forever.cancel()


def test_oa_t1d_s27_the_local_test_plant_answers_with_the_unit_of_its_path() -> None:
    """OA-T1d-S27 (task 5 of RV-OA-T1d round 6): the local test plant
    answers each path in the unit a K40 sends for its kind, no longer "C"
    for every path: the volume flow of a heat source as in the redacted
    capture (also for a heat source it lacks), the humidity in %, a
    temperature in C; a count, a state or a text without a unit; a recording
    keeps "C" (its series are no single values)."""
    flow = CAPTURED_UNITS["/heatSources/hsN/pumpVolumeFlow"]
    assert flow == "l/h"
    assert unit_of("/heatSources/hs1/pumpVolumeFlow") == flow
    assert unit_of("/heatSources/hs2/pumpVolumeFlow") == flow
    assert unit_of("/heatingCircuits/hc1/actualHumidity") == "%"
    assert unit_of("/dhwCircuits/dhw1/friwaPrimaryPumpModulation") == "%"
    assert unit_of("/heatSources/hs1/refrigerant/hotGasTemp") == "C"
    assert unit_of("/heatSources/hs1/numberOfStarts") is None
    assert unit_of("/heatSources/actualHeatDemand") is None
    assert unit_of("/system/healthStatus") is None
    # Only the capture knows the unit of a working time.
    assert unit_of("/heatSources/workingTime/totalSystem") == "s"
    assert unit_of("/recordings/heatSources/emon/total") == "C"


async def test_the_local_scheduler_waits_on_the_test_clock(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-T1d-S16 (OA-11a-S10 went through under load): the scheduler of
    the local reads waits for its next wake on the test clock, not on the
    loop's real time, and a step of the bridge waits while it is at work (a
    read runs, or a loop is not parked on the clock); a wake due at once
    only yields, an event ends a wait at once; a read that waits on the test
    clock (for a pause) is not at work (RV-OA-T1d KL-6); a loop the clock or
    the event woke is at work at once, before it runs again (else the step
    ended in between, and a value that aged out at its end showed its old
    state in the register at random)."""
    async with mode_harness(
        hass, "L", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        services = list(harness.local_services)
        assert services
        assert all(
            "clocked_service_wait" in type(service)._wait.__qualname__
            for service in services
        )
        assert harness.local_busy in harness.bridge.busy
        assert not harness.local_busy()  # the running access is parked
    parked: weakref.WeakKeyDictionary[Any, list[Callable[[], bool]]] = (
        weakref.WeakKeyDictionary()
    )
    clock = ModeHarness(hass, "L").clock
    wait = clocked_service_wait(clock, parked)
    forever = asyncio.ensure_future(asyncio.Event().wait())
    scheduler = _Scheduler(forever)
    event = asyncio.Event()
    waiting = asyncio.ensure_future(wait(scheduler, event, 5.0))
    await asyncio.sleep(0)
    assert [asleep() for asleep in parked[scheduler]] == [True]
    await asyncio.sleep(0.02)  # real time passes: the wait goes on
    assert not waiting.done()
    clock.advance(5)
    # Woken: at work at once, before the loop runs again.
    assert [asleep() for asleep in parked[scheduler]] == [False]
    await asyncio.wait((waiting,), timeout=1)
    assert waiting.done(), "the wait did not end when the test clock moved"
    assert parked[scheduler] == []
    waiting = asyncio.ensure_future(wait(scheduler, event, 60.0))
    await asyncio.sleep(0)
    event.set()
    assert [asleep() for asleep in parked[scheduler]] == [False]
    await asyncio.wait_for(waiting, 1)
    await asyncio.wait_for(wait(scheduler, asyncio.Event(), 0.0), 1)
    # A wake at once that comes again and again while the test clock stands
    # still waits its 0.01 s on the test clock (parked; RV-OA-T1d round 4).
    again = asyncio.Event()
    for _ in range(AT_ONCE_REPEATS - 1):
        await asyncio.wait_for(wait(scheduler, again, 0.0), 1)
    held = asyncio.ensure_future(wait(scheduler, again, 0.0))
    await asyncio.sleep(0.02)
    assert not held.done()
    assert [asleep() for asleep in parked[scheduler]] == [True]
    clock.advance(0.01)
    await asyncio.wait_for(held, 1)
    # Once the clock moved, a wake at once only yields again.
    yielded = asyncio.ensure_future(wait(scheduler, again, 0.0))
    await asyncio.sleep(0.02)
    assert yielded.done(), "a wake at once after the clock moved was parked"
    harness = ModeHarness(hass, "L")
    harness.local_services.add(scheduler)
    assert harness.local_busy()  # neither loop parked
    harness.parked[scheduler] = [lambda: True, lambda: False]
    assert harness.local_busy()  # a loop woken that has not run again
    harness.parked[scheduler] = [lambda: True, lambda: True]
    assert not harness.local_busy()
    sleeper = asyncio.ensure_future(harness.clocked.sleep(30))
    scheduler._workers["/y"] = sleeper
    await asyncio.sleep(0)
    assert not harness.local_busy()  # a read waits on the test clock
    harness.clock.advance(30)
    await asyncio.wait_for(sleeper, 1)
    scheduler._workers["/x"] = asyncio.ensure_future(asyncio.Event().wait())
    assert harness.local_busy()  # a read runs
    scheduler._workers["/x"].cancel()
    forever.cancel()
    await asyncio.wait((forever, scheduler._workers["/x"]))


def _held_harness_methods() -> list[str]:
    """Names in loaded modules bound to a method of a ModeHarness."""
    return [
        f"{name}.{attribute}"
        for name, module in list(sys.modules.items())
        if isinstance(module, ModuleType)
        for attribute, value in list(vars(module).items())
        if isinstance(value, MethodType) and isinstance(value.__self__, ModeHarness)
    ]


async def test_oa_t1d_s30_no_module_keeps_a_method_of_a_harness_that_ended(
    hass: Any,
    enable_custom_integrations: Any,
    hass_storage: Any,
    tmp_path: Any,
) -> None:
    """OA-T1d-S30: while a harness runs it puts its own methods in place of
    classes of the integration (the recordings manager, the manager of the
    local pauses); once it ended no loaded module keeps one of them (the
    sensor platform of the recordings, loaded first under the patch, kept the
    first harness of each worker with its Home Assistant)."""
    async with mode_harness(
        hass, "AL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        assert _held_harness_methods()
    assert _held_harness_methods() == []
