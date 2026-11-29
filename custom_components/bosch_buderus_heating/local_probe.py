"""Pure K40/MX400 setup evidence; no discovery, requests or connection approval."""

from __future__ import annotations

import hmac
import ipaddress
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import ClassVar, Final

from .gateway_identity import (
    GatewayIdentity,
    GatewayNamespace,
    IdentityContext,
    IdentityError,
    IdentityProblem,
    parse_local_gateway_identity,
)
from .local_api.errors import LocalResourceError
from .local_api.json import JsonLimits, load_json

SERVICE_TYPE = "_hvac-open-api._tcp.local."
# Defensive input bounds, not vendor limits or polling settings.
MAX_BODY_BYTES = 256 * 1024
MAX_JSON_DEPTH = 32
MAX_JSON_VALUES = 8192
MAX_DISCOVERY_ADDRESSES = 16
# Announced addresses checked by one TLS handshake each when a configured
# gateway may have moved; the rest of an announcement is not contacted.
MAX_ADDRESS_CHECKS = 2
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_NUMERIC_HOST = re.compile(r"(?:0x[0-9a-f]+|[0-9]+)(?:\.(?:0x[0-9a-f]+|[0-9]+))*")
_SCOPE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_SCHEME = re.compile(r"https?://", re.IGNORECASE)
# The ports of the two local services and of a web address; such a port
# typed after the address is left out (the ports used stay fixed).
_TYPED_PORTS: Final = frozenset({"80", "443", "9442", "9443"})


class ProbeProblem(StrEnum):
    """Static codes suitable for later translation without private input text."""

    INVALID_ADDRESS = "invalid_address"
    SCOPE_REQUIRED = "interface_required"
    INVALID_DISCOVERY = "invalid_discovery"
    DISCOVERY_PORT = "unsupported_discovery_port"
    NO_ADDRESS = "no_usable_address"
    WRONG_SOURCE = "wrong_source"
    STALE_OBSERVATION = "stale_observation"
    DUPLICATE_RESPONSE = "duplicate_response"
    MISSING_RESPONSE = "missing_response"
    INVALID_RESPONSE = "invalid_response"
    INVALID_JSON = "invalid_json"
    BODY_TOO_LARGE = "response_too_large"
    WRONG_RESOURCE = "wrong_resource"
    # No longer raised: an unknown brand counts as not reported.
    UNKNOWN_BRAND = "unsupported_brand"
    # No longer raised: an unknown version format leaves the version unknown.
    UNKNOWN_FIRMWARE = "firmware_unverified"
    OLD_FIRMWARE = "firmware_update_required"
    INCOMPLETE_SYSTEM = "system_information_incomplete"
    INVALID_IDENTITY = "identity_invalid"
    AUTH_REJECTED = "token_rejected"
    FORBIDDEN = "resource_forbidden"
    NOT_FOUND = "required_resource_missing"
    RATE_LIMITED = "rate_limited"
    SERVICE_UNAVAILABLE = "service_unavailable"
    REDIRECT = "redirect_rejected"
    HTTP_ERROR = "http_error"
    DNS = "name_resolution_failed"
    CONNECT = "connection_failed"
    TIMEOUT = "request_timeout"
    TLS = "certificate_untrusted"
    TLS_CHANGED = "certificate_changed"


class LocalProbeError(ValueError):
    """Reject input without storing an address, response or credentials."""

    def __init__(self, problem: ProbeProblem) -> None:
        self.problem = problem
        super().__init__(problem.value)


def _without_decoration(value: str) -> str:
    """The address alone, as copied from a browser or typed with a port.

    Spaces at either end, a leading ``http://`` or ``https://``, closing
    slashes and one of the known ports (80, 443, 9442, 9443) are left out.
    Anything else (another port, a path, a user name) stays and is rejected.
    """
    host = _SCHEME.sub("", value.strip(), count=1).rstrip("/")
    if host.startswith("["):
        bracket, separator, port = host.partition("]:")
        if separator and port in _TYPED_PORTS:
            host = bracket + "]"
    elif host.count(":") == 1:
        name, _, port = host.partition(":")
        if port in _TYPED_PORTS:
            host = name
    return host


