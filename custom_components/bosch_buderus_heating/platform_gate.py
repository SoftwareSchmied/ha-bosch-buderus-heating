"""The platform gate of one access (Plan 3.7; package OA-2b).

The endpoints of the platform (``GET /gateways`` for the set-up, the
connection test, the key check, the gateway list and F-05) have no quota:
their requests are never booked for a gateway and carry no rate limit header
(phase 0). Around the request gate (scope: the access) this gate gives per
access:

* single flight: callers at the same time share one request;
* the list for one hour; a dialog asks for a fresh one, but at most one
  request per 10 s (within them it gets the list just fetched);
* after a 429 without a header the request gate pauses the access (and every
  other access of the gate); while it lasts nothing is sent: the list kept
  if it is still valid, else ``HeldBack`` with the end of the pause, for
  "paused until HH:MM";
* a flight nobody waits for any more (its last waiter was cancelled: the
  sources stopped, the entry unloaded) is cancelled with it; it sends
  nothing more and its ticket ends like that of any cancelled request.

A new key (checked before it is saved) uses a gate of its own without a
store. Imports nothing from Home Assistant.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Final

from .request_gate import GateClock, Purpose, RequestGate, SystemClock

GATEWAYS_PATH: Final = "/gateways"
# How long the list of an access is used without asking again.
CACHE_SECONDS: Final = 3600.0
# A dialog asks for a fresh list, at most once per this many seconds.
DIALOG_SECONDS: Final = 10.0

# The ticket of the request of one page of a list (page 0 first).
type PageTicket = Callable[[int], AbstractAsyncContextManager[object]]


class PlatformGate[T]:
    """The requests of one access to one endpoint of the platform."""

    def __init__(
        self,
        gate: RequestGate,
        scope: str,
        fetch: Callable[[], Awaitable[T]] | None = None,
        *,
        fetch_pages: Callable[[PageTicket], Awaitable[T]] | None = None,
        clock: GateClock | None = None,
        path: str = GATEWAYS_PATH,
    ) -> None:
        """Exactly one of ``fetch`` (one request under one ticket) and
        ``fetch_pages`` (reads the pages itself and takes the ticket of each
        page's request from ``ticket(page)``: one ticket, one request)."""
        if (fetch is None) == (fetch_pages is None):
            raise TypeError("A platform gate needs either fetch or fetch_pages")
        self._gate = gate
        self._scope = scope
        self._fetch = fetch
        self._fetch_pages = fetch_pages
        self._clock: GateClock = clock or SystemClock()
        self._path = path
        self._kept: tuple[T] | None = None
        self._fetched_at: float | None = None
        self._flight: _Flight[T] | None = None

    async def get(self, *, fresh: bool = False, purpose: Purpose | None = None) -> T:
        """The list: kept for an hour, for a dialog (``fresh``) at most 10 s
        old; ``HeldBack`` when the request gate lets no request through."""
        kept = self._kept
        if kept is not None and self._fetched_at is not None:
            age = self._clock.monotonic() - self._fetched_at
            if age < (DIALOG_SECONDS if fresh else CACHE_SECONDS):
                return kept[0]
        flight = self._flight
        if flight is None:
            if purpose is None:
                purpose = Purpose.PROBE_USER if fresh else Purpose.DISCOVERY
            flight = self._flight = _Flight(
                asyncio.ensure_future(self._request(purpose))
            )
            flight.future.add_done_callback(self._landed)
        flight.waiting += 1
        try:
            return await _wait_for(flight.future)
        finally:
            flight.waiting -= 1
            if flight.waiting == 0 and not flight.future.done():
                # The last waiter went (cancelled): nobody needs the answer.
                # While another one waits, the flight goes on (RV-OA-5a K2).
                if self._flight is flight:
                    self._flight = None
                flight.future.cancel()

    def forget(self) -> None:
        """Drop the kept list (a new key, a removed access)."""
        self._kept = None
        self._fetched_at = None

    async def _request(self, purpose: Purpose) -> T:
        if self._fetch_pages is not None:

            def ticket(page: int) -> AbstractAsyncContextManager[object]:
                return self._gate.admit(
                    self._scope, self._path, "GET", purpose, follow_up=page > 0
                )

            value = await self._fetch_pages(ticket)
        else:
            assert self._fetch is not None
            async with self._gate.admit(self._scope, self._path, "GET", purpose):
                value = await self._fetch()
        self._kept = (value,)
        self._fetched_at = self._clock.monotonic()
        return value

    def _landed(self, flight: asyncio.Future[T]) -> None:
        if self._flight is not None and self._flight.future is flight:
            self._flight = None
        if not flight.cancelled():
            flight.exception()  # every waiter may have gone: never unread


class _Flight[T]:
    """The single flight of a platform gate and how many wait for it."""

    __slots__ = ("future", "waiting")

    def __init__(self, future: asyncio.Future[T]) -> None:
        self.future = future
        self.waiting = 0


async def _wait_for[T](flight: asyncio.Future[T]) -> T:
    """Wait for the single flight; a waiter that is cancelled (its source
    stopped, RV-OA-5a K2) leaves the flight running for the others, as
    ``asyncio.shield`` would (``PlatformGate.get`` cancels it with the
    last one), and a flight that fails after every waiter has gone is no
    error of the loop (``_landed`` reads it)."""
    waiter: asyncio.Future[T] = asyncio.get_running_loop().create_future()

    def landed(done: asyncio.Future[T]) -> None:
        if waiter.done():
            return
        if done.cancelled():
            waiter.cancel()
        elif (error := done.exception()) is not None:
            waiter.set_exception(error)
        else:
            waiter.set_result(done.result())

    flight.add_done_callback(landed)
    try:
        return await waiter
    finally:
        flight.remove_done_callback(landed)
