"""L-49: the sign-in addresses from the OpenID configuration, at a sign-in.

The configuration is read once per sign-in dialog, only from the SingleKey ID
host; any failure or another address keeps the fixed addresses. A discovered
token address other than the fixed one is stored with the tokens and used
for the renewal, which never reads the configuration; stored entries without
it keep working unchanged. Tokens from the fixed address remove a stored
address again, and an address that does not exist (404/405) falls back once
to the fixed one, for the renewal and for the exchange of the code. Every
answer and token is synthetic.
"""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from copy import deepcopy
from unittest.mock import AsyncMock, patch
from urllib.parse import urlparse

import aiohttp
import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType

from custom_components.bosch_buderus_heating.configuration_access import (
    EntryConfiguration,
)
from custom_components.bosch_buderus_heating.configuration_management import (
    ConfigurationManagement,
)
from custom_components.bosch_buderus_heating.const import (
    CONF_BRAND,
    CONF_GATEWAY_IDS,
    CONF_REDIRECT_URL,
    DOMAIN,
)
from custom_components.bosch_buderus_heating.data import (
    CONF_TOKEN_ENDPOINT,
    tokens_from_data,
    tokens_to_data,
)
from custom_components.bosch_buderus_heating.pointt import (
    AuthenticationError,
    AuthorizationGrant,
    AuthTokens,
    Brand,
    Gateway,
    OAuthClient,
    RefreshTokenRejected,
    TokenManager,
    UnexpectedHttpStatus,
)
from custom_components.bosch_buderus_heating.pointt.const import (
    OAUTH_AUTHORIZE_URL,
    OAUTH_TOKEN_URL,
)
from custom_components.bosch_buderus_heating.pointt.oidc_discovery import (
    DISCOVERY_URL,
    FIXED_ENDPOINTS,
    SignInEndpoints,
    async_discover_sign_in,
    sign_in_address,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.cloud_kind import app_account
from tests.helpers.options_menu import outcome as flow_outcome
from tests.test_connection_runtime import entry_for

OTHER_AUTHORIZE = "https://singlekey-id.com/auth/connect/authorize-v2"
OTHER_TOKEN = "https://singlekey-id.com/auth/connect/token-v2"
DISCOVERED = SignInEndpoints(OTHER_AUTHORIZE, OTHER_TOKEN, discovered=True)
DISCOVER = (
    "custom_components.bosch_buderus_heating.cloud_auth_flow.async_discover_sign_in"
)
MANAGEMENT = "custom_components.bosch_buderus_heating.configuration_management"


class _Content:
    def __init__(self, body: bytes) -> None:
        self._body = body

    async def read(self, size: int = -1) -> bytes:
        chunk, self._body = (
            (self._body, b"") if size < 0 else (self._body[:size], self._body[size:])
        )
        return chunk

    async def iter_chunked(self, size: int):
        while chunk := await self.read(size):
            yield chunk


class _Response:
    def __init__(self, status: int, body: object) -> None:
        self.status = status
        self.headers: dict[str, str] = {}
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.content = _Content(raw)


class _Session:
    """Answers per address; records every request (method, address)."""

    def __init__(self, answers: dict[str, object]) -> None:
        self.answers = answers
        self.requests: list[tuple[str, str, dict]] = []

    def _answer(self, method: str, url: str, kwargs: dict):
        self.requests.append((method, url, kwargs))
        answer = self.answers[url]

        @asynccontextmanager
        async def context():
            if isinstance(answer, BaseException):
                raise answer
            status, body = answer
            yield _Response(status, body)

        return context()

    def get(self, url, **kwargs):
        return self._answer("GET", url, kwargs)

    def post(self, url, **kwargs):
        return self._answer("POST", url, kwargs)


CONFIGURATION = {
    "issuer": "https://singlekey-id.com/auth",
    "authorization_endpoint": OTHER_AUTHORIZE,
    "token_endpoint": OTHER_TOKEN,
}


# --- the addresses ------------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "valid"),
    [
        (OAUTH_TOKEN_URL, True),
        (OTHER_TOKEN, True),
        ("https://singlekey-id.com:443/auth/connect/token", True),
        ("https://SingleKey-ID.com/auth/connect/token", True),
        ("http://singlekey-id.com/auth/connect/token", False),
        ("https://singlekey-id.com.example.test/auth/token", False),
        ("https://example.test/auth/connect/token", False),
        ("https://user:pass@singlekey-id.com/auth/connect/token", False),
        ("https://user@singlekey-id.com/auth/connect/token", False),
        ("https://singlekey-id.com:8443/auth/connect/token", False),
        ("https://singlekey-id.com:x/auth", False),
        ("https://singlekey-id.com/auth?next=x", False),
        ("https://singlekey-id.com/auth#x", False),
        ("https://singlekey-id.com", False),
        ("https://singlekey-id.com/auth\\x", False),
        (" https://singlekey-id.com/auth", False),
        ("https://singlekey-id.com/a\nb", False),
        ("https://singlekey-id.com/" + "a" * 600, False),
        ("", False),
        (None, False),
        (42, False),
    ],
    ids=[
        "fixed-True",
        "other_path-True",
        "explicit_port-True",
        "upper_case_host-True",
        "plain_http-False",
        "lookalike_host-False",
        "other_host-False",
        "user_and_pass-False",
        "user-False",
        "other_port-False",
        "bad_port-False",
        "query-False",
        "fragment-False",
        "no_path-False",
        "backslash-False",
        "leading_space-False",
        "line_break-False",
        "too_long-False",
        "empty-False",
        "none-False",
        "number-False",
    ],
)
def test_only_plain_addresses_on_the_sign_in_host_are_taken(address, valid):
    if valid:
        assert sign_in_address(address) == address
    else:
        assert sign_in_address(address) is None


