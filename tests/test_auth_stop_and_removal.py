"""X85: a token renewal while Home Assistant stops or after its access was removed.

Synthetic tokens and a simulated sign-in service only; no real account.
"""

from __future__ import annotations

import asyncio
import logging
from time import time

import pytest
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import CoreState
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating import auth_lifecycle
from custom_components.bosch_buderus_heating.auth_diagnostics import (
    async_load_auth_histories,
    loaded_auth_history,
)
from custom_components.bosch_buderus_heating.auth_lifecycle import (
    async_wait_for_refreshes_at_stop,
    entry_auth,
    forget_connection_auth,
    forget_entry_auth,
)
from custom_components.bosch_buderus_heating.configuration_migration import (
    legacy_cloud_connection_id,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.data import tokens_to_data
from custom_components.bosch_buderus_heating.pointt import (
    AuthTokens,
    RefreshTokenRejected,
    RequestTimeout,
    TokenEndpointRejection,
    TokenManager,
)
from custom_components.bosch_buderus_heating.pointt import (
    token_manager as token_module,
)
from tests.ha_test_helpers import MockConfigEntry

INVALID_GRANT = TokenEndpointRejection(
    400, "invalid_grant", "Token is not active", "json"
)


def _new_tokens() -> AuthTokens:
    return AuthTokens("access-new", "refresh-new", expires_at=time() + 3600)


class GatedClient:
    """Each try waits for the gate, then answers from its script."""

    def __init__(self, *script: Exception | AuthTokens) -> None:
        self.script = list(script)
        self.gate = asyncio.Event()
        self.calls = 0

    async def refresh(
        self, refresh_token: str, *, answer_timeout: float | None = None
    ) -> AuthTokens:
        self.calls += 1
        await self.gate.wait()
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


@pytest.fixture
def no_retry_pause(monkeypatch):
    monkeypatch.setattr(token_module, "ANSWER_LOST_RETRY_DELAY_SECONDS", 0.0)
    monkeypatch.setattr(token_module, "NOT_SENT_RETRY_DELAY_SECONDS", 0.0)


def _entry(hass, *, remaining: float = 300.0) -> MockConfigEntry:
    """An entry whose access token is due for an early renewal."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=tokens_to_data(
            AuthTokens("access-old", "refresh-old", expires_at=time() + remaining)
        ),
    )
    entry.add_to_hass(hass)
    return entry


async def _settle() -> None:
    for _ in range(10):
        await asyncio.sleep(0)


def _history_key(entry: MockConfigEntry) -> str:
    return f"{DOMAIN}.auth_history.{entry.entry_id}"


# --- no new early renewal while stopping -----------------------------------


@pytest.mark.parametrize("stopping", [False, True])
async def test_no_early_renewal_starts_while_stopping(stopping) -> None:
    client = GatedClient(_new_tokens())
    manager = TokenManager(
        client,
        AuthTokens("access-old", "refresh-old", expires_at=1300.0),
        lambda _tokens: None,
        clock=lambda: 1000.0,
        stopping=lambda: stopping,
    )
    assert await manager.get_access_token() == "access-old"
    await _settle()
    assert client.calls == (0 if stopping else 1)
    assert (manager.pending_refresh is None) == stopping
    client.gate.set()
    await _settle()


async def test_a_needed_renewal_still_runs_while_stopping() -> None:
    """Only the early renewal waits: an expired token must still be renewed."""
    client = GatedClient(_new_tokens())
    client.gate.set()
    manager = TokenManager(
        client,
        AuthTokens("access-old", "refresh-old", expires_at=1010.0),
        lambda _tokens: None,
        clock=lambda: 1000.0,
        stopping=lambda: True,
    )
    assert await manager.get_access_token() == "access-new"
    assert client.calls == 1


async def test_home_assistant_stopping_holds_back_an_early_renewal(hass) -> None:
    entry = _entry(hass)
    client = GatedClient(_new_tokens())
    manager, _ = entry_auth(hass, entry, client)
    hass.set_state(CoreState.stopping)
    try:
        assert await manager.get_access_token() == "access-old"
        await _settle()
        assert client.calls == 0
    finally:
        hass.set_state(CoreState.running)


# --- a running renewal is waited for when Home Assistant stops --------------


async def test_stop_waits_for_the_running_renewal_and_saves_its_token(hass) -> None:
    entry = _entry(hass)
    client = GatedClient(_new_tokens())
    manager, _ = entry_auth(hass, entry, client)
    # An early renewal: the request goes on with the current token.
    assert await manager.get_access_token() == "access-old"
    await _settle()
    assert client.calls == 1 and manager.refresh_in_progress

    hass.set_state(CoreState.stopping)
    try:
        hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
        stopped = asyncio.create_task(hass.async_block_till_done())
        await _settle()
        # Home Assistant's first stop stage waits for the renewal.
        assert not stopped.done()
        client.gate.set()
        await asyncio.wait_for(stopped, 5)
    finally:
        hass.set_state(CoreState.running)
    assert entry.data["refresh_token"] == "refresh-new"
    assert not manager.refresh_in_progress


async def test_the_wait_at_stop_is_bounded(hass, monkeypatch, caplog) -> None:
    caplog.set_level(logging.WARNING)
    monkeypatch.setattr(auth_lifecycle, "STOP_REFRESH_WAIT_SECONDS", 0.05)
    entry = _entry(hass)
    client = GatedClient(_new_tokens())
    manager, _ = entry_auth(hass, entry, client)
    assert await manager.get_access_token() == "access-old"
    await _settle()
    assert await async_wait_for_refreshes_at_stop(hass) == 1
    assert "still waiting for the sign-in service" in caplog.text
    # Nothing was cancelled: a late answer is still saved.
    assert manager.refresh_in_progress
    client.gate.set()
    await hass.async_block_till_done()
    assert entry.data["refresh_token"] == "refresh-new"


async def test_a_renewal_started_during_the_wait_is_waited_for(hass) -> None:
    first = _entry(hass)
    second = _entry(hass)
    first_client = GatedClient(_new_tokens())
    second_client = GatedClient(_new_tokens())
    first_manager, _ = entry_auth(hass, first, first_client)
    second_manager, _ = entry_auth(hass, second, second_client)
    assert await first_manager.get_access_token() == "access-old"
    await _settle()
    waiting = asyncio.create_task(async_wait_for_refreshes_at_stop(hass, 5))
    await _settle()
    # A request starts the second renewal while the first one is waited for.
    assert await second_manager.get_access_token() == "access-old"
    first_client.gate.set()
    await _settle()
    assert not waiting.done()
    second_client.gate.set()
    assert await asyncio.wait_for(waiting, 5) == 0
    await hass.async_block_till_done()
    assert second.data["refresh_token"] == "refresh-new"


async def test_nothing_to_wait_for_at_stop(hass) -> None:
    entry = _entry(hass, remaining=3600.0)
    manager, _ = entry_auth(hass, entry, GatedClient())
    assert await manager.get_access_token() == "access-old"
    assert await async_wait_for_refreshes_at_stop(hass) == 0


# --- a renewal that ends after its access was removed ----------------------


@pytest.mark.usefixtures("no_retry_pause")
@pytest.mark.parametrize("removal", ["entry", "connection"])
@pytest.mark.parametrize("answer", ["success", "rejected_after_lost_answer"])
async def test_a_renewal_after_removal_writes_no_history_and_no_note(
    hass, hass_storage, removal, answer
) -> None:
    entry = _entry(hass)
    await async_load_auth_histories(hass, entry)
    script = (
        (_new_tokens(),)
        if answer == "success"
        else (RequestTimeout("timed out", request_sent=True), _rejected())
    )
    client = GatedClient(*script)
    manager, _ = entry_auth(hass, entry, client)
    assert await manager.get_access_token() == "access-old"
    await _settle()
    assert manager.refresh_in_progress
    await hass.async_block_till_done()
    assert _history_key(entry) in hass_storage

    if removal == "entry":
        forget_entry_auth(hass, entry)
    else:
        forget_connection_auth(
            hass, entry.entry_id, legacy_cloud_connection_id(entry.entry_id)
        )
    await hass.async_block_till_done()
    assert _history_key(entry) not in hass_storage

    client.gate.set()
    await _settle()
    await asyncio.sleep(0.05)
    await hass.async_block_till_done()
    assert not manager.refresh_in_progress
    assert client.script == []
    assert _history_key(entry) not in hass_storage
    assert (
        loaded_auth_history(
            hass, entry.entry_id, legacy_cloud_connection_id(entry.entry_id)
        )
        is None
    )
    issue_id = f"sign_in_answer_lost_{entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert entry.data["refresh_token"] == "refresh-old"


async def test_a_forgotten_history_is_never_written_again(hass, hass_storage) -> None:
    """The history itself refuses late events too, whoever still holds it."""
    from custom_components.bosch_buderus_heating.auth_diagnostics import (
        forget_auth_history,
    )

    entry = _entry(hass)
    await async_load_auth_histories(hass, entry)
    recorder = loaded_auth_history(
        hass, entry.entry_id, legacy_cloud_connection_id(entry.entry_id)
    )
    assert recorder is not None
    recorder.persist_result("saved")
    await asyncio.sleep(0.05)
    await hass.async_block_till_done()
    assert _history_key(entry) in hass_storage
    forget_auth_history(hass, entry.entry_id)
    await hass.async_block_till_done()
    assert _history_key(entry) not in hass_storage
    recorder.persist_result("saved")
    recorder.credentials_loaded(
        AuthTokens("access-old", "refresh-old", expires_at=time() + 300),
        reason="start",
    )
    await asyncio.sleep(0.05)
    await hass.async_block_till_done()
    assert _history_key(entry) not in hass_storage


def _rejected() -> Exception:
    return RefreshTokenRejected(rejection=INVALID_GRANT)
