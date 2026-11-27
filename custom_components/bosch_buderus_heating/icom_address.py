"""Find an iCom gateway in the home network and follow it to a new address.

The gateway's announcement name is not known, so every web device that
announces itself (``_http._tcp`` over mDNS) is a candidate, but only when it
is needed: in the setup when no address is entered, and while a running
access is paused because its gateway does not answer. Each candidate gets
one request without any data (``GET /gateway/uuid``); only a device that
answers that this path is missing or refused gets up to three more, for the
paths every iCom gateway answers (a gateway without its own ID path). A
candidate counts only when an answer decrypts with the access's passwords,
which never leave Home Assistant. A candidate whose own ID contradicts the
stored one is not taken.

A running access never changes its address by itself: a found address is
offered as a repair, and saved only after the owner confirms it and the
gateway is proved there once more. The repair disappears when the access
reaches its gateway again. Like the K40 address check: at most eight checks
in ten minutes and each address at most once in five minutes; findings are
kept in memory only. The diagnostics hold counts and the masked form of the
name of the gateway that was found (length and kinds of characters only).
No entry in the manifest: Home Assistant starts no setup for web devices.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field
from time import monotonic
from typing import TYPE_CHECKING, Any, Final, cast

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import DOMAIN
from .icom_access import (
    IDENTITY_UNVERIFIED,
    IDENTITY_VALUES,
    comparable_id,
    gateway_ids_match,
)
from .icom_client import PATH_FAILURES, PATH_PROBLEMS, IcomClient, IcomError
from .icom_identity import PROOF_PATHS
from .icom_plan import UUID_PATH

if TYPE_CHECKING:
    from .icom_source import IcomSource

_LOGGER = logging.getLogger(__name__)
SERVICE_TYPE: Final = "_http._tcp.local."
BROWSE_SECONDS: Final = 3.0
# The names found are resolved to addresses for at most this long.
RESOLVE_SECONDS: Final = 10.0
# A search checks candidates for at most this long; the rest is left out.
SEARCH_SECONDS: Final = 60.0
MAX_CANDIDATES: Final = 32
CHECK_INTERVAL: Final = 300.0
MAX_CHECKS: Final = 8
CHECK_WINDOW: Final = 600.0
ISSUE_PREFIX: Final = "p16_icom_address_moved_"
_STATE: Final = f"{DOMAIN}.p16_icom_address"


@dataclass(frozen=True, slots=True)
class Candidate:
    """A web device of the home network: its address and announced name."""

    host: str = field(repr=False)
    port: int = field(repr=False)
    name: str = field(repr=False, default="")


@dataclass(frozen=True, slots=True)
class Found:
    host: str = field(repr=False)
    port: int = field(repr=False)
    name: str = field(repr=False, default="")


@dataclass(slots=True)
class _State:
    """Per Home Assistant: the checks, the counts and the offered addresses."""

    checks: list[float] = field(default_factory=list)
    recent: dict[str, float] = field(default_factory=dict)
    offers: dict[str, tuple[str, str, str, int]] = field(default_factory=dict)
    counts: dict[str, int] = field(
        default_factory=lambda: {
            "searches": 0,
            "candidates": 0,
            "checked": 0,
            "hits": 0,
        }
    )
    pattern: dict[str, object] | None = None

    def admit(self, host: str, now: float) -> bool:
        self.checks = [item for item in self.checks if now - item < CHECK_WINDOW]
        last = self.recent.get(host)
        if len(self.checks) >= MAX_CHECKS or (
            last is not None and now - last < CHECK_INTERVAL
        ):
            return False
        self.checks.append(now)
        self.recent[host] = now
        return True


def _state(hass: HomeAssistant) -> _State:
    return cast(_State, hass.data.setdefault(_STATE, _State()))


def masked(name: str) -> dict[str, object]:
    """The form of a name without any of its characters."""
    label = name.split(".", 1)[0]
    return {
        "length": len(label),
        "letters": any(character.isalpha() for character in label),
        "digits": any(character.isdigit() for character in label),
        "others": any(not character.isalnum() for character in label),
    }


def diagnostics(hass: HomeAssistant) -> dict[str, object]:
    state = hass.data.get(_STATE)
    if not isinstance(state, _State):
        return {"searches": 0, "candidates": 0, "checked": 0, "hits": 0}
    return {**state.counts, "found_name": state.pattern, "offers": len(state.offers)}


async def browse_http(
    hass: HomeAssistant, seconds: float = BROWSE_SECONDS
) -> list[Candidate]:
    """The web devices announced in the home network within a short time.

    A failure of the home network's mDNS ends the browsing with what was
    found until then (often nothing); it never fails the caller.
    """
    if "zeroconf" not in hass.config.components:
        # Only Home Assistant's own mDNS, never one started for this search.
        return []
    from homeassistant.components import zeroconf
    from zeroconf import ServiceStateChange
    from zeroconf.asyncio import AsyncServiceBrowser, AsyncServiceInfo

    names: list[str] = []
    found: list[Candidate] = []

    def changed(zeroconf: Any, service_type: str, name: str, state_change: Any) -> None:
        if state_change is ServiceStateChange.Added and len(names) < MAX_CANDIDATES:
            names.append(name)

    try:
        instance = await zeroconf.async_get_async_instance(hass)
        browser = AsyncServiceBrowser(
            instance.zeroconf, SERVICE_TYPE, handlers=[changed]
        )
        try:
            await asyncio.sleep(seconds)
        finally:
            await browser.async_cancel()
        resolve_until = monotonic() + RESOLVE_SECONDS
        for name in names:
            if monotonic() >= resolve_until:
                break
            info = AsyncServiceInfo(SERVICE_TYPE, name)
            try:
                if not await info.async_request(instance.zeroconf, 1000):
                    continue
                addresses = info.parsed_addresses()
            except Exception as error:  # one name only
                _LOGGER.debug(
                    "A web device of the home network could not be resolved (%s)",
                    type(error).__name__,
                )
                continue
            for address in addresses:
                if ":" not in address:  # IPv4 only, like the setup
                    found.append(Candidate(address, info.port or 80, name))
                    break
    except Exception as error:  # the search only helps
        _LOGGER.debug(
            "The home network could not be browsed for web devices (%s)",
            type(error).__name__,
        )
    return found


async def _prove(
    session: aiohttp.ClientSession, candidate: Candidate, key: bytes
) -> tuple[bool, object]:
    """Requests without data; whether an answer decrypts, and the own ID.

    First the gateway's own ID. A device without that path (it is missing or
    refused) is asked for the paths every iCom gateway answers, like the
    setup does for such a gateway; the first answer that decrypts ends the
    look, without an ID to compare.
    """
    client = IcomClient(session, candidate.host, key, port=candidate.port)
    try:
        reply = await client.get(UUID_PATH)
    except IcomError as error:
        if error.problem not in PATH_PROBLEMS:
            return False, None
    else:
        return True, reply.document.get("value")
    for path in PROOF_PATHS:
        try:
            await client.get(path)
        except IcomError as error:
            if error.problem in PATH_PROBLEMS or error.problem in PATH_FAILURES:
                continue
            return False, None
        return True, None
    return False, None


async def search(
    hass: HomeAssistant,
    key: bytes,
    *,
    expected: str | None = None,
    exclude: Iterable[tuple[str, int]] = (),
    limited: bool = True,
) -> list[Found]:
    """The candidates whose answer decrypts with the key.

    ``expected``: a stored own ID; a candidate that reports another usable ID
    is not taken. ``limited``: the checks of a running access are bounded.
    """
    state = _state(hass)
    state.counts["searches"] += 1
    deadline = monotonic() + SEARCH_SECONDS
    candidates = await browse_http(hass)
    state.counts["candidates"] += len(candidates)
    session = async_get_clientsession(hass)
    skipped = set(exclude)
    found: list[Found] = []
    now = monotonic()
    for candidate in candidates:
        if monotonic() >= deadline:
            # A long search ends; what was found so far counts.
            _LOGGER.debug("The search for the iCom gateway reached its time limit")
            break
        if (candidate.host, candidate.port) in skipped:
            continue
        if limited and not state.admit(candidate.host, now):
            continue
        state.counts["checked"] += 1
        decrypted, reported = await _prove(session, candidate, key)
        if not decrypted:
            continue
        if (
            expected is not None
            and comparable_id(reported) is not None
            and not gateway_ids_match(reported, expected)
        ):
            continue
        state.counts["hits"] += 1
        state.pattern = masked(candidate.name)
        found.append(Found(candidate.host, candidate.port, candidate.name))
    return found


async def setup_search(
    hass: HomeAssistant,
    gateway_password: str,
    private_password: str,
    *,
    expected: str | None = None,
) -> Found:
    """The setup's search when no address was entered: exactly one gateway.

    Raises IcomSetupError: ``p16_icom_not_found`` without a match, and
    ``p16_icom_several_found`` (with the addresses) for more than one.
    """
    from .icom_crypto import IcomCryptoError, derive_key
    from .icom_setup import IcomSetupError

    try:
        key = derive_key(gateway_password, private_password)
    except IcomCryptoError as error:
        raise IcomSetupError(str(error)) from None
    found = await search(hass, key, expected=expected, limited=False)
    if not found:
        raise IcomSetupError("p16_icom_not_found")
    if len(found) > 1:
        several = IcomSetupError("p16_icom_several_found")
        several.found = ", ".join(  # type: ignore[attr-defined]
            address(item.host, item.port) for item in found
        )
        raise several
    return found[0]


def address(host: str, port: int) -> str:
    """An address as the owner enters it: the port only when it is not 80."""
    return host if port == 80 else f"{host}:{port}"


def issue_id(entry_id: str, connection_id: str) -> str:
    return f"{ISSUE_PREFIX}{entry_id}_{connection_id}"


async def follow(source: IcomSource) -> None:
    """A paused access looks for its gateway at another address (once)."""
    access, context = source.access, source.context
    if access is None or context is None:
        return
    hass = source.connection.factory.hass
    entry = source.connection.factory.entry
    expected = (
        None
        if access.identity_method in (IDENTITY_VALUES, IDENTITY_UNVERIFIED)
        else access.local_id
    )
    try:
        found = await search(
            hass, access.key, expected=expected, exclude=((access.host, access.port),)
        )
    except Exception as error:  # a search never disturbs the access
        _LOGGER.debug(
            "The search for the iCom gateway failed (%s)", type(error).__name__
        )
        return
    if len(found) != 1 or not source.current():
        return
    identifier = issue_id(entry.entry_id, source.connection.identifier)
    _state(hass).offers[identifier] = (
        entry.entry_id,
        source.connection.identifier,
        found[0].host,
        found[0].port,
    )
    ir.async_create_issue(
        hass,
        DOMAIN,
        identifier,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key="p16_icom_address_moved",
        translation_placeholders={"address": address(found[0].host, found[0].port)},
        data={
            "entry_id": entry.entry_id,
            "connection_id": source.connection.identifier,
        },
    )


def withdraw(hass: HomeAssistant, entry_id: str, connection_id: str) -> None:
    """The access reaches its gateway again: no address is offered."""
    identifier = issue_id(entry_id, connection_id)
    state = hass.data.get(_STATE)
    if isinstance(state, _State):
        state.offers.pop(identifier, None)
    ir.async_delete_issue(hass, DOMAIN, identifier)


def offered(hass: HomeAssistant, identifier: str) -> tuple[str, str, str, int] | None:
    state = hass.data.get(_STATE)
    return state.offers.get(identifier) if isinstance(state, _State) else None


async def apply(hass: HomeAssistant, identifier: str) -> str:
    """Prove the gateway at the offered address once more, then save it."""
    from .configuration import ConfigurationError
    from .configuration_management import ConfigurationManagement
    from .icom_access import IcomAccessError, load_icom_access

    item = offered(hass, identifier)
    if item is None:
        return "p16_icom_address_expired"
    entry_id, connection_id, host, port = item
    entry = hass.config_entries.async_get_entry(entry_id)
    if entry is None:
        return "p16_icom_address_expired"
    management = ConfigurationManagement(hass, entry)
    try:
        edit = management.edit(connection_id)
        record = management.current().connections[connection_id].to_data()
        access = load_icom_access(record)
    except KeyError, IcomAccessError, Exception:
        return "p16_icom_address_expired"
    expected = (
        None
        if access.identity_method in (IDENTITY_VALUES, IDENTITY_UNVERIFIED)
        else access.local_id
    )
    decrypted, reported = await _prove(
        async_get_clientsession(hass), Candidate(host, port), access.key
    )
    if not decrypted or (
        expected is not None
        and comparable_id(reported) is not None
        and not gateway_ids_match(reported, expected)
    ):
        return "p16_icom_address_not_proved"
    try:
        management.set_icom_host(edit, host, port)
    except ConfigurationError:
        # The access or the system changed while the gateway was proved
        # again (another dialog, the access switched off): nothing is saved.
        return "configuration_changed"
    withdraw(hass, entry_id, connection_id)
    return "applied"
