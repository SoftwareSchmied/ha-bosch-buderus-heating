"""X119: a local access of a kind this version does not know is kept unused.

A later version may add a kind of local access with a marker of its own, like
``local_access`` and ``icom_access``. Going back to this version, the entry
still loads: the access stays stored but never starts, a repair note names it,
and every other access keeps working.
"""

from __future__ import annotations

import json
from copy import deepcopy

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating import async_remove_entry
from custom_components.bosch_buderus_heating import connection_status as status
from custom_components.bosch_buderus_heating.configuration import (
    ConfigurationError,
    load_configuration,
    unknown_access_marker,
)
from custom_components.bosch_buderus_heating.connection_runtime import (
    ConnectionPhase,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.bosch_buderus_heating.i18n import localize
from custom_components.bosch_buderus_heating.local_selection import LocalSelection
from custom_components.bosch_buderus_heating.managed_entry import (
    async_setup_managed_entry,
)
from custom_components.bosch_buderus_heating.unknown_access import (
    UNKNOWN_ACCESS_ISSUE_PREFIX,
)
from tests.helpers.cloud_kind import open_web_api_row
from tests.test_configuration import OWNER, add_local, proposed
from tests.test_connection_runtime import build, entry_for, settle
from tests.test_connection_status import LAN, Runtime
from tests.test_connection_status import entry_with as status_entry
from tests.test_managed_connections import choose_connection


@pytest.fixture(autouse=True)
def _one_kind_of_cloud(monkeypatch: pytest.MonkeyPatch) -> None:
    """The status text of one kind of cloud: the Open Web API switched dark
    (OA-UX-21 adds the modes of the systems with a choice of clouds;
    test_oa_ux2_flows)."""
    open_web_api_row(monkeypatch, offered=False)


MARKER = "later_access"
SECRET = "synthetic-later-secret"


def later(record):
    """The local access as a later version could store it: its own marker,
    no token and no address in the known places."""
    record.pop("credentials")
    record.pop("endpoint")
    record[MARKER] = {"version": 1, "host": "192.0.2.20", "secret": SECRET}
    return record


def stored():
    data, options = proposed()
    add_local(data, options)
    later(data["connections"]["local"])
    return data, options


def notes(hass):
    return {
        issue_id
        for domain, issue_id in ir.async_get(hass).issues
        if domain == DOMAIN and issue_id.startswith(UNKNOWN_ACCESS_ISSUE_PREFIX)
    }


# ----------------------------------------------------------------- loader


@pytest.mark.parametrize("minor", [2, 3])
def test_the_loader_keeps_a_local_access_of_an_unknown_kind(minor):
    data, options = stored()
    snapshot = load_configuration(OWNER, data, options, minor_version=minor)
    local = snapshot.connections["local"]
    assert local.unknown_access == MARKER
    assert not local.icom
    # Kept as stored, so saving the entry never loses it.
    assert snapshot.to_data() == data and snapshot.to_options() == options
    assert all(
        connection.unknown_access is None
        for key, connection in snapshot.connections.items()
        if key != "local"
    )
    assert SECRET not in repr(snapshot) + repr(local)


def test_an_unknown_marker_needs_the_storage_level_of_local_accesses():
    data, options = stored()
    with pytest.raises(ConfigurationError, match="unsupported_local_storage_version"):
        load_configuration(OWNER, data, options, minor_version=1)


def test_an_unknown_marker_wins_over_a_key_stored_beside_it():
    data, options = proposed()
    add_local(data, options)
    data["connections"]["local"][MARKER] = {}
    snapshot = load_configuration(OWNER, data, options, minor_version=2)
    assert snapshot.connections["local"].unknown_access == MARKER


@pytest.mark.parametrize("known", ["icom_access", "local_access"])
def test_a_known_marker_is_checked_as_before(known):
    data, options = stored()
    data["connections"]["local"][known] = {"version": "broken"}
    with pytest.raises(ConfigurationError):
        load_configuration(OWNER, data, options, minor_version=2)


@pytest.mark.parametrize(
    "key",
    [
        "Later_access",
        "access",
        "_access",
        "later_access_v2",
        "later-access",
        "x" * 58 + "_access",
    ],
)
def test_other_keys_are_no_marker_and_a_missing_key_stays_invalid(key):
    data, options = stored()
    record = data["connections"]["local"]
    record[key] = record.pop(MARKER)
    with pytest.raises(ConfigurationError, match="invalid_object"):
        load_configuration(OWNER, data, options, minor_version=2)


def test_a_known_marker_is_never_named_unknown():
    assert unknown_access_marker({"icom_access": {}, MARKER: {}}) is None
    assert unknown_access_marker({"local_access": {}, MARKER: {}}) is None
    assert unknown_access_marker({"credentials": {}, "endpoint": {}}) is None
    assert unknown_access_marker({"z_access": {}, MARKER: {}}) == MARKER


def test_a_cloud_access_never_has_an_unknown_local_access():
    data, options = proposed()
    cloud = next(iter(data["connections"]))
    data["connections"][cloud][MARKER] = {}
    snapshot = load_configuration(OWNER, data, options, minor_version=2)
    assert snapshot.connections[cloud].unknown_access is None


# ---------------------------------------------------------------- runtime


def runtime_with_later_access(hass):
    entry, cloud, target, harness, runtime = build(hass)
    known = deepcopy(entry.data["connections"]["local"])
    data = deepcopy(dict(entry.data))
    later(data["connections"]["local"])
    hass.config_entries.async_update_entry(entry, data=data, minor_version=2)
    return entry, cloud, target, harness, runtime, known


def replace_local(hass, entry, record):
    data = deepcopy(dict(entry.data))
    data["connections"]["local"] = record
    hass.config_entries.async_update_entry(entry, data=data)


async def test_it_never_starts_and_one_repair_note_names_it(hass):
    entry, cloud, target, harness, runtime, _ = runtime_with_later_access(hass)
    runtime.start()
    await settle(hass)
    try:
        assert runtime.connection_phase("local") is ConnectionPhase.UNSUPPORTED
        assert "local" not in harness.drivers
        assert runtime.source_data("local") is None
        # Everything else of the entry keeps working.
        assert runtime.connection_phase(cloud) is ConnectionPhase.READY
        assert any(runtime.source_data(key) for key in runtime.snapshot.bindings)
        # No local plant view or local reading counts on it.
        assert not LocalSelection(runtime, target).has_local_access
        (issue_id,) = notes(hass)
        issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
        assert issue is not None
        assert issue.translation_key == "unknown_local_access"
        assert not issue.is_fixable
        assert issue.severity is ir.IssueSeverity.WARNING
        assert issue.data == {"entry_id": entry.entry_id, "connection_id": "local"}
        assert issue.translation_placeholders == {"title": entry.title}
        assert entry.data["connections"]["local"][MARKER]["secret"] == SECRET
    finally:
        await runtime.close()


async def test_the_note_follows_the_stored_kind_of_the_access(hass):
    entry, _, target, harness, runtime, known = runtime_with_later_access(hass)
    runtime.start()
    await settle(hass)
    try:
        assert notes(hass)
        # A known access again (set up anew): it starts, the note ends.
        replace_local(hass, entry, deepcopy(known))
        await settle(hass)
        assert not notes(hass)
        assert runtime.connection_phase("local") is ConnectionPhase.READY
        assert runtime.source_data("local") == {"sample": "local"}
        assert LocalSelection(runtime, target).has_local_access
        # A running access that becomes unknown stops and is never restarted.
        replace_local(hass, entry, later(deepcopy(known)))
        await settle(hass)
        assert runtime.connection_phase("local") is ConnectionPhase.UNSUPPORTED
        assert runtime.source_data("local") is None
        assert len(harness.drivers["local"]) == 1
        assert harness.drivers["local"][0].closed == 1
        assert len(notes(hass)) == 1
    finally:
        await runtime.close()


# ------------------------------------------------- dialogs and status


async def test_its_menu_offers_only_switching_off_and_removing(
    hass, enable_custom_integrations
):
    entry, cloud, _ = entry_for(hass)
    data = deepcopy(dict(entry.data))
    later(data["connections"]["local"])
    hass.config_entries.async_update_entry(entry, data=data, minor_version=2)
    before = deepcopy(entry.data["connections"][cloud])
    result = await choose_connection(hass, entry, "local")
    assert result["menu_options"] == [
        "connection_enabled",
        "connection_remove",
        "back",
    ]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "connection_remove"}
    )
    assert result["step_id"] == "connection_remove"
    # Nothing to revoke: no token of this version is known for it.
    assert [str(key) for key in result["data_schema"].schema] == ["confirm"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"confirm": True}
    )
    assert result["type"] is FlowResultType.FORM
    assert "local" not in entry.data["connections"]
    assert entry.data["connections"][cloud] == before


