"""OA-11b (plan 3.16, E16): the one cleanup path of local single entities.

Rules 1 to 7 on a plant of a managed entry whose running cloud view is a
stand-in: what counts as in use, which binding counts as a possible source,
the healthy state, the marker of the plant over time and the button of the
repair notice ``entities_without_source``. The managed setup with its real
platforms keeps the entries of a removed local access in
test_local_plant_removal, test_lat01b_tracks and test_c7_signals; the
hand-over 8C-c with its real sensors is in test_local_first_merge.
"""

from __future__ import annotations

import logging
import sys
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from homeassistant.components.homeassistant import scene as ha_scene
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers import label_registry as lr
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

from custom_components.bosch_buderus_heating import local_only_cleanup as cleanup
from custom_components.bosch_buderus_heating import (
    local_only_heal,
    local_only_sensor,
    sensor,
)
from custom_components.bosch_buderus_heating.configuration import (
    CLOUD_KIND,
    LOCAL_KIND,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_load_sensors import (
    translation_keys,
)
from custom_components.bosch_buderus_heating.local_only import definition_for
from custom_components.bosch_buderus_heating.local_only_sensor import (
    installation_date_unique_id,
    local_only_unique_id,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.repairs import (
    EntitiesWithoutSourceRepairFlow,
    async_create_fix_flow,
)
from custom_components.bosch_buderus_heating.request_gate_store import (
    MAX_FINDINGS,
    STORAGE_KEY,
    CleanupMarker,
    gate_store,
)
from tests.ha_test_helpers import MockConfigEntry, async_fire_time_changed
from tests.helpers.rrc_cloud import load_tree
from tests.test_local_only import HOT_GAS, coordinator_with
from tests.test_managed_local_plant import ROOM

ENTRY = "e16entry"
TARGET = "e16target"
GATEWAY = "e16-gateway"
WEB_KIND = "open_web_api"
UNKNOWN_KIND = "future_access"
# A path the app cloud never delivers (static table) and one it delivers.
APP_ONLY = "/heatSources/compressor/powerElecActual"
APP_PATH = "/heatingCircuits/hc2/mixerPosition"
HEALTH = "/system/healthStatus"
DAY = 24 * 3600.0


class Plant:
    """A plant of a managed entry as the check sees it (version 4)."""

    def __init__(self, hass, kinds) -> None:
        self.hass = hass
        self.entry = MockConfigEntry(domain=DOMAIN, entry_id=ENTRY, version=4)
        self.entry.add_to_hass(hass)
        self.listeners: list = []
        self.coordinator = SimpleNamespace(
            hass=hass,
            config_entry=self.entry,
            gateway=SimpleNamespace(gateway_id=GATEWAY),
            plant_model=SimpleNamespace(key=SimpleNamespace(target_id=TARGET)),
            resources={HEALTH: object()},
            last_update_success=True,
            _cloud_backoff_until=0.0,
            # Home Assistant's own flag of a shut down coordinator.
            _shutdown_requested=False,
            local_selection=None,
            async_add_listener=self._listen,
        )
        self.configure(kinds)

    def _listen(self, update):
        self.listeners.append(update)
        return lambda: self.listeners.remove(update)

    def configure(self, kinds, *, running=True) -> None:
        """The bindings as the entry stores them and, when ``running``, as
        the running snapshot has them."""
        snapshot = SimpleNamespace(
            connections={f"c-{kind}": SimpleNamespace(kind=kind) for kind in kinds},
            bindings={
                f"b-{kind}": SimpleNamespace(
                    target_id=TARGET, connection_id=f"c-{kind}"
                )
                for kind in kinds
            },
        )
        self.stored = snapshot
        if running:
            self.entry.runtime_data = SimpleNamespace(
                connections=SimpleNamespace(
                    snapshot=snapshot, pending_reauthentication=()
                )
            )

    def register(self, unique_id, use="untouched") -> str:
        """A local single entry: untouched (disabled by the integration),
        active, renamed or disabled by the user."""
        registry = er.async_get(self.hass)
        disabled = {
            "untouched": er.RegistryEntryDisabler.INTEGRATION,
            "renamed": er.RegistryEntryDisabler.INTEGRATION,
            "user": er.RegistryEntryDisabler.USER,
        }.get(use)
        entity_id = registry.async_get_or_create(
            "sensor",
            DOMAIN,
            unique_id,
            config_entry=self.entry,
            disabled_by=disabled,
        ).entity_id
        if use == "renamed":
            registry.async_update_entity(entity_id, name="My reading")
        return entity_id

    @property
    def marker(self) -> CleanupMarker | None:
        return gate_store(self.hass).cleanup_marker(ENTRY, TARGET)

    @property
    def issue(self):
        return ir.async_get(self.hass).async_get_issue(
            DOMAIN, cleanup.issue_id(ENTRY, TARGET)
        )

    async def start(self):
        """A start of the cloud view: the check begins before and ends after
        the integration's own registry changes."""
        cleanup.finish_check(cleanup.begin_check(self.coordinator))
        await self.hass.async_block_till_done()
        return cleanup.tracker(self.hass, ENTRY, TARGET)

    async def reload(self):
        """The entry is reloaded (no stop of Home Assistant)."""
        cleanup.tracker(self.hass, ENTRY, TARGET).close()
        return await self.start()

    async def restart(self):
        """Home Assistant stops and starts again with the same registry."""
        self.hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
        await self.hass.async_block_till_done()
        cleanup.tracker(self.hass, ENTRY, TARGET).close()
        return await self.start()


@pytest.fixture
def plant(hass):
    made: list[Plant] = []

    def make(kinds=(CLOUD_KIND,)) -> Plant:
        made.append(Plant(hass, kinds))
        return made[-1]

    def stored(*_args, **_kwargs):
        return made[-1].stored

    with patch.object(cleanup, "load_configuration", side_effect=stored):
        yield make
    for item in made:
        if (found := cleanup.tracker(hass, item.entry.entry_id, TARGET)) is not None:
            found.close()


async def later(hass, freezer, seconds: float) -> None:
    """Move the wall clock and run the timers that are due."""
    freezer.tick(seconds)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()


def single(path: str) -> str:
    return local_only_unique_id(GATEWAY, path)


# ------------------------------------------------------------- rule 1


@pytest.mark.parametrize(
    ("use", "expected"),
    [
        ("untouched", False),
        ("active", True),
        ("user", True),
        ("hidden", True),
        ("renamed", True),
        ("icon", True),
        ("area", True),
        ("labelled", True),
        ("automation", True),
        ("script", True),
        ("lookup_fails", True),
    ],
)
async def test_an_entry_is_in_use_when_anybody_touched_it(
    hass, plant, use, expected
) -> None:
    """OA-U-34, OA-11b-S01 (rule 1): enabled, disabled or hidden by the user,
    customised, or used by an automation or a script; only an entry the
    integration disabled that nobody touched is not in use. Home Assistant
    tells nothing about dashboards, so they cannot count (documented)."""
    item = plant()
    stored = use if use in {"active", "renamed", "user"} else "untouched"
    entity_id = item.register(single(APP_ONLY), stored)
    registry = er.async_get(hass)
    changes = {
        "hidden": {"hidden_by": er.RegistryEntryHider.USER},
        "icon": {"icon": "mdi:flash"},
    }
    if use == "area":
        changes[use] = {"area_id": ar.async_get(hass).async_create("Cellar").id}
    if use == "labelled":
        label = lr.async_get(hass).async_create("Heating").label_id
        changes[use] = {"labels": {label}}
    if use in changes:
        registry.async_update_entity(entity_id, **changes[use])
    lookups = {"automation": "automations_with_entity", "script": "scripts_with_entity"}
    used = []
    if use in lookups:
        hass.config.components.add(use)
        target = f"homeassistant.components.{use}.{lookups[use]}"
        used = [patch(target, return_value=[f"{use}.heating"])]
    if use == "lookup_fails":  # in doubt the entity is in use
        hass.config.components.add("automation")
        used = [
            patch(
                "homeassistant.components.automation.automations_with_entity",
                side_effect=RuntimeError,
            )
        ]
    for item_patch in used:
        item_patch.start()
    try:
        assert cleanup.entity_in_use(hass, registry.async_get(entity_id)) is expected
    finally:
        for item_patch in used:
            item_patch.stop()


# ------------------------------------------------------------- rule 3


@pytest.mark.parametrize(
    ("kinds", "path", "offered"),
    [
        ((CLOUD_KIND,), APP_ONLY, True),  # the app never delivers it
        ((CLOUD_KIND,), APP_PATH, False),  # the app may deliver it
        ((LOCAL_KIND,), APP_ONLY, False),  # a local access delivers all
        ((CLOUD_KIND, LOCAL_KIND), APP_ONLY, False),
        ((UNKNOWN_KIND,), APP_ONLY, False),  # an unknown kind counts always
        ((WEB_KIND,), APP_ONLY, False),  # on its positive list
        ((WEB_KIND,), "/heatSources/eHeater/powerElecActual", True),
        ((), APP_ONLY, True),  # no binding left
    ],
)
async def test_a_possible_source_is_any_binding_that_could_deliver(
    hass, plant, kinds, path, offered
) -> None:
    """OA-11b-S02 (rule 3, static): every configured binding of the plant
    counts whose kind can deliver the path; a kind this version does not
    know always; the Open Web API by the positive list of its variants."""
    item = plant(kinds)
    entity_id = item.register(single(path))
    lists = SimpleNamespace(read_paths=frozenset({APP_ONLY}))
    with patch.object(cleanup, "async_load_web_catalog", return_value=lists):
        await item.start()
        found = await cleanup.async_candidates(hass, ENTRY, TARGET)
    assert found is not None
    assert (entity_id in found.no_source) is offered


async def test_an_unreadable_positive_list_counts_as_a_source(hass, plant) -> None:
    """OA-11b-S03 (rule 3): when the pinned lists cannot be loaded the Open
    Web API binding counts as a possible source."""
    item = plant((WEB_KIND,))
    item.register(single(APP_ONLY))
    with patch.object(cleanup, "async_load_web_catalog", side_effect=OSError):
        await item.start()
        found = await cleanup.async_offered(hass, ENTRY, TARGET)
    assert found is not None and not found.count
    assert item.marker is None


# ------------------------------------------------------------- rule 4


@pytest.mark.parametrize(
    "state",
    ["healthy", "no_snapshot", "sign_in", "paused", "failed", "empty", "local_view"],
)
async def test_only_a_healthy_plant_is_checked(hass, plant, freezer, state) -> None:
    """OA-11b-S04 (rule 4): without the snapshot, with a pending sign-in,
    while the cloud is paused, after a failed update or without inventory
    nothing is counted or offered; the first healthy update checks."""
    item = plant()
    item.register(single(APP_ONLY))
    runtime = item.entry.runtime_data
    coordinator = item.coordinator
    if state == "no_snapshot":
        runtime.connections.snapshot = None
    if state == "sign_in":
        runtime.connections.pending_reauthentication = ("cloud",)
    if state == "paused":
        coordinator._cloud_backoff_until = float("inf")
    if state == "failed":
        coordinator.last_update_success = False
    if state == "empty":
        coordinator.resources = {}
    if state == "local_view":  # never removes anything (KL-1 of RV-OA-11b)
        coordinator.read_only_view = True
    await item.start()
    assert (item.marker is not None) is (state == "healthy")
    if state == "healthy":
        return
    assert await cleanup.async_offered(hass, ENTRY, TARGET) is None
    assert item.listeners  # waits for a healthy update
    item.configure((CLOUD_KIND,))
    coordinator._cloud_backoff_until = 0.0
    coordinator.last_update_success = True
    coordinator.resources = {HEALTH: object()}
    coordinator.read_only_view = False
    for update in list(item.listeners):
        update()
    await hass.async_block_till_done()
    assert item.marker is not None and not item.listeners


@pytest.mark.parametrize("moment", ["before", "during", "waiting"])
async def test_a_coordinator_its_source_stopped_is_not_checked(
    hass, plant, monkeypatch, moment
) -> None:
    """OA-11b-S24 (B04): a coordinator its managed source shut down (a view
    kept for local readings) gets no check and keeps no listener of it, so
    it does not stay in memory until the entry unloads; stopped before the
    start, during the first check or while waiting for a healthy update."""
    item = plant()
    item.register(single(APP_ONLY))
    coordinator = item.coordinator
    if moment == "before":
        coordinator._shutdown_requested = True
        assert cleanup.begin_check(coordinator) is None
        assert await item.start() is None
        assert item.marker is None and not item.listeners
        return
    if moment == "during":

        async def stopped_while_checking(self, before):
            coordinator._shutdown_requested = True
            return False

        monkeypatch.setattr(cleanup.PlantCleanup, "async_check", stopped_while_checking)
        await item.start()
        assert not item.listeners
        return
    coordinator.last_update_success = False
    await item.start()
    assert item.listeners  # waits for a healthy update
    coordinator._shutdown_requested = True
    coordinator.last_update_success = True
    for update in list(item.listeners):
        update()
    await hass.async_block_till_done()
    assert item.marker is None and not item.listeners


# ------------------------------------------------------------- rules 4, 5


async def test_the_notice_comes_after_two_healthy_checks_a_day_apart(
    hass, plant, freezer, caplog
) -> None:
    """OA-I-28, OA-11b-S05 (rule 5): the first finding writes the marker and
    offers nothing; a check 23 h later neither; the check of the next day
    offers the entry with its count, logs it once and counts it."""
    caplog.set_level(logging.INFO, logger=cleanup.__name__)
    item = plant()
    item.register(single(APP_ONLY))
    tracker = await item.start()
    first = item.marker
    assert first is not None and first.first_finding == first.last_seen
    assert item.issue is None
    freezer.tick(23 * 3600)
    await tracker.async_check(None)
    assert item.issue is None and item.marker.first_finding == first.first_finding
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds() - 23 * 3600)
    issue = item.issue
    assert issue is not None and issue.translation_placeholders == {"count": "1"}
    assert issue.is_fixable and issue.severity is ir.IssueSeverity.WARNING
    assert "1 entities without a possible source" in caplog.text
    counts = cleanup.diagnostics(item.coordinator)
    assert counts["offered"] == 1 and counts["no_source"] == 1
    assert counts["checks"] == 3 and counts["restarted"] == 0


async def test_ten_days_running_offer_it_and_a_restart_keeps_the_count(
    hass, plant, freezer
) -> None:
    """OA-I-28, OA-11b-S06 (rule 4, 5): Home Assistant runs ten days without
    a restart; the daily check offers the entry while running. A restart
    right after keeps the count: the start offers it at once (counted from
    the first finding, not from the last start or ``last_seen``)."""
    item = plant()
    item.register(single(APP_ONLY))
    await item.start()
    first = item.marker.first_finding
    for _ in range(10):
        await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    assert item.issue is not None
    freezer.tick(60)
    await item.restart()
    assert item.marker.first_finding == first
    assert item.issue is not None
    assert cleanup.diagnostics(item.coordinator)["restarted"] == 0


@pytest.mark.parametrize(
    "change",
    ["valid", "version", "stale", "future", "fingerprint", "missing", "no_first"],
)
async def test_an_unexpected_marker_starts_the_count_again(
    hass, plant, freezer, change
) -> None:
    """OA-I-28, OA-11b-S07 (rule 4): another version, ``last_seen`` older
    than seven days or in the future, a fingerprint that does not fit the
    registry (an older version removed entries in between, a backup was
    restored) or a missing marker: the count starts again and nothing is
    offered at that start. A fitting marker of two days offers at once."""
    item = plant()
    item.register(single(APP_ONLY))
    store = gate_store(hass)
    await store.async_initialize()
    now = cleanup.wall_time()
    tracker = cleanup.begin_check(item.coordinator).cleanup
    fitting = CleanupMarker(
        cleanup.integration_version(hass),
        now - 3600,
        tracker.current_fingerprint(),
        now - 2 * DAY,
        ((cleanup.candidate_key(single(APP_ONLY)), now - 2 * DAY),),
    )
    marker = {
        "valid": fitting,
        "version": CleanupMarker(
            "0.0.1", fitting.last_seen, fitting.fingerprint, now - 2 * DAY
        ),
        "stale": CleanupMarker(
            fitting.integration_version,
            now - 8 * DAY,
            fitting.fingerprint,
            now - 9 * DAY,
        ),
        "future": CleanupMarker(
            fitting.integration_version, now + 3600, fitting.fingerprint, now - 2 * DAY
        ),
        "fingerprint": CleanupMarker(
            fitting.integration_version, fitting.last_seen, "0" * 32, now - 2 * DAY
        ),
        "missing": None,
        "no_first": CleanupMarker(
            fitting.integration_version, fitting.last_seen, fitting.fingerprint, None
        ),
    }[change]
    store.set_cleanup_marker(ENTRY, TARGET, marker)
    tracker.close()
    await item.start()
    assert (item.issue is not None) is (change == "valid")
    expected_first = now - 2 * DAY if change == "valid" else now
    assert item.marker.first_finding == expected_first
    restarted = cleanup.diagnostics(item.coordinator)["restarted"]
    assert restarted == (0 if change in {"valid", "missing"} else 1)


@pytest.mark.parametrize("change", ["removed", "enabled"])
async def test_an_older_version_removing_entries_in_between_starts_again(
    hass, plant, freezer, change
) -> None:
    """OA-I-28, OA-11b-S08 (rule 4): an entry removed or enabled while this
    version did not run (an older version, a restored backup) changes the
    fingerprint: the next start counts again and offers nothing."""
    item = plant()
    item.register(single(APP_ONLY))
    gone = item.register(single("/heatSources/eHeater/powerElecActual"))
    await item.start()
    await later(hass, freezer, DAY + 60)
    await item.start()
    assert item.issue is not None
    cleanup.tracker(hass, ENTRY, TARGET).close()  # this version stops
    registry = er.async_get(hass)  # another version runs
    if change == "removed":
        registry.async_remove(gone)
    else:
        registry.async_update_entity(gone, disabled_by=None)
    freezer.tick(60)
    await item.start()
    assert item.issue is None
    assert cleanup.diagnostics(item.coordinator)["restarted"] == 1


@pytest.mark.parametrize("wait", [True, False])
async def test_own_registry_changes_keep_the_count(hass, plant, freezer, wait) -> None:
    """OA-I-28, OA-11b-S09 (rule 4): the integration's own registry changes
    while it runs (a new local single entry, the button, a hand-over) and
    the user's update the fingerprint; a reload afterwards keeps counting,
    also one right after the change (KL-2 of RV-OA-11b). The new entry has
    a count of its own (rule 5 per entry): offered a day later."""
    item = plant()
    item.register(single(APP_ONLY))
    await item.start()
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    assert item.issue is not None
    item.register(single("/heatSources/eHeater/powerElecActual"))
    if wait:
        await later(hass, freezer, cleanup.FINGERPRINT_DELAY + 1)
    await item.reload()
    assert item.issue is not None
    assert item.issue.translation_placeholders == {"count": "1"}
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    assert item.issue.translation_placeholders == {"count": "2"}


async def test_removing_an_access_while_running_keeps_the_count(
    hass, plant, freezer
) -> None:
    """OA-I-28, OA-11b-S10 (rule 4, rule 5, D14): the marker of the plant
    survives a new epoch of an access and the removal of an access in the
    integration's dialogs (its bindings count as the entry stores them)."""
    item = plant((CLOUD_KIND, UNKNOWN_KIND))
    item.register(single(APP_ONLY))
    await item.start()
    assert item.marker is None  # the unknown kind counts: no candidate
    item.configure((CLOUD_KIND, WEB_KIND))
    lists = SimpleNamespace(read_paths=frozenset())
    with patch.object(cleanup, "async_load_web_catalog", return_value=lists):
        await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
        first = item.marker.first_finding
        store = gate_store(hass)
        store.set_permission(ENTRY, f"c-{CLOUD_KIND}", 1, "read_only")
        store.set_permission(ENTRY, f"c-{CLOUD_KIND}", 2, "read_write")  # new epoch
        store.drop_access(ENTRY, f"c-{WEB_KIND}")
        item.configure((CLOUD_KIND,), running=False)
        hass.config_entries.async_update_entry(item.entry, options={"changed": 1})
        await hass.async_block_till_done()
        freezer.tick(DAY)
        item.configure((CLOUD_KIND,))
        await item.reload()
    assert item.marker.first_finding == first
    assert item.issue is not None


async def test_without_a_candidate_there_is_no_marker_and_no_file(
    hass, plant, freezer, hass_storage
) -> None:
    """OA-I-28, OA-11b-S11 (D14): without a candidate no marker and no store
    file; when the last candidate goes, the marker and the notice go."""
    item = plant((LOCAL_KIND,))
    item.register(single(APP_ONLY))
    await item.start()
    await later(hass, freezer, 70)
    assert item.marker is None and STORAGE_KEY not in hass_storage
    item.configure((CLOUD_KIND,))
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    await later(hass, freezer, 1)  # a new marker is saved at once
    assert item.marker is not None and STORAGE_KEY in hass_storage
    item.configure((CLOUD_KIND, LOCAL_KIND))  # the local access is back
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    assert item.marker is None and item.issue is None


# ------------------------------------------------------------- the paths


@pytest.mark.parametrize("family", ["single", "installation_date", "load"])
@pytest.mark.parametrize("use", ["untouched", "active", "renamed"])
async def test_every_removal_path_waits_for_the_button(
    hass, plant, freezer, family, use
) -> None:
    """OA-I-28, OA-11b-S12 (rule 6, LO-6, BA-1): the local single entities,
    the installation date and the six load sensors of a removed local
    access are never removed automatically (setup, start, daily check);
    only an untouched one is offered, also an enabled one (OA-UX3-S17,
    AENDERUNGEN 0f no. 23), and the button removes it (the paths of the
    installation date are local readings the app cloud does not deliver)."""
    item = plant()
    unique_id = {
        "single": single(APP_ONLY),
        "installation_date": installation_date_unique_id(GATEWAY),
        "load": f"{GATEWAY}:{sorted(translation_keys())[0]}",
    }[family]
    entity_id = item.register(unique_id, use)
    local_only_sensor.clean_registered_local_only(item.coordinator)
    await hass.async_block_till_done()
    for _ in range(3):
        await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    registry = er.async_get(hass)
    assert registry.async_get(entity_id) is not None
    offered = use in {"untouched", "active"}
    assert (item.issue is not None) is offered
    removed = await cleanup.async_remove_selected(hass, ENTRY, TARGET, [entity_id])
    assert removed == int(offered)
    assert (registry.async_get(entity_id) is None) is offered
    if offered:
        assert item.issue is None and item.marker is None
        assert cleanup.diagnostics(item.coordinator)["removed"] == 1


@pytest.mark.parametrize(
    "before",
    [(WEB_KIND,), (WEB_KIND, LOCAL_KIND), (LOCAL_KIND,), (CLOUD_KIND, LOCAL_KIND)],
)
async def test_three_entries_after_a_change_to_the_app(
    hass, plant, freezer, before
) -> None:
    """OA-I-18, OA-11b-S13 (BA-1, changed expectation for L→A and AL→A):
    after O→A, OL→A, L→A and AL→A an active, a renamed and an untouched
    local single entry stay registered; the untouched one is offered
    ticked, the active one untouched by anybody in the third group (OA-UX3,
    AENDERUNGEN 0f no. 23, not ticked), and the button removes only the
    selection. When the local access comes back (A→AL) its entry returns
    under the same entity ID (Home Assistant keeps deleted entries for a
    limited time)."""
    item = plant(before)
    lists = SimpleNamespace(read_paths=frozenset({APP_ONLY}))
    active = item.register(single(APP_ONLY), "active")
    renamed = item.register(single("/heatSources/eHeater/powerElecActual"), "renamed")
    untouched = item.register(single("/heatSources/dhw/cylinderTemperature"))
    with patch.object(cleanup, "async_load_web_catalog", return_value=lists):
        await item.start()
        assert item.marker is None or before == (WEB_KIND,)
        item.configure((CLOUD_KIND,))
        await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
        await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
        found = await cleanup.async_offered(hass, ENTRY, TARGET)
        assert found.no_source == (untouched,)
        assert found.active_untouched == (active,)
        assert item.issue.translation_placeholders == {"count": "2"}
        await cleanup.async_remove_selected(hass, ENTRY, TARGET, [untouched])
    registry = er.async_get(hass)
    assert registry.async_get(active) and registry.async_get(renamed)
    assert registry.async_get(untouched) is None
    back = item.register(single("/heatSources/dhw/cylinderTemperature"))
    assert back == untouched


@pytest.mark.parametrize("kind", [CLOUD_KIND, WEB_KIND])
async def test_only_a_way_that_moves_entries_hands_over_at_setup(hass, kind) -> None:
    """OA-11b-S16 (LO-2, 8C-c, BA-1): at setup the entry of a path the cloud
    offers with a unique successor is handed over only under a way that
    moves entries (the app); under the Open Web API it stays the local
    single entity, fed by that cloud. Since nothing is removed any more
    (BA-1), this is what tells the LO-2 guard of the setup apart."""
    entry = MockConfigEntry(domain=DOMAIN, entry_id="handover-entry")
    entry.add_to_hass(hass)
    snapshot = SimpleNamespace(connections={"cloud": SimpleNamespace(kind=kind)})
    coordinator = SimpleNamespace(
        hass=hass,
        config_entry=entry,
        gateway=SimpleNamespace(gateway_id=GATEWAY),
        local_selection=SimpleNamespace(),
        source=SimpleNamespace(
            connection=SimpleNamespace(
                connection_id="cloud", runtime=SimpleNamespace(snapshot=snapshot)
            )
        ),
        resources={
            ROOM: parse_resource(
                {
                    "id": ROOM,
                    "type": "floatValue",
                    "value": 21.0,
                    "unitOfMeasure": "C",
                    "writeable": False,
                }
            )
        },
    )
    registry = er.async_get(hass)
    entity_id = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        single(ROOM),
        config_entry=entry,
        capabilities={"state_class": "measurement"},
    ).entity_id
    registry.async_update_entity_options(entity_id, DOMAIN, {"native_unit": "°C"})
    with patch.object(local_only_heal, "heal_registered"):  # has tests of its own
        local_only_sensor.clean_registered_local_only(coordinator)
    moved = registry.async_get(entity_id).unique_id != single(ROOM)
    assert moved is (kind == CLOUD_KIND)


