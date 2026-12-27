"""Downgrade of O and OL entries into the released code (OA-M-05, OA-M-06;
package OA-T1c, plan 8.1 and 8.9, AK-37, INV-07).

The cases of the new kinds come from the cases the tags made themselves
(tests/fixtures/upgrade): this version lets the local plant of the L case
join the Open Web API (OL), replaces the app access of the A case by the
Open Web API (O, tests/helpers/mode_harness.derive_entry) and adds an Open
Web API binding of the role ``reserve`` to the AL case; each change goes
through the save of this version, the access as the planned setup stores
it (tests/models/configuration_model.add_other).
The current code runs each one cycle; the code of v0.9.6-beta.1 (OA-M-05)
and v0.9.5 (OA-M-06) then loads the result in a process of its own
(tests/helpers/old_code_process.py). Each derived case replays like the
case of the tag it shares its servers with (the app cloud's loopback for O
and the reserve case; the released code starts no Open Web API); OL replays
with a local access that starts and reads in both processes (replay
"localread" of tests/helpers/upgrade_cases.py), so "OL reads locally under
the same entity IDs" is compared.

Expected (AK-37): the entry loads, the inventory loads without a warning,
the released code keeps the entity IDs it knows and adds none, the entry
(version, minor version, data, options) and the inventory stay as they
are. The released code may warn that the entry was saved by a newer
version (minor version 3); no other new warning.

The current code runs with the source of the Open Web API switched on (the
registry row offered, as after OA-ON) and without a network: every request
to the Open Web API fails at once and is counted, nothing leaves the test.
Without it the current code would serve no OL plant at all while the kind
is dark, and the comparison would be empty.
"""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import managed_open_web_api
from custom_components.bosch_buderus_heating.configuration import load_configuration
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.open_web_api.client import (
    OPEN_WEB_API_BASE_URL,
)
from tests.ha_test_helpers import async_fire_time_changed
from tests.helpers.mode_harness import derive_entry, save_change
from tests.helpers.old_code_process import TAGS, load_fixture, require_tree
from tests.helpers.old_code_process import replay as old_replay
from tests.helpers.upgrade_cases import (
    INVENTORY_WARNING,
    prepare_storage,
    replay,
)
from tests.models.configuration_model import add_other
from tests.test_local_flow import supported  # noqa: F401  (local replays)

FROZEN = "2026-12-25T01:00:00+00:00"
# Found today, the package that settles it: (tag, derived case). OL: the
# local access reads in both processes (replay "localread", the same
# synthetic answers) and both show the plant from its local readings (the
# current code while the Open Web API does not answer, 2A) under the same
# entity IDs. Until OA-11a (W-4) v0.9.5 added three switched-off gateway
# brand sensors (local reading /gateway/brand) the current side had not
# created when the comparison ran: the released code read the path at its
# start, this code reads it later (START_READ).
FOUND_TODAY: dict[tuple[str, str], str] = {}
# OA-11a (W-4): the current side of OL runs on until its local access has
# read START_READ, the reading of the three gateway brand sensors (brand,
# _cloud, _local, switched off) that v0.9.5 reads at its start: this code
# reads its paths one at a time (#186) and creates the same three under the
# same entity IDs once it has read it. At most START_READS_LIMIT seconds of
# real time (the local reads of the replay keep real gaps of 0.1 to 1 s).
START_READ = "/gateway/brand"
START_READS_LIMIT = 10.0
START_READ_STEP = 0.05
# At most this many requests to the Open Web API when the entry starts
# (OA-M-15, AK-38); here each one fails at once.
START_REQUESTS = 10
# Derived case: (case of the tag, replayed like). OL: the local plant of
# the L case joins the Open Web API (T02); O: the app access of the A case
# is replaced by the Open Web API (T13); AL+reserve: an Open Web API binding
# of the role "reserve" beside the active app access (OA-RES). O replays
# like L: no server it would wait for (the released code starts no Open
# Web API and the plant has no other access).
DERIVED: dict[str, tuple[str, str]] = {
    "OL": ("L", "L"),
    "O": ("A", "L"),
    "AL+reserve": ("AL", "AL"),
}
NEWER = "newer version"


def derived_case(tag: str, name: str) -> dict[str, Any]:
    """The case of the tag turned into the derived kind by this version."""
    source, kind = DERIVED[name]
    case = copy.deepcopy(load_fixture(tag, source))
    (stored,) = case["entries"]
    if name == "O":
        return {**case, "kind": kind, "entries": [derive_entry(stored, "O")]}
    minor = int(stored["minor_version"])
    snapshot = load_configuration(
        stored["entry_id"], stored["data"], stored["options"], minor_version=minor
    )
    data, options = snapshot.to_data(), snapshot.to_options()
    if name == "OL":
        # The join of the plant (T02): the gateway of its local identity is
        # the one the key lists (synthetic 000123).
        for target in data["targets"].values():  # type: ignore[union-attr]
            local = [
                item["value"]
                for item in target["identities"]
                if item["namespace"] == "local_system_gateway"
            ]
            target["identities"].append(
                {
                    "namespace": "pointt_gateway",
                    "value": local[0],
                    "evidence": "authenticated_listing",
                }
            )
        add_other(data, options)
    else:
        add_other(data, options, role="reserve")
    snapshot, minor = save_change(snapshot, data, options, minor)
    entry = {
        **stored,
        "minor_version": minor,
        "data": snapshot.to_data(),
        "options": snapshot.to_options(),
    }
    derived = {**case, "kind": kind, "entries": [entry]}
    if name == "OL":
        # The local access runs and reads in both processes (the same
        # synthetic answers), so the entity IDs of its plant are compared.
        derived["replay"] = "local+localread"
    return derived


