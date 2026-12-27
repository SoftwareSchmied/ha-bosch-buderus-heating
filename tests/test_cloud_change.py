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
from custom_components.bosch_buderus_heating import write_service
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
    cloud_bindings,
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
from custom_components.bosch_buderus_heating.save_rules import (
    COMMAND_CODES,
    NO_ACCESS_LEFT,
    SAVE_RULE_CODES,
    refusal_reason,
)
from custom_components.bosch_buderus_heating.target_views import (
    LOCAL_READINGS_CHANGED,
    cloud_moves,
    local_changes,
    removed_handovers,
)
from custom_components.bosch_buderus_heating.unknown_access import (
    TWO_CLOUDS_ISSUE_PREFIX,
)
from custom_components.bosch_buderus_heating.write_service import (
    write_in_flight,
    write_lock,
)
from tests.ha_test_helpers import MockConfigEntry, async_fire_time_changed
from tests.helpers.mode_harness import base_case, derive_entry, mode_harness
from tests.helpers.open_web_api_server import BASIC_INFO, DEFAULT_KEY
from tests.models.configuration_model import WEB, add_other
from tests.test_connection_runtime import build, settle
from tests.test_open_web_api_data_model import _both_clouds, _issues, _runtime
from tests.test_open_web_api_writes import AWAY, owa_gateway, owa_plant, set_control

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


def test_oa_7_s02_the_check_lives_as_long_as_the_discovery_proof() -> None:
    """OA-7-S02 (G2, RV-OA-7 K6): a check of the join is valid exactly as long
    as a proof of the cloud discovery (one limit, two places)."""
    from custom_components.bosch_buderus_heating.access_commands import (
        CHECK_VALID_SECONDS,
    )
    from custom_components.bosch_buderus_heating.cloud_configuration import (
        DISCOVERY_VALID_SECONDS,
    )

    assert CHECK_VALID_SECONDS == DISCOVERY_VALID_SECONDS


def test_oa_7_s02_no_plant_is_left_without_any_access() -> None:
    """OA-7-S02 (G1, RV-OA-7 W2): the way to no cloud is refused for a plant
    without a local access (it would keep no access at all) with the code a
    dialog names (a code of the command, not of a save rule; translated, RV-OA-7
    K-R2-5); with its local access the plant goes to L."""
    assert NO_ACCESS_LEFT in COMMAND_CODES and NO_ACCESS_LEFT not in SAVE_RULE_CODES
    for mode in ("A", "O"):
        before = _snapshot(mode)
        request = CloudChangeRequest(_target(before), None)
        with pytest.raises(ConfigurationError, match=NO_ACCESS_LEFT):
            plan_cloud_change(before, request)
        assert refusal_reason(ConfigurationError(NO_ACCESS_LEFT)) == NO_ACCESS_LEFT
    before = _snapshot("AL")
    after = _saved(before, CloudChangeRequest(_target(before), None))
    access = plant_access(after)[_target(after)]
    assert access.active_cloud is None and access.local is not None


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
async def test_oa_7_s03_one_save_and_g4_g5(hass, enable_custom_integrations) -> None:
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


async def test_oa_u_12_d_the_cloud_change_ends_two_clouds_with_one_save(
    hass, enable_custom_integrations
) -> None:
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
async def test_oa_7_s04_g3_another_entry_holds_the_gateway(
    hass, enable_custom_integrations
) -> None:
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
async def test_oa_t_23_the_change_waits_for_a_write_and_shares_the_lock(
    hass, enable_custom_integrations
) -> None:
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


async def test_oa_7_s05_no_values_names_the_way_back(
    hass, enable_custom_integrations
) -> None:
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


async def test_oa_7_s05_a_later_change_ends_the_earlier_wait(
    hass, enable_custom_integrations
) -> None:
    """OA-7-S05 (RV-OA-7 K1, K2): a later change of the same plant (here to
    its local access alone) ends the note of the earlier change and its
    wait: the earlier wait raises nothing any more."""
    entry = _entry(hass)
    start = dt_util.utcnow()
    after = await _change(hass, entry)  # AL -> OL, waits for the first values
    target = _target(after)
    issue_id = f"{command.NO_VALUES_PREFIX}{entry.entry_id}_{target}"
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key="cloud_change_no_values",
    )
    async_fire_time_changed(hass, start + timedelta(minutes=50))
    await hass.async_block_till_done()
    management = ConfigurationManagement(hass, entry)
    alone = await command.async_cloud_change(
        hass,
        management,
        management.cloud_change_edit(target),
        CloudChangeRequest(target, None),
    )
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    entry.runtime_data = SimpleNamespace(
        connections=SimpleNamespace(snapshot=after, source_data={}.get)
    )
    # The wait of the first change would raise the note now (the snapshot it
    # sees still has the silent binding of the Open Web API): it was ended.
    async_fire_time_changed(hass, start + timedelta(minutes=61))
    await hass.async_block_till_done()
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert not cloud_bindings(alone, target)


