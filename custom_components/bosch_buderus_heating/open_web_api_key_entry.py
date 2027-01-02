"""The key of an Open Web API access (Plan 6.3, FR-29, FR-31, FR-32; package
OA-4b).

One building block for all seven ways to a key: the setup, the
reauthentication after a 401, adding an access, the change of the cloud
access of a plant, managing the key and the two repairs "expires soon" and
"without write permission". The form pages around it follow (OA-UX1).

- ``key_schema``: the key as a required password field, never filled in,
  also not after an error; the validity as the developer portal offers it
  (7, 30, 90, 180 or 365 days, no expiry) or "don't know", without a silent
  default; a validity already given stays.
- ``entered_key``: the key as it was pasted, cleaned (``normalize_key``); a
  line break or another control character is the field error
  ``open_web_api_key_invalid_chars``, without a request and without echo.
- ``check_key``: one ``GET /gateways`` through the platform gate, each page
  of the list with its own ticket; for a stored access in the scope of the
  access on the gate of the stored accesses, for a new access on the one
  gate of new keys (``new_key_gate``, without the store; RV-OA-4b W-1).
  The result names each bound gateway (listed, not listed, not served) and
  has one fixed error code at most.
- ``apply_key``: the command ``replace_key`` under the lock of the entry that
  the local setup takes as well: tolerant like the sign-in of the app, a
  key that sees at least one bound gateway is saved once the missing ones
  were named and confirmed; they rest then (named in the note
  ``cloud_targets_not_found_``). The next key epoch drops what the store of
  the request gate kept for the access.
- The reminder before the stored expiry date: 30 days, 14 for a validity of
  at most 90 days, 3 for 7 days; "don't know" stores 90 days from the entry.
- An access without a system is idle (``ConnectionRuntime``): it sends
  nothing, the key stays, its status says that it rests with the key
  stored; it is removed through the options.
- RV-OA-UX1 W-4: checks of a new key without an answer (a 5xx, a time-out, a
  refused connection) drop the spacing of the gate of new keys at most
  ``NO_ANSWER_LIMIT`` times in ``NO_ANSWER_WINDOW`` seconds on the steady
  clock of that gate (RV-OA-UX2 W-3); after that the spacing holds the next
  check again (``open_web_api_rate_limited`` without a request).
- "Only change the validity" counts the new expiry from the day the key was
  made (stored expiry minus stored validity) or takes the date of the
  portal's column "Expires", never from today (RV-OA-UX2 W-1).

The key never reaches a log line, a diagnosis, a flow result, a placeholder
or the text of an exception.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
from collections.abc import Collection, Mapping, MutableMapping
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import StrEnum
from types import MappingProxyType
from typing import Any, Final, cast

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util

from .access_commands import MODULES_MATCH, MODULES_NO_MATCH, MODULES_UNKNOWN
from .cloud_http import SecretValue
from .configuration import ConfigurationError, ConfigurationSnapshot
from .configuration_management import (
    ConfigurationManagement,
    ConnectionEdit,
    section,
    set_not_found_issue,
)
from .const import DOMAIN
from .entry_locks import entry_lock
from .entry_runtime import runtime_of
from .gateway_exchange import ModuleEvidence, compare_modules, module_fingerprint
from .managed_open_web_api import (
    OpenWebApiConnection,
    access_scope,
    async_new_key_gate,
    async_open_web_api_gate,
    async_web_catalogs,
    gate_allowed,
)
from .open_web_api._spec_catalog import GATEWAY_LIST_PAGE_PARAMETER
from .open_web_api.client import (
    BASIC_INFO_PATH,
    OPEN_WEB_API_BASE_URL,
    GatewayEntry,
    OpenWebApiClient,
    PageTicket,
    user_agent,
)
from .open_web_api.key_format import KeyFormatError, normalize_key
from .platform_gate import PlatformGate
from .pointt.exceptions import (
    ApiKeyRejected,
    PathNotOffered,
    PointTError,
    RateLimited,
    RequestDeferred,
    ResourceForbidden,
)
from .request_gate import Purpose, RequestGate
from .request_gate_store import gate_store

_LOGGER = logging.getLogger(__name__)

KEY_FIELD: Final = "api_key"
VALIDITY_FIELD: Final = "key_validity"
# The validities of the developer portal in days, "No expiry" and "don't know".
VALIDITY_DAYS: Final[Mapping[str, int]] = MappingProxyType(
    {"7": 7, "30": 30, "90": 90, "180": 180, "365": 365}
)
NEVER: Final = "never"
UNKNOWN: Final = "unknown"
VALIDITY_CHOICES: Final = (*VALIDITY_DAYS, NEVER, UNKNOWN)
# "don't know": the validity the portal preselects, counted from the entry.
ASSUMED_DAYS: Final = 90
# RV-OA-UX2 W-1: the date of the column "Expires" of the portal, asked by
# "Only change the validity" when the stored options cannot give the day the
# key was made (a key stored as never expiring).
EXPIRES_FIELD: Final = "key_expires"
EXPIRES_REQUIRED: Final = "open_web_api_expires_required"
# The scope of a new key on its own gate (no access yet).
NEW_KEY_SCOPE: Final = "new_key"
# RV-OA-4b W-1: the one gate of new keys of this run of Home Assistant.
NEW_KEY_GATE: Final = f"{DOMAIN}_open_web_api_new_key_gate"
# RV-OA-UX1 W-4: at most this many checks of a new key without an answer
# drop the spacing of that gate within the window (steady seconds of the gate).
NO_ANSWER_LIMIT: Final = 3
NO_ANSWER_WINDOW: Final = 600.0
NO_ANSWERS: Final = f"{DOMAIN}_open_web_api_no_answers"
# OA-7 K8 (Plan 4.5 G2): why the module comparison of a plant found nothing
# to compare, per gateway, for the diagnostics (Teil B: diagnostics.py shows
# it); "no_usable_modules": a stored fingerprint, but no module in the answer.
MODULE_NOTES: Final = f"{DOMAIN}_open_web_api_module_notes"
NO_USABLE_MODULES: Final = "no_usable_modules"

# The fixed error codes of a key (Plan 6.3); the form shows them as they are.
KEY_INVALID_CHARS: Final = "open_web_api_key_invalid_chars"
INVALID_KEY: Final = "open_web_api_invalid_key"
NO_SUPPORTED_GATEWAY: Final = "open_web_api_no_supported_gateway"
GATEWAY_NOT_IN_ACCOUNT: Final = "open_web_api_gateway_not_in_account"
RATE_LIMITED: Final = "open_web_api_rate_limited"
CANNOT_CONNECT: Final = "cannot_connect"
KEY_ERRORS: Final = frozenset(
    {
        KEY_INVALID_CHARS,
        INVALID_KEY,
        NO_SUPPORTED_GATEWAY,
        GATEWAY_NOT_IN_ACCOUNT,
        RATE_LIMITED,
        CANNOT_CONNECT,
    }
)
# The refusals of apply_key: no bound gateway is visible (as the sign-in of
# the app), missing gateways not confirmed, a validity the form never offers.
WRONG_ACCOUNT: Final = "reauth_wrong_account"
MISSING_NOT_CONFIRMED: Final = "open_web_api_missing_not_confirmed"
INVALID_VALIDITY: Final = "invalid_key_validity"
# Salt of the key fingerprints, new with each start: a fingerprint binds a
# check to its key within one dialog and says nothing about the key.
_FINGERPRINT_SALT: Final = secrets.token_bytes(16)


def key_fingerprint(key: str) -> str:
    """The fingerprint of a cleaned key: binds a check to the key it checked
    (RV-OA-4b K-3); never logged, never stored."""
    return hashlib.sha256(_FINGERPRINT_SALT + key.encode()).hexdigest()


class ListResult(StrEnum):
    """What the list of a key says about one bound gateway (OA-RES: the
    backup access reads it per gateway)."""

    LISTED = "listed"
    NOT_LISTED = "not_listed"
    # Listed, but of a type the Open Web API does not serve.
    NOT_SERVED = "not_served"


@dataclass(frozen=True, slots=True)
class KeyCheck:
    """The result of one check of a key: at most one fixed error code, the
    gateways of the key, the result per bound gateway and the fingerprint of
    the checked key (``key_fingerprint``) and, for a check held back by a
    pause, the wall time it ends (``retry_at``, RV-OA-4b K-5). Never the
    key."""

    error: str | None
    gateways: tuple[GatewayEntry, ...] = field(default=(), repr=False)
    results: Mapping[str, ListResult] = field(
        default_factory=lambda: MappingProxyType({}), repr=False
    )
    fingerprint: str = field(default="", repr=False)
    retry_at: float | None = field(default=None, repr=False)

    @property
    def offered(self) -> tuple[GatewayEntry, ...]:
        """The gateways of the key the Open Web API serves."""
        return tuple(gateway for gateway in self.gateways if gateway.offered)

    @property
    def missing(self) -> tuple[str, ...]:
        """The bound gateways the key does not serve (to be named and
        confirmed before the key is saved)."""
        return tuple(
            sorted(
                gateway
                for gateway, result in self.results.items()
                if result is not ListResult.LISTED
            )
        )


class KeyEntryError(ValueError):
    """The text is no key; ``code`` is the fixed field error, the text of the
    exception never holds the key."""

    def __init__(self, code: str) -> None:
        self.code = code
        super().__init__(f"The key was not taken ({code})")


def key_schema(with_validity: bool, *, validity: str | None = None) -> vol.Schema:
    """The form of the key (Plan 6.3): the key never filled in, the validity
    without a silent default; a validity already given stays."""
    fields: dict[vol.Marker, Any] = {
        vol.Required(KEY_FIELD): TextSelector(
            TextSelectorConfig(type=TextSelectorType.PASSWORD)
        )
    }
    if with_validity:
        marker = (
            vol.Required(VALIDITY_FIELD, description={"suggested_value": validity})
            if validity in VALIDITY_CHOICES
            else vol.Required(VALIDITY_FIELD)
        )
        fields[marker] = SelectSelector(
            SelectSelectorConfig(
                options=list(VALIDITY_CHOICES),
                translation_key=VALIDITY_FIELD,
                mode=SelectSelectorMode.LIST,
            )
        )
    return vol.Schema(fields)


def entered_key(raw: object) -> str:
    """The key as it was pasted, cleaned; ``KeyEntryError`` with the field
    error otherwise (nothing is sent, the key is never echoed)."""
    try:
        return normalize_key(raw)
    except KeyFormatError as error:
        if error.reason == "invalid_characters":
            raise KeyEntryError(KEY_INVALID_CHARS) from None
        raise KeyEntryError(INVALID_KEY) from None


def evaluate(
    entries: tuple[GatewayEntry, ...], bound: Collection[str], fingerprint: str = ""
) -> KeyCheck:
    """What a list of the key means: for a new access a gateway the Open Web
    API serves; for a stored access at least one bound gateway in the list
    (the missing ones are confirmed later)."""
    by_id = {entry.gateway_id: entry for entry in entries}
    results: dict[str, ListResult] = {}
    for gateway_id in bound:
        entry = by_id.get(gateway_id)
        results[gateway_id] = (
            ListResult.NOT_LISTED
            if entry is None
            else ListResult.LISTED
            if entry.offered
            else ListResult.NOT_SERVED
        )
    error: str | None = None
    if results and ListResult.LISTED not in results.values():
        error = GATEWAY_NOT_IN_ACCOUNT
    elif not results and not any(entry.offered for entry in entries):
        error = NO_SUPPORTED_GATEWAY
    return KeyCheck(error, entries, MappingProxyType(results), fingerprint)


async def check_key(
    hass: HomeAssistant,
    key: str,
    *,
    bound: Collection[str] = (),
    access: tuple[str, str] | None = None,
) -> KeyCheck:
    """Check a key with one ``GET /gateways`` (Plan 6.3, M-30): never a
    request to a gateway. ``access`` is (entry, access) of a stored access,
    ``bound`` the gateways of its bindings; a new access has neither."""
    try:
        text = entered_key(key)
    except KeyEntryError as error:
        return KeyCheck(error.code)
    catalogs = await async_web_catalogs(hass)
    if access is None:
        gate, scope = await new_key_gate(hass), NEW_KEY_SCOPE
    else:
        gate, scope = await async_open_web_api_gate(hass), access_scope(*access)
    client = await _key_client(
        hass,
        text,
        gate,
        catalogs,
        request_guard=gate.require_ticket,
        page_parameter=GATEWAY_LIST_PAGE_PARAMETER,
    )

    async def pages(ticket: PageTicket) -> tuple[GatewayEntry, ...]:
        return await client.list_gateways(ticket=ticket)

    # Each page of the list with its own ticket (RV-OA-4a K-6).
    platform = PlatformGate(gate, scope, fetch_pages=pages)
    try:
        entries = await platform.get(fresh=True, purpose=Purpose.PROBE_USER)
    except ApiKeyRejected:
        _new_key_refused(hass, access)
        return KeyCheck(INVALID_KEY)
    except RateLimited, RequestDeferred:
        # Held back without a request (spacing, pause) or refused with 429:
        # the end of a pause, if any, for "try again after".
        return KeyCheck(RATE_LIMITED, retry_at=gate.paused_until(scope))
    except ResourceForbidden:
        # A key of another account: 403 or an empty list (phase 0).
        entries = ()
    except PointTError as error:
        if isinstance(error, PathNotOffered):
            # F-59 (b): the list of the key answered 404.
            _new_key_refused(hass, access)
        _LOGGER.debug("The key check got no answer (%s)", type(error).__name__)
        # RV-OA-UX1 KL-7: a pause of the gate comes only with a 429, which
        # ends above as RateLimited, and a check held by a pause raises
        # RequestDeferred before it sends; the second half of the condition
        # only keeps a pause another check started meanwhile.
        if access is None and gate.paused_until(scope) is None:
            # A list without an answer (an outage, a 5xx, no connection)
            # leaves no spacing behind: the next check once the platform
            # answers again goes out (OA-MOD4-S06). A pause stays held, and
            # so does the spacing after NO_ANSWER_LIMIT checks without an
            # answer in NO_ANSWER_WINDOW (RV-OA-UX1 W-4).
            unanswered = _note_no_answer(hass, gate)
            if unanswered < NO_ANSWER_LIMIT:
                forget_new_key_gate(hass)
        return KeyCheck(CANNOT_CONNECT)
    return evaluate(entries, bound, key_fingerprint(text))


def _new_key_refused(hass: HomeAssistant, access: tuple[str, str] | None) -> None:
    """F-59 (b): the list of a new key of a stored access answered 401 or
    404: the running provider of the access decides whether the Open Web
    API counts as ended (it needs the stored key refused for long enough)."""
    if access is None:
        return
    from .managed_entry import ManagedEntry

    entry_id, connection_id = access
    owner = runtime_of(hass.config_entries.async_get_entry(entry_id))
    if not isinstance(owner, ManagedEntry):
        return
    driver = owner.connections.connection_driver(connection_id)
    if isinstance(driver, OpenWebApiConnection) and driver.provider is not None:
        driver.provider.note_new_key_refused()


def _note_no_answer(hass: HomeAssistant, gate: RequestGate) -> int:
    """Note a check of a new key without an answer; the number of such
    checks within the last NO_ANSWER_WINDOW seconds, this one included, on
    the steady clock of the gate (the clock of its spacing, RV-OA-UX2 W-3)."""
    now = gate.steady_time()
    seen = cast(list[float], hass.data.get(NO_ANSWERS, []))
    recent = [moment for moment in seen if 0 <= now - moment < NO_ANSWER_WINDOW]
    recent.append(now)
    hass.data[NO_ANSWERS] = recent
    return len(recent)


async def _key_client(
    hass: HomeAssistant,
    text: str,
    gate: RequestGate,
    catalogs: Any,
    *,
    request_guard: Any,
    page_parameter: str | None = None,
) -> OpenWebApiClient:
    """The client of a key check (OA-7 K6: one place for check_key and
    check_plant): the key, the positive list and the gate's listener."""
    integration = await async_get_integration(hass, DOMAIN)
    extra: dict[str, Any] = {}
    if page_parameter is not None:
        extra["page_parameter"] = page_parameter
    return OpenWebApiClient(
        async_get_clientsession(hass),
        SecretValue(text),
        allowed=gate_allowed(catalogs),
        user_agent=user_agent(str(integration.version or "")),
        base_url=OPEN_WEB_API_BASE_URL,
        header_listener=gate.observe,
        request_guard=request_guard,
        **extra,
    )


