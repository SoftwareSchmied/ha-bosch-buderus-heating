"""Data model of the Open Web API (package OA-3; plan 3.1, 3.3, 3.17, 3.18).

The registry row ``open_web_api`` (offered off), its credential check and
both identity namespaces; the minor version after K06; the marks of INV-20
for OL and O in storage_compat; the relative save rule (INV-03) with the
note of two clouds; the one mechanism for what a later version stored
(``unknown_access_``); every way a new entry is stored. The entries are
synthetic (tests/models/configuration_model.py); nothing is sent.
"""

from __future__ import annotations

import ast
import asyncio
import json
from copy import deepcopy
from pathlib import Path
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.translation import async_get_translations

from custom_components.bosch_buderus_heating import access_behaviors, access_types
from custom_components.bosch_buderus_heating import access_guide_flow as guide
from custom_components.bosch_buderus_heating.access_commands import (
    plan_forget_bindings,
    plan_remove,
)
from custom_components.bosch_buderus_heating.access_types import (
    ACCESS_TYPES,
    forgettable_adapter,
    is_cloud_kind,
)
from custom_components.bosch_buderus_heating.config_flow import (
    BoschBuderusConfigFlow,
)
from custom_components.bosch_buderus_heating.configuration import (
    ConfigurationError,
    ConfigurationSnapshot,
    load_configuration,
)
from custom_components.bosch_buderus_heating.configuration_access import (
    EntryConfiguration,
)
from custom_components.bosch_buderus_heating.configuration_management import (
    ConfigurationManagement,
)
from custom_components.bosch_buderus_heating.configuration_migration import (
    convert_legacy_configuration,
    legacy_cloud_connection_id,
)
from custom_components.bosch_buderus_heating.connection_runtime import (
    ConnectionPhase,
    ConnectionRuntime,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    OpenWebApiConnection,
    OpenWebApiDriverFactory,
)
from custom_components.bosch_buderus_heating.new_entry_flow import CheckedNewEntryFlow
from custom_components.bosch_buderus_heating.plant_access import (
    KNOWN_ROLES,
    TWO_CLOUDS,
    UNKNOWN_ROLE,
    plant_access,
)
from custom_components.bosch_buderus_heating.repairs import repair_spec
from custom_components.bosch_buderus_heating.save_rules import (
    checked_new_entry,
    checked_save,
)
from custom_components.bosch_buderus_heating.storage_compat import (
    ADVERTISED_MINOR,
    KNOWN_MAX_MINOR,
    keeps_local_plant,
    project_entry,
    required_minor,
)
from custom_components.bosch_buderus_heating.unknown_access import (
    TWO_CLOUDS_ISSUE_PREFIX,
    UNKNOWN_ACCESS_ISSUE_PREFIX,
    UNKNOWN_KIND_ISSUE_PREFIX,
    _notes,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers import legacy_loader
from tests.helpers.cloud_kind import open_web_api_row
from tests.helpers.legacy_loader.bosch_buderus_heating import (
    configuration as legacy_configuration,
)
from tests.helpers.old_code_process import TAGS, load_fixture
from tests.helpers.upgrade_cases import CASES
from tests.models.configuration_model import (
    DUMMY_CLOUD,
    KEY,
    LOCAL,
    WEB,
    add_local_access,
    add_other,
    app_ids,
    drop_app,
    legacy_readable,
    legacy_shown_alone,
    registered,
    stored_entry,
)
from tests.test_configuration import OWNER, legacy, proposed
from tests.test_configuration_access import NEW, configured
from tests.test_connection_runtime import Harness, settle

PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
FACTORY_KINDS = ("singlekey_cloud", "k40_local", "open_web_api")
LATER_KIND = "later_cloud"
LATER_ROLE = "later_role"


def _load(data, options, minor: int = KNOWN_MAX_MINOR) -> ConfigurationSnapshot:
    return load_configuration(OWNER, data, options, minor_version=minor)


def _error(call, *args: Any) -> str | None:
    try:
        call(*args)
    except ConfigurationError as error:
        return str(error)
    return None


def _target(data) -> str:
    return data["bindings"][WEB]["target_id"]


def _app_binding(data) -> str:
    found = app_ids(data)
    assert found is not None
    return found[1]


def _entry(hass, data, options, minor: int = KNOWN_MAX_MINOR) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=OWNER,
        title="Heating",
        version=4,
        minor_version=minor,
        data=deepcopy(data),
        options=deepcopy(options),
    )
    entry.add_to_hass(hass)
    return entry


def _runtime(hass, data, options, minor: int = KNOWN_MAX_MINOR):
    entry = _entry(hass, data, options, minor)
    harness = Harness()
    runtime = ConnectionRuntime(
        hass,
        entry,
        {kind: harness.factory for kind in FACTORY_KINDS},
        sleep=harness.sleep,
    )
    return entry, harness, runtime


def _issues(hass, prefix: str) -> dict[str, ir.IssueEntry]:
    registry = ir.async_get(hass)
    return {
        issue_id: issue
        for (domain, issue_id), issue in registry.issues.items()
        if domain == DOMAIN and issue_id.startswith(prefix)
    }


def _both_clouds(*, web_first: bool = False, local: bool = True):
    """Two switched-on clouds of one plant, as a released version or a
    restored backup can leave them (nothing of this version stores it)."""
    data, options = stored_entry("AOL" if local else "AO")
    if web_first:
        for part in (data["bindings"], options["bindings"]):
            moved = part.pop(WEB)
            rest = dict(part)
            part.clear()
            part.update({WEB: moved, **rest})
    return data, options


# ------------------------------------------------------------- registry
@pytest.mark.parametrize(
    ("stored", "error"),
    [
        ({"api_key": KEY}, None),
        ({"api_key": f"  {KEY} "}, None),
        ({"api_key": KEY, "later_field": 1}, None),
        ({"api_key": ""}, "invalid_credentials"),
        ({"api_key": "   "}, "invalid_credentials"),
        ({"api_key": "with space"}, "invalid_credentials"),
        ({"api_key": "x" * 257}, "invalid_credentials"),
        ({"api_key": 7}, "invalid_credentials"),
        ({}, "invalid_credentials"),
        ("not-an-object", "invalid_object"),
    ],
    ids=[
        "key",
        "spaces_around",
        "later_field",
        "empty",
        "blank",
        "inner_space",
        "too_long",
        "number",
        "missing",
        "no_object",
    ],
)
def test_oa_3_s01_the_key_of_an_access_is_checked_by_its_row(stored, error):
    """OA-3-S01: the credential check of the row (plan 3.17): a key in
    ``credentials.api_key`` of the format of plan 6.3; a later field stays;
    the error names no key."""
    data, options = stored_entry("O")
    data["connections"][WEB]["credentials"] = stored
    found = _error(lambda: _load(data, options))
    assert found == error
    assert KEY not in str(found)
    assert access_behaviors.credential_check("open_web_api") is (
        access_behaviors.check_open_web_api_key
    )


