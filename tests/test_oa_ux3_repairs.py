"""OA-UX3: the repairs, the diagnostics and the system health of the
accesses with a key (open_web_api_repairs.py, repairs.py, diagnostics.py,
system_health.py, connection_flow.py; Plan 6.6, 6.7).

The notes of an access with a key follow the stored date and what the
running access says; "Replace key" is a repair flow opened as Home
Assistant opens it (HTTP of the repairs component). The checks of a key
talk to the simulated Open Web API (tests/helpers/open_web_api_server.py,
synthetic values, real HTTP on 127.0.0.1); the diagnostics come from an
entry of the mode harness. Nothing reaches the Open Web API, the
manufacturer cloud or a heating, and no real key is used. The registry row
of the Open Web API offers it since OA-ON; the tests switch it on themselves.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Callable, Iterator
from copy import deepcopy
from dataclasses import replace
from datetime import date, timedelta
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from homeassistant.components.repairs import repairs_flow_manager
from homeassistant.config_entries import SOURCE_REAUTH
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.setup import async_setup_component

from custom_components.bosch_buderus_heating import (
    access_types,
    managed_open_web_api,
    open_web_api_repairs,
)
from custom_components.bosch_buderus_heating import open_web_api_key_entry as entry_key
from custom_components.bosch_buderus_heating.configuration_management import (
    ConfigurationManagement,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.diagnostics import (
    _automation_writes,
    async_get_config_entry_diagnostics,
)
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    PROVIDER_SNAPSHOT_VERSION,
    OpenWebApiConnection,
)
from custom_components.bosch_buderus_heating.open_web_api.provider import (
    OpenWebApiProvider,
)
from custom_components.bosch_buderus_heating.open_web_api_flow import (
    KEYS_URL,
    KeyEntryPoint,
)
from custom_components.bosch_buderus_heating.open_web_api_key_entry import (
    MODULE_NOTES,
)
from custom_components.bosch_buderus_heating.open_web_api_repairs import (
    ACCESS_ENDED_PREFIX,
    EXPIRES_SOON_PREFIX,
    NOT_SUPPORTED_PREFIX,
    READ_ONLY_PREFIX,
    TRANSLATION_KEYS,
    AccessFacts,
    Note,
    OpenWebApiNotes,
    raised_notes,
    sync_notes,
    wanted_notes,
)
from custom_components.bosch_buderus_heating.repair_scope import repair_data, repair_id
from custom_components.bosch_buderus_heating.repairs import (
    REAUTH_FIELD,
    InvalidRepairFlow,
    OpenWebApiKeyRepairFlow,
    ReauthRedirectFlow,
    RepairContext,
    async_create_fix_flow,
    reauth_redirect_flow,
)
from custom_components.bosch_buderus_heating.request_gate import RequestGate
from custom_components.bosch_buderus_heating.storage_compat import KNOWN_MAX_MINOR
from custom_components.bosch_buderus_heating.system_health import system_health_info
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.mode_harness import GATEWAY_ID, mode_harness
from tests.helpers.open_web_api_server import (
    GATEWAYS,
    SimulatedOpenWebApi,
    default_gateway,
)
from tests.models.configuration_model import KEY as MODEL_KEY
from tests.models.configuration_model import WEB, stored_entry
from tests.test_oa_ux2_flows import _access, _entry, _ids, _run, _send, _snapshot
from tests.test_open_web_api_writes import SETPOINT, Sleeps, access, change, service
from tests.test_request_gate import POLICY

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")

PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
KIND = "open_web_api"
SECOND = "100000202"
NEW_KEY = "owa-test-key-new-7d3a"
OTHER_KEY = "owa-test-key-other-5b81"
TODAY = date(2027, 3, 1)
# The gateway of another entry in the notes of the module check (W-1).
FOREIGN = "100000977"
FIX = "/api/repairs/issues/fix"


# ------------------------------------------------------------- fixtures
def _offer(monkeypatch: pytest.MonkeyPatch, offered: bool = True) -> None:
    rows = dict(access_types.ACCESS_TYPES)
    rows[KIND] = replace(rows[KIND], offered=offered)
    monkeypatch.setattr(access_types, "ACCESS_TYPES", MappingProxyType(rows))


@pytest.fixture
def offered(monkeypatch: pytest.MonkeyPatch) -> None:
    """The registry row of the Open Web API switched on (OA-ON)."""
    _offer(monkeypatch)


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


@pytest.fixture
def wired(
    open_web_api: SimulatedOpenWebApi, session: aiohttp.ClientSession
) -> Iterator[SimulatedOpenWebApi]:
    """The key checks talk to the simulator."""
    with (
        patch.object(entry_key, "OPEN_WEB_API_BASE_URL", open_web_api.base_url),
        patch.object(entry_key, "async_get_clientsession", lambda hass: session),
    ):
        yield open_web_api


# -------------------------------------------------------------- helpers
def _owa_entry(hass: HomeAssistant, **settings: Any) -> MockConfigEntry:
    """An entry with one access with a key and two systems (the second on
    gateway 100000202); the settings go into the stored options of the
    access."""
    data, options = stored_entry("O")
    plant = deepcopy(data["targets"][data["bindings"][WEB]["target_id"]])
    plant["identities"] = [
        {"namespace": "pointt_gateway", "value": SECOND, "evidence": "synthetic"}
    ]
    plant.pop("legacy_identity", None)
    data["targets"]["plant-two"] = plant
    data["bindings"]["web-two"] = {
        **deepcopy(data["bindings"][WEB]),
        "target_id": "plant-two",
        "locator": {"namespace": "pointt_gateway", "value": SECOND},
    }
    options["targets"]["plant-two"] = {"read_order": ["web-two"]}
    options["bindings"]["web-two"] = {"enabled": True}
    # The stored date of the model is left out: a test gives its own.
    options["connections"][WEB].pop("key_expiry", None)
    options["connections"][WEB]["key_validity"] = "never"
    options["connections"][WEB].update(settings)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Heating",
        version=4,
        minor_version=KNOWN_MAX_MINOR,
        data=data,
        options=options,
    )
    entry.add_to_hass(hass)
    return entry


def _gateway(entry: MockConfigEntry, binding: str = WEB) -> str:
    return str(entry.data["bindings"][binding]["locator"]["value"])


def _expiring(days: int, validity: str = "365") -> dict[str, Any]:
    return {
        "key_expiry": (TODAY + timedelta(days=days)).isoformat(),
        "key_validity": validity,
    }


def _wanted(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    facts: dict[str, AccessFacts | None] | None = None,
) -> dict[str, Note]:
    snapshot = ConfigurationManagement(hass, entry).current()
    return wanted_notes(entry, snapshot, facts or {}, TODAY)


def _raise(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    facts: dict[str, AccessFacts | None] | None = None,
) -> str:
    """Raise the notes of the entry; the ID of its only note."""
    wanted = _wanted(hass, entry, facts)
    sync_notes(hass, entry, wanted, {})
    (issue_id,) = wanted
    return issue_id


def _issue(hass: HomeAssistant, issue_id: str) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, issue_id)


def _texts(language: str) -> dict[str, Any]:
    name = "strings.json" if language == "strings" else f"translations/{language}.json"
    return json.loads((PACKAGE / name).read_text("utf-8"))


def _flat(value: Any, prefix: str = "") -> Iterator[tuple[str, Any]]:
    if isinstance(value, dict):
        for key, item in value.items():
            yield from _flat(item, f"{prefix}.{key}" if prefix else key)
    else:
        yield prefix, value


def _counted(described: str) -> int:
    """The number of accesses a line of system health counts."""
    if described == "none":
        return 0
    return sum(int(part.rpartition(": ")[2]) for part in described.split(", "))


def _remove_access(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    management = ConfigurationManagement(hass, entry)
    management.remove(management.edit(WEB))


class _Runtime:
    """The runtime of an entry as the notes read it: a snapshot, the
    listeners and no running access."""

    def __init__(self, hass: HomeAssistant, entry: MockConfigEntry) -> None:
        self.hass, self.entry = hass, entry
        self.listeners: list[Callable[[], None]] = []

    @property
    def snapshot(self) -> Any:
        return ConfigurationManagement(self.hass, self.entry).current()

    def subscribe(
        self, listener: Callable[[], None], *, local_values: bool = True
    ) -> Callable[[], None]:
        assert local_values is False
        self.listeners.append(listener)
        return lambda: self.listeners.remove(listener)

    def connection_driver(self, key: str) -> None:
        return None

    def notify(self) -> None:
        for listener in tuple(self.listeners):
            listener()


class _Repairs:
    """The repair dialog of Home Assistant over HTTP; every answer is kept."""

    def __init__(self, client: Any) -> None:
        self.client = client
        self.answers: list[dict[str, Any]] = []

    async def _post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        response = await self.client.post(path, json=body)
        assert response.status == 200, await response.text()
        answer: dict[str, Any] = await response.json()
        self.answers.append(answer)
        return answer

    async def open(self, issue_id: str) -> dict[str, Any]:
        return await self._post(FIX, {"handler": DOMAIN, "issue_id": issue_id})

    async def send(self, shown: dict[str, Any], body: dict[str, Any]) -> dict[str, Any]:
        return await self._post(f"{FIX}/{shown['flow_id']}", body)

    async def choose(self, shown: dict[str, Any], step: str) -> dict[str, Any]:
        assert shown["type"] == "menu" and step in shown["menu_options"], shown
        return await self.send(shown, {"next_step_id": step})

    def shown(self) -> str:
        return json.dumps(self.answers, default=str)


async def _repairs(hass: HomeAssistant, hass_client: Any) -> _Repairs:
    # Without a setup, mark the integration loaded so its repairs are found.
    hass.config.components.add(DOMAIN)
    assert await async_setup_component(hass, "repairs", {})
    return _Repairs(await hass_client())


# ------------------------------------------------------------- the notes
@pytest.mark.parametrize(
    ("validity", "days", "due"),
    [
        ("365", 30, True),
        ("365", 31, False),
        ("180", 30, True),
        ("90", 14, True),
        ("90", 15, False),
        ("30", 14, True),
        ("7", 3, True),
        ("7", 4, False),
        ("unknown", 14, True),
        ("unknown", 15, False),
        ("365", -2, True),
    ],
)
async def test_oa_ux3_s01_the_reminder_follows_the_stored_date(
    hass: HomeAssistant, validity: str, days: int, due: bool
) -> None:
    """OA-UX3-S01 (Plan 6.6): "Key expires soon" comes 30 days before the
    stored expiry, 14 for a validity of at most 90 days ("don't know" counts
    as 90 days), 3 for 7 days, and stays once the date passed (0 days); it
    names the title of the entry and the days, never the key or a gateway,
    and belongs to the access."""
    entry = _owa_entry(hass, **_expiring(days, validity))
    wanted = _wanted(hass, entry)
    if not due:
        assert wanted == {}
        return
    assert len(wanted) == 1, wanted
    ((issue_id, note),) = wanted.items()
    assert issue_id == repair_id(EXPIRES_SOON_PREFIX, entry, WEB)
    assert (note.prefix, note.connection_id, note.binding_id) == (
        EXPIRES_SOON_PREFIX,
        WEB,
        None,
    )
    assert dict(note.placeholders) == {"title": "Heating", "days": str(max(days, 0))}


@pytest.mark.parametrize(
    "settings",
    [
        {"key_expiry": None, "key_validity": "never"},
        {"key_expiry": "2027-03-02", "key_validity": "never"},
        {"key_expiry": "not-a-date", "key_validity": "365"},
        {"key_validity": "365"},
        {**_expiring(1), "enabled": False},
    ],
    ids=["never", "never-with-date", "unreadable", "no-date", "switched-off"],
)
async def test_oa_ux3_s02_no_reminder_without_a_readable_date(
    hass: HomeAssistant, settings: dict[str, Any]
) -> None:
    """OA-UX3-S02 (Plan 6.6): a key that never expires, a date that cannot
    be read and no date need no reminder; a switched-off access needs no
    note at all."""
    entry = _owa_entry(hass, **settings)
    facts: dict[str, AccessFacts | None] = {
        WEB: AccessFacts(permission="read_only", ended=True)
    }
    wanted = _wanted(hass, entry, facts)
    assert EXPIRES_SOON_PREFIX not in {note.prefix for note in wanted.values()}
    if settings.get("enabled") is False:
        assert wanted == {}
    else:
        assert {note.prefix for note in wanted.values()} == {
            READ_ONLY_PREFIX,
            ACCESS_ENDED_PREFIX,
        }


async def test_oa_ux3_s03_the_running_access_raises_its_notes(
    hass: HomeAssistant,
) -> None:
    """OA-UX3-S03 (Plan 6.6): a key that may only read, an Open Web API
    that ended for the key and a gateway it does not serve each raise their
    note: the first two per access, the third per switched-on system with
    the last four characters of its gateway; a deselected system has none;
    a permission to write or an unknown one needs no note."""
    entry = _owa_entry(hass)
    first, second = _gateway(entry), _gateway(entry, "web-two")
    facts: dict[str, AccessFacts | None] = {
        WEB: AccessFacts(
            permission="read_only",
            ended=True,
            unsupported=frozenset({first, second}),
        )
    }
    wanted = _wanted(hass, entry, facts)
    assert {(note.prefix, note.binding_id) for note in wanted.values()} == {
        (READ_ONLY_PREFIX, None),
        (ACCESS_ENDED_PREFIX, None),
        (NOT_SUPPORTED_PREFIX, WEB),
        (NOT_SUPPORTED_PREFIX, "web-two"),
    }
    gateway = wanted[repair_id(NOT_SUPPORTED_PREFIX, entry, WEB, WEB)]
    assert dict(gateway.placeholders) == {
        "title": "Heating",
        "gateway": f"…{first[-4:]}",
    }
    text = json.dumps([dict(note.placeholders) for note in wanted.values()])
    assert first not in text and second not in text and MODEL_KEY not in text
    options = deepcopy(dict(entry.options))
    options["bindings"]["web-two"]["enabled"] = False
    hass.config_entries.async_update_entry(entry, options=options)
    wanted = _wanted(hass, entry, facts)
    assert repair_id(NOT_SUPPORTED_PREFIX, entry, WEB, "web-two") not in wanted
    assert repair_id(NOT_SUPPORTED_PREFIX, entry, WEB, WEB) in wanted
    for permission in ("read_write", "unknown", None):
        found = _wanted(hass, entry, {WEB: AccessFacts(permission=permission)})
        assert found == {}, permission


async def test_oa_ux3_s04_the_notes_are_raised_changed_and_removed(
    hass: HomeAssistant,
) -> None:
    """OA-UX3-S04 (Plan 6.6): the notes go into the issue registry with
    their translation key, severity and the data of the repair (the ended
    access is an error, the others warnings; only the notes of the key open
    a flow); a changed count of days raises the note again; a note no
    longer needed goes; the notes of another entry stay."""
    entry = _owa_entry(hass, **_expiring(20))
    other = _owa_entry(hass, **_expiring(5))
    facts: dict[str, AccessFacts | None] = {
        WEB: AccessFacts(
            permission="read_only",
            ended=True,
            unsupported=frozenset({_gateway(entry)}),
        )
    }
    wanted = _wanted(hass, entry, facts)
    assert len(wanted) == 4
    raised = sync_notes(hass, entry, wanted, raised_notes(hass, entry.entry_id))
    sync_notes(hass, other, _wanted(hass, other), {})
    assert raised_notes(hass, entry.entry_id) == raised
    for issue_id, note in wanted.items():
        issue = _issue(hass, issue_id)
        assert issue is not None
        assert issue.translation_key == TRANSLATION_KEYS[note.prefix]
        assert issue.translation_placeholders == dict(note.placeholders)
        assert issue.data == repair_data(entry, WEB, note.binding_id)
        assert issue.is_fixable is (
            note.prefix in (EXPIRES_SOON_PREFIX, READ_ONLY_PREFIX)
        )
        assert issue.severity is (
            ir.IssueSeverity.ERROR
            if note.prefix == ACCESS_ENDED_PREFIX
            else ir.IssueSeverity.WARNING
        )
    expires = repair_id(EXPIRES_SOON_PREFIX, entry, WEB)
    found = _issue(hass, expires)
    assert found is not None and found.translation_placeholders == {
        "title": "Heating",
        "days": "20",
    }
    options = deepcopy(dict(entry.options))
    options["connections"][WEB].update(_expiring(19))
    hass.config_entries.async_update_entry(entry, options=options)
    raised = sync_notes(hass, entry, _wanted(hass, entry, facts), raised)
    found = _issue(hass, expires)
    assert found is not None and found.translation_placeholders["days"] == "19"
    sync_notes(hass, entry, {}, raised)
    assert raised_notes(hass, entry.entry_id) == {}
    assert len(raised_notes(hass, other.entry_id)) == 1


async def test_oa_ux3_s05_the_notes_follow_the_runtime_and_the_clock(
    hass: HomeAssistant,
) -> None:
    """OA-UX3-S05 (Plan 6.6): the notes of an entry are worked out at the
    start and with every notification of its runtime; the hourly check of
    the date runs only while the entry has an access with a key; when the
    access is removed its notes and the check go; a stop leaves the notes
    (they are worked out again with the next start)."""
    plain = _entry(hass, "AL")
    runtime = _Runtime(hass, plain)
    watcher = OpenWebApiNotes(hass, plain, runtime, today=lambda: TODAY)  # type: ignore[arg-type]
    stop = watcher.start()
    assert watcher._timer is None and runtime.listeners
    assert raised_notes(hass, plain.entry_id) == {}
    stop()
    assert runtime.listeners == []
    entry = _owa_entry(hass, **_expiring(10))
    runtime = _Runtime(hass, entry)
    watcher = OpenWebApiNotes(hass, entry, runtime, today=lambda: TODAY)  # type: ignore[arg-type]
    stop = watcher.start()
    expires = repair_id(EXPIRES_SOON_PREFIX, entry, WEB)
    assert _issue(hass, expires) is not None
    assert watcher._timer is not None
    options = deepcopy(dict(entry.options))
    options["connections"][WEB].update(_expiring(200))
    hass.config_entries.async_update_entry(entry, options=options)
    runtime.notify()
    assert _issue(hass, expires) is None
    options["connections"][WEB].update(_expiring(10))
    hass.config_entries.async_update_entry(entry, options=options)
    runtime.notify()
    assert _issue(hass, expires) is not None
    stop()
    assert runtime.listeners == [] and watcher._timer is None
    assert _issue(hass, expires) is not None
    # The next start: the access is removed, its note and the check go.
    _remove_access(hass, entry)
    watcher = OpenWebApiNotes(hass, entry, runtime, today=lambda: TODAY)  # type: ignore[arg-type]
    stop = watcher.start()
    assert _issue(hass, expires) is None and watcher._timer is None
    stop()


# -------------------------------------------------- the flow "Replace key"
@pytest.mark.parametrize(
    ("facts", "settings"),
    [
        ({}, _expiring(10)),
        ({WEB: AccessFacts(permission="read_only")}, {}),
    ],
    ids=["expires_soon", "read_only"],
)
async def test_oa_ux3_s06_replace_key_names_the_missing_and_saves_once(
    hass: HomeAssistant,
    offered: None,
    wired: SimulatedOpenWebApi,
    hass_client: Any,
    facts: dict[str, AccessFacts | None],
    settings: dict[str, Any],
) -> None:
    """OA-UX3-S06 (OA-UX-07, OA-UX-13, B-030): the note opens "Replace key"
    as Home Assistant opens it: a menu with the key form and the steps that
    get a key (the steps page leads back to it); the new key is checked in
    the scope of the access with one GET /gateways; a switched-on system it
    does not reach is named and confirmed first ("Back" leads to the key
    form); then it is saved once with the next key epoch and the system
    rests (not_listed). The end page names the systems not found and
    reminds to revoke the old key in the portal; the note is gone; the key
    never shows."""
    sim = wired
    entry = _owa_entry(hass, **settings)
    sim.gateways.clear()
    sim.add_gateway(default_gateway(_gateway(entry), gateway_type="k40"))
    sim.set_key(NEW_KEY, "valid")
    epoch = entry.data["connections"][WEB]["auth_epoch"]
    issue_id = _raise(hass, entry, facts)
    dialog = await _repairs(hass, hass_client)
    menu = await dialog.open(issue_id)
    assert menu["type"] == "menu" and menu["step_id"] == "init", menu
    assert menu["menu_options"] == ["open_web_api_key", "open_web_api_key_steps"]
    assert menu["description_placeholders"]["title"] == "Heating"
    # RV-OA-UX3 round 3: the reason of the note stands on this page.
    assert menu["description_placeholders"]["days"] == ("10" if settings else "0")
    steps = await dialog.choose(menu, "open_web_api_key_steps")
    assert steps["step_id"] == "open_web_api_key_steps"
    menu = await dialog.send(steps, {})
    assert menu["step_id"] == "init"
    form = await dialog.choose(menu, "open_web_api_key")
    assert form["type"] == "form" and form["step_id"] == "open_web_api_key"
    missing = await dialog.send(form, {"api_key": NEW_KEY, "key_validity": "365"})
    assert missing.get("step_id") == "open_web_api_key_missing", missing
    assert missing["menu_options"] == ["open_web_api_key_save", "open_web_api_key"]
    assert missing["description_placeholders"] == {"missing": f"…{SECOND[-4:]}"}
    again = await dialog.choose(missing, "open_web_api_key")
    assert again["step_id"] == "open_web_api_key"
    assert entry.data["connections"][WEB]["auth_epoch"] == epoch
    assert _issue(hass, issue_id) is not None
    # The access scope keeps its spacing: the same answer once more.
    manager = repairs_flow_manager(hass)
    assert manager is not None
    flow = manager._progress[again["flow_id"]]
    checked = AsyncMock(return_value=flow._owa_check)
    with patch.object(OpenWebApiKeyRepairFlow, "_owa_check_key", checked):
        missing = await dialog.send(again, {"api_key": NEW_KEY, "key_validity": "365"})
    done = await dialog.choose(missing, "open_web_api_key_save")
    assert done["type"] == "abort" and done["reason"] == "open_web_api_key_replaced"
    assert done["description_placeholders"] == {"count": "1", "keys_url": KEYS_URL}
    stored = entry.data["connections"][WEB]
    assert stored["auth_epoch"] == epoch + 1
    assert stored["credentials"]["api_key"] == NEW_KEY
    assert entry.options["connections"][WEB]["key_validity"] == "365"
    assert _issue(hass, issue_id) is None
    assert [item.path for item in sim.journal] == [GATEWAYS]
    assert NEW_KEY not in dialog.shown() and MODEL_KEY not in dialog.shown()
    # A key of a year: no reminder any more.
    snapshot = ConfigurationManagement(hass, entry).current()
    assert wanted_notes(entry, snapshot, {}, date.today()) == {}


async def test_oa_ux3_s07_a_key_of_another_account_is_refused(
    hass: HomeAssistant,
    offered: None,
    wired: SimulatedOpenWebApi,
    hass_client: Any,
) -> None:
    """OA-UX3-S07 (Plan 6.3, OA-UX-07): a key that reaches no system of
    the access is refused on the key form with the fixed error; nothing is
    stored, the note stays, the key never shows."""
    sim = wired
    entry = _owa_entry(hass, **_expiring(10))
    before = deepcopy(dict(entry.data))
    sim.set_key(OTHER_KEY, "other_account")
    issue_id = _raise(hass, entry)
    dialog = await _repairs(hass, hass_client)
    form = await dialog.choose(await dialog.open(issue_id), "open_web_api_key")
    refused = await dialog.send(form, {"api_key": OTHER_KEY, "key_validity": "90"})
    assert refused["type"] == "form" and refused["step_id"] == "open_web_api_key"
    assert refused["errors"] == {"base": "open_web_api_gateway_not_in_account"}
    assert dict(entry.data) == before
    assert _issue(hass, issue_id) is not None
    assert OTHER_KEY not in dialog.shown()


async def test_oa_ux3_s08_replace_key_ends_when_the_access_is_gone(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-UX3-S08 (Plan 6.6, OA-UX-18): with the Open Web API switched off
    or the access removed the flow of a note ends with "configuration
    changed", with the entry gone with "entry not found"; nothing is sent."""
    entry = _owa_entry(hass, **_expiring(10))
    issue_id = repair_id(EXPIRES_SOON_PREFIX, entry, WEB)

    async def opened() -> Any:
        flow = OpenWebApiKeyRepairFlow(
            entry.entry_id, issue_id, WEB, KeyEntryPoint.REPAIR_EXPIRES
        )
        flow.hass = hass
        return await flow.async_step_init({"issue_id": issue_id})

    def ended(result: Any, reason: str) -> None:
        assert result["type"] is FlowResultType.ABORT, result
        assert result["reason"] == reason, result

    flow = await async_create_fix_flow(hass, issue_id, repair_data(entry, WEB))
    assert isinstance(flow, OpenWebApiKeyRepairFlow)
    _offer(monkeypatch, offered=False)
    ended(await opened(), "configuration_changed")
    _offer(monkeypatch)
    assert (await opened())["type"] is FlowResultType.MENU
    _remove_access(hass, entry)
    ended(await opened(), "configuration_changed")
    await hass.config_entries.async_remove(entry.entry_id)
    ended(await opened(), "entry_not_found")