# ------------------------------------------------------------- the button


async def test_the_repair_lists_and_removes_only_what_is_selected(
    hass, plant, freezer
) -> None:
    """OA-I-28, OA-11b-S14 (rule 6, rule 7): the list appears only in the
    repair flow; the entries without a source are selected, the group
    "unit does not fit" (8C-c) only when ticked; each is checked again
    right before it is removed. OA-UX3 (M-OA-UX3-7): a choice that leaves
    entries ends the flow without removing the note."""
    room = ROOM
    item = plant()
    item.coordinator.resources = {
        room: parse_resource(
            {
                "id": room,
                "type": "floatValue",
                "value": 21.0,
                "unitOfMeasure": "C",
                "writeable": False,
            }
        )
    }
    lone = item.register(single(APP_ONLY))
    aside = item.register(single(room), "active")
    er.async_get(hass).async_update_entity_options(aside, DOMAIN, {"native_unit": "K"})
    await item.start()
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    issue = item.issue
    assert issue is not None and issue.translation_placeholders == {"count": "2"}
    flow = await async_create_fix_flow(hass, issue.issue_id, issue.data)
    assert isinstance(flow, EntitiesWithoutSourceRepairFlow)
    flow.hass = hass
    form = await flow.async_step_init()
    assert form["type"] is FlowResultType.FORM
    defaults = {str(key): key.default() for key in form["data_schema"].schema}
    assert defaults == {"remove": [lone], "remove_unit_mismatch": []}
    done = await flow.async_step_confirm(
        {"remove": [lone, "sensor.not_offered"], "remove_unit_mismatch": []}
    )
    # OA-UX3: what is left keeps the notice (an abort; HA deletes it on
    # every other end of the flow).
    assert done["type"] is FlowResultType.ABORT
    assert done["reason"] == "entities_without_source_kept"
    assert done["description_placeholders"] == {"count": "1"}
    registry = er.async_get(hass)
    assert registry.async_get(lone) is None and registry.async_get(aside)
    assert item.issue is not None  # the other group is left
    flow = await async_create_fix_flow(hass, issue.issue_id, issue.data)
    flow.hass = hass
    await flow.async_step_confirm({"remove_unit_mismatch": [aside]})
    assert registry.async_get(aside) is None
    assert item.issue is None and item.marker is None