def forget_new_key_gate(hass: HomeAssistant) -> None:
    """Drop the gate of new keys; the next check builds a fresh one."""
    hass.data.pop(NEW_KEY_GATE, None)


async def new_key_gate(hass: HomeAssistant) -> RequestGate:
    """The gate of new keys (RV-OA-4b W-1): one per run of Home Assistant in
    ``hass.data``, without the store, so that its spacing and its pauses
    hold every check of a new key, also the next one at once. It is not
    removed when an entry unloads: it belongs to no entry (a new key has
    none yet), holds no task or timer, only the times of its scope, and a
    pause after a 429 has to outlast the reload of an entry; a restart of
    Home Assistant starts it anew."""
    gate = hass.data.get(NEW_KEY_GATE)
    if gate is None:
        built = await async_new_key_gate(hass)
        gate = hass.data.setdefault(NEW_KEY_GATE, built)
    return cast(RequestGate, gate)


async def check_plant(
    hass: HomeAssistant,
    key: str,
    gateway_id: str,
    stored: frozenset[str] | None,
    *,
    access: tuple[str, str] | None = None,
) -> str:
    """G2 of the join of a plant (Plan 4.5 step 3): one read of
    ``/system/basicInfo`` of its gateway, alone (inside a bulk query it
    answers 403) and with the purpose ``probe_user``, on the gate of a new
    key, and the comparison of its modules with the fingerprint stored for
    the plant (gateway_exchange.compare_modules). MATCH and UNKNOWN (no
    stored fingerprint, no usable module in the answer) join like the app;
    NO_MATCH is another system. A refused or unanswered read raises
    ``ConfigurationError`` with the fixed code of the key check; nothing
    is stored. A new key reads on the one gate of new keys (AENDERUNGEN 0f
    no. 17), a stored access (``access``: entry, access) on the gate of the
    stored accesses. UNKNOWN for want of a module in the answer although a
    fingerprint is stored is noted for the diagnostics (``MODULE_NOTES``)."""
    text = entered_key(key)
    catalogs = await async_web_catalogs(hass)
    if access is None:
        gate = await new_key_gate(hass)
    else:
        gate = await async_open_web_api_gate(hass)
    client = await _key_client(
        hass, text, gate, catalogs, request_guard=gate.require_ticket
    )
    try:
        async with gate.admit(gateway_id, BASIC_INFO_PATH, "GET", Purpose.PROBE_USER):
            resource = await client.get_resource(gateway_id, BASIC_INFO_PATH)
    except RateLimited, RequestDeferred:
        raise ConfigurationError(RATE_LIMITED) from None
    except ApiKeyRejected:
        raise ConfigurationError(INVALID_KEY) from None
    except PointTError as error:
        _LOGGER.debug("The module check got no answer (%s)", type(error).__name__)
        raise ConfigurationError(CANNOT_CONNECT) from None
    observed = module_fingerprint(resource.values)
    evidence = compare_modules(stored, observed)
    notes = cast(MutableMapping[str, str], hass.data.setdefault(MODULE_NOTES, {}))
    if stored and not observed:
        notes[gateway_id] = NO_USABLE_MODULES
    else:
        notes.pop(gateway_id, None)
    if evidence is ModuleEvidence.NO_MATCH:
        return MODULES_NO_MATCH
    return MODULES_MATCH if evidence is ModuleEvidence.MATCH else MODULES_UNKNOWN


