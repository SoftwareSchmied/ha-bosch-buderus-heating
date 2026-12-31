"""OA-UX2: the options dialogs of the Open Web API and the cloud change
(cloud_change_flow.py, open_web_api_options_flow.py, cloud_options_flow.py,
connection_flow.py, connection_status.py; Plan 6.3 to 6.5).

The flows run on the synthetic AL plant of v0.9.6-beta.1 (gateway 000123,
tests/helpers/mode_harness.py) and its derived modes; the key checks talk to
the simulated Open Web API (tests/helpers/open_web_api_server.py, real HTTP
on 127.0.0.1, synthetic keys). Nothing reaches the Open Web API, the
manufacturer cloud or a heating. The registry row of the Open Web API stays
dark in the product; the tests switch it on unless they check the dark rule.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic
from types import MappingProxyType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_RECONFIGURE
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import (
    access_behaviors,
    access_types,
    config_flow,
    managed_open_web_api,
    write_service,
)
from custom_components.bosch_buderus_heating import access_matrix as matrix
from custom_components.bosch_buderus_heating import cloud_change as command
from custom_components.bosch_buderus_heating import cloud_change_flow as change_flow
from custom_components.bosch_buderus_heating import connection_status as status
from custom_components.bosch_buderus_heating import open_web_api_key_entry as entry_key
from custom_components.bosch_buderus_heating.access_commands import (
    MODULES_NO_MATCH,
    MODULES_UNKNOWN,
    TARGET_OWNED,
    CloudCheck,
    NewAccess,
)
from custom_components.bosch_buderus_heating.access_types import (
    AccessKindUi,
    offered_cloud_kinds,
)
from custom_components.bosch_buderus_heating.cloud_change import WRITE_IN_FLIGHT
from custom_components.bosch_buderus_heating.configuration import ConfigurationError
from custom_components.bosch_buderus_heating.configuration_management import (
    ConfigurationManagement,
)
from custom_components.bosch_buderus_heating.connection_runtime import ConnectionPhase
from custom_components.bosch_buderus_heating.const import CONF_GATEWAY_IDS, DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.entry_sources import (
    HOLIDAYS,
    SWITCH_PROGRAMS,
    pointt_coordinators,
    without_cloud_account,
)
from custom_components.bosch_buderus_heating.managed_entry import ManagedEntry
from custom_components.bosch_buderus_heating.open_web_api_flow import KEYS_URL
from custom_components.bosch_buderus_heating.open_web_api_key_entry import (
    MODULE_NOTES,
    NEW_KEY_GATE,
    NO_ANSWER_LIMIT,
    NO_ANSWER_WINDOW,
    NO_USABLE_MODULES,
    RATE_LIMITED,
    check_key,
    check_plant,
)
from custom_components.bosch_buderus_heating.options_navigation import BACK
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.request_gate import (
    PLATFORM_SPACING_SECONDS,
    RequestGate,
)
from custom_components.bosch_buderus_heating.runtime import BoschBuderusRuntimeData
from custom_components.bosch_buderus_heating.write_service import open_web_api_view
from tests.ha_test_helpers import MockConfigEntry, flush_store
from tests.helpers.cloud_kind import open_web_api_row
from tests.helpers.mode_harness import base_case, derive_entry
from tests.helpers.open_web_api_server import (
    BASIC_INFO,
    DEFAULT_KEY,
    SimulatedOpenWebApi,
    default_gateway,
)
from tests.helpers.options_menu import connection_choice
from tests.models.configuration_model import DUMMY_CLOUD, registered
from tests.models.configuration_model import KEY as STORED_KEY
from tests.test_cloud_change import FACTS
from tests.test_request_gate import POLICY, Server, exchange
from tests.test_request_gate_store import build as gate_build
from tests.test_request_gate_store import restart as gate_restart
from tests.test_validity import _coordinator

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")

PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
GATEWAY = "000123"
OTHER_GATEWAY = "100000202"
NEW_KEY = "owa-test-key-new-4c1d"
KIND = "open_web_api"
APP = "singlekey_cloud"
DASH = "\u2013"
# The ten entries of the access menu of a key access (Plan 6.5).
KEY_ACCESS_MENU = [
    "connection_test",
    "connection_enabled",
    "connection_targets",
    "connection_discover",
    "connection_polling",
    "open_web_api_key_manage",
    "cloud_change",
    "connection_forget",
    "connection_remove",
    BACK,
]


# ------------------------------------------------------------- fixtures
def _offer(monkeypatch: pytest.MonkeyPatch) -> None:
    open_web_api_row(monkeypatch, offered=True)


@pytest.fixture
def offered(monkeypatch: pytest.MonkeyPatch) -> None:
    """The registry row of the Open Web API switched on (OA-ON)."""
    _offer(monkeypatch)


@pytest.fixture
def requests() -> Iterator[list[Any]]:
    """A spy on every HTTP request of the session; a request fails."""
    calls: list[Any] = []

    async def spy(self: aiohttp.ClientSession, *args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        raise AssertionError(f"a request was sent: {args}")

    with patch.object(aiohttp.ClientSession, "_request", spy):
        yield calls


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


@pytest.fixture
def wired(open_web_api: SimulatedOpenWebApi, session: aiohttp.ClientSession):
    """The key checks talk to the simulator (gateway 000123 of the plant)."""
    open_web_api.gateways.clear()
    open_web_api.add_gateway(default_gateway(GATEWAY))
    open_web_api.set_key(STORED_KEY, "valid")
    with (
        patch.object(entry_key, "OPEN_WEB_API_BASE_URL", open_web_api.base_url),
        patch.object(entry_key, "async_get_clientsession", lambda hass: session),
    ):
        yield open_web_api


@pytest.fixture
def no_watch():
    """The wait for the first values (OA-7-S05) is not part of the dialog."""
    with patch.object(command, "watch_first_values"):
        yield


# -------------------------------------------------------------- helpers
def _stored(mode: str) -> dict[str, Any]:
    (base,) = base_case()["entries"]
    return derive_entry(base, mode)


def _entry(hass, mode: str = "AL", stored: dict[str, Any] | None = None):
    stored = stored or _stored(mode)
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=stored["entry_id"],
        title="Heating",
        version=4,
        minor_version=stored["minor_version"],
        data=stored["data"],
        options=stored["options"],
    )
    entry.add_to_hass(hass)
    return entry


def _snapshot(hass, entry):
    return ConfigurationManagement(hass, entry).current()


def _ids(snapshot, kind: str) -> list[str]:
    return sorted(k for k, item in snapshot.connections.items() if item.kind == kind)


def _target(snapshot) -> str:
    (target,) = snapshot.targets
    return target


def _adapters(snapshot) -> list[str]:
    return sorted(binding.adapter for binding in snapshot.bindings.values())


def _flow(hass, result: Any) -> Any:
    return hass.config_entries.options._progress[result["flow_id"]]


async def _go(hass, result: Any, step: str) -> Any:
    assert step in result["menu_options"], (step, result["menu_options"])
    return await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": step}
    )


async def _send(hass, result: Any, data: dict[str, Any]) -> Any:
    return await hass.config_entries.options.async_configure(result["flow_id"], data)


async def _connections(hass, entry) -> Any:
    start = await hass.config_entries.options.async_init(entry.entry_id)
    return await _go(hass, start, "connections")


async def _access(hass, entry, connection_id: str) -> Any:
    listed = await _connections(hass, entry)
    return await _send(hass, listed, connection_choice(hass, listed, connection_id))


def _choices(result: Any, field: str) -> list[str]:
    for marker, selector in result["data_schema"].schema.items():
        if str(marker) == field:
            return [
                item["value"] if isinstance(item, dict) else item
                for item in selector.config["options"]
            ]
    raise AssertionError(field)


def _shown(result: Any) -> str:
    return json.dumps(
        {key: value for key, value in result.items() if key != "data_schema"},
        default=str,
    ) + repr(result.get("data_schema"))


def _texts(language: str) -> dict[str, Any]:
    name = "strings.json" if language == "strings" else f"translations/{language}.json"
    return json.loads((PACKAGE / name).read_text("utf-8"))


class _Running:
    """A running entry as the dialogs read it: phases and drivers only; no
    source and no request."""

    def __init__(self, snapshot, phase=ConnectionPhase.READY, driver=None, source=None):
        self.snapshot, self.phase, self.driver = snapshot, phase, driver
        self.source = source

    def connection_phase(self, key):
        return self.phase

    def source_phase(self, key):
        return ConnectionPhase.READY

    def connection_driver(self, key):
        return self.driver

    def source_data(self, key):
        return self.source

    def display_data(self, key):
        return None

    def local_state(self, key):
        return None

    def source_driver(self, key):
        return None


def _run(hass, entry, **kwargs: Any) -> _Running:
    owner = ManagedEntry.__new__(ManagedEntry)
    owner.connections = _Running(_snapshot(hass, entry), **kwargs)
    entry.runtime_data = owner
    return owner.connections


def _mixed(hass, entry_id: str | None = None) -> MockConfigEntry:
    """Two systems: …0123 on the app account (and local), …0202 on the Open
    Web API (OA-UX-12, FR-56)."""
    al, ol = _stored("AL"), _stored("OL")
    if entry_id is not None:
        al["entry_id"] = entry_id
    data, options = deepcopy(al["data"]), deepcopy(al["options"])
    (web,) = [k for k, c in ol["data"]["connections"].items() if c["kind"] == KIND]
    data["connections"][web] = deepcopy(ol["data"]["connections"][web])
    options["connections"][web] = deepcopy(ol["options"]["connections"][web])
    (target,) = data["targets"]
    plant = deepcopy(data["targets"][target])
    plant["identities"] = [
        {"namespace": "pointt_gateway", "value": OTHER_GATEWAY, "evidence": "synthetic"}
    ]
    plant.pop("legacy_identity", None)
    data["targets"]["plant-two"] = plant
    data["bindings"]["web-two"] = {
        **deepcopy(ol["data"]["bindings"][web]),
        "target_id": "plant-two",
        "locator": {"namespace": "pointt_gateway", "value": OTHER_GATEWAY},
    }
    options["targets"]["plant-two"] = {"read_order": ["web-two"], "local_plant": True}
    options["bindings"]["web-two"] = {"enabled": True}
    return _entry(
        hass,
        stored={
            **al,
            "minor_version": ol["minor_version"],
            "data": data,
            "options": options,
        },
    )


# ------------------------------------------------------------ dark rule
async def test_oa_ux2_s01_switched_off_no_dialog_menu_text_or_request(
    hass, requests, monkeypatch
) -> None:
    """OA-UX2-S01 (OA-UX-18, dark rule of the package): with the row switched
    off (B-101; offered since OA-ON) the list of accesses and the access
    menus of L/A/AL stay as before, the menu of a stored key access offers
    none of its entries, every step of the package leads to the main menu,
    the systems page has no notes,
    the status names no mode, the test of a key access sends nothing, the
    reconfiguration keeps its old text, and nothing is sent. RV-OA-UX2 KL-1:
    without a cloud "Add cloud access" goes straight to the brands, and a
    system on another kind of cloud gives the systems page no notes."""
    assert offered_cloud_kinds() == (APP, KIND)
    open_web_api_row(monkeypatch, offered=False)
    assert offered_cloud_kinds() == (APP,)
    # RV-OA-UX2 KL-1: without a cloud (and before an entry with one exists)
    # "Add cloud access" leads straight to the brands, no menu of kinds.
    lan = _entry(hass, "L", {**_stored("L"), "entry_id": "lan-entry"})
    first = await hass.config_entries.options.async_init(lan.entry_id)
    brands = await _go(hass, first, "connection_add_cloud")
    assert brands.get("step_id") == "connection_add_cloud", brands
    hass.config_entries.options.async_abort(brands["flow_id"])
    entry = _entry(hass, "AL")
    app = _ids(_snapshot(hass, entry), APP)[0]
    start = await hass.config_entries.options.async_init(entry.entry_id)
    assert "connection_add_cloud" not in start["menu_options"]
    listed = await _go(hass, start, "connections")
    assert "cloud_change" not in listed["menu_options"]
    menu = await _send(hass, listed, connection_choice(hass, listed, app))
    assert not {"cloud_change", "open_web_api_key_manage"} & set(menu["menu_options"])
    targets = await _go(hass, menu, "connection_targets")
    assert targets["step_id"] == "connection_targets"
    flow = _flow(hass, targets)
    for step in (
        "cloud_change",
        "cloud_change_confirm",
        "open_web_api_intro",
        "open_web_api_added",
        "open_web_api_key_manage",
        "open_web_api_key_validity",
    ):
        shown = await getattr(flow, f"async_step_{step}")()
        assert shown["step_id"] == "init", step
    reconfigure = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    assert reconfigure["reason"] == "connection_settings_required"
    ol = _entry(hass, "OL", {**_stored("OL"), "entry_id": "second-entry"})
    web = _ids(_snapshot(hass, ol), KIND)[0]
    key_menu = await _access(hass, ol, web)
    assert not set(KEY_ACCESS_MENU[3:8]) & set(key_menu["menu_options"])
    _run(hass, ol)
    assert "Operating mode" not in status.connection_description(hass, ol, web)
    assert status.other_cloud_plants(hass, ol, _snapshot(hass, ol), web) == ""
    assert await status.test_connection(hass, ol, web) == ("not_running", {})
    # RV-OA-UX2 KL-1: a system on another kind of cloud gives the systems
    # page no notes.
    mixed = _mixed(hass, "mixed-entry")
    both = _snapshot(hass, mixed)
    app_access = _ids(both, APP)[0]
    assert status.other_cloud_plants(hass, mixed, both, app_access) == ""
    page = await _go(hass, await _access(hass, mixed, app_access), "connection_targets")
    assert page["step_id"] == "connection_targets"
    assert "notes" not in (page.get("description_placeholders") or {})
    assert requests == []


# --------------------------------------------------- confirmation menu
@pytest.mark.usefixtures("no_watch")
async def test_oa_ux2_s02_the_confirmation_is_a_menu_and_back_changes_nothing(
    hass, offered, requests
) -> None:
    """OA-UX2-S02 (OA-UX-06, AK-31, FR-05): the list of accesses offers
    "Change the cloud access of a system"; the form offers every kind of
    cloud the registry offers and "no cloud"; the confirmation is a menu
    "Switch now" · "Switch and remove the old access" · "← Back" with the
    system and what changes; "Back" changes nothing; "Switch now" stores
    with one save and keeps the old sign-in; nothing is sent."""
    entry = _entry(hass, "AL")
    before = _snapshot(hass, entry)
    target = _target(before)
    listed = await _connections(hass, entry)
    form = await _go(hass, listed, "cloud_change")
    assert form["step_id"] == "cloud_change"
    assert _choices(form, "to_kind") == [APP, KIND, "none"]
    assert _choices(form, "target") == [target]
    confirm = await _send(hass, form, {"target": target, "to_kind": "none"})
    assert confirm["step_id"] == "cloud_change_confirm"
    assert confirm["menu_options"] == [
        "cloud_change_switch",
        "cloud_change_switch_remove",
        BACK,
    ]
    shown = confirm["description_placeholders"]
    assert shown["system"] == "…0123"
    assert "The previous cloud access serves no system afterwards." in shown["notes"]
    back = await _go(hass, confirm, BACK)
    assert back["step_id"] == "cloud_change"
    assert _snapshot(hass, entry) == before
    confirm = await _send(hass, back, {"target": target, "to_kind": "none"})
    calls: list[Any] = []
    real = hass.config_entries.async_update_entry

    def counted(*args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        return real(*args, **kwargs)

    with patch.object(hass.config_entries, "async_update_entry", counted):
        done = await _go(hass, confirm, "cloud_change_switch")
    assert done["step_id"] == "result_cloud_changed"
    assert len(calls) == 1
    after = _snapshot(hass, entry)
    assert _adapters(after) == ["k40_local"]
    assert _ids(after, APP) == _ids(before, APP)
    leave = await _send(hass, done, {})
    assert leave["step_id"] == "connections"
    assert requests == []


async def test_oa_ux2_s03_the_page_names_restrictions_limits_and_the_budget(
    hass, offered, requests
) -> None:
    """OA-UX2-S03 (OA-UX-06, Plan 6.4, G7): the page of a change to the Open
    Web API names the restricted functions and the controls with a write
    limit (EN and DE), and the way back if no values come; with the daily
    requests used up the switch is missing and the page says why."""
    entry = _entry(hass, "AL")
    target = _target(_snapshot(hass, entry))
    form = await _go(hass, await _connections(hass, entry), "cloud_change")
    flow = _flow(hass, form)
    flow._cc_target, flow._cc_kind = target, KIND
    facts = AsyncMock(return_value=FACTS)
    with patch.object(change_flow, "plant_facts", facts):
        page = await flow.async_step_cloud_change_confirm()
        hass.config.language = "de"
        flow._cc_edit = None
        german = await flow.async_step_cloud_change_confirm()
    notes = page["description_placeholders"]["notes"]
    assert "- Restricted: climate.circuit_1: setpoint_manual_only" in notes
    assert "- With a write limit: number.hot_water_target: 2 changes per 24 h" in notes
    assert '"Change the cloud access of a system"' in notes
    assert "cloud_change_switch" in page["menu_options"]
    german_notes = german["description_placeholders"]["notes"]
    assert "- Eingeschränkt: climate.circuit_1" in german_notes
    assert "- Mit Schreibgrenze: number.hot_water_target" in german_notes
    assert "„Cloud-Zugang einer Anlage ändern“" in german_notes
    hass.config.language = "en"
    flow._cc_edit = None
    used_up = AsyncMock(return_value=replace(FACTS, quota_level="exhausted"))
    with patch.object(change_flow, "plant_facts", used_up):
        held = await flow.async_step_cloud_change_confirm()
    assert held["menu_options"] == [BACK]
    assert "used up" in held["description_placeholders"]["notes"]
    assert "Change the cloud access" not in held["description_placeholders"]["notes"]
    assert requests == []


async def test_oa_ux2_s04_refusals_are_named_on_the_form_at_once(
    hass, offered, requests
) -> None:
    """OA-UX2-S04 (G8, RV-OA-7-N, OA-7 refusals): the same kind, a change of
    the system being sent (named at once, no wait of 75 s), a system that
    is gone and a refusal of the command are named on the form (EN and DE
    texts exist); nothing is stored and nothing is sent."""
    entry = _entry(hass, "AL")
    before = _snapshot(hass, entry)
    target = _target(before)
    form = await _go(hass, await _connections(hass, entry), "cloud_change")
    same = await _send(hass, form, {"target": target, "to_kind": APP})
    assert same["errors"] == {"base": "cloud_change_same_kind"}
    gone = await _flow(hass, same).async_step_cloud_change(
        {"target": "target_gone", "to_kind": "none"}
    )
    assert gone["errors"] == {"base": "configuration_changed"}
    started = monotonic()
    with patch.object(change_flow, "write_in_flight", return_value=True):
        busy = await _send(hass, gone, {"target": target, "to_kind": "none"})
    assert monotonic() - started < 1
    assert busy["errors"] == {"base": WRITE_IN_FLIGHT}
    confirm = await _send(hass, busy, {"target": target, "to_kind": "none"})
    refused = AsyncMock(side_effect=ConfigurationError(TARGET_OWNED))
    with patch.object(change_flow, "async_cloud_change", refused):
        named = await _go(hass, confirm, "cloud_change_switch")
    assert named["step_id"] == "cloud_change"
    assert named["errors"] == {"base": TARGET_OWNED}
    assert _snapshot(hass, entry) == before
    for language in ("en", "de"):
        errors = _texts(language)["options"]["error"]
        for code in ("cloud_change_same_kind", WRITE_IN_FLIGHT, TARGET_OWNED):
            assert errors[code], (language, code)
    assert requests == []


# ------------------------------------------- the ways to a key (KL-3)
@pytest.mark.usefixtures("no_watch")
async def test_oa_ux2_s05_the_cloud_change_gets_a_new_key_and_switches(
    hass, offered, wired
) -> None:
    """OA-UX2-S05 (KL-3: the way CLOUD_CHANGE as a real flow; G2): a system
    of the app account goes to the Open Web API without a stored key: the
    form opens the menu of the key, the checked key lists the gateway, one
    read of /system/basicInfo compares the system, the confirmation
    switches; the key never shows and nothing but the list and that read
    is sent."""
    sim = wired
    entry = _entry(hass, "AL")
    before = _snapshot(hass, entry)
    target = _target(before)
    form = await _go(hass, await _connections(hass, entry), "cloud_change")
    intro = await _send(hass, form, {"target": target, "to_kind": KIND})
    assert intro["step_id"] == "open_web_api_intro"
    assert intro["menu_options"] == ["open_web_api_key", "open_web_api_key_steps", BACK]
    key = await _go(hass, intro, "open_web_api_key")
    confirm = await _send(hass, key, {"api_key": DEFAULT_KEY, "key_validity": "365"})
    assert confirm["step_id"] == "cloud_change_confirm", confirm.get("errors")
    assert DEFAULT_KEY not in _shown(confirm)
    done = await _go(hass, confirm, "cloud_change_switch")
    assert done["step_id"] == "result_cloud_changed"
    after = _snapshot(hass, entry)
    assert _adapters(after) == ["k40_local", KIND]
    (web,) = _ids(after, KIND)
    assert after.connections[web].to_data()["credentials"] == {"api_key": DEFAULT_KEY}
    assert _ids(after, APP) == _ids(before, APP)
    assert sorted({entry.resource or entry.path for entry in sim.journal}) == sorted(
        {"/gateways", BASIC_INFO}
    )


async def test_oa_ux2_s06_add_cloud_access_keeps_the_key_resting(
    hass, offered, wired
) -> None:
    """OA-UX2-S06 (KL-3: the way ADD_ACCESS; B-037, Plan 6.3): "Add cloud
    access" offers the kinds of cloud the entry lacks as a menu; with a
    checked key the next menu offers to switch the system of the app
    account at once or to keep the access resting; resting stores the
    access without a system and moves nothing; its status names it resting
    with its key stored (K-8); a second key access is refused (RV-OA-UX2
    KL-R2-1)."""
    entry = _entry(hass, "AL")
    before = _snapshot(hass, entry)
    start = await hass.config_entries.options.async_init(entry.entry_id)
    kinds = await _go(hass, start, "connection_add_cloud")
    assert kinds["step_id"] == "connection_add_cloud_kind"
    assert kinds["menu_options"] == ["open_web_api_intro", BACK]
    intro = await _go(hass, kinds, "open_web_api_intro")
    key = await _go(hass, intro, "open_web_api_key")
    added = await _send(hass, key, {"api_key": DEFAULT_KEY, "key_validity": "90"})
    assert added["step_id"] == "open_web_api_added"
    assert added["menu_options"] == [
        "open_web_api_add_switch",
        "open_web_api_add_only",
        "open_web_api_intro",
    ]
    assert added["description_placeholders"] == {"systems": "…0123"}
    flow = _flow(hass, added)
    checked = flow._owa_check, flow._owa_key
    done = await _go(hass, added, "open_web_api_add_only")
    assert done.get("step_id") == "result_open_web_api_added", done
    after = _snapshot(hass, entry)
    (web,) = _ids(after, KIND)
    # RV-OA-UX2 KL-R2-1 (M-RV2-5): a second key access is refused by the
    # limit of the registry row (max_per_entry 1); nothing is stored.
    flow._owa_check, flow._owa_key = checked
    second = await flow.async_step_open_web_api_add_only()
    assert second.get("reason") == "cloud_already_connected", second
    assert _snapshot(hass, entry) == after
    assert after.bindings == before.bindings
    assert after.to_options()["connections"][web]["key_validity"] == "90"
    _run(hass, entry, phase=ConnectionPhase.IDLE)
    connection = after.connections[web]
    hass.config.language = "de"
    german = status.connection_label(hass, entry, web, connection, 2)
    assert (
        german == f"Cloud-Zugang · Open Web API (2): ruht {DASH} Schlüssel gespeichert"
    )
    hass.config.language = "en"
    english = status.connection_label(hass, entry, web, connection, 2)
    assert english == f"Cloud access · Open Web API (2): resting {DASH} key stored"


@pytest.mark.usefixtures("no_watch")
async def test_oa_ux2_s07_add_cloud_access_switches_the_system_at_once(
    hass, offered, wired
) -> None:
    """OA-UX2-S07 (B-037, FR-05): "Switch a system now" after the checked
    key leads to the confirmation of the cloud change of the one system and
    switches it to the new access."""
    entry = _entry(hass, "AL")
    start = await hass.config_entries.options.async_init(entry.entry_id)
    kinds = await _go(hass, start, "connection_add_cloud")
    key = await _go(
        hass, await _go(hass, kinds, "open_web_api_intro"), "open_web_api_key"
    )
    added = await _send(hass, key, {"api_key": DEFAULT_KEY, "key_validity": "365"})
    confirm = await _go(hass, added, "open_web_api_add_switch")
    assert confirm["step_id"] == "cloud_change_confirm", confirm.get("errors")
    assert confirm["description_placeholders"]["system"] == "…0123"
    done = await _go(hass, confirm, "cloud_change_switch")
    assert done["step_id"] == "result_cloud_changed"
    assert _adapters(_snapshot(hass, entry)) == ["k40_local", KIND]


async def test_oa_ux2_s08_manage_key_replaces_it_or_only_its_validity(
    hass, offered, wired
) -> None:
    """OA-UX2-S08 (KL-3: the way MANAGE_KEY; Plan 6.5): the menu of a key
    access has its ten entries; "Manage key" is a menu; the validity alone
    sets the expiry date; a new key is checked in the scope of the access
    and saved with the next key epoch."""
    sim = wired
    entry = _entry(hass, "OL")
    web = _ids(_snapshot(hass, entry), KIND)[0]
    menu = await _access(hass, entry, web)
    assert menu["menu_options"] == [
        item for item in KEY_ACCESS_MENU if item != "connection_forget"
    ]
    manage = await _go(hass, menu, "open_web_api_key_manage")
    assert manage["menu_options"] == [
        "open_web_api_key",
        "open_web_api_key_validity",
        "open_web_api_key_steps",
        BACK,
    ]
    validity = await _go(hass, manage, "open_web_api_key_validity")
    saved = await _send(hass, validity, {"key_validity": "90"})
    assert saved["step_id"] == "result_key_validity_saved"
    settings = _snapshot(hass, entry).to_options()["connections"][web]
    assert settings["key_validity"] == "90"
    # RV-OA-UX2 W-1: counted from the day the key was made (the stored expiry
    # 2027-03-24 minus the assumed 90 days), not from today.
    assert settings["key_expiry"] == "2027-03-24"
    menu = await _send(hass, saved, {})
    assert menu["step_id"] == "connection"
    epoch = _snapshot(hass, entry).connections[web].to_data()["auth_epoch"]
    sim.set_key(NEW_KEY, "valid")
    manage = await _go(hass, menu, "open_web_api_key_manage")
    key = await _go(hass, manage, "open_web_api_key")
    replaced = await _send(hass, key, {"api_key": NEW_KEY, "key_validity": "365"})
    assert replaced["step_id"] == "result_key_replaced", replaced.get("errors")
    # OA-UX3 (B-030): the result also links the portal to revoke the old key.
    assert replaced["description_placeholders"] == {
        "count": "0",
        "keys_url": KEYS_URL,
    }
    stored = _snapshot(hass, entry).connections[web].to_data()
    assert stored["credentials"] == {"api_key": NEW_KEY}
    assert stored["auth_epoch"] == epoch + 1
    assert NEW_KEY not in _shown(replaced)
    # A deselected system brings "Forget" (P50): the ten entries of Plan 6.5.
    options = deepcopy(dict(entry.options))
    (binding,) = [
        k for k, b in _snapshot(hass, entry).bindings.items() if b.connection_id == web
    ]
    options["bindings"][binding]["enabled"] = False
    hass.config_entries.async_update_entry(entry, options=options)
    assert (await _access(hass, entry, web))["menu_options"] == KEY_ACCESS_MENU


async def test_oa_ux2_s09_search_gateways_adds_systems_and_keeps_the_spacing(
    hass, offered, wired
) -> None:
    """OA-UX2-S09 (Plan 6.5 "Search gateways"): one list of the key; a new
    gateway joins as a system of the access; a second search at once is
    held without a request."""
    sim = wired
    sim.add_gateway(default_gateway(OTHER_GATEWAY))
    entry = _entry(hass, "OL")
    web = _ids(_snapshot(hass, entry), KIND)[0]
    menu = await _access(hass, entry, web)
    found = await _go(hass, menu, "connection_discover")
    assert found["step_id"] == "open_web_api_rescan"
    assert _choices(found, CONF_GATEWAY_IDS) == [OTHER_GATEWAY]
    added = await _send(hass, found, {CONF_GATEWAY_IDS: [OTHER_GATEWAY]})
    assert added.get("step_id") == "result_open_web_api_rescan_added", added
    assert added["description_placeholders"] == {"count": "1"}
    after = _snapshot(hass, entry)
    assert len(after.targets) == 2
    assert {
        binding.to_data()["locator"]["value"]
        for binding in after.bindings.values()
        if binding.connection_id == web
    } == {GATEWAY, OTHER_GATEWAY}
    menu = await _send(hass, added, {})
    lists = len(sim.journal)
    held = await _go(hass, menu, "connection_discover")
    assert held.get("step_id") == "result_open_web_api_rescan_held", held
    assert len(sim.journal) == lists


async def test_oa_ux2_s10_test_connection_of_a_key_access(hass, offered, wired) -> None:
    """OA-UX2-S10 (FR-41, Plan 6.5): "Test connection" of a key access sends
    only GET /gateways in the scope of the access and names the outcome
    (EN and DE pages); at once again it is held without a request; a
    confirmed refusal of the key needs no request."""
    sim = wired
    entry = _entry(hass, "OL")
    web = _ids(_snapshot(hass, entry), KIND)[0]
    _run(hass, entry)
    code, values = await status.test_connection(hass, entry, web)
    assert code == "ok_open_web_api" and values["count"] == "1"
    assert [entry.path for entry in sim.journal] == ["/gateways"]
    again = await status.test_connection(hass, entry, web)
    assert again[0] in ("paused_open", "paused")
    assert len(sim.journal) == 1
    _run(hass, entry, phase=ConnectionPhase.AUTH_REQUIRED)
    assert await status.test_connection(hass, entry, web) == ("auth_open_web_api", {})
    assert len(sim.journal) == 1
    for language in ("en", "de"):
        steps = _texts(language)["options"]["step"]
        for page in ("ok_open_web_api", "auth_open_web_api", "budget_low"):
            assert steps[f"connection_test_{page}"]["description"], (language, page)
        assert "{count}" in steps["connection_test_ok_open_web_api"]["description"]


# ------------------------------------------- the connections dialog
async def test_oa_ux2_s11_the_dialog_names_the_mode_and_sends_nothing(
    hass, offered, requests
) -> None:
    """OA-UX2-S11 (OA-UX-21, FR-39, AK-62): with a choice of clouds the
    status of each access names the mode of its systems; opening the list,
    the access menus and "Manage key" sends 0 requests."""
    entry = _entry(hass, "OL")
    snapshot = _snapshot(hass, entry)
    web, local = _ids(snapshot, KIND)[0], _ids(snapshot, "k40_local")[0]
    _run(hass, entry)
    line = "Operating mode: …0123: Open Web API and local."
    menu = await _access(hass, entry, web)
    assert line in menu["description_placeholders"]["status"]
    manage = await _go(hass, menu, "open_web_api_key_manage")
    assert manage["step_id"] == "open_web_api_key_manage"
    assert line in status.connection_description(hass, entry, local)
    lan = await _access(hass, entry, local)
    assert line in lan["description_placeholders"]["status"]
    hass.config.language = "de"
    german = status.connection_description(hass, entry, web)
    assert "Betriebsart: …0123: Open Web API und lokal." in german
    assert requests == []


async def test_oa_ux2_s12_the_systems_page_names_systems_of_another_cloud(
    hass, monkeypatch, requests
) -> None:
    """OA-UX2-S12 (OA-UX-12, FR-56, NFR-BE-02): the systems page of a cloud
    access names the systems another kind of cloud serves in a notes
    section with their mode and the way to the cloud change (the same
    form, saved as before); dark without a choice of clouds."""
    entry = _mixed(hass)
    snapshot = _snapshot(hass, entry)
    app, web = _ids(snapshot, APP)[0], _ids(snapshot, KIND)[0]
    open_web_api_row(monkeypatch, offered=False)
    dark = await _go(hass, await _access(hass, entry, app), "connection_targets")
    assert dark["step_id"] == "connection_targets"
    _offer(monkeypatch)
    page = await _go(hass, await _access(hass, entry, app), "connection_targets")
    assert page["step_id"] == "connection_targets_mixed"
    assert page["description_placeholders"] == {"notes": "- …0202: Open Web API"}
    other = await _go(hass, await _access(hass, entry, web), "connection_targets")
    assert other["description_placeholders"] == {
        "notes": "- …0123: app account and local"
    }
    (own,) = [k for k, b in snapshot.bindings.items() if b.connection_id == app]
    saved = await _send(hass, page, {"targets": [own]})
    assert saved["type"] is not FlowResultType.ABORT, saved.get("reason")
    for language in ("en", "de"):
        step = _texts(language)["options"]["step"]["connection_targets_mixed"]
        assert step["description"].endswith("{notes}")
    assert requests == []


def _budget_driver(level: str) -> SimpleNamespace:
    budget = SimpleNamespace(
        unknown=False,
        available=50,
        quota=1000,
        book={"own": 100.0},
        level=level,
        foreign=0.0,
    )
    gate = SimpleNamespace(view=lambda gateway: budget, paused_until=lambda scope: None)
    return SimpleNamespace(gate=gate)


async def test_oa_ux2_s19_the_status_line_names_a_critical_start_and_other_use(
    hass, offered, requests
) -> None:
    """OA-UX2-S19 (OA-P-19, AENDERUNGEN 0e no. 1): the status of a running
    key access is not "starting"; it names the free daily requests, the
    reason of a start in critical and the use of other programs with the
    profile "cloud-friendly"; with that profile the hint is gone; the expiry
    of the key is written as the language writes dates (RV-OA-UX2 KL-3)."""
    entry = _entry(hass, "OL")
    web = _ids(_snapshot(hass, entry), KIND)[0]
    source = _coordinator(
        hass,
        Resource(
            "/heatSources/returnTemperature",
            value=30.0,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
        ),
    )
    _run(hass, entry, driver=_budget_driver("critical"), source=source)
    shown = status.connection_description(hass, entry, web)
    english = status._TEXTS["en"]
    assert english["starting"] not in shown
    assert english["level_critical"].format(minutes=45) in shown
    assert english["foreign_use"].format(profile=english["cloud_friendly"]) in shown
    assert (
        english["requests_free"].format(gateway="…0123", available=50, quota=1000)
        in shown
    )
    # RV-OA-UX2 KL-3: the expiry as English (ISO) and German texts write it.
    assert english["key_valid_until"].format(date="2027-03-24") in shown
    hass.config.language = "de"
    german = status.connection_description(hass, entry, web)
    assert status._TEXTS["de"]["key_valid_until"].format(date="24.03.2027") in german
    hass.config.language = "en"
    options = deepcopy(dict(entry.options))
    options["connections"][web]["polling_profile"] = "cloud_friendly"
    hass.config_entries.async_update_entry(entry, options=options)
    _run(hass, entry, driver=_budget_driver("low"), source=source)
    quiet = status.connection_description(hass, entry, web)
    assert english["foreign_use"].format(profile=english["cloud_friendly"]) not in quiet
    assert english["level_low"].format(minutes=45) in quiet
    assert requests == []


# ---------------------------------------- holidays and schedules (M-51)
class _Untouchable(BoschBuderusDataUpdateCoordinator):
    """A view of the Open Web API that notes every attribute read beyond its
    capabilities and fails that read with an assertion (RV-OA-UX2 W-4: a
    dialog must leave it out before it reads anything)."""

    def __getattribute__(self, name: str) -> Any:
        if name in ("view_capabilities", "touched") or name.startswith("__"):
            return object.__getattribute__(self, name)
        object.__getattribute__(self, "touched").append(name)
        raise AssertionError(f"a dialog read {name} of a view of the Open Web API")


async def test_oa_ux2_s13_holidays_and_schedules_leave_out_the_open_web_api(
    hass,
) -> None:
    """OA-UX2-S13 (OA-UX-16, M-51, FR-20, FR-43): the dialogs of holidays and
    schedules take only the views whose cloud account carries the function
    (never the Open Web API), in both kinds of runtime; the holiday and the
    schedule dialogs of a system on the Open Web API offer nothing and read
    nothing of its view (RV-OA-UX2 W-4, by assertion); an entry whose only
    cloud is the Open Web API keeps the reason needs_cloud_account."""
    app = object.__new__(BoschBuderusDataUpdateCoordinator)
    web = object.__new__(_Untouchable)
    object.__setattr__(web, "touched", [])
    object.__setattr__(
        web, "view_capabilities", open_web_api_view(frozenset(), frozenset())
    )
    sources = {"b-app": app, "b-web": web}
    owner = ManagedEntry.__new__(ManagedEntry)
    owner.connections = SimpleNamespace(
        snapshot=SimpleNamespace(bindings=sources), source_data=sources.get
    )
    legacy = object.__new__(BoschBuderusRuntimeData)
    object.__setattr__(legacy, "coordinators", (app, web))
    for runtime in (owner, legacy):
        entry = SimpleNamespace(runtime_data=runtime)
        assert pointt_coordinators(entry) == (app, web)
        assert pointt_coordinators(entry, HOLIDAYS) == (app,)
        assert pointt_coordinators(entry, SWITCH_PROGRAMS) == (app,)
    stored = _entry(hass, "OL")
    only_web = ManagedEntry.__new__(ManagedEntry)
    only_web.connections = SimpleNamespace(
        snapshot=SimpleNamespace(bindings={"b-web": web}),
        source_data={"b-web": web}.get,
        display_data=lambda key: None,
    )
    stored.runtime_data = only_web
    flow = config_flow.BoschBuderusOptionsFlow(stored)
    flow.hass = hass
    assert not flow._holiday_choices()
    assert flow._holiday_capacities() == {}
    assert flow._holiday_mode_choices() == {}
    assert flow._switch_program_choices() == {}
    assert flow._sp_mode_choices() == {}
    assert web.touched == []
    assert without_cloud_account(stored)
    assert without_cloud_account(_entry(hass, "O", {**_stored("O"), "entry_id": "o"}))
    assert not without_cloud_account(
        _entry(hass, "AL", {**_stored("AL"), "entry_id": "a"})
    )


# -------------------------------------------------- dummy_cloud (OA-RES)
@pytest.mark.usefixtures("no_watch")
async def test_oa_ux2_s14_a_test_only_cloud_runs_through_the_dialogs(
    hass, requests
) -> None:
    """OA-UX2-S14 (OA-UX-19, FR-51, AK-43): the test-only row dummy_cloud,
    offered with a menu and a sign-in step of its own (the provider stub),
    is a choice of the cloud change form, its sign-in step hands over the
    new access, the confirmation switches the system to it and the
    reauthentication of its access reaches its step; no code outside the
    registry row, the provider stub and the matrix names it."""
    entry = _entry(hass, "AL")
    target = _target(_snapshot(hass, entry))
    signed: list[str] = []

    async def sign_in(self: Any, user_input: dict[str, Any] | None = None) -> Any:
        signed.append("options")
        record = {
            "kind": DUMMY_CLOUD.kind,
            "auth_epoch": 0,
            "config_revision": 0,
            "credentials": dict(DUMMY_CLOUD.credentials),
        }
        settings = {"enabled": True, "polling_profile": "standard"}
        return await self.cloud_change_new_access(
            NewAccess("dummy", record, settings),
            CloudCheck(monotonic(), True, matrix.GATEWAY_K40, MODULES_UNKNOWN),
        )

    async def renew(self: Any, user_input: dict[str, Any] | None = None) -> Any:
        signed.append("reauth")
        return self.async_abort(reason="reauth_successful")

    with registered() as row:
        rows = dict(access_types.ACCESS_TYPES)
        rows[DUMMY_CLOUD.kind] = replace(
            row,
            offered=True,
            credential_step="dummy_sign_in",
            reauth_step="dummy_sign_in",
            ui=AccessKindUi(menu=("cloud_change",), label="cloud"),
        )
        frozen = MappingProxyType(rows)
        modes = MappingProxyType({**matrix.CLOUD_MODES, DUMMY_CLOUD.kind: "O"})
        with (
            patch.object(access_types, "ACCESS_TYPES", frozen),
            patch.object(access_behaviors, "ACCESS_TYPES", frozen),
            patch.object(matrix, "CLOUD_MODES", modes),
            patch.object(
                config_flow.BoschBuderusOptionsFlow,
                "async_step_dummy_sign_in",
                sign_in,
                create=True,
            ),
            patch.object(
                config_flow.BoschBuderusConfigFlow,
                "async_step_dummy_sign_in",
                renew,
                create=True,
            ),
        ):
            form = await _go(hass, await _connections(hass, entry), "cloud_change")
            assert _choices(form, "to_kind") == [APP, KIND, DUMMY_CLOUD.kind, "none"]
            confirm = await _send(
                hass, form, {"target": target, "to_kind": DUMMY_CLOUD.kind}
            )
            assert confirm["step_id"] == "cloud_change_confirm", confirm.get("errors")
            done = await _go(hass, confirm, "cloud_change_switch")
            assert done["step_id"] == "result_cloud_changed", done.get("errors")
            assert DUMMY_CLOUD.adapter in _adapters(_snapshot(hass, entry))
            reauth = await hass.config_entries.flow.async_init(
                DOMAIN,
                context={
                    "source": SOURCE_REAUTH,
                    "entry_id": entry.entry_id,
                    "connection_id": "dummy",
                },
                data=dict(entry.data),
            )
            assert reauth["reason"] == "reauth_successful"
    assert signed == ["options", "reauth"]
    assert requests == []


# ------------------------------------------------- write limit (OA-UX-09)
async def test_oa_ux2_s15_the_write_limit_names_the_local_time(hass) -> None:
    """OA-UX2-S15 (OA-UX-09, FR-24): the message of a write limit names the
    local time of the next change ("next change from HH:MM"), not UTC."""
    await hass.config.async_set_time_zone("Asia/Kathmandu")
    wall = dt_util.utcnow().timestamp() + 3600
    error = write_service._limited(wall)
    assert error.translation_key == "write_limited"
    local = datetime.fromtimestamp(wall, ZoneInfo("Asia/Kathmandu"))
    assert error.translation_placeholders["time"].endswith(local.strftime("%H:%M"))
    assert local.strftime("%H:%M") != datetime.fromtimestamp(wall, UTC).strftime(
        "%H:%M"
    )
    assert write_service._limited(None).translation_key == "write_limited_later"
    for language, words in (
        ("en", "next change from {time}"),
        ("de", "nächste Änderung ab {time}"),
    ):
        assert words in _texts(language)["exceptions"]["write_limited"]["message"]


# --------------------------------------------- the gate of new keys (W-4)
async def test_oa_ux2_s16_the_fourth_check_without_an_answer_is_held(
    hass, offered, wired, steady_clock
) -> None:
    """OA-UX2-S16 (RV-OA-UX1 W-4, OA-MOD4-S06, RV-OA-UX2 W-3): a check of a
    new key without an answer leaves no spacing behind, but only
    NO_ANSWER_LIMIT times in NO_ANSWER_WINDOW: the fourth check is held
    without a request. The count runs on the steady clock of the gate the
    harness replaces: past the spacing of the kept gate, still within the
    window, a check goes out and keeps the gate; past the window on that
    clock the next check without an answer leaves no spacing again."""
    sim = wired
    built = managed_open_web_api.RequestGate

    def on_steady_clock(*args: Any, **kwargs: Any) -> Any:
        return built(*args, **{**kwargs, "clock": steady_clock})

    with patch.object(managed_open_web_api, "RequestGate", on_steady_clock):
        sim.platform_status_next = [503] * 30
        for number in range(1, NO_ANSWER_LIMIT + 1):
            down = await check_key(hass, DEFAULT_KEY)
            assert down.error == entry_key.CANNOT_CONNECT
            assert (NEW_KEY_GATE in hass.data) is (number == NO_ANSWER_LIMIT)
        sent = len(sim.journal)
        fourth = await check_key(hass, DEFAULT_KEY)
        assert fourth.error == RATE_LIMITED
        assert len(sim.journal) == sent
        steady_clock.advance(PLATFORM_SPACING_SECONDS + 1)
        kept = await check_key(hass, DEFAULT_KEY)
        assert kept.error == entry_key.CANNOT_CONNECT
        assert len(sim.journal) > sent
        assert NEW_KEY_GATE in hass.data
        sent = len(sim.journal)
        steady_clock.advance(NO_ANSWER_WINDOW + 1)
        again = await check_key(hass, DEFAULT_KEY)
        assert again.error == entry_key.CANNOT_CONNECT
        assert len(sim.journal) > sent
        assert NEW_KEY_GATE not in hass.data
        sim.platform_status_next = []


async def test_oa_ux2_s17_the_module_check_shares_the_gate_of_new_keys(
    hass, offered, wired
) -> None:
    """OA-UX2-S17 (AENDERUNGEN 0f no. 17, K7-K11): the module check of a new
    key reads on the one gate of new keys; another system is NO_MATCH; an
    answer without a usable module although a fingerprint is stored joins
    as UNKNOWN and is noted for the diagnostics, a later check clears it."""
    found = await check_plant(hass, DEFAULT_KEY, GATEWAY, frozenset({"another system"}))
    assert found == MODULES_NO_MATCH
    gate = hass.data.get(NEW_KEY_GATE)
    assert gate is not None
    with patch.object(entry_key, "module_fingerprint", return_value=frozenset()):
        empty = await check_plant(hass, DEFAULT_KEY, GATEWAY, frozenset({"stored"}))
    assert empty == MODULES_UNKNOWN
    assert hass.data[NEW_KEY_GATE] is gate
    assert hass.data[MODULE_NOTES] == {GATEWAY: NO_USABLE_MODULES}
    assert await check_plant(hass, DEFAULT_KEY, GATEWAY, None) == MODULES_UNKNOWN
    assert hass.data[MODULE_NOTES] == {}


# ---------------------------------------------------------------- texts
async def test_oa_ux2_s18_texts_name_the_menu_and_reconfigure_the_access_menu(
    hass, offered
) -> None:
    """OA-UX2-S18 (K-7, Plan 6.5 Prio 2): the text on two cloud accesses names
    the menu entry "Change the cloud access of a system" as the list shows
    it (EN and DE); with a choice of clouds the reconfiguration names the
    access menu."""
    for language in ("en", "de"):
        options = _texts(language)["options"]
        entry_label = options["step"]["connections"]["menu_options"]["cloud_change"]
        assert entry_label in options["abort"]["two_cloud_accesses"], language
        assert _texts(language)["config"]["abort"]["reconfigure_access_menu"]
    assert (
        _texts("strings")["options"]["step"]["connections"]["menu_options"]
        == _texts("en")["options"]["step"]["connections"]["menu_options"]
    )
    entry = _entry(hass, "AL")
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_RECONFIGURE, "entry_id": entry.entry_id}
    )
    assert result["reason"] == "reconfigure_access_menu"


# ------------------------------------------------- Nachrunde 1 (RV-OA-UX2)
async def test_oa_ux2_s20_only_the_validity_counts_from_the_day_the_key_was_made(
    hass, offered, wired
) -> None:
    """OA-UX2-S20 (RV-OA-UX2 W-1, Plan 6.5, F-33): "Only change the validity"
    of a key made 340 days ago, stored with 90 days and in truth valid for
    365, sets the expiry to the day it was made plus 365 days, so the
    reminder is due now; a stored "don't know" counts from the entry
    (RV-OA-UX2 KL-R2-1); a key stored without expiry needs the date of the
    portal's "Expires" (field error, nothing saved) and then takes it."""
    today = dt_util.now().date()
    made = today - timedelta(days=340)
    stored = _stored("OL")
    (web,) = [k for k, c in stored["data"]["connections"].items() if c["kind"] == KIND]
    stored["options"]["connections"][web].update(
        key_validity="90", key_expiry=(made + timedelta(days=90)).isoformat()
    )
    entry = _entry(hass, stored=stored)

    async def validity_form() -> Any:
        menu = await _access(hass, entry, web)
        manage = await _go(hass, menu, "open_web_api_key_manage")
        return await _go(hass, manage, "open_web_api_key_validity")

    saved = await _send(hass, await validity_form(), {"key_validity": "365"})
    assert saved["step_id"] == "result_key_validity_saved", saved.get("errors")
    settings = _snapshot(hass, entry).to_options()["connections"][web]
    assert settings["key_expiry"] == (made + timedelta(days=365)).isoformat()
    assert entry_key.reminder_due(settings, today)
    # RV-OA-UX2 KL-R2-1 (M-RV2-2): a stored "don't know" was counted from the
    # entry with 90 days: the new validity counts from that day, no date asked.
    options = deepcopy(dict(entry.options))
    options["connections"][web].update(
        key_validity="unknown", key_expiry=(made + timedelta(days=90)).isoformat()
    )
    hass.config_entries.async_update_entry(entry, options=options)
    counted = await _send(hass, await validity_form(), {"key_validity": "180"})
    assert counted["step_id"] == "result_key_validity_saved", counted.get("errors")
    settings = _snapshot(hass, entry).to_options()["connections"][web]
    assert settings["key_expiry"] == (made + timedelta(days=180)).isoformat()
    options = deepcopy(dict(entry.options))
    options["connections"][web]["key_validity"] = "never"
    options["connections"][web].pop("key_expiry")
    hass.config_entries.async_update_entry(entry, options=options)
    held = await _send(hass, await validity_form(), {"key_validity": "180"})
    assert held["errors"] == {"key_expires": "open_web_api_expires_required"}
    assert "key_expiry" not in _snapshot(hass, entry).to_options()["connections"][web]
    portal = (today + timedelta(days=20)).isoformat()
    taken = await _send(hass, held, {"key_validity": "180", "key_expires": portal})
    assert taken["step_id"] == "result_key_validity_saved", taken.get("errors")
    settings = _snapshot(hass, entry).to_options()["connections"][web]
    assert (settings["key_validity"], settings["key_expiry"]) == ("180", portal)
    for language in ("en", "de"):
        texts = _texts(language)["options"]
        step = texts["step"]["open_web_api_key_validity"]
        assert step["data"]["key_expires"] and "Expires" in step["description"]
        assert texts["error"]["open_web_api_expires_required"]


