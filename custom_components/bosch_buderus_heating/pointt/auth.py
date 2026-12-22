"""Bosch/Buderus SingleKey ID OAuth and PKCE helpers."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
import secrets
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from time import monotonic, time
from urllib.parse import ParseResult, parse_qs, urlencode, urlparse

import aiohttp

from ..json_answer import load_answer
from .const import (
    DEFAULT_CONNECT_TIMEOUT,
    DEFAULT_USER_AGENT,
    OAUTH_AUTHORIZE_URL,
    OAUTH_CLIENT_ID,
    OAUTH_SCOPES,
    OAUTH_TOKEN_URL,
    TOKEN_TOTAL_TIMEOUT,
)
from .exceptions import (
    AuthenticationError,
    AuthorizationCodeConsumed,
    InvalidPayload,
    OAuthCodeWithoutAddress,
    OAuthFlowExpired,
    OAuthRedirectError,
    OAuthStateMismatch,
    RateLimited,
    RefreshRefused,
    RefreshTokenRejected,
    RequestTimeout,
    ServiceUnavailable,
    TokenEndpointRejection,
    UnexpectedHttpStatus,
)
from .models import AuthTokens, Brand
from .oidc_discovery import sign_in_address
from .redaction import safe_error_text
from .retry_after import parse_retry_after


def _base64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


@dataclass(frozen=True, slots=True)
class PKCEContext:
    """Fresh OAuth request correlation and PKCE values."""

    code_verifier: str = field(repr=False)
    code_challenge: str
    state: str = field(repr=False)
    nonce: str = field(repr=False)
    created_at: float


@dataclass(frozen=True, slots=True)
class AuthorizationGrant:
    """Validated authorization code and its one-time verifier."""

    code: str = field(repr=False)
    code_verifier: str = field(repr=False)


def create_pkce_context(*, now: float | None = None) -> PKCEContext:
    """Create fresh state, nonce, verifier, and S256 challenge."""
    verifier = _base64url(secrets.token_bytes(64))
    challenge = _base64url(hashlib.sha256(verifier.encode("ascii")).digest())
    return PKCEContext(
        code_verifier=verifier,
        code_challenge=challenge,
        state=secrets.token_urlsafe(32),
        nonce=secrets.token_urlsafe(32),
        created_at=monotonic() if now is None else now,
    )


def build_authorization_url(
    brand: Brand, context: PKCEContext, authorize_url: str = OAUTH_AUTHORIZE_URL
) -> str:
    """Build a brand-specific SingleKey ID authorization URL."""
    query = urlencode(
        {
            "client_id": OAUTH_CLIENT_ID,
            "redirect_uri": brand.redirect_uri,
            "response_type": "code",
            "scope": " ".join(OAUTH_SCOPES),
            "state": context.state,
            "nonce": context.nonce,
            "code_challenge": context.code_challenge,
            "code_challenge_method": "S256",
            "prompt": "login",
            "style_id": brand.style_id,
        }
    )
    return f"{authorize_url}?{query}"


def _split_redirect(redirect_url: str) -> ParseResult:
    try:
        return urlparse(redirect_url.strip())
    except ValueError as err:
        # For example an unpaired "[" in the host part ("Invalid IPv6 URL").
        raise OAuthRedirectError("OAuth redirect URI could not be parsed") from err


def _redirect_parameters(brand: Brand, redirect_url: str) -> dict[str, list[str]]:
    parsed = _split_redirect(redirect_url)
    expected = urlparse(brand.redirect_uri)
    if (
        parsed.scheme != expected.scheme
        or parsed.netloc != expected.netloc
        or parsed.path != expected.path
    ):
        raise OAuthRedirectError("OAuth redirect URI did not match the selected brand")
    return parse_qs(parsed.query or parsed.fragment, keep_blank_values=True)


# What ends an app address inside a pasted console line: blanks, the quotes
# Chrome, Edge and Firefox put around it, and angle brackets.
_QUOTES = (
    "'\"\x60"
    "\N{LEFT SINGLE QUOTATION MARK}\N{RIGHT SINGLE QUOTATION MARK}"
    "\N{SINGLE LOW-9 QUOTATION MARK}\N{LEFT DOUBLE QUOTATION MARK}"
    "\N{RIGHT DOUBLE QUOTATION MARK}\N{DOUBLE LOW-9 QUOTATION MARK}"
    "\N{LEFT-POINTING DOUBLE ANGLE QUOTATION MARK}"
    "\N{RIGHT-POINTING DOUBLE ANGLE QUOTATION MARK}"
)
_ADDRESS_END = re.compile(f"[\\s<>{re.escape(_QUOTES)}]")
# Punctuation that follows an unquoted address in a sentence.
_SENTENCE_END = ".,;:!?)"
_LINE_BREAK = re.compile(r"[ \t]*[\r\n]+[ \t]*")
# The codes of the sign-in service end in "-1". A code cut off before it while
# copying (only hexadecimal digits, perhaps with the dash) is completed.
_CUT_CODE = re.compile(r"[0-9A-Fa-f]{32,}-?")
# A bare authorization code: one token of URL characters, no address.
_BARE_CODE = re.compile(r"[A-Za-z0-9._~%+=-]{8,}")


def redirect_candidates(brand: Brand, text: str) -> list[str]:
    """Return the app addresses of ``brand`` found in a pasted text.

    The text may be the address alone, the address in quotes or a whole console
    line such as ``Failed to launch '…' because …``. Line breaks in the pasted
    text are ignored. Each address is listed once, in the order of the text.
    """
    joined = _LINE_BREAK.sub("", text)
    prefix = re.compile(
        re.escape(f"{urlparse(brand.redirect_uri).scheme}://"), re.IGNORECASE
    )
    found: list[str] = []
    position = 0
    while (start := prefix.search(joined, position)) is not None:
        end = _ADDRESS_END.search(joined, start.end())
        stop = len(joined) if end is None else end.start()
        candidate = joined[start.start() : stop].rstrip(_SENTENCE_END)
        if candidate not in found:
            found.append(candidate)
        position = stop
    return found


def is_code_without_address(text: str) -> bool:
    """Return whether the pasted text is only a code without the app address.

    Without the address the state of the sign-in attempt is missing, and the
    state check stays mandatory.
    """
    value = text.strip().strip(_QUOTES)
    if "://" in value:
        return False
    if _BARE_CODE.fullmatch(value):
        return True
    parameters = parse_qs(value.lstrip("?#&"), keep_blank_values=True)
    return "code" in parameters and "state" not in parameters


def _parse_one_redirect(brand: Brand, redirect_url: str, *, expected_state: str) -> str:
    parameters = _redirect_parameters(brand, redirect_url)
    if "error" in parameters:
        raise OAuthRedirectError("Authorization server returned an OAuth error")
    received_state = parameters.get("state", [None])[0]
    if not secrets.compare_digest(received_state or "", expected_state):
        raise OAuthStateMismatch("OAuth redirect state did not match")
    code = parameters.get("code", [None])[0]
    if not code:
        raise OAuthRedirectError("OAuth redirect did not contain a code")
    if _CUT_CODE.fullmatch(code):
        code = f"{code.removesuffix('-')}-1"
    return code


def parse_redirect_url(brand: Brand, redirect_url: str, *, expected_state: str) -> str:
    """Validate the application redirect and return its code.

    ``redirect_url`` is the complete app address or a pasted text that holds
    it, for example the whole console line. The state of the sign-in attempt
    must match in every case; a code without the address is refused.
    """
    candidates = redirect_candidates(brand, redirect_url)
    if not candidates:
        if is_code_without_address(redirect_url):
            raise OAuthCodeWithoutAddress("Only a code was pasted, not the address")
        candidates = [redirect_url]
    first_error: AuthenticationError | None = None
    for candidate in candidates:
        try:
            return _parse_one_redirect(brand, candidate, expected_state=expected_state)
        except AuthenticationError as err:
            if first_error is None:
                first_error = err
    assert first_error is not None
    raise first_error


@dataclass(slots=True)
class OAuthFlow:
    """One short-lived authorization flow whose redirect is consumed once."""

    brand: Brand
    context: PKCEContext
    max_age: float = 600.0
    # L-49: the authorization address of this sign-in (discovered or fixed).
    authorize_url: str = OAUTH_AUTHORIZE_URL
    _consumed: bool = field(default=False, init=False, repr=False)

    @classmethod
    def create(
        cls,
        brand: Brand,
        *,
        now: float | None = None,
        authorize_url: str = OAUTH_AUTHORIZE_URL,
    ) -> OAuthFlow:
        """Create a fresh flow for one brand."""
        return cls(
            brand=brand,
            context=create_pkce_context(now=now),
            authorize_url=authorize_url,
        )

    @property
    def authorization_url(self) -> str:
        """Return the URL the user should open."""
        return build_authorization_url(self.brand, self.context, self.authorize_url)

    def consume_redirect(
        self, redirect_url: str, *, now: float | None = None
    ) -> AuthorizationGrant:
        """Validate and consume one redirect URL."""
        if self._consumed:
            raise AuthorizationCodeConsumed("OAuth redirect was already consumed")
        if self.is_expired(now=now):
            raise OAuthFlowExpired("OAuth flow expired")
        code = parse_redirect_url(
            self.brand, redirect_url, expected_state=self.context.state
        )
        self._consumed = True
        return AuthorizationGrant(code=code, code_verifier=self.context.code_verifier)

    def is_expired(self, *, now: float | None = None) -> bool:
        """Return whether this attempt needs a new authorization link."""
        current = monotonic() if now is None else now
        return current - self.context.created_at > self.max_age


class OAuthClient:
    """Async OAuth token endpoint client using an injected aiohttp session."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        token_url: str = OAUTH_TOKEN_URL,
        clock: Callable[[], float] = time,
        user_agent: str = DEFAULT_USER_AGENT,
    ) -> None:
        self._session = session
        self._token_url = token_url
        self._clock = clock
        self._user_agent = user_agent
        self._timeout = aiohttp.ClientTimeout(
            connect=DEFAULT_CONNECT_TIMEOUT, total=TOKEN_TOTAL_TIMEOUT
        )

    async def exchange_code(
        self, brand: Brand, grant: AuthorizationGrant
    ) -> AuthTokens:
        """Exchange a validated authorization code for tokens.

        L-49: where a token address other than the fixed one answers that it
        does not exist (404 or 405), the code was not taken, so the exchange
        goes once to the fixed address instead.
        """
        data = {
            "grant_type": "authorization_code",
            "client_id": OAUTH_CLIENT_ID,
            "code": grant.code,
            "code_verifier": grant.code_verifier,
            "redirect_uri": brand.redirect_uri,
        }
        try:
            return await self._token_request(
                data, refresh_request=False, fallback_refresh_token=None
            )
        except UnexpectedHttpStatus as err:
            if self._token_url == OAUTH_TOKEN_URL or err.status not in (404, 405):
                raise
        return await self._token_request(
            data,
            refresh_request=False,
            fallback_refresh_token=None,
            token_url=OAUTH_TOKEN_URL,
        )

    async def refresh(
        self,
        refresh_token: str,
        *,
        answer_timeout: float | None = None,
        token_url: str | None = None,
    ) -> AuthTokens:
        """Rotate a refresh token and return the new token set.

        ``answer_timeout`` replaces the total time for the answer of this request;
        the time to establish the connection stays the same (X39).
        ``token_url``: the token address stored with the sign-in (L-49). Where
        it answers that it does not exist (404 or 405), nothing was taken, so
        the request goes once to the fixed address instead.
        """
        data = {
            "grant_type": "refresh_token",
            "client_id": OAUTH_CLIENT_ID,
            "refresh_token": refresh_token,
        }
        timeout = (
            self._timeout
            if answer_timeout is None
            else aiohttp.ClientTimeout(
                connect=DEFAULT_CONNECT_TIMEOUT, total=answer_timeout
            )
        )
        stored = sign_in_address(token_url)
        try:
            return await self._token_request(
                data,
                refresh_request=True,
                fallback_refresh_token=refresh_token,
                client_timeout=timeout,
                token_url=stored,
            )
        except UnexpectedHttpStatus as err:
            if (
                stored is None
                or stored == OAUTH_TOKEN_URL
                or err.status not in (404, 405)
            ):
                raise
        return await self._token_request(
            data,
            refresh_request=True,
            fallback_refresh_token=refresh_token,
            client_timeout=timeout,
            token_url=OAUTH_TOKEN_URL,
        )

    async def _token_request(
        self,
        data: Mapping[str, str],
        *,
        refresh_request: bool,
        fallback_refresh_token: str | None,
        client_timeout: aiohttp.ClientTimeout | None = None,
        token_url: str | None = None,
    ) -> AuthTokens:
        url = self._token_url if token_url is None else token_url
        headers = {
            "Accept": "application/json",
            "User-Agent": self._user_agent,
        }
        try:
            async with self._session.post(
                url,
                data=data,
                headers=headers,
                timeout=self._timeout if client_timeout is None else client_timeout,
                # A redirect would resend the refresh token or the code
                # verifier to the redirect target, possibly another host.
                allow_redirects=False,
            ) as response:
                if response.status in {400, 401, 403}:
                    if refresh_request:
                        rejection = await _read_rejection(response)
                        if rejection.oauth_error in _DEFINITE_REFRESH_REJECTIONS:
                            raise RefreshTokenRejected(rejection=rejection)
                        raise RefreshRefused(response.status, rejection=rejection)
                    raise AuthenticationError("Authorization code was rejected")
                if response.status == 429:
                    raise RateLimited(
                        parse_retry_after(
                            response.headers.get("Retry-After"), now=self._clock()
                        )
                    )
                if response.status >= 500:
                    raise ServiceUnavailable(response.status)
                if not 200 <= response.status < 300:
                    raise UnexpectedHttpStatus(response.status)
                raw = await _read_bounded(response, _MAX_TOKEN_RESPONSE)
        except TimeoutError as err:
            # X39: only a timeout while connecting proves that the request
            # never left; after that it may have reached the service.
            raise RequestTimeout(
                "OAuth token request timed out",
                request_sent=not isinstance(err, aiohttp.ConnectionTimeoutError),
            ) from err
        except aiohttp.ClientConnectorError as err:
            raise ServiceUnavailable(request_sent=False) from err
        except aiohttp.ClientError as err:
            # The connection broke after it was established: the request may
            # have reached the service and only its answer was lost.
            raise ServiceUnavailable(request_sent=True) from err
        if raw is None:
            raise InvalidPayload("OAuth token response exceeded the size limit")
        try:
            payload = load_answer(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError) as err:
            raise InvalidPayload("OAuth token response was not valid JSON") from err

        if not isinstance(payload, Mapping):
            raise InvalidPayload("OAuth token response must be an object")
        access_token = payload.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            raise InvalidPayload("OAuth token response did not contain an access token")
        refresh_token = payload.get("refresh_token", fallback_refresh_token)
        if "refresh_token" in payload and (
            not isinstance(refresh_token, str) or not refresh_token.strip()
        ):
            raise InvalidPayload("OAuth refresh token must be a non-empty string")
        issued_at = self._clock()
        # S-48: like the app, an answer without a usable lifetime is taken;
        # its expiry comes from expires_at, the access token or a short
        # default. D15: a lifetime of 0 or less is kept as an access token
        # that is expired on arrival. The answer may still rotate the refresh
        # token, so it is not rejected; the token manager refreshes again
        # within its retry limits.
        lifetime, expiry_source = token_lifetime(payload, access_token, issued_at)
        token_type = payload.get("token_type", "Bearer")
        if not isinstance(token_type, str):
            raise InvalidPayload("OAuth token type must be a string")
        scope_value = payload.get("scope", "")
        if isinstance(scope_value, str):
            scope = tuple(scope_value.split())
        elif isinstance(scope_value, list) and all(
            isinstance(item, str) for item in scope_value
        ):
            scope = tuple(scope_value)
        else:
            raise InvalidPayload("OAuth scope must be a string or string array")
        return AuthTokens(
            access_token=access_token,
            refresh_token=refresh_token,
            expires_at=issued_at + lifetime,
            token_type=token_type,
            scope=scope,
            issued_at=issued_at,
            refresh_expires_in=_optional_duration(payload.get("refresh_expires_in")),
            refresh_token_returned="refresh_token" in payload,
            expiry_source=expiry_source,
            # L-49: a token address other than the fixed one goes with the
            # tokens, so the renewal uses it again.
            token_url=url if url != OAUTH_TOKEN_URL and sign_in_address(url) else None,
        )