# --- reading the configuration -------------------------------------------------


async def test_the_configuration_gives_both_addresses():
    session = _Session({DISCOVERY_URL: (200, CONFIGURATION)})
    assert await async_discover_sign_in(session) == DISCOVERED
    ((method, url, kwargs),) = session.requests
    assert (method, url) == ("GET", DISCOVERY_URL)
    assert kwargs["allow_redirects"] is False


@pytest.mark.parametrize(
    "answer",
    [
        (404, {}),
        (302, {}),
        (500, CONFIGURATION),
        (200, b"not json"),
        (200, b"\xff\xfe"),
        (200, ["a list"]),
        (200, {"authorization_endpoint": OTHER_AUTHORIZE}),
        (200, {**CONFIGURATION, "token_endpoint": "https://example.test/token"}),
        (200, {**CONFIGURATION, "authorization_endpoint": "http://singlekey-id.com/a"}),
        (200, {**CONFIGURATION, "padding": "x" * 70_000}),
        TimeoutError(),
        aiohttp.ClientConnectionError(),
        RuntimeError("socket blocked"),
    ],
)
async def test_any_failure_keeps_the_fixed_addresses(answer):
    session = _Session({DISCOVERY_URL: answer})
    assert await async_discover_sign_in(session) == FIXED_ENDPOINTS
    assert len(session.requests) == 1


# --- the sign-in dialog ---------------------------------------------------------


async def _auth_form(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "cloud"}
    )
    result = await app_account(hass.config_entries.flow, result)
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_BRAND: Brand.BUDERUS.value}
    )


def _redirect(result) -> str:
    from urllib.parse import parse_qs

    url = result["description_placeholders"]["authorization_url"]
    state = parse_qs(urlparse(url).query)["state"][0]
    return f"{Brand.BUDERUS.redirect_uri}?code=one-time-code&state={state}"


