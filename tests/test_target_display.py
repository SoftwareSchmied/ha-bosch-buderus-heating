"""CH-05, OA-I-26, OA-T-29 and the R7 hooks: what a plant shows (Plan 3.14).

``display_for(target)`` answers per plant what its entities show: the data
its active cloud binding published, else a view kept for a cloud binding of
the plant (the previous binding's view handed to the plant), else the plant's
view from its local readings, else nothing. CH-05 holds it to the views of
today: for the recorded entries of CH-01
(tests/fixtures/characterization/plant_access_ch01.json) with random runtime
states, recorded with the code before ``display_for``
(tests/fixtures/characterization/target_display_ch05.json), the view and the
entities the state listener reports unavailable stay the same.
"""

from __future__ import annotations

import asyncio
import json
import random
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest
from hypothesis import given
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.access_commands import (
    CloudChangeRequest,
    CloudCheck,
)
from custom_components.bosch_buderus_heating.access_matrix import GATEWAY_K40
from custom_components.bosch_buderus_heating.configuration import (
    ConfigurationError,
    load_configuration,
)
from custom_components.bosch_buderus_heating.connection_inventory import (
    ConnectionInventory,
    RetainedEntity,
)
from custom_components.bosch_buderus_heating.connection_runtime import (
    ConnectionPhase,
    ConnectionRuntime,
    DisplayRank,
    SourceFailure,
    SourceMode,
    TargetDisplay,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.managed_entry import ManagedEntry
from custom_components.bosch_buderus_heating.managed_pointt import (
    ManagedPointTCoordinator,
    PointTSource,
)
from custom_components.bosch_buderus_heating.plant_access import resting_bindings
from custom_components.bosch_buderus_heating.pointt.exceptions import RateLimited
from custom_components.bosch_buderus_heating.target_views import (
    LOCAL_READINGS_CHANGED,
)
from tests.test_configuration import OWNER
from tests.test_connection_runtime import Driver, Harness, Source, build, settle
from tests.test_local_backed import (
    ReadingBackend,
    local_values,
    publish_local,
    started,
    state,
)
from tests.test_managed_pointt import eventually, running
from tests.test_plant_access import RECORDED as CH01_RECORDED
from tests.test_plant_access import _runtime, _second_cloud, random_configuration
from tests.test_source_isolation import paired_target

ROOT = Path(__file__).resolve().parents[1]
CH05_RECORDED = (
    ROOT / "tests" / "fixtures" / "characterization" / ("target_display_ch05.json")
)
# The adapters whose sources publish entities (and record them) today.
_RECORDING = ("pointt", "bacon")
_LOCAL = "k40_local"


class _View:
    """A published or kept view: only what the runtime asks of it."""

    def __init__(self, label: str, *, local: bool) -> None:
        self.label = label
        self._local = local

    def retain_for_local(self) -> bool:
        return self._local


def _state(runtime: ConnectionRuntime, rng: random.Random) -> dict[str, Any]:
    """Give the never-started runtime a random state of today: published
    data, views kept for local readings (or not worth keeping), the views of
    plants shown alone and published local readings. Returns the labels."""
    published: dict[str, _View] = {}
    count = 0

    def view(local: bool) -> _View:
        nonlocal count
        count += 1
        return _View(f"view-{count}", local=local)

    for key, binding in runtime.snapshot.bindings.items():
        if binding.adapter == _LOCAL:
            if rng.random() < 0.5:
                published[key] = view(True)
            continue
        if binding.adapter not in _RECORDING:
            continue  # an adapter of a later version: never runs today
        draw = rng.random()
        if draw < 0.35:
            published[key] = view(rng.random() < 0.7)
        elif draw < 0.7:
            runtime._retained[key] = (view(rng.random() < 0.7), object())
    for target_id in runtime.target_view_gateways():
        if rng.random() < 0.6:
            runtime._target_views[target_id] = view(True)
    runtime.source_data = published.get  # type: ignore[method-assign]
    runtime.source_phase = lambda key: (  # type: ignore[method-assign]
        ConnectionPhase.READY if key in published else ConnectionPhase.STOPPED
    )

    def label(data: object) -> str | None:
        return data.label if isinstance(data, _View) else None

    return {
        target_id: {
            "bindings": {
                key: {
                    "source": label(runtime.source_data(key)),
                    "display": label(runtime.display_data(key)),
                }
                for key, binding in runtime.snapshot.bindings.items()
                if binding.target_id == target_id
            },
            "target_view": label(runtime.target_views().get(target_id)),
        }
        for target_id in runtime.snapshot.targets
    }


def _items(runtime: ConnectionRuntime, *, local: bool = False) -> list[SimpleNamespace]:
    """One recorded entity per binding that records entities, and one of a
    removed binding for each plant whose cloud binding is gone. With
    ``local``, also one per local binding and one of a removed local
    binding per plant (the recording of CH-05 has none)."""
    items = []
    if local:
        for target_id in runtime.snapshot.targets:
            items.append(
                SimpleNamespace(
                    platform="sensor",
                    unique_id=f"gone-local-{target_id}:value",
                    target_id=target_id,
                    binding_id=f"gone-local-{target_id}",
                    adapter=_LOCAL,
                )
            )
        for key, binding in runtime.snapshot.bindings.items():
            if binding.adapter == _LOCAL:
                items.append(
                    SimpleNamespace(
                        platform="sensor",
                        unique_id=f"{key}:local",
                        target_id=binding.target_id,
                        binding_id=key,
                        adapter=_LOCAL,
                    )
                )
    for key, binding in runtime.snapshot.bindings.items():
        if binding.adapter in _RECORDING:
            items.append(
                SimpleNamespace(
                    platform="sensor",
                    unique_id=f"{key}:value",
                    target_id=binding.target_id,
                    binding_id=key,
                    adapter=binding.adapter,
                )
            )
    for target_id in runtime.snapshot.targets:
        if not any(
            binding.target_id == target_id and binding.adapter in _RECORDING
            for binding in runtime.snapshot.bindings.values()
        ):
            items.append(
                SimpleNamespace(
                    platform="sensor",
                    unique_id=f"gone-{target_id}:value",
                    target_id=target_id,
                    binding_id=f"gone-{target_id}",
                    adapter="pointt",
                )
            )
    return items


class _Inventory:
    """The entity inventory as the state listener uses it."""

    def __init__(self, items: list[SimpleNamespace]) -> None:
        self.entities = tuple(items)
        self.restored: list[str] = []

    def restore_unavailable(
        self, *, records: set[tuple[str, str]] | None = None
    ) -> None:
        self.restored.extend(
            item.unique_id
            for item in self.entities
            if records is None or (item.platform, item.unique_id) in records
        )


def _restored(runtime: ConnectionRuntime, *, local: bool = False) -> list[str]:
    """The entities the state listener reports unavailable at its first call."""
    inventory = _Inventory(_items(runtime, local=local))
    owner = SimpleNamespace(
        connections=runtime,
        inventory=inventory,
        _unavailable=set(),
        _sync_setup_issue=lambda: None,
        _sync_not_found_issues=lambda: None,
        schedule_reauthentication=lambda: None,
        _keep_templates=lambda: None,
    )
    ManagedEntry._state_changed(owner)  # type: ignore[arg-type]
    return sorted(inventory.restored)


def observe(case: dict[str, Any], seed: int) -> dict[str, Any]:
    """The views and the unavailable entities of one recorded entry in the
    random runtime state of ``seed``."""
    runtime = _runtime(deepcopy_json(case["data"]), deepcopy_json(case["options"]))
    targets = _state(runtime, random.Random(seed))
    return {"targets": targets, "restored": _restored(runtime)}


def deepcopy_json(value: Any) -> Any:
    return json.loads(json.dumps(value))


def record(seeds: int = 3) -> dict[str, Any]:
    """Record CH-05 with the code at hand (run once before display_for)."""
    cases = json.loads(CH01_RECORDED.read_text("utf-8"))["cases"]
    return {
        "about": "CH-05: views and unavailable entities per CH-01 entry and seed",
        "cases": [
            {"case": index, "seed": seed, "expected": observe(case, seed)}
            for index, case in enumerate(cases)
            for seed in range(seeds)
        ],
    }


# ------------------------------------------------------------------- CH-05


def _expected_display(
    runtime: ConnectionRuntime, recorded: dict[str, Any], target_id: str
) -> tuple[DisplayRank, str | None, str] | None:
    """What the plant shows by the recorded views of today: published data
    of its cloud bindings (the active one first), else a kept view, else the
    view of the plant shown alone. Local bindings never count."""
    access = runtime.plant_access(target_id)
    local = {
        key
        for key, binding in runtime.snapshot.bindings.items()
        if binding.adapter == _LOCAL
    }
    bindings = sorted(
        (key for key in recorded["bindings"] if key not in local),
        key=lambda key: key != access.active_cloud,
    )
    for key in bindings:
        if (label := recorded["bindings"][key]["source"]) is not None:
            return DisplayRank.CLOUD, key, label
    for key in bindings:
        if (label := recorded["bindings"][key]["display"]) is not None:
            return DisplayRank.RETAINED, key, label
    if (label := recorded["target_view"]) is not None:
        return DisplayRank.LOCAL, None, label
    return None


def _shown(display: TargetDisplay | None) -> tuple[DisplayRank, str | None, str] | None:
    if display is None:
        return None
    assert isinstance(display.data, _View)
    return display.rank, display.binding_id, display.data.label


def test_ch05_recorded_views_are_shown_through_display_for() -> None:
    """CH-05: for every recorded entry and runtime state of today, the state
    listener reports the same entities unavailable (now per plant), and
    display_for shows the view of today: the cloud data, else the kept view,
    else the view of the plant shown alone."""
    cases = json.loads(CH01_RECORDED.read_text("utf-8"))["cases"]
    recorded = json.loads(CH05_RECORDED.read_text("utf-8"))["cases"]
    assert len(recorded) >= 300
    ranks: set[DisplayRank | None] = set()
    for item in recorded:
        case = cases[item["case"]]
        runtime = _runtime(deepcopy_json(case["data"]), deepcopy_json(case["options"]))
        targets = _state(runtime, random.Random(item["seed"]))
        assert targets == item["expected"]["targets"]
        assert _restored(runtime) == item["expected"]["restored"]
        for target_id, views in targets.items():
            expected = _expected_display(runtime, views, target_id)
            assert _shown(runtime.display_for(target_id)) == expected
            ranks.add(None if expected is None else expected[0])
    # The recording covers every rank and plants that show nothing.
    assert ranks == {*DisplayRank, None}


def _frozen_restored(runtime: ConnectionRuntime) -> list[str]:
    """The state listener of today, frozen: per recorded binding."""
    items = _items(runtime, local=True)
    shown = runtime.target_views()
    unavailable = {
        item.binding_id
        for item in items
        if item.target_id not in shown
        and runtime.source_phase(item.binding_id) is not ConnectionPhase.READY
        and runtime.display_data(item.binding_id) is None
    }
    return sorted(item.unique_id for item in items if item.binding_id in unavailable)


@given(seed=st.integers(0, 2**32 - 1))
def test_ch05_random_states_report_like_the_frozen_listener(seed: int) -> None:
    """CH-05: for random entries of today in random runtime states, the
    state listener per plant reports the entities the frozen listener per
    binding reported, also those of local accesses (they stay per binding)."""
    rng = random.Random(seed)
    data, options = random_configuration(rng)
    runtime = _runtime(data, options)
    _state(runtime, rng)
    assert _restored(runtime, local=True) == _frozen_restored(runtime)


# ------------------------------------------- OA-I-26, OA-T-29 (app form)


class _KeptView(_View):
    """A view a binding publishes; kept for local readings when it stops."""

    def __init__(self, label: str, values: dict[str, object] | None = None) -> None:
        super().__init__(label, local=True)
        self.data = values or {}
        self.released = 0

    async def async_release_retention(self) -> None:
        self.released += 1


class _ViewSource(Source):
    async def run(self, context):
        self.context = context
        self.view = _KeptView(f"view-{self.binding_id}")
        assert context.publish(self.view)
        await asyncio.Future()


class _ViewDriver(Driver):
    def source(self, binding_id, binding):
        source = _ViewSource(binding_id)
        self.sources.setdefault(binding_id, []).append(source)
        return source


class _ViewHarness(Harness):
    def factory(self, key, record):
        driver = _ViewDriver(key, self)
        self.drivers.setdefault(key, []).append(driver)
        return driver


def _two_clouds(hass):
    """An app account and a second one binding the same plant (only after a
    downgrade or from a backup); the first serves, the second rests."""
    entry, cloud, _target, _harness, _runtime = build(hass)
    data, options = deepcopy(dict(entry.data)), deepcopy(dict(entry.options))
    first = _second_cloud(data, options, cloud, adapter="pointt")
    hass.config_entries.async_update_entry(entry, data=data, options=options)
    harness = _ViewHarness()
    runtime = ConnectionRuntime(
        hass,
        entry,
        {"singlekey_cloud": harness.factory, "k40_local": harness.factory},
        sleep=harness.sleep,
    )
    return entry, cloud, first, data["bindings"][first]["target_id"], harness, runtime


def _listener(runtime: ConnectionRuntime, items: list[SimpleNamespace]):
    """The state listener of the owner on a recorded inventory."""
    inventory = _Inventory(items)
    owner = SimpleNamespace(
        connections=runtime,
        inventory=inventory,
        _unavailable=set(),
        _sync_setup_issue=lambda: None,
        _sync_not_found_issues=lambda: None,
        schedule_reauthentication=lambda: None,
        _keep_templates=lambda: None,
    )

    def changed() -> None:
        ManagedEntry._state_changed(owner)  # type: ignore[arg-type]

    return inventory, changed


async def test_oa_i_26_the_view_follows_the_active_cloud_without_a_gap(hass) -> None:
    """OA-I-26 (app form): the active cloud of a plant changes from one
    binding to another: the view kept for the previous binding goes to the
    plant's new binding at once and shows until that publishes; then the new
    data shows and the kept view is released. Nothing is saved."""
    entry, cloud, first, target, harness, runtime = _two_clouds(hass)
    harness.gates["second"] = asyncio.Event()
    runtime.start()
    await settle(hass)
    try:
        assert runtime.plant_access(target).active_cloud == first
        shown = runtime.display_for(target)
        assert shown is not None and shown.rank is DisplayRank.CLOUD
        assert shown.binding_id == first
        old = shown.data
        saved = (deepcopy(dict(entry.data)), deepcopy(dict(entry.options)))
        management = runtime.management
        # The first access is switched off: the second serves the plant.
        management.set_enabled(management.edit(cloud), False)
        await settle(hass)
        assert runtime.plant_access(target).active_cloud == "second"
        handed = runtime.display_for(target)
        assert handed == TargetDisplay(DisplayRank.RETAINED, old, "second")
        assert runtime.retained_data(first) is None
        assert runtime.display_data(first) is None
        # The new binding publishes: its data shows, the kept view ends.
        harness.gates["second"].set()
        await settle(hass)
        new = runtime.display_for(target)
        assert new is not None and new.rank is DisplayRank.CLOUD
        assert new.binding_id == "second" and new.data is not old
        assert runtime.retained_data("second") is None and old.released == 1
        # Only the switch itself was saved: no binding was rewritten.
        assert entry.data["bindings"] == saved[0]["bindings"]
    finally:
        await runtime.close()


async def test_oa_i_26_the_cloud_change_hands_the_removed_view_to_the_plant(
    hass, enable_custom_integrations
) -> None:
    """OA-I-26 (cloud change, OA-7): the change removes the serving binding
    of the plant in one save; its view goes to the plant's new binding before
    the binding is released and shows until that publishes (Plan 3.14, 4.5
    step 8); then the new data shows and the handed view is released."""
    entry, _cloud, first, target, harness, runtime = _two_clouds(hass)
    harness.gates["second"] = asyncio.Event()
    runtime.start()
    await settle(hass)
    try:
        assert runtime.plant_access(target).active_cloud == first
        shown = runtime.display_for(target)
        assert shown is not None and shown.binding_id == first
        old = shown.data
        management = runtime.management
        management.cloud_change(
            management.cloud_change_edit(target, "second"),
            CloudChangeRequest(
                target,
                "singlekey_cloud",
                connection_id="second",
                check=CloudCheck(999.0, True, GATEWAY_K40),
                now=1000.0,
            ),
        )
        await settle(hass)
        assert first not in entry.data["bindings"]
        assert runtime.plant_access(target).active_cloud == "second"
        assert runtime.display_for(target) == TargetDisplay(
            DisplayRank.RETAINED, old, "second"
        )
        assert old.released == 0
        harness.gates["second"].set()
        await settle(hass)
        new = runtime.display_for(target)
        assert new is not None and new.rank is DisplayRank.CLOUD
        assert new.binding_id == "second" and new.data is not old
        assert old.released == 1
    finally:
        await runtime.close()


async def test_oa_i_26_a_view_with_nobody_to_take_it_is_released(
    hass, enable_custom_integrations
) -> None:
    """OA-I-26 (cloud change, OA-7): when nobody takes the view of the
    removed binding (the plant's new binding already publishes or keeps a
    view of its own, _hand_over_views passes), it is released with the
    change: no view is kept without its binding."""
    entry, _cloud, first, target, harness, runtime = _two_clouds(hass)
    harness.gates["second"] = asyncio.Event()
    runtime.start()
    await settle(hass)
    try:
        old = runtime.display_for(target)
        assert old is not None and old.binding_id == first
        management = runtime.management
        runtime._hand_over_views = lambda before: None  # type: ignore[method-assign]
        management.cloud_change(
            management.cloud_change_edit(target, "second"),
            CloudChangeRequest(
                target,
                "singlekey_cloud",
                connection_id="second",
                check=CloudCheck(999.0, True, GATEWAY_K40),
                now=1000.0,
            ),
        )
        assert first not in entry.data["bindings"]
        assert first not in runtime._retained
        assert runtime.retained_data("second") is None
        await settle(hass)
        assert old.data.released == 1
    finally:
        await runtime.close()


async def test_oa_7_s06_the_read_plan_follows_the_local_access(
    hass, enable_custom_integrations, monkeypatch
) -> None:
    """OA-7-S06 (Plan 3.9, O <-> OL): when the local access of a plant goes
    or comes back while its cloud stays, the access of that cloud computes
    its read plan anew (rebuild_read_plan with the reason local_readings);
    a change of another plant asks nothing."""
    asked: list[tuple[str, str]] = []
    monkeypatch.setattr(
        Driver,
        "rebuild_read_plan",
        lambda self, binding_id, reason: asked.append((binding_id, reason)),
        raising=False,
    )
    _entry, _cloud, _target, _harness, runtime = build(hass)
    runtime.start()
    await settle(hass)
    try:
        (target,) = (
            key
            for key, access in runtime.plant_accesses().items()
            if access.local is not None
        )
        active = runtime.plant_access(target).active_cloud
        management = runtime.management
        management.set_enabled(management.edit("local"), False)
        await settle(hass)
        assert asked == [(active, LOCAL_READINGS_CHANGED)]
        management.set_enabled(management.edit("local"), True)
        await settle(hass)
        assert asked == [(active, LOCAL_READINGS_CHANGED)] * 2
    finally:
        await runtime.close()


async def test_oa_t_29_no_entity_with_a_value_goes_unavailable(hass) -> None:
    """OA-T-29 (app form): while the active cloud of a plant changes, the
    state listener reports no entity of the plant unavailable (its records
    still name the previous binding); a plant that shows nothing does."""
    _entry, cloud, first, target, harness, runtime = _two_clouds(hass)
    harness.gates["second"] = asyncio.Event()
    items = [
        SimpleNamespace(
            platform="sensor",
            unique_id=f"{target}:value",
            target_id=target,
            binding_id=first,
            adapter="pointt",
        )
    ]
    inventory, changed = _listener(runtime, items)
    runtime.subscribe(changed)
    runtime.start()
    await settle(hass)
    try:
        # Before the first data the plant shows nothing (as before R7).
        assert inventory.restored == [f"{target}:value"]
        inventory.restored.clear()
        assert runtime.display_for(target) is not None
        management = runtime.management
        management.set_enabled(management.edit(cloud), False)
        await settle(hass)
        assert runtime.display_for(target) is not None
        harness.gates["second"].set()
        await settle(hass)
        assert inventory.restored == []
        # Both accesses off and no local view kept: now it is unavailable.
        management.set_enabled(management.edit("second"), False)
        await settle(hass)
        runtime._release("second")
        runtime._retained.clear()
        changed()
        assert runtime.display_for(target) is None
        assert inventory.restored == [f"{target}:value"]
    finally:
        await runtime.close()


# ---------------------------------------------------------- the R7 hooks


async def test_r7_s01_an_access_with_probing_bindings_never_turns_idle(hass) -> None:
    """R7-S01 (RESERVE.md 6.1): every running binding runs NORMAL today; a
    binding in the mode PROBE starts with that mode in its context, and an
    access whose bindings all probe is not set idle. A change of mode starts
    the source anew."""
    _entry, cloud, _target, harness, runtime = build(hass)
    bindings = runtime._bindings
    runtime.start()
    await settle(hass)
    try:
        assert {mode for _, mode in bindings(cloud).values()} == {SourceMode.NORMAL}
        key = next(iter(bindings(cloud)))
        assert harness.source(cloud, key).context.mode is SourceMode.NORMAL

        def probing(connection_id):
            return {
                name: (binding, SourceMode.PROBE)
                for name, (binding, _) in bindings(connection_id).items()
            }

        runtime._bindings = probing  # type: ignore[method-assign]
        runtime.synchronize(runtime.management.current())
        await settle(hass)
        assert runtime.connection_phase(cloud) is ConnectionPhase.READY
        assert len(harness.drivers[cloud][-1].sources[key]) == 2
        assert harness.source(cloud, key).context.mode is SourceMode.PROBE
    finally:
        await runtime.close()


def test_r7_s02_display_for_ranks_per_path_and_leaves_out_skipped_ranks() -> None:
    """R7-S02 (OA-RES hook): with a path, a view counts only if it has the
    path, so each path may come from another rank; skipped ranks never
    show. By default nothing is skipped."""
    cases = json.loads(CH01_RECORDED.read_text("utf-8"))["cases"]
    case = next(
        case
        for case in cases
        if any(
            binding["adapter"] == "pointt"
            for binding in case["data"]["bindings"].values()
        )
    )
    runtime = _runtime(deepcopy_json(case["data"]), deepcopy_json(case["options"]))
    key, binding = next(
        (key, binding)
        for key, binding in runtime.snapshot.bindings.items()
        if binding.adapter == "pointt"
    )
    target = binding.target_id
    published = _KeptView("cloud", {"/a": 1})
    kept = _KeptView("kept", {"/a": 0, "/b": 2})
    runtime.source_data = {key: published}.get  # type: ignore[method-assign]
    runtime._target_views[target] = kept
    assert runtime.display_for(target) == TargetDisplay(
        DisplayRank.CLOUD, published, key
    )
    assert runtime.display_for(target, "/b") == TargetDisplay(
        DisplayRank.LOCAL, kept, None
    )
    assert runtime.display_for(target, "/c") is None
    assert runtime.display_for(target, skip={DisplayRank.CLOUD}) == TargetDisplay(
        DisplayRank.LOCAL, kept, None
    )
    assert runtime.display_for(target, skip=set(DisplayRank)) is None


def test_r7_s03_a_record_belongs_to_its_plant_and_family() -> None:
    """R7-S03 (Plan 3.14): another binding of the same plant and resource
    family takes a record over (it names the binding that wrote it last), or
    only confirms it with rewrite_binding false; another plant or family is
    a conflict. No new field."""
    data, options = _entry_data()
    cloud = next(iter(data["connections"]))
    first = _second_cloud(data, options, cloud, adapter="pointt")
    snapshot = load_configuration(OWNER, data, options)
    target = snapshot.bindings[first].target_id
    entry = SimpleNamespace(entry_id=OWNER)
    runtime = SimpleNamespace(entry=entry, snapshot=snapshot)

    def context(binding_id):
        return SimpleNamespace(
            current=True,
            runtime=runtime,
            generation=SimpleNamespace(binding_id=binding_id),
        )

    def item(binding_id, adapter="pointt", target_id=target):
        return RetainedEntity(
            "sensor", "gw:value", target_id, binding_id, adapter, "gw:value", "/a"
        )

    inventory = ConnectionInventory.__new__(ConnectionInventory)
    inventory.entry = entry
    inventory._entities = {}
    inventory._removed = False
    inventory._writable = False
    assert inventory.record(item(first), context(first))
    assert inventory.record(item("second"), context("second"), rewrite_binding=False)
    assert [record.binding_id for record in inventory.entities] == [first]
    assert inventory.record(item("second"), context("second"))
    assert [record.binding_id for record in inventory.entities] == ["second"]
    assert set(inventory.entities[0].to_data()) == set(item(first).to_data())
    local = next(
        key
        for key, binding in snapshot.bindings.items()
        if binding.target_id == target and binding.adapter == _LOCAL
    )
    with pytest.raises(ConfigurationError, match="inventory_identity_conflict"):
        inventory.record(item(local, adapter=_LOCAL), context(local))


def _entry_data() -> tuple[dict[str, Any], dict[str, Any]]:
    from custom_components.bosch_buderus_heating.configuration_migration import (
        convert_legacy_configuration,
    )
    from tests.test_configuration import add_local, legacy

    snapshot = convert_legacy_configuration(OWNER, legacy(["000123"]), {})
    data, options = deepcopy(snapshot.to_data()), deepcopy(snapshot.to_options())
    add_local(data, options)
    return data, options


def test_r7_s04_a_switched_off_binding_gets_no_view_while_another_serves() -> None:
    """R7-S04 (Plan 3.14, one view per plant): a switched-off access builds
    no view without requests (P49) for a binding whose plant another cloud
    binding serves; with no other binding serving, it does."""
    data, options = _entry_data()
    cloud = next(iter(data["connections"]))
    first = _second_cloud(data, options, cloud, adapter="pointt")
    options["connections"][cloud]["enabled"] = False
    second = "second"  # the binding of the second account (_second_cloud)
    assert data["bindings"][second]["adapter"] == "pointt"

    def dormant(options) -> tuple[set[str], str | None]:
        probe = _runtime(deepcopy_json(data), deepcopy_json(options))
        kind = probe.snapshot.connections[cloud].kind
        runtime = _runtime(
            deepcopy_json(data),
            deepcopy_json(options),
            {kind: SimpleNamespace(dormant_view=object())},
        )
        builds: list[Any] = []
        runtime._build = builds.append  # type: ignore[method-assign]
        runtime._start_dormant(cloud, runtime.snapshot.connections[cloud])
        for work in builds:
            work.close()
        target = runtime.snapshot.bindings[first].target_id
        return set(runtime._dormant), runtime.plant_access(target).active_cloud

    assert dormant(options) == (set(), second)
    options["bindings"][second]["enabled"] = False
    assert dormant(options) == ({first}, None)


async def test_r7_s05_a_gateway_exchange_moves_the_records_of_the_plant(hass) -> None:
    """R7-S05 (Plan 3.14, P50): the gateway exchange moves the records of
    the plant, also one a previous cloud binding of the plant wrote last; a
    local access's own record and another plant's record stay."""
    entry, cloud, _target, _harness, _runtime = build(hass)
    data, options = deepcopy(dict(entry.data)), deepcopy(dict(entry.options))
    first = _second_cloud(data, options, cloud, adapter="pointt")
    hass.config_entries.async_update_entry(entry, data=data, options=options)
    target = data["bindings"][first]["target_id"]
    local = "local"  # the binding of a local access (it may be gone)
    other = next(key for key in data["targets"] if key != target)
    inventory = ConnectionInventory(hass, entry)
    for unique_id, target_id, binding_id, adapter in (
        ("old:a", target, first, "pointt"),
        ("old:b", target, "second", "pointt"),
        ("old:c", target, local, _LOCAL),
        ("old:d", other, first, "pointt"),
    ):
        inventory._entities[("sensor", unique_id)] = RetainedEntity(
            "sensor", unique_id, target_id, binding_id, adapter, "value"
        )
    await inventory.save()
    assert await ConnectionInventory(hass, entry).rekey(target, "old:", "new:")
    again = ConnectionInventory(hass, entry)
    await again.load()
    assert sorted(item.unique_id for item in again.entities) == [
        "new:a",
        "new:b",
        "old:c",
        "old:d",
    ]


def _paired_second_cloud(data, options):
    """The paired plant of the local readings (test_local_backed) is also
    bound by a second app account; the first serves, the second rests."""
    local_values()(data, options)
    target, binding = paired_target(data, options)
    cloud = data["bindings"][binding]["connection_id"]
    data["connections"]["second"] = deepcopy(data["connections"][cloud])
    options["connections"]["second"] = deepcopy(options["connections"][cloud])
    data["bindings"]["second"] = {
        **deepcopy(data["bindings"][binding]),
        "connection_id": "second",
    }
    options["bindings"]["second"] = {"enabled": True}
    options["targets"][target]["read_order"].append("second")


@pytest.mark.usefixtures(
    "socket_enabled", "enable_custom_integrations", "local_passes_at_once"
)
async def test_oa_i_26_a_real_cloud_source_keeps_the_handed_view_alive(hass) -> None:
    """OA-I-26 (app form, real PointT sources, RV-R7 W1): the first app
    account is switched off while a second one binds the plant; the stopped
    source's view, handed to the second binding, keeps its local listener and
    shows local readings without a gap until the second binding publishes;
    then it is released."""
    hass.config.components.add(DOMAIN)
    backend = ReadingBackend()
    async with running(hass, backend, configure=_paired_second_cloud) as (
        _,
        cloud,
        owner,
        _,
    ):
        runtime = owner.connections
        target = runtime.snapshot.bindings["second"].target_id
        await started(hass, owner)
        first = runtime.plant_access(target).active_cloud
        assert first not in (None, "second")
        old = runtime.source_data(first)
        assert isinstance(old, ManagedPointTCoordinator)
        # The second account waits for its gateway list.
        backend.gates["gateways"] = asyncio.Event()
        backend.entered.pop("gateways", None)
        management = runtime.management
        management.set_enabled(management.edit(cloud), False)
        await eventually(lambda: "gateways" in backend.entered)
        await settle(hass)
        assert runtime.plant_access(target).active_cloud == "second"
        assert runtime.display_for(target) == TargetDisplay(
            DisplayRank.RETAINED, old, "second"
        )
        assert old.local_retained and old._remove_local_listener is not None
        publish_local(owner, 21.0)
        await eventually(lambda: state(hass, owner) == "21.0")
        # The second binding publishes: its data shows, the handed view ends.
        backend.gates["gateways"].set()
        await eventually(
            lambda: (
                (shown := runtime.display_for(target)) is not None
                and shown.rank is DisplayRank.CLOUD
                and shown.binding_id == "second"
            )
        )
        await eventually(lambda: not old.local_retained)
        assert runtime.retained_data("second") is None


@given(seed=st.integers(0, 2**32 - 1), switched_off=st.booleans())
def test_r7_s06_two_clouds_of_one_plant_show_one_view(
    seed: int, switched_off: bool
) -> None:
    """R7-S06 (CH-01 with two clouds per plant, RV-R7): a second app account
    binds a plant of a random entry; its first access may be switched off.
    Resting bindings never run and never show; the plant shows the data of
    its active cloud first, then a kept view, then its view from local
    readings; the entities of the bindings that run report like the frozen
    listener per binding."""
    rng = random.Random(seed)
    data, options = random_configuration(rng)
    first = next(
        (key for key, item in data["bindings"].items() if item["adapter"] == "pointt"),
        None,
    )
    if first is None:
        return
    cloud = data["bindings"][first]["connection_id"]
    _second_cloud(data, options, cloud, adapter="pointt")
    options["connections"][cloud]["enabled"] = not switched_off
    runtime = _runtime(data, options)
    target = data["bindings"][first]["target_id"]
    _state(runtime, rng)
    resting = set(resting_bindings(runtime.plant_accesses()))
    published, phase = runtime.source_data, runtime.source_phase
    runtime.source_data = lambda key: None if key in resting else published(key)  # type: ignore[method-assign]
    runtime.source_phase = lambda key: (  # type: ignore[method-assign]
        ConnectionPhase.STOPPED if key in resting else phase(key)
    )
    for key in resting:
        runtime._retained.pop(key, None)

    def label(data: object) -> str | None:
        return data.label if isinstance(data, _View) else None

    assert runtime.plant_access(target).active_cloud not in resting
    for target_id in runtime.snapshot.targets:
        views = {
            "bindings": {
                key: {
                    "source": label(runtime.source_data(key)),
                    "display": label(runtime.display_data(key)),
                }
                for key, binding in runtime.snapshot.bindings.items()
                if binding.target_id == target_id
            },
            "target_view": label(runtime.target_views().get(target_id)),
        }
        shown = runtime.display_for(target_id)
        assert _shown(shown) == _expected_display(runtime, views, target_id)
        assert shown is None or shown.binding_id not in resting
    items = [
        item for item in _items(runtime, local=True) if item.binding_id not in resting
    ]
    inventory = _Inventory(items)
    owner = SimpleNamespace(
        connections=runtime,
        inventory=inventory,
        _unavailable=set(),
        _sync_setup_issue=lambda: None,
        _sync_not_found_issues=lambda: None,
        schedule_reauthentication=lambda: None,
        _keep_templates=lambda: None,
    )
    ManagedEntry._state_changed(owner)  # type: ignore[arg-type]
    shown_alone = runtime.target_views()
    frozen = {
        item.binding_id
        for item in items
        if item.target_id not in shown_alone
        and runtime.source_phase(item.binding_id) is not ConnectionPhase.READY
        and runtime.display_data(item.binding_id) is None
    }
    expected = sorted(
        item.unique_id
        for item in items
        if item.binding_id in frozen
        # Plan 3.14: a cloud record goes by what its plant shows (with one
        # cloud per plant the same as per binding, CH-05).
        and not (item.adapter != _LOCAL and runtime.display_for(item.target_id))
    )
    assert sorted(inventory.restored) == expected


def test_r7_s07_an_inventory_start_leaves_the_gateway_list_alone() -> None:
    """R7-S07 (RV-R7 K2, provider hook): a gateway found in the inventory
    (not listed by the cloud) neither updates the stored gateway list nor
    clears an exchange notice; a listed one does both."""
    connection = SimpleNamespace(hass=object(), entry=object(), connection_id="cloud")
    source = PointTSource(connection, "binding", SimpleNamespace())  # type: ignore[arg-type]
    source._inventory = SimpleNamespace(remember_gateways=Mock())  # type: ignore[assignment]
    gateway = SimpleNamespace(gateway_id="000123")
    with (
        patch.object(PointTSource, "_switch_icom_profile") as switch,
        patch(
            "custom_components.bosch_buderus_heating.gateway_exchange.clear_exchange_issue"
        ) as cleared,
    ):
        source._gateway_found(gateway, listed=False)  # type: ignore[arg-type]
        assert switch.call_count == 1
        assert not source._inventory.remember_gateways.called
        assert not cleared.called
        source._gateway_found(gateway, listed=True)  # type: ignore[arg-type]
        source._inventory.remember_gateways.assert_called_once_with((gateway,))
        assert cleared.call_count == 1


def test_r7_s08_an_active_pause_ends_a_failed_start_with_rate_limited() -> None:
    """R7-S08 (RV-R7 K2, provider hook): while the account's pause is
    active, a start that failed ends with the pause (RateLimited), not with
    a plain source failure."""
    pause = RateLimited(900)
    connection = SimpleNamespace(backoff=SimpleNamespace(raise_if_active=Mock()))
    source = PointTSource(connection, "binding", SimpleNamespace())  # type: ignore[arg-type]
    coordinator = SimpleNamespace(
        gateway_access=SimpleNamespace(precondition=SimpleNamespace(active=False))
    )
    with pytest.raises(SourceFailure):
        source._startup_failed(coordinator)  # type: ignore[arg-type]
    connection.backoff.raise_if_active.side_effect = pause
    with pytest.raises(Exception) as caught:
        source._startup_failed(coordinator)  # type: ignore[arg-type]
    assert caught.value is pause
