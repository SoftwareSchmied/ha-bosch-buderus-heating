"""X51: what the answers of a cloud request say about each reading.

The failure categories of a reading and of a cycle, and whether a failed
result is an answer for the reading at all. Pure logic: no Home Assistant
import.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable

from .access_precondition import PASSWORD_CHANGED_STATUS, refusal_status
from .pointt import AuthenticationError, PointTError, ResourceOmitted, SignInUnavailable
from .pointt.exceptions import (
    NotFoundWave,
    ProtocolError,
    RefusalWave,
    RequestDeferred,
    RequestTimeout,
    ServiceUnavailable,
    TransportError,
    UnexpectedHttpStatus,
)
from .pointt.models import BatchItemResult, no_answer_in_time
from .refusal_wave import is_wave_item

# NX-04: the sign-in service did not answer; neither a gateway nor a PointT fault.
SIGN_IN_UNAVAILABLE = "sign_in_unavailable"


NO_ANSWER_PREFIX = "no_answer_"


# Categories of failures that are no answer for the reading itself: the last
# good value stays displayed within its validity limit. Explicit answers for
# the reading (403/404/406 and other client errors, invalid data, unconfirmed
# writes, a stopped source) end it until the next successful read.
_TRANSIENT_FAILURES = frozenset(
    {"poll_deferred", "http_401", "http_408", "http_429", "http_499"}
)


# P03.2: client errors that are no answer for the reading: authorization, a
# rate limit and no answer in time on the cloud side (408, 499).
_NO_ANSWER_STATUSES = frozenset({401, 408, 429, 499})


# P03.2 (S-12): a 409 answer for a value of the variable tariff keeps its last
# value, as a missing answer does; elsewhere 409 stays an explicit answer.
# P11.4: the same for the variable tariff of an iCom gateway, read hourly.
_HELD_CONFLICT_PATH = re.compile(r"^/(?:system/variableTariff|application/tbso)/")


def _explicit_client_error(status: int | None, path: str | None = None) -> bool:
    """A client error for the reading, except authorization, rate limits, no
    answer in time and a conflict of the variable tariff."""
    return (
        status is not None
        and 400 <= status < 500
        and status not in _NO_ANSWER_STATUSES
        and not (
            status == 409
            and path is not None
            and _HELD_CONFLICT_PATH.match(path) is not None
        )
    )


def _no_answer(result: BatchItemResult, *, whole_request: bool) -> bool:
    """Return whether a failed result says nothing about the reading itself."""
    error = result.error
    status = result.status
    if _explicit_client_error(status, result.path):
        return False
    if whole_request or isinstance(
        error, (ResourceOmitted, TransportError, AuthenticationError)
    ):
        return True
    return status is not None and (
        400 <= status < 500  # no explicit refusal (see above)
        or 500 <= status <= 599
    )


def _transient_failure(category: str | None) -> bool:
    return category is not None and (
        category in _TRANSIENT_FAILURES
        or category.startswith(("http_5", NO_ANSWER_PREFIX))
    )


def _server_error_item(result: BatchItemResult) -> bool:
    """A reading of an answered batch request that came back with a 5xx."""
    return (
        result.resource is None
        and result.status is not None
        and 500 <= result.status <= 599
    )


def _slow_item(result: BatchItemResult) -> bool:
    """A reading of an answered batch request the gateway did not answer: a
    server error, or no answer in time (408, 499) like a gateway timeout."""
    return _server_error_item(result) or (
        result.resource is None and no_answer_in_time(result.status)
    )


def _precondition_refused(results: Iterable[BatchItemResult]) -> int | None:
    """#146, P01.8: the refusal of the cloud data the answers of a cycle show.

    428 (precondition required) or 423 (device password changed): such
    items are more than the other failures that are no routine refusal (403,
    404, 406), and no item has data. None otherwise.
    """
    results = tuple(results)
    if any(result.resource is not None for result in results):
        return None
    return refusal_status(result.status for result in results)


def _no_usable_item(results: tuple[BatchItemResult, ...]) -> bool:
    """Every item of an answered request failed with a server error.

    P21.9: the readings of a refusal wave (406 for all of them) count as such.
    P03.2: so do items the cloud got no answer for in time (408, 499): like a
    gateway timeout (504), they say the gateway did not answer.
    """
    return bool(results) and all(
        is_wave_item(result)
        or (
            result.resource is None
            and result.status is not None
            and (result.status >= 500 or no_answer_in_time(result.status))
        )
        for result in results
    )


def _answered(result: BatchItemResult) -> bool:
    """The gateway answered for this reading: data or an explicit refusal."""
    return result.resource is not None or _explicit_client_error(
        result.status, result.path
    )


def _gateway_unanswered(results: tuple[BatchItemResult, ...]) -> bool:
    """B02: the gateway itself did not answer, not one slow reading.

    Several items of one request, each with a server error: this says nothing
    about a single reading, so no reading is paused for it; the circuit
    breaker handles the outage. A request with a single item cannot tell the
    two apart and keeps the pause of that reading.
    """
    return len(results) > 1 and _no_usable_item(results)


def _connection_problem(error: Exception) -> bool:
    """No answer at all: a timeout or a network failure without HTTP status."""
    return (
        isinstance(error, RequestTimeout)
        or type(error) is TransportError
        or (isinstance(error, ServiceUnavailable) and error.status is None)
    )


def _error_category(error: PointTError | None, status: int | None) -> str:
    if _failed_success(error, status) or (
        isinstance(error, ProtocolError) and not isinstance(error, ResourceOmitted)
    ):
        # X92: data that could not be read, also with a successful status,
        # is "malformed" (no "http_200"); such a reading still ends at once.
        return "malformed"
    if status is not None:
        return f"http_{status}"
    if error is not None:
        return error.__class__.__name__.lower()
    return "unknown"


def _refusal_category(status: int) -> str:
    """The failure category of a refused cycle (#146, P01.8)."""
    return (
        "password_changed"
        if status == PASSWORD_CHANGED_STATUS
        else ("precondition_required")
    )


def _failed_success(error: PointTError | None, status: int | None) -> bool:
    """X92: a successful status that came with an error, so without a value."""
    return error is not None and status is not None and 200 <= status < 300


def _result_category(error: PointTError | None, status: int | None) -> str:
    """Reduce a resource result to a stable, understandable category.

    X92: data that could not be read (also a successful status without a
    usable value, or a reading the answer left out) is ``malformed``, as in
    the discovery, never ``success``.
    """
    if isinstance(error, ProtocolError) or _failed_success(error, status):
        return "malformed"
    if status is not None and 200 <= status < 300:
        return "success"
    if status is None:
        return _pointt_result(error)
    return {
        403: "forbidden",
        404: "not_found",
        428: "precondition_required",
        429: "rate_limited",
        423: "password_changed",
        502: "service_unavailable",
        503: "service_unavailable",
        504: "service_unavailable",
    }.get(status, _pointt_result(error))


def _rate_limited_paths(
    paths: tuple[str, ...], results: tuple[BatchItemResult, ...]
) -> tuple[str, ...]:
    """The paths of a bulk read a rate limit left unanswered: answered 429,
    or not answered at all because the read stopped at a 429."""
    answered = {result.path for result in results if result.status != 429}
    return tuple(path for path in paths if path not in answered)


def _unanswered_request(error: PointTError) -> bool:
    """X55: a request that got no answer for its readings: a timeout, no
    connection, a server error, a rate limit or an answer that could not be
    read; also one the request gate held back, never sent (INV-36). An
    explicit client error is an answer."""
    if isinstance(error, RequestDeferred):
        return True
    status = error.status if isinstance(error, UnexpectedHttpStatus) else None
    return isinstance(error, TransportError | ProtocolError) and not (
        _explicit_client_error(status)
    )


def _unanswered_candidates(
    paths: tuple[str, ...], results: tuple[BatchItemResult, ...]
) -> tuple[str, ...]:
    """X55: the paths of a fault source read that got no answer for the
    reading (a rate limit, a server error, no answer in time, left out of
    the answer); they are read again later."""
    found = {result.path: result for result in results}
    return tuple(
        path
        for path in paths
        if (result := found.get(path)) is None
        or (result.resource is None and _no_answer(result, whole_request=False))
    )


def _cycle_failure_category(results: list[BatchItemResult]) -> str:
    """The most frequent error category of a cycle without usable readings."""
    categories = Counter(
        _result_category(result.error, result.status)
        for result in results
        if result.resource is None
    )
    categories.pop("success", None)
    # X92: the gateway status shows answers it could not read as a failed
    # request, as before; only the diagnostics name them "malformed".
    if malformed := categories.pop("malformed", 0):
        categories["request_failed"] += malformed
    if not categories:
        return "unknown"
    return max(sorted(categories), key=categories.__getitem__)


def _pointt_result(error: PointTError | None) -> str:
    if error is None:
        return "unknown"
    name = error.__class__.__name__.lower()
    if isinstance(error, SignInUnavailable):
        return SIGN_IN_UNAVAILABLE
    if isinstance(error, NotFoundWave):
        # X150: 404 for readings with a good value in a request without data.
        return "not_found_wave"
    if isinstance(error, RefusalWave):
        return "refusal_wave"
    if "timeout" in name:
        return "timeout"
    if "authentication" in name or "token" in name:
        return "authentication_error"
    if "ratelimit" in name:
        return "rate_limited"
    if "unavailable" in name:
        return "service_unavailable"
    return "request_failed"