@pytest.mark.parametrize("profile", [None, "fastest", 3])
def test_oa_3_s02_every_cloud_kind_has_a_polling_profile(profile):
    """OA-3-S02: plan 3.17, polling_profile for every cloud kind of the
    registry: missing or unknown is refused for the Open Web API as for the
    app cloud; a later option (key_expiry, role) is no error."""
    data, options = stored_entry("O")
    assert is_cloud_kind("open_web_api")
    if profile is None:
        del options["connections"][WEB]["polling_profile"]
    else:
        options["connections"][WEB]["polling_profile"] = profile
    assert _error(lambda: _load(data, options)) == "invalid_polling_profile"
    for value in ("standard", "cloud_friendly"):
        options["connections"][WEB]["polling_profile"] = value
        assert _error(lambda: _load(data, options)) is None


def test_oa_3_s03_a_heating_cloud_never_links_a_single_device():
    """OA-3-S03: a binding of the Open Web API to a single device (a target
    of additional devices) is refused like one of the app cloud."""
    snapshot = convert_legacy_configuration(OWNER, legacy([], ["softener-1"]), {})
    data, options = snapshot.to_data(), snapshot.to_options()
    (target_id,) = data["targets"]
    identity = {"namespace": "pointt_gateway", "value": "000999"}
    data["targets"][target_id]["identities"].append(
        {**identity, "evidence": "synthetic_reference"}
    )
    data["connections"][WEB] = {
        "kind": "open_web_api",
        "auth_epoch": 0,
        "config_revision": 0,
        "credentials": {"api_key": KEY},
    }
    data["bindings"][WEB] = {
        "connection_id": WEB,
        "target_id": target_id,
        "adapter": "open_web_api",
        "locator": identity,
        "link_evidence": {"basis": "authenticated_listing", "contract": None},
    }
    options["connections"][WEB] = {"enabled": True, "polling_profile": "standard"}
    options["bindings"][WEB] = {"enabled": True}
    assert _error(lambda: _load(data, options)) == "adapter_conflict"


async def test_oa_3_s04_the_open_web_api_connection_stays_dark(
    hass, enable_custom_integrations, monkeypatch
):
    """OA-3-S04 (M-OA-3-14): with the row switched dark (B-101, as before
    OA-ON) the real connection of the row (OA-4a) of an OL entry connects
    without the network (client, provider, gate), its binding does not start
    its source, nothing is retried and nothing is sent; the local access
    serves as before."""
    open_web_api_row(monkeypatch, offered=False)
    calls: list[Any] = []

    async def spy(self, *args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        raise AssertionError("a request was sent")

    with patch.object(aiohttp.ClientSession, "_request", spy):
        data, options = stored_entry("OL")
        entry = _entry(hass, data, options)
        runtimes: list[ConnectionRuntime] = []
        factories = access_behaviors.driver_factories(hass, entry, lambda: runtimes[0])
        assert isinstance(factories["open_web_api"], OpenWebApiDriverFactory)
        harness = Harness()
        runtime = ConnectionRuntime(
            hass,
            entry,
            {
                "k40_local": harness.factory,
                "open_web_api": factories["open_web_api"],
            },
            sleep=harness.sleep,
        )
        runtimes.append(runtime)
        runtime.start()
        try:
            # The catalogs load in the import executor: wait for the connect.
            for _attempt in range(200):
                await settle(hass)
                connection = runtime.connection_driver(WEB)
                if getattr(connection, "provider", None) is not None:
                    break
                await asyncio.sleep(0.02)
            await settle(hass)
            assert isinstance(connection, OpenWebApiConnection)
            assert connection.provider is not None and connection.gate is not None
            assert runtime.source_driver(WEB) is None
            assert runtime.source_data(LOCAL)
            assert harness.sleeps.empty()
        finally:
            await runtime.close()
    assert calls == []


# ------------------------------------------------------ storage (K06)
@pytest.mark.parametrize("namespace", ["pointt_gateway", "open_web_api_gateway"])
@pytest.mark.parametrize("shape", ["O", "OL", "AOL"])
def test_oa_m_14_both_namespaces_load_in_every_loader(namespace, shape):
    """OA-M-14: an entry whose Open Web API binding names its gateway in the
    namespace ``pointt_gateway`` or ``open_web_api_gateway`` loads in this
    version and in the loaders of 0.9.5 and 0.9.6-beta.1."""
    data, options = stored_entry(shape, namespace=namespace, binding_enabled=False)
    snapshot = _load(data, options)
    assert snapshot.bindings[WEB].to_data()["locator"]["namespace"] == namespace
    for tag in legacy_loader.TAGS:
        state, value = legacy_loader.load_entry(
            tag, OWNER, data, options, version=4, minor_version=KNOWN_MAX_MINOR
        )
        assert state == "ok", (tag, value)
        assert WEB in value["bindings"] and "open_web_api" in value["kinds"]


NEW_ENTRIES = (
    "O",
    "OL",
    "AO",
    *(f"AL+{role}" for role in (*KNOWN_ROLES, "reserve", LATER_ROLE)),
    "OL+reserve",
)


def _new_entry(name: str) -> tuple[Any, Any]:
    shape, _, role = name.partition("+")
    if shape == "AL":
        data, options = stored_entry("AL")
        options["bindings"][_app_binding(data)]["role"] = role
        return data, options
    return stored_entry(shape, binding_enabled=shape != "AO", role=role or None)


@pytest.mark.parametrize("name", NEW_ENTRIES)
def test_oa_m_04_new_entries_load_twice_without_change(name):
    """OA-M-04: what this version stores with Open Web API content (O, OL,
    AO, binding roles) loads, gives back exactly what was stored, loads the
    same a second time, and a second projection changes nothing."""
    data, options = _new_entry(name)
    first = _load(data, options)
    assert (first.to_data(), first.to_options()) == (data, options), name
    second = _load(first.to_data(), first.to_options())
    assert (second.to_data(), second.to_options()) == (data, options)
    assert required_minor(data, options) == KNOWN_MAX_MINOR
    assert project_entry(second, deepcopy(data), deepcopy(options), 3) == (
        data,
        options,
        KNOWN_MAX_MINOR,
    )
    assert legacy_readable(data, options, KNOWN_MAX_MINOR)


async def test_oa_m_04_the_start_leaves_an_entry_of_minor_version_3(hass, caplog):
    """OA-M-04 (M-28): the migration at the start leaves an entry of 4.3
    with an Open Web API access as it is: no conversion, no lower minor
    version, no warning; a mandatory field the app account never had is
    not asked for (M-27)."""
    from custom_components.bosch_buderus_heating import async_migrate_entry

    data, options = stored_entry("AOL", binding_enabled=False)
    entry = _entry(hass, data, options)
    caplog.clear()
    assert await async_migrate_entry(hass, entry)
    assert (dict(entry.data), dict(entry.options)) == (data, options)
    assert (entry.version, entry.minor_version) == (4, KNOWN_MAX_MINOR)
    assert "saved by a newer version" not in caplog.text
    assert "could not be checked" not in caplog.text
    management = ConfigurationManagement(hass, entry)
    assert management.current().to_data() == data


@pytest.mark.parametrize("tag", TAGS)
@pytest.mark.parametrize("kind", sorted(CASES))
async def test_oa_m_04_entries_of_the_released_versions_start_unchanged(
    hass, caplog, tag, kind
):
    """OA-M-04 (M-27): every stored entry of 0.9.5 and 0.9.6-beta.1 (the
    upgrade fixtures) passes the check at the start unchanged: no kind of
    access asks for a field the released versions never stored."""
    from custom_components.bosch_buderus_heating import async_migrate_entry

    (stored,) = load_fixture(tag, kind)["entries"]
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=stored["entry_id"],
        title=stored["title"],
        unique_id=stored["unique_id"],
        version=stored["version"],
        minor_version=stored["minor_version"],
        data=deepcopy(stored["data"]),
        options=deepcopy(stored["options"]),
    )
    entry.add_to_hass(hass)
    caplog.clear()
    assert await async_migrate_entry(hass, entry)
    assert "could not be checked" not in caplog.text
    assert (dict(entry.data), dict(entry.options)) == (
        stored["data"],
        stored["options"],
    )
    assert entry.minor_version == stored["minor_version"]