@pytest.mark.usefixtures("no_watch")
async def test_oa_ux2_s21_away_from_the_open_web_api_the_key_is_removed(
    hass, offered, requests
) -> None:
    """OA-UX2-S21 (RV-OA-UX2 W-2, Plan 6.4, B-038): away from the Open Web
    API the confirmation offers "Switch now and remove the key" with the
    hint to revoke it in the portal; it switches, removes the access with
    the key from Home Assistant and its page links the list of keys (EN and
    DE); nothing is sent."""
    entry = _entry(hass, "OL")
    target = _target(_snapshot(hass, entry))
    form = await _go(hass, await _connections(hass, entry), "cloud_change")
    confirm = await _send(hass, form, {"target": target, "to_kind": "none"})
    assert confirm["menu_options"] == [
        "cloud_change_switch",
        "cloud_change_switch_remove_key",
        BACK,
    ]
    done = await _go(hass, confirm, "cloud_change_switch_remove_key")
    assert done["step_id"] == "result_cloud_changed_key_removed"
    assert done["description_placeholders"] == {
        "keys_url": "https://developer.bosch-homecomfortgroup.com/console/api-keys/"
    }
    after = _snapshot(hass, entry)
    assert _ids(after, KIND) == []
    assert _adapters(after) == ["k40_local"]
    for language, words in (("en", "revoke it"), ("de", "widerrufe")):
        steps = _texts(language)["options"]["step"]
        assert steps["cloud_change_confirm"]["menu_options"][
            "cloud_change_switch_remove_key"
        ]
        page = steps["result_cloud_changed_key_removed"]["description"]
        assert words in page and "{keys_url}" in page
    assert requests == []