async def test_the_repair_aborts_when_nothing_is_left_or_unknown(
    hass, plant, freezer
) -> None:
    """OA-11b-S15 (rule 6): a plant that is not running or not healthy
    offers nothing; once the entries are gone the notice goes."""
    item = plant()
    entity_id = item.register(single(APP_ONLY))
    await item.start()
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    issue = item.issue
    flow = await async_create_fix_flow(hass, issue.issue_id, issue.data)
    flow.hass = hass
    item.coordinator.last_update_success = False
    assert (await flow.async_step_init())["reason"] == (
        "entities_without_source_unknown"
    )
    item.coordinator.last_update_success = True
    er.async_get(hass).async_remove(entity_id)
    assert (await flow.async_step_init())["reason"] == "entities_without_source_gone"
    assert item.issue is None


# ------------------------------------------- OA-UX3: active, but untouched


def _touch(hass, entity_id: str, use: str) -> list:
    """Customise the enabled entry, disable it by its device or use it in an
    automation, a script, a scene or a group; the patches to start (Home
    Assistant's helpers)."""
    registry = er.async_get(hass)
    changes = {
        "renamed": {"name": "My reading"},
        "icon": {"icon": "mdi:flash"},
        "hidden": {"hidden_by": er.RegistryEntryHider.USER},
    }
    if use == "area":
        changes[use] = {"area_id": ar.async_get(hass).async_create("Cellar").id}
    if use == "labelled":
        label = lr.async_get(hass).async_create("Heating").label_id
        changes[use] = {"labels": {label}}
    if use in changes:
        registry.async_update_entity(entity_id, **changes[use])
    if use == "device":  # Home Assistant derives the disabler from the device
        devices = dr.async_get(hass)
        device = devices.async_get_or_create(
            config_entry_id=registry.async_get(entity_id).config_entry_id,
            identifiers={(DOMAIN, "e16-device")},
        )
        registry.async_update_entity(entity_id, device_id=device.id)
        devices.async_update_device(device.id, disabled_by=dr.DeviceEntryDisabler.USER)
        disabled = registry.async_get(entity_id).disabled_by
        assert disabled is er.RegistryEntryDisabler.DEVICE

    def users(_hass, found):
        return [f"{use}.heating"] if found == entity_id else []

    lookups = {
        "automation": "homeassistant.components.automation.automations_with_entity",
        "script": "homeassistant.components.script.scripts_with_entity",
        "group": "homeassistant.components.group.groups_with_entity",
    }
    if use in lookups:
        hass.config.components.add(use)
        return [patch(lookups[use], side_effect=users)]
    if use == "scene":
        hass.config.components.add(use)
        return [patch.object(ha_scene, "scenes_with_entity", side_effect=users)]
    if use == "scene_unknown":  # the scenes run, their platform is not loaded
        hass.config.components.add("scene")
        return [patch.dict(sys.modules, {ha_scene.__name__: None})]
    if use == "group_helper":  # a group made in the user interface
        MockConfigEntry(
            domain="group",
            title="Heating sensors",
            options={"group_type": "sensor", "entities": [entity_id], "type": "max"},
        ).add_to_hass(hass)
    # In doubt in use: a lookup that fails keeps the entry out.
    if use == "scene_fails":
        hass.config.components.add("scene")
        return [patch.object(ha_scene, "scenes_with_entity", side_effect=RuntimeError)]
    if use == "group_fails":
        hass.config.components.add("group")
        return [patch(lookups["group"], side_effect=RuntimeError)]
    if use == "helper_fails":
        return [patch.object(cleanup, "_group_members", side_effect=RuntimeError)]
    return []