def test_oa_m_03_the_major_version_stays_4_and_only_content_raises_the_minor():
    """OA-M-03 (M-47): the setup flow stays at 4.2; a new entry with an Open
    Web API access is stored as 4.3, one without Open Web API content stays
    4.2 (the app account, the local access, both)."""
    assert (BoschBuderusConfigFlow.VERSION, BoschBuderusConfigFlow.MINOR_VERSION) == (
        4,
        ADVERTISED_MINOR,
    )
    for shape, minor in (("A", 2), ("AL", 2), ("O", 3), ("OL", 3), ("AO", 3)):
        data, options = stored_entry(shape, binding_enabled=False)
        stored = checked_new_entry(OWNER, data, options, ADVERTISED_MINOR)
        assert stored[2] == minor, shape
        assert _load(stored[0], stored[1], stored[2]).version == 4
    for access in ACCESS_TYPES.values():
        assert (access.min_minor <= ADVERTISED_MINOR) is (access.kind != "open_web_api")


async def test_oa_m_16_open_web_api_content_raises_once_and_never_lowers(hass):
    """OA-M-16 (with OA-3): the first save of an Open Web API access raises
    an entry of 4.2 to 4.3; removing the access again keeps 4.3."""
    data, options = stored_entry("AL")
    entry = _entry(hass, data, options, minor=ADVERTISED_MINOR)
    management = ConfigurationManagement(hass, entry)
    before = management.current()
    changed, settings = before.to_data(), before.to_options()
    add_other(changed, settings, binding_enabled=False)
    management._save(changed, settings)
    assert entry.minor_version == KNOWN_MAX_MINOR
    assert entry.options["targets"][_target(entry.data)].get("local_plant") is None
    management.remove(management.edit(WEB))
    assert WEB not in entry.data["connections"]
    assert entry.minor_version == KNOWN_MAX_MINOR


# ---------------------------------------------- the relative save rule
async def test_oa_u_12_a_new_second_active_cloud_is_refused(hass):
    """OA-U-12 (a) (M-01): switching on the Open Web API access or its
    binding of a plant the app account serves is refused with
    ``two_cloud_accesses`` and stores nothing; so is a new entry with both."""
    for access_on, binding_on in ((False, True), (True, False)):
        data, options = stored_entry(
            "AOL", enabled=access_on, binding_enabled=binding_on
        )
        entry = MockConfigEntry(
            domain=DOMAIN,
            entry_id=f"{OWNER}-{access_on}",
            version=4,
            minor_version=KNOWN_MAX_MINOR,
            data=deepcopy(data),
            options=deepcopy(options),
        )
        entry.add_to_hass(hass)
        management = ConfigurationManagement(hass, entry)
        edit = management.edit(WEB)
        if access_on:
            error = _error(management.set_binding_enabled, edit, WEB, True)
        else:
            error = _error(management.set_enabled, edit, True)
        assert error == TWO_CLOUDS
        assert (dict(entry.data), dict(entry.options)) == (data, options)
    data, options = _both_clouds()
    assert (
        _error(lambda: checked_new_entry(OWNER, data, options, ADVERTISED_MINOR))
        == TWO_CLOUDS
    )


async def test_oa_u_12_a_save_of_an_entry_with_two_clouds_is_stored(hass):
    """OA-U-12 (b) (M-50): an entry that already has two active clouds (a
    released version, a backup) loads, and a save that adds nothing of the
    kind is stored (another access switched, the same entry saved again)."""
    data, options = _both_clouds()
    entry = _entry(hass, data, options)
    management = ConfigurationManagement(hass, entry)
    for enabled in (False, True):
        edit = management.edit(LOCAL)
        assert _error(management.set_enabled, edit, enabled) is None
        assert entry.options["connections"][LOCAL]["enabled"] is enabled
    before = management.current()
    assert (
        _error(lambda: management._save(before.to_data(), before.to_options())) is None
    )
    assert entry.data["revision"] == before.revision + 1
    after = management.current()
    assert plant_access(after)[_target(entry.data)].conflict