async def test_oa_ux2_s22_sustained_use_of_other_programs_names_the_profile(
    hass, offered, steady_clock
) -> None:
    """OA-UX2-S22 (RV-OA-UX2 W-6, Plan 3.7, OA-P-19): other programs take 25
    requests every hour (0.6 q a day) while the bucket of the server stays
    nearly full; the gate books the falls of a beyond its own requests over
    24 h and the status line names the profile "cloud-friendly", although
    the instant reading (q - a - own) shows nothing; without other programs
    the hint stays away."""
    busy = RequestGate(POLICY, clock=steady_clock)
    calm = RequestGate(POLICY, clock=steady_clock)
    shared, alone = Server(steady_clock), Server(steady_clock)
    for quarter in range(26 * 4):
        if quarter % 4 == 0:
            shared.bucket.consume_foreign(steady_clock.monotonic(), 25)
        for gate, server in ((busy, shared), (calm, alone)):
            outcome = await exchange(gate, scope=GATEWAY, headers=server.answer)
            assert outcome == "admitted", (quarter, outcome)
        steady_clock.advance(900)
    seen, quiet = busy.view(GATEWAY), calm.view(GATEWAY)
    assert seen is not None and quiet is not None
    assert seen.foreign >= status.FOREIGN_SHARE * seen.quota, seen
    instant = seen.quota - seen.available - sum(seen.book.values())
    assert instant < status.FOREIGN_SHARE * seen.quota, seen
    assert quiet.foreign == 0, quiet
    entry = _entry(hass, "OL")
    web = _ids(_snapshot(hass, entry), KIND)[0]
    english = status._TEXTS["en"]
    hint = english["foreign_use"].format(profile=english["cloud_friendly"])
    _run(hass, entry, driver=SimpleNamespace(gate=busy))
    assert hint in status.connection_description(hass, entry, web)
    _run(hass, entry, driver=SimpleNamespace(gate=calm))
    assert hint not in status.connection_description(hass, entry, web)