async def test_oa_ux3_s09_the_redirect_starts_the_sign_in_of_another_access(
    hass: HomeAssistant, offered: None
) -> None:
    """OA-UX3-S09 (hook OA-RES, RESERVE.md 13): a note whose data name an
    access to sign in opens a flow that asks first, then starts the same
    reauthentication of that access as the card of Home Assistant and ends
    with an abort, so the note stays (RV-OA-UX3 KL-3); while a sign-in of
    the entry is open it only says so and starts no second one, also when
    it opened in the meantime; an access that is gone ends with
    "configuration changed"; a note without the field has no flow."""
    entry = _owa_entry(hass)
    context = RepairContext(hass, "note", {REAUTH_FIELD: WEB}, entry.entry_id, entry)
    flow = reauth_redirect_flow(context)
    assert isinstance(flow, ReauthRedirectFlow)
    flow.hass = hass
    asked = await flow.async_step_init({"issue_id": "note"})
    assert asked["type"] is FlowResultType.FORM, asked
    assert asked["step_id"] == "confirm"
    assert list(entry.async_get_active_flows(hass, {SOURCE_REAUTH})) == []
    late = ReauthRedirectFlow(entry.entry_id, WEB)
    late.hass = hass
    assert (await late.async_step_init())["type"] is FlowResultType.FORM
    done = await flow.async_step_confirm({})
    assert done["type"] is FlowResultType.ABORT, done
    assert done["reason"] == "reauth_started"
    await hass.async_block_till_done()
    (started,) = list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))
    assert started["context"]["connection_id"] == WEB
    # The other dialog was opened before: its confirmation starts nothing.
    refused = await late.async_step_confirm({})
    assert refused["type"] is FlowResultType.ABORT, refused
    assert refused["reason"] == "reauth_already_open"
    again = ReauthRedirectFlow(entry.entry_id, WEB)
    again.hass = hass
    refused = await again.async_step_init()
    assert refused["type"] is FlowResultType.ABORT, refused
    assert refused["reason"] == "reauth_already_open"
    await hass.async_block_till_done()
    assert len(list(entry.async_get_active_flows(hass, {SOURCE_REAUTH}))) == 1
    hass.config_entries.flow.async_abort(started["flow_id"])
    gone = ReauthRedirectFlow(entry.entry_id, "no-such-access")
    gone.hass = hass
    assert (await gone.async_step_init())["reason"] == "configuration_changed"
    missing = RepairContext(hass, "note", {}, entry.entry_id, entry)
    assert isinstance(reauth_redirect_flow(missing), InvalidRepairFlow)


