"""Stable exception hierarchy for the PointT client."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class TokenEndpointRejection:
    """Sanitized reason returned by the OAuth token endpoint.

    The fields never contain tokens, codes or raw response bodies. The OAuth
    error code and its description are reduced to a short, allowlisted form.
    """

    http_status: int
    oauth_error: str | None = None
    oauth_error_description: str | None = None
    body_format: str = "empty"
    content_type: str | None = None

    def summary(self) -> str:
        """Return a compact, log-safe description."""
        parts = [f"HTTP {self.http_status}"]
        if self.oauth_error is not None:
            detail = self.oauth_error
            if self.oauth_error_description:
                detail = f"{detail}: {self.oauth_error_description}"
            parts.append(detail)
        else:
            parts.append(f"no OAuth error code, {self.body_format} body")
        return ", ".join(parts)


class PointTError(Exception):
    """Base class for client errors."""


class SourceStopped(PointTError):
    """The request belongs to a source that no longer accepts work."""

    def __init__(self) -> None:
        super().__init__("PointT source is no longer active")


class RequestDeferred(PointTError):
    """A request gate held the request back: it was not sent (plan 3.12).

    Neither a ``TransportError`` nor a ``RateLimited``: a catcher of
    ``PointTError`` takes it as a failure (fail-safe), while the polling
    cycle and the recordings take it as "not sent" before that, so readings
    keep their values and no failure is counted.
    """


class AuthenticationError(PointTError):
    """Base class for authentication failures."""


class AccessTokenRejected(AuthenticationError):
    """The API rejected the current access token."""


class ApiKeyRejected(AuthenticationError):
    """Plan 3.12: the Open Web API answered 401 to the stored key.

    ``category`` comes from the stored expiry date, never from the answer:
    "expired" when that date has passed, else "invalid". Only a second 401
    of the current key epoch asks for a new key. The app cloud never raises
    it.
    """

    def __init__(self, category: str = "invalid", *, epoch: int | None = None) -> None:
        self.category = category
        # The key epoch the rejected request was sent with (Plan 3.12): a 401
        # of an older epoch does not count.
        self.epoch = epoch
        super().__init__(f"The key was rejected ({category})")


class RefreshTokenRejected(AuthenticationError):
    """The authorization server rejected the refresh token."""

    def __init__(
        self,
        message: str = "Refresh token was rejected",
        *,
        rejection: TokenEndpointRejection | None = None,
    ) -> None:
        self.rejection = rejection
        if rejection is not None:
            message = f"{message} ({rejection.summary()})"
        super().__init__(message)


class OAuthStateMismatch(AuthenticationError):
    """The OAuth redirect state did not match the current flow."""


class OAuthRedirectError(AuthenticationError):
    """The OAuth redirect was invalid or contained an authorization error."""


class OAuthCodeWithoutAddress(OAuthRedirectError):
    """Only the code was pasted, without the app address and its state."""


class OAuthFlowExpired(OAuthRedirectError):
    """The authorization attempt expired before its redirect was accepted."""


class AuthorizationCodeConsumed(AuthenticationError):
    """The authorization redirect was already consumed."""


class TransportError(PointTError):
    """Base class for HTTP and network failures.

    ``request_sent`` tells a failure without an answer apart (X39): False
    when the connection could not be established, so the request never left;
    True when it may have reached the service but no answer arrived; None when
    an answer came or this is not known.
    """

    request_sent: bool | None = None


class RequestTimeout(TransportError):
    """A request exceeded its configured timeout."""

    def __init__(self, *args: object, request_sent: bool | None = None) -> None:
        super().__init__(*args)
        self.request_sent = request_sent


class ServiceUnavailable(TransportError):
    """The PointT service returned a temporary failure."""

    def __init__(
        self, status: int | None = None, *, request_sent: bool | None = None
    ) -> None:
        self.status = status
        self.request_sent = request_sent
        message = "PointT service is unavailable"
        if status is not None:
            message = f"PointT service is unavailable (HTTP {status})"
        super().__init__(message)


class RefusalWave(ServiceUnavailable):
    """HTTP 406 for every reading of a request: the gateway refused for a moment.

    Seen right after a gateway timeout, for example of the firmware version,
    while the appliance works. It is no answer for a single reading (P21.9).
    """

    def __init__(self) -> None:
        super().__init__(406)


class NotFoundWave(RefusalWave):
    """X150: HTTP 404 for several readings that still show a good value, in a
    request without any data: the gateway had no data for a moment (seen
    after a power cut). No answer for a single reading, like ``RefusalWave``.
    """

    def __init__(self) -> None:
        ServiceUnavailable.__init__(self, 404)


class SignInUnavailable(ServiceUnavailable):
    """The sign-in service could not renew the access token for now.

    Raised for temporary token endpoint failures: no answer, a server error,
    an unreadable answer or a refusal without a definite OAuth error. It is
    no answer of the PointT service itself and carries no HTTP status, so
    callers treat it like a missing connection. Until ``retry_after`` seconds
    have passed, the token manager repeats it without contacting the service.
    """

    def __init__(
        self,
        reason: str = "unavailable",
        *,
        retry_after: float | None = None,
        rejection: TokenEndpointRejection | None = None,
    ) -> None:
        super().__init__()
        self.reason = reason
        self.retry_after = retry_after
        self.rejection = rejection
        self.args = (f"Sign-in service is temporarily unavailable ({reason})",)


class RateLimited(TransportError):
    """The cloud rejected requests due to rate limiting."""

    def __init__(self, retry_after: float | None) -> None:
        self.retry_after = retry_after
        super().__init__("PointT request rate limited")


class UnexpectedHttpStatus(TransportError):
    """An otherwise unmapped HTTP status was returned."""

    def __init__(self, status: int) -> None:
        self.status = status
        super().__init__(f"Unexpected PointT HTTP status {status}")


class RefreshRefused(UnexpectedHttpStatus):
    """The token endpoint refused a refresh without a definite OAuth error.

    An HTML page of a firewall, an empty body or an unrelated error code is
    no reliable sign of an invalid sign-in. The refresh is retried later.
    """

    def __init__(self, status: int, *, rejection: TokenEndpointRejection) -> None:
        super().__init__(status)
        self.rejection = rejection
        self.args = (f"Token refresh was refused ({rejection.summary()})",)


class ResourceError(PointTError):
    """Base class for failures scoped to one resource path."""

    def __init__(self, path: str, status: int) -> None:
        self.path = path
        self.status = status
        super().__init__(f"Resource request failed with HTTP {status}")


class ResourceForbidden(ResourceError):
    """The resource is not allowed for this installation."""


class ResourceNotFound(ResourceError):
    """The resource does not exist for this installation."""


class ResourceNotAcceptable(ResourceError):
    """The resource or request form was not accepted."""


class PathNotOffered(ResourceError):
    """Plan 3.12: a path the access does not offer.

    Refused before sending when the path is not on the allowed list, or a
    path of the specification answered 404. Discovery takes the path out of
    what the access offers. The app cloud never raises it.
    """


class GatewayUnsupported(PointTError):
    """Plan 3.12: the access cannot read this gateway (HTTP 422 on a read).

    Only the binding of this gateway changes its state; other gateways of the
    access go on. The app cloud never raises it.
    """


class ResourcePreconditionRequired(ResourceError):
    """The cloud refused the data of a path with HTTP 428 (precondition required).

    The cloud answers this way when a condition on the account or gateway side
    is not met, for example an incomplete cloud pairing. It is no property of
    one path: the same answer comes for every path that has content.
    """


class ProtocolError(PointTError):
    """Base class for malformed server responses."""


class InvalidPayload(ProtocolError):
    """A response body did not match its required envelope."""


class ResourceOmitted(InvalidPayload):
    """A bulk response did not contain a requested path: no answer for it."""


class InvalidBatchEnvelope(ProtocolError):
    """A bulk response did not contain a readable gateway envelope."""


class WriteError(PointTError):
    """Base class for safe write-transaction failures."""


class WriteValidationError(WriteError):
    """A requested write did not match the current capability metadata."""


class WriteRejected(WriteError):
    """The PointT service rejected or returned an invalid write response."""


class WriteNotConfirmed(WriteError):
    """The requested value could not be confirmed by a read-back."""


class ServerTimeout(RequestTimeout):
    """The cloud answered HTTP 408 or 499: it got no answer in time itself.

    No answer for the request: a read is repeated once like any timeout and
    the last value stays shown within its validity limit; a write is never
    sent again, its read-back decides.
    """

    def __init__(self, status: int) -> None:
        super().__init__(f"PointT request timed out (HTTP {status})")
        self.status = status


class WriteRefused(WriteRejected):
    """P03.3: the cloud refused a write with a client error (HTTP 4xx).

    Nothing was applied: the request is not read back and never sent again,
    and the current reading stays valid. HTTP 412 means that a precondition
    is missing (``precondition``).
    """

    def __init__(self, status: int) -> None:
        super().__init__(f"PointT refused the write with HTTP {status}")
        self.status = status

    @property
    def precondition(self) -> bool:
        return self.status == 412


class WriteLimited(WriteRefused):
    """Plan 3.12: the write rule of a path is used up (HTTP 429 on a write).

    Only this path cools down, until the time the server named; nothing is
    sent again. The app cloud never raises it.
    """

    def __init__(self, status: int = 429, *, until: float | None = None) -> None:
        super().__init__(status)
        self.until = until


# A 4xx answer that is no refusal of a write: a sign-in to renew (401), a rate
# limit (429) and no answer in time on the cloud side (408, 499), whose
# outcome only a read-back tells.
_NOT_A_REFUSAL = frozenset({401, 408, 429, 499})


def refusal_from(error: BaseException) -> WriteRefused | None:
    """P03.3: the refusal a failed write request carries, else None.

    For every write path: a request answered with HTTP 400 to 499, except
    401, 408, 429 and 499, was refused and changed nothing; read nothing
    back and send nothing again, raise the result (``raise refused from
    error``). None: decide as before (a timeout or a server error is read
    back, a rate limit or a sign-in is raised as it is).
    """
    if isinstance(error, WriteRefused):
        return error
    if isinstance(error, RefreshRefused | AuthenticationError | RateLimited):
        # The sign-in or the account pause stopped it before it was sent.
        return None
    status = (
        error.status
        if isinstance(error, UnexpectedHttpStatus | ResourceError | ServerTimeout)
        else None
    )
    if status is None or not 400 <= status < 500 or status in _NOT_A_REFUSAL:
        return None
    return WriteRefused(status)


class ResourcePasswordChanged(ResourceError):
    """The cloud refused the data of a path with HTTP 423 (locked).

    The cloud answers this way when the password of the device was changed;
    the device has to be connected again in the app. Like 428 it is no
    property of one path.
    """


class SignInRateLimited(RateLimited):
    """P03-F2: the sign-in service asked for a pause, or its pause holds a
    token renewal back.

    The sign-in service has its own pause per saved access, apart from the
    heating cloud and the additional cloud. A request that meets it waits for
    a token; it is no rate limit of the service that asked for the token and
    never starts or extends that service's pause.
    """


class GatewayRateLimited(RateLimited):
    """Plan 3.12: the daily rule of one gateway is used up (HTTP 429 with a
    rate limit header that names it, or none it can be read from).

    The request gate pauses this gateway until ``retry_after``; other gateways
    of the access go on. The existing catchers of ``RateLimited`` take it as
    before. The app cloud never raises it.
    """