def bound_gateways(
    snapshot: ConfigurationSnapshot, connection_id: str
) -> dict[str, str]:
    """Binding -> gateway of every binding of an access."""
    found: dict[str, str] = {}
    for key, binding in snapshot.bindings.items():
        if binding.connection_id != connection_id:
            continue
        locator = binding.to_data().get("locator")
        value = locator.get("value") if isinstance(locator, dict) else None
        if isinstance(value, str):
            found[key] = value
    return found


def key_expiry(validity: str, today: date) -> str | None:
    """The stored expiry date of a key entered today (None: never)."""
    if validity == NEVER:
        return None
    days = ASSUMED_DAYS if validity == UNKNOWN else VALIDITY_DAYS[validity]
    return (today + timedelta(days=days)).isoformat()


def reminder_days(validity: object) -> int | None:
    """How many days before the stored expiry the reminder comes: 30, 14 for
    a validity of at most 90 days, 3 for 7 days; None for a key that never
    expires. "Don't know" (UNKNOWN) counts as ASSUMED_DAYS (90), so 14; a
    stored validity the form never offers: 30."""
    if validity == NEVER:
        return None
    days = ASSUMED_DAYS if validity == UNKNOWN else VALIDITY_DAYS.get(str(validity))
    if days is None:
        return 30
    if days <= 7:
        return 3
    return 14 if days <= 90 else 30