def _real_clock() -> float:
    """The clock the local polling of the replay reads (upgrade_cases)."""
    from custom_components.bosch_buderus_heating.local_polling import service

    defaults = service.LocalPollingService.__init__.__kwdefaults__ or {}
    return defaults["clock"]()


def _read_locally(hass: Any, path: str) -> bool:
    """Whether the running local access of the entry has read the path."""
    for entry in hass.config_entries.async_entries(DOMAIN):
        connections = entry.runtime_data.connections
        for key in connections.snapshot.bindings:
            service = getattr(connections.source_driver(key), "service", None)
            if service is not None and any(
                record.request.path == path and record.observation is not None
                for record in service.inventory.records.values()
            ):
                return True
    return False


def _store(case: dict[str, Any], part: str) -> Any:
    found = [
        value
        for key, value in case["storage"].items()
        if key.startswith(f"bosch_buderus_heating.{part}")
    ]
    return found[0] if found else None


@pytest.mark.parametrize("name", list(DERIVED))
@pytest.mark.parametrize("tag", TAGS)
def test_the_derived_cases_hold_the_new_content(tag: str, name: str) -> None:
    """OA-T1c-S13: the derived cases have the Open Web API access and the
    minor version 3 of its content (K06); OL and O keep no app access, the
    reserve case keeps the app access active beside the reserve binding."""
    case = derived_case(tag, name)
    (stored,) = case["entries"]
    kinds = sorted(item["kind"] for item in stored["data"]["connections"].values())
    assert "open_web_api" in kinds and stored["minor_version"] == 3
    assert ("singlekey_cloud" in kinds) == (name == "AL+reserve")
    roles = [item.get("role") for item in stored["options"]["bindings"].values()]
    assert ("reserve" in roles) == (name == "AL+reserve")