async def test_oa_u_12_the_note_of_two_clouds_and_the_save_that_ends_it(hass):
    """OA-U-12 (c), (d), OA-M-10: two active clouds give one note
    ``two_cloud_accesses`` on the binding that rests, not fixable; exactly
    one access runs and nothing is lost; one save that leaves one cloud
    ends the note."""
    data, options = _both_clouds()
    entry, harness, runtime = _runtime(hass, data, options)
    runtime.start()
    await settle(hass)
    try:
        cloud = app_ids(data)[0]  # type: ignore[index]
        assert runtime.connection_phase(cloud) is ConnectionPhase.READY
        assert WEB not in harness.drivers
        assert runtime.connection_phase(WEB) is ConnectionPhase.IDLE
        assert runtime.source_data(LOCAL)
        assert (dict(entry.data), dict(entry.options)) == (data, options)
        notes = _issues(hass, TWO_CLOUDS_ISSUE_PREFIX)
        assert len(notes) == 1
        ((issue_id, issue),) = notes.items()
        assert issue.translation_key == TWO_CLOUDS
        assert not issue.is_fixable
        assert issue.severity is ir.IssueSeverity.WARNING
        assert (issue.data["connection_id"], issue.data["binding_id"]) == (WEB, WEB)
        spec = repair_spec(issue_id)
        assert spec is not None and spec.scope == "binding"
        assert dict(spec.variants) == {TWO_CLOUDS: TWO_CLOUDS}
        runtime.management.set_enabled(runtime.management.edit(WEB), False)
        await settle(hass)
        assert _issues(hass, TWO_CLOUDS_ISSUE_PREFIX) == {}
        assert WEB in entry.data["connections"]
    finally:
        await runtime.close()


@pytest.mark.parametrize("web_first", [False, True])
@pytest.mark.parametrize("local", [False, True])
def test_oa_m_09_two_active_clouds_the_senior_one_serves(web_first, local):
    """OA-M-09: with two active clouds the kind of smaller seniority serves
    (the app account before the Open Web API, whatever the stored order);
    the other rests with a note; loading stores nothing and a save of the
    entry as it is is allowed."""
    data, options = _both_clouds(web_first=web_first, local=local)
    snapshot = _load(data, options)
    assert (snapshot.to_data(), snapshot.to_options()) == (data, options)
    access = plant_access(snapshot)[_target(data)]
    assert access.conflict and access.reason == TWO_CLOUDS
    assert access.active_cloud == _app_binding(data)
    assert [(item.binding_id, item.reason) for item in access.dormant] == [
        (WEB, "conflict")
    ]
    entry = MockConfigEntry(domain=DOMAIN, entry_id=OWNER, version=4, data=data)
    assert {value[0] for value in _notes(entry, snapshot).values()} == {
        TWO_CLOUDS_ISSUE_PREFIX
    }
    assert checked_save(snapshot, deepcopy(data), deepcopy(options), 3)[1] == 3


def test_oa_m_09_the_seniority_comes_from_the_registry():
    """OA-M-09 (frame of AK-43): between the Open Web API (20) and the
    test-only row (30) the Open Web API serves; nothing outside the
    registry knows the row."""
    with registered():
        data, options = stored_entry("OL")
        target_id = _target(data)
        identity = data["bindings"][WEB]["locator"]
        data["connections"]["dummy"] = {
            "kind": DUMMY_CLOUD.kind,
            "auth_epoch": 0,
            "config_revision": 0,
            "credentials": dict(DUMMY_CLOUD.credentials),
        }
        data["bindings"]["dummy"] = {
            **data["bindings"][WEB],
            "connection_id": "dummy",
            "adapter": DUMMY_CLOUD.adapter,
            "locator": identity,
        }
        options["connections"]["dummy"] = {
            "enabled": True,
            "polling_profile": "standard",
        }
        options["bindings"]["dummy"] = {"enabled": True}
        options["targets"][target_id]["read_order"].insert(0, "dummy")
        access = plant_access(_load(data, options))[target_id]
        assert access.conflict and access.active_cloud == WEB
        assert access.dormant[0].binding_id == "dummy"


# ------------------------------------------ what a later version stored
def _later_kind(data, options) -> None:
    target_id = next(iter(data["targets"]))
    identity = data["targets"][target_id]["identities"][0]
    data["connections"]["later"] = {
        "kind": LATER_KIND,
        "auth_epoch": 0,
        "config_revision": 0,
        "secret_of_a_later_version": "synthetic",
    }
    data["bindings"]["later"] = {
        "connection_id": "later",
        "target_id": target_id,
        "adapter": "later_adapter",
        "locator": {"namespace": identity["namespace"], "value": identity["value"]},
        "link_evidence": {"basis": "synthetic_reference", "contract": None},
    }
    options["connections"]["later"] = {"enabled": True, "later_option": 1}
    options["bindings"]["later"] = {"enabled": True}
    options["targets"][target_id]["read_order"].append("later")


def _later_role(data, options) -> None:
    options["bindings"][_app_binding(data)]["role"] = LATER_ROLE


@pytest.mark.parametrize(
    ("change", "prefix", "key", "binding"),
    [
        (_later_kind, UNKNOWN_KIND_ISSUE_PREFIX, "unknown_access", None),
        (_later_role, UNKNOWN_KIND_ISSUE_PREFIX, "unknown_access", "app"),
    ],
    ids=["kind", "role"],
)
async def test_oa_m_12_what_a_later_version_stored_rests_with_a_note(
    hass, change, prefix, key, binding
):
    """OA-M-12: an access of an unknown kind or a binding of an unknown
    role: the entry loads and keeps it as stored, it never starts, one note
    ``unknown_access`` names it (not fixable), every other access works."""
    data, options = stored_entry("AL")
    change(data, options)
    snapshot = _load(data, options)
    assert (snapshot.to_data(), snapshot.to_options()) == (data, options)
    entry, harness, runtime = _runtime(hass, data, options)
    runtime.start()
    await settle(hass)
    try:
        notes = _issues(hass, prefix)
        assert len(notes) == 1
        (issue,) = notes.values()
        assert issue.translation_key == key and not issue.is_fixable
        expected = _app_binding(data) if binding == "app" else None
        assert issue.data.get("binding_id") == expected
        if change is _later_kind:
            assert runtime.connection_phase("later") is ConnectionPhase.UNSUPPORTED
            assert "later" not in harness.drivers
            assert runtime.source_data(_app_binding(data))
        else:
            access = plant_access(snapshot)[_target_of(data)]
            assert access.active_cloud is None and access.reason == UNKNOWN_ROLE
        assert runtime.source_data(LOCAL)
        assert _issues(hass, UNKNOWN_ACCESS_ISSUE_PREFIX) == {}
        assert (dict(entry.data), dict(entry.options)) == (data, options)
    finally:
        await runtime.close()


