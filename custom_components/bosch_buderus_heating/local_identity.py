"""Compare fresh system evidence once and reuse a scoped retained relationship."""

from __future__ import annotations

import asyncio
import logging
import math
from collections.abc import Callable, Collection, Mapping
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Protocol, cast

from homeassistant.core import HomeAssistant

from .configuration import LOCAL_KIND, ConfigurationError, ConfigurationSnapshot
from .gateway_identity import (
    POINTT_ID_FIELDS,
    GatewayNamespace,
    IdentityError,
    IdentityProblem,
    parse_pointt_gateway_identity,
)
from .local_api.models import SystemInfo
from .local_completion import ScopedIdentityContract
from .local_setup import VerifiedLocalSetup
from .local_setup_history import (
    IDENTITY_CONFLICTS,
    IDENTITY_REASONS,
    LOCAL_ACCESS_REASONS,
)
from .local_state import LocalCondition
from .local_support import SUPPORT_KEY, LocalSetupSupport
from .pointt import AuthenticationError, PointTError, RateLimited

if TYPE_CHECKING:
    from .cloud_configuration import LocalFirstProof

_LOGGER = logging.getLogger(__name__)

CONTRACT = "pointt-local-system-v1"
# #179: how long an iCom gateway is read for the comparison with a cloud added
# later. A slow gateway shares its queue with the system's view; what it
# answered by then is compared.
ICOM_COMPARE_SECONDS = 30.0


class ComparisonRefused(ConfigurationError):
    """P81 (#169): a comparison of the cloud's and the local system
    information that does not join them, with its fixed reason.

    ``reason`` is one of ``IDENTITY_REASONS`` and never carries a value.
    ``conflict`` tells a contradiction (the two sides describe different
    systems) from data that only could not be compared: missing, incomplete
    or inconsistent on one side. Both refuse; only the message differs. The
    code (the text of the error) is ``local_identity_conflict`` or
    ``identity_incomparable`` for the local setup, and the cloud dialog's
    own one after ``for_local_first``.
    """

    def __init__(self, reason: str, code: str | None = None) -> None:
        if reason not in IDENTITY_REASONS:
            raise ValueError("unknown comparison reason")
        self.reason = reason
        self.conflict = reason in IDENTITY_CONFLICTS
        super().__init__(
            code
            or ("local_identity_conflict" if self.conflict else "identity_incomparable")
        )

    def for_local_first(self) -> ComparisonRefused:
        """The same refusal with the code of the cloud dialog (8A-a)."""
        return ComparisonRefused(
            self.reason,
            "cloud_local_first_conflict"
            if self.conflict
            else "cloud_local_first_incomparable",
        )


class LocalAccessRefused(ConfigurationError):
    """#179: the running local access of an iCom system could not be used to
    compare it with a cloud added later, with its fixed reason.

    ``reason`` is one of ``LOCAL_ACCESS_REASONS`` (noted with the attempt,
    never a value); the code is the cloud dialog's message: the local access
    unavailable, or busy when the gateway answered only busy for now.
    """

    def __init__(
        self, reason: str, code: str = "cloud_local_first_local_unavailable"
    ) -> None:
        if reason not in LOCAL_ACCESS_REASONS:
            raise ValueError("unknown local access reason")
        self.reason = reason
        super().__init__(code)


def _access_block(source: object) -> str:
    """#179: why the iCom access gives no client for the comparison."""
    block = getattr(source, "write_block", None)
    reason = f"local_access_{block()}" if callable(block) else ""
    return reason if reason in LOCAL_ACCESS_REASONS else "local_access_stopped"


# States of a running access that pass by themselves (shortly after a start
# of Home Assistant, before the gateway is recognised again, or a pause asked
# for but not begun): the message asks to wait, not to set the access up again.
_PASSING_BLOCKS = frozenset(
    {"local_access_not_ready", "local_access_unconfirmed", "local_access_pausing"}
)


