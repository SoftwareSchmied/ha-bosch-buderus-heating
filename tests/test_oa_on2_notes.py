"""ON-2 P10 (RV-OA-UX3 W-1 round 2, KL-1/KL-2 round 1, F-59 (b)): the facts
of the notes "access ended" and "not supported" of an Open Web API access
have three states (not known, yes, no); the store of the request gate keeps
them per key epoch, so a fresh provider after a reload or a restart reports
what it knew instead of "no"; and a new key refused in the dialog ends the
Open Web API (F-59 b) once the stored key has been refused long enough.

The provider talks to the simulated Open Web API (synthetic values, real
HTTP on 127.0.0.1); nothing reaches the Open Web API or a heating."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import aiohttp
import pytest

from custom_components.bosch_buderus_heating import open_web_api_key_entry
from custom_components.bosch_buderus_heating.cloud_http import SecretValue
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    OpenWebApiConnection,
    OpenWebApiDriverFactory,
)
from custom_components.bosch_buderus_heating.open_web_api.phases import (
    AUTH_CONFIRM_SECONDS,
    Phase,
)
from custom_components.bosch_buderus_heating.open_web_api.provider import (
    ENDED_CONFIRM_SECONDS,
    SNAPSHOT_VERSION,
)
from custom_components.bosch_buderus_heating.request_gate_store import (
    STORAGE_KEY,
    gateway_digest,
)
from tests.ha_test_helpers import flush_store
from tests.helpers.fake_clock import SteadyClock
from tests.helpers.open_web_api_server import DEFAULT_KEY
from tests.test_managed_open_web_api import _record, _runtime
from tests.test_open_web_api_provider import build, read
from tests.test_request_gate_store import CID, ENTRY, envelope, restart

pytestmark = pytest.mark.usefixtures("socket_enabled")

GW = "100000001"
NEW_KEY = "owa-test-key-on2-5c1e"


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


def _restored(epoch: int = 0, **facts: Any) -> dict[str, Any]:
    return {
        "version": SNAPSHOT_VERSION,
        "epoch": epoch,
        "permission": "unknown",
        **facts,
    }


async def test_oa_on_2_s12_a_fresh_provider_does_not_know_yet(
    open_web_api, session
) -> None:
    """OA-ON-2-S12 (P10, RV-OA-UX3 W-1): a fresh provider without a stored
    state knows neither whether the Open Web API ended nor whether a
    gateway is served (None); a good answer makes both known (no); the
    facts it restores for its key epoch count from the start, those of
    another epoch not; a new key, saved only once its list answered, ends
    an "ended" and lets every gateway start over (not known)."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    fresh = build(sim, session)
    assert fresh.access_ended is None
    assert fresh.unsupported_known(gateway) is None
    assert not fresh.unsupported_repair(gateway)
    assert fresh.facts() == (None, {})
    assert await read(fresh, gateway) == "ok"
    assert fresh.access_ended is False
    assert fresh.unsupported_known(gateway) is False
    assert fresh.facts() == (False, {gateway: False})

    kept = build(
        sim,
        session,
        access="kept",
        restored=_restored(ended=True, unsupported={gateway: True}),
    )
    assert kept.access_ended is True
    assert kept.unsupported_repair(gateway) and kept.unsupported_known(gateway)
    assert kept.diagnostics()["access_ended"] is True
    other = build(
        sim,
        session,
        access="other",
        restored=_restored(1, ended=True, unsupported={gateway: True}),
    )
    assert other.access_ended is None and other.unsupported_known(gateway) is None
    broken = build(
        sim,
        session,
        access="broken",
        restored=_restored(ended="yes", unsupported={gateway: 1}),
    )
    assert broken.facts() == (None, {})

    kept.replace_key(SecretValue(NEW_KEY), 1)
    assert kept.access_ended is False
    assert kept.unsupported_known(gateway) is None
    assert not kept.unsupported_repair(gateway)


async def test_oa_on_2_s13_a_new_key_refused_ends_the_open_web_api(
    open_web_api, session
) -> None:
    """OA-ON-2-S13 (P10, F-59 b): a new key of an access whose stored key
    is refused (auth_required, its 401 confirmed over GET /gateways) that
    is refused too (401 or 404 to its list) counts as "ended" only once the
    stored key has been refused for ENDED_CONFIRM_SECONDS; before, and for
    an access that is not refused, it changes nothing. A good answer ends
    it again."""
    sim = open_web_api
    gateway = sim.gateway.gateway_id
    changes: list[bool | None] = []
    box: list[Any] = []
    provider = build(sim, session, on_state=lambda: changes.append(box[0].access_ended))
    box.append(provider)
    assert await read(provider, gateway) == "ok"
    assert not provider.note_new_key_refused()
    assert provider.access_ended is False
    sim.set_key(DEFAULT_KEY, "revoked")
    assert await read(provider, gateway) == "key_unconfirmed"
    sim.clock.advance(AUTH_CONFIRM_SECONDS)
    assert await read(provider, gateway) == "ApiKeyRejected"
    assert provider.phase is Phase.AUTH_REQUIRED
    assert not provider.note_new_key_refused()
    assert provider.access_ended is False
    sim.clock.advance(ENDED_CONFIRM_SECONDS)
    sent = len(sim.journal)
    assert provider.note_new_key_refused()
    assert provider.access_ended is True and changes[-1] is True
    assert len(sim.journal) == sent  # no request of its own
    count = len(changes)
    assert provider.note_new_key_refused()
    assert len(changes) == count  # told once