def _target_of(data) -> str:
    return data["bindings"][_app_binding(data)]["target_id"]


@pytest.mark.parametrize("role", [*KNOWN_ROLES, "reserve", LATER_ROLE])
async def test_oa_m_13_a_binding_role_loads_and_stays_through_a_save(hass, role):
    """OA-M-13 (M-37): app account active and its binding with a role: the
    entry loads; a known serving role serves, any other (also "reserve",
    which this version does not know yet) rests with the reason
    ``unknown_role`` and never counts as active; a change of another
    option is stored and the binding's options stay byte for byte."""
    data, options = stored_entry("AL")
    binding = _app_binding(data)
    options["bindings"][binding]["role"] = role
    options["bindings"][binding]["future_field"] = {"kept": [1, "x"]}
    snapshot = _load(data, options, ADVERTISED_MINOR)
    access = plant_access(snapshot)[_target_of(data)]
    if role in KNOWN_ROLES and KNOWN_ROLES[role].serves:
        assert access.active_cloud == binding and access.reason is None
    else:
        assert access.active_cloud is None
        assert [(item.binding_id, item.reason) for item in access.dormant] == [
            (binding, "unknown_role")
        ]
        assert access.reason == UNKNOWN_ROLE
    entry = _entry(hass, data, options, minor=ADVERTISED_MINOR)
    management = ConfigurationManagement(hass, entry)
    kept = json.dumps(options["bindings"][binding], sort_keys=True)
    management.set_enabled(management.edit(LOCAL), False)
    assert json.dumps(entry.options["bindings"][binding], sort_keys=True) == kept
    assert entry.minor_version == KNOWN_MAX_MINOR


async def test_oa_m_13_app_active_beside_a_reserve_binding(hass):
    """OA-M-13 (as in the catalogue): the app account serves, a second
    binding of the plant has the role "reserve" (unknown to this version):
    no conflict, no note of two clouds, one note for the resting binding, a
    save is stored and the options of the reserve stay byte for byte."""
    data, options = stored_entry("AOL", role="reserve")
    options["bindings"][WEB]["future_field"] = {"kept": [1, "x"]}
    snapshot = _load(data, options)
    access = plant_access(snapshot)[_target(data)]
    assert access.active_cloud == _app_binding(data)
    assert not access.conflict and access.reason == UNKNOWN_ROLE
    assert [(item.binding_id, item.reason) for item in access.dormant] == [
        (WEB, "unknown_role")
    ]
    entry = _entry(hass, data, options)
    notes = _notes(entry, snapshot)
    assert {value[0] for value in notes.values()} == {UNKNOWN_KIND_ISSUE_PREFIX}
    assert [value[2] for value in notes.values()] == [WEB]
    management = ConfigurationManagement(hass, entry)
    kept = json.dumps(options["bindings"][WEB], sort_keys=True)
    assert _error(management.set_enabled, management.edit(LOCAL), False) is None
    assert _error(management.set_enabled, management.edit(WEB), True) is None
    assert json.dumps(entry.options["bindings"][WEB], sort_keys=True) == kept


@pytest.mark.parametrize("role", [*KNOWN_ROLES, LATER_ROLE])
def test_oa_m_12_a_local_binding_of_an_unknown_role_rests_too(role):
    """OA-M-12, INV-32 (a role this version does not know never serves): a
    local binding of an unknown role rests like a cloud binding, so the
    note names exactly what rests; a known role shows as before."""
    data, options = stored_entry("AL")
    options["bindings"][LOCAL]["role"] = role
    snapshot = _load(data, options, ADVERTISED_MINOR)
    access = plant_access(snapshot)[_target_of(data)]
    entry = MockConfigEntry(domain=DOMAIN, entry_id=OWNER, version=4, data=data)
    noted = {value[2] for value in _notes(entry, snapshot).values()}
    resting = {item.binding_id for item in access.dormant}
    assert noted == resting
    if role in KNOWN_ROLES:
        assert access.local == LOCAL and not resting
    else:
        assert access.local is None and resting == {LOCAL}
        assert access.reason == UNKNOWN_ROLE


def test_oa_m_12_one_mechanism_names_each_later_thing_once():
    """OA-M-12: unknown kind, unknown marker and unknown role in one entry:
    three notes of one mechanism, each scoped to what it names."""
    data, options = stored_entry("AL")
    _later_kind(data, options)
    _later_role(data, options)
    data["connections"][LOCAL].pop("credentials")
    data["connections"][LOCAL].pop("endpoint")
    data["connections"][LOCAL]["later_access"] = {"version": 1}
    snapshot = _load(data, options)
    entry = MockConfigEntry(domain=DOMAIN, entry_id=OWNER, version=4, data=data)
    notes = sorted(_notes(entry, snapshot).values(), key=repr)
    assert notes == sorted(
        [
            (UNKNOWN_KIND_ISSUE_PREFIX, "later", None),
            (UNKNOWN_ACCESS_ISSUE_PREFIX, LOCAL, None),
            (
                UNKNOWN_KIND_ISSUE_PREFIX,
                app_ids(data)[0],  # type: ignore[index]
                _app_binding(data),
            ),
        ],
        key=repr,
    )


# --------------------------------------------------- INV-20, way back
@pytest.mark.parametrize(
    ("shape", "marked"),
    [
        ("O", True),
        ("OL", True),
        ("AO", False),
        ("AOL", False),
        ("AL", False),
        ("L", False),
    ],
)
@pytest.mark.parametrize("binding_enabled", [True, False])
def test_oa_3_s05_the_projection_marks_ol_and_o_only(shape, marked, binding_enabled):
    """OA-3-S05: INV-20. A plant with an Open Web API binding (switched on
    or off) and no binding of the app cloud's adapter is marked
    ``local_plant``; with the app binding, or never with another cloud
    (L stays unchanged, CH-02), it is not; the released versions show OL
    from its local readings."""
    data, options = stored_entry(shape, binding_enabled=binding_enabled)
    target_id = next(iter(data["targets"]))
    assert (options["targets"][target_id].get("local_plant") is True) is marked
    assert legacy_shown_alone(data, options)[target_id] is (marked and "L" in shape)


