"""Keep rotating credentials alive across Home Assistant entry unloads."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STOP
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import issue_registry as ir
from homeassistant.util.hass_dict import HassKey

from .auth_diagnostics import (
    AuthDiagnostics,
    auth_diagnostics_for,
    forget_auth_history,
)
from .cloud_pauses import (
    AUTH_SERVICE,
    BACON_SERVICE,
    cloud_pause_store,
    service_key,
)
from .configuration_access import CredentialContext, EntryConfiguration
from .const import DOMAIN, SIGN_IN_ANSWER_LOST_ISSUE_PREFIX
from .entry_runtime import runtime_of
from .pointt import (
    AuthTokens,
    OAuthClient,
    PointTError,
    RefreshAttempt,
    RefreshObserver,
    TokenManager,
)
from .pointt.metrics import RequestMetrics
from .pointt.transport import RateLimitBackoff
from .repair_scope import repair_data, repair_id
from .runtime import BoschBuderusRuntimeData

_LOGGER = logging.getLogger(__name__)

type ConnectionKey = tuple[str, str]
REFRESH_MIGRATION_TIMEOUT_SECONDS = 30
# X85: when Home Assistant stops, a running token renewal may still finish and
# hand its rotated token to the configuration for at most this long. The
# stop stage of Home Assistant that stops the integrations waits for this
# listener (its own limit is longer); the configuration is written in the
# final write stage after it. Without
# the wait the answer could arrive too late, and the next start would
# present the old, already replaced refresh token.
STOP_REFRESH_WAIT_SECONDS = 45
# X39: the repair note after a sign-in that was lost with an answer.
ANSWER_LOST_ISSUE_KEY = "sign_in_answer_lost"

ACCOUNT_BACKOFFS: HassKey[dict[ConnectionKey, RateLimitBackoff]] = HassKey(
    f"{DOMAIN}.account_backoffs"
)
# X108: the pause of the additional cloud (Bacon) of each access, apart from
# the heating cloud's pause above.
BACON_BACKOFFS: HassKey[dict[ConnectionKey, RateLimitBackoff]] = HassKey(
    f"{DOMAIN}.bacon_backoffs"
)
# P03-F2: the pause of the sign-in service (token renewal) of each access,
# apart from both cloud pauses above.
AUTH_BACKOFFS: HassKey[dict[ConnectionKey, RateLimitBackoff]] = HassKey(
    f"{DOMAIN}.auth_backoffs"
)
_TOKEN_MANAGERS: HassKey[dict[ConnectionKey, TokenManager]] = HassKey(
    f"{DOMAIN}.token_managers"
)
_AUTH_CONTEXTS: HassKey[dict[ConnectionKey, CredentialContext]] = HassKey(
    f"{DOMAIN}.auth_contexts"
)
_STOP_LISTENER: HassKey[Callable[[], None]] = HassKey(f"{DOMAIN}.auth_stop_listener")


@dataclass(slots=True)
class CloudRequestResources:
    """Share resource HTTP slots and PointT accounting across one saved access.

    OAuth remains outside these slots and is serialized by TokenManager. Bacon
    shares the HTTP limit, but is not counted in the existing PointT metrics.
    """

    metrics: RequestMetrics = field(default_factory=RequestMetrics)
    semaphore: asyncio.Semaphore = field(default_factory=lambda: asyncio.Semaphore(3))


_REQUEST_RESOURCES: HassKey[dict[ConnectionKey, CloudRequestResources]] = HassKey(
    f"{DOMAIN}.cloud_request_resources"
)


@callback
def connection_resources(
    hass: HomeAssistant, owner_id: str, connection_id: str
) -> CloudRequestResources:
    """Reuse the same budget during management, reauthentication and reloads."""
    return hass.data.setdefault(_REQUEST_RESOURCES, {}).setdefault(
        (owner_id, connection_id), CloudRequestResources()
    )


@callback
def entry_auth(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    oauth_client: OAuthClient,
    *,
    connection_id: str | None = None,
) -> tuple[TokenManager, RateLimitBackoff]:
    """Reuse account authentication even after HA discards runtime_data."""
    configuration = EntryConfiguration(entry, connection_id)
    tokens = configuration.tokens()
    context = configuration.context()
    key = (entry.entry_id, configuration.connection_id)
    runtime = runtime_of(entry)
    backoff = _account_backoff(
        hass,
        key,
        lambda: (
            runtime.client.backoff
            if configuration.legacy and isinstance(runtime, BoschBuderusRuntimeData)
            else RateLimitBackoff()
        ),
    )
    managers = hass.data.setdefault(_TOKEN_MANAGERS, {})
    contexts = hass.data.setdefault(_AUTH_CONTEXTS, {})
    previous = managers.get(key)
    recorder = auth_diagnostics_for(hass, *key)
    if (
        previous is not None
        and previous.tokens == tokens
        and context.same_login(contexts.get(key))
        # A rejected manager never asks again. A new start or check of this
        # access may try the stored token once more, for example after a
        # temporary refusal; a genuinely invalid token is rejected again.
        and not previous.refresh_rejected
    ):
        previous.set_observer(_refresh_observer(hass, entry, key, recorder))
        return previous, backoff

    persisted_tokens = tokens

    @callback
    def record_persist(outcome: str) -> None:
        if (current := auth_diagnostics_for(hass, *key)) is not None:
            current.persist_result(outcome)

    @callback
    def persist_tokens(updated_tokens: AuthTokens) -> None:
        nonlocal persisted_tokens
        # A refresh from the previous login must not overwrite replacement
        # credentials or restore an entry that the user has removed.
        if hass.config_entries.async_get_entry(entry.entry_id) is not entry:
            record_persist("skipped_entry_removed")
            return
        if managers.get(key) is not manager:
            record_persist("skipped_manager_replaced")
            return
        data = configuration.rotated_data(context, persisted_tokens, updated_tokens)
        if data is None:
            record_persist("skipped_entry_credentials_changed")
            return
        hass.config_entries.async_update_entry(entry, data=data)
        persisted_tokens = updated_tokens
        record_persist("saved")

    manager = TokenManager(
        oauth_client,
        tokens,
        persist_tokens,
        # P03-F2: the sign-in service has its own pause; a rate limit of the
        # heating cloud no longer holds back the renewal, nor the other way.
        backoff=connection_auth_backoff(hass, *key),
        observer=_refresh_observer(hass, entry, key, recorder),
        # X85: no early renewal while Home Assistant stops.
        stopping=lambda: hass.is_stopping,
    )
    managers[key] = manager
    _ensure_stop_listener(hass)
    contexts[key] = context
    if previous is None:
        reason = "start"
    elif previous.refresh_rejected and previous.tokens == tokens:
        reason = "retry_after_rejection"
    else:
        reason = "credentials_changed"
    if reason == "credentials_changed":
        # X39: a new sign-in ends the note about the lost one.
        clear_answer_lost_issue(hass, entry.entry_id, key[1])
    if recorder is not None:
        recorder.credentials_loaded(tokens, reason=reason)
    return manager, backoff


@callback
def _refresh_observer(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    key: ConnectionKey,
    recorder: AuthDiagnostics | None,
) -> RefreshObserver:
    """Record each renewal and keep the note about a lost answer (X39)."""

    @callback
    def observe(attempt: RefreshAttempt) -> None:
        if recorder is not None:
            recorder.refresh_finished(attempt)
        if attempt.outcome == "success":
            clear_answer_lost_issue(hass, entry.entry_id, key[1])
        elif attempt.outcome == "rejected" and (
            attempt.after_lost_answer
            or (
                recorder is not None
                and recorder.answer_lost_before(attempt.presented_refresh_token)
            )
        ):
            _raise_answer_lost_issue(hass, entry, key[1])

    return observe


@callback
def _raise_answer_lost_issue(
    hass: HomeAssistant, entry: ConfigEntry[Any], connection_id: str
) -> None:
    """X39: explain beside Home Assistant's own sign-in request why it came.

    Not fixable here: the new sign-in itself is the fix, and it ends the note.
    """
    try:
        ir.async_create_issue(
            hass,
            DOMAIN,
            repair_id(SIGN_IN_ANSWER_LOST_ISSUE_PREFIX, entry, connection_id),
            data=repair_data(entry, connection_id),
            is_fixable=False,
            is_persistent=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ANSWER_LOST_ISSUE_KEY,
        )
    except Exception:  # a note never changes the sign-in
        _LOGGER.debug(
            "The note about a lost sign-in could not be raised", exc_info=True
        )


@callback
def clear_answer_lost_issue(
    hass: HomeAssistant, owner_id: str, connection_id: str | None = None
) -> None:
    """End the note of one access, or of every access of an entry."""
    try:
        registry = ir.async_get(hass)
        for domain, issue_id in tuple(registry.issues):
            issue = registry.issues[(domain, issue_id)]
            data = issue.data or {}
            if (
                domain == DOMAIN
                and issue_id.startswith(SIGN_IN_ANSWER_LOST_ISSUE_PREFIX)
                and data.get("entry_id") == owner_id
                and connection_id in (None, data.get("connection_id", connection_id))
            ):
                ir.async_delete_issue(hass, DOMAIN, issue_id)
    except Exception:  # a note never changes the sign-in
        _LOGGER.debug("The note about a lost sign-in could not be ended", exc_info=True)


@callback
def connection_token_manager(
    hass: HomeAssistant, owner_id: str, connection_id: str
) -> TokenManager | None:
    """Return the retained token manager of one saved access, if any."""
    return hass.data.get(_TOKEN_MANAGERS, {}).get((owner_id, connection_id))


@callback
def entry_refresh_in_progress(hass: HomeAssistant, owner_id: str) -> bool:
    """Do not change storage while a retained credential rotation is pending."""
    return any(
        manager.refresh_in_progress
        for (owner, _), manager in hass.data.get(_TOKEN_MANAGERS, {}).items()
        if owner == owner_id
    )


async def async_wait_for_entry_refresh(hass: HomeAssistant, owner_id: str) -> None:
    """Allow retained rotations to persist before changing their storage format.

    Transport failures leave the previous credentials available for scoped reauth
    or retry. Unexpected persistence failures must stop migration. Timeout and
    caller cancellation never cancel the shielded credential rotation.
    """
    async with asyncio.timeout(REFRESH_MIGRATION_TIMEOUT_SECONDS):
        for (owner, _), manager in tuple(hass.data.get(_TOKEN_MANAGERS, {}).items()):
            if owner != owner_id:
                continue
            with suppress(PointTError):
                await manager.async_wait_for_refresh()


@callback
def _ensure_stop_listener(hass: HomeAssistant) -> None:
    """X85: wait for running renewals once when Home Assistant stops."""
    if _STOP_LISTENER in hass.data:
        return

    async def stopping(_event: Event) -> None:
        hass.data.pop(_STOP_LISTENER, None)
        await async_wait_for_refreshes_at_stop(hass)

    hass.data[_STOP_LISTENER] = hass.bus.async_listen_once(
        EVENT_HOMEASSISTANT_STOP, stopping
    )


async def async_wait_for_refreshes_at_stop(
    hass: HomeAssistant, limit: float | None = None
) -> int:
    """Let running renewals finish and save, bounded; the number still running.

    Nothing is cancelled: a renewal that outlasts the wait goes on as long as
    Home Assistant lets it.
    """
    limit = STOP_REFRESH_WAIT_SECONDS if limit is None else limit
    loop = asyncio.get_running_loop()
    deadline = loop.time() + limit
    while True:
        # A renewal that a request starts meanwhile (an expired token) is
        # waited for as well, within the same limit.
        tasks = {
            task
            for manager in tuple(hass.data.get(_TOKEN_MANAGERS, {}).values())
            if isinstance(manager, TokenManager)
            and (task := manager.pending_refresh) is not None
        }
        if not tasks:
            return 0
        remaining = deadline - loop.time()
        if remaining <= 0:
            break
        await asyncio.wait(tasks, timeout=remaining)
    _LOGGER.warning(
        "A token renewal was still waiting for the sign-in service after "
        "%.0f s while Home Assistant stopped; if its answer comes too late, "
        "signing in again may be required after the start",
        limit,
    )
    return len(tasks)


@callback
def connection_backoff(
    hass: HomeAssistant, owner_id: str, connection_id: str
) -> RateLimitBackoff:
    """Keep an existing account pause during verification of replacement credentials."""
    return _account_backoff(hass, (owner_id, connection_id), RateLimitBackoff)


@callback
def connection_bacon_backoff(
    hass: HomeAssistant, owner_id: str, connection_id: str
) -> RateLimitBackoff:
    """X108: the pause of the additional cloud of one saved access.

    A rate limit of that cloud pauses only its own requests; the heating
    cloud of the same access goes on, and the other way round. The sign-in
    service has a pause of its own (``connection_auth_backoff``).
    """
    return _service_backoff(
        hass, BACON_BACKOFFS, (owner_id, connection_id), BACON_SERVICE
    )


@callback
def connection_auth_backoff(
    hass: HomeAssistant, owner_id: str, connection_id: str
) -> RateLimitBackoff:
    """P03-F2: the pause of the sign-in service of one saved access.

    Only a rate limit of the sign-in service starts it, and it holds back
    only the token renewal: the heating cloud and the additional cloud go on
    with the current access token while it is valid. Their own rate limits
    never hold back a renewal.
    """
    return _service_backoff(
        hass, AUTH_BACKOFFS, (owner_id, connection_id), AUTH_SERVICE
    )


@callback
def _service_backoff(
    hass: HomeAssistant,
    registry: HassKey[dict[ConnectionKey, RateLimitBackoff]],
    key: ConnectionKey,
    service: str,
) -> RateLimitBackoff:
    """One service's pause of an access, kept across restarts."""
    backoffs = hass.data.setdefault(registry, {})
    if (backoff := backoffs.get(key)) is None:
        backoff = backoffs[key] = RateLimitBackoff()
        cloud_pause_store(hass).attach(service_key(key, service), backoff)
    return backoff