@pytest.fixture
def open_web_api_offline(monkeypatch: pytest.MonkeyPatch) -> Iterator[list[str]]:
    """The source of the Open Web API switched on (offered, as after OA-ON);
    each request to the Open Web API fails at once and is counted; every
    other request (the loopback of the app cloud) goes on unchanged."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    sent: list[str] = []
    original = aiohttp.ClientSession._request

    async def offline(self: Any, method: str, url: Any, *args: Any, **kw: Any) -> Any:
        if str(url).startswith(OPEN_WEB_API_BASE_URL):
            sent.append(str(url))
            raise aiohttp.ClientConnectionError("no network in tests")
        return await original(self, method, url, *args, **kw)

    with patch.object(aiohttp.ClientSession, "_request", offline):
        yield sent


async def _downgrade(
    hass: Any,
    hass_storage: dict[str, Any],
    request: Any,
    caplog: pytest.LogCaptureFixture,
    freezer: Any,
    sent: list[str],
    tag: str,
    name: str,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """The current code runs the derived case one cycle, the released code
    of the tag loads what it wrote: (case, current, old)."""
    require_tree(tag)
    case = derived_case(tag, name)
    freezer.move_to(FROZEN)
    prepare_storage(hass_storage, case)
    at_start: list[int] = []

    async def start_reads() -> None:
        # The local polling of the replay runs on the real monotonic clock
        # (upgrade_cases._local_now): each step lets the loop's timers fire,
        # the gaps between two reads pass in real time.
        at_start.append(len(sent))
        started = _real_clock()
        while not _read_locally(hass, START_READ):
            assert _real_clock() - started < START_READS_LIMIT, START_READ
            freezer.tick(START_READ_STEP)
            async_fire_time_changed(hass, dt_util.utcnow())
            await hass.async_block_till_done()

    current = await replay(
        hass,
        hass_storage,
        case,
        request,
        caplog,
        settle=start_reads if name == "OL" else None,
    )
    assert current["state"] == "loaded", current["warnings"]
    assert (at_start[0] if at_start else len(sent)) <= START_REQUESTS, sent
    written = {**current["dump"]}
    if "replay" in case:
        written["replay"] = case["replay"]
    old = (await hass.async_add_executor_job(old_replay, tag, {name: written}))[name]
    return case, current, old


@pytest.mark.parametrize("tag", TAGS)
async def test_the_replay_stamps_local_answers_with_the_clock_of_the_service(
    hass,
    enable_custom_integrations,
    hass_storage,
    request,
    caplog,
    freezer,
    open_web_api_offline,
    monkeypatch,
    tag,
) -> None:
    """OA-T0-S39 (FIX-TH Laststabilität): on a loaded machine the first
    local read of the OL replay came before its snapshot; the synthetic
    answer carried the frozen time, which lies in the future of the clock
    the local polling service reads, so the readings paused and the source
    neither started nor failed. The answers carry the time of the service's
    clock: with the first read due at once the replay loads and the local
    readings do not pause."""
    from custom_components.bosch_buderus_heating.local_polling import service

    monkeypatch.setattr(service, "start_offset", lambda *_args, **_kwargs: 0)
    case = derived_case(tag, "OL")
    freezer.move_to(FROZEN)
    prepare_storage(hass_storage, case)
    current = await replay(hass, hass_storage, case, request, caplog)
    assert current["state"] == "loaded", current["warnings"]
    assert not [w for w in current["warnings"] if "Local readings paused" in w]


@pytest.mark.old_code_process
@pytest.mark.timeout(900)
@pytest.mark.parametrize("name", list(DERIVED))
@pytest.mark.parametrize("tag", TAGS)
async def test_the_old_code_loads_an_entry_with_the_open_web_api(
    hass,
    enable_custom_integrations,
    hass_storage,
    request,
    caplog,
    freezer,
    open_web_api_offline,
    tag,
    name,
) -> None:
    """OA-M-05 (v0.9.6-beta.1) and OA-M-06 (v0.9.5) with OL, O and a
    reserve binding, the part of the released code (RV-W4 W1): the current
    code runs the derived case one cycle (at most 10 requests to the Open
    Web API at the start, OA-M-15); the released code then loads the result
    in its own process: the entry loads, the inventory without a warning,
    the only new warning is the one about a newer version, entry and
    inventory stay unchanged. Neither side is empty: the plant has entity
    IDs in the current and in the released code. OL: the released code
    reads the plant locally (the gateway is reachable) and keeps the IDs of
    the case it knows; O: the plant is there without values (unavailable or
    switched off), as the released code has no access for it."""
    case, current, old = await _downgrade(
        hass, hass_storage, request, caplog, freezer, open_web_api_offline, tag, name
    )
    assert old["state"] == "loaded", old["warnings"]
    assert not [w for w in old["warnings"] if INVENTORY_WARNING in w]
    new = set(old["warnings"]) - set(current["warnings"])
    assert all(NEWER in warning for warning in new), sorted(new)
    assert old["entity_ids_before"] == current["entity_ids"]
    kept, now = set(old["entity_ids"]), set(current["entity_ids"])
    assert now, "the current code shows nothing to compare"
    assert kept, "the released code shows no entity of the plant"
    registry = case["storage"].get("core.entity_registry", {"data": {"entities": []}})
    before_ids = {
        row["entity_id"]
        for row in registry["data"]["entities"]
        if row.get("config_entry_id") == case["entries"][0]["entry_id"]
    }
    assert before_ids & now <= kept, sorted(before_ids & now - kept)
    states: dict[str, str | None] = old["states"]
    if name == "OL":
        reachable = [
            state
            for entity_id, state in states.items()
            if entity_id.startswith("binary_sensor.")
            and entity_id.endswith("_gateway_reachable")
        ]
        assert reachable == ["on"], states
    elif name == "O":
        shown = {state for state in states.values()}
        assert shown <= {None, "unavailable"}, sorted(map(str, shown))
        assert "unavailable" in shown, "no entity of the plant is shown"
    (written,) = current["dump"]["entries"]
    (reread,) = old["dump"]["entries"]
    for field in ("version", "minor_version", "data", "options"):
        assert reread[field] == written[field], field
    inventory = _store(current["dump"], "inventory.")
    if inventory is not None:
        assert _store(old["dump"], "inventory.") == inventory


@pytest.mark.old_code_process
@pytest.mark.timeout(900)
@pytest.mark.parametrize(
    ("tag", "name"),
    [
        pytest.param(
            tag,
            name,
            marks=pytest.mark.xfail(strict=True, raises=AssertionError, reason=reason),
        )
        if (reason := FOUND_TODAY.get((tag, name)))
        else (tag, name)
        for tag in TAGS
        for name in DERIVED
    ],
)
async def test_the_old_code_adds_no_entity_to_an_entry_with_the_open_web_api(
    hass,
    enable_custom_integrations,
    hass_storage,
    request,
    caplog,
    freezer,
    open_web_api_offline,
    tag,
    name,
) -> None:
    """OA-M-05, OA-M-06, the comparison with the current code (RV-W4 W1):
    the released code keeps the entity IDs the current code showed and adds
    none (``kept <= now`` with both sides not empty)."""
    _case, current, old = await _downgrade(
        hass, hass_storage, request, caplog, freezer, open_web_api_offline, tag, name
    )
    kept, now = set(old["entity_ids"]), set(current["entity_ids"])
    assert now and kept
    assert kept <= now, sorted(kept - now)
