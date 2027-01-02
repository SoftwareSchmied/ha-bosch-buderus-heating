"""S-48: a token answer without a usable lifetime is taken, like the app.

The expiry then comes from ``expires_at``, else from the ``exp`` claim of the
access token, else from a short default; the token is renewed early and at
once when the cloud rejects it. A new refresh token is always kept, and a
stored token set keeps working unchanged. Every token is synthetic.
"""

from __future__ import annotations

import base64
import json

import aiohttp
import pytest
from aiohttp import web

from custom_components.bosch_buderus_heating.auth_diagnostics import (
    async_load_auth_histories,
    loaded_auth_history,
)
from custom_components.bosch_buderus_heating.auth_lifecycle import entry_auth
from custom_components.bosch_buderus_heating.configuration_migration import (
    legacy_cloud_connection_id,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.data import (
    tokens_from_data,
    tokens_to_data,
)
from custom_components.bosch_buderus_heating.pointt import (
    AuthTokens,
    InvalidPayload,
    OAuthClient,
    TokenManager,
)
from custom_components.bosch_buderus_heating.pointt.auth import (
    DEFAULT_TOKEN_LIFETIME,
    token_lifetime,
)
from tests.ha_test_helpers import MockConfigEntry

pytestmark = pytest.mark.usefixtures("socket_enabled")

NOW = 1_800_000_000.0


def jwt(claims: object, *, parts: int = 3) -> str:
    body = base64.urlsafe_b64encode(json.dumps(claims).encode()).rstrip(b"=")
    pieces = ["eyJhbGciOiJub25lIn0", body.decode(), "c2lnbmF0dXJl"]
    return ".".join(pieces[:parts])


async def _serve(handler) -> tuple[web.AppRunner, str]:
    app = web.Application()
    app.router.add_post("/token", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    assert site._server is not None
    port = site._server.sockets[0].getsockname()[1]
    return runner, f"http://127.0.0.1:{port}/token"


async def _answer(payload: object, *, refresh: bool = True, body: str | None = None):
    async def handler(_request: web.Request) -> web.Response:
        if body is not None:
            return web.Response(text=body, content_type="application/json")
        return web.json_response(payload)

    runner, url = await _serve(handler)
    try:
        async with aiohttp.ClientSession() as session:
            client = OAuthClient(session, token_url=url, clock=lambda: NOW)
            if refresh:
                return await client.refresh("old-refresh")
            from custom_components.bosch_buderus_heating.pointt import (
                AuthorizationGrant,
                Brand,
            )

            return await client.exchange_code(
                Brand.BUDERUS, AuthorizationGrant("code", "verifier" * 6)
            )
    finally:
        await runner.cleanup()


@pytest.mark.parametrize(
    ("fields", "lifetime", "source"),
    [
        ({"expires_in": 3600}, 3600.0, "expires_in"),
        ({"expires_in": "3600"}, 3600.0, "expires_in"),
        ({"expires_in": " 120.5 "}, 120.5, "expires_in"),
        ({"expires_in": "-30"}, 0.0, "expires_in"),
        ({"expires_in": 60, "expires_at": NOW + 3600}, 60.0, "expires_in"),
        ({"expires_at": NOW + 1800}, 1800.0, "expires_at"),
        ({"expires_at": str(int(NOW + 1800))}, 1800.0, "expires_at"),
        ({"expires_at": (NOW + 1800) * 1000}, 1800.0, "expires_at"),
        ({"expires_at": NOW - 60}, 0.0, "expires_at"),
        ({"expires_in": "soon", "expires_at": NOW + 900}, 900.0, "expires_at"),
        ({}, DEFAULT_TOKEN_LIFETIME, "default"),
        ({"expires_in": None}, DEFAULT_TOKEN_LIFETIME, "default"),
        ({"expires_in": True}, DEFAULT_TOKEN_LIFETIME, "default"),
        ({"expires_in": "1e999"}, DEFAULT_TOKEN_LIFETIME, "default"),
        ({"expires_in": "0x10"}, DEFAULT_TOKEN_LIFETIME, "default"),
        ({"expires_in": [3600]}, DEFAULT_TOKEN_LIFETIME, "default"),
        ({"expires_at": 0}, DEFAULT_TOKEN_LIFETIME, "default"),
        ({"expires_at": "tomorrow"}, DEFAULT_TOKEN_LIFETIME, "default"),
    ],
)
async def test_the_lifetime_of_a_sign_in_answer(fields, lifetime, source):
    tokens = await _answer(
        {"access_token": "new-access", "refresh_token": "rotated", **fields}
    )
    assert tokens.expires_at == pytest.approx(NOW + lifetime, abs=0.01)
    assert tokens.expiry_source == source
    # A new refresh token is always kept.
    assert tokens.refresh_token == "rotated"


async def test_the_lifetime_from_the_access_key():
    access = jwt({"exp": NOW + 2400, "sub": "synthetic"})
    tokens = await _answer({"access_token": access, "refresh_token": "rotated"})
    assert tokens.expires_at == pytest.approx(NOW + 2400, abs=0.01)
    assert tokens.expiry_source == "access_token"


async def test_the_first_sign_in_takes_an_answer_without_a_lifetime_too():
    tokens = await _answer(
        {"access_token": "first-access", "refresh_token": "first-refresh"},
        refresh=False,
    )
    assert tokens.refresh_token == "first-refresh"
    assert tokens.expires_at == NOW + DEFAULT_TOKEN_LIFETIME


async def test_a_huge_lifetime_number_falls_back_instead_of_failing():
    body = '{"access_token": "a", "refresh_token": "r", "expires_in": 1' + "0" * 400
    tokens = await _answer(None, body=body + "}")
    assert tokens.expiry_source == "default"


@pytest.mark.parametrize(
    "payload",
    [{"expires_in": 3600}, {"access_token": "", "expires_in": 3600}, []],
)
async def test_an_answer_without_an_access_key_stays_invalid(payload):
    with pytest.raises(InvalidPayload):
        await _answer(payload)


@pytest.mark.parametrize(
    "access",
    [
        jwt({"exp": NOW + 60}, parts=2),
        jwt({"exp": "never"}),
        jwt({"exp": True}),
        jwt({"exp": -5}),
        jwt(["not", "claims"]),
        jwt({"iat": NOW}),
        "head.%%%.sig",
        "head..sig",
        "head." + base64.urlsafe_b64encode(b"\xff\xfe").decode() + ".sig",
        jwt({"exp": NOW + 60}) + "x" * (16 * 1024),
        pytest.param("opaque-token", id="opaque-value"),
    ],
)
def test_an_access_key_without_a_usable_expiry_gives_the_default(access):
    assert token_lifetime({}, access, NOW) == (DEFAULT_TOKEN_LIFETIME, "default")


def test_an_expiry_in_milliseconds_is_converted():
    assert token_lifetime({"expires_at": 1_800_000_600_000}, "a", NOW) == (
        600.0,
        "expires_at",
    )
    assert token_lifetime({}, jwt({"exp": 1_800_000_600_000}), NOW) == (
        600.0,
        "access_token",
    )


def test_stored_keys_keep_working_unchanged():
    stored = {
        "access_token": "stored-access",
        "refresh_token": "stored-refresh",
        "expires_at": NOW + 100,
        "token_type": "Bearer",
        "scope": ["openid"],
    }
    tokens = tokens_from_data(stored)
    assert tokens == AuthTokens(
        "stored-access", "stored-refresh", NOW + 100, "Bearer", ("openid",)
    )
    assert tokens.expiry_source is None
    # The expiry source is never stored.
    again = tokens_to_data(AuthTokens("a", "r", NOW + 900, expiry_source="default"))
    assert "expiry_source" not in again
    assert again["expires_at"] == NOW + 900


class _Client:
    """The token endpoint: answers without a lifetime, like the app accepts."""

    def __init__(self) -> None:
        self.refreshes: list[str] = []

    async def refresh(self, refresh_token, *, answer_timeout=None) -> AuthTokens:
        self.refreshes.append(refresh_token)
        number = len(self.refreshes)
        return AuthTokens(
            f"access-{number}",
            f"refresh-{number}",
            clock[0] + DEFAULT_TOKEN_LIFETIME,
            issued_at=clock[0],
            expiry_source="default",
        )


clock = [NOW]


async def test_a_default_lifetime_is_renewed_early_and_on_rejection():
    clock[0] = NOW
    client = _Client()
    saved: list[AuthTokens] = []
    first = AuthTokens(
        "access-0",
        "refresh-0",
        NOW + DEFAULT_TOKEN_LIFETIME,
        issued_at=NOW,
        expiry_source="default",
    )
    manager = TokenManager(client, first, saved.append, clock=lambda: clock[0])
    assert await manager.get_access_token() == "access-0"
    assert client.refreshes == []
    # The cloud rejects the token before its default expiry: renewed at once.
    token = await manager.get_access_token(
        force_refresh=True, rejected_token="access-0"
    )
    assert token == "access-1"
    assert client.refreshes == ["refresh-0"]
    assert saved[-1].refresh_token == "refresh-1"
    # Half of the default lifetime later it is renewed in time.
    clock[0] = NOW + DEFAULT_TOKEN_LIFETIME / 2 + 1
    await manager.get_access_token()
    await manager.async_wait_for_refresh()
    assert client.refreshes == ["refresh-0", "refresh-1"]
    assert manager.tokens.access_token == "access-2"


class _OneRenewal:
    def __init__(self, source: str) -> None:
        self.source = source

    async def refresh(self, refresh_token, **_kwargs) -> AuthTokens:
        return AuthTokens(
            "access-1",
            "refresh-1",
            NOW + 900,
            issued_at=NOW,
            expiry_source=self.source,
        )


@pytest.mark.parametrize(
    ("source", "shown"),
    [
        ("default", "default"),
        pytest.param("access_token", "access_token", id="access_key-access_key"),
        ("expires_in", None),
    ],
)
async def test_the_diagnostics_name_where_a_lifetime_came_from(hass, source, shown):
    entry = MockConfigEntry(
        domain=DOMAIN, data=tokens_to_data(AuthTokens("access-0", "refresh-0", 0))
    )
    entry.add_to_hass(hass)
    await async_load_auth_histories(hass, entry, clock=lambda: NOW)
    recorder = loaded_auth_history(
        hass, entry.entry_id, legacy_cloud_connection_id(entry.entry_id)
    )
    manager, _backoff = entry_auth(hass, entry, _OneRenewal(source))
    assert await manager.get_access_token() == "access-1"
    (refresh,) = [
        event
        for event in recorder.diagnostics(manager)["events"]
        if event["event"] == "refresh"
    ]
    assert refresh.get("access_token_expiry_source") == shown