@pytest.mark.parametrize("local", [True, False])
def test_oa_3_s06_switching_off_or_removing_the_open_web_api_keeps_the_view(local):
    """OA-3-S06: INV-20, T09, T18. With a local access the mark stays when
    the Open Web API binding or access is switched off, and when the access
    is removed or its gateway forgotten; this version and the released
    ones then show the plant from its local readings. Without a local
    access removing it leaves no stale mark."""
    data, options = stored_entry("OL" if local else "O")
    target_id = _target(data)
    before = _load(data, options)
    off = deepcopy(options)
    off["bindings"][WEB]["enabled"] = False
    snapshot, _ = checked_save(before, deepcopy(data), off, 3)
    view = plant_access(snapshot)[target_id].view_mode
    assert view == ("local_plant" if local else "none")
    assert snapshot.to_options()["targets"][target_id]["local_plant"] is True
    assert keeps_local_plant(snapshot, WEB) is local
    for change in (
        plan_remove(snapshot, WEB),
        plan_forget_bindings(snapshot, WEB, {WEB}),
    ):
        after, _ = checked_save(snapshot, change.data, change.options, 3)
        stored = after.to_options()["targets"][target_id]
        assert (stored.get("local_plant") is True) is local
        assert plant_access(after)[target_id].view_mode == (
            "local_plant" if local else "none"
        )
        assert (
            legacy_shown_alone(after.to_data(), after.to_options())[target_id] is local
        )
        assert legacy_readable(after.to_data(), after.to_options(), 3)


def test_oa_3_s07_the_app_cloud_keeps_its_rule_of_the_mark():
    """OA-3-S07: R1 as before for the app cloud: a switched-off app binding
    leaves no mark when its access goes, a switched-on one does (with a
    local access); forgetting it never marks."""
    data, options = stored_entry("AL")
    binding = _app_binding(data)
    snapshot = _load(data, options)
    assert keeps_local_plant(snapshot, binding)
    options["bindings"][binding]["enabled"] = False
    snapshot = _load(data, options)
    assert not keeps_local_plant(snapshot, binding)
    assert forgettable_adapter("open_web_api") and forgettable_adapter("pointt")
    change = plan_forget_bindings(snapshot, app_ids(data)[0], {binding})  # type: ignore[index]
    after, _ = checked_save(snapshot, change.data, change.options, 2)
    assert after.to_options()["targets"][_target_of(data)].get("local_plant") is None


@pytest.mark.parametrize("access_on", [True, False])
def test_oa_m_21_a_released_version_switches_the_open_web_api_binding(access_on):
    """OA-M-21: 0.9.5/0.9.6-beta.1 switch the Open Web API binding off and on
    again ("Systems" of the access menu): the entry stays readable for them
    and for this version, the mark stays, and after the upgrade the plant
    is shown locally (binding off) or through the Open Web API (on)."""
    data, options = stored_entry("OL", enabled=access_on)
    target_id = _target(data)
    for on in (False, True):
        options = deepcopy(options)
        options["bindings"][WEB]["enabled"] = on
        data = {**deepcopy(data), "revision": data["revision"] + 1}
        assert legacy_readable(data, options, KNOWN_MAX_MINOR)
        assert legacy_shown_alone(data, options)[target_id]
        snapshot = _load(data, options)
        access = plant_access(snapshot)[target_id]
        assert options["targets"][target_id]["local_plant"] is True
        expected = "cloud" if on and access_on else "local_plant"
        assert access.view_mode == expected
        assert access.active_cloud == (WEB if on and access_on else None)


def _released_round_trip(data, options):
    """A released version loads the entry and stores it as loaded."""
    old = legacy_configuration.load_configuration(
        OWNER, data, options, version=4, minor_version=KNOWN_MAX_MINOR
    )
    return old.to_data(), old.to_options()


@pytest.mark.parametrize("shape", ["O", "OL"])
def test_oa_m_07_back_and_forth_keeps_key_mode_and_bindings(shape):
    """OA-M-07 (entry), OA-M-15 (storage): going back to a released version
    and up again keeps the key, the bindings and the way the plant is
    reached; the same targets and bindings need no new discovery. (The
    budget from the store and the requests at the start belong to the
    request gate, OA-4a/OA-5a.)"""
    data, options = stored_entry(shape)
    before = _load(data, options)
    back = _released_round_trip(data, options)
    assert back == (data, options)
    after = _load(*back)
    assert after.connections[WEB].to_data()["credentials"]["api_key"] == KEY
    assert set(after.bindings) == set(before.bindings)
    assert set(after.targets) == set(before.targets)
    assert after.revision == before.revision
    assert plant_access(after) == plant_access(before)


async def test_oa_m_08_a_restored_backup_with_ol_starts_once(hass):
    """OA-M-08: an entry with OL restored from a backup starts as stored:
    nothing is written, each access has one driver and each binding one
    source (no double reading)."""
    data, options = stored_entry("OL")
    entry, harness, runtime = _runtime(hass, data, options)
    runtime.start()
    await settle(hass)
    try:
        assert (dict(entry.data), dict(entry.options)) == (data, options)
        assert {key: len(value) for key, value in harness.drivers.items()} == {
            LOCAL: 1,
            WEB: 1,
        }
        assert {
            key: len(sources)
            for driver in harness.drivers.values()
            for key, sources in driver[0].sources.items()
        } == {LOCAL: 1, WEB: 1}
    finally:
        await runtime.close()


# ------------------------------------------------- every way of storing
_CREATE_ENTRY_CALLS = {
    (
        "cloud_auth_flow.py",
        "CloudAuthorizationFlow.async_create_entry",
        "super()",
        None,
    ),
    ("new_entry_flow.py", "CheckedNewEntryFlow.async_create_entry", "super()", None),
    (
        "config_flow.py",
        "BoschBuderusConfigFlow.async_step_p16_icom_local",
        "self",
        "proposed.to_data()",
    ),
    (
        "config_flow.py",
        "BoschBuderusConfigFlow._create_local_only_entry",
        "self",
        "data",
    ),
    (
        "config_flow.py",
        "BoschBuderusConfigFlow._create_managed_cloud",
        "self",
        "proposed.to_data()",
    ),
    # OA-UX1: the new entry with the Open Web API only (the setup flow).
    (
        "open_web_api_flow.py",
        "OpenWebApiSetupSteps._owa_create",
        "self",
        "proposed.to_data()",
    ),
    # An options flow that ends with the options just saved through _save.
    (
        "cloud_options_flow.py",
        "CloudOptionsFlow.async_step_cloud_select",
        "self",
        "dict(self._entry.options)",
    ),
}