def _access_refused(source: object) -> LocalAccessRefused:
    """#179: the refusal while the iCom access gives no client.

    RV095B: a pause the gateway asked for (busy, also after a comparison that
    met it busy) ends by itself as well: the next try within it asks to wait
    again. A pause because the gateway stopped answering does not.
    """
    reason = _access_block(source)
    if reason in _PASSING_BLOCKS or (
        reason == "local_access_paused"
        and getattr(source, "pause_reason", None) == "rate_limited"
    ):
        return LocalAccessRefused(reason, "cloud_local_first_local_busy")
    return LocalAccessRefused(reason)


def gateway_refusal(
    error: IdentityError, metadata: object, gateway: str
) -> ComparisonRefused:
    """Why the cloud's gateway object could not be read as one gateway ID.

    Aliases that disagree among themselves contradict the local gateway only
    when none of them is its ID; otherwise the cloud's data is inconsistent
    and proves nothing either way.
    """
    if error.problem is IdentityProblem.CONFLICTING_ALIASES:
        aliases = (
            [metadata.get(key) for key in POINTT_ID_FIELDS if key in metadata]
            if isinstance(metadata, Mapping)
            else []
        )
        return ComparisonRefused(
            "cloud_gateway_ids_inconsistent"
            if gateway in aliases
            else "gateway_id_differs"
        )
    return ComparisonRefused("cloud_gateway_incomplete")


# The module places of the gateway itself: a contradiction there is
# another gateway, whatever the other rows show.
_GATEWAY_PLACES = frozenset({"72", "75"})


def _module_text(value: object) -> str | None:
    """A place, type or hardware name; a whole number counts as its digits."""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        value = str(value)
    if not isinstance(value, str) or not 0 < len(value.strip()) <= 1024:
        return None
    return value.strip()


# A serial number needs at least this many letters or digits (leading zeros
# not counted) to identify a module. A shorter one is one of a few thousand
# values at most and the usual form of a placeholder ("0", "1", "-1"); the
# serial numbers modules report are far longer.
_SERIAL_MIN_CHARACTERS = 4
# Words reported in place of a serial number, in lower case without other
# characters than letters and digits.
_SERIAL_PLACEHOLDERS = frozenset(
    {
        "default",
        "empty",
        "invalid",
        "none",
        "notavailable",
        "notset",
        "null",
        "serial",
        "serialnumber",
        "undefined",
        "unknown",
    }
)


# P81 (#169): the whole numbers every JSON parser and writer keeps exactly
# are those below this limit (a double holds 2^53 itself, but 2^53 + 1 is
# rounded to it, so 2^53 may stand for either). The vendor's own example of a
# CS6800iAW reports a module serial number as 5.703731019068751e+21: a double
# that kept 16 of the serial number's digits. Such a number cannot prove that
# two serial numbers are the same (serial numbers of one batch differ in the
# digits it dropped) nor that they differ (the other side may report all
# digits as text). A larger whole number is treated alike: a writer may print
# a rounded double without an exponent, with zeros in place of the dropped
# digits. So a number counts as its digits only up to this limit, on both
# sides alike, whatever the parser made of it (int, float or Decimal).
_EXACT_NUMBER_LIMIT = 2**53


def _exact_number(value: int | float | Decimal) -> int | None:
    """A whole number a JSON number holds exactly, else None."""
    if isinstance(value, Decimal):
        if not value.is_finite() or value != value.to_integral_value():
            return None
        value = int(value)
    elif isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            return None
        value = int(value)
    return value if abs(value) < _EXACT_NUMBER_LIMIT else None