def key_created(settings: Mapping[str, object]) -> date | None:
    """The day a stored key was made: its stored expiry minus its stored
    validity ("don't know" or none stored: ASSUMED_DAYS, as the expiry was
    counted); None without a stored expiry."""
    expiry = settings.get("key_expiry")
    validity = settings.get(VALIDITY_FIELD)
    days = (
        ASSUMED_DAYS
        if validity in (None, UNKNOWN)
        else VALIDITY_DAYS.get(str(validity))
    )
    if not isinstance(expiry, str) or days is None:
        return None
    try:
        return date.fromisoformat(expiry) - timedelta(days=days)
    except ValueError:
        return None


def changed_expiry(
    settings: Mapping[str, object], validity: str, expires: date | None
) -> str | None:
    """The expiry date after "Only change the validity" (Plan 6.5, RV-OA-UX2
    W-1): None for a key without expiry; the date of the portal's "Expires"
    when given; else counted from the day the key was made, never from
    today. Neither known: KeyEntryError(EXPIRES_REQUIRED)."""
    if validity == NEVER:
        return None
    if expires is not None:
        return expires.isoformat()
    created = key_created(settings)
    if created is None:
        raise KeyEntryError(EXPIRES_REQUIRED)
    days = ASSUMED_DAYS if validity == UNKNOWN else VALIDITY_DAYS[validity]
    return (created + timedelta(days=days)).isoformat()


