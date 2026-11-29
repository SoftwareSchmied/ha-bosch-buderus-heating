"""Bounded, authenticated read access to the Bacon claiming service."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Collection
from time import monotonic, time
from typing import Protocol

import aiohttp

from ..json_answer import load_answer
from ..pointt.exceptions import (
    AuthenticationError,
    PointTError,
    RateLimited,
    SignInRateLimited,
)
from ..pointt.retry_after import (
    MAX_CLOUD_PAUSE_SECONDS,
    MIN_CLOUD_PAUSE_SECONDS,
    parse_retry_after,
)
from ..pointt.transport import RateLimitBackoff
from .models import (
    CLAIM_URL,
    CLAIM_V2_URL,
    DEFAULT_REGION,
    LIVE_URL,
    MAX_BYTES,
    USER_AGENT,
    BaconError,
    account_key,
    broker_host,
    claim_records,
    device_list,
    history_url,
    regional_live_url,
    token_subject,
)

# Answers of the record list that mean it is not offered (yet): the earlier
# list is used instead, and the record list is asked again after an hour.
# Once the record list answered in a session, such an answer is a failed
# request: the region and the list stay. Only when it still answers so an
# hour after the first such answer, without a valid one since, is it no
# longer offered, and the earlier list stands in again.
_LIST_UNSUPPORTED = frozenset({404, 405})
_LIST_FALLBACK = frozenset({"list_unsupported", "invalid_device_list"})
V2_RETRY_SECONDS = 3600.0
# Failures of the check of the earlier list that are raised (never only a
# missing check): a rejected sign-in, another account, a stopped source.
_CHECK_FATAL = frozenset({"authentication", "account_changed", "source_stopped"})
# The failure of the check that is still an answer of the earlier list; any
# other (a server error, no connection, a pause) is asked again an hour later.
_CHECK_ANSWERED = frozenset({"invalid_device_list"})
# A label for the default of ``v2_url``: the record list next to the default
# list only (a list of another address has no record list).
_DEFAULT = ""


class TokenProvider(Protocol):
    async def get_access_token(
        self, *, force_refresh: bool = False, rejected_token: str | None = None
    ) -> str: ...


class BaconClient:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        tokens: TokenProvider,
        *,
        url: str = CLAIM_URL,
        v2_url: str | None = _DEFAULT,
        clock: Callable[[], float] = monotonic,
        request_guard: Callable[[], None] = lambda: None,
        backoff: RateLimitBackoff | None = None,
        request_semaphore: asyncio.Semaphore | None = None,
        expected_account: str | None = None,
        live_url: str | None = None,
        regional_live: Callable[[str], str] | None = None,
    ) -> None:
        self.session, self.tokens, self.url, self.clock = session, tokens, url, clock
        if live_url is None:
            live_url = (
                url.removesuffix("devices") + "live"
                if url != CLAIM_URL and url.endswith("/devices")
                else LIVE_URL
            )
        self.live_url = live_url
        # P21.8: a report the address without a region does not offer (404 or
        # 405) is tried once on the claiming service of the account's region;
        # the address that took it is kept for the session.
        self._regional_live = (
            regional_live
            if regional_live is not None
            else regional_live_url
            if live_url == LIVE_URL
            else None
        )
        self.live_host = "regionless"
        # P18.1: the record list names the region of the account; the earlier
        # list (``url``) is the EU's and the fallback.
        self.v2_url = (
            (CLAIM_V2_URL if url == CLAIM_URL else None)
            if v2_url == _DEFAULT
            else v2_url
        )
        # P18.1: whether the record list answered in this session; until
        # then a fallback to the earlier list lasts an hour (``_v2_retry_at``).
        self.v2_confirmed = False
        self._v2_retry_at: float | None = None
        # When the confirmed record list first answered that it is not
        # offered or answered unreadably, without a valid answer since.
        self._v2_failing_since: float | None = None
        # The earlier list named a selected device the record list lacked:
        # it gives the list for the rest of the session.
        self._v1_preferred = False
        # The earlier list answered the check; until then, after a check
        # without an answer, the next one comes an hour later at the earliest.
        self._v1_checked = False
        self._v1_check_after: float | None = None
        self.region = DEFAULT_REGION
        # Which list gave the last device list: "v2" or "v1_fallback".
        self.device_list_source: str | None = None
        self.retry_at = 0.0
        self.subject: str | None = None
        self._guard = request_guard
        self.backoff = backoff
        self._semaphore = request_semaphore or asyncio.Semaphore(1)
        self.expected_account = expected_account

    def check_request(self) -> None:
        self._guard()
        if self.backoff is not None:
            try:
                self.backoff.raise_if_active()
            except RateLimited as err:
                # C49: a local block is no new server signal. Its own category
                # keeps it from extending the shared pause.
                raise BaconError("paused", err.retry_after or 60) from err

    async def access_token(self, *, rejected: str | None = None) -> str:
        """Share the existing serialized refresh and classify errors locally."""
        self.check_request()
        try:
            token = await self.tokens.get_access_token(
                force_refresh=rejected is not None, rejected_token=rejected
            )
        except AuthenticationError as err:
            raise BaconError("authentication") from err
        except RateLimited as err:
            delay = min(MAX_CLOUD_PAUSE_SECONDS, max(60, err.retry_after or 60))
            self.retry_at = self.clock() + delay
            if isinstance(err, SignInRateLimited):
                # P03-F2: the sign-in service's own pause holds the token
                # back. No limit of this cloud: its pause neither starts
                # nor grows, the requests wait for the token.
                raise BaconError("paused", delay) from err
            raise BaconError("rate_limited", delay) from err
        except PointTError as err:
            raise BaconError("connection") from err
        self._guard()
        subject = token_subject(token)
        if (
            self.expected_account is not None
            and account_key(subject) != self.expected_account
        ):
            raise BaconError("account_changed")
        if self.subject is not None and self.subject != subject:
            raise BaconError("account_changed")
        self.subject = subject
        return token

    @property
    def broker(self) -> str:
        """The MQTT broker of the account's region."""
        return broker_host(self.region)

    @property
    def history_url(self) -> str:
        """The history service next to a list of another address (tests), else
        the one of the account's region."""
        if self.url != CLAIM_URL and self.url.endswith("/devices"):
            return self.url.removesuffix("devices") + "graphql"
        return history_url(self.region)

    @property
    def v2_unsupported(self) -> bool:
        """Whether the earlier list stands in for the record list now."""
        return self._v1_preferred or (
            self._v2_retry_at is not None and self.clock() < self._v2_retry_at
        )

    async def get_devices(self, selected: Collection[str] = ()) -> tuple[str, ...]:
        """The account's devices; ``selected`` are the devices in use."""
        self.check_request()
        try:
            result = await self._get_devices(frozenset(selected))
        except Exception:
            self._guard()
            raise
        self._guard()
        return result

    async def _get_devices(self, selected: frozenset[str]) -> tuple[str, ...]:
        if self.clock() < self.retry_at:
            raise BaconError("paused", self.retry_at - self.clock())
        token = await self.access_token()
        if self.v2_url is not None and not self.v2_unsupported:
            try:
                token, (serials, region) = await self._list(
                    token, self.v2_url, selected
                )
            except BaconError as err:
                # Only a list that is not offered or not understood falls back;
                # a pause, a server error or a rejected sign-in is the answer
                # of the service itself. After a valid answer in this session
                # a single failed one keeps the region and the last list.
                if err.category not in _LIST_FALLBACK:
                    raise
                if self._holds_confirmed_list():
                    raise BaconError("service_unavailable") from err
                self._v2_retry_at = self.clock() + V2_RETRY_SECONDS
            else:
                self.v2_confirmed = True
                self._v2_failing_since = None
                if (
                    earlier := await self._check_earlier(token, serials, selected)
                ) is not None:
                    return earlier
                self.region, self.device_list_source = region, "v2"
                return serials
        _token, (serials, _region) = await self._list(token, self.url)
        self.region, self.device_list_source = DEFAULT_REGION, "v1_fallback"
        return serials

    def _holds_confirmed_list(self) -> bool:
        """Whether a failed answer of the record list keeps its region.

        After a valid answer in this session, such an answer is a failed
        request for an hour from the first of them; still so after that hour,
        the record list counts as no longer offered.
        """
        if not self.v2_confirmed:
            return False
        now = self.clock()
        if self._v2_failing_since is None:
            self._v2_failing_since = now
        if now - self._v2_failing_since < V2_RETRY_SECONDS:
            return True
        self.v2_confirmed = False
        return False

    async def _check_earlier(
        self, token: str, serials: tuple[str, ...], selected: frozenset[str]
    ) -> tuple[str, ...] | None:
        """The earlier list, when the record list lacks every selected device
        and the earlier one names one of them; asked until it answers once
        per session.

        Such an account keeps the earlier list (and the EU) for the session.
        A failed check leaves the record list's answer; one without an
        answer of the earlier list is made again an hour later.
        """
        if not selected or selected.intersection(serials) or self._v1_checked:
            return None
        now = self.clock()
        if self._v1_check_after is not None and now < self._v1_check_after:
            return None
        # Set before the request: a listing at the same time asks no second
        # time.
        self._v1_check_after = now + V2_RETRY_SECONDS
        try:
            _token, (earlier, _region) = await self._list(token, self.url)
        except BaconError as err:
            if err.category in _CHECK_FATAL:
                raise
            self._v1_checked = err.category in _CHECK_ANSWERED
            return None
        self._v1_checked = True
        if not selected.intersection(earlier):
            return None
        self._v1_preferred = True
        self.region, self.device_list_source = DEFAULT_REGION, "v1_fallback"
        return earlier

    async def _list(
        self, token: str, url: str, selected: Collection[str] = ()
    ) -> tuple[str, tuple[tuple[str, ...], str]]:
        """One list with at most one token refresh; the token it ended with.

        X97: the region is the one of the ``selected`` devices (see
        ``claim_records``)."""
        for attempt in range(2):
            async with self._semaphore:
                self.check_request()
                if self.clock() < self.retry_at:
                    raise BaconError("paused", self.retry_at - self.clock())
                result = await self._request_devices(
                    token, retry=attempt == 0, url=url, selected=selected
                )
            if result is not None:
                return token, result
            # Release the response and resource slot before serialized OAuth.
            token = await self.access_token(rejected=token)
        raise BaconError("authentication")

    async def _request_devices(
        self, token: str, *, retry: bool, url: str, selected: Collection[str] = ()
    ) -> tuple[tuple[str, ...], str] | None:
        """Perform one bounded HTTP attempt; None requests one token refresh."""
        records = url == self.v2_url
        try:
            async with self.session.get(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "User-Agent": USER_AGENT,
                },
                timeout=aiohttp.ClientTimeout(total=20),
                allow_redirects=False,
            ) as response:
                self._guard()
                if response.status == 401 and retry:
                    return None
                if response.status in (401, 403):
                    raise BaconError("authentication")
                if response.status == 429:
                    raise self._rate_limited(response)
                if records and response.status in _LIST_UNSUPPORTED:
                    raise BaconError("list_unsupported")
                if response.status != 200:
                    raise BaconError("service_unavailable")
                body = bytearray()
                async for chunk in response.content.iter_chunked(16384):
                    body.extend(chunk)
                    if len(body) > MAX_BYTES:
                        raise BaconError("invalid_device_list")
                if records:
                    return claim_records(load_answer(bytes(body)), selected)
                return device_list(load_answer(bytes(body))), DEFAULT_REGION
        except (TimeoutError, aiohttp.ClientError) as err:
            raise BaconError("connection") from err
        except (ValueError, UnicodeError) as err:
            raise BaconError("invalid_device_list") from err

    def _rate_limited(self, response: aiohttp.ClientResponse) -> BaconError:
        """Start the shared pause for a 429 answer and return its error."""
        requested = parse_retry_after(response.headers.get("Retry-After"), now=time())
        delay = min(
            MAX_CLOUD_PAUSE_SECONDS,
            max(MIN_CLOUD_PAUSE_SECONDS, 60 if requested is None else requested),
        )
        self.retry_at = self.clock() + delay
        if self.backoff is not None:
            self.backoff.activate(delay)
        return BaconError("rate_limited", delay)

    async def report_live(self) -> None:
        """Report this account as an active client (empty POST, no body kept).

        Only the status code is used. X80: a 401 renews the token once, as for
        every other request of this cloud; a second 401 or a 403 is a rejected
        report (never a failed sign-in of the integration by itself); 404 and
        405 mean the service does not offer the report.
        """
        self.check_request()
        try:
            await self._report_live()
        except Exception:
            self._guard()
            raise
        self._guard()

    async def _report_live(self) -> None:
        if self.clock() < self.retry_at:
            raise BaconError("paused", self.retry_at - self.clock())
        token = await self.access_token()
        for attempt in range(2):
            async with self._semaphore:
                self.check_request()
                if self.clock() < self.retry_at:
                    raise BaconError("paused", self.retry_at - self.clock())
                if await self._send_live(token, retry=attempt == 0):
                    return
            # Release the request slot before the serialized token renewal.
            token = await self.access_token(rejected=token)
        raise BaconError("live_rejected")

    async def _send_live(self, token: str, *, retry: bool) -> bool:
        """The report, once more to the region's address when the address
        without a region does not offer it; False asks for a renewed token."""
        try:
            return await self._request_live(token, self.live_url, retry=retry)
        except BaconError as err:
            regional = self._regional_url()
            if err.category != "live_unsupported" or regional is None:
                raise
            self.check_request()
            if not await self._request_live(token, regional, retry=retry):
                return False
            self.live_url, self.live_host = regional, "regional"
            return True

    def _regional_url(self) -> str | None:
        """The report address of the account's region, while not in use yet."""
        if self._regional_live is None or self.live_host == "regional":
            return None
        return self._regional_live(self.region)

    async def _request_live(self, token: str, url: str, *, retry: bool) -> bool:
        """Perform one bounded POST; False asks for one token renewal."""
        try:
            async with self.session.post(
                url,
                headers={
                    "Authorization": f"Bearer {token}",
                    "User-Agent": USER_AGENT,
                    # Without a JSON body and content type the service answers
                    # 415 and the device sends no measurements.
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                },
                data=b"{}",
                timeout=aiohttp.ClientTimeout(total=20),
                allow_redirects=False,
            ) as response:
                self._guard()
                status = response.status
                if status == 401 and retry:
                    return False
                if status in (401, 403):
                    raise BaconError("live_rejected")
                if status == 429:
                    raise self._rate_limited(response)
                if status in (404, 405):
                    raise BaconError("live_unsupported")
                if status == 415:
                    raise BaconError("live_media_type")
                if not 200 <= status < 300:
                    raise BaconError("service_unavailable")
                return True
        except (TimeoutError, aiohttp.ClientError) as err:
            raise BaconError("connection") from err