def _create_entry_calls() -> set[tuple[str, str, str, str | None]]:
    found: set[tuple[str, str, str, str | None]] = set()

    def visit(node: ast.AST, rel: str, scope: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            inner = scope
            if isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                inner = (*scope, child.name)
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr == "async_create_entry"
            ):
                data = next(
                    (ast.unparse(k.value) for k in child.keywords if k.arg == "data"),
                    None,
                )
                found.add((rel, ".".join(scope), ast.unparse(child.func.value), data))
            visit(child, rel, inner)

    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(PACKAGE).as_posix()
        visit(ast.parse(path.read_text("utf-8")), rel, ())
    return found


def test_oa_3_s08_every_new_entry_is_stored_through_the_save_rules():
    """OA-3-S08: RV-W1. Every call that creates a config entry is one of
    the setup flow, and the setup flow's own async_create_entry (the mixin
    of new_entry_flow.py, RV-OA-3 K-6), first in its order of classes,
    sends data and options through
    ``checked_new_entry`` (projection, check, save rules) as every save;
    the repair flows create no entry. The list only shrinks."""
    calls = _create_entry_calls()
    repairs = {call for call in calls if call[0] == "repairs.py"}
    assert {call[3] for call in repairs} == {"{}"}
    assert calls - repairs == _CREATE_ENTRY_CALLS
    owner = next(
        cls
        for cls in BoschBuderusConfigFlow.__mro__
        if "async_create_entry" in vars(cls)
    )
    assert owner is CheckedNewEntryFlow
    source = ast.unparse(
        next(
            node
            for node in ast.walk(
                ast.parse((PACKAGE / "new_entry_flow.py").read_text("utf-8"))
            )
            if isinstance(node, ast.FunctionDef) and node.name == "async_create_entry"
        )
    )
    assert "checked_new_entry(" in source


# Every write of a stored entry (file, function) -> keywords and class (W-1):
# "save" through checked_save, "sign_in" the renewed sign-in data (only the
# credentials of one access, OA-3-S10), "options" the options of a feature
# outside the sections of the configuration or only the polling profile
# (test_storage_writers.py checks that they keep the rest), "migration" the
# storage format. The list only shrinks.
_UPDATE_ENTRY_CALLS: dict[tuple[str, str], tuple[tuple[frozenset[str], ...], str]] = {
    ("configuration_management.py", "ConfigurationManagement._save"): (
        (
            frozenset({"data", "options", "minor_version"}),
            frozenset({"data", "options"}),
        ),
        "save",
    ),
    ("auth_lifecycle.py", "entry_auth.persist_tokens"): (
        (frozenset({"data"}),),
        "sign_in",
    ),
    (
        "component_devices_flow.py",
        "ComponentDevicesOptionsFlow.async_step_components",
    ): (
        (frozenset({"options"}),),
        "options",
    ),
    ("config_flow.py", "BoschBuderusOptionsFlow.async_step_notifications"): (
        (frozenset({"options"}),),
        "options",
    ),
    ("recordings_flow.py", "RecordingsOptionsFlow.async_step_recordings"): (
        (frozenset({"options"}),),
        "options",
    ),
    ("recordings_flow.py", "RecordingsOptionsFlow.async_step_recordings_delete"): (
        (frozenset({"options"}),),
        "options",
    ),
    ("repairs.py", "RateLimitRepairFlow.async_step_confirm"): (
        (frozenset({"options"}),),
        "options",
    ),
    ("wallbox_flow.py", "WallboxOptionsFlow._save_wallbox_settings"): (
        (frozenset({"options"}),),
        "options",
    ),
    ("wallbox_options.py", "async_migrate_wallbox_settings"): (
        (frozenset({"options"}),),
        "options",
    ),
    ("__init__.py", "_migrate_preview_devices"): (
        (frozenset({"version"}),),
        "migration",
    ),
    ("storage_migration.py", "migrate_entry_storage"): (
        (
            frozenset({"minor_version"}),
            frozenset({"data", "options", "version", "minor_version"}),
        ),
        "migration",
    ),
}


