"""Hooks of R9 in the runtime: plant accesses worked out again, binding
states, the facets of an access and the order of new sign-ins (B-076).

Nothing of this changes what runs today: no rule reads ``PlantHealth``, no
access reports a binding state, level or permission, and only accesses of one
kind sign in again through Home Assistant.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
from types import MappingProxyType, SimpleNamespace
from unittest.mock import Mock, patch

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating import connection_runtime
from custom_components.bosch_buderus_heating.configuration import (
    CLOUD_KIND,
    LOCAL_KIND,
)
from custom_components.bosch_buderus_heating.connection_runtime import (
    REAUTH_WAITING_KEY,
    REAUTH_WAITING_PREFIX,
    ConnectionPhase,
    ConnectionRuntime,
)
from custom_components.bosch_buderus_heating.connection_status import access_facets
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.managed_entry import ManagedEntry
from custom_components.bosch_buderus_heating.plant_access import (
    NO_HEALTH,
    PlantHealth,
    plant_access,
)
from custom_components.bosch_buderus_heating.repair_scope import repair_id
from custom_components.bosch_buderus_heating.repairs import (
    REPAIR_SPECS,
    RepairContext,
    WaitingReauthRepairFlow,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_configuration import OWNER
from tests.test_plant_access import _add_local, _entry, _runtime, _second_cloud

HEALTH = PlantHealth(phases=MappingProxyType({"cloud": "auth_required"}))


def _plain() -> tuple[ConnectionRuntime, str, str]:
    data, options, cloud = _entry()
    runtime = _runtime(data, options)
    runtime.plant_accesses()
    return runtime, cloud, next(iter(data["targets"]))


# ------------------------------------------------ plant accesses (hook R9)


def test_r9_s07_health_is_a_key_of_the_cache_of_plant_accesses() -> None:
    """R9-S07: the same health keeps the cached answer; new runtime facts
    work the plants out again (the generation of the health is in the key),
    and plant_access gets them."""
    runtime, _cloud, _target = _plain()
    runtime.plant_accesses()
    seen: list[PlantHealth] = []

    def counting(*args, **kwargs):
        seen.append(kwargs.get("health", NO_HEALTH))
        return plant_access(*args, **kwargs)

    with patch.object(connection_runtime, "plant_access", counting):
        runtime.plant_accesses()
        assert runtime.reevaluate("any") is False
        assert seen == []
        runtime.reevaluate("any", NO_HEALTH)
        assert seen == []
        runtime.reevaluate("any", HEALTH)
        assert seen == [HEALTH]
        runtime.plant_accesses()
        assert seen == [HEALTH]


def test_r9_s08_health_alone_changes_no_answer_today() -> None:
    """R9-S08: health only from static facts: plant_access reads no runtime
    fact, so new facts give the same answer and the same epoch."""
    runtime, _cloud, target = _plain()
    before = runtime.plant_access(target)
    epoch = runtime.arbiter_epoch
    assert runtime.reevaluate(target, HEALTH) is False
    assert runtime.plant_access(target) == before
    assert runtime.arbiter_epoch == epoch


@pytest.mark.parametrize(
    ("field", "counts"),
    [
        ("active_cloud", True),
        ("local", True),
        ("view_mode", True),
        ("reason", False),
        ("conflict", False),
        ("cloud_state", False),
        ("keep_descriptions", False),
    ],
)
def test_r9_s09_only_cloud_local_and_view_mode_count_the_epoch(
    field: str, counts: bool
) -> None:
    """R9-S09: arbiter_epoch + 1 only when the active cloud, the local binding
    or the view mode of a plant changes, also without a new snapshot."""
    runtime, _cloud, target = _plain()
    changed = {
        "active_cloud": "other-binding",
        "local": "local-binding",
        "view_mode": "local_plant",
        "reason": "two_cloud_accesses",
        "conflict": True,
        "cloud_state": "off",
        "keep_descriptions": frozenset({"gateway-z"}),
    }[field]
    epoch = runtime.arbiter_epoch

    def answer(*args, **kwargs):
        accesses = dict(plant_access(*args, **kwargs))
        accesses[target] = replace(accesses[target], **{field: changed})
        return MappingProxyType(accesses)

    with patch.object(connection_runtime, "plant_access", answer):
        assert runtime.reevaluate(target, HEALTH) is counts
    assert runtime.arbiter_epoch == epoch + int(counts)


def test_r9_s10_reevaluate_follows_only_the_changed_plant_and_saves_nothing() -> None:
    """R9-S10: after a changed active cloud only the runs of the bindings of
    that plant follow, the views are handed over, listeners hear of it and
    nothing is stored."""
    data, options, cloud = _entry(gateways=("000123", "gateway-b"))
    first, second = list(data["targets"])
    # A local access of the other plant only: its run does not follow.
    _add_local(data, options, second, "gateway-b", "k40", 0)
    runtime = _runtime(data, options)
    saved = deepcopy((data, options))
    synchronized: list[str] = []
    for key in (cloud, "local-0", "other"):
        runtime._runs[key] = SimpleNamespace(identifier=key, connected=True)
    runtime._synchronize_sources = lambda run: synchronized.append(run.identifier)
    handed: list[object] = []
    runtime._hand_over_views = handed.append
    heard: list[bool] = []
    runtime.subscribe(lambda: heard.append(True))
    runtime.plant_accesses()

    def answer(*args, **kwargs):
        accesses = dict(plant_access(*args, **kwargs))
        accesses[first] = replace(accesses[first], active_cloud=None)
        return MappingProxyType(accesses)

    with patch.object(connection_runtime, "plant_access", answer):
        assert runtime.reevaluate(first, HEALTH)
    assert synchronized == [cloud]
    assert len(handed) == 1 and heard
    assert runtime.plant_access(first).active_cloud is None
    assert runtime.plant_access(second).active_cloud is not None
    assert (data, options) == saved


def test_r9_s11_a_closed_runtime_works_nothing_out_again() -> None:
    """R9-S11: reevaluate after close does nothing."""
    runtime, _cloud, target = _plain()
    runtime._closed = True
    assert runtime.reevaluate(target, HEALTH) is False


# --------------------------------------------- binding states and facets


def test_r9_s12_a_binding_state_stays_with_its_binding() -> None:
    """R9-S12 (INV-35): a reported state changes only its own binding; "ok"
    again forgets it; listeners hear each change once; an unknown value is
    refused, an unknown binding ignored."""
    data, options, _cloud = _entry(gateways=("000123", "gateway-b"))
    runtime = _runtime(data, options)
    one, other = list(data["bindings"])[:2]
    heard: list[bool] = []
    runtime.subscribe(lambda: heard.append(True))
    assert runtime.binding_state(one) == "ok"
    runtime.note_binding_state(one, "gateway_offline")
    runtime.note_binding_state(one, "gateway_offline")
    assert runtime.binding_state(one) == "gateway_offline"
    assert runtime.binding_state(other) == "ok"
    assert len(heard) == 1
    runtime.note_binding_state("unknown-binding", "access_denied")
    assert "unknown-binding" not in runtime._binding_states
    with pytest.raises(ValueError):
        runtime.note_binding_state(one, "broken")  # type: ignore[arg-type]
    runtime.note_binding_state(one, "ok")
    assert runtime._binding_states == {} and len(heard) == 2


def test_r9_s13_the_facets_of_an_access() -> None:
    """R9-S13: an access shows its phase, the state of each of its bindings,
    and level and permission only when its driver keeps known values."""
    data, options, cloud = _entry(gateways=("000123", "gateway-b"))
    runtime = _runtime(data, options)
    one, other = [
        key for key, item in data["bindings"].items() if item["connection_id"] == cloud
    ][:2]
    runtime.note_binding_state(one, "gateway_unsupported")
    facets = access_facets(runtime, cloud)
    assert facets is not None
    assert facets.phase == "stopped"
    assert dict(facets.binding_states)[one] == "gateway_unsupported"
    assert dict(facets.binding_states)[other] == "ok"
    assert facets.level is None and facets.permission is None
    for level, permission, expected in (
        ("low", "read_only", ("low", "read_only")),
        ("empty", "admin", (None, None)),
    ):
        driver = SimpleNamespace(quota_level=level, permission=permission)
        with patch.object(runtime, "connection_driver", lambda key, d=driver: d):
            found = access_facets(runtime, cloud)
        assert found is not None and (found.level, found.permission) == expected
    assert access_facets(runtime, "unknown-access") is None
    assert access_facets(None, cloud) is None


# ---------------------------------------- B-076: the order of new sign-ins


def _mixed(hass, *, local_first: bool = False):
    """An app account and a local access of the same plant, both waiting for a
    new sign-in; the registry is patched so both kinds sign in again."""
    data, options, cloud = _entry()
    target = next(iter(data["targets"]))
    _add_local(data, options, target, "000123", "k40", 0)
    if local_first:
        data["connections"] = {
            "local-0": data["connections"]["local-0"],
            cloud: data["connections"][cloud],
        }
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=OWNER,
        title="Synthetic home",
        version=4,
        minor_version=2,
        data=data,
        options=options,
    )
    entry.add_to_hass(hass)
    runtime = ConnectionRuntime(
        hass, entry, {CLOUD_KIND: object(), LOCAL_KIND: object()}
    )
    for key in (cloud, "local-0"):
        runtime._connection_phases[key] = ConnectionPhase.AUTH_REQUIRED
    return entry, runtime, cloud


def _waiting(hass) -> dict[str, dict]:
    registry = ir.async_get(hass)
    return {
        issue_id: issue.data or {}
        for (domain, issue_id), issue in registry.issues.items()
        if domain == DOMAIN and issue_id.startswith(REAUTH_WAITING_PREFIX)
    }


async def test_r9_s14_one_kind_keeps_the_stored_order_and_raises_no_note(hass) -> None:
    """R9-S14 (B-076): with accesses of one kind waiting (two app accounts),
    the first in stored order signs in, as before, even when the other serves
    the plant, and no note is raised."""
    data, options, cloud = _entry()
    _second_cloud(data, options, cloud, adapter="pointt")
    data["connections"] = {
        "second": data["connections"]["second"],
        cloud: data["connections"][cloud],
    }
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=OWNER,
        version=4,
        minor_version=2,
        data=data,
        options=options,
    )
    entry.add_to_hass(hass)
    runtime = ConnectionRuntime(
        hass, entry, {CLOUD_KIND: object(), LOCAL_KIND: object()}
    )
    for key in (cloud, "second"):
        runtime._connection_phases[key] = ConnectionPhase.AUTH_REQUIRED
    assert runtime.next_reauthentication(in_progress=False) == "second"
    assert _waiting(hass) == {}


async def test_r9_s15_the_app_serving_the_plant_signs_in_first(hass) -> None:
    """R9-S15 (B-076, reauth order by role): with two kinds waiting, the
    access serving the active cloud of the heating plant comes first, even
    when stored later; the waiting one gets a fixable note."""
    entry, runtime, cloud = _mixed(hass, local_first=True)
    with patch.object(connection_runtime, "reauthenticates", lambda kind: True):
        assert runtime.next_reauthentication(in_progress=False) == cloud
    issue_id = repair_id(REAUTH_WAITING_PREFIX, entry, "local-0")
    assert _waiting(hass) == {
        issue_id: {"entry_id": entry.entry_id, "connection_id": "local-0"}
    }
    issue = ir.async_get(hass).async_get_issue(DOMAIN, issue_id)
    assert issue is not None and issue.is_fixable
    assert issue.translation_key == REAUTH_WAITING_KEY


async def test_r9_s16_after_an_abort_the_waiting_access_signs_in(hass) -> None:
    """R9-S16 (B-076): when the open dialog ends without a new sign-in, the
    waiting access starts next and the note moves to the other one; when
    one kind remains, the order and the notes end."""
    entry, runtime, cloud = _mixed(hass)
    with patch.object(connection_runtime, "reauthenticates", lambda kind: True):
        assert runtime.next_reauthentication(in_progress=False) == cloud
        assert runtime.next_reauthentication(in_progress=True) is None
        assert set(_waiting(hass)) == {
            repair_id(REAUTH_WAITING_PREFIX, entry, "local-0")
        }
        assert runtime.next_reauthentication(in_progress=False) == "local-0"
        assert set(_waiting(hass)) == {repair_id(REAUTH_WAITING_PREFIX, entry, cloud)}
        # Declined again: the order turns round.
        assert runtime.next_reauthentication(in_progress=False) == cloud
        runtime._connection_phases["local-0"] = ConnectionPhase.READY
        runtime._notify()
    assert _waiting(hass) == {}
    assert runtime._reauth_declined == {} and runtime._reauth_offered is None


async def test_r9_s17_the_note_signs_in_to_the_waiting_access(hass) -> None:
    """R9-S17 (B-076): the fix flow of the note ends the open sign-in and
    starts the one of the waiting access; that access stays first until its
    own dialog was open."""
    entry, runtime, cloud = _mixed(hass)
    with patch.object(connection_runtime, "reauthenticates", lambda kind: True):
        runtime.next_reauthentication(in_progress=False)
        issue_id = repair_id(REAUTH_WAITING_PREFIX, entry, "local-0")
        owner = ManagedEntry.__new__(ManagedEntry)
        owner.connections = runtime
        entry.runtime_data = owner
        spec = REPAIR_SPECS[REAUTH_WAITING_PREFIX]
        context = RepairContext(
            hass,
            issue_id,
            {"entry_id": entry.entry_id, "connection_id": "local-0"},
            entry.entry_id,
            entry,
        )
        assert spec.fits(context) and spec.flow is not None
        flow = spec.flow(context)
        assert isinstance(flow, WaitingReauthRepairFlow)
        flow.hass = hass
        assert (await flow.async_step_init())["step_id"] == "confirm"
        aborted: list[str] = []
        with (
            patch.object(
                entry,
                "async_get_active_flows",
                lambda hass, sources: iter([{"flow_id": "open"}]),
            ),
            patch.object(
                hass.config_entries.flow,
                "async_abort",
                lambda flow_id: aborted.append(flow_id),
            ),
            patch.object(entry, "async_start_reauth") as start,
        ):
            result = await flow.async_step_confirm({})
        assert result["type"] == "create_entry" and aborted == ["open"]
        assert start.call_args.kwargs["context"] == {"connection_id": "local-0"}
        # Before its dialog shows, the chosen access is still first.
        assert runtime.next_reauthentication(in_progress=False) == "local-0"
        runtime.next_reauthentication(in_progress=True)
        assert runtime._reauth_preferred is None
        assert set(_waiting(hass)) == {repair_id(REAUTH_WAITING_PREFIX, entry, cloud)}


async def test_r9_s18_the_note_of_an_access_that_no_longer_waits(hass) -> None:
    """R9-S18 (B-076): the fix flow of an access that signed in meanwhile ends
    without starting anything."""
    entry, runtime, _cloud = _mixed(hass)
    owner = ManagedEntry.__new__(ManagedEntry)
    owner.connections = runtime
    entry.runtime_data = owner
    runtime._connection_phases["local-0"] = ConnectionPhase.READY
    flow = WaitingReauthRepairFlow(entry.entry_id, "local-0")
    flow.hass = hass
    with patch.object(entry, "async_start_reauth") as start:
        result = await flow.async_step_init()
    assert result["type"] == "abort" and result["reason"] == "not_waiting"
    assert not start.called
    assert runtime.prefer_reauthentication("local-0") is False


async def test_r9_s19_the_owner_starts_what_the_runtime_orders(hass) -> None:
    """R9-S19 (B-076): with two kinds waiting the owner of the entry starts
    the sign-in the runtime names; with an open dialog none."""
    _entry, runtime, cloud = _mixed(hass, local_first=True)
    for open_flows, expected in (([], [cloud]), ([{"flow_id": "x"}], [])):
        owner = ManagedEntry.__new__(ManagedEntry)
        owner.hass = hass
        owner._closed = False
        owner.entry = Mock()
        owner.entry.async_get_active_flows.return_value = iter(open_flows)
        owner.connections = runtime
        with (
            patch.object(connection_runtime, "reauthenticates", lambda kind: True),
            patch(
                "custom_components.bosch_buderus_heating.managed_entry.reauthenticates",
                lambda kind: True,
            ),
        ):
            owner.schedule_reauthentication()
        calls = owner.entry.async_start_reauth.call_args_list
        assert [call.kwargs["context"]["connection_id"] for call in calls] == expected