def normalize_local_address(value: object) -> str:
    """Normalize a host field, without DNS, URL parsing or proof of LAN access.

    IPv6 scope names refer to the eventual HA host, not the computer entering
    the address. The transport must resolve/validate the interface there.
    """
    if not isinstance(value, str) or not 0 < len(value) <= 320:
        raise LocalProbeError(ProbeProblem.INVALID_ADDRESS)
    host = _without_decoration(value)
    if not host or any(c.isspace() or not c.isprintable() for c in host):
        raise LocalProbeError(ProbeProblem.INVALID_ADDRESS)
    bracketed = host.startswith("[") and host.endswith("]")
    if bracketed:
        host = host[1:-1]
        if ":" not in host:
            raise LocalProbeError(ProbeProblem.INVALID_ADDRESS)
    base, separator, scope = host.partition("%")
    try:
        address = ipaddress.ip_address(base)
    except ValueError:
        if bracketed or separator:
            raise LocalProbeError(ProbeProblem.INVALID_ADDRESS) from None
        # ASCII DNS names avoid URL/IDNA reinterpretation. A trailing DNS root
        # dot is accepted, but ambiguous legacy numeric IPv4 forms are not.
        name = host.removesuffix(".").lower()
        if (
            len(name) > 253
            or _NUMERIC_HOST.fullmatch(name)
            or name == "localhost"
            or name.endswith(".localhost")
            or any(not _HOST_LABEL.fullmatch(label) for label in name.split("."))
        ):
            raise LocalProbeError(ProbeProblem.INVALID_ADDRESS) from None
        return name
    effective = (
        address.ipv4_mapped or address
        if isinstance(address, ipaddress.IPv6Address)
        else address
    )
    if (
        effective.is_unspecified
        or effective.is_loopback
        or effective.is_multicast
        or str(effective) == "255.255.255.255"
    ):
        raise LocalProbeError(ProbeProblem.INVALID_ADDRESS)
    if separator and (
        not isinstance(address, ipaddress.IPv6Address)
        or not address.is_link_local
        or not _SCOPE.fullmatch(scope)
        or (scope.isdecimal() and int(scope) == 0)
    ):
        raise LocalProbeError(ProbeProblem.INVALID_ADDRESS)
    if address.is_link_local and isinstance(address, ipaddress.IPv6Address):
        if not separator:
            raise LocalProbeError(ProbeProblem.SCOPE_REQUIRED)
        return f"{address.compressed}%{scope}"
    return address.compressed


@dataclass(frozen=True, slots=True)
class LocalEndpoint:
    """An untrusted candidate address with fixed API roles, not a device ID."""

    host: str = field(repr=False)
    auth_port: ClassVar[int] = 9442
    resource_port: ClassVar[int] = 9443

    def __post_init__(self) -> None:
        object.__setattr__(self, "host", normalize_local_address(self.host))


@dataclass(frozen=True, slots=True)
class DiscoveryCandidate:
    """Possible endpoints for explicit selection; never merges devices."""

    endpoints: tuple[LocalEndpoint, ...] = field(repr=False)
    rejected_addresses: int


def parse_discovery_candidate(
    *, service_type: object, hostname: object, addresses: object, port: object
) -> DiscoveryCandidate:
    """Consume a native discovery projection without trusting TXT identities.

    The adapter supplies strings and retains the platform's preferred order.
    Unusable addresses cannot hide other usable addresses from the same hint.
    The advertised port is checked but never changes either fixed API port.
    """
    if (
        not isinstance(service_type, str)
        or service_type.lower() != SERVICE_TYPE
        or not isinstance(addresses, (list, tuple))
        or len(addresses) > MAX_DISCOVERY_ADDRESSES
    ):
        raise LocalProbeError(ProbeProblem.INVALID_DISCOVERY)
    if type(port) is not int or port not in (9442, 9443):
        raise LocalProbeError(ProbeProblem.DISCOVERY_PORT)
    endpoints: list[LocalEndpoint] = []
    rejected = 0
    values = [*addresses]
    if hostname is not None:
        values.append(hostname)
    for value in values:
        try:
            host = normalize_local_address(value)
        except LocalProbeError:
            rejected += 1
            continue
        endpoint = LocalEndpoint(host)
        if endpoint not in endpoints:
            endpoints.append(endpoint)
    if not endpoints:
        raise LocalProbeError(ProbeProblem.NO_ADDRESS)
    return DiscoveryCandidate(tuple(endpoints), rejected)


# Networks a gateway in the home network can have: private IPv4 (RFC 1918),
# IPv4 link-local, unique local IPv6 and IPv6 link-local. An announcement
# never makes Home Assistant contact any other address.
_HOME_NETWORKS: Final = tuple(
    ipaddress.ip_network(network)
    for network in (
        "10.0.0.0/8",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "169.254.0.0/16",
        "fc00::/7",
        "fe80::/10",
    )
)