def _update_entry_calls() -> dict[tuple[str, str], tuple[frozenset[str], ...]]:
    found: dict[tuple[str, str], list[frozenset[str]]] = {}

    def visit(node: ast.AST, rel: str, scope: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            inner = scope
            if isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                inner = (*scope, child.name)
            if (
                isinstance(child, ast.Call)
                and isinstance(child.func, ast.Attribute)
                and child.func.attr == "async_update_entry"
            ):
                found.setdefault((rel, ".".join(scope)), []).append(
                    frozenset(str(item.arg) for item in child.keywords)
                )
            visit(child, rel, inner)

    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(PACKAGE).as_posix()
        visit(ast.parse(path.read_text("utf-8")), rel, ())
    return {key: tuple(value) for key, value in found.items()}


def test_oa_3_s12_every_write_of_an_entry_has_its_class():
    """OA-3-S12: RV-W1 (MERKER). Every async_update_entry of the integration
    is frozen with its keywords and its class: the save (checked_save), the
    renewed sign-in data, options outside the configuration sections, or the
    migration of the storage format; only the save and the sign-in data
    pass ``data``, only the save and the migration a minor version."""
    calls = _update_entry_calls()
    assert calls == {key: value[0] for key, value in _UPDATE_ENTRY_CALLS.items()}
    for key, (keywords, kind) in _UPDATE_ENTRY_CALLS.items():
        passed = frozenset().union(*keywords)
        if "data" in passed:
            assert kind in ("save", "sign_in", "migration"), key
        if "minor_version" in passed:
            assert kind in ("save", "migration"), key
        if kind == "options":
            assert passed == {"options"}, key
        if kind == "sign_in":
            assert passed == {"data"}, key
    assert [
        key for key, value in _UPDATE_ENTRY_CALLS.items() if value[1] == "save"
    ] == [("configuration_management.py", "ConfigurationManagement._save")]
    source = ast.unparse(
        next(
            node
            for node in ast.walk(
                ast.parse((PACKAGE / "configuration_management.py").read_text("utf-8"))
            )
            if isinstance(node, ast.FunctionDef) and node.name == "_save"
        )
    )
    assert "checked_save(" in source


def _flow(hass) -> BoschBuderusConfigFlow:
    flow = BoschBuderusConfigFlow()
    flow.hass = hass
    flow.handler = DOMAIN
    flow.flow_id = "oa3-flow"
    flow.context = {"source": "user"}
    return flow


async def test_oa_3_s09_the_setup_flow_stores_a_new_entry_as_a_save_does(hass):
    """OA-3-S09: a new entry from the setup flow: unchanged and 4.2 without
    Open Web API content; with it projected (mark of INV-20) and 4.3; with
    two active clouds refused ("configuration_changed"); an ignored discovery
    stays an entry without configuration."""
    data, options = proposed()
    result = _flow(hass).async_create_entry(title="Heating", data=data, options=options)
    assert (result["data"], result["options"]) == (data, options)
    assert (result["version"], result["minor_version"]) == (4, ADVERTISED_MINOR)
    data, options = proposed()
    add_local_access(data, options)
    add_other(data, options)
    drop_app(data, options)
    result = _flow(hass).async_create_entry(title="Heating", data=data, options=options)
    assert result["options"]["targets"][_target(data)].get("local_plant") is True
    assert result["minor_version"] == KNOWN_MAX_MINOR
    data, options = proposed()
    add_other(data, options)
    result = _flow(hass).async_create_entry(title="Heating", data=data, options=options)
    assert (result["type"], result["reason"]) == ("abort", "configuration_changed")
    ignored = _flow(hass)
    ignored.context = {"source": "ignore"}
    result = ignored.async_create_entry(title="Local gateway", data={})
    assert (result["type"], result["data"]) == ("create_entry", {})


@pytest.mark.parametrize("with_open_web_api", [False, True])
async def test_oa_3_s10_renewed_sign_in_data_need_no_projection(
    hass, with_open_web_api
):
    """OA-3-S10: the one write around project_entry (auth_lifecycle.py,
    renewed sign-in data): it changes only the credentials of the app
    account, and project_entry would store exactly that patch."""
    entry, configuration = configured(hass)
    if with_open_web_api:
        management = ConfigurationManagement(hass, entry)
        before = management.current()
        data, options = before.to_data(), before.to_options()
        add_other(data, options, binding_enabled=False)
        management._save(data, options)
        assert entry.minor_version == KNOWN_MAX_MINOR
        configuration = EntryConfiguration(entry, legacy_cloud_connection_id(OWNER))
    snapshot = load_configuration(
        OWNER, dict(entry.data), dict(entry.options), minor_version=entry.minor_version
    )
    data = configuration.rotated_data(
        configuration.context(), configuration.tokens(), NEW
    )
    assert data is not None
    options = deepcopy(dict(entry.options))
    assert project_entry(
        snapshot, deepcopy(data), deepcopy(options), entry.minor_version
    ) == (
        data,
        options,
        entry.minor_version,
    )


# ------------------------------------------------------------- dark
async def test_oa_ux_18_while_switched_off_nothing_shows_the_open_web_api(
    hass, enable_custom_integrations, monkeypatch
):
    """OA-UX-18: the row switched off (B-101: offered since OA-ON, switching
    it dark must go): the first page of the setup is as before, the guide
    hidden, no step of the Open Web API is reached, no shown text names it,
    and nothing is sent."""
    calls: list[Any] = []

    async def spy(self, *args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        raise AssertionError("a request was sent")

    assert ACCESS_TYPES["open_web_api"].offered is True
    open_web_api_row(monkeypatch, offered=False)
    assert access_types.ACCESS_TYPES["open_web_api"].offered is False
    assert access_types.ACCESS_TYPES["open_web_api"].reserve_offered is False
    assert not guide.access_guide_shown()
    assert not any(guide.mode_offered(mode) for mode in guide.GUIDE_TARGET_MODES)
    with patch.object(aiohttp.ClientSession, "_request", spy):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": "user"}
        )
        assert result["menu_options"] == ["cloud", "cloud_local", "local_only"]
        flow = hass.config_entries.flow._progress[result["flow_id"]]
        for purpose in ("credential", "reauth"):
            assert flow.access_step("open_web_api", purpose) is None
        for language in ("en", "de"):
            texts = await async_get_translations(hass, language, "config", [DOMAIN])
            shown = {
                key: text
                for key, text in texts.items()
                if ".step.user." in key or ".step.local_only." in key
            }
            assert shown and not any("Open Web API" in text for text in shown.values())
        hass.config_entries.flow.async_abort(result["flow_id"])
    strings = json.loads((PACKAGE / "strings.json").read_text("utf-8"))
    naming = [
        key
        for key, value in _flat(strings)
        if "open web api" in value.lower() or "open_web_api" in key
    ]
    # Only the guide and the steps of the Open Web API name it (OA-GUIDE,
    # OA-UX1, OA-UX2: the kind menu of "Add cloud access", the outcome and
    # test pages of a key access, the kinds of the cloud change); none of
    # them is reached while the row is offered off (OA-UX2-S01).
    dark = (
        ".access_guide",
        ".cloud_kind.",
        ".open_web_api_",
        ".connection_add_cloud_kind.",
        ".result_open_web_api_",
        ".connection_test_ok_open_web_api.",
        ".connection_test_auth_open_web_api.",
        ".connection_test_not_listed_open_web_api.",
        ".cloud_change_kind.",
    )
    assert naming and all(any(part in key for part in dark) for key in naming)
    assert calls == []


def _flat(value: Any, prefix: str = "") -> list[tuple[str, str]]:
    if isinstance(value, dict):
        return [
            item
            for key, child in value.items()
            for item in _flat(child, f"{prefix}.{key}")
        ]
    return [(prefix, value)] if isinstance(value, str) else []


def test_oa_3_s11_the_test_only_row_needs_nothing_outside_the_registry():
    """OA-3-S11: frame of AK-43. The row ``dummy_cloud``, added to the
    registry with its credential check only, is checked, ranked, marked,
    raised to 4.3 and readable for the released versions like the Open
    Web API."""
    with registered():
        data, options = stored_entry("OL", DUMMY_CLOUD)
        snapshot = _load(data, options)
        target_id = _target(data)
        assert options["targets"][target_id]["local_plant"] is True
        assert required_minor(data, options) == KNOWN_MAX_MINOR
        assert plant_access(snapshot)[target_id].active_cloud == WEB
        assert keeps_local_plant(snapshot, WEB) and forgettable_adapter("dummy_cloud")
        assert legacy_readable(data, options, KNOWN_MAX_MINOR)
        broken = deepcopy(data)
        broken["connections"][WEB]["credentials"] = {"secret": ""}
        assert _error(lambda: _load(broken, options)) == "invalid_credentials"
        del options["connections"][WEB]["polling_profile"]
        assert _error(lambda: _load(data, options)) == "invalid_polling_profile"
    # Without its row it is a kind this version does not know: kept, unused.
    assert _error(lambda: _load(data, options)) is None