_MAX_REJECTION_BODY = 4096
_MAX_TOKEN_RESPONSE = 64 * 1024
# Only these OAuth answers say that the refresh token itself is unusable. Any
# other refusal (an HTML page, an empty body, another code) is retried later.
_DEFINITE_REFRESH_REJECTIONS = frozenset(
    {"invalid_grant", "invalid_client", "unauthorized_client", "unsupported_grant_type"}
)
_OAUTH_ERROR = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_CONTENT_TYPE = re.compile(r"[a-z0-9.+-]{1,32}/[a-z0-9.+-]{1,64}")


async def _read_rejection(response: aiohttp.ClientResponse) -> TokenEndpointRejection:
    """Summarize a rejected token response without retaining its body."""
    content_type = response.headers.get("Content-Type", "").split(";", 1)[0]
    content_type = content_type.strip().lower()
    safe_type = content_type if _CONTENT_TYPE.fullmatch(content_type) else None
    if content_type and safe_type is None:
        safe_type = "other"
    try:
        raw = await _read_bounded(response, _MAX_REJECTION_BODY, truncate=True)
    except aiohttp.ClientError, TimeoutError:
        return TokenEndpointRejection(
            response.status, body_format="unreadable", content_type=safe_type
        )
    if raw is None or not raw.strip():
        return TokenEndpointRejection(
            response.status, body_format="empty", content_type=safe_type
        )
    try:
        payload = json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError, ValueError:
        return TokenEndpointRejection(
            response.status, body_format="non_json", content_type=safe_type
        )
    if not isinstance(payload, Mapping):
        return TokenEndpointRejection(
            response.status, body_format="json_non_object", content_type=safe_type
        )
    error = payload.get("error")
    safe_error = None
    if isinstance(error, str):
        safe_error = error if _OAUTH_ERROR.fullmatch(error) else "other"
    return TokenEndpointRejection(
        response.status,
        oauth_error=safe_error,
        oauth_error_description=_safe_description(payload.get("error_description")),
        body_format="json",
        content_type=safe_type,
    )