async def test_the_dialog_signs_in_with_the_discovered_addresses_and_stores_them(
    hass, enable_custom_integrations
):
    used: list[str] = []

    async def exchange(client, brand, grant):
        used.append(client._token_url)
        return AuthTokens("access", "refresh", 4000.0, token_url=OTHER_TOKEN)

    with patch(DISCOVER, AsyncMock(return_value=DISCOVERED)) as discover:
        result = await _auth_form(hass)
        assert result["step_id"] == "auth"
        url = result["description_placeholders"]["authorization_url"]
        assert url.startswith(OTHER_AUTHORIZE + "?")
        with (
            patch.object(
                OAuthClient, "exchange_code", autospec=True, side_effect=exchange
            ),
            patch(
                "custom_components.bosch_buderus_heating.config_flow.PointTClient.get_gateways",
                AsyncMock(return_value=(Gateway("gateway-one"),)),
            ),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_REDIRECT_URL: _redirect(result)}
            )
        assert result["step_id"] == "gateways"
        with patch(
            "custom_components.bosch_buderus_heating.async_setup_entry",
            AsyncMock(return_value=True),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_GATEWAY_IDS: ["gateway-one"]}
            )
    assert discover.await_count == 1
    assert used == [OTHER_TOKEN]
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    cloud = next(iter(entry.data["connections"]))
    configuration = EntryConfiguration(entry, cloud)
    assert configuration.tokens().token_url == OTHER_TOKEN


async def test_a_failed_discovery_signs_in_with_the_fixed_addresses(
    hass, enable_custom_integrations
):
    with patch(DISCOVER, AsyncMock(return_value=FIXED_ENDPOINTS)):
        result = await _auth_form(hass)
    url = result["description_placeholders"]["authorization_url"]
    assert url.startswith(OAUTH_AUTHORIZE_URL + "?")


async def test_a_new_link_in_the_same_dialog_reads_nothing_again(
    hass, enable_custom_integrations
):
    with patch(DISCOVER, AsyncMock(return_value=DISCOVERED)) as discover:
        result = await _auth_form(hass)
        # A redirect of another attempt is refused; the link stays.
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {CONF_REDIRECT_URL: f"{Brand.BUDERUS.redirect_uri}?code=x&state=other"},
        )
        assert result["step_id"] == "auth"
        with patch.object(
            OAuthClient,
            "exchange_code",
            AsyncMock(
                side_effect=__import__(
                    "custom_components.bosch_buderus_heating.pointt", fromlist=["x"]
                ).AuthenticationError("refused")
            ),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_REDIRECT_URL: _redirect(result)}
            )
        assert result["errors"] == {"base": "invalid_auth"}
        url = result["description_placeholders"]["authorization_url"]
        assert url.startswith(OTHER_AUTHORIZE + "?")
    assert discover.await_count == 1


# --- storing and renewing -------------------------------------------------------


def test_the_sign_in_address_is_stored_only_when_it_is_another_valid_one():
    tokens = AuthTokens("a", "r", 100.0)
    assert CONF_TOKEN_ENDPOINT not in tokens_to_data(tokens)
    stored = tokens_to_data(AuthTokens("a", "r", 100.0, token_url=OTHER_TOKEN))
    assert stored[CONF_TOKEN_ENDPOINT] == OTHER_TOKEN
    assert tokens_from_data(stored).token_url == OTHER_TOKEN
    for address in ("https://example.test/token", 3, ""):
        assert (
            tokens_from_data({**stored, CONF_TOKEN_ENDPOINT: address}).token_url is None
        )
    # Equality is unchanged: a stored set compares as before.
    assert tokens_from_data(stored) == AuthTokens("a", "r", 100.0)
    # A test address is never stored.
    local = AuthTokens("a", "r", 100.0, token_url="http://127.0.0.1:1/token")
    assert CONF_TOKEN_ENDPOINT not in tokens_to_data(local)


def _refresh_answer(refresh="rotated"):
    return (200, {"access_token": "new", "refresh_token": refresh, "expires_in": 3600})