async def test_oa_7_s05_the_unload_ends_the_wait_hooked_once_per_plant(
    hass, enable_custom_integrations
) -> None:
    """OA-7-S05 (RV-OA-7 K-R2-6): however often a plant changes, the entry
    ends its wait on unload with one hook per plant; the unload ends the wait
    and the first change after a new start hooks anew."""
    entry = _entry(hass)
    target = "plant"
    hooks: list[Any] = []
    with patch.object(entry, "async_on_unload", side_effect=hooks.append):
        for _ in range(3):
            command.watch_first_values(hass, entry, target)
        assert len(hooks) == 1
        hooks[0]()  # the unload of the entry
        assert (entry.entry_id, target) not in hass.data[command._WATCHES]
        command.watch_first_values(hass, entry, target)
        assert len(hooks) == 2
        hooks[1]()
    assert not hass.data[command._WATCHES]


@pytest.mark.usefixtures("no_watch")
async def test_oa_t_24_a_change_in_a_429_pause_leaves_the_pause_behind(
    hass, enable_custom_integrations
) -> None:
    """OA-T-24 (FR-04, NFR-ZU-02, M-22): the Open Web API access of a plant is
    in a 429 pause (access pause of its gate) when the plant changes back to
    the app: the pause stays with the Open Web API access (its key rests),
    the app access and its new binding carry none and serve at once."""
    from custom_components.bosch_buderus_heating.cloud_pauses import (
        GATE_SERVICE,
        cloud_pause_store,
        service_key,
    )

    class Pause:
        on_change = None
        restored = False

        def __init__(self, seconds: float) -> None:
            self.remaining = seconds

        def restore(self, remaining: float) -> None:
            self.remaining = remaining

    entry = _entry(hass)
    ol = await _change(hass, entry)
    pauses = cloud_pause_store(hass)
    await pauses.async_initialize()
    web = service_key((entry.entry_id, WEB), GATE_SERVICE)
    pauses.attach(web, Pause(600.0))
    app = _kind(ol, "singlekey_cloud")[0]
    management = ConfigurationManagement(hass, entry)
    al = await command.async_cloud_change(
        hass,
        management,
        management.cloud_change_edit(_target(ol), app),
        CloudChangeRequest(
            _target(ol),
            "singlekey_cloud",
            connection_id=app,
            binding_id="binding_app_after_pause",
            check=_check(checked_at=0.0),
        ),
        clock=lambda: 10.0,
    )
    assert pauses.diagnostics(web)["active"]
    assert WEB in al.connections
    for key in (
        (entry.entry_id, app),
        service_key((entry.entry_id, app), GATE_SERVICE),
    ):
        assert not pauses.diagnostics(key)["active"]
    access = plant_access(al)[_target(al)]
    assert access.active_cloud == "binding_app_after_pause"
    assert al.to_options()["bindings"]["binding_app_after_pause"] == {"enabled": True}  # type: ignore[index]


@pytest.mark.usefixtures("no_watch")
async def test_oa_t_06_the_removed_sign_in_is_forgotten(
    hass, enable_custom_integrations
) -> None:
    """OA-T-06, INV-06 (RV-OA-7 K2): "switch and remove the old sign-in"
    also forgets the sign-in of the removed access in the running entry;
    without it nothing is forgotten."""
    entry = _entry(hass)
    app = _kind(ConfigurationManagement(hass, entry).current(), "singlekey_cloud")[0]
    with patch.object(command, "forget_connection_auth") as forget:
        await _change(hass, entry)
        forget.assert_not_called()
    second = _entry(hass)
    with patch.object(command, "forget_connection_auth") as forget:
        management = ConfigurationManagement(hass, second)
        before = management.current()
        await command.async_cloud_change(
            hass,
            management,
            management.cloud_change_edit(_target(before)),
            replace(
                _to_web(before), check=_check(checked_at=0.0), remove_old_access=True
            ),
            clock=lambda: 10.0,
        )
        forget.assert_called_once_with(hass, second.entry_id, app)