async def _read_bounded(
    response: aiohttp.ClientResponse, limit: int, *, truncate: bool = False
) -> bytes | None:
    """Read until the end of the body, also across chunks, up to ``limit``.

    A single ``read(n)`` only returns what is buffered, so a body sent in
    several chunks would be cut short. Returns None when the body is longer
    than ``limit``, unless ``truncate`` keeps its first ``limit`` bytes.
    """
    body = bytearray()
    while chunk := await response.content.read(limit + 1 - len(body)):
        body.extend(chunk)
        if len(body) > limit:
            return bytes(body[:limit]) if truncate else None
    return bytes(body)


def _safe_description(value: object) -> str | None:
    """Keep a short human-readable reason; drop anything resembling a secret.

    The same rule as for the error texts of the heating cloud: accounts,
    network addresses, identifiers with digits and opaque runs never stay.
    """
    return safe_error_text(value)


# S-48: the lifetime of an access token whose answer names none it can use,
# renewed early (at half of it) and at once when the cloud rejects the token.
DEFAULT_TOKEN_LIFETIME = 900.0
# An absolute expiry above this is in milliseconds (the year 5138 in seconds).
_MILLISECONDS_FROM = 1e11
_MAX_ACCESS_TOKEN = 16 * 1024
_NUMBER_TEXT = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)")