async def test_the_renewal_uses_the_stored_sign_in_address():
    session = _Session({OTHER_TOKEN: _refresh_answer()})
    tokens = await OAuthClient(session).refresh("old", token_url=OTHER_TOKEN)
    assert [url for _method, url, _ in session.requests] == [OTHER_TOKEN]
    assert tokens.token_url == OTHER_TOKEN
    assert tokens.refresh_token == "rotated"
    assert tokens_to_data(tokens)[CONF_TOKEN_ENDPOINT] == OTHER_TOKEN


@pytest.mark.parametrize(
    "stored",
    [None, "https://example.test/token", OAUTH_TOKEN_URL],
    ids=["none", "other_host", "fixed_address"],
)
async def test_without_a_valid_stored_address_the_fixed_one_is_used(stored):
    session = _Session({OAUTH_TOKEN_URL: _refresh_answer()})
    tokens = await OAuthClient(session).refresh("old", token_url=stored)
    assert [url for _method, url, _ in session.requests] == [OAUTH_TOKEN_URL]
    assert tokens.token_url is None


@pytest.mark.parametrize("status", [404, 405])
async def test_a_stored_address_that_does_not_exist_falls_back_once(status):
    session = _Session(
        {OTHER_TOKEN: (status, {}), OAUTH_TOKEN_URL: _refresh_answer("fixed-rotated")}
    )
    tokens = await OAuthClient(session).refresh("old", token_url=OTHER_TOKEN)
    assert [url for _method, url, _ in session.requests] == [
        OTHER_TOKEN,
        OAUTH_TOKEN_URL,
    ]
    assert tokens.refresh_token == "fixed-rotated"
    assert tokens.token_url is None


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        pytest.param(
            (400, {"error": "invalid_grant"}),
            RefreshTokenRejected,
            id="400-renewal_rejected",
        ),
        ((418, {}), UnexpectedHttpStatus),
    ],
)
async def test_other_answers_of_the_stored_address_never_fall_back(answer, error):
    session = _Session({OTHER_TOKEN: answer})
    with pytest.raises(error):
        await OAuthClient(session).refresh("old", token_url=OTHER_TOKEN)
    assert [url for _method, url, _ in session.requests] == [OTHER_TOKEN]


class _Client:
    def __init__(self) -> None:
        self.calls: list[dict] = []

    async def refresh(self, refresh_token, **kwargs) -> AuthTokens:
        self.calls.append(kwargs)
        return AuthTokens("new", "rotated", 10_000.0, token_url=kwargs.get("token_url"))


@pytest.mark.parametrize(
    "token_url", [None, OTHER_TOKEN], ids=["none", "other_address"]
)
async def test_the_session_manager_passes_a_stored_address_only(token_url):
    client = _Client()
    manager = TokenManager(
        client,
        AuthTokens("old", "refresh", 0.0, token_url=token_url),
        lambda tokens: None,
        clock=lambda: 1000.0,
    )
    assert await manager.get_access_token() == "new"
    (call,) = client.calls
    assert ("token_url" in call) is (token_url is not None)
    if token_url is not None:
        assert call["token_url"] == token_url
        assert manager.tokens.token_url == token_url


async def test_a_renewal_never_reads_the_configuration():
    session = _Session({OAUTH_TOKEN_URL: _refresh_answer()})
    manager = TokenManager(
        OAuthClient(session), AuthTokens("old", "refresh", 0.0), lambda tokens: None
    )
    await manager.get_access_token()
    assert DISCOVERY_URL not in [url for _method, url, _ in session.requests]


# --- a stored address goes with the sign-in that used it ------------------------