@pytest.mark.parametrize(
    "use",
    [
        "active",
        "renamed",
        "icon",
        "hidden",
        "area",
        "labelled",
        "device",
        "automation",
        "script",
        "scene",
        "scene_unknown",
        "group",
        "group_helper",
        "scene_fails",
        "group_fails",
        "helper_fails",
    ],
)
async def test_an_active_untouched_entry_is_the_third_group(
    hass, plant, freezer, use
) -> None:
    """OA-UX3-S17 (AENDERUNGEN 0f no. 23, RV-OA-UX3 round 3 W-1, W-2): an
    enabled entry without a source that nobody named, gave an icon, hid, put
    in an area or labelled and that no automation, script, scene or group
    uses is offered in the third group, after two healthy checks at least
    24 h apart like the other groups; each of these keeps it out (in use,
    never offered), so does a device that disabled it, a group helper made
    in the user interface on every release (RV-OA-UX3 round 4 W-1), scenes
    whose platform is not loaded and a lookup of scenes, groups or group
    helpers that fails (in doubt in use)."""
    item = plant()
    entity_id = item.register(single(APP_ONLY), "active")
    patches = _touch(hass, entity_id, use)
    for item_patch in patches:
        item_patch.start()
    try:
        await item.start()
        assert item.issue is None  # the first check only counts
        await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
        found = await cleanup.async_offered(hass, ENTRY, TARGET)
    finally:
        for item_patch in patches:
            item_patch.stop()
    offered = use == "active"
    assert found is not None and found.no_source == ()
    assert found.active_untouched == ((entity_id,) if offered else ())
    assert (item.issue is not None) is offered
    if offered:
        assert item.issue.translation_placeholders == {"count": "1"}
    assert cleanup.diagnostics(item.coordinator)["active_untouched"] == int(offered)
    assert er.async_get(hass).async_get(entity_id) is not None