async def test_oa_on_2_s13_the_dialog_reports_a_refused_new_key(
    hass, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-ON-2-S13 (P10, F-59 b): a key check of a stored access whose list
    answers 401 or 404 tells the running provider of that access; a check of
    a new access, another answer or an entry without a running access tells
    nobody."""
    told: list[str] = []
    provider = SimpleNamespace(note_new_key_refused=lambda: told.append("refused"))
    driver = OpenWebApiConnection.__new__(OpenWebApiConnection)
    driver.provider = provider  # type: ignore[assignment]
    owner = SimpleNamespace(
        connections=SimpleNamespace(connection_driver=lambda key: driver)
    )
    monkeypatch.setattr(open_web_api_key_entry, "runtime_of", lambda entry: owner)
    monkeypatch.setattr(
        hass.config_entries, "async_get_entry", lambda entry_id: SimpleNamespace()
    )
    from custom_components.bosch_buderus_heating import managed_entry

    monkeypatch.setattr(managed_entry, "ManagedEntry", SimpleNamespace)
    open_web_api_key_entry._new_key_refused(hass, None)
    assert told == []
    open_web_api_key_entry._new_key_refused(hass, (ENTRY, CID))
    assert told == ["refused"]
    driver.provider = None
    open_web_api_key_entry._new_key_refused(hass, (ENTRY, CID))
    assert told == ["refused"]


async def test_oa_on_2_s14_the_store_keeps_the_facts_per_key_epoch(
    hass, hass_storage
) -> None:
    """OA-ON-2-S14 (P10, KL-1): the store of the request gate keeps the
    facts of an access for its key epoch over a restart, the gateways by
    their hash only; a fact not known is not written (a record without
    facts reads as before), an unreadable fact is left out alone, a new
    epoch drops them and an access without anything else to keep goes."""
    clock = SteadyClock()
    store = await restart(hass, clock)
    assert store.access_facts(ENTRY, CID, 0, [GW]) == (None, {})
    store.set_access_facts(ENTRY, CID, 0, ended=True, unsupported={GW: True})
    await flush_store(store.store)
    record = hass_storage[STORAGE_KEY]["data"]["accesses"][f"{ENTRY}:{CID}"]
    assert record.get("ended") is True
    assert record.get("unsupported") == {gateway_digest(GW): True}
    assert GW not in str(hass_storage[STORAGE_KEY])
    store = await restart(hass, clock)
    assert store.access_facts(ENTRY, CID, 0, [GW, "100000002"]) == (True, {GW: True})
    assert store.access_facts(ENTRY, CID, 1, [GW]) == (None, {})
    store.set_access_facts(ENTRY, CID, 0, ended=False, unsupported={})
    await flush_store(store.store)
    store = await restart(hass, clock)
    assert store.access_facts(ENTRY, CID, 0, [GW]) == (False, {})
    store.set_access_facts(ENTRY, CID, 0, ended=None, unsupported={})
    assert store.diagnostics()["accesses"] == 0
    hass_storage[STORAGE_KEY] = envelope(
        {
            "accesses": {
                f"{ENTRY}:{CID}": {
                    "epoch": 2,
                    "permission": "read_only",
                    "progress": {},
                    "ended": "yes",
                    "unsupported": {gateway_digest(GW): False},
                },
                f"{ENTRY}:old": {"epoch": 2, "permission": "read_only", "progress": {}},
            }
        }
    )
    store = await restart(hass, clock)
    assert store.access_facts(ENTRY, CID, 2, [GW]) == (None, {GW: False})
    assert store.permission(ENTRY, CID, 2) == "read_only"
    assert store.access_facts(ENTRY, "old", 2, [GW]) == (None, {})
    assert store.permission(ENTRY, "old", 2) == "read_only"


async def test_oa_on_2_s14_a_connection_restores_and_keeps_the_facts(
    hass, enable_custom_integrations
) -> None:
    """OA-ON-2-S14 (P10): the connection of an access gives its provider the
    facts the store kept for its key epoch and the gateways of its bindings
    (after a reload or a restart the notes know them from the start), and
    keeps each change of them at once."""
    runtime = _runtime()
    factory = OpenWebApiDriverFactory(
        hass,
        SimpleNamespace(entry_id="entry-1"),
        lambda: runtime,  # type: ignore[arg-type]
    )
    from custom_components.bosch_buderus_heating.request_gate_store import gate_store

    store = gate_store(hass)
    await store.async_initialize()
    store.set_access_facts(
        "entry-1", "owa", 3, ended=True, unsupported={"100000002": True}
    )
    connection = factory("owa", _record())  # type: ignore[arg-type]
    await connection.connect()
    provider = connection.provider
    assert provider is not None
    assert provider.access_ended is True
    assert provider.unsupported_repair("100000002")
    assert provider.unsupported_known("100000001") is None
    provider._ended = False
    provider._notify()
    assert store.access_facts("entry-1", "owa", 3, ["100000001", "100000002"]) == (
        False,
        {"100000002": True},
    )
    await connection.close()