def _module_serial(value: object) -> str | None:
    """A serial number as its digits or text, or None when it identifies
    nothing: a number with a fraction, a number beyond the exact whole
    numbers of a double (it may be a rounded one), a negative number or a
    text with a leading minus, fewer than four letters or digits besides
    leading zeros (an empty text, "N/A", "-"), one character repeated and a
    known placeholder word. Digits are compared without leading zeros, which
    a number cannot carry; a text is compared as it is."""
    if isinstance(value, bool) or not isinstance(value, str | int | float | Decimal):
        return None
    if not isinstance(value, str):
        number = _exact_number(value)
        if number is None:
            return None
        value = number
    text = str(value).strip()
    if len(text) > 1024 or text.startswith("-"):
        return None
    significant = "".join(
        character
        for character in text.lstrip("0")
        if character.isascii() and character.isalnum()
    ).casefold()
    if (
        len(significant) < _SERIAL_MIN_CHARACTERS
        or len(set(significant)) == 1
        or significant in _SERIAL_PLACEHOLDERS
    ):
        return None
    return text.lstrip("0") if text.isascii() and text.isdigit() else text


def _unique(
    keys: list[tuple[tuple[str, str], tuple[str | None, str | None]]],
) -> dict[tuple[str, str], tuple[str | None, str | None]]:
    """The rows whose place and type occur once; a repeated key compares
    nothing (it cannot say which row is which)."""
    counted: dict[tuple[str, str], int] = {}
    for key, _ in keys:
        counted[key] = counted.get(key, 0) + 1
    return {key: value for key, value in keys if counted[key] == 1}


def compare_systems(local: SystemInfo, cloud: object, gateway: str) -> None:
    """Require exact gateway equality and at least one exact module identity.

    The gateway ID must be the same on both sides. Rows are compared by
    place and type (Tok, Id); a row without them, a key that occurs more
    than once and a row without serial number or hardware name on either
    side are left out. A serial number counts as its digits, whether it is
    reported as text or as a whole number; a number with a fraction, a
    number beyond the exact whole numbers of a double and a placeholder
    (negative, too short, one repeated character, a word such as "unknown")
    never establish identity. One matching module is enough. Another serial
    number or hardware name at the gateway's own place, or only
    contradicting modules without any match, reject the relationship.
    Firmware versions and measured values are not IDs.

    Every refusal is a ``ComparisonRefused`` with its reason (P81): a
    contradiction, or data that could not be compared.
    """
    if (
        not isinstance(cloud, Mapping)
        or cloud.get("id") != "/system/info"
        or cloud.get("type") != "systeminfo"
        or not isinstance(cloud.get("gatewayId"), str)
    ):
        raise ComparisonRefused("cloud_info_invalid")
    if cloud.get("gatewayId") != gateway or local.gateway_id != gateway:
        raise ComparisonRefused("gateway_id_differs")
    status = cloud.get("status")
    if not isinstance(status, str) or status.strip().lower() != "completed":
        raise ComparisonRefused("cloud_info_incomplete")
    if local.status != "completed":
        raise ComparisonRefused("local_info_incomplete")
    rows = cloud.get("values")
    if not isinstance(rows, list) or not 0 < len(rows) <= 512:
        raise ComparisonRefused("cloud_modules_missing")
    if not 0 < len(local.modules) <= 512:
        raise ComparisonRefused("local_modules_missing")
    cloud_rows = []
    for row in rows:
        if not isinstance(row, Mapping):
            continue
        place, kind = _module_text(row.get("Tok")), _module_text(row.get("Id"))
        if place is None or kind is None:
            continue
        cloud_rows.append(
            (
                (place, kind),
                (
                    _module_serial(row.get("ModuleSerialNumber")),
                    _module_text(row.get("ModuleHwIdentStr")),
                ),
            )
        )
    local_rows = []
    for module in local.modules:
        place, kind = _module_text(module.token), _module_text(module.id)
        if place is None or kind is None:
            continue
        local_rows.append(
            (
                (place, kind),
                (_module_serial(module.serial_number), _module_text(module.hardware)),
            )
        )
    cloud_modules, local_modules = _unique(cloud_rows), _unique(local_rows)
    matched = 0
    contradicted: set[str] = set()
    for key, (serial, hardware) in local_modules.items():
        other = cloud_modules.get(key)
        if other is None or None in (serial, hardware, *other):
            continue
        if (serial, hardware) == other:
            matched += 1
            continue
        serial_differs = serial != other[0]
        if key[0] in _GATEWAY_PLACES:
            raise ComparisonRefused(
                "gateway_serial_differs"
                if serial_differs
                else "gateway_hardware_differs"
            )
        contradicted.add(
            "module_serials_differ" if serial_differs else "module_hardware_differs"
        )
    if not matched:
        if "module_serials_differ" in contradicted:
            raise ComparisonRefused("module_serials_differ")
        if contradicted:
            raise ComparisonRefused("module_hardware_differs")
        raise ComparisonRefused("no_comparable_module")