async def test_the_third_group_is_never_ticked(hass, plant, freezer) -> None:
    """OA-UX3-S18 (AENDERUNGEN 0f no. 23): the repair lists the third group
    with nothing ticked; Submit without a choice removes none of it, and
    only the ticked entry of the group is removed (the rest keeps the
    note)."""
    item = plant()
    lone = item.register(single(APP_ONLY))
    first = item.register(single("/heatSources/eHeater/powerElecActual"), "active")
    second = item.register(single("/heatSources/dhw/cylinderTemperature"), "active")
    await item.start()
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    issue = item.issue
    assert issue.translation_placeholders == {"count": "3"}
    flow = await async_create_fix_flow(hass, issue.issue_id, issue.data)
    flow.hass = hass
    form = await flow.async_step_init()
    defaults = {str(key): key.default() for key in form["data_schema"].schema}
    assert defaults == {"remove": [lone], "remove_active": []}
    done = await flow.async_step_confirm({"remove": [lone], "remove_active": []})
    registry = er.async_get(hass)
    assert registry.async_get(lone) is None
    assert registry.async_get(first) and registry.async_get(second)
    assert done["reason"] == "entities_without_source_kept"
    assert done["description_placeholders"] == {"count": "2"}
    flow = await async_create_fix_flow(hass, issue.issue_id, issue.data)
    flow.hass = hass
    done = await flow.async_step_confirm(
        {"remove_active": [first, "sensor.not_offered"]}
    )
    assert registry.async_get(first) is None and registry.async_get(second)
    assert done["description_placeholders"] == {"count": "1"}
    assert item.issue.translation_placeholders == {"count": "1"}
    assert cleanup.diagnostics(item.coordinator)["removed"] == 2


