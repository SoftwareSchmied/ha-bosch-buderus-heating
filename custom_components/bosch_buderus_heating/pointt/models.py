"""Immutable public models used by the PointT client."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from enum import StrEnum
from time import time

from .exceptions import PointTError, ProtocolError

type JsonScalar = str | int | float | bool | None
# P03.2: item statuses of a cloud that got no answer in time from the gateway.
NO_ANSWER_IN_TIME_STATUSES = frozenset({408, 499})
type JsonValue = JsonScalar | list[JsonValue] | dict[str, JsonValue]


def no_answer_in_time(status: int | None) -> bool:
    """No answer of the gateway in time: a gateway timeout (504), or the cloud
    got no answer in time itself (408, 499), which counts the same."""
    return status == 504 or status in NO_ANSWER_IN_TIME_STATUSES


class Brand(StrEnum):
    """Supported PointT application brands."""

    BOSCH = "bosch"
    BUDERUS = "buderus"

    @property
    def redirect_uri(self) -> str:
        """Return the observed application redirect URI."""
        if self is Brand.BOSCH:
            return "com.bosch.tt.dashtt.pointt://app/login"
        return "com.buderus.tt.dashtt://app/login"

    @property
    def style_id(self) -> str:
        """Return the observed SingleKey ID style identifier."""
        if self is Brand.BOSCH:
            return "tt_bsch"
        return "tt_bud"


@dataclass(frozen=True, slots=True)
class AuthTokens:
    """OAuth tokens with an absolute access-token expiry timestamp."""

    access_token: str = field(repr=False)
    refresh_token: str | None = field(default=None, repr=False)
    expires_at: float = 0.0
    token_type: str = "Bearer"
    scope: tuple[str, ...] = ()
    # Response metadata for diagnostics only. It is neither persisted nor part
    # of equality, so stored credentials compare exactly as before.
    issued_at: float | None = field(default=None, compare=False)
    refresh_expires_in: float | None = field(default=None, compare=False)
    refresh_token_returned: bool | None = field(default=None, compare=False)
    # S-48: where the expiry came from (expires_in, expires_at, access_token
    # or default); diagnostics only.
    expiry_source: str | None = field(default=None, compare=False)
    # L-49: the token address of the sign-in when it is not the fixed one;
    # stored with the tokens, never part of their equality.
    token_url: str | None = field(default=None, compare=False)

    def is_expired(self, *, now: float | None = None, margin: float = 60.0) -> bool:
        """Return whether the access token is expired or near expiry."""
        current = time() if now is None else now
        return self.expires_at <= current + margin


@dataclass(frozen=True, slots=True)
class Gateway:
    """Normalized PointT gateway metadata."""

    gateway_id: str
    device_type: str | None = None
    model: str | None = None
    firmware_version: str | None = None
    # Only whether the gateway list reports these fields as set (None: not
    # reported). Never their values; not part of the identity of a gateway.
    user_password_set: bool | None = field(default=None, compare=False)
    gateway_password_set: bool | None = field(default=None, compare=False)


@dataclass(frozen=True, slots=True)
class ResourceReference:
    """A reference from one resource node to another."""

    path: str
    name: str | None = None
    # #187: the complete resource (value and metadata) a function list of an
    # air conditioner carries in its reference, as the apps read it
    # (``parsers.EMBEDDED_REFERENCE_CONTAINERS``); None for a reference that
    # names only a path. Never part of the hash (a resource has none).
    resource: Resource | None = field(default=None, hash=False)


@dataclass(frozen=True, slots=True)
class ResourceMetadata:
    """PointT metadata associated with one resource."""

    resource_type: str | None = None
    unit: str | None = None
    allowed_values: tuple[JsonScalar, ...] = ()
    # #113: the answer had no "allowedValues" key at all; an empty list or
    # null is advertised and stays empty.
    allowed_values_missing: bool = False
    minimum: float | None = None
    maximum: float | None = None
    writable: bool = False
    numeric_error_values: tuple[int | float, ...] = ()
    numeric_error_states_valid: bool = True
    # A4/#73: values a flow reports below its sensor's measuring range
    # ("lowflow"); they are in ``numeric_error_values`` as well.
    below_range_values: tuple[int | float, ...] = ()
    # P94: the name of the entry of each error marker (``open``, ``short``,
    # ``low_flow`` ...; ``parsers.ERROR_STATE_NAMES``), for the diagnostics.
    error_state_names: tuple[tuple[int | float, str], ...] = ()
    # P10.2: values the state list declares as "off" (a switched-off
    # setpoint); they are not in ``numeric_error_values``.
    off_values: tuple[int | float, ...] = ()
    step_size: float | None = None
    step_size_valid: bool = True
    used: bool | None = None
    available: bool | None = None
    availability_flags_valid: bool = True
    # Metadata fields of the wrong type, treated as not reported (for
    # example "minValue" as text, "writeable" as "true").
    metadata_issues: tuple[str, ...] = ()


# O25: equal metadata objects are shared between resources and polls; the
# table is bounded, a new metadata beyond it simply stays unshared.
MAX_SHARED_METADATA = 2048
_SHARED_METADATA: dict[object, ResourceMetadata] = {}
_METADATA_FIELDS = tuple(item.name for item in fields(ResourceMetadata))


def _typed(value: object) -> object:
    """A key that also tells 0, 0.0 and False apart, also inside tuples."""
    if isinstance(value, tuple):
        return tuple(_typed(item) for item in value)
    return type(value), value


def shared_metadata(metadata: ResourceMetadata) -> ResourceMetadata:
    """The one stored object equal to ``metadata`` with the same types."""
    key = tuple(_typed(getattr(metadata, name)) for name in _METADATA_FIELDS)
    try:
        shared = _SHARED_METADATA.get(key)
    except TypeError:  # an unhashable value: kept as it is
        return metadata
    if shared is not None:
        return shared
    if len(_SHARED_METADATA) < MAX_SHARED_METADATA:
        _SHARED_METADATA[key] = metadata
    return metadata


@dataclass(frozen=True, slots=True)
class Resource:
    """A parsed PointT resource without unknown vendor fields."""

    path: str
    value: JsonValue = None
    has_value: bool = False
    values: tuple[JsonValue, ...] = ()
    metadata: ResourceMetadata = field(default_factory=ResourceMetadata)
    references: tuple[ResourceReference, ...] = ()
    has_values: bool = False
    unknown_fields: frozenset[str] = frozenset()
    program_fields: dict[str, JsonValue] = field(default_factory=dict)
    # L-50: the short state text an operation mode carries (``infoText``,
    # for example "off" when hot water is switched off at the appliance).
    info_text: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "metadata", shared_metadata(self.metadata))


@dataclass(frozen=True, slots=True)
class BatchItemResult:
    """Result of one path inside a bulk response."""

    gateway_id: str
    path: str
    status: int | None
    resource: Resource | None = None
    error: PointTError | None = field(default=None, compare=False)
    server_status: int | None = None
    gateway_status: int | None = None
    # Redacted error fields of a failed item (see redaction.safe_error_details).
    error_details: Mapping[str, object] | None = field(default=None, compare=False)

    @property
    def ok(self) -> bool:
        """Return whether this item contains a successful resource."""
        return self.resource is not None and self.error is None

    @property
    def fallback_reason(self) -> str | None:
        """Return a privacy-safe reason when an individual GET may recover it."""
        if self.resource is not None:
            return None
        if isinstance(self.error, ProtocolError):
            return "malformed"
        if self.status in NO_ANSWER_IN_TIME_STATUSES:
            # P03.2: the cloud got no answer in time for this item.
            return f"item_{self.status}"
        if self.status is None or not 500 <= self.status <= 599:
            return None
        if self.server_status is not None and 500 <= self.server_status <= 599:
            return "server_5xx"
        if self.gateway_status is not None and 500 <= self.gateway_status <= 599:
            return "gateway_5xx"
        return "item_5xx"


@dataclass(frozen=True, slots=True)
class WriteRequest:
    """A validated scalar write against one discovered resource."""

    gateway_id: str
    path: str
    value: JsonScalar


@dataclass(frozen=True, slots=True)
class WriteResult:
    """A write confirmed by a subsequent resource read."""

    request: WriteRequest
    resource: Resource
    put_timed_out: bool = False
