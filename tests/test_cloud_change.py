"""The cloud change of one plant (package OA-7; plan 4.2, 4.5, 6.4).

``plan_cloud_change`` (pure) with G1-G4 and G6, the command
``async_cloud_change`` with the lock of the entry (M-52), G5, G8 and the
note ``cloud_change_no_values``, the module check of a join over
``/system/basicInfo`` (OA-U-18), the handover of the view to the plant
(OA-I-26, target_views) and the "what changes" page (OA-UX-14). The plant
is the synthetic AL plant of v0.9.6-beta.1 (gateway 000123); answers only
from the simulator of the Open Web API.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from types import MappingProxyType, SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.helpers import issue_registry as ir
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import cloud_change as command
from custom_components.bosch_buderus_heating import open_web_api_key_entry as entry_key
from custom_components.bosch_buderus_heating.access_commands import (
    CHECK_EXPIRED,
    MODULES_MATCH,
    MODULES_NO_MATCH,
    MODULES_UNKNOWN,
    NOT_LISTED,
    NOT_OFFERED,
    OLD_ACCESS_IN_USE,
    OTHER_SYSTEM,
    TARGET_OWNED,
    CloudChangeRequest,
    CloudCheck,
    NewAccess,
    plan_cloud_change,
)
from custom_components.bosch_buderus_heating.access_matrix import (
    GATEWAY_ICOM,
    GATEWAY_K21,
    GATEWAY_K30,
    GATEWAY_K40,
)
from custom_components.bosch_buderus_heating.cloud_change_notes import (
    BUDGET,
    CADENCE,
    CONTROLS_BLOCKED,
    CONTROLS_GAINED,
    CONTROLS_LIMITED,
    CONTROLS_WITHOUT_SOURCE,
    DEVICES_WITHOUT_ACCESS,
    FEATURES_RESTRICTED,
    GATEWAYS_UNSUPPORTED,
    OLD_ACCESS_UNUSED,
    RECORDINGS,
    SECTIONS,
    Control,
    PlantFacts,
    describe_change,
    describe_cloud_change,
)
from custom_components.bosch_buderus_heating.configuration import (
    ConfigurationError,
    ConfigurationSnapshot,
    load_configuration,
)
from custom_components.bosch_buderus_heating.configuration_management import (
    ConfigurationManagement,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.entry_locks import entry_lock
from custom_components.bosch_buderus_heating.gateway_exchange import module_fingerprint
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    REBUILD_LOCAL_READINGS,
)
from custom_components.bosch_buderus_heating.plant_access import plant_access
from custom_components.bosch_buderus_heating.poll_yield import PollYield
from custom_components.bosch_buderus_heating.request_gate import Purpose
from custom_components.bosch_buderus_heating.target_views import (
    LOCAL_READINGS_CHANGED,
    cloud_moves,
    local_changes,
    removed_handovers,
)
from custom_components.bosch_buderus_heating.unknown_access import (
    TWO_CLOUDS_ISSUE_PREFIX,
)
from tests.ha_test_helpers import MockConfigEntry, async_fire_time_changed
from tests.helpers.mode_harness import base_case, derive_entry
from tests.helpers.open_web_api_server import BASIC_INFO, DEFAULT_KEY
from tests.models.configuration_model import WEB, add_other
from tests.test_connection_runtime import settle
from tests.test_open_web_api_data_model import _both_clouds, _issues, _runtime

GATEWAY = "000123"
NEW_BINDING = "binding_web_000123"
NOW = 1000.0


def _stored(mode: str) -> dict[str, Any]:
    (base,) = base_case()["entries"]
    return derive_entry(base, mode)


def _snapshot(mode: str) -> ConfigurationSnapshot:
    stored = _stored(mode)
    return load_configuration(
        stored["entry_id"],
        stored["data"],
        stored["options"],
        minor_version=stored["minor_version"],
    )


def _target(snapshot: ConfigurationSnapshot) -> str:
    (target_id,) = snapshot.targets
    return target_id


def _kind(snapshot: ConfigurationSnapshot, kind: str) -> list[str]:
    return [key for key, item in snapshot.connections.items() if item.kind == kind]


def _web_access(snapshot: ConfigurationSnapshot) -> NewAccess:
    data, options = snapshot.to_data(), snapshot.to_options()
    add_other(data, options)
    return NewAccess(WEB, data["connections"][WEB], options["connections"][WEB])  # type: ignore[index]


def _check(**changes: Any) -> CloudCheck:
    return replace(CloudCheck(NOW - 10, True, GATEWAY_K40, MODULES_UNKNOWN), **changes)


def _to_web(snapshot: ConfigurationSnapshot, **changes: Any) -> CloudChangeRequest:
    return replace(
        CloudChangeRequest(
            _target(snapshot),
            "open_web_api",
            new_access=_web_access(snapshot),
            binding_id=NEW_BINDING,
            check=_check(),
            now=NOW,
        ),
        **changes,
    )


def _saved(before: ConfigurationSnapshot, request: CloudChangeRequest):
    """What _save stores for the change (with the projection, INV-20)."""
    from custom_components.bosch_buderus_heating.save_rules import checked_save

    change = plan_cloud_change(before, request)
    data = deepcopy(change.data)
    data["revision"] = before.revision + 1
    minor = change.minor_version or before.minor_version
    snapshot, _minor = checked_save(before, data, deepcopy(change.options), minor)
    return snapshot


# ------------------------------------------------------------ the command
def test_oa_t_06_the_plant_moves_to_the_open_web_api_in_one_save() -> None:
    """OA-T-06 (INV-20, INV-06, INV-17, M-02, M-32): AL -> OL removes every
    pointt binding of the plant, binds the new access of the Open Web API,
    keeps the local binding byte for byte, marks the plant local_plant (the
    projection of the save), keeps the app access (its sign-in stays until
    the user removes it) and raises the minor version for the new kind."""
    before = _snapshot("AL")
    assert before.minor_version < 3
    # The command asks for the minor of the new kind itself (the projection
    # of the save would raise it too).
    assert plan_cloud_change(before, _to_web(before)).minor_version == 3
    after = _saved(before, _to_web(before))
    adapters = sorted(item.adapter for item in after.bindings.values())
    assert adapters == ["k40_local", "open_web_api"]
    assert after.bindings[NEW_BINDING].connection_id == WEB
    local = next(k for k, b in before.bindings.items() if b.adapter == "k40_local")
    assert after.bindings[local] == before.bindings[local]
    target = _target(before)
    assert after.to_options()["targets"][target].get("local_plant") is True  # type: ignore[union-attr]
    assert _kind(after, "singlekey_cloud") == _kind(before, "singlekey_cloud")
    app = _kind(before, "singlekey_cloud")[0]
    assert after.connections[app] == before.connections[app]  # auth_epoch kept
    assert after.minor_version == 3
    access = plant_access(after)[target]
    assert access.active_cloud == NEW_BINDING and access.local == local
    assert not access.conflict


def test_oa_t_06_the_old_sign_in_goes_only_when_asked() -> None:
    """OA-T-06, INV-06: "switch and remove the old sign-in" removes the app
    access with the change; an access that still serves another binding is
    refused (the option is missing then, plan 6.4)."""
    before = _snapshot("AL")
    after = _saved(before, _to_web(before, remove_old_access=True))
    assert not _kind(after, "singlekey_cloud")
    data, options = before.to_data(), before.to_options()
    app = _kind(before, "singlekey_cloud")[0]
    # A second plant of the same app account (synthetic gateway 000999).
    other = deepcopy(
        next(b for b in data["bindings"].values() if b["adapter"] == "pointt")
    )  # type: ignore[union-attr]
    other["target_id"] = "target_other"
    other["locator"] = {"namespace": "pointt_gateway", "value": "000999"}
    data["bindings"]["binding_other"] = other  # type: ignore[index]
    data["targets"]["target_other"] = {  # type: ignore[index]
        "kind": "pointt_object",
        "identities": [
            {
                "namespace": "pointt_gateway",
                "value": "000999",
                "evidence": "authenticated_listing",
            }
        ],
    }
    options["bindings"]["binding_other"] = {"enabled": True}  # type: ignore[index]
    options["targets"]["target_other"] = {"read_order": ["binding_other"]}  # type: ignore[index]
    shared = load_configuration(before.owner_id, data, options, minor_version=2)
    assert shared.bindings["binding_other"].connection_id == app
    with pytest.raises(ConfigurationError, match=OLD_ACCESS_IN_USE):
        plan_cloud_change(
            shared,
            _to_web(before, remove_old_access=True, new_access=_web_access(before)),
        )


def test_oa_t_10_back_to_the_app_with_the_stored_access() -> None:
    """OA-T-10, OA-T-08 (M-22): OL -> AL binds the plant to the app again
    with a new binding (never the ID of the removed one: what was kept for
    it, for example its pause, does not pass over); the mark local_plant
    goes as in the released versions; the key of the Open Web API stays
    (INV-06). In two steps AL -> OL -> O the state between is OL (8.6)."""
    ol = _saved(_snapshot("AL"), _to_web(_snapshot("AL")))
    app = _kind(ol, "singlekey_cloud")[0]
    removed = set(_snapshot("AL").bindings) - set(ol.bindings)
    request = CloudChangeRequest(
        _target(ol),
        "singlekey_cloud",
        connection_id=app,
        binding_id="binding_app_new",
        check=_check(),
        now=NOW,
    )
    al = _saved(ol, request)
    assert "binding_app_new" in al.bindings and not removed & set(al.bindings)
    assert sorted(b.adapter for b in al.bindings.values()) == ["k40_local", "pointt"]
    assert "local_plant" not in al.to_options()["targets"][_target(al)]  # type: ignore[operator]
    assert _kind(al, "open_web_api") == [WEB]
    before = _snapshot("AL")
    with pytest.raises(ConfigurationError, match="binding_changed"):
        plan_cloud_change(before, _to_web(before, binding_id=next(iter(removed))))


def test_oa_7_s01_a_resting_binding_of_the_target_kind_is_used_again() -> None:
    """OA-7-S01 (hook OA-RES): a binding of the target kind the plant already
    has (resting with the role reserve) becomes the primary one; no second
    binding of that kind."""
    before = _snapshot("AL")
    data, options = before.to_data(), before.to_options()
    add_other(data, options, role="reserve")
    resting = load_configuration(before.owner_id, data, options, minor_version=3)
    after = _saved(
        resting,
        CloudChangeRequest(
            _target(resting),
            "open_web_api",
            connection_id=WEB,
            binding_id="unused",
            check=_check(),
            now=NOW,
        ),
    )
    assert "unused" not in after.bindings and WEB in after.bindings
    assert after.to_options()["bindings"][WEB] == {"enabled": True}  # type: ignore[index]
    assert plant_access(after)[_target(after)].active_cloud == WEB


@pytest.mark.parametrize(
    ("check", "held", "code"),
    [
        (_check(gateway_class=GATEWAY_K21), False, NOT_OFFERED),
        (_check(gateway_class=GATEWAY_ICOM), False, NOT_OFFERED),
        (_check(checked_at=NOW - 301), False, CHECK_EXPIRED),
        (None, False, CHECK_EXPIRED),
        (_check(listed=False), False, NOT_LISTED),
        (_check(modules=MODULES_NO_MATCH), False, OTHER_SYSTEM),
        (_check(), True, TARGET_OWNED),
    ],
    ids=["G1-K21", "G1-iCom", "G2-old", "G2-none", "G2-list", "G2-modules", "G3"],
)
def test_oa_7_s02_the_guards_refuse_before_anything_is_stored(
    check, held, code
) -> None:
    """OA-7-S02 (G1-G3): a gateway class without the target mode, a check
    older than 300 s or missing, a list without the gateway, other modules
    (NO_MATCH) and a gateway another entry holds refuse the change."""
    before = _snapshot("AL")
    with pytest.raises(ConfigurationError, match=code):
        plan_cloud_change(before, _to_web(before, check=check, held_elsewhere=held))


def test_oa_u_18_match_and_unknown_join_no_match_refuses() -> None:
    """OA-U-18 (G2, plan 4.5): the join of L -> OL with MATCH or UNKNOWN
    (no stored fingerprint, no usable modules) binds the plant with the
    evidence authenticated_listing like the app; NO_MATCH refuses."""
    before = _snapshot("L")
    for modules in (MODULES_MATCH, MODULES_UNKNOWN):
        after = _saved(before, _to_web(before, check=_check(modules=modules)))
        binding = after.bindings[NEW_BINDING].to_data()
        assert binding["link_evidence"] == {
            "basis": "authenticated_listing",
            "contract": None,
        }
        assert binding["locator"] == {"namespace": "pointt_gateway", "value": GATEWAY}
        assert after.to_options()["targets"][_target(after)]["local_plant"] is True  # type: ignore[index]
    with pytest.raises(ConfigurationError, match=OTHER_SYSTEM):
        plan_cloud_change(
            before, _to_web(before, check=_check(modules=MODULES_NO_MATCH))
        )


def test_oa_t_21_a_k30_plant_changes_only_between_a_and_o() -> None:
    """OA-T-21 (K30): A -> O -> A in a row; a K30 has no local mode, so
    the change of an AL plant with a K30 check is refused (G1)."""
    a = _snapshot("A")
    o = _saved(a, _to_web(a, check=_check(gateway_class=GATEWAY_K30)))
    assert sorted(b.adapter for b in o.bindings.values()) == ["open_web_api"]
    app = _kind(o, "singlekey_cloud")[0]
    back = _saved(
        o,
        CloudChangeRequest(
            _target(o),
            "singlekey_cloud",
            connection_id=app,
            binding_id="binding_app_2",
            check=_check(gateway_class=GATEWAY_K30),
            now=NOW,
        ),
    )
    assert sorted(b.adapter for b in back.bindings.values()) == ["pointt"]
    al = _snapshot("AL")
    with pytest.raises(ConfigurationError, match=NOT_OFFERED):
        plan_cloud_change(al, _to_web(al, check=_check(gateway_class=GATEWAY_K30)))


# ------------------------------------------------------- with Home Assistant
def _entry(hass, mode: str = "AL") -> MockConfigEntry:
    stored = _stored(mode)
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


async def _change(hass, entry, **kwargs: Any):
    management = ConfigurationManagement(hass, entry)
    before = management.current()
    edit = management.cloud_change_edit(_target(before))
    request = replace(_to_web(before), check=_check(checked_at=0.0))
    return await command.async_cloud_change(
        hass, management, edit, request, clock=lambda: 10.0, **kwargs
    )


@pytest.fixture
def no_watch():
    """The note of step 10 is checked in OA-7-S05; an entry that is not
    loaded never unloads its timer."""
    with patch.object(command, "watch_first_values"):
        yield


@pytest.mark.usefixtures("no_watch")
async def test_oa_7_s03_one_save_and_g4_g5(hass) -> None:
    """OA-7-S03 (INV-05, G4, G5): the command stores with exactly one
    async_update_entry; a change of the plant since the dialog began
    (CloudChangeEdit), a running token renewal and an open setup dialog of
    another cloud refuse it and store nothing."""
    entry = _entry(hass)
    management = ConfigurationManagement(hass, entry)
    before = management.current()
    edit = management.cloud_change_edit(_target(before))
    app = _kind(before, "singlekey_cloud")[0]
    management.set_polling_profile(management.edit(app), _profile(before, app))
    stale = management.current()
    with pytest.raises(ConfigurationError, match="configuration_changed"):
        await command.async_cloud_change(
            hass,
            management,
            edit,
            replace(_to_web(stale), check=_check(checked_at=0.0)),
            clock=lambda: 10.0,
        )
    assert management.current() == stale
    with (
        patch.object(command, "entry_refresh_in_progress", return_value=True),
        pytest.raises(ConfigurationError, match=command.REFRESH_RUNNING),
    ):
        await _change(hass, entry)
    with (
        patch.object(command, "other_cloud_setup_open", return_value=True),
        pytest.raises(ConfigurationError, match=command.SETUP_OPEN),
    ):
        await _change(hass, entry)
    assert management.current() == stale
    calls = []
    real = hass.config_entries.async_update_entry

    def counted(*args, **kwargs):
        calls.append(args)
        return real(*args, **kwargs)

    with patch.object(hass.config_entries, "async_update_entry", counted):
        after = await _change(hass, entry)
    assert len(calls) == 1 and after.revision == stale.revision + 1


def _profile(snapshot: ConfigurationSnapshot, connection_id: str):
    from custom_components.bosch_buderus_heating.const import PollingProfile

    current = snapshot.to_options()["connections"][connection_id].get("polling_profile")  # type: ignore[union-attr]
    return next(p for p in PollingProfile if p.value != current)


async def test_oa_u_12_d_the_cloud_change_ends_two_clouds_with_one_save(hass) -> None:
    """OA-U-12 (d): a plant with two active clouds (a released version, a
    backup; note two_cloud_accesses, not fixable) is resolved by the cloud
    change with one save: the binding of the chosen cloud is used again,
    the other goes, the conflict and its note end; nothing else changes."""
    data, options = _both_clouds()
    _entry, _harness, runtime = _runtime(hass, data, options)
    runtime.start()
    await settle(hass)
    try:
        management = runtime.management
        snapshot = management.current()
        (target,) = (
            key for key, access in plant_access(snapshot).items() if access.conflict
        )
        assert _issues(hass, TWO_CLOUDS_ISSUE_PREFIX)
        revision = snapshot.revision
        management.cloud_change(
            management.cloud_change_edit(target, WEB),
            CloudChangeRequest(
                target, "open_web_api", connection_id=WEB, check=_check(), now=NOW
            ),
        )
        await settle(hass)
        after = management.current()
        assert after.revision == revision + 1
        access = plant_access(after)[target]
        assert access.active_cloud == WEB and not access.conflict
        assert not any(
            binding.adapter == "pointt" and binding.target_id == target
            for binding in after.bindings.values()
        )
        assert _issues(hass, TWO_CLOUDS_ISSUE_PREFIX) == {}
        assert after.connections.keys() == snapshot.connections.keys()
    finally:
        await runtime.close()


@pytest.mark.usefixtures("no_watch")
async def test_oa_7_s04_g3_another_entry_holds_the_gateway(hass) -> None:
    """OA-7-S04 (G3, INV-15, OA-T1c-S26): a second entry with the same
    gateway makes the command refuse with cloud_target_owned."""
    entry = _entry(hass)
    other = _stored("L")
    MockConfigEntry(
        domain=DOMAIN,
        entry_id="other_entry",
        title="Other",
        version=4,
        minor_version=other["minor_version"],
        data=other["data"],
        options=other["options"],
    ).add_to_hass(hass)
    before = ConfigurationManagement(hass, entry).current()
    with pytest.raises(ConfigurationError, match=TARGET_OWNED):
        await _change(hass, entry)
    assert ConfigurationManagement(hass, entry).current() == before


@pytest.mark.usefixtures("no_watch")
async def test_oa_t_23_the_change_waits_for_a_write_and_shares_the_lock(hass) -> None:
    """OA-T-23 (G8, M-52): while a write holds the write lock of the plant's
    source, the change waits and stores nothing; after the write it stores
    once. While the local setup (or a key replacement) holds the lock of
    the entry, the change waits for it too. A write that does not end in
    time refuses the change (write_in_flight)."""
    entry = _entry(hass)
    management = ConfigurationManagement(hass, entry)
    before = management.current()
    writes = PollYield(asyncio.Lock())
    await writes.acquire_for_write(1)
    task = hass.async_create_task(
        _change(hass, entry, write_yields=lambda _s: [writes])
    )
    for _ in range(5):
        await asyncio.sleep(0)
    assert not task.done() and management.current() == before
    writes.release_write()
    after = await task
    assert after.revision == before.revision + 1
    assert not writes._lock.locked()
    # The lock of the entry (local setup, key replacement).
    lock = entry_lock(hass, entry.entry_id)
    await lock.acquire()
    stored = management.current()
    edit = management.cloud_change_edit(_target(stored))
    waiting = hass.async_create_task(
        command.async_cloud_change(
            hass,
            management,
            edit,
            CloudChangeRequest(_target(stored), None, now=10.0),
            clock=lambda: 10.0,
        )
    )
    for _ in range(5):
        await asyncio.sleep(0)
    assert not waiting.done() and management.current() == stored
    lock.release()
    resting = await waiting
    assert not [b for b in resting.bindings.values() if b.adapter == "open_web_api"]
    assert _kind(resting, "open_web_api") == [WEB]  # the key stays (INV-06)

    class Busy:
        async def acquire_for_write(self, seconds: float) -> None:
            raise TimeoutError

        def release_write(self) -> None:
            raise AssertionError("never taken")

    current = management.current()
    with pytest.raises(ConfigurationError, match=command.WRITE_IN_FLIGHT):
        await command.async_cloud_change(
            hass,
            management,
            management.cloud_change_edit(_target(current)),
            CloudChangeRequest(_target(current), None, now=10.0),
            write_yields=lambda _s: [Busy()],
        )
    assert management.current() == current


async def test_oa_7_s05_no_values_names_the_way_back(hass) -> None:
    """OA-7-S05 (plan 4.5 step 10): when the new cloud has published
    nothing by FIRST_VALUES_LIMIT, the note cloud_change_no_values (not
    fixable) is raised; with values it is not. Nothing is rolled back."""
    entry = _entry(hass)
    after = await _change(hass, entry)
    published: dict[str, object] = {}
    entry.runtime_data = SimpleNamespace(
        connections=SimpleNamespace(snapshot=after, source_data=published.get)
    )
    issue_id = f"{command.NO_VALUES_PREFIX}{entry.entry_id}_{_target(after)}"
    async_fire_time_changed(
        hass, dt_util.utcnow() + command.FIRST_VALUES_LIMIT + timedelta(seconds=1)
    )
    await hass.async_block_till_done()
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None and not issue.is_fixable
    assert issue.translation_key == "cloud_change_no_values"
    assert ConfigurationManagement(hass, entry).current() == after
    published[NEW_BINDING] = object()
    command.watch_first_values(hass, entry, _target(after))
    async_fire_time_changed(
        hass, dt_util.utcnow() + 2 * command.FIRST_VALUES_LIMIT + timedelta(seconds=2)
    )
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None


# ------------------------------------------------------------ OA-U-18 (G2)
@pytest.fixture
def basic_info(open_web_api):
    with patch.object(entry_key, "OPEN_WEB_API_BASE_URL", open_web_api.base_url):
        yield open_web_api


async def test_oa_u_18_the_join_reads_basic_info_alone(hass, basic_info) -> None:
    """OA-U-18 (plan 4.5 step 3, G2): the module check reads
    /system/basicInfo of the gateway once, alone (never in a bulk query)
    and with the purpose probe_user; the stored fingerprint of the same
    modules gives MATCH, none gives UNKNOWN, other modules NO_MATCH."""
    sim = basic_info
    gateway = sim.gateway.gateway_id
    modules = module_fingerprint(sim.gateway.documents[BASIC_INFO]["values"])
    assert modules
    decided: list[Purpose] = []
    real = entry_key.async_new_key_gate

    async def spy(hass):
        gate = await real(hass)
        admit = gate.admit

        def admitted(scope, path, method="GET", purpose=None, **kwargs):
            decided.append(purpose)
            return admit(scope, path, method, purpose, **kwargs)

        gate.admit = admitted  # type: ignore[method-assign]
        return gate

    with patch.object(entry_key, "async_new_key_gate", spy):
        found = [
            await entry_key.check_plant(hass, DEFAULT_KEY, gateway, stored)
            for stored in (modules, None, frozenset({"another system"}))
        ]
    assert found == [MODULES_MATCH, MODULES_UNKNOWN, MODULES_NO_MATCH]
    reads = [entry for entry in sim.journal if entry.gateway_id is not None]
    assert [entry.resource for entry in reads] == [BASIC_INFO] * 3
    assert all(not entry.paths for entry in reads)
    assert decided == [Purpose.PROBE_USER] * 3


# ------------------------------------------------- OA-I-26 (target views)
def test_oa_i_26_the_view_of_a_removed_binding_goes_to_the_plant() -> None:
    """OA-I-26 (plan 3.14, target_views): a move of the active cloud from a
    binding the change removes to another is a handover of its view; a move
    between two kept bindings is no removal."""
    before = plant_access(_snapshot("AL"))
    after = plant_access(_saved(_snapshot("AL"), _to_web(_snapshot("AL"))))
    moves = cloud_moves(before, after)
    ((_target_id, (old, new)),) = moves.items()
    assert new == NEW_BINDING
    assert removed_handovers(moves, {new}) == {old}
    assert removed_handovers(moves, {old, new}) == frozenset()
    assert cloud_moves(after, after) == {}


# ------------------------------------------------------------ OA-UX-14
FACTS = PlantFacts(
    controls=(
        Control(
            "number.hot_water_target",
            frozenset("AOL"),
            frozenset("AO"),
            limits=MappingProxyType({"O": "2 changes per 24 h"}),
        ),
        Control(
            "climate.circuit_1",
            frozenset("AOL"),
            frozenset("AO"),
            restrictions=MappingProxyType({"O": "setpoint_manual_only"}),
        ),
        Control("switch.program", frozenset("A"), frozenset("A")),
        Control("select.mode", frozenset("AOL"), frozenset("A")),
    ),
    app_only_devices=("wallbox",),
    quota_level="low",
)
G, B, R, LIM, NS, CAD, REC, DEV, OLD, BUD = (
    CONTROLS_GAINED,
    CONTROLS_BLOCKED,
    FEATURES_RESTRICTED,
    CONTROLS_LIMITED,
    CONTROLS_WITHOUT_SOURCE,
    CADENCE,
    RECORDINGS,
    DEVICES_WITHOUT_ACCESS,
    OLD_ACCESS_UNUSED,
    BUDGET,
)
# Plan 4.4, the 20 changes: the sections the page shows for FACTS.
PAGES: dict[tuple[str, str], set[str]] = {
    ("L", "AL"): {G, REC},
    ("L", "OL"): {G, R, LIM, REC, DEV, BUD},
    ("L", "A"): {G, REC},
    ("L", "O"): {G, R, LIM, CAD, REC, DEV, BUD},
    ("AL", "L"): {B, NS, OLD},
    ("AL", "OL"): {B, R, LIM, NS, REC, DEV, OLD, BUD},
    ("AL", "A"): set(),
    ("AL", "O"): {B, R, LIM, NS, CAD, REC, DEV, OLD, BUD},
    ("OL", "L"): {B, OLD},
    ("OL", "AL"): {G, REC, OLD},
    ("OL", "A"): {G, REC, OLD},
    ("OL", "O"): {R, LIM, CAD, DEV, BUD},
    ("A", "L"): {B, NS, OLD},
    ("A", "AL"): set(),
    ("A", "OL"): {B, R, LIM, NS, REC, DEV, OLD, BUD},
    ("A", "O"): {B, R, LIM, NS, CAD, REC, DEV, OLD, BUD},
    ("O", "L"): {B, CAD, OLD},
    ("O", "AL"): {G, CAD, REC, OLD},
    ("O", "OL"): {R, LIM, CAD, DEV, BUD},
    ("O", "A"): {G, CAD, REC, OLD},
}


def test_oa_7_s06_o_and_ol_ask_for_a_new_read_plan() -> None:
    """OA-7-S06 (Plan 3.9): the plant whose local access goes or comes while
    its cloud stays names its cloud binding; a cloud change names none; the
    reason is the one of managed_open_web_api."""
    assert LOCAL_READINGS_CHANGED == REBUILD_LOCAL_READINGS
    ol = plant_access(_saved(_snapshot("AL"), _to_web(_snapshot("AL"))))
    (target,) = ol
    alone = {target: replace(ol[target], local=None)}
    assert local_changes(ol, alone) == {NEW_BINDING}
    assert local_changes(alone, ol) == {NEW_BINDING}
    assert local_changes(ol, ol) == frozenset()
    al = plant_access(_snapshot("AL"))
    assert local_changes(al, ol) == frozenset()
    assert local_changes(al, alone) == frozenset()  # a new cloud plans anew


@pytest.mark.parametrize(("start", "end"), list(PAGES))
def test_oa_ux_14_each_change_shows_only_its_sections(start: str, end: str) -> None:
    """OA-UX-14 (plan 6.4, B-035, B-042): for each of the 20 changes the
    page has exactly the sections that apply, in the order of the page; a
    restriction (setpoint only in manual) and a write limit name their
    entity; a list keeps its count and at most five names."""
    notes = describe_change(start, end, FACTS)
    sections = [note.section for note in notes]
    assert set(sections) == PAGES[(start, end)]
    assert sections == [name for name in SECTIONS if name in sections]
    by_name = {note.section: note for note in notes}
    if R in by_name:
        assert by_name[R].detail == ("climate.circuit_1: setpoint_manual_only",)
    if LIM in by_name:
        assert by_name[LIM].detail == ("number.hot_water_target: 2 changes per 24 h",)


def test_oa_ux_14_lists_are_cut_and_the_plant_mode_is_read() -> None:
    """OA-UX-14: a list keeps its count and at most five names; an
    unsupported gateway and a plant served by another account (old access
    still serving) are named or left out; describe_cloud_change reads the
    mode of the plant from its plant access."""
    many = PlantFacts(
        controls=tuple(
            Control(f"switch.program_{n}", frozenset("A"), frozenset("A"))
            for n in range(7)
        ),
        old_access_serves_more=True,
        gateway_supported=False,
    )
    (gone, unsupported) = [
        n
        for n in describe_change("A", "O", many)
        if n.section in (NS, GATEWAYS_UNSUPPORTED)
    ]
    assert gone.count == 7 and len(gone.names) == 5
    assert unsupported.count == 1
    assert OLD not in {n.section for n in describe_change("A", "O", many)}
    snapshot = _snapshot("AL")
    assert describe_cloud_change(
        snapshot, _target(snapshot), "open_web_api", FACTS
    ) == (describe_change("AL", "OL", FACTS))
    assert describe_cloud_change(snapshot, "unknown", "open_web_api", FACTS) == ()