async def test_a_selection_outside_the_third_group_removes_nothing(
    hass, plant, freezer
) -> None:
    """OA-UX3-S19 (AENDERUNGEN 0f no. 23): an entry in use that is named in
    the field of the third group is not removed (only what the group
    offers), and an entry that became used after the offer is checked again
    right before it is removed."""
    item = plant()
    first = item.register(single(APP_ONLY), "active")
    second = item.register(single("/heatSources/eHeater/powerElecActual"), "active")
    named = item.register(single("/heatSources/dhw/cylinderTemperature"), "renamed")
    await item.start()
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    issue = item.issue
    flow = await async_create_fix_flow(hass, issue.issue_id, issue.data)
    flow.hass = hass
    await flow.async_step_init()
    er.async_get(hass).async_update_entity(second, name="Now mine")
    await flow.async_step_confirm({"remove_active": [first, second, named]})
    registry = er.async_get(hass)
    assert registry.async_get(first) is None
    assert registry.async_get(second) and registry.async_get(named)
    assert item.issue is None


async def test_without_candidates_the_repair_has_no_third_group(
    hass, plant, freezer
) -> None:
    """OA-UX3-S20 (AENDERUNGEN 0f no. 23, BA-1): an enabled entry an
    automation uses is no candidate: the notice and the repair stay as they
    were (one group, count of the untouched entries, no field of the third
    group)."""
    item = plant()
    lone = item.register(single(APP_ONLY))
    used = item.register(single("/heatSources/eHeater/powerElecActual"), "active")
    patches = _touch(hass, used, "automation")
    for item_patch in patches:
        item_patch.start()
    try:
        await item.start()
        await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
        issue = item.issue
        assert issue.translation_placeholders == {"count": "1"}
        flow = await async_create_fix_flow(hass, issue.issue_id, issue.data)
        flow.hass = hass
        form = await flow.async_step_init()
        assert [str(key) for key in form["data_schema"].schema] == ["remove"]
        done = await flow.async_step_confirm(
            {"remove": [lone], "remove_active": [used]}
        )
    finally:
        for item_patch in patches:
            item_patch.stop()
    assert done["type"] is FlowResultType.CREATE_ENTRY
    registry = er.async_get(hass)
    assert registry.async_get(lone) is None and registry.async_get(used)
    assert cleanup.diagnostics(item.coordinator)["active_untouched"] == 0


async def test_a_later_active_candidate_needs_its_own_two_checks(
    hass, plant, freezer
) -> None:
    """OA-UX3-S21 (RV-OA-UX3 round 3 W-2, rule 5 per entry): an enabled,
    untouched entry that comes while another one of the third group is
    offered waits for its own two checks 24 h apart, in the notice and in
    the repair."""
    item = plant()
    first = item.register(single(APP_ONLY), "active")
    await item.start()
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    assert item.issue.translation_placeholders == {"count": "1"}
    second = item.register(single("/heatSources/eHeater/powerElecActual"), "active")
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    offered = await cleanup.async_offered(hass, ENTRY, TARGET)
    assert offered.active_untouched == (first,)
    assert item.issue.translation_placeholders == {"count": "1"}
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    offered = await cleanup.async_offered(hass, ENTRY, TARGET)
    assert offered.active_untouched == tuple(sorted((first, second)))
    assert item.issue.translation_placeholders == {"count": "2"}


