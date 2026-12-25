"""L-49: the addresses of the sign-in, from the OpenID configuration.

At a sign-in (setup or a new sign-in) the SingleKey ID configuration
(``/.well-known/openid-configuration``) is read once for the addresses of
the authorization and token endpoints, like the app does. Only addresses on
the SingleKey ID host itself are taken (https, port 443, no user name); any
failure, a missing or another address keeps the fixed addresses. A renewal
never reads the configuration: it uses the token address stored with the
sign-in, or the fixed one.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Final
from urllib.parse import urlsplit

import aiohttp

from ..json_answer import load_answer
from .const import DEFAULT_USER_AGENT, OAUTH_AUTHORIZE_URL, OAUTH_TOKEN_URL

_LOGGER = logging.getLogger(__name__)

SIGN_IN_HOST: Final = "singlekey-id.com"
DISCOVERY_URL: Final = f"https://{SIGN_IN_HOST}/auth/.well-known/openid-configuration"
DISCOVERY_TIMEOUT: Final = aiohttp.ClientTimeout(total=10, connect=5)
_MAX_ANSWER: Final = 64 * 1024
_MAX_ADDRESS: Final = 512


@dataclass(frozen=True, slots=True)
class SignInEndpoints:
    """The authorization and token addresses of one sign-in."""

    authorize_url: str = OAUTH_AUTHORIZE_URL
    token_url: str = OAUTH_TOKEN_URL
    discovered: bool = False


FIXED_ENDPOINTS: Final = SignInEndpoints()


def sign_in_address(value: object) -> str | None:
    """The address if it is a plain https address on the SingleKey ID host."""
    if not isinstance(value, str) or not 0 < len(value) <= _MAX_ADDRESS:
        return None
    if not value.isprintable() or value != value.strip():
        return None
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        return None
    if (
        parts.scheme != "https"
        or (parts.hostname or "").lower() != SIGN_IN_HOST
        or parts.netloc.lower() not in (SIGN_IN_HOST, f"{SIGN_IN_HOST}:443")
        or port not in (None, 443)
        or parts.username is not None
        or parts.password is not None
        or parts.fragment
        or parts.query
        or not parts.path.startswith("/")
        or "\\" in value
    ):
        return None
    return value


async def _read_bounded(response: aiohttp.ClientResponse) -> bytes | None:
    chunks: list[bytes] = []
    size = 0
    async for chunk in response.content.iter_chunked(8192):
        size += len(chunk)
        if size > _MAX_ANSWER:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


async def async_discover_sign_in(session: aiohttp.ClientSession) -> SignInEndpoints:
    """The addresses of the configuration, else the fixed ones; never raises."""
    try:
        async with session.get(
            DISCOVERY_URL,
            headers={"Accept": "application/json", "User-Agent": DEFAULT_USER_AGENT},
            timeout=DISCOVERY_TIMEOUT,
            allow_redirects=False,
        ) as response:
            if response.status != 200:
                _LOGGER.debug("Sign-in configuration answered %s", response.status)
                return FIXED_ENDPOINTS
            raw = await _read_bounded(response)
        if raw is None:
            return FIXED_ENDPOINTS
        payload = load_answer(raw.decode("utf-8"))
    except Exception as err:  # any failure: the fixed addresses, never an error
        _LOGGER.debug("Sign-in configuration not read (%s)", type(err).__name__)
        return FIXED_ENDPOINTS
    if not isinstance(payload, dict):
        return FIXED_ENDPOINTS
    authorize_url = sign_in_address(payload.get("authorization_endpoint"))
    token_url = sign_in_address(payload.get("token_endpoint"))
    if authorize_url is None or token_url is None:
        _LOGGER.debug("Sign-in configuration has no usable addresses")
        return FIXED_ENDPOINTS
    return SignInEndpoints(authorize_url, token_url, discovered=True)