def home_network_address(host: str) -> bool:
    """A literal private or link-local address (X90): never a public, loopback
    or other special one."""
    try:
        address = ipaddress.ip_address(host.partition("%")[0])
    except ValueError:
        return False
    return any(
        address.version == network.version and address in network
        for network in _HOME_NETWORKS
    )


def address_candidates(
    endpoints: Sequence[LocalEndpoint],
    *,
    configured: Collection[LocalEndpoint] = (),
    limit: int = MAX_ADDRESS_CHECKS,
) -> tuple[LocalEndpoint, ...]:
    """Announced IP addresses worth one certificate check, IPv4 first.

    Announced names are never resolved for this: an address follow-up looks
    only at the literal private or link-local addresses of the announcement,
    and never at one that is configured already. The result is bounded; it
    is not a network scan.
    """
    ranked: list[tuple[int, int, LocalEndpoint]] = []
    for position, endpoint in enumerate(dict.fromkeys(endpoints)):
        if endpoint in configured:
            continue
        try:
            address = ipaddress.ip_address(endpoint.host.partition("%")[0])
        except ValueError:
            continue
        if not any(
            address.version == network.version and address in network
            for network in _HOME_NETWORKS
        ):
            continue  # a public or special address is never contacted
        if isinstance(address, ipaddress.IPv4Address):
            rank = 0
        else:
            rank = 2 if address.is_link_local else 1
        ranked.append((rank, position, endpoint))
    return tuple(endpoint for _, _, endpoint in sorted(ranked)[: max(0, limit)])


def certificate_matches(observed: object, pinned: object) -> bool:
    """Whether a full-leaf SHA-256 equals a stored certificate binding exactly.

    The stored binding is the lowercase hex digest saved at setup. Anything
    malformed never matches; the comparison takes the same time for every
    value of the same length.
    """
    if (
        not isinstance(observed, bytes)
        or len(observed) != 32
        or not isinstance(pinned, str)
        or re.fullmatch(r"[0-9a-f]{64}", pinned) is None
    ):
        return False
    return hmac.compare_digest(observed, bytes.fromhex(pinned))


class ProbePath(StrEnum):
    BRAND = "/gateway/brand"
    FIRMWARE = "/gateway/versionFirmware"
    SYSTEM = "/system/basicInfo"


class TransportFailure(StrEnum):
    """The future transport maps exceptions to these codes, without raw text."""

    DNS = "name_resolution_failed"
    CONNECT = "connection_failed"
    TIMEOUT = "request_timeout"
    TLS = "certificate_untrusted"
    TLS_CHANGED = "certificate_changed"
    REDIRECT = "redirect_rejected"
    BODY_TOO_LARGE = "response_too_large"
    INVALID_RESPONSE = "invalid_response"
    INTERFACE = "interface_required"


@dataclass(frozen=True, slots=True)
class ProbeContext:
    """Captured before I/O; a changed endpoint or generation invalidates data.

    This is provenance, not proof of TLS trust. The future transport must check
    its own trust binding before sending credentials or producing responses.
    """

    identity: IdentityContext = field(repr=False)
    endpoint: LocalEndpoint = field(repr=False)

    def __post_init__(self) -> None:
        if self.identity.namespace != GatewayNamespace.K40_LOCAL:
            raise LocalProbeError(ProbeProblem.WRONG_SOURCE)


@dataclass(frozen=True, slots=True)
class ProbeResponse:
    """One bounded response or transport failure, without request credentials."""

    path: ProbePath
    context: ProbeContext = field(repr=False)
    status: int | None = None
    body: bytes = field(default=b"", repr=False)
    failure: TransportFailure | None = None


class GatewayBrand(StrEnum):
    BOSCH = "bosch"
    BUDERUS = "buderus"
    IVT = "ivt"
    VULCANO = "vulcano"
    WORCESTER = "worcester"


def reported_brand(value: str) -> GatewayBrand | None:
    """The brand a gateway reports, or None when it reports none it knows.

    Some gateways answer ``unknown`` or an empty text. The brand only names
    the manufacturer, so it never stops a setup; the reported text itself is
    not kept.
    """
    try:
        return GatewayBrand(value.strip().lower())
    except ValueError:
        return None


@dataclass(frozen=True, order=True, slots=True)
class FirmwareVersion:
    major: int
    minor: int
    patch: int


