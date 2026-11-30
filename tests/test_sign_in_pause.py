"""P03-F2: the sign-in service pauses on its own, apart from both clouds.

A rate limit of the heating cloud never holds back the token renewal the
additional cloud needs, a limit of the additional cloud never holds back the
heating cloud's renewal, and a limit of the sign-in service starts neither
cloud's pause. Real polling cycles and requests against loopback services.
"""

from dataclasses import replace
from time import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating.auth_lifecycle import (
    AUTH_BACKOFFS,
    connection_auth_backoff,
    connection_backoff,
    connection_bacon_backoff,
    connection_token_manager,
    forget_connection_auth,
    forget_entry_auth,
)
from custom_components.bosch_buderus_heating.bacon.models import BaconError
from custom_components.bosch_buderus_heating.cloud_pauses import (
    _STORES,
    STORAGE_KEY,
    CloudPauseStore,
    cloud_pause_store,
)
from custom_components.bosch_buderus_heating.connection_status import access_status
from custom_components.bosch_buderus_heating.const import (
    DOMAIN,
    RATE_LIMIT_ISSUE_PREFIX,
)
from custom_components.bosch_buderus_heating.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.bosch_buderus_heating.pointt import (
    AuthTokens,
    RateLimited,
    SignInRateLimited,
    TokenManager,
)
from custom_components.bosch_buderus_heating.pointt.transport import (
    RateLimitBackoff,
)
from tests.ha_test_helpers import flush_store
from tests.test_bacon_contracts import token
from tests.test_managed_bacon import HEAT, ROOT, A, Broker, connected, ready, view
from tests.test_managed_pointt import eventually, source_for

pytestmark = pytest.mark.usefixtures("socket_enabled", "enable_custom_integrations")
KEY = ("entry-1", "cloud_a")
REFRESH = ROOT + ".pointt.auth.OAuthClient.refresh"


def renewed() -> AuthTokens:
    return AuthTokens(token(signature="renewed"), "refresh-2", 10**12, scope=("bacon",))


def manager_of(hass, entry, cloud) -> TokenManager:
    manager = connection_token_manager(hass, entry.entry_id, cloud)
    assert manager is not None
    return manager


def expire(manager: TokenManager, seconds: float) -> None:
    """The stored access token ends in ``seconds`` (the renewal is due)."""
    manager._tokens = replace(manager.tokens, expires_at=time() + seconds)


async def poll(heating) -> None:
    heating._next_update = dict.fromkeys(heating._poll_intervals, 0)
    await heating.async_refresh()


def pauses(report) -> dict | None:
    """The cloud connection of a diagnostics report."""
    if isinstance(report, dict):
        if "auth_pause" in report:
            return report
        values = report.values()
    elif isinstance(report, list):
        values = report
    else:
        return None
    for value in values:
        if (found := pauses(value)) is not None:
            return found
    return None


# ------------------------------------------------------------ pause storage


async def test_the_sign_in_pause_is_its_own_and_survives_a_restart(
    hass, hass_storage
) -> None:
    hass.data.pop(_STORES, None)
    store = cloud_pause_store(hass)
    await store.async_initialize()
    auth = connection_auth_backoff(hass, *KEY)
    assert connection_auth_backoff(hass, *KEY) is auth
    heating = connection_backoff(hass, *KEY)
    bacon = connection_bacon_backoff(hass, *KEY)
    assert len({id(auth), id(heating), id(bacon)}) == 3
    auth.activate(1200)
    assert heating.remaining == 0 and bacon.remaining == 0
    await flush_store(store.store)
    assert [
        (row["owner"], row["connection"])
        for row in hass_storage[STORAGE_KEY]["data"]["pauses"]
    ] == [("entry-1", "cloud_a:auth")]
    # Neither cloud pause reaches the sign-in pause.
    heating.activate(600)
    bacon.activate(900)
    assert 1195 < auth.remaining <= 1200
    await flush_store(store.store)

    hass.data[AUTH_BACKOFFS].clear()
    store2 = CloudPauseStore(hass)
    hass.data[_STORES] = store2
    await store2.async_initialize()
    assert 1190 < connection_auth_backoff(hass, *KEY).remaining <= 1200
    assert store2.diagnostics(("entry-1", "cloud_a:auth"))["restored_after_restart"]

    forget_connection_auth(hass, *KEY)
    await flush_store(store2.store)
    assert hass_storage[STORAGE_KEY]["data"]["pauses"] == []
    assert connection_auth_backoff(hass, *KEY).remaining == 0


async def test_removing_an_entry_removes_its_sign_in_pauses(hass, hass_storage) -> None:
    hass.data.pop(_STORES, None)
    store = cloud_pause_store(hass)
    await store.async_initialize()
    connection_auth_backoff(hass, *KEY).activate(900)
    connection_auth_backoff(hass, "entry-2", "cloud_b").activate(900)
    forget_entry_auth(hass, SimpleNamespace(entry_id="entry-1"))
    await flush_store(store.store)
    assert [
        (row["owner"], row["connection"])
        for row in hass_storage[STORAGE_KEY]["data"]["pauses"]
    ] == [("entry-2", "cloud_b:auth")]
    assert KEY not in hass.data[AUTH_BACKOFFS]


# ------------------------------------------------------------ token manager


