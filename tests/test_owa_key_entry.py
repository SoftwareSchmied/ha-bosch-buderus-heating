"""OA-4b: the key of an Open Web API access (open_web_api_key_entry.py): the
form, the cleaning of a pasted key, the check with one GET /gateways against
the simulated Open Web API (tests/helpers/open_web_api_server.py, values
synthetic, real HTTP on 127.0.0.1), the save through the command
``replace_key`` with its tolerance and its lock, the reminder and the resting
access. Nothing reaches the Open Web API, the manufacturer cloud or a
heating; no real key is used.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from copy import deepcopy
from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
import voluptuous as vol
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.selector import SelectSelector, TextSelector
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import open_web_api_key_entry as entry_key
from custom_components.bosch_buderus_heating.access_commands import plan_replace_key
from custom_components.bosch_buderus_heating.cloud_options_flow import CloudOptionsFlow
from custom_components.bosch_buderus_heating.configuration import (
    ConfigurationError,
    load_configuration,
)
from custom_components.bosch_buderus_heating.configuration_management import (
    TARGETS_NOT_FOUND_PREFIX,
    ConfigurationManagement,
)
from custom_components.bosch_buderus_heating.connection_flow import (
    ConnectionOptionsFlow,
)
from custom_components.bosch_buderus_heating.connection_runtime import ConnectionPhase
from custom_components.bosch_buderus_heating.connection_status import access_status
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.entry_locks import entry_lock
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    GATE,
    access_scope,
)
from custom_components.bosch_buderus_heating.open_web_api.key_format import (
    KeyFormatError,
    normalize_key,
)
from custom_components.bosch_buderus_heating.open_web_api_key_entry import (
    CANNOT_CONNECT,
    GATEWAY_NOT_IN_ACCOUNT,
    INVALID_KEY,
    KEY_INVALID_CHARS,
    MISSING_NOT_CONFIRMED,
    NO_SUPPORTED_GATEWAY,
    RATE_LIMITED,
    WRONG_ACCOUNT,
    KeyCheck,
    KeyEntryError,
    ListResult,
    apply_key,
    check_key,
    entered_key,
    key_expiry,
    key_fingerprint,
    key_schema,
    reminder_days,
    reminder_due,
)
from custom_components.bosch_buderus_heating.request_gate import Purpose
from custom_components.bosch_buderus_heating.request_gate_store import gate_store
from custom_components.bosch_buderus_heating.save_rules import SAVE_RULE_CODES
from custom_components.bosch_buderus_heating.storage_compat import KNOWN_MAX_MINOR
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.open_web_api_server import (
    BASIC_INFO,
    DEFAULT_KEY,
    GATEWAYS,
    SimulatedOpenWebApi,
    default_gateway,
)
from tests.models.configuration_model import KEY as STORED_KEY
from tests.models.configuration_model import WEB, stored_entry
from tests.test_managed_connections import choose_connection

pytestmark = pytest.mark.usefixtures("socket_enabled")

SECOND = "100000002"
OTHER = "100000003"
NBSP, ZERO_WIDTH, BOM = chr(0xA0), chr(0x200B), chr(0xFEFF)


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


@pytest.fixture
def wired(open_web_api: SimulatedOpenWebApi, session: aiohttp.ClientSession):
    """check_key talks to the simulator with a session of its own."""
    with (
        patch.object(entry_key, "OPEN_WEB_API_BASE_URL", open_web_api.base_url),
        patch.object(entry_key, "async_get_clientsession", lambda hass: session),
    ):
        yield open_web_api


def _gateway_of(data: dict[str, Any]) -> str:
    return str(data["bindings"][WEB]["locator"]["value"])


def _add(hass, data: dict[str, Any], options: dict[str, Any]) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Heating",
        version=4,
        minor_version=KNOWN_MAX_MINOR,
        data=data,
        options=options,
    )
    entry.add_to_hass(hass)
    return entry


def _entry(hass, shape: str = "O") -> MockConfigEntry:
    return _add(hass, *stored_entry(shape))


def _two_plants(hass, *, second_enabled: bool = True) -> MockConfigEntry:
    """An O entry whose access binds two plants on two gateways."""
    data, options = stored_entry("O")
    target = data["bindings"][WEB]["target_id"]
    plant = deepcopy(data["targets"][target])
    plant["identities"] = [
        {"namespace": "pointt_gateway", "value": SECOND, "evidence": "synthetic"}
    ]
    plant.pop("legacy_identity", None)
    data["targets"]["plant-two"] = plant
    data["bindings"]["web-two"] = {
        **deepcopy(data["bindings"][WEB]),
        "target_id": "plant-two",
        "locator": {"namespace": "pointt_gateway", "value": SECOND},
    }
    options["targets"]["plant-two"] = {
        **deepcopy(options["targets"][target]),
        "read_order": ["web-two"],
    }
    options["bindings"]["web-two"] = {"enabled": second_enabled}
    load_configuration("owner", data, options, minor_version=KNOWN_MAX_MINOR)
    return _add(hass, data, options)


def _listed(
    *gateways: str, missing: tuple[str, ...] = (), key: str = DEFAULT_KEY
) -> KeyCheck:
    results = {gateway: ListResult.LISTED for gateway in gateways}
    results.update({gateway: ListResult.NOT_LISTED for gateway in missing})
    return KeyCheck(None, (), results, key_fingerprint(key))


def _not_found(hass) -> list[ir.IssueEntry]:
    return [
        issue
        for (domain, issue_id), issue in ir.async_get(hass).issues.items()
        if domain == DOMAIN and issue_id.startswith(TARGETS_NOT_FOUND_PREFIX)
    ]


# ------------------------------------------------------------ the form
def test_oa_u31_a_pasted_key_is_cleaned_or_refused_without_echo() -> None:
    """OA-U-31: spaces around a key, a no-break space and zero-width
    characters go; a line break, a tab or another control character is the
    fixed field error, and no error text holds the key."""
    key = "owa-test-key-0a1b2c"

    def cleaned(text: str) -> str:
        try:
            return normalize_key(text)
        except KeyFormatError as error:
            return f"refused: {error.reason}"

    for pasted in (
        f"  {key} ",
        f"{NBSP}{key}{NBSP}",
        f"{ZERO_WIDTH}{key}{BOM}",
        f"owa-test{ZERO_WIDTH}-key-0a1b2c",
        f"owa-test-key{NBSP}-0a1b2c",
    ):
        assert cleaned(pasted) == key
        assert entered_key(pasted) == key
    for broken in (
        f"{key}\n",
        f"{key}\r\n",
        "owa-test\n-key",
        f"{key}\t",
        f"{key}\x00",
        f"{key}\x7f",
        f"{key}\x85",
        "owa-test-k" + chr(0xE4) + "y",
        "owa test key",
    ):
        with pytest.raises(KeyFormatError) as caught:
            normalize_key(broken)
        assert caught.value.reason == "invalid_characters"
        with pytest.raises(KeyEntryError) as entered:
            entered_key(broken)
        assert entered.value.code == KEY_INVALID_CHARS
        assert key not in str(entered.value) and key not in repr(entered.value)
    for empty in ("", "   ", NBSP + ZERO_WIDTH):
        with pytest.raises(KeyEntryError) as caught_empty:
            entered_key(empty)
        assert caught_empty.value.code == INVALID_KEY
    with pytest.raises(KeyEntryError) as caught_long:
        entered_key("k" * 300)
    assert caught_long.value.code == INVALID_KEY


def test_oa_4b_s01_the_form_never_fills_in_the_key() -> None:
    """OA-4b-S01 (AK-25, Plan 6.3): the key is a required password field
    without a default or a suggested value, also when the form is shown
    again after an error; the validity is required, offers exactly the
    choices of the portal plus "don't know" and has no silent default; a
    validity already given stays."""
    plain = key_schema(False)
    assert [str(marker) for marker in plain.schema] == ["api_key"]
    for validity in (None, "365", "bogus"):
        schema = key_schema(True, validity=validity)
        markers = {str(marker): marker for marker in schema.schema}
        assert list(markers) == ["api_key", "key_validity"]
        key_marker = markers["api_key"]
        assert isinstance(key_marker, vol.Required)
        assert key_marker.default is vol.UNDEFINED
        assert not (key_marker.description or {}).get("suggested_value")
        selector = schema.schema[key_marker]
        assert isinstance(selector, TextSelector)
        assert selector.config["type"] == "password"
        validity_marker = markers["key_validity"]
        assert isinstance(validity_marker, vol.Required)
        assert validity_marker.default is vol.UNDEFINED
        choice = schema.schema[validity_marker]
        assert isinstance(choice, SelectSelector)
        assert choice.config["options"] == [
            "7",
            "30",
            "90",
            "180",
            "365",
            "never",
            "unknown",
        ]
        suggested = (validity_marker.description or {}).get("suggested_value")
        assert suggested == (validity if validity == "365" else None)
        with pytest.raises(vol.Invalid):
            schema({"api_key": "owa-test-key-x"})


# ------------------------------------------------------------ the check
async def test_oa_4b_s02_a_new_key_is_checked_with_one_list_only(
    hass, enable_custom_integrations, wired: SimulatedOpenWebApi
) -> None:
    """OA-4b-S02 (M-30): a new key is checked with exactly one GET /gateways
    on a gate of its own (the gate of the stored accesses is not built),
    never with a request to a gateway; the result lists the gateways the
    Open Web API serves and holds no key."""
    sim = wired
    check = await check_key(hass, f" {DEFAULT_KEY}{NBSP}")
    assert check.error is None
    assert [entry.gateway_id for entry in check.offered] == [sim.gateway.gateway_id]
    assert [entry.path for entry in sim.journal] == [GATEWAYS]
    assert sim.count(BASIC_INFO) == 0 and sim.counted() == 0
    assert GATE not in hass.data
    assert DEFAULT_KEY not in repr(check)
    # RV-OA-4b K-3: the check is bound to the cleaned key, not shown.
    assert check.fingerprint == key_fingerprint(DEFAULT_KEY)
    assert DEFAULT_KEY not in check.fingerprint
    assert check.fingerprint not in repr(check)


async def test_oa_4b_s02_the_fixed_errors_of_a_check(
    hass, enable_custom_integrations, wired: SimulatedOpenWebApi
) -> None:
    """OA-4b-S02: the fixed codes of a check, each from a real answer: a key
    with a line break (nothing sent), 401, 5xx, 429 without header, a key of
    another account (empty list) and a list without a served type. Each
    check starts with a new gate of new keys: the one gate of a run holds a
    second check at once (OA-UX1-S07)."""
    sim = wired

    async def fresh(key: str) -> KeyCheck:
        hass.data.pop(entry_key.NEW_KEY_GATE, None)
        return await check_key(hass, key)

    assert (await fresh(f"{DEFAULT_KEY}\n")).error == KEY_INVALID_CHARS
    assert sim.journal == []
    sim.set_key("owa-test-key-revoked", "revoked")
    assert (await fresh("owa-test-key-revoked")).error == INVALID_KEY
    assert (await fresh("owa-test-key-unknown")).error == INVALID_KEY
    sim.platform_status_next = [500]
    assert (await fresh(DEFAULT_KEY)).error == CANNOT_CONNECT
    sim.platform_status_next = [429]
    assert (await fresh(DEFAULT_KEY)).error == RATE_LIMITED
    sim.set_key("owa-test-key-other", "other_account")
    other = await fresh("owa-test-key-other")
    assert other.error == NO_SUPPORTED_GATEWAY and other.gateways == ()
    sim.gateways.clear()
    sim.add_gateway(default_gateway(OTHER, gateway_type="icom"))
    icom = await fresh(DEFAULT_KEY)
    assert icom.error == NO_SUPPORTED_GATEWAY and icom.offered == ()
    assert {entry.path for entry in sim.journal} == {GATEWAYS}


async def test_oa_4b_s03_each_page_of_the_list_has_its_own_ticket(
    hass, enable_custom_integrations, wired: SimulatedOpenWebApi
) -> None:
    """OA-4b-S03 (RV-OA-4a K-6): once the page parameter of GET /gateways is
    confirmed, the check reads every page, each with its own ticket of the
    platform gate (with one ticket for all pages the second page would be
    refused with TicketMissing)."""
    sim = wired
    sim.gateways.clear()
    ids = [f"1000000{number:02d}" for number in range(12)]
    for gateway_id in ids:
        sim.add_gateway(default_gateway(gateway_id))
    with patch.object(entry_key, "GATEWAY_LIST_PAGE_PARAMETER", "page"):
        check = await check_key(hass, DEFAULT_KEY)
    assert check.error is None
    assert [entry.gateway_id for entry in check.gateways] == ids
    assert [entry.path for entry in sim.journal] == [GATEWAYS, GATEWAYS]


async def test_oa_4b_s04_a_stored_access_names_each_bound_gateway(
    hass, enable_custom_integrations, wired: SimulatedOpenWebApi
) -> None:
    """OA-4b-S04 (OA-RES hook): the key of a stored access is checked in the
    scope of the access on the gate of the stored accesses; the result names
    each bound gateway (listed, not listed, listed but not served); without
    any bound gateway in the list: gateway not in the account."""
    sim = wired
    entry = _entry(hass)
    gateway = _gateway_of(dict(entry.data))
    sim.gateways.clear()
    sim.add_gateway(default_gateway(gateway))
    sim.add_gateway(default_gateway(SECOND, gateway_type="icom"))
    scopes: list[str] = []
    original = entry_key.PlatformGate

    def recording(gate: Any, scope: str, *args: Any, **kwargs: Any) -> Any:
        scopes.append(scope)
        return original(gate, scope, *args, **kwargs)

    with patch.object(entry_key, "PlatformGate", recording):
        check = await check_key(
            hass,
            DEFAULT_KEY,
            bound=(gateway, SECOND, OTHER),
            access=(entry.entry_id, WEB),
        )
    assert scopes == [access_scope(entry.entry_id, WEB)]
    assert GATE in hass.data
    assert check.error is None
    assert dict(check.results) == {
        gateway: ListResult.LISTED,
        SECOND: ListResult.NOT_SERVED,
        OTHER: ListResult.NOT_LISTED,
    }
    assert check.missing == tuple(sorted((SECOND, OTHER)))
    # The platform gate of the access lets one request through per 10 s; a
    # second check at once is held back without a request.
    sent = len(sim.journal)
    again = await check_key(
        hass, DEFAULT_KEY, bound=(gateway,), access=(entry.entry_id, WEB)
    )
    assert again.error == RATE_LIMITED and len(sim.journal) == sent
    other = _entry(hass)
    none = await check_key(
        hass, DEFAULT_KEY, bound=(OTHER,), access=(other.entry_id, WEB)
    )
    assert none.error == GATEWAY_NOT_IN_ACCOUNT
    assert [item.path for item in sim.journal] == [GATEWAYS, GATEWAYS]


async def test_oa_on_2_s13_a_refused_list_of_a_stored_access_is_told(
    hass, enable_custom_integrations, wired: SimulatedOpenWebApi, monkeypatch
) -> None:
    """OA-ON-2-S13 (ON-2 P10, F-59 b): a check of a key of a stored access
    whose list answers 401 or 404 tells the running provider of the access
    (which decides whether the Open Web API ended); a list that answers, a
    5xx or a check of a new key tells it nothing. The result of the check
    stays as it was."""
    sim = wired
    told: list[tuple[str, str]] = []

    def refused(_hass: Any, access: tuple[str, str] | None) -> None:
        if access is not None:
            told.append(access)

    monkeypatch.setattr(entry_key, "_new_key_refused", refused)
    sim.set_key("owa-test-key-revoked", "revoked")
    first, second, third, fourth = (_entry(hass) for _ in range(4))
    check = await check_key(hass, "owa-test-key-revoked", access=(first.entry_id, WEB))
    assert check.error == INVALID_KEY and told == [(first.entry_id, WEB)]
    sim.platform_status_next = [404]
    check = await check_key(hass, DEFAULT_KEY, access=(second.entry_id, WEB))
    assert check.error == CANNOT_CONNECT and told[-1] == (second.entry_id, WEB)
    sim.platform_status_next = [500]
    check = await check_key(hass, DEFAULT_KEY, access=(third.entry_id, WEB))
    assert check.error == CANNOT_CONNECT and len(told) == 2
    check = await check_key(hass, DEFAULT_KEY, access=(fourth.entry_id, WEB))
    assert len(told) == 2
    hass.data.pop(entry_key.NEW_KEY_GATE, None)
    assert (await check_key(hass, "owa-test-key-revoked")).error == INVALID_KEY
    assert len(told) == 2


async def test_oa_4b_s04_a_403_of_the_list_is_a_key_of_another_account(
    hass, enable_custom_integrations, wired: SimulatedOpenWebApi
) -> None:
    """OA-4b-S04b (RV-OA-4b W-3, K-1): a 403 of the gateway list is the key of
    another account: a new key has no supported gateway, a stored access has
    none of its gateways in the account (no cannot_connect). Each check is
    one request with the purpose PROBE_USER on its gate."""
    sim = wired
    gates: list[Any] = []
    real = entry_key.async_new_key_gate

    async def spy(hass_: Any) -> Any:
        gates.append(await real(hass_))
        return gates[-1]

    sim.platform_status_next = [403]
    with patch.object(entry_key, "async_new_key_gate", spy):
        fresh = await check_key(hass, DEFAULT_KEY)
    assert fresh.error == NO_SUPPORTED_GATEWAY
    entry = _entry(hass)
    sim.platform_status_next = [403]
    stored = await check_key(
        hass,
        DEFAULT_KEY,
        bound=(_gateway_of(dict(entry.data)),),
        access=(entry.entry_id, WEB),
    )
    assert stored.error == GATEWAY_NOT_IN_ACCOUNT
    assert stored.missing == (_gateway_of(dict(entry.data)),)
    assert [item.path for item in sim.journal] == [GATEWAYS, GATEWAYS]
    assert sim.platform_status_next == []
    (new_gate,) = gates
    for gate in (new_gate, hass.data[GATE]):
        purposes = {item["purpose"] for item in gate.diagnostics()["decisions"]}
        assert purposes == {Purpose.PROBE_USER.value}


async def test_oa_4b_s12_the_expiry_counts_from_the_date_of_home_assistant(
    hass,
) -> None:
    """OA-4b-S12 (RV-OA-4b K-2): without a given day the expiry date counts
    from today in the time zone of Home Assistant, not of the system."""
    await hass.config.async_set_time_zone("Pacific/Kiritimati")
    entry = _entry(hass)
    gateway = _gateway_of(dict(entry.data))
    # 11:30 UTC on 26 December is already 27 December in Kiritimati (UTC+14).
    moment = datetime(2026, 12, 26, 11, 30, tzinfo=UTC)
    with patch.object(
        entry_key.dt_util,
        "now",
        lambda time_zone=None: moment.astimezone(dt_util.get_default_time_zone()),
    ):
        snapshot = await apply_key(
            hass,
            entry,
            ConfigurationManagement(hass, entry).edit(WEB),
            DEFAULT_KEY,
            validity="7",
            check=_listed(gateway),
        )
    assert snapshot.to_options()["connections"][WEB]["key_expiry"] == "2027-01-03"


# ------------------------------------------------------------ the save
async def test_oa_4b_s05_missing_gateways_are_confirmed_then_rest(
    hass, caplog: pytest.LogCaptureFixture
) -> None:
    """OA-4b-S05 (FR-31, F-02, Plan 6.3): a key that sees one of two bound
    gateways is saved only once the missing one was named and confirmed:
    without the confirmation nothing is stored; with it one save stores the
    key, the next key epoch, the expiry date and the validity, the store of
    the request gate forgets the permission of the access and the note
    "not found" names the missing plant. The same key again raises the
    epoch all the same. The key is in no log line."""
    caplog.set_level(logging.DEBUG)
    entry = _two_plants(hass)
    gateway = _gateway_of(dict(entry.data))
    management = ConfigurationManagement(hass, entry)
    store = gate_store(hass)
    await store.async_initialize()
    store.set_permission(entry.entry_id, WEB, 0, "read_write")
    new_key = "owa-test-key-5e6f70"
    check = _listed(gateway, missing=(SECOND,), key=new_key)
    before = (deepcopy(dict(entry.data)), deepcopy(dict(entry.options)))
    edit = management.edit(WEB)
    with pytest.raises(ConfigurationError) as caught:
        await apply_key(hass, entry, edit, new_key, validity="365", check=check)
    assert str(caught.value) == MISSING_NOT_CONFIRMED
    assert (dict(entry.data), dict(entry.options)) == before
    assert store.permission(entry.entry_id, WEB, 0) == "read_write"
    snapshot = await apply_key(
        hass,
        entry,
        edit,
        f" {new_key}{NBSP}",
        validity="365",
        check=check,
        confirmed=(SECOND,),
        today=date(2026, 12, 26),
    )
    record = snapshot.connections[WEB].to_data()
    assert record["credentials"]["api_key"] == new_key
    assert record["auth_epoch"] == 1
    settings = snapshot.to_options()["connections"][WEB]
    assert settings["key_expiry"] == "2027-12-26"
    assert settings["key_validity"] == "365"
    assert snapshot.to_data()["bindings"] == before[0]["bindings"]
    assert store.permission(entry.entry_id, WEB, 0) == "unknown"
    assert store.diagnostics() == gate_store(hass).diagnostics()
    notes = _not_found(hass)
    assert len(notes) == 1 and notes[0].data["bindings"] == "web-two"
    again = await apply_key(
        hass,
        entry,
        management.edit(WEB),
        new_key,
        validity="never",
        check=_listed(gateway, SECOND, key=new_key),
    )
    assert again.connections[WEB].auth_epoch == 2
    assert "key_expiry" not in again.to_options()["connections"][WEB]
    assert _not_found(hass) == []
    assert new_key not in caplog.text and STORED_KEY not in caplog.text


async def test_oa_4b_s05_a_new_key_drops_the_stored_permission_at_once(hass) -> None:
    """OA-4b-S05b (Plan 3.13): what the store of the request gate kept for the
    access goes with the save, also for the same key, not only once the
    next epoch is written."""
    entry = _entry(hass)
    gateway = _gateway_of(dict(entry.data))
    store = gate_store(hass)
    await store.async_initialize()
    store.set_permission(entry.entry_id, WEB, 0, "read_only")
    key = f"{entry.entry_id}:{WEB}"
    assert key in store._accesses
    await apply_key(
        hass,
        entry,
        ConfigurationManagement(hass, entry).edit(WEB),
        STORED_KEY,
        validity="unknown",
        check=_listed(gateway, key=STORED_KEY),
    )
    assert key not in store._accesses


async def test_oa_4b_s06_refusals_store_nothing(hass) -> None:
    """OA-4b-S06 (FR-31, B-031): an error of the check, a key that sees only
    a switched-off plant while the switched-on one is missing
    (reauth_wrong_account), a validity the form never offers, a key with a
    line break, the check of another key (RV-OA-4b K-3) and a changed
    configuration are refused before anything is stored; no error text holds
    the key."""
    entry = _two_plants(hass, second_enabled=False)
    gateway = _gateway_of(dict(entry.data))
    management = ConfigurationManagement(hass, entry)
    edit = management.edit(WEB)
    before = (deepcopy(dict(entry.data)), deepcopy(dict(entry.options)))
    cases = [
        (KeyCheck(GATEWAY_NOT_IN_ACCOUNT), "365", DEFAULT_KEY, GATEWAY_NOT_IN_ACCOUNT),
        (_listed(SECOND, missing=(gateway,)), "365", DEFAULT_KEY, WRONG_ACCOUNT),
        (_listed(gateway, SECOND), "1000", DEFAULT_KEY, "invalid_key_validity"),
        (_listed(gateway, SECOND), "365", f"{DEFAULT_KEY}\n", KEY_INVALID_CHARS),
        (
            _listed(gateway, SECOND, key="owa-test-key-other"),
            "365",
            DEFAULT_KEY,
            "configuration_changed",
        ),
        (
            KeyCheck(None, (), {gateway: ListResult.LISTED}),
            "365",
            DEFAULT_KEY,
            ("configuration_changed"),
        ),
    ]
    for check, validity, key, code in cases:
        with pytest.raises(ConfigurationError) as caught:
            await apply_key(hass, entry, edit, key, validity=validity, check=check)
        assert str(caught.value) == code
        assert DEFAULT_KEY not in str(caught.value)
        assert (dict(entry.data), dict(entry.options)) == before
    management.set_enabled(edit, False)
    changed = (deepcopy(dict(entry.data)), deepcopy(dict(entry.options)))
    with pytest.raises(ConfigurationError) as stale:
        await apply_key(
            hass, entry, edit, DEFAULT_KEY, validity="30", check=_listed(gateway)
        )
    assert str(stale.value) == "configuration_changed"
    assert (dict(entry.data), dict(entry.options)) == changed


async def test_oa_4b_s07_the_key_waits_for_the_lock_of_the_local_setup(hass) -> None:
    """OA-4b-S07 (Plan 4.5, 6.3): the replacement of a key takes the same
    lock per entry as the local setup; while the local setup holds it
    nothing is saved."""
    entry = _entry(hass)
    gateway = _gateway_of(dict(entry.data))
    management = ConfigurationManagement(hass, entry)
    lock = entry_lock(hass, entry.entry_id)
    await lock.acquire()
    task = asyncio.ensure_future(
        apply_key(
            hass,
            entry,
            management.edit(WEB),
            DEFAULT_KEY,
            validity="90",
            check=_listed(gateway),
        )
    )
    for _ in range(5):
        await asyncio.sleep(0)
    assert not task.done()
    assert management.current().connections[WEB].auth_epoch == 0
    lock.release()
    snapshot = await task
    assert snapshot.connections[WEB].auth_epoch == 1
    assert entry_lock(hass, entry.entry_id) is lock and not lock.locked()


def test_oa_4b_s11_only_an_access_with_a_key_takes_a_key() -> None:
    """OA-4b-S11: the command replace_key refuses an app account or a local
    access; for a key it keeps further stored credential fields and drops
    the expiry date of a key that never expires; bindings stay."""
    data, options = stored_entry("AOL")
    data["connections"][WEB]["credentials"]["later_field"] = {"kept": 1}
    options["connections"][WEB]["key_expiry"] = "2027-01-01"
    snapshot = load_configuration("owner", data, options, minor_version=3)
    others = [key for key in snapshot.connections if key != WEB]
    assert len(others) == 2
    for connection_id in others:
        with pytest.raises(ConfigurationError, match="unsupported_connection"):
            plan_replace_key(
                snapshot, connection_id, DEFAULT_KEY, key_expiry=None, key_validity="7"
            )
    change = plan_replace_key(
        snapshot, WEB, DEFAULT_KEY, key_expiry=None, key_validity="never"
    )
    record = change.data["connections"][WEB]
    assert record["credentials"] == {"api_key": DEFAULT_KEY, "later_field": {"kept": 1}}
    assert record["auth_epoch"] == 1
    assert "key_expiry" not in change.options["connections"][WEB]
    assert change.options["connections"][WEB]["key_validity"] == "never"
    assert change.data["bindings"] == snapshot.to_data()["bindings"]


# ------------------------------------------------------------ the reminder
def test_oa_4b_s08_the_reminder_before_the_stored_expiry() -> None:
    """OA-4b-S08 (FR-32, Plan 6.3): the stored expiry date per validity
    ("don't know": 90 days from the entry, "no expiry": none) and the
    reminder 30 days before it, 14 for a validity of at most 90 days, 3 for
    7 days; worked out from the stored options, none without a date."""
    today = date(2026, 12, 26)
    assert {
        validity: key_expiry(validity, today)
        for validity in ("7", "30", "90", "180", "365", "never", "unknown")
    } == {
        "7": "2027-01-02",
        "30": "2027-01-25",
        "90": "2027-03-26",
        "180": "2027-06-24",
        "365": "2027-12-26",
        "never": None,
        "unknown": "2027-03-26",
    }
    assert [
        reminder_days(validity)
        for validity in ("7", "30", "90", "180", "365", "unknown", "never", None)
    ] == [3, 14, 14, 30, 30, 14, None, 30]
    for validity, lead in (("7", 3), ("90", 14), ("365", 30), (None, 30)):
        settings: dict[str, object] = {"key_expiry": "2027-03-26"}
        if validity is not None:
            settings["key_validity"] = validity
        due = date(2027, 3, 26).toordinal() - lead
        assert not reminder_due(settings, date.fromordinal(due - 1))
        assert reminder_due(settings, date.fromordinal(due))
        assert reminder_due(settings, date(2027, 4, 1))
    assert not reminder_due({"key_validity": "never"}, today)
    assert not reminder_due({"key_expiry": "no date", "key_validity": "30"}, today)
    assert not reminder_due({}, today)


# ------------------------------------------------------------ resting
async def test_oa_4b_s09_an_access_without_a_plant_rests_with_its_key(
    hass, enable_custom_integrations
) -> None:
    """OA-4b-S09 (F-64, B-085): an Open Web API access without a plant is
    idle: it sends nothing, its key stays stored, its status says "resting
    (key stored)", and it is removed through the options."""
    calls: list[Any] = []

    async def spy(self: Any, *args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        raise AssertionError("a request was sent")

    data, options = stored_entry("OL")
    target = data["bindings"][WEB]["target_id"]
    del data["bindings"][WEB]
    del options["bindings"][WEB]
    options["targets"][target]["read_order"].remove(WEB)
    entry = _add(hass, data, options)
    with patch.object(aiohttp.ClientSession, "_request", spy):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        runtime = entry.runtime_data.connections
        assert runtime.connection_phase(WEB) is ConnectionPhase.IDLE
        assert runtime.connection_driver(WEB) is None
        assert access_status(entry, WEB).state == "resting"
        assert entry.data["connections"][WEB]["credentials"]["api_key"] == STORED_KEY
        management = ConfigurationManagement(hass, entry)
        management.remove(management.edit(WEB))
        await hass.async_block_till_done()
        assert WEB not in entry.data["connections"]
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    assert calls == []
    assert STORED_KEY not in json.dumps(dict(entry.data))


def test_oa_4b_s10_a_refused_save_names_its_rule_in_the_dialog() -> None:
    """OA-4b-S10 (RV-OA-3 K-7): a dialog that shows str(error) of a refused
    save names the save rule (two active cloud accesses of one system) with a
    text of its own in EN and DE; any other refusal stays
    configuration_changed."""
    assert "two_cloud_accesses" in SAVE_RULE_CODES
    aborts: list[str] = []
    flow = SimpleNamespace(
        async_abort=lambda *, reason: aborts.append(reason) or reason
    )
    refused = ConnectionOptionsFlow._save_refused
    assert (
        refused(flow, ConfigurationError("two_cloud_accesses")) == "two_cloud_accesses"
    )
    assert refused(flow, ConfigurationError("unknown_connection")) == (
        "configuration_changed"
    )
    assert refused(flow, ValueError("two_cloud_accesses")) == "configuration_changed"
    assert refused(flow, KeyError("x")) == "configuration_changed"
    assert aborts == [
        "two_cloud_accesses",
        "configuration_changed",
        "configuration_changed",
        "configuration_changed",
    ]
    root = Path(__file__).parents[1] / "custom_components" / DOMAIN
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        texts = json.loads((root / name).read_text(encoding="utf-8"))
        text = texts["options"]["abort"]["two_cloud_accesses"]
        assert "two_cloud_accesses" not in text
        assert len(text) > 40


@pytest.mark.parametrize("step", ["connection_enabled", "connection_targets"])
async def test_oa_4b_s10_switching_on_a_second_cloud_names_the_rule(
    hass, enable_custom_integrations, step: str
) -> None:
    """OA-4b-S10b (RV-OA-3 K-7, RV-OA-4b W-2): in the options dialog,
    switching on the Open Web API access (or its system) of a plant the app
    account serves aborts with ``two_cloud_accesses``, not with
    configuration_changed, and stores nothing."""
    access_on = step == "connection_targets"
    data, options = stored_entry(
        "AOL", enabled=access_on, binding_enabled=not access_on
    )
    entry = _add(hass, deepcopy(data), deepcopy(options))
    result = await choose_connection(hass, entry, WEB)
    assert step in result["menu_options"]
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": step}
    )
    assert result["step_id"] == step
    submission = {"targets": [WEB]} if access_on else {"enabled": True}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], submission
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "two_cloud_accesses"
    assert (dict(entry.data), dict(entry.options)) == (data, options)


def test_oa_4b_s10_the_cloud_dialogs_name_the_rule_too() -> None:
    """OA-4b-S10c (RV-OA-3 K-7, RV-OA-4b W-2): the claims of the cloud dialog
    (``_claim_abort``) pass the save rule through like their own claim
    codes; anything else stays configuration_changed."""
    flow = SimpleNamespace(async_abort=lambda *, reason: reason)
    flow._save_refused = lambda error, known=(): (  # type: ignore[attr-defined]
        ConnectionOptionsFlow._save_refused(flow, error, known)  # type: ignore[arg-type]
    )
    claim = CloudOptionsFlow._claim_abort
    assert claim(flow, ConfigurationError("two_cloud_accesses")) == "two_cloud_accesses"
    assert claim(flow, ConfigurationError("cloud_setup_in_progress")) == (
        "cloud_setup_in_progress"
    )
    assert claim(flow, ConfigurationError("unexpected")) == "configuration_changed"