def _stored_entry(hass, layout: str):
    """An entry whose tokens came from another token address (L-49)."""
    stored = tokens_to_data(AuthTokens("old", "refresh", 100.0, token_url=OTHER_TOKEN))
    if layout == "legacy":
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id="buderus:test",
            data={
                CONF_BRAND: Brand.BUDERUS.value,
                CONF_GATEWAY_IDS: ["gateway-one"],
                **stored,
            },
        )
        entry.add_to_hass(hass)
        return entry, None
    entry, cloud, _ = entry_for(hass)
    data = deepcopy(dict(entry.data))
    data["connections"][cloud]["credentials"].update(stored)
    hass.config_entries.async_update_entry(entry, data=data)
    return entry, cloud


def _stored_credentials(entry, connection):
    if connection is None:
        return entry.data
    return entry.data["connections"][connection]["credentials"]


@pytest.mark.parametrize("layout", ["legacy", "connections"])
async def test_a_renewal_at_the_fixed_address_removes_the_stored_one(hass, layout):
    entry, connection = _stored_entry(hass, layout)
    configuration = EntryConfiguration(entry, connection)
    previous = configuration.tokens()
    assert previous.token_url == OTHER_TOKEN
    session = _Session(
        {OTHER_TOKEN: (404, {}), OAUTH_TOKEN_URL: _refresh_answer("fixed-rotated")}
    )
    manager = TokenManager(
        OAuthClient(session),
        previous,
        lambda tokens: hass.config_entries.async_update_entry(
            entry,
            data=configuration.rotated_data(configuration.context(), previous, tokens),
        ),
        clock=lambda: 1000.0,
    )
    assert await manager.get_access_token() == "new"
    assert CONF_TOKEN_ENDPOINT not in _stored_credentials(entry, connection)
    after = EntryConfiguration(entry, connection).tokens()
    assert after.refresh_token == "fixed-rotated"
    assert after.token_url is None
    # The next renewal asks only the fixed address.
    session.requests.clear()
    await OAuthClient(session).refresh("fixed-rotated", token_url=after.token_url)
    assert [url for _method, url, _ in session.requests] == [OAUTH_TOKEN_URL]


@pytest.mark.parametrize("layout", ["legacy", "connections"])
async def test_a_renewal_at_the_stored_address_keeps_it(hass, layout):
    entry, connection = _stored_entry(hass, layout)
    configuration = EntryConfiguration(entry, connection)
    previous = configuration.tokens()
    renewed = await OAuthClient(_Session({OTHER_TOKEN: _refresh_answer()})).refresh(
        "refresh", token_url=previous.token_url
    )
    data = configuration.rotated_data(configuration.context(), previous, renewed)
    hass.config_entries.async_update_entry(entry, data=data)
    assert _stored_credentials(entry, connection)[CONF_TOKEN_ENDPOINT] == OTHER_TOKEN


async def test_a_new_sign_in_without_another_address_removes_the_stored_one(
    hass, enable_custom_integrations
):
    """The sign-in of an older entry, through the dialog of the integration."""
    entry, _ = _stored_entry(hass, "legacy")
    result = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={"source": config_entries.SOURCE_REAUTH, "entry_id": entry.entry_id},
        data=dict(entry.data),
    )
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["step_id"] == "auth"
    with (
        patch.object(hass.config_entries, "async_reload", AsyncMock()),
        patch.object(
            OAuthClient,
            "exchange_code",
            AsyncMock(return_value=AuthTokens("new", "new-refresh", 9000.0)),
        ),
        patch(
            "custom_components.bosch_buderus_heating.config_flow.PointTClient.get_gateways",
            AsyncMock(return_value=(Gateway("gateway-one"),)),
        ),
    ):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_REDIRECT_URL: _redirect(result)}
        )
    assert result["type"] is FlowResultType.ABORT
    assert await flow_outcome(hass, result) == "reauth_successful"
    assert entry.data["refresh_token"] == "new-refresh"
    assert CONF_TOKEN_ENDPOINT not in entry.data
    assert EntryConfiguration(entry).tokens().token_url is None