async def test_a_limit_of_the_sign_in_service_is_its_own_error() -> None:
    now = [1000.0]
    backoff = RateLimitBackoff(clock=lambda: now[0])
    oauth = AsyncMock()
    oauth.refresh.side_effect = [RateLimited(120), renewed()]
    manager = TokenManager(
        oauth,
        AuthTokens("old", "refresh", time() + 300),
        lambda _: None,
        backoff=backoff,
    )
    # An early renewal: the current token is served, the 429 starts the pause.
    assert await manager.get_access_token() == "old"
    with pytest.raises(SignInRateLimited):
        await manager.async_wait_for_refresh()
    assert 119 < backoff.remaining <= 120
    assert manager.pause_remaining == 0
    assert await manager.get_access_token() == "old"
    oauth.refresh.assert_awaited_once()
    # Once the token is no longer valid the pause holds the request back.
    expire(manager, 5)
    assert 119 < manager.pause_remaining <= 120
    with pytest.raises(SignInRateLimited) as caught:
        await manager.get_access_token()
    assert 119 < caught.value.retry_after <= 120
    oauth.refresh.assert_awaited_once()
    now[0] += 120
    assert manager.pause_remaining == 0
    assert await manager.get_access_token() == renewed().access_token


async def test_a_waited_for_sign_in_limit_raises_its_own_error() -> None:
    oauth = AsyncMock()
    oauth.refresh.side_effect = RateLimited(None)
    manager = TokenManager(
        oauth, AuthTokens("old", "refresh", 0), lambda _: None, backoff=None
    )
    with pytest.raises(SignInRateLimited) as caught:
        await manager.get_access_token()
    # Without a usable value the usual 300 seconds apply.
    assert 295 < caught.value.retry_after <= 300


# ------------------------------------------------------- real cycles, both ways


async def test_a_limit_of_the_heating_never_holds_back_the_renewal_for_the_devices(
    hass,
):
    broker = Broker()
    with patch(REFRESH, AsyncMock(return_value=renewed())) as refresh:
        async with connected(hass, broker) as (entry, cloud, owner, _):
            await eventually(lambda: ready(owner) and source_for(owner, HEAT))
            access, heating = view(owner), source_for(owner, HEAT)
            broker.status[HEAT] = 429
            await poll(heating)
            assert heating.client.backoff.remaining > 0
            # The access token runs out while the heating cloud is paused.
            expire(manager_of(hass, entry, cloud), 5)
            claims = len(broker.claims)
            assert ready(owner) and access.account.error is None
            assert A in await access.client.get_devices()
            refresh.assert_awaited_once()
            assert len(broker.claims) == claims + 1
            assert manager_of(hass, entry, cloud).tokens == renewed()
            assert access.client.backoff.remaining == 0
            assert connection_auth_backoff(hass, entry.entry_id, cloud).remaining == 0
            # The heating cloud stays paused.
            assert heating.client.backoff.remaining > 0


async def test_a_limit_of_the_devices_never_holds_back_the_renewal_for_the_heating(
    hass,
):
    broker = Broker()
    broker.claim_status = 429
    with patch(REFRESH, AsyncMock(return_value=renewed())) as refresh:
        async with connected(hass, broker) as (entry, cloud, owner, _):
            await eventually(lambda: source_for(owner, HEAT))
            await eventually(
                lambda: view(owner) and view(owner).account.error == "rate_limited"
            )
            access, heating = view(owner), source_for(owner, HEAT)
            assert access.client.backoff.remaining > 0
            expire(manager_of(hass, entry, cloud), 5)
            polled = len(broker.calls)
            await poll(heating)
            refresh.assert_awaited_once()
            assert heating.last_update_success
            assert any(call[0] == "bulk" for call in broker.calls[polled:])
            assert manager_of(hass, entry, cloud).tokens == renewed()
            assert heating.client.backoff.remaining == 0
            assert access.client.backoff.remaining > 0


async def test_a_limit_of_the_sign_in_service_pauses_neither_cloud(hass):
    broker = Broker()
    with patch(REFRESH, AsyncMock(side_effect=RateLimited(900))) as refresh:
        async with connected(hass, broker) as (entry, cloud, owner, _):
            await eventually(lambda: ready(owner) and source_for(owner, HEAT))
            access, heating = view(owner), source_for(owner, HEAT)
            manager = manager_of(hass, entry, cloud)
            auth = connection_auth_backoff(hass, entry.entry_id, cloud)
            events = heating._rate_limit_events
            # The renewal is due but the access token still works: both
            # clouds go on with it while the sign-in service is paused.
            expire(manager, 300)
            polled = len(broker.calls)
            await poll(heating)
            await eventually(lambda: auth.remaining > 0)
            refresh.assert_awaited_once()
            assert heating.last_update_success
            assert any(call[0] == "bulk" for call in broker.calls[polled:])
            claims = len(broker.claims)
            assert A in await access.client.get_devices()
            assert len(broker.claims) == claims + 1
            await poll(heating)
            assert heating.last_update_success
            refresh.assert_awaited_once()
            assert heating.client.backoff.remaining == 0
            assert access.client.backoff.remaining == 0
            assert heating._rate_limit_events == events
            assert access_status(entry, cloud).state != "paused"

            # Once the token ends, both wait for the sign-in pause; neither
            # cloud's own pause starts, nothing is counted as their limit.
            expire(manager, 5)
            polled = len(broker.calls)
            await poll(heating)
            assert not any(call[0] == "bulk" for call in broker.calls[polled:])
            with pytest.raises(BaconError, match="paused"):
                await access.client.get_devices()
            refresh.assert_awaited_once()
            assert heating.client.backoff.remaining == 0
            assert access.client.backoff.remaining == 0
            assert heating._rate_limit_events == events
            assert not any(
                issue_id.startswith(RATE_LIMIT_ISSUE_PREFIX)
                for domain, issue_id in ir.async_get(hass).issues
                if domain == DOMAIN
            )
            assert access_status(entry, cloud).state == "paused"
            report = pauses(await async_get_config_entry_diagnostics(hass, entry))
            assert report is not None
            assert report["auth_pause"]["active"] is True
            assert report["cloud_pause"]["active"] is False
            assert report["bacon_pause"]["active"] is False