def retained_contract(
    snapshot: ConfigurationSnapshot, target_id: str, gateway_id: str
) -> ScopedIdentityContract | None:
    target = snapshot.targets.get(target_id)
    if target is None or target.kind != "pointt_object":
        return None
    identities = cast(list[dict[str, object]], target.to_data()["identities"])
    if any(
        i.get("namespace") == GatewayNamespace.K40_LOCAL
        and i.get("value") == gateway_id
        and i.get("evidence") == "verified_local_setup"
        and i.get("comparison_contract") == CONTRACT
        for i in identities
    ):
        contract = ScopedIdentityContract(
            snapshot.owner_id, target_id, gateway_id, CONTRACT
        )
        contract.verified_pairs(snapshot, target_id, gateway_id)
        return contract
    return None


class LocalIdentityPolicy:
    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    async def verify(
        self, snapshot: ConfigurationSnapshot, target_id: str, proof: VerifiedLocalSetup
    ) -> ScopedIdentityContract | None:
        proof.check(proof.edit)
        proof.edit.check(snapshot)
        if (
            proof.edit.target_id != target_id
            or proof.edit.context.identity.owner_id != snapshot.owner_id
        ):
            raise ConfigurationError("identity_contract_scope_changed")
        gateway = proof.access.gateway_id
        if retained := retained_contract(snapshot, target_id, gateway):
            return retained
        from .gateway_identity import IdentityContext
        from .managed_cloud import CloudConnection
        from .managed_entry import ManagedEntry

        entry = self.hass.config_entries.async_get_entry(snapshot.owner_id)
        owner = getattr(entry, "runtime_data", None)
        if not isinstance(owner, ManagedEntry) or proof.system is None:
            return None
        candidates = [
            (key, binding)
            for key, binding in snapshot.bindings.items()
            if binding.target_id == target_id and binding.adapter == "pointt"
        ]
        if len(candidates) != 1:
            return None
        key, binding = candidates[0]
        context = owner.connections.source_context(key)
        connection = owner.connections.connection_driver(binding.connection_id)
        if context is None or not isinstance(connection, CloudConnection):
            return None
        contract = ScopedIdentityContract(
            snapshot.owner_id, target_id, gateway, CONTRACT
        )
        contract.verified_pairs(snapshot, target_id, gateway)
        try:
            async with asyncio.timeout(30):
                metadata, system = await connection.client.get_local_identity_evidence(
                    gateway
                )
        except AuthenticationError:
            raise ConfigurationError("local_cloud_auth_required") from None
        except RateLimited:
            raise ConfigurationError("local_cloud_rate_limited") from None
        except PointTError, TimeoutError:
            raise ConfigurationError("local_cloud_unavailable") from None
        if not context.current or owner.connections.source_context(key) is not context:
            raise ConfigurationError("configuration_changed")
        proof.check(proof.edit)
        current = owner.connections.management.current()
        proof.edit.check(current)
        try:
            parsed = parse_pointt_gateway_identity(
                metadata,
                context=IdentityContext(
                    GatewayNamespace.POINTT,
                    snapshot.owner_id,
                    binding.connection_id,
                    context.generation.connection_generation,
                ),
            )
        except IdentityError as error:
            raise gateway_refusal(error, metadata, gateway) from None
        if parsed.value != gateway:
            raise ComparisonRefused("gateway_id_differs")
        compare_systems(proof.system, system, gateway)
        return contract