def reminder_due(settings: Mapping[str, object], today: date) -> bool:
    """Whether the reminder of an access is due, from its stored options
    (``key_expiry``, ``key_validity``); worked out again from the date each
    time, never stored. Without a readable date there is none."""
    expiry = settings.get("key_expiry")
    lead = reminder_days(settings.get(VALIDITY_FIELD))
    if not isinstance(expiry, str) or lead is None:
        return False
    try:
        end = date.fromisoformat(expiry)
    except ValueError:
        return False
    return today >= end - timedelta(days=lead)


async def apply_key(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    edit: ConnectionEdit,
    key: str,
    *,
    validity: str,
    check: KeyCheck,
    confirmed: Collection[str] = (),
    today: date | None = None,
) -> ConfigurationSnapshot:
    """Save a checked key with the command ``replace_key`` (Plan 6.3): one
    save under the lock of the entry. Refused with ``ConfigurationError``
    before anything is stored: an error of the check, a check of another key
    (``configuration_changed``), no switched-on bound
    gateway visible (``reauth_wrong_account``), a missing gateway not in
    ``confirmed``. Missing gateways rest and are named in the note
    ``cloud_targets_not_found_``; the store of the request gate forgets what
    it kept for the access."""
    if check.error is not None:
        raise ConfigurationError(check.error)
    if validity not in VALIDITY_CHOICES:
        raise ConfigurationError(INVALID_VALIDITY)
    try:
        text = entered_key(key)
    except KeyEntryError as error:
        raise ConfigurationError(error.code) from None
    if check.fingerprint != key_fingerprint(text):
        # RV-OA-4b K-3: the check belongs to another key (a new entry).
        raise ConfigurationError("configuration_changed")
    management = ConfigurationManagement(hass, entry)
    store = gate_store(hass)
    await store.async_initialize()
    async with entry_lock(hass, entry.entry_id):
        if management.edit(edit.connection_id) != edit:
            raise ConfigurationError("configuration_changed")
        before = management.current()
        bound = bound_gateways(before, edit.connection_id)
        options = section(before.to_options(), "bindings")
        enabled = {binding for binding in bound if options[binding]["enabled"]}
        candidates = enabled or set(bound)
        visible = {
            binding
            for binding, gateway in bound.items()
            if check.results.get(gateway) is ListResult.LISTED
        }
        if bound and not visible & candidates:
            raise ConfigurationError(WRONG_ACCOUNT)
        missing = enabled - visible
        if {bound[binding] for binding in missing} - set(confirmed):
            raise ConfigurationError(MISSING_NOT_CONFIRMED)
        snapshot = management.replace_key(
            edit,
            text,
            key_expiry=key_expiry(validity, today or dt_util.now().date()),
            key_validity=validity,
        )
        store.drop_access(entry.entry_id, edit.connection_id)
        set_not_found_issue(hass, entry, snapshot, edit.connection_id, missing)
    return snapshot