@pytest.mark.usefixtures("no_watch")
async def test_oa_7_s03_g5_sees_the_open_dialog_of_another_cloud(
    hass, enable_custom_integrations
) -> None:
    """OA-7-S03 (G5 without a stand-in, RV-OA-7 K2): a live claim of another
    cloud dialog refuses the change, the dialog's own claim and an orphaned
    one do not."""
    from time import monotonic

    from custom_components.bosch_buderus_heating.cloud_configuration import (
        CLAIM,
        CLAIM_ORPHANED_SECONDS,
        CLAIMED_AT,
        other_cloud_setup_open,
    )

    entry = _entry(hass)
    live = {"flow_id": "other", "context": {CLAIM: True, CLAIMED_AT: monotonic()}}
    with patch.object(hass.config_entries.flow, "async_progress", return_value=[live]):
        assert other_cloud_setup_open(hass, "mine")
        assert not other_cloud_setup_open(hass, "other")
        with pytest.raises(ConfigurationError, match=command.SETUP_OPEN):
            await _change(hass, entry, flow_id="mine")
    old = {
        "flow_id": "other",
        "context": {CLAIM: True, CLAIMED_AT: monotonic() - CLAIM_ORPHANED_SECONDS - 1},
    }
    with patch.object(hass.config_entries.flow, "async_progress", return_value=[old]):
        assert not other_cloud_setup_open(hass, "mine")


# ------------------------------------------------------------ OA-U-18 (G2)
async def test_oa_t_23_g8_finds_the_write_lock_of_the_running_source(
    hass, enable_custom_integrations
) -> None:
    """OA-T-23 (G8 in the product path, RV-OA-7 W1): without given write
    locks the command finds the write lock of the plant's running cloud
    source through the runtime (plant_write_yields, until OA-6 brings
    write_lock(target)); a write that holds it longer than the limit refuses
    the change (write_in_flight) and nothing is stored; a write that ends
    lets the change store once."""
    entry, cloud, target, harness, runtime = build(hass)
    runtime.start()
    await settle(hass)
    try:
        management = runtime.management
        (key,) = cloud_bindings(management.current(), target)
        writes = PollYield(asyncio.Lock())
        harness.drivers[cloud][0].sources[key][-1].messages.put_nowait(
            SimpleNamespace(_poll_yield=writes)
        )
        await settle(hass)
        entry.runtime_data = SimpleNamespace(connections=runtime)
        assert command.plant_write_yields(entry, management.current(), target) == (
            writes,
        )
        await writes.acquire_for_write(1)
        before = management.current()
        request = CloudChangeRequest(target, None)
        with (
            patch.object(command, "WRITE_LOCK_TIMEOUT", timedelta(seconds=0.05)),
            pytest.raises(ConfigurationError, match=command.WRITE_IN_FLIGHT),
        ):
            await command.async_cloud_change(
                hass, management, management.cloud_change_edit(target), request
            )
        assert management.current() == before
        task = hass.async_create_task(
            command.async_cloud_change(
                hass, management, management.cloud_change_edit(target), request
            )
        )
        for _ in range(5):
            await asyncio.sleep(0)
        assert not task.done() and management.current() == before
        writes.release_write()
        after = await task
        assert after.revision == before.revision + 1
        assert not cloud_bindings(after, target)
        assert not writes._lock.locked()
    finally:
        await runtime.close()