# The first firmware of the K30/K40 gateways (MX300/MX400) whose local
# resource service is used. Other gateways with the same service count
# their versions differently and have no minimum here.
MINIMUM_FIRMWARE = FirmwareVersion(15, 0, 1)
_FIRMWARE = re.compile(r"[vV]?([0-9]{1,6}(?:\.[0-9]{1,6}){0,3})(?:[-+ ].*)?")
# The module places of a gateway in the system information, and the names
# and module type of the K30/K40 gateway class.
_GATEWAY_PLACES: Final = frozenset({"72", "75"})
_K30_K40 = re.compile(r"(?:K30|K40|MX300|MX400)", re.IGNORECASE)
_K30_K40_TYPE: Final = "17"


def parse_firmware_version(value: object) -> FirmwareVersion:
    """Read a dotted numeric version; anything else is not a known version.

    One to four numbers are read (missing ones count as 0, a fourth is not
    compared); a leading "v" and a suffix after "-", "+" or a space, such as
    a build or release candidate mark, are left out.
    """
    match = _FIRMWARE.fullmatch(value.strip()) if isinstance(value, str) else None
    if match is None:
        raise LocalProbeError(ProbeProblem.UNKNOWN_FIRMWARE)
    numbers = [*map(int, match.group(1).split(".")), 0, 0][:3]
    return FirmwareVersion(*numbers)


def _module_text(value: object) -> str | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return str(value)
    return value.strip() if isinstance(value, str) and value.strip() else None


def requires_minimum_firmware(rows: object) -> bool:
    """Whether the system information names a K30/K40-class gateway.

    The gateway's row (place 72 or 75) decides: its hardware name when it
    reports one, otherwise its module type. Without such a row no minimum
    firmware applies.
    """
    if not isinstance(rows, list):
        return False
    for row in rows:
        if not isinstance(row, Mapping) or _module_text(row.get("Tok")) not in (
            _GATEWAY_PLACES
        ):
            continue
        hardware = _module_text(row.get("ModuleHwIdentStr"))
        if hardware is not None:
            if _K30_K40.match(hardware):
                return True
        elif _module_text(row.get("Id")) == _K30_K40_TYPE:
            return True
    return False


def _payload(response: ProbeResponse) -> Mapping[str, object]:
    if not isinstance(response.body, bytes):
        raise LocalProbeError(ProbeProblem.INVALID_RESPONSE)
    if len(response.body) > MAX_BODY_BYTES:
        raise LocalProbeError(ProbeProblem.BODY_TOO_LARGE)
    try:
        payload = load_json(
            response.body,
            exact_numbers=False,
            limits=JsonLimits(MAX_BODY_BYTES, MAX_JSON_DEPTH, MAX_JSON_VALUES),
        )
    except LocalResourceError:
        raise LocalProbeError(ProbeProblem.INVALID_JSON) from None
    if not isinstance(payload, dict):
        raise LocalProbeError(ProbeProblem.INVALID_RESPONSE)
    if payload.get("id") != response.path.value:
        raise LocalProbeError(ProbeProblem.WRONG_RESOURCE)
    return payload


def _string_value(payload: Mapping[str, object]) -> str:
    """The text of a read-only answer; its ``writeable`` flag is not used."""
    value = payload.get("value")
    if payload.get("type") != "stringValue" or not isinstance(value, str):
        raise LocalProbeError(ProbeProblem.INVALID_RESPONSE)
    return value


def brand_answer_optional(status: object) -> bool:
    """Whether an error answer for the brand only leaves the brand unknown.

    The brand names the manufacturer and nothing else: a client error such
    as 403 or 404 leaves it unknown. A refused token (401), a pause request
    (429), a redirect and a server error (5xx, which pauses the gateway's
    requests) still count.
    """
    return (
        type(status) is int and 400 <= status <= 499 and status not in (401, 407, 429)
    )


def _check_status(response: ProbeResponse) -> None:
    if response.failure is not None:
        if (
            not isinstance(response.failure, TransportFailure)
            or response.status is not None
            or response.body != b""
        ):
            raise LocalProbeError(ProbeProblem.INVALID_RESPONSE)
        raise LocalProbeError(ProbeProblem(response.failure.value))
    status = response.status
    if type(status) is not int or not 100 <= status <= 599:
        raise LocalProbeError(ProbeProblem.INVALID_RESPONSE)
    if status == 200:
        return
    problem = {
        401: ProbeProblem.AUTH_REJECTED,
        403: ProbeProblem.FORBIDDEN,
        404: ProbeProblem.NOT_FOUND,
        429: ProbeProblem.RATE_LIMITED,
    }.get(status)
    if problem is None:
        if 300 <= status < 400:
            problem = ProbeProblem.REDIRECT
        elif status >= 500:
            problem = ProbeProblem.SERVICE_UNAVAILABLE
        else:
            problem = ProbeProblem.HTTP_ERROR
    raise LocalProbeError(problem)