@callback
def _account_backoff(
    hass: HomeAssistant,
    key: ConnectionKey,
    factory: Callable[[], RateLimitBackoff],
) -> RateLimitBackoff:
    """Share one pause per saved access and keep it across restarts."""
    backoffs = hass.data.setdefault(ACCOUNT_BACKOFFS, {})
    if (backoff := backoffs.get(key)) is None:
        backoff = backoffs[key] = factory()
        cloud_pause_store(hass).attach(key, backoff)
    return backoff


@callback
def forget_connection_auth(
    hass: HomeAssistant, owner_id: str, connection_id: str
) -> None:
    """Remove one saved access without touching another connection's session."""
    key = (owner_id, connection_id)
    clear_answer_lost_issue(hass, owner_id, connection_id)
    for service in (None, BACON_SERVICE, AUTH_SERVICE):
        cloud_pause_store(hass).discard(service_key((owner_id, connection_id), service))
    forget_auth_history(hass, owner_id, connection_id)
    # X85: a renewal still running for this access ends without effect.
    if isinstance(manager := hass.data.get(_TOKEN_MANAGERS, {}).get(key), TokenManager):
        manager.close()
    for registry in (
        ACCOUNT_BACKOFFS,
        BACON_BACKOFFS,
        AUTH_BACKOFFS,
        _TOKEN_MANAGERS,
        _AUTH_CONTEXTS,
        _REQUEST_RESOURCES,
    ):
        hass.data.get(registry, {}).pop(key, None)


@callback
def forget_entry_auth(hass: HomeAssistant, entry: ConfigEntry[Any]) -> None:
    """Drop account memory on removal; an outstanding refresh cannot restore it."""
    clear_answer_lost_issue(hass, entry.entry_id)
    cloud_pause_store(hass).discard_owner(entry.entry_id)
    forget_auth_history(hass, entry.entry_id)
    # X85: renewals still running for this entry end without effect.
    for (owner, _), manager in tuple(hass.data.get(_TOKEN_MANAGERS, {}).items()):
        if owner == entry.entry_id and isinstance(manager, TokenManager):
            manager.close()
    for registry in (
        ACCOUNT_BACKOFFS,
        BACON_BACKOFFS,
        AUTH_BACKOFFS,
        _TOKEN_MANAGERS,
        _AUTH_CONTEXTS,
        _REQUEST_RESOURCES,
    ):
        entries = hass.data.get(registry, {})
        for key in tuple(entries):
            if key[0] == entry.entry_id:
                entries.pop(key, None)