class _IdentityEvidence(Protocol):
    async def get_local_identity_evidence(
        self, gateway_id: str
    ) -> tuple[object, object]: ...


class _ResourceReader(Protocol):
    async def get_resource(self, gateway_id: str, path: str) -> Any: ...


def _running_icom_source(
    owner: object, snapshot: ConfigurationSnapshot, target_id: str
) -> tuple[str, Any] | None:
    """X89: the running iCom access of a plant, None for another access.

    The access must be switched on, running, its gateway recognised and not
    paused (the state in which it may write); else the plant cannot join.
    """
    from .icom_access import is_icom_connection
    from .managed_entry import ManagedEntry

    candidates = [
        (key, binding)
        for key, binding in snapshot.bindings.items()
        if binding.target_id == target_id and binding.adapter == LOCAL_KIND
    ]
    if len(candidates) != 1:
        return None
    key, binding = candidates[0]
    connection = snapshot.connections.get(binding.connection_id)
    if connection is None or not is_icom_connection(connection.to_data()):
        return None
    if not isinstance(owner, ManagedEntry):
        raise LocalAccessRefused("local_access_stopped")
    options = cast(dict[str, dict[str, dict[str, Any]]], snapshot.to_options())
    source = owner.connections.source_driver(key)
    ready = getattr(source, "write_ready", None)
    if (
        not options["connections"][binding.connection_id]["enabled"]
        or not options["bindings"][key]["enabled"]
    ):
        raise LocalAccessRefused("local_access_off")
    if not callable(ready) or ready() is None:
        raise _access_refused(source)
    return key, source