@pytest.mark.parametrize(
    ("token_url", "kept"),
    [(None, None), (OTHER_TOKEN, OTHER_TOKEN)],
    ids=["fixed_address", "other_address"],
)
async def test_a_confirmed_sign_in_of_an_access_replaces_the_stored_address(
    hass, token_url, kept
):
    entry, cloud = _stored_entry(hass, "connections")
    management = ConfigurationManagement(hass, entry)
    tokens = AuthTokens("new", "new-refresh", 10**12, token_url=token_url)
    account = EntryConfiguration(entry, cloud).cloud_data()["bacon_account"]
    with (
        patch(
            MANAGEMENT + ".PointTClient.get_gateways",
            AsyncMock(return_value=(Gateway("000123"),)),
        ),
        patch(MANAGEMENT + ".discover", AsyncMock(return_value=((), account))),
    ):
        await management.async_reauthenticate(management.edit(cloud), tokens)
    credentials = _stored_credentials(entry, cloud)
    assert credentials["refresh_token"] == "new-refresh"
    assert credentials.get(CONF_TOKEN_ENDPOINT) == kept
    assert EntryConfiguration(entry, cloud).tokens().token_url == kept


# --- the exchange of the code ---------------------------------------------------

_GRANT = AuthorizationGrant("one-time-code", "verifier")


def _code_answer():
    return (200, {"access_token": "a", "refresh_token": "r", "expires_in": 3600})


@pytest.mark.parametrize("status", [404, 405])
async def test_a_found_address_that_does_not_exist_exchanges_at_the_fixed_one(
    status,
):
    session = _Session({OTHER_TOKEN: (status, {}), OAUTH_TOKEN_URL: _code_answer()})
    tokens = await OAuthClient(session, token_url=OTHER_TOKEN).exchange_code(
        Brand.BUDERUS, _GRANT
    )
    assert [url for _method, url, _ in session.requests] == [
        OTHER_TOKEN,
        OAUTH_TOKEN_URL,
    ]
    # The same one-time code goes to the fixed address; nothing is stored.
    assert [kwargs["data"]["code"] for _m, _u, kwargs in session.requests] == [
        "one-time-code",
        "one-time-code",
    ]
    assert tokens.refresh_token == "r"
    assert CONF_TOKEN_ENDPOINT not in tokens_to_data(tokens)


@pytest.mark.parametrize(
    ("address", "answer", "error"),
    [
        pytest.param(OTHER_TOKEN, (400, {}), AuthenticationError, id="other-400"),
        pytest.param(OTHER_TOKEN, (418, {}), UnexpectedHttpStatus, id="other-418"),
        pytest.param(OAUTH_TOKEN_URL, (404, {}), UnexpectedHttpStatus, id="fixed-404"),
    ],
)
async def test_other_exchange_answers_never_fall_back(address, answer, error):
    session = _Session({address: answer})
    with pytest.raises(error):
        await OAuthClient(session, token_url=address).exchange_code(
            Brand.BUDERUS, _GRANT
        )
    assert [url for _method, url, _ in session.requests] == [address]


async def test_the_dialog_signs_in_when_the_found_exchange_address_does_not_exist(
    hass, enable_custom_integrations
):
    session = _Session(
        {
            OTHER_TOKEN: (404, {}),
            OAUTH_TOKEN_URL: _code_answer(),
        }
    )
    with (
        patch(DISCOVER, AsyncMock(return_value=DISCOVERED)),
        patch(
            "custom_components.bosch_buderus_heating.cloud_auth_flow.async_get_clientsession",
            return_value=session,
        ),
    ):
        result = await _auth_form(hass)
        with patch(
            "custom_components.bosch_buderus_heating.config_flow.PointTClient.get_gateways",
            AsyncMock(return_value=(Gateway("gateway-one"),)),
        ):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_REDIRECT_URL: _redirect(result)}
            )
    assert result["step_id"] == "gateways"
    assert [url for _method, url, _ in session.requests] == [
        OTHER_TOKEN,
        OAUTH_TOKEN_URL,
    ]