@pytest.mark.parametrize("language", ["en", "de", "cs"])
async def test_its_state_names_the_newer_version_and_it_is_never_tested(hass, language):
    hass.config.language = language
    runtime = Runtime(hass)
    runtime.snapshot.connections[LAN].unknown_access = MARKER
    entry = status_entry(runtime)
    assert status.access_status(entry, LAN).state == "newer_access"
    assert await status.test_connection(hass, entry, LAN) == ("not_running", {})
    text = localize(
        language,
        "von einer neueren Version eingerichtet, hier nicht genutzt",
        "set up by a newer version, not used here",
    )
    assert text in status.connection_description(hass, entry, LAN)
    if language == "cs":
        assert text == "nastaveno novější verzí, zde se nepoužívá"


# ------------------------------------------- diagnostics and entry removal


async def test_diagnostics_name_the_marker_and_removal_ends_the_note(
    hass, enable_custom_integrations
):
    entry, _, _ = entry_for(hass)
    data = deepcopy(dict(entry.data))
    later(data["connections"]["local"])
    hass.config_entries.async_update_entry(entry, data=data, minor_version=2)
    hass.config.components.add(DOMAIN)
    entry._async_set_state(hass, ConfigEntryState.LOADED, None)
    owner = await async_setup_managed_entry(hass, entry, {})
    try:
        assert len(notes(hass)) == 1
        report = await async_get_config_entry_diagnostics(hass, entry)
        markers = [item.get("unknown_access") for item in report["connections"]]
        assert sorted(markers, key=str) == [None, MARKER]
        assert SECRET not in json.dumps(report)
        assert "192.0.2.20" not in json.dumps(report)
    finally:
        await owner.close()
    await async_remove_entry(hass, entry)
    assert not notes(hass)