async def _compare_icom_systems(
    source: Any, cloud: _ResourceReader, gateway: str
) -> None:
    """X89: an iCom plant set up without a cloud joins it by its values.

    The plant's gateway ID is the cloud's (the selection matched it). Both
    sides are read now: the paths the setup compares (versions, type, live
    values, starts), locally through the running access and from the cloud.
    As at the setup of an iCom access with the cloud, only a clear
    contradiction refuses; a path one side lacks is left out.

    #179: so is a value the gateway answers not in time, and the values not
    read within ICOM_COMPARE_SECONDS: the running access already recognised
    its gateway, the values only look for a contradiction. A gateway that
    answers busy (503/429) asks for a pause: no further value is read then
    (the running access pauses as it would for its own read), and what was
    read decides. Only when the gateway gave none of them for that reason,
    the comparison is refused: busy (wait and try again) if it answered at
    all, else unreachable. An answer that is none of this gateway refuses at
    once.

    RV095: an access whose gateway reports no usable ID of its own (the ID
    as entered by the owner, or no check at all) is recognised by nothing
    but these values. Versions, brand and type never differ between two
    gateways of the same model, so such an access needs a live value as
    well when the gateway was too slow to give one. RV095B: its live values
    are read first, so a slow gateway gives them within the time.
    """
    from .icom_access import IDENTITY_ENTERED, IDENTITY_UNVERIFIED
    from .icom_client import PATH_FAILURES, PATH_PROBLEMS, IcomError, IcomProblem
    from .icom_identity import (
        FALLBACK_PATHS,
        LIVE_LIMITS,
        STARTS_PATH,
        CloudReading,
        Verdict,
        compare,
    )
    from .pointt.exceptions import ResourceError

    client = source.write_ready()
    if client is None:
        raise _access_refused(source)
    live = (*LIVE_LIMITS, STARTS_PATH)
    identity = getattr(getattr(source, "access", None), "identity_method", None)
    without_id = identity in (IDENTITY_ENTERED, IDENTITY_UNVERIFIED)
    paths = (
        (*live, *(path for path in FALLBACK_PATHS if path not in live))
        if without_id
        else FALLBACK_PATHS
    )
    local: dict[str, object] = {}
    # Paths the gateway answered for, only without a value.
    refused: set[str] = set()
    answered = waited = False
    try:
        async with asyncio.timeout(ICOM_COMPARE_SECONDS):
            for path in paths:
                if path != paths[0] and source.write_ready() is None:
                    # The access was asked to pause meanwhile (its own reads
                    # or the system's view): the gateway is not asked again.
                    waited = True
                    break
                try:
                    # Before the reads that wait, like the reads of a change:
                    # the system's view reads through the same queue all the
                    # time, and the user waits for this comparison.
                    reply = await client.get(path, first=True)
                except IcomError as error:
                    problem = error.problem
                    if problem in PATH_PROBLEMS or problem in PATH_FAILURES:
                        answered = True
                        refused.add(path)
                        continue  # only this value is missing
                    if problem is IcomProblem.BUSY:
                        answered = waited = True
                        _note_busy(source, error)
                        break  # the gateway asks for a pause
                    if problem in (IcomProblem.TIMEOUT, IcomProblem.CONNECT):
                        waited = True
                        continue  # no answer to this one
                    raise
                answered = True
                local[path] = reply.document.get("value")
    except IcomError as error:
        raise LocalAccessRefused(
            "local_passwords_refused"
            if error.problem is IcomProblem.UNDECRYPTABLE
            else "local_invalid_answer"
        ) from None
    except TimeoutError:
        waited = True  # compared with what was read in time
    if (
        waited
        and without_id
        and not any(path in local for path in live)
        and not all(path in refused for path in live)
    ):
        # Only values that never differ within one model: wait for the rest.
        local = {}
    if not local and waited:
        if answered:
            raise LocalAccessRefused("local_busy", "cloud_local_first_local_busy")
        raise LocalAccessRefused("local_unreachable")
    readings: dict[str, CloudReading] = {}
    try:
        async with asyncio.timeout(30):
            for path in local:
                try:
                    resource = await cloud.get_resource(gateway, path)
                except ResourceError:
                    continue  # the cloud does not offer this path
                readings[path] = CloudReading(getattr(resource, "value", None), 0.0)
    except TimeoutError:
        raise ConfigurationError("cannot_connect") from None
    if compare(local, readings).verdict is Verdict.CONTRADICTION:
        raise ConfigurationError("cloud_local_first_conflict")


def _note_busy(source: object, error: Exception) -> None:
    """A busy answer to the comparison counts like one to the access's own
    reads, so the access keeps the pause the gateway asked for."""
    count = getattr(source, "count_write_request", None)
    if callable(count):
        try:
            count(error, reading=True)
        except Exception:  # the count only paces; it never stops the dialog
            _LOGGER.debug("Busy answer of the comparison not counted")


def _running_local_source(
    owner: object, snapshot: ConfigurationSnapshot, target_id: str
) -> tuple[str, Any]:
    """The running, ready local access of one plant (8B-a), else an error."""
    from .managed_entry import ManagedEntry

    unavailable = ConfigurationError("cloud_local_first_local_unavailable")
    if not isinstance(owner, ManagedEntry):
        raise unavailable
    candidates = [
        (key, binding)
        for key, binding in snapshot.bindings.items()
        if binding.target_id == target_id and binding.adapter == LOCAL_KIND
    ]
    if len(candidates) != 1:
        raise unavailable
    key, binding = candidates[0]
    options = cast(dict[str, dict[str, dict[str, Any]]], snapshot.to_options())
    runtime = owner.connections
    state = runtime.local_state(key)
    source = runtime.source_driver(key)
    if (
        not options["connections"][binding.connection_id]["enabled"]
        or not options["bindings"][key]["enabled"]
        or state is None
        or state.condition is not LocalCondition.READY
        or not callable(getattr(source, "read_system", None))
    ):
        raise unavailable
    return key, source