# ---------------------------------------------- diagnostics, system health
async def test_oa_ux3_s10_the_diagnostics_name_kind_budget_and_the_last_429(
    hass: HomeAssistant,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-UX3-S10 (OA-I-09; M-05, M-71): the diagnostics of a running O
    entry whose gateway answered 429 name the kind of the access, the
    budget of its gateway as a running number, the 429 as the error
    category and the last error, the request gate after it (pause, step,
    requests held back, decisions), the note of the module check and the
    writes of 24 hours (F-36) per binding, only of its own gateways (not the
    note of a gateway of another entry, RV-OA-UX3 W-1); never the key (also
    in no log line), a gateway ID or a request ID. Making them sends
    nothing."""
    caplog.set_level(logging.DEBUG)
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    harness = mode_harness(hass, "O", hass_storage=hass_storage, tmp_path=tmp_path)
    async with harness:
        assert harness.entry is not None
        runtime = harness.entry.runtime_data.connections
        (web,) = [
            key
            for key, item in runtime.snapshot.connections.items()
            if item.kind == KIND
        ]
        for _ in range(30):
            report = await async_get_config_entry_diagnostics(hass, harness.entry)
            (access,) = [i for i in report["connections"] if i.get("kind") == KIND]
            if (
                access["access"].get("gateways")
                and access["access"]["phase"] == "ready"
            ):
                break
            await harness.advance(60.0, step=60.0)
        harness.simulator.status_next = [429]
        for _ in range(30):
            await harness.advance(60.0, step=60.0)
            if not harness.simulator.status_next:
                break
        await harness.advance(60.0, step=60.0)
        hass.data[MODULE_NOTES] = {
            GATEWAY_ID: "no_usable_modules",
            FOREIGN: "foreign_note",
        }
        sent = len(harness.simulator.journal)
        report = await async_get_config_entry_diagnostics(hass, harness.entry)
        assert len(harness.simulator.journal) == sent
        text = json.dumps(report, default=str)
        key = harness.entry.data["connections"][web]["credentials"]["api_key"]
    (access,) = [item for item in report["connections"] if item.get("kind") == KIND]
    own = access["access"]
    assert own["errors"].get("rate_limited", 0) >= 1, own
    assert own["last_error"] == "rate_limited", own
    (gateway,) = own["gateways"]
    assert gateway["gateway"] == 1 and "level" in gateway["budget"], gateway
    assert set(access["request_gate"]) == {
        "access_paused",
        "backoff_step",
        "deferred",
        "decisions",
    }
    assert access["module_notes"] == [{"binding": 1, "note": "no_usable_modules"}]
    assert "foreign_note" not in text and FOREIGN not in text
    assert access["writes"] == [
        {"binding": 1, "writes_24h": 0.0, "above_write_target": False}
    ]
    assert key not in text and key not in caplog.text
    assert GATEWAY_ID not in text
    assert "requestId" not in text and "request_id" not in text


async def test_oa_ux3_s11_system_health_counts_the_api_as_cloud_with_budget(
    hass: HomeAssistant, offered: None
) -> None:
    """OA-UX3-S11 (OA-I-11): system health counts an access with a key as
    a cloud access and adds the level of its request budget ("unknown"
    while the access gives none); an entry without such an access has no
    budget line; nothing names the entry, a gateway or the key."""
    entry = _entry(hass, "OL")
    _run(hass, entry, driver=SimpleNamespace(quota_level="low"))
    info = await system_health_info(hass)
    assert list(info) == [
        "cloud_accesses",
        "local_accesses",
        "open_web_api_budget",
        "last_successful_update",
    ]
    assert _counted(info["cloud_accesses"]) == 1, info
    assert _counted(info["local_accesses"]) == 1, info
    assert info["open_web_api_budget"] == "low: 1"
    _run(hass, entry, driver=SimpleNamespace())
    info = await system_health_info(hass)
    assert info["open_web_api_budget"] == "unknown: 1"
    text = json.dumps(info)
    assert entry.entry_id not in text
    assert all(value not in text for value in ("000123", "100000202", MODEL_KEY))
    plain = _entry(hass, "AL")
    _run(hass, plain)
    await hass.config_entries.async_remove(entry.entry_id)
    assert "open_web_api_budget" not in await system_health_info(hass)


# ---------------------------------------------------------- texts, options
def test_oa_ux3_s12_every_new_text_is_in_english_and_german() -> None:
    """OA-UX3-S12 (OA-UX-08, B-030, OA-UX2 part B): the texts of the notes,
    of "Replace key", of the removal of an access with a key, of the third
    group of the cleanup (AENDERUNGEN 0f no. 23) and of system health stand
    in English, German and every other language of the integration. Every
    end of a key (replaced in a repair or the options, an access removed)
    reminds to revoke it with the
    link to the portal; the note "no values after the change" names the menu
    as the menu itself is called."""
    english, german = dict(_flat(_texts("en"))), dict(_flat(_texts("de")))
    assert dict(_flat(_texts("strings"))) == english
    issues = {f"issues.{name}." for name in TRANSLATION_KEYS.values()}
    new = {
        key
        for key in english
        if key.startswith(tuple(issues))
        or key.startswith(
            (
                "options.step.connection_remove_key.",
                "options.step.result_connection_removed_key.",
                "system_health.info.open_web_api_budget",
                "issues.entities_without_source.fix_flow.abort.entities_without_source_kept",
                "issues.entities_without_source.fix_flow.step.confirm.description",
                "issues.entities_without_source.fix_flow.step.confirm.data.remove_active",
            )
        )
    }
    assert len(new) == 67
    languages = sorted(path.stem for path in (PACKAGE / "translations").glob("*.json"))
    assert len(languages) == 19
    for language in languages:
        texts = dict(_flat(_texts(language)))
        for key in sorted(new):
            assert texts.get(key), (language, key)
    assert not (PACKAGE.parents[1] / "tests/translation_pending/OA-UX3.json").exists()
    revoke = [
        "issues.open_web_api_key_expires_soon.fix_flow.abort.open_web_api_key_replaced",
        "issues.open_web_api_key_read_only.fix_flow.abort.open_web_api_key_replaced",
        "options.step.result_key_replaced.description",
        "options.step.connection_remove_key.description",
        "options.step.result_connection_removed_key.description",
    ]
    for texts in (english, german):
        for key in revoke:
            assert "{keys_url}" in texts[key], key
    for texts, language in ((english, "en"), (german, "de")):
        label = texts["options.step.connections.menu_options.cloud_change"]
        assert f"→ {label}**" in texts["issues.cloud_change_no_values.description"], (
            language
        )


async def test_oa_ux3_s13_removing_a_key_access_reminds_to_revoke_it(
    hass: HomeAssistant, offered: None
) -> None:
    """OA-UX3-S13 (B-030, Plan 6.5): removing an access with a key asks on
    its own page with the link to the portal, and the page after the
    removal reminds to revoke the key there; a local access keeps its page
    without it."""
    entry = _entry(hass, "OL")
    web = _ids(_snapshot(hass, entry), KIND)[0]
    menu = await _access(hass, entry, web)
    asked = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "connection_remove"}
    )
    assert asked["step_id"] == "connection_remove_key"
    assert asked["description_placeholders"] == {"keys_url": KEYS_URL}
    done = await _send(hass, asked, {"confirm": True})
    assert done["step_id"] == "result_connection_removed_key", done
    assert done["description_placeholders"] == {"keys_url": KEYS_URL}
    assert web not in _snapshot(hass, entry).connections
    (local,) = list(_snapshot(hass, entry).connections)
    menu = await _access(hass, entry, local)
    asked = await hass.config_entries.options.async_configure(
        menu["flow_id"], {"next_step_id": "connection_remove"}
    )
    assert asked["step_id"] == "connection_remove"


# ------------------------------------------------- review round (N1)
class _Running(_Runtime):
    """A runtime whose access gives the facts set on it (None while it is
    not connected yet)."""

    def __init__(self, hass: HomeAssistant, entry: MockConfigEntry) -> None:
        super().__init__(hass, entry)
        self.facts: AccessFacts | None = None

    def connection_driver(self, key: str) -> Any:  # type: ignore[override]
        return self.facts


async def test_oa_ux3_s14_an_ignored_note_survives_a_reload_and_a_restart(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-UX3-S14 (RV-OA-UX3 K-1, Plan 6.6): a note of the running access
    the user ignored stays while the access has no facts yet: after a
    reload (the notes start before the provider) the note and its ignored
    state are unchanged; after a restart (Home Assistant keeps the note
    inactive with its ignored state) nothing is deleted and the note comes
    back ignored once the access gives the same facts. Only facts that say
    otherwise end it."""
    monkeypatch.setattr(open_web_api_repairs, "access_facts", lambda driver, _: driver)
    entry = _owa_entry(hass)
    runtime = _Running(hass, entry)
    runtime.facts = AccessFacts(permission="read_only")
    issue_id = repair_id(READ_ONLY_PREFIX, entry, WEB)
    stop = OpenWebApiNotes(hass, entry, runtime, today=lambda: TODAY).start()  # type: ignore[arg-type]
    registry = ir.async_get(hass)
    assert _issue(hass, issue_id) is not None
    ir.async_ignore_issue(hass, DOMAIN, issue_id, True)
    ignored = _issue(hass, issue_id)
    assert ignored is not None and ignored.dismissed_version is not None
    stop()
    # Reload: the access starts again without facts.
    runtime.facts = None
    stop = OpenWebApiNotes(hass, entry, runtime, today=lambda: TODAY).start()  # type: ignore[arg-type]
    runtime.notify()
    assert _issue(hass, issue_id) == ignored
    runtime.facts = AccessFacts(permission="read_only")
    runtime.notify()
    assert _issue(hass, issue_id) == ignored
    stop()
    # Restart: Home Assistant loads the note inactive, with its state.
    registry.issues[(DOMAIN, issue_id)] = replace(ignored, active=False)
    runtime.facts = None
    stop = OpenWebApiNotes(hass, entry, runtime, today=lambda: TODAY).start()  # type: ignore[arg-type]
    found = _issue(hass, issue_id)
    assert found is not None and not found.active
    runtime.facts = AccessFacts(permission="read_only")
    runtime.notify()
    found = _issue(hass, issue_id)
    assert found is not None and found.active
    assert found.dismissed_version == ignored.dismissed_version
    runtime.facts = AccessFacts(permission="read_write")
    runtime.notify()
    assert _issue(hass, issue_id) is None
    stop()


async def test_oa_ux3_s14_a_switched_off_system_loses_its_note_without_facts(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-UX3-S14 (RV-OA-UX3 round 2, RV2-1): while the access has no facts
    the note "not supported" stays only for a system that is still switched
    on; a system switched off in the meantime loses its note at once."""
    monkeypatch.setattr(open_web_api_repairs, "access_facts", lambda driver, _: driver)
    entry = _owa_entry(hass)
    runtime = _Running(hass, entry)
    runtime.facts = AccessFacts(
        permission="read_write",
        unsupported=frozenset({_gateway(entry), _gateway(entry, "web-two")}),
    )
    first = repair_id(NOT_SUPPORTED_PREFIX, entry, WEB, WEB)
    second = repair_id(NOT_SUPPORTED_PREFIX, entry, WEB, "web-two")
    stop = OpenWebApiNotes(hass, entry, runtime, today=lambda: TODAY).start()  # type: ignore[arg-type]
    assert _issue(hass, first) is not None and _issue(hass, second) is not None
    options = deepcopy(dict(entry.options))
    options["bindings"]["web-two"]["enabled"] = False
    hass.config_entries.async_update_entry(entry, options=options)
    runtime.facts = None
    runtime.notify()
    assert _issue(hass, first) is not None
    assert _issue(hass, second) is None
    stop()


class _Driven(_Runtime):
    """A runtime whose access runs with the provider set on it."""

    def __init__(self, hass: HomeAssistant, entry: MockConfigEntry) -> None:
        super().__init__(hass, entry)
        self.driver = OpenWebApiConnection.__new__(OpenWebApiConnection)
        self.driver.provider = None

    def connection_driver(self, key: str) -> Any:  # type: ignore[override]
        return self.driver


def _provider(**facts: Any) -> OpenWebApiProvider:
    """A provider as a connection builds it after a reload (no facts) or a
    restart (the facts the store of the request gate kept); sends nothing."""
    return OpenWebApiProvider(
        SimpleNamespace(epoch=0),  # type: ignore[arg-type]
        RequestGate(POLICY),
        access="notes",
        restored={
            "version": PROVIDER_SNAPSHOT_VERSION,
            "epoch": 0,
            "permission": "read_write",
            **facts,
        },
    )


async def test_oa_on_2_s15_a_fresh_provider_keeps_the_notes_it_does_not_know(
    hass: HomeAssistant,
) -> None:
    """OA-ON-2-S15 (P10, extends OA-UX3-S14 with a real provider; RV-OA-UX3
    W-1 round 2, KL-1): the notes "access ended" and "not supported" the
    user ignored stay with their ignored state when the access starts again
    with a fresh provider that does not know yet (a reload; before, it said
    "no" and both were deleted), come back active and ignored after a
    restart from the facts the store kept, and end only when the provider
    knows otherwise. A gateway whose state is not known gets no note."""
    entry = _owa_entry(hass)
    runtime = _Driven(hass, entry)
    gateway = _gateway(entry)
    ended = repair_id(ACCESS_ENDED_PREFIX, entry, WEB)
    unsupported = repair_id(NOT_SUPPORTED_PREFIX, entry, WEB, WEB)
    second = repair_id(NOT_SUPPORTED_PREFIX, entry, WEB, "web-two")
    runtime.driver.provider = _provider(ended=True, unsupported={gateway: True})
    stop = OpenWebApiNotes(hass, entry, runtime, today=lambda: TODAY).start()  # type: ignore[arg-type]
    for issue_id in (ended, unsupported):
        assert _issue(hass, issue_id) is not None, issue_id
        ir.async_ignore_issue(hass, DOMAIN, issue_id, True)
    assert _issue(hass, second) is None
    ignored = {issue_id: _issue(hass, issue_id) for issue_id in (ended, unsupported)}
    stop()
    # Reload: a fresh provider, nothing stored for it.
    runtime.driver.provider = _provider()
    stop = OpenWebApiNotes(hass, entry, runtime, today=lambda: TODAY).start()  # type: ignore[arg-type]
    runtime.notify()
    for issue_id, issue in ignored.items():
        assert _issue(hass, issue_id) == issue, issue_id
    assert _issue(hass, second) is None
    stop()
    # Restart: the notes are inactive, the store gives the facts back.
    registry = ir.async_get(hass)
    for issue_id, issue in ignored.items():
        assert issue is not None
        registry.issues[(DOMAIN, issue_id)] = replace(issue, active=False)
    runtime.driver.provider = _provider(ended=True, unsupported={gateway: True})
    stop = OpenWebApiNotes(hass, entry, runtime, today=lambda: TODAY).start()  # type: ignore[arg-type]
    for issue_id, issue in ignored.items():
        found = _issue(hass, issue_id)
        assert found is not None and found.active, issue_id
        assert issue is not None and found.dismissed_version == issue.dismissed_version
    # Known otherwise (a good answer): both end.
    runtime.driver.provider = _provider(ended=False, unsupported={gateway: False})
    runtime.notify()
    assert _issue(hass, ended) is None and _issue(hass, unsupported) is None
    stop()


async def test_oa_ux3_s15_a_note_a_flow_removed_comes_back_while_needed(
    hass: HomeAssistant,
) -> None:
    """OA-UX3-S15 (RV-OA-UX3 KL-5): the notes are read from the registry at
    each check: a note a repair flow removed itself is raised again with
    the next check while it is still needed, with the same texts."""
    entry = _owa_entry(hass, **_expiring(10))
    runtime = _Runtime(hass, entry)
    stop = OpenWebApiNotes(hass, entry, runtime, today=lambda: TODAY).start()  # type: ignore[arg-type]
    issue_id = repair_id(EXPIRES_SOON_PREFIX, entry, WEB)
    assert _issue(hass, issue_id) is not None
    stop()
    # After a reload the note is there from the start, then a flow ends it.
    stop = OpenWebApiNotes(hass, entry, runtime, today=lambda: TODAY).start()  # type: ignore[arg-type]
    assert _issue(hass, issue_id) is not None
    ir.async_delete_issue(hass, DOMAIN, issue_id)
    runtime.notify()
    found = _issue(hass, issue_id)
    assert found is not None
    assert found.translation_placeholders == {"title": "Heating", "days": "10"}
    stop()


async def test_oa_ux3_s16_the_diagnostics_name_many_changes_by_automations(
    open_web_api: SimulatedOpenWebApi, session: aiohttp.ClientSession
) -> None:
    """OA-UX3-S16 (F-36, OA-P-14): the diagnostics of an access with a key
    name per binding the writes of 24 hours in the book of the request gate
    and whether they passed the write target (0.15 q): below it after the
    first change, above it after changes every 15 minutes until the gate
    says so; a gateway the gate never saw is left out. Only read: making
    them sends nothing."""
    sim = open_web_api
    _provider, client, gate = access(sim, session)
    gateway_id = sim.gateway.gateway_id
    own, numbers = {"web": gateway_id}, {"web": 1}
    assert _automation_writes(gate, own, numbers) == []
    svc = service(client, gateway_id, Sleeps(sim))
    await change(svc, client, gateway_id, SETPOINT, 21.0)
    (first,) = _automation_writes(gate, own, numbers)
    assert first["binding"] == 1 and first["writes_24h"] > 0
    assert first["above_write_target"] is False
    for turn in range(96):
        if gate.write_target_exceeded(gateway_id):
            break
        start = sim.clock.monotonic()
        await change(svc, client, gateway_id, SETPOINT, 21.0 + (turn % 2))
        sim.clock.advance(max(0.0, 900 - (sim.clock.monotonic() - start)))
    sent = len(sim.journal)
    (above,) = _automation_writes(gate, own, numbers)
    assert above["above_write_target"] is True
    assert above["writes_24h"] > first["writes_24h"]
    assert len(sim.journal) == sent
    assert gateway_id not in json.dumps(above)
    assert _automation_writes(gate, {"other": "100000955"}, {"other": 2}) == []