class ProbeStatus(StrEnum):
    INCOMPLETE = "incomplete"
    FAILED = "failed"
    READY_FOR_IDENTITY_COMPARISON = "ready_for_identity_comparison"


@dataclass(frozen=True, slots=True)
class ProbeIssue:
    path: ProbePath | None
    problem: ProbeProblem


@dataclass(frozen=True, slots=True)
class ProbeAssessment:
    """Validated API evidence, never proof of pairing, trust or authorization.

    An identity is released only after every required response succeeds.
    Module count does not establish physical devices or supported functions.
    """

    status: ProbeStatus
    issues: tuple[ProbeIssue, ...] = ()
    brand: GatewayBrand | None = None
    firmware: FirmwareVersion | None = None
    identity: GatewayIdentity | None = field(default=None, repr=False)
    reported_module_count: int | None = None
    # A K30/K40-class gateway: its firmware must reach the minimum.
    firmware_minimum: bool = False


def assess_local_probe(
    responses: Sequence[ProbeResponse], *, current_context: ProbeContext
) -> ProbeAssessment:
    """Assess collected observations without issuing requests or changing state.

    The caller must never retag old responses with a newer context. Missing
    responses remain incomplete; explicit failures take precedence. Even a
    successful assessment still requires the existing selected-target matcher.
    """
    by_path: dict[ProbePath, ProbeResponse] = {}
    for response in responses:
        problem: ProbeProblem | None = None
        if not isinstance(response.path, ProbePath):
            problem = ProbeProblem.INVALID_RESPONSE
        elif response.context != current_context:
            problem = ProbeProblem.STALE_OBSERVATION
        elif response.path in by_path:
            problem = ProbeProblem.DUPLICATE_RESPONSE
        if problem is not None:
            return ProbeAssessment(ProbeStatus.FAILED, (ProbeIssue(None, problem),))
        by_path[response.path] = response
    issues: list[ProbeIssue] = []
    brand: GatewayBrand | None = None
    firmware: FirmwareVersion | None = None
    identity: GatewayIdentity | None = None
    module_count: int | None = None
    minimum = False
    for path in ProbePath:
        if path not in by_path:
            issues.append(ProbeIssue(path, ProbeProblem.MISSING_RESPONSE))
            continue
        response = by_path[path]
        try:
            if path == ProbePath.BRAND:
                brand = _brand(response)
                continue
            _check_status(response)
            payload = _payload(response)
            if path == ProbePath.FIRMWARE:
                # An unknown version format only leaves the version unknown.
                try:
                    firmware = parse_firmware_version(_string_value(payload))
                except LocalProbeError:
                    firmware = None
            else:
                identity = parse_local_gateway_identity(
                    payload, context=current_context.identity
                )
                values = payload["values"]
                assert isinstance(values, list)  # Validated by identity parser.
                module_count = len(values)
                minimum = requires_minimum_firmware(values)
        except LocalProbeError as error:
            issues.append(ProbeIssue(path, error.problem))
        except IdentityError as error:
            problem = (
                ProbeProblem.INCOMPLETE_SYSTEM
                if error.problem == IdentityProblem.INCOMPLETE_RESPONSE
                else ProbeProblem.INVALID_IDENTITY
            )
            issues.append(ProbeIssue(path, problem))
    if minimum and firmware is not None and firmware < MINIMUM_FIRMWARE:
        issues.append(ProbeIssue(ProbePath.FIRMWARE, ProbeProblem.OLD_FIRMWARE))
    if issues:
        status = (
            ProbeStatus.FAILED
            if any(issue.problem != ProbeProblem.MISSING_RESPONSE for issue in issues)
            else ProbeStatus.INCOMPLETE
        )
        return ProbeAssessment(status, tuple(issues), brand, firmware)
    return ProbeAssessment(
        ProbeStatus.READY_FOR_IDENTITY_COMPARISON,
        brand=brand,
        firmware=firmware,
        identity=identity,
        reported_module_count=module_count,
        firmware_minimum=minimum,
    )


def _brand(response: ProbeResponse) -> GatewayBrand | None:
    """The reported brand; an unusable answer only leaves it unknown.

    A failed connection, a changed certificate, a refused token and a pause
    request stay problems of the check.
    """
    if response.failure is None and brand_answer_optional(response.status):
        return None
    _check_status(response)
    try:
        return reported_brand(_string_value(_payload(response)))
    except LocalProbeError:
        return None