async def verify_local_first_merges(
    hass: HomeAssistant,
    snapshot: ConfigurationSnapshot,
    gateways: Collection[str],
    client: Callable[[], _IdentityEvidence],
    connection_id: str,
) -> dict[str, LocalFirstProof]:
    """Compare the cloud's and the local system of each plant of this entry
    that joins the selected cloud (P49b step 8, 8A-a).

    Both sides are read fresh: the cloud's ``/system/info`` and the system
    information through the running local access. Only an exact gateway and
    module match yields a short-lived proof for the configuration builder.
    Cloud errors other than timeouts are left to the calling dialog.
    """
    from .cloud_configuration import (
        LocalFirstProof,
        local_first_targets,
        target_fingerprint,
    )
    from .gateway_identity import IdentityContext

    pending = local_first_targets(
        snapshot.to_data(), snapshot.to_options(), set(gateways)
    )
    entry = hass.config_entries.async_get_entry(snapshot.owner_id)
    owner = getattr(entry, "runtime_data", None)
    proofs = {}
    # The cloud client is created only for such a plant: saving any other
    # selection makes no request (and is not blocked by a cloud pause).
    cloud = client() if pending else None
    for gateway, target_id in sorted(pending.items()):
        assert cloud is not None
        fingerprint = target_fingerprint(snapshot.targets[target_id].to_data())
        if (icom := _running_icom_source(owner, snapshot, target_id)) is not None:
            # X89: an iCom plant set up without a cloud (P16).
            binding_id, source = icom
            await _compare_icom_systems(source, cast(_ResourceReader, cloud), gateway)
            current = cast(Any, owner).connections.management.current()
            target = current.targets.get(target_id)
            if (
                target is None
                or target_fingerprint(target.to_data()) != fingerprint
                or cast(Any, owner).connections.source_driver(binding_id) is not source
            ):
                raise ConfigurationError("configuration_changed")
            proofs[gateway] = LocalFirstProof(
                snapshot.owner_id, target_id, gateway, binding_id, fingerprint
            )
            continue
        binding_id, source = _running_local_source(owner, snapshot, target_id)
        try:
            async with asyncio.timeout(30):
                local = await source.read_system()
        except TimeoutError:
            local = None
        if local == "busy":
            raise ConfigurationError("cloud_local_first_local_busy")
        if not isinstance(local, SystemInfo):
            raise ConfigurationError("cloud_local_first_local_unavailable")
        try:
            async with asyncio.timeout(30):
                metadata, system = await cloud.get_local_identity_evidence(gateway)
        except TimeoutError:
            raise ConfigurationError("cannot_connect") from None
        current = cast(Any, owner).connections.management.current()
        target = current.targets.get(target_id)
        if (
            target is None
            or target_fingerprint(target.to_data()) != fingerprint
            or cast(Any, owner).connections.source_driver(binding_id) is not source
        ):
            raise ConfigurationError("configuration_changed")
        # P81 (#169): a contradiction and data that could not be compared
        # have their own message; the reason is noted in the diagnostics.
        try:
            parsed = parse_pointt_gateway_identity(
                metadata,
                context=IdentityContext(
                    GatewayNamespace.POINTT, snapshot.owner_id, connection_id, 0
                ),
            )
        except IdentityError as error:
            raise gateway_refusal(error, metadata, gateway).for_local_first() from None
        try:
            if parsed.value != gateway:
                raise ComparisonRefused("gateway_id_differs")
            compare_systems(local, system, gateway)
        except ComparisonRefused as error:
            raise error.for_local_first() from None
        proofs[gateway] = LocalFirstProof(
            snapshot.owner_id, target_id, gateway, binding_id, fingerprint
        )
    return proofs


def install_local_support(hass: HomeAssistant) -> None:
    policy = LocalIdentityPolicy(hass)
    hass.data[SUPPORT_KEY] = LocalSetupSupport(
        lambda: True, retained_contract, policy.verify
    )
