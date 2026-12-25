"""Every answer of the Open Web API classified once (Plan 3.12).

The class of an error comes from the method, the status and the headers,
never from a text of the server: of a problem+json body only a fixed
category is kept (``problem_category``); ``detail`` and ``title`` never reach an
error, a log line or a diagnosis. New cases are subclasses that the existing
catchers already handle right (pointt/exceptions.py). The transport of the
Open Web API has no brake: every pause belongs to the request gate (INV-33).

Order of a 429 (the ``RateLimit`` header of the answer decides the range, rules
with ``a=0`` are broken; ``Retry-After`` only gives the length, with several
broken rules the longest wait):

- a PUT that broke its ``write`` rule: ``WriteLimited`` (this path only);
- ``default`` broken, or a rate limit header without a recognisable broken
  rule: ``GatewayRateLimited`` (this gateway; a PUT is never repeated);
- only ``burst`` broken: ``BurstLimited``, which never leaves the client (one
  more attempt after the wait); a wait above ``MAX_BURST_WAIT`` (from
  ``Retry-After`` or ``w``) is no burst: ``GatewayRateLimited``, nothing is
  repeated, so a call never sleeps long inside the client;
- no rate limit header at all: ``RateLimited`` (every Open Web API access).

Imports neither Home Assistant nor aiohttp itself.
"""

from __future__ import annotations

from typing import Final

from ..cloud_http import ErrorAnswer
from ..pointt.exceptions import (
    ApiKeyRejected,
    GatewayRateLimited,
    GatewayUnsupported,
    PathNotOffered,
    PointTError,
    ProtocolError,
    RateLimited,
    ResourceError,
    ResourceForbidden,
    ServiceUnavailable,
    UnexpectedHttpStatus,
    WriteLimited,
    WriteRefused,
)
from .headers import (
    BURST_RULE,
    DEFAULT_RULE,
    WRITE_RULE,
    bounded_pause,
    has_rate_headers,
    parse_rate_limits,
    retry_after,
)

# The fixed category of each status (the only trace of a problem body).
_CATEGORIES: Final = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "unprocessable",
    429: "rate_limited",
    500: "server_error",
    502: "bad_gateway",
    503: "unavailable",
    504: "gateway_timeout",
}
CATEGORIES: Final = frozenset(
    {*_CATEGORIES.values(), "client_error", "server_error", "unexpected"}
)
# Programming errors: never repeated, counted (Plan 3.12).
_REQUEST_REJECTED: Final = frozenset({400, 405, 413, 415})
# The shortest wait before the one more attempt after a burst 429.
BURST_DEFAULT_WAIT: Final = 1.0
# The longest wait the client sleeps for a burst 429 (the rule per second
# measured with w = 1 s); a longer wait pauses the gateway instead.
MAX_BURST_WAIT: Final = 10.0


def problem_category(status: int) -> str:
    """The fixed category of an error status for counters and diagnostics."""
    category = _CATEGORIES.get(status)
    if category is not None:
        return category
    if 400 <= status < 500:
        return "client_error"
    if 500 <= status < 600:
        return "server_error"
    return "unexpected"


class RequestRejected(ProtocolError):
    """The Open Web API refused the form of a request (400, 405, 413, 415):
    a programming error, never repeated."""

    def __init__(self, status: int) -> None:
        self.status = status
        self.category = problem_category(status)
        super().__init__(f"Open Web API refused the request ({self.category})")


class BurstLimited(RateLimited):
    """Only the rule per second was broken (a burst 429): the client waits
    ``retry_after`` seconds and sends once more; it never leaves the client."""


def entry_error(path: str, status: int) -> ResourceError:
    """The error of one entry of a bulk query that came as ``statusCode``:
    never a reading."""
    if status == 404:
        return PathNotOffered(path, status)
    if status == 403:
        return ResourceForbidden(path, status)
    return ResourceError(path, status)


def classify(
    answer: ErrorAnswer, *, now: float, key_expired: bool = False
) -> PointTError:
    """The error of an Open Web API answer that is no success.

    ``now`` is the wall clock (for a ``Retry-After`` date and the end of a
    write cooldown); ``key_expired`` says whether the stored expiry date of
    the key has passed, the only source of the category "expired" (the 401
    answer has no text to go by).
    """
    status, method = answer.status, answer.method.upper()
    if status == 401:
        return ApiKeyRejected("expired" if key_expired else "invalid")
    if status == 403:
        if method == "PUT":
            return WriteRefused(403)
        return ResourceForbidden(answer.path, 403)
    if status == 404:
        return PathNotOffered(answer.path, 404)
    if status == 422:
        if method == "PUT":
            return WriteRefused(422)
        return GatewayUnsupported("The Open Web API does not serve this gateway")
    if status == 429:
        return _rate_limited(answer, now=now)
    if status in _REQUEST_REJECTED:
        return RequestRejected(status)
    if status >= 500:
        return ServiceUnavailable(status)
    return UnexpectedHttpStatus(status)


def _rate_limited(answer: ErrorAnswer, *, now: float) -> PointTError:
    headers = answer.headers
    asked = retry_after(headers, now=now)
    limits = parse_rate_limits(headers)
    if limits is None:
        if has_rate_headers(headers):
            # A rate limit header without a rule that can be read: this
            # gateway pauses, nothing is repeated.
            return GatewayRateLimited(_bounded(asked))
        # The edge of the network without a header: every access pauses.
        return RateLimited(_bounded(asked))
    broken = limits.violated()
    wait = _longest(asked, limits.wait_of(broken))
    if answer.method.upper() == "PUT" and WRITE_RULE in broken:
        return WriteLimited(
            until=now + bounded_pause(wait, default=0.0) if wait is not None else None
        )
    if DEFAULT_RULE in broken or BURST_RULE not in broken or broken - {BURST_RULE}:
        return GatewayRateLimited(_bounded(wait))
    if wait is not None and wait > MAX_BURST_WAIT:
        return GatewayRateLimited(_bounded(wait))
    return BurstLimited(bounded_pause(wait, default=BURST_DEFAULT_WAIT))


def _longest(*waits: float | None) -> float | None:
    found = [wait for wait in waits if wait is not None]
    return max(found) if found else None


def _bounded(seconds: float | None) -> float | None:
    return None if seconds is None else bounded_pause(seconds, default=seconds)