def _number(value: object) -> float | None:
    """A finite number, also written as text ("3600"); else None."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str):
        value = value.strip()
        if not _NUMBER_TEXT.fullmatch(value):
            return None
    elif not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except OverflowError, ValueError:
        return None
    return number if math.isfinite(number) else None


def _absolute_seconds(value: object) -> float | None:
    """An absolute time in Unix seconds (milliseconds are converted)."""
    number = _number(value)
    if number is None or number <= 0:
        return None
    return number / 1000 if number > _MILLISECONDS_FROM else number


def _jwt_expiry(access_token: str) -> float | None:
    """The ``exp`` claim of an access token that is a JWT, unverified.

    Only for the renewal time: the token is never trusted for anything else.
    """
    if len(access_token) > _MAX_ACCESS_TOKEN:
        return None
    parts = access_token.split(".")
    if len(parts) != 3 or not parts[1]:
        return None
    try:
        padded = parts[1] + "=" * (-len(parts[1]) % 4)
        claims = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
    except ValueError, UnicodeError:
        return None
    if not isinstance(claims, dict):
        return None
    return _absolute_seconds(claims.get("exp"))


def token_lifetime(
    payload: Mapping[str, object], access_token: str, now: float
) -> tuple[float, str]:
    """The access token's lifetime in seconds and where it came from.

    ``expires_in`` (a number, also as text), else ``expires_at``, else the
    ``exp`` claim of the access token, else ``DEFAULT_TOKEN_LIFETIME``.
    Never below 0 (D15); a missing or unusable value is never an error.
    """
    if (seconds := _number(payload.get("expires_in"))) is not None:
        return max(0.0, seconds), "expires_in"
    if (at := _absolute_seconds(payload.get("expires_at"))) is not None:
        return max(0.0, at - now), "expires_at"
    if (exp := _jwt_expiry(access_token)) is not None:
        return max(0.0, exp - now), "access_token"
    return DEFAULT_TOKEN_LIFETIME, "default"


def _optional_duration(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    duration = float(value)
    return duration if math.isfinite(duration) and duration >= 0 else None