# ------------------------------------------------------------- RV-OA-11b


async def test_a_later_candidate_needs_its_own_two_checks(hass, plant, freezer) -> None:
    """OA-11b-S17 (rule 5 per entry, W-2 of RV-OA-11b): the condition has to
    hold for each entry at two checks at least 24 h apart; a candidate that
    comes while another one is offered already waits for its own day, in
    the notice and in the repair."""
    item = plant()
    first = item.register(single(APP_ONLY))
    await item.start()
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    assert item.issue.translation_placeholders == {"count": "1"}
    second = item.register(single("/heatSources/eHeater/powerElecActual"))
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    offered = await cleanup.async_offered(hass, ENTRY, TARGET)
    assert offered.no_source == (first,)
    assert item.issue.translation_placeholders == {"count": "1"}
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    offered = await cleanup.async_offered(hass, ENTRY, TARGET)
    assert offered.no_source == tuple(sorted((first, second)))
    assert item.issue.translation_placeholders == {"count": "2"}
    assert len(item.marker.findings) == 2


def _room_coordinator(hass, resources):
    entry = MockConfigEntry(domain=DOMAIN, entry_id="handover-entry")
    entry.add_to_hass(hass)
    return entry, SimpleNamespace(
        hass=hass,
        config_entry=entry,
        gateway=SimpleNamespace(gateway_id=GATEWAY),
        resources=resources,
    )


def _reading(path, **changes):
    return parse_resource(
        {
            "id": path,
            "type": "floatValue",
            "value": 21.0,
            "unitOfMeasure": "C",
            "writeable": False,
            **changes,
        }
    )


@pytest.mark.parametrize("sensors", [0, 1])
async def test_an_unused_entry_goes_only_when_a_cloud_sensor_shows_it(
    hass, sensors
) -> None:
    """OA-11b-S18 (8C-c, BA-3, KL-6 of RV-OA-11b): an entry the integration
    disabled and nobody uses is removed at the hand-over only when a cloud
    sensor shows its reading now; for a path the cloud offers without any
    sensor (notifications, a structure) it stays, so its deletion is the
    button's (E16)."""
    entry, coordinator = _room_coordinator(hass, {ROOM: _reading(ROOM)})
    registry = er.async_get(hass)
    entity_id = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        single(ROOM),
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    ).entity_id
    found = local_only_sensor._cloud_sensors(coordinator) if sensors else {}
    with patch.object(local_only_sensor, "_cloud_sensors", return_value=found):
        local_only_sensor._remove_registered(coordinator)
    assert (registry.async_get(entity_id) is None) is bool(sensors)


NUMBER_OF_STARTS = "/heatSources/numberOfStarts"


async def test_a_count_without_a_unit_stays_with_its_entity_id(hass) -> None:
    """OA-11b-S19 (task 3, KL-6/KL-7 of RV-OA-11b, BA-3, INV-01): a local
    count without a unit (heatSources:numberOfStarts) never stores a native
    unit, so the cloud's sensor cannot continue it. In use, it stays the
    entity of its reading when the app joins: same unique ID and entity ID,
    the cloud reading its second source (KEEP), no sensor of the cloud
    beside it. Before, it was removed and the cloud's sensor came with a
    new entity ID."""
    resource = parse_resource(
        {
            "id": NUMBER_OF_STARTS,
            "type": "floatValue",
            "value": 1234,
            "writeable": False,
        }
    )
    entry, coordinator = _room_coordinator(hass, {NUMBER_OF_STARTS: resource})
    registry = er.async_get(hass)
    entity_id = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        single(NUMBER_OF_STARTS),
        config_entry=entry,
        suggested_object_id="heating_heat_generator_number_of_starts",
    ).entity_id
    assert local_only_sensor._cloud_sensors(coordinator)[NUMBER_OF_STARTS]
    local_only_sensor._remove_registered(coordinator)
    record = registry.async_get(entity_id)
    assert record is not None and record.unique_id == single(NUMBER_OF_STARTS)
    assert entity_id == "sensor.heating_heat_generator_number_of_starts"
    assert cleanup.verdict_for(coordinator, NUMBER_OF_STARTS) == cleanup.KEEP
    assert local_only_sensor.keeps_local_entity(coordinator, NUMBER_OF_STARTS)


async def test_the_successors_of_a_path_are_built_once(hass) -> None:
    """OA-11b-S20 (W-1 and KL-R2-2 of RV-OA-11b): the verdict of a kept
    entry, asked at every update, builds the cloud's descriptions of the
    whole plant (as the setup and the check do) once while every resource
    stays; a changed resource builds them again, once."""
    others = {
        f"/heatSources/x{n}/reading": _reading(f"/heatSources/x{n}/reading")
        for n in range(50)
    }
    entry, coordinator = _room_coordinator(hass, {**others, ROOM: _reading(ROOM)})
    registry = er.async_get(hass)
    registry.async_get_or_create("sensor", DOMAIN, single(ROOM), config_entry=entry)
    build = sensor.build_sensor_descriptions
    sizes: list[int] = []

    def counted(resources, **kwargs):
        sizes.append(len(resources))
        return build(resources, **kwargs)

    with patch.object(sensor, "build_sensor_descriptions", counted):
        verdicts = {cleanup.verdict_for(coordinator, ROOM) for _ in range(5)}
        assert sizes == [51]
        coordinator.resources[ROOM] = _reading(ROOM, value=22.0)
        cleanup.verdict_for(coordinator, ROOM)
        cleanup.verdict_for(coordinator, ROOM)
    assert sizes == [51, 51]
    assert verdicts == {cleanup.KEEP}


@pytest.mark.parametrize(
    "fixtures",
    [
        ("captures/k40-cloud-2026-11-05.json",),
        ("rrc/ct200-shapes.json",),
        ("captures/k40-cloud-2026-11-05.json", "rrc/ct200-shapes.json"),
    ],
    ids=["k40", "ct200", "both"],
)
async def test_the_successors_of_one_path_are_those_of_the_whole_plant(
    hass, fixtures
) -> None:
    """OA-11b-S26 (KL-R2-2 of RV-OA-11b): over a large plant (the K40 heat
    pump with its whole cloud tree, a CT200 with its shapes) the cloud's
    sensors built from one resource with the plant as context
    (``successors_of``, the verdict while running) are those of the whole
    plant's build (``path_successors``, the setup and the check) for every
    path, so both judge an entry alike; also both trees in one plant (about
    700 resources)."""
    tree = {path: item for name in fixtures for path, item in load_tree(name).items()}
    _, coordinator = _room_coordinator(hass, tree)
    whole = cleanup.path_successors(coordinator)
    assert len(tree) > 100 and len(whole) > 50, (len(tree), len(whole))
    differ = {}
    for path in tree:
        one = sorted(cleanup.successors_of(coordinator, path), key=repr)
        if one != sorted(whole.get(path, []), key=repr):
            differ[path] = (one, whole.get(path, []))
    assert not differ, differ