async def test_oa_ux2_s23_the_hint_on_other_programs_outlasts_a_restart(
    hass, hass_storage, offered, steady_clock
) -> None:
    """OA-UX2-S23 (OA-UX2 Teil B, Plan 3.7, OA-P-19): the book of other
    programs is saved with the request gate: a restart within 24 h keeps the
    hint "cloud-friendly" once the first header aligned the gate (that
    header books nothing itself); after more than 24 h without a request
    the hint is gone."""
    clock = steady_clock
    store = await gate_restart(hass, clock)
    _, gate = gate_build(store, clock, gateways=(GATEWAY,))
    shared = Server(clock)
    for quarter in range(26 * 4):
        if quarter % 4 == 0:
            shared.bucket.consume_foreign(clock.monotonic(), 25)
        assert await exchange(gate, scope=GATEWAY, headers=shared.answer) == "admitted"
        clock.advance(900)
    seen = gate.view(GATEWAY)
    assert seen is not None and seen.foreign >= status.FOREIGN_SHARE * seen.quota
    await flush_store(store.store)
    entry = _entry(hass, "OL")
    web = _ids(_snapshot(hass, entry), KIND)[0]
    english = status._TEXTS["en"]
    hint = english["foreign_use"].format(profile=english["cloud_friendly"])

    async def restarted(pause: float) -> RequestGate:
        clock.advance(pause)
        store = await gate_restart(hass, clock)
        _, again = gate_build(store, clock, gateways=(GATEWAY,))
        first = await exchange(again, scope=GATEWAY, headers=shared.answer)
        assert first == "admitted"
        await flush_store(store.store)
        return again

    kept = await restarted(3600)
    view = kept.view(GATEWAY)
    assert view is not None and not view.unknown
    assert status.FOREIGN_SHARE * view.quota <= view.foreign <= seen.foreign
    _run(hass, entry, driver=SimpleNamespace(gate=kept))
    assert hint in status.connection_description(hass, entry, web)
    gone = await restarted(86400 + 900)
    assert gone.view(GATEWAY).foreign == 0
    _run(hass, entry, driver=SimpleNamespace(gate=gone))
    assert hint not in status.connection_description(hass, entry, web)