@pytest.mark.usefixtures("socket_enabled")
async def test_oa_t_23_g8_finds_the_write_lock_of_the_real_coordinator(
    hass, enable_custom_integrations, hass_storage, tmp_path
) -> None:
    """OA-T-23 (G8, RV-OA-7 K-R2-4): in A the running app source of the plant
    is the real coordinator; plant_write_yields finds its write lock, the
    attribute _poll_yield (a PollYield) it reads by name until OA-6 brings
    write_lock(target): a renamed attribute would leave G8 without a lock."""
    async with mode_harness(
        hass, "A", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(60, step=60)
        assert harness.entry is not None
        snapshot = harness.management().current()
        (target,) = snapshot.targets
        (key,) = cloud_bindings(snapshot, target)
        source = harness.sources()[key]
        assert isinstance(source._poll_yield, PollYield)
        assert command.plant_write_yields(harness.entry, snapshot, target) == (
            source._poll_yield,
        )


def _held_put(gateway: Any) -> tuple[asyncio.Event, asyncio.Event]:
    """Every PUT of ``gateway`` waits until released (a write in flight)."""
    entered, release = asyncio.Event(), asyncio.Event()
    for name in ("put_resource_value", "put_resource_json", "put_resource_object"):
        method = getattr(gateway.client, name)
        send = method.side_effect

        async def held(*args: Any, _send: Any = send, **kwargs: Any) -> Any:
            entered.set()
            await release.wait()
            return await _send(*args, **kwargs)

        method.side_effect = held
    return entered, release


def _write_of_the_plant(hass, target: str) -> tuple[Any, Any]:
    """A coordinator of the Open Web API for the plant ``target`` (the
    write path of OA-6) and its gateway."""
    gateway = owa_gateway()
    plant = owa_plant(hass, gateway)
    plant._owa_source.binding = SimpleNamespace(target_id=target)
    return plant, gateway


@pytest.mark.usefixtures("no_watch")
async def test_oa_7_s07_g8_takes_the_write_lock_of_the_plant(
    hass, enable_custom_integrations
) -> None:
    """OA-7-S07 (G8, RV-OA-6 W5): a write of the Open Web API in flight holds
    the write lock of the plant (OA-6 write path); the change waits for it
    at most WRITE_LOCK_TIMEOUT, is refused with write_in_flight and stores
    nothing; the lock stays the write's. After the write the lock is free,
    the change stores once and gives the lock back."""
    entry = _entry(hass)
    management = ConfigurationManagement(hass, entry)
    before = management.current()
    target = _target(before)
    plant, gateway = _write_of_the_plant(hass, target)
    entered, release = _held_put(gateway)
    write = hass.async_create_task(set_control(plant, AWAY))
    await entered.wait()
    assert write_in_flight(hass, target)
    with (
        patch.object(write_service, "WRITE_LOCK_TIMEOUT", timedelta(seconds=0.05)),
        pytest.raises(Exception) as refused,
    ):
        await _change(hass, entry, write_yields=lambda _s: ())
    assert isinstance(refused.value, ConfigurationError), refused.value
    assert str(refused.value) == command.WRITE_IN_FLIGHT
    assert management.current() == before
    assert write_in_flight(hass, target) and not write.done()
    release.set()
    await write
    assert len(gateway.sent) == 1 and not write_in_flight(hass, target)
    after = await _change(hass, entry, write_yields=lambda _s: ())
    assert after.revision == before.revision + 1
    assert not write_in_flight(hass, target)


class _Recorded(PollYield):
    """The real write lock of a source; notes what each wait may last."""

    def __init__(self) -> None:
        super().__init__(asyncio.Lock())
        self.waits: list[tuple[float, float]] = []

    async def acquire_for_write(self, seconds: float) -> None:
        self.waits.append((asyncio.get_running_loop().time(), seconds))
        await super().acquire_for_write(seconds)


@pytest.mark.usefixtures("no_watch")
async def test_oa_7_s08_the_plant_lock_comes_first_within_one_limit(
    hass, enable_custom_integrations
) -> None:
    """OA-7-S08 (G8, RV-OA-6 W5): while the change waits for the write lock
    of the plant it holds no lock of a source (the order of the write path:
    plant, then source; else a write of the Open Web API that holds the
    plant lock and waits for its coordinator, and the app's writes and
    cycles, would wait behind it); once it holds the plant lock it waits for
    the source only for the rest of the one limit (WRITE_LOCK_TIMEOUT in
    all); after the save it gives every lock back."""
    entry = _entry(hass)
    management = ConfigurationManagement(hass, entry)
    before = management.current()
    target = _target(before)
    source = _Recorded()
    plant_lock = write_lock(hass, target)
    await plant_lock.acquire()
    change = hass.async_create_task(
        _change(hass, entry, write_yields=lambda _s: [source])
    )
    for _ in range(5):
        await asyncio.sleep(0)
    # The change waits for the plant lock since before this moment: its one
    # limit ends at the latest WRITE_LOCK_TIMEOUT after it.
    start = asyncio.get_running_loop().time()
    assert not change.done() and source.waits == []
    assert not source._lock.locked()
    # The app writes through its source meanwhile; the source is busy when
    # the plant lock comes free.
    await source.acquire_for_write(1)
    source.waits.clear()
    await asyncio.sleep(0.02)
    plant_lock.release()
    for _ in range(5):
        await asyncio.sleep(0)
    ((asked_at, seconds),) = source.waits
    limit = command.WRITE_LOCK_TIMEOUT.total_seconds()
    assert seconds <= start + limit - asked_at + 1e-6 < limit
    assert not change.done() and management.current() == before
    source.release_write()
    after = await change
    assert after.revision == before.revision + 1
    assert not write_in_flight(hass, target) and not source._lock.locked()


@pytest.mark.usefixtures("no_watch")
async def test_oa_7_s09_a_later_refusal_frees_the_plant_lock(
    hass, enable_custom_integrations
) -> None:
    """OA-7-S09 (G8, RV-OA-7-N W-N1, W-N2-1): a change refused after it took
    the write lock of the plant (its source still busy at the end of the
    limit; an open setup dialog of another cloud, G5), or cancelled while it
    waits for a source (the dialog closed, HA stops; the waits for the
    sources are the only awaits after the plant lock is taken), stores
    nothing and gives the plant lock and every source lock it took back at
    once: a write of the Open Web API of the same plant then gets the plant
    lock straight away and goes out."""
    entry = _entry(hass)
    management = ConfigurationManagement(hass, entry)
    before = management.current()
    target = _target(before)
    source = PollYield(asyncio.Lock())
    await source.acquire_for_write(1)  # the app writes through its source
    with (
        patch.object(command, "WRITE_LOCK_TIMEOUT", timedelta(seconds=0.05)),
        pytest.raises(Exception) as refused,
    ):
        await _change(hass, entry, write_yields=lambda _s: [source])
    assert isinstance(refused.value, ConfigurationError), refused.value
    assert str(refused.value) == command.WRITE_IN_FLIGHT
    assert not write_in_flight(hass, target)
    source.release_write()
    with (
        patch.object(command, "other_cloud_setup_open", return_value=True),
        pytest.raises(Exception) as refused,
    ):
        await _change(hass, entry, write_yields=lambda _s: [source])
    assert isinstance(refused.value, ConfigurationError), refused.value
    assert str(refused.value) == command.SETUP_OPEN
    assert not write_in_flight(hass, target) and not source._lock.locked()
    assert management.current() == before
    # Cancelled while it waits for its second source: the first one it holds.
    taken, busy = PollYield(asyncio.Lock()), PollYield(asyncio.Lock())
    await busy.acquire_for_write(1)  # the app writes through the second one
    change = hass.async_create_task(
        _change(hass, entry, write_yields=lambda _s: [taken, busy])
    )
    for _ in range(5):
        await asyncio.sleep(0)
    assert write_in_flight(hass, target) and taken._lock.locked()
    assert busy.writes_waiting == 1 and not change.done()
    change.cancel()
    with pytest.raises(asyncio.CancelledError):
        await change
    assert not write_in_flight(hass, target)
    assert not taken._lock.locked() and busy.writes_waiting == 0
    assert not entry_lock(hass, entry.entry_id).locked()
    busy.release_write()
    assert not busy._lock.locked() and management.current() == before
    plant, gateway = _write_of_the_plant(hass, target)
    with patch.object(write_service, "WRITE_LOCK_TIMEOUT", timedelta(seconds=0.05)):
        await set_control(plant, AWAY)
    assert len(gateway.sent) == 1 and not write_in_flight(hass, target)


@pytest.fixture
def basic_info(open_web_api):
    with patch.object(entry_key, "OPEN_WEB_API_BASE_URL", open_web_api.base_url):
        yield open_web_api


async def test_oa_u_18_the_join_reads_basic_info_alone(
    hass, enable_custom_integrations, basic_info
) -> None:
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
    ("OL", "O"): {CAD},
    ("A", "L"): {B, NS, OLD},
    ("A", "AL"): set(),
    ("A", "OL"): {B, R, LIM, NS, REC, DEV, OLD, BUD},
    ("A", "O"): {B, R, LIM, NS, CAD, REC, DEV, OLD, BUD},
    ("O", "L"): {B, CAD, OLD},
    ("O", "AL"): {G, CAD, REC, OLD},
    ("O", "OL"): {CAD},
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