async def test_the_successors_are_kept_per_entry_until_it_unloads(hass) -> None:
    """OA-11b-S26 (KL-R2-2 of RV-OA-11b): the store of the cloud's sensors
    of a path belongs to one entry (two entries of the same gateway never
    share it) and goes when that entry unloads."""
    resources = {ROOM: _reading(ROOM)}
    entry, coordinator = _room_coordinator(hass, resources)
    other = MockConfigEntry(domain=DOMAIN, entry_id="other-entry")
    other.add_to_hass(hass)
    second = SimpleNamespace(
        hass=hass,
        config_entry=other,
        gateway=SimpleNamespace(gateway_id=GATEWAY),
        resources={ROOM: _reading(ROOM)},
    )
    build = sensor.build_sensor_descriptions
    sizes: list[int] = []

    def counted(found, **kwargs):
        sizes.append(len(found))
        return build(found, **kwargs)

    with patch.object(sensor, "build_sensor_descriptions", counted):
        for _ in range(2):
            cleanup.successors_of(coordinator, ROOM)
            cleanup.successors_of(second, ROOM)
        assert sizes == [1, 1]
        await entry._async_process_on_unload(hass)
        cleanup.successors_of(second, ROOM)
        assert sizes == [1, 1]
        cleanup.successors_of(coordinator, ROOM)
    assert sizes == [1, 1, 1]
    assert set(hass.data[cleanup._SUCCESSORS]) == {
        ("handover-entry", GATEWAY),
        ("other-entry", GATEWAY),
    }


async def test_a_stopped_coordinator_of_home_assistant_counts_as_stopped(
    hass,
) -> None:
    """OA-11b-S27 (KL-R2-5 of RV-OA-11b): ``_stopped`` reads what Home
    Assistant's own coordinator sets in ``async_shutdown``, so a renamed
    attribute in a later Home Assistant shows here (S24 uses stand-ins)."""
    coordinator = DataUpdateCoordinator(
        hass,
        logging.getLogger(__name__),
        config_entry=None,
        name="e16",
        update_interval=None,
    )
    assert not cleanup._stopped(coordinator)
    await coordinator.async_shutdown()
    assert cleanup._stopped(coordinator)


async def test_more_candidates_than_the_marker_keeps_still_offer(
    hass, plant, freezer, caplog
) -> None:
    """OA-11b-S28 (KL-R2-1 of RV-OA-11b): with more candidates than
    MAX_FINDINGS the marker keeps the oldest MAX_FINDINGS first findings and
    stays storable (no error, no warning); a day later those are offered,
    and a candidate beyond them counts as new."""
    caplog.set_level(logging.WARNING, logger=cleanup.__name__)
    item = plant((WEB_KIND,))
    for n in range(MAX_FINDINGS + 40):
        item.register(single(f"/heatSources/oa11b{n}/powerElecActual"))
    await item.start()
    marker = item.marker
    assert marker is not None and len(marker.findings) == MAX_FINDINGS
    assert CleanupMarker.from_data(marker.to_data()) == marker
    await later(hass, freezer, cleanup.CHECK_INTERVAL.total_seconds())
    offered = await cleanup.async_offered(hass, ENTRY, TARGET)
    assert offered is not None and offered.count == MAX_FINDINGS
    assert item.issue.translation_placeholders == {"count": str(MAX_FINDINGS)}
    assert len(item.marker.findings) == MAX_FINDINGS
    assert {key for key, _ in item.marker.findings} == {
        key for key, _ in marker.findings
    }
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


@pytest.mark.parametrize(
    ("local", "feeds", "offered", "kept", "form", "view", "expected"),
    [
        (False, False, False, False, False, False, True),
        (True, False, False, False, False, False, False),
        (False, True, False, False, False, False, False),
        (False, False, True, True, True, False, False),
        (False, False, True, True, False, False, True),
        (False, False, True, False, True, False, True),
        (False, False, False, False, False, True, False),
    ],
    ids=[
        "no-source",
        "local-access",
        "cloud-feeds",
        "kept-cloud-path",
        "kept-without-form",
        "cloud-path-not-kept",
        "plant-view",
    ],
)
async def test_a_local_single_entity_without_any_source_says_so(
    hass, monkeypatch, local, feeds, offered, kept, form, view, expected
) -> None:
    """OA-11b-S22 (plan 3.16, E16, BA-1): a local single entity of a removed
    local access stays an object, unavailable without a source (reason
    no_source) at once, as the stand-in a reload or new start builds for its
    entry, but only while no source of the plant delivers it: a configured
    local access, a cloud that feeds local single entities (BA-2), a cloud
    that keeps it as the entity of a path it offers (D19) with a form to show
    (as a new start builds it) or the local plant view each are one; a path
    the cloud offers without keeping the entry, or without a form (a list of
    parts), is none (its entry stays, BA-1, without a source)."""
    coordinator = coordinator_with(hass, [])
    if offered:
        coordinator.resources[HOT_GAS] = _reading(HOT_GAS)
    monkeypatch.setattr(local_only_sensor, "_plant_view", lambda c: c if view else None)
    monkeypatch.setattr(
        type(coordinator.local_selection),
        "has_configured_local_access",
        property(lambda _self: local),
    )
    monkeypatch.setattr(local_only_sensor, "cloud_feeds_local_only", lambda _c: feeds)
    monkeypatch.setattr(local_only_sensor, "keeps_local_entity", lambda _c, _p: kept)
    shown = definition_for(HOT_GAS) if form else None
    monkeypatch.setattr(local_only_sensor, "_cloud_definition", lambda _c, _p: shown)
    entity = local_only_sensor.BoschBuderusLocalOnlySensor(
        coordinator, HOT_GAS, definition_for(HOT_GAS)
    )
    assert entity.sourceless is expected
    # With a reading to show it is available only with a source.
    monkeypatch.setattr(type(entity), "_shape", lambda _self: (21.0, None, None))
    assert entity.available is not expected
