"""The privacy of the network paths for every source (Plan 3.19, B-026;
package OA-PRIV).

The Open Web API offers ``/gateway/eth/mac`` and ``/gateway/eth/ip/ipv4`` on
a K40 gateway, the Wi-Fi addresses and network name on a K30 and K40
gateway; the app cloud reads them as well. One rule applies to every access
(``resource_privacy.is_private_path``): such a path never becomes an entity,
a diagnosis value, an inventory value or a log text.

The plant of the mode harness (tests/helpers/mode_harness.py) runs in every
mode with a marker as the value of each path at all three servers: the app
cloud, the local interface and the Open Web API (K40, and K30 through a
simulator of that profile). Every channel of tests/helpers/privacy_markers.py
is searched: states, attributes, restore data, the device registry, the
diagnostics of the entry and of each device, the anonymized inventory, every
stored file (the discovery inventory, written as when Home Assistant stops),
repairs, the log of every logger at DEBUG and every state change of the run
(old and new state with their attributes: a value shown only for a moment).
The marker is synthetic (no real address).
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any, Final

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_FINAL_WRITE, EVENT_STATE_CHANGED
from homeassistant.core import Event, callback
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.entity_keys import semantic_key
from custom_components.bosch_buderus_heating.open_web_api import (
    _spec_k30_web,
    _spec_k40_web,
)
from custom_components.bosch_buderus_heating.pointt import Resource
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.resource_privacy import is_private_path
from tests.helpers import local_answers
from tests.helpers import mode_harness as harness_module
from tests.helpers.oa_ll_runs import RequestBook
from tests.helpers.open_web_api_server import SimulatedOpenWebApi, default_gateway
from tests.helpers.privacy_markers import (
    MARKER,
    assert_no_markers,
    capture_all_logs,
    device_rows,
    diagnostics_channels,
    issue_channel,
    log_channel,
    restore_channel,
    state_channels,
    storage_channel,
)
from tests.models.configuration_model import KEY
from tests.test_open_web_api_recovery import running

pytestmark = pytest.mark.usefixtures("socket_enabled")

ETH_MAC: Final = "/gateway/eth/mac"
ETH_IPV4: Final = "/gateway/eth/ip/ipv4"
WIFI_SSID: Final = "/gateway/wifi/ssid"
# The three paths of the plan (B-026) and the Wi-Fi addresses beside them.
PLAN_PATHS: Final = (ETH_MAC, ETH_IPV4, WIFI_SSID)
PATHS: Final = (*PLAN_PATHS, "/gateway/wifi/ip/ipv4", "/gateway/wifi/mac")
# R-39 (gateway_admin.NETWORK_PATHS): the Wi-Fi addresses are opt-in
# diagnostic sensors, created disabled, from every cloud; their value is in no
# channel while they are off.
OPT_IN_ROWS: Final = (":gateway:wifi:ip:ipv4", ":gateway:wifi:mac")
# Half an hour of each mode: the start reads every path once, and the local
# readings age out and are read again (longer runs of up to three hours show
# the same). With the old bridge a parked wake at once of the local scheduler
# ended only at the next step end, and its spin guard failed OL with the
# Ethernet paths at about 2217 s (FIX-LP; the harness lets it end on its way).
RUN_SECONDS: Final = 1800.0
# (mode, gateway type of the Open Web API)
CASES: Final = (
    ("A", "k40"),
    ("L", "k40"),
    ("AL", "k40"),
    ("O", "k40"),
    ("OL", "k40"),
    ("O", "k30"),
    ("OL", "k30"),
)


def _marker(path: str) -> str:
    return MARKER + path.strip("/").replace("/", "-")


def _web_document(path: str) -> dict[str, Any]:
    """The answer of the Open Web API in the shape of its specification."""
    if path == WIFI_SSID:
        return {
            "id": path,
            "type": "apList",
            "writeable": 0,
            "values": [{"ssid": _marker(path), "strength": "-50", "secType": "wpa2"}],
        }
    return {"id": path, "type": "stringValue", "writeable": 0, "value": _marker(path)}


def _with_marked_paths(tree: dict[str, Resource]) -> dict[str, Resource]:
    """The app plant with a marked value at every path, below its folders."""
    tree = dict(tree)
    for path in PATHS:
        tree[path] = parse_resource(
            {"id": path, "type": "stringValue", "writeable": 0, "value": _marker(path)}
        )
        parts = path.strip("/").split("/")
        for depth in range(1, len(parts)):
            parent = "/" + "/".join(parts[:depth])
            child = "/" + "/".join(parts[: depth + 1])
            current = tree.get(parent)
            children = [item.path for item in current.references] if current else []
            if child not in children:
                children.append(child)
            tree[parent] = parse_resource(
                {
                    "id": parent,
                    "type": "refEnum",
                    "references": [{"id": item} for item in children],
                }
            )
    return tree


def _readings(spec: Any) -> list[str]:
    """The GET paths of a positive list below the Ethernet port or the Wi-Fi
    of the gateway that answer a value (no folder)."""
    return sorted(
        path
        for path, operation in spec.OPERATIONS.items()
        if path.startswith(("/gateway/eth/", "/gateway/wifi/"))
        and "RefEnum" not in json.dumps(operation["response"])
    )


def test_the_network_paths_of_every_positive_list_are_private() -> None:
    """OA-PRIV-S01 (B-026): the paths of the plan and every reading below the
    Ethernet port and the Wi-Fi in the positive lists of K30 and K40 are
    private by the one rule of every source; readings of the plant are not."""
    k40, k30 = _readings(_spec_k40_web), _readings(_spec_k30_web)
    assert {ETH_MAC, ETH_IPV4, WIFI_SSID} <= set(k40)
    assert WIFI_SSID in k30 and ETH_MAC not in k30
    for path in (*PLAN_PATHS, *k40, *k30):
        assert is_private_path(path), path
    for path in (
        "/heatingCircuits/hc1/operationMode",
        "/system/sensors/temperatures/outdoor_t1",
        "/gateway/versionFirmware",
        "/gateway/wifi/versionFirmware",
    ):
        assert not is_private_path(path), path


@pytest.mark.parametrize(("mode", "kind"), CASES)
async def test_no_network_path_reaches_a_channel(
    hass: Any,
    enable_custom_integrations: Any,
    hass_storage: Any,
    tmp_path: Any,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    kind: str,
) -> None:
    """OA-PRIV-S02 (B-026): with a marker as the value of the Ethernet and
    Wi-Fi addresses and the network name at all three servers, no channel of
    any mode (A, L, AL, O and OL, the Open Web API of a K40 and a K30
    gateway) shows a marker, and none of the paths of the plan has an entity
    row. The access of the mode read the paths it is offered (app cloud and
    the Open Web API of a K40: the Ethernet port too; K30: the Wi-Fi only);
    the local access reads none of them. A marker shown for a moment only (a
    state or attribute written and replaced again) is found among the state
    changes of the run (Nachrunde 1)."""
    capture_all_logs(caplog)
    plant = harness_module.PLANTS["k40_cloud"]
    build = plant.build

    def marked_plant() -> Any:
        cloud = build()
        cloud.tree = _with_marked_paths(cloud.tree)
        return cloud

    monkeypatch.setitem(
        harness_module.PLANTS,
        "k40_cloud",
        dataclasses.replace(plant, build=marked_plant),
    )
    for path in PATHS:
        monkeypatch.setitem(
            local_answers.TYPED,
            path,
            {"type": "stringValue", "writeable": 0, "value": _marker(path)},
        )
    harness = harness_module.mode_harness(
        hass, mode, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    if kind == "k30":
        replaced = harness.simulator
        harness.simulator = SimulatedOpenWebApi(
            profile="k30-web",
            clock=harness.clock,
            gateways=[
                default_gateway(
                    gateway_id=harness_module.GATEWAY_ID, gateway_type="k30"
                )
            ],
            keys={KEY: "valid"},
        )
        harness.bridge.busy = [
            check for check in harness.bridge.busy if check != replaced.busy
        ] + [harness.simulator.busy]
    simulator = harness.simulator
    offered = [path for path in PATHS if simulator.contract.match(path) is not None]
    for path in offered:
        simulator.gateway.add(_web_document(path))
    # Every state change of the run, old and new state with their attributes.
    changes: list[str] = []

    @callback
    def record(event: Event[Any]) -> None:
        for key in ("old_state", "new_state"):
            if (state := event.data.get(key)) is not None:
                changes.append(json.dumps(state.as_dict(), default=str))

    stop_recording = hass.bus.async_listen(EVENT_STATE_CHANGED, record)
    async with harness:
        await harness.advance(RUN_SECONDS, step=60)
        # Every store writes what it holds, as when Home Assistant stops (the
        # discovery inventory saves with a delay).
        hass.bus.async_fire(EVENT_HOMEASSISTANT_FINAL_WRITE)
        await hass.async_block_till_done()
        entry = harness.entry
        assert entry is not None and harness.app is not None
        channels = {
            **state_channels(hass),
            "restore": await restore_channel(hass, hass_storage),
            **await diagnostics_channels(hass, entry),
            "devices": json.dumps(device_rows(hass, entry.entry_id)),
            "issues": issue_channel(hass),
        }
        rows = {
            item.unique_id: item.disabled_by
            for item in er.async_entries_for_config_entry(
                er.async_get(hass), entry.entry_id
            )
        }
        web = {path: simulator.count(path) for path in PATHS}
        app = {path: harness.app.requested(path) for path in PATHS}
        local = {
            path: sum(read.path == path for read in harness.local.reads)
            for path in PATHS
        }
    stop_recording()
    assert changes
    channels["storage"] = storage_channel(hass_storage)
    channels["log"] = log_channel(caplog)
    channels["events"] = "\n".join(changes)
    assert_no_markers(channels)
    assert not simulator.schema_problems
    simulator.assert_only_offered_paths()
    network = {
        unique_id: disabled_by
        for unique_id, disabled_by in rows.items()
        if ":gateway:eth" in unique_id or ":gateway:wifi" in unique_id
    }
    assert all(unique_id.endswith(OPT_IN_ROWS) for unique_id in network), network
    assert all(
        disabled_by is er.RegistryEntryDisabler.INTEGRATION
        for disabled_by in network.values()
    ), network
    # The values reached the integration: the access of the mode read them.
    if "A" in mode:
        assert all(app[path] for path in PATHS), app
    else:
        assert not any(app.values()), app
    if "O" in mode:
        assert all(web[path] for path in offered), web
        assert (ETH_MAC in offered) is (kind == "k40")
    else:
        assert not any(web.values()), web
    assert not any(local.values()), local


# OA-5a-N4 (plan 3.19, AENDERUNGEN 0f Nr. 19): three hours of a mode.
QUIET_RUN: Final = 3 * 3600.0


@pytest.mark.parametrize("mode", ["O", "OL", "A"])
async def test_the_open_web_api_reads_a_private_path_once(
    hass: Any,
    enable_custom_integrations: Any,
    hass_storage: Any,
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
) -> None:
    """OA-5a-N4-S22 (plan 3.19, the quota): nothing of the plant needs the Ethernet
    address of a K40 gateway, so the Open Web API reads it once, with the
    discovery, and no cycle of three hours reads it again (before: every
    cycle of the settings). An enabled entity of a private path (the Wi-Fi
    opt-in, R-39) brings it back into the groups. The app cloud reads as
    before: periodically."""
    plant = harness_module.PLANTS["k40_cloud"]
    build = plant.build

    def marked_plant() -> Any:
        cloud = build()
        cloud.tree = _with_marked_paths(cloud.tree)
        return cloud

    monkeypatch.setitem(
        harness_module.PLANTS,
        "k40_cloud",
        dataclasses.replace(plant, build=marked_plant),
    )
    harness = harness_module.mode_harness(
        hass, mode, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    simulator = harness.simulator
    for path in PATHS:
        if simulator.contract.match(path) is not None:
            simulator.gateway.add(_web_document(path))
    book = RequestBook.attach(harness)
    async with harness:
        await harness.advance(QUIET_RUN, step=60)
        reads = {
            path: [row.purpose for row in book.rows if path in (row.path, *row.paths)]
            for path in PATHS
        }
        if "O" not in mode:
            assert harness.app is not None
            assert harness.app.requested(ETH_MAC) > 1
            assert not any(reads.values()), reads
            return
        assert reads[ETH_MAC] == reads[ETH_IPV4] == ["discovery"], reads
        assert all(len(purposes) <= 1 for purposes in reads.values()), reads
        coordinator = running(harness)
        grouped = {
            path for paths in coordinator._paths_by_group.values() for path in paths
        }
        assert not {ETH_MAC, ETH_IPV4} & grouped
        assert harness.entry is not None
        er.async_get(hass).async_get_or_create(
            "sensor",
            DOMAIN,
            f"{coordinator.gateway.gateway_id}:{semantic_key(ETH_MAC, None)}",
            config_entry=harness.entry,
        )
        # A disabled entity does not count (the opt-in rows are created so).
        er.async_get(hass).async_get_or_create(
            "sensor",
            DOMAIN,
            f"{coordinator.gateway.gateway_id}:{semantic_key(ETH_IPV4, None)}",
            config_entry=harness.entry,
            disabled_by=er.RegistryEntryDisabler.USER,
        )
        coordinator._rebuild_poll_groups()
        grouped = {
            path for paths in coordinator._paths_by_group.values() for path in paths
        }
        assert ETH_MAC in grouped
        assert ETH_IPV4 not in grouped


# R-39 (source-neutral): the Wi-Fi opt-in rows and the time after the switch;
# the hourly group is read every hour under O, every four hours under OL.
WIFI_PATHS: Final = ("/gateway/wifi/ip/ipv4", "/gateway/wifi/mac")
WIFI_RUN: Final = 3 * 3600.0
# The first reading of a switched-on row comes with the start reads of the
# reload that switching it on starts.
WIFI_FIRST_SECONDS: Final = 1800.0


def _assert_wifi_shown(shown: dict[str, list[str]]) -> None:
    """Each switched-on row shows its value and keeps it: once shown, no
    start wipes it again (its value is never stored)."""
    for entity_id, states in shown.items():
        values = [state for state in states if state.startswith(MARKER)]
        assert values, (entity_id, states)
        after = states[states.index(values[0]) :]
        assert set(after) == {values[0]}, (entity_id, states)


@pytest.mark.parametrize("wifi", [False, True], ids=["wifi_off", "wifi_on"])
@pytest.mark.parametrize("mode", ["O", "OL", "A"])
async def test_a_switched_on_wifi_row_is_read_periodically(
    hass: Any,
    enable_custom_integrations: Any,
    hass_storage: Any,
    tmp_path: Any,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    wifi: bool,
) -> None:
    """OA-5a-N4-S22 (R-39 for every source): a switched-on Wi-Fi opt-in row
    is read under O and OL with the next cycle and then periodically (the
    hourly group), and keeps showing its value; switched off, its path stays
    at the one reading of the discovery. Under A the app reads it as
    before."""
    plant = harness_module.PLANTS["k40_cloud"]
    build = plant.build

    def marked_plant() -> Any:
        cloud = build()
        cloud.tree = _with_marked_paths(cloud.tree)
        return cloud

    monkeypatch.setitem(
        harness_module.PLANTS,
        "k40_cloud",
        dataclasses.replace(plant, build=marked_plant),
    )
    harness = harness_module.mode_harness(
        hass, mode, hass_storage=hass_storage, tmp_path=tmp_path, source_on=True
    )
    simulator = harness.simulator
    for path in PATHS:
        if simulator.contract.match(path) is not None:
            simulator.gateway.add(_web_document(path))
    book = RequestBook.attach(harness)
    async with harness:
        await harness.advance(RUN_SECONDS, step=60)
        assert harness.entry is not None
        registry = er.async_get(hass)
        rows = [
            item
            for item in er.async_entries_for_config_entry(
                registry, harness.entry.entry_id
            )
            if item.unique_id.endswith(OPT_IN_ROWS)
        ]
        assert len(rows) == len(OPT_IN_ROWS), rows
        shown: dict[str, list[str]] = {item.entity_id: [] for item in rows}

        @callback
        def record(event: Event[Any]) -> None:
            new = event.data.get("new_state")
            if event.data.get("entity_id") in shown and new is not None:
                shown[event.data["entity_id"]].append(new.state)

        app = harness.app
        before = {path: app.requested(path) for path in WIFI_PATHS} if app else {}
        first = len(book.rows)
        switched = book.rows[-1].at if book.rows else 0.0
        stop = hass.bus.async_listen(EVENT_STATE_CHANGED, record)
        try:
            if wifi:
                for item in rows:
                    registry.async_update_entity(item.entity_id, disabled_by=None)
            await harness.advance(WIFI_RUN, step=60)
        finally:
            stop()
        reads = {
            path: [
                row.at - switched
                for row in book.rows[first:]
                if path in (row.path, *row.paths)
            ]
            for path in WIFI_PATHS
        }
        if "O" not in mode:
            assert app is not None
            requested = {path: app.requested(path) - before[path] for path in before}
            assert not any(reads.values()), reads
            if wifi:
                assert all(requested.values()), requested
                _assert_wifi_shown(shown)
            else:
                assert not any(requested.values()), requested
                assert not any(shown.values()), shown
            return
        hourly = running(harness)._paths_by_group.get(PollGroup.HOURLY, ())
        if not wifi:
            assert not any(reads.values()), reads
            assert not set(WIFI_PATHS) & set(hourly), hourly
            assert not any(shown.values()), shown
            return
        assert set(WIFI_PATHS) <= set(hourly), hourly
        assert all(
            times and times[0] <= WIFI_FIRST_SECONDS for times in reads.values()
        ), reads
        if mode == "O":
            # Every hour: three hours hold more than the first reading.
            assert all(len(times) >= 3 for times in reads.values()), reads
        _assert_wifi_shown(shown)
