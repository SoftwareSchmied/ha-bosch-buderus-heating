"""OA-UX1: the form pages of the Open Web API around its key
(open_web_api_flow.py, config_flow.py; Plan 6.2, 6.3, 6.5).

The setup asks how Home Assistant signs in (``cloud_kind``), then the
gateway (``open_web_api_intro``) with an early way out, the key form of
OA-4b, the selection of several gateways; the reauthentication of an access
is a menu with the key list and the documentation. The checks talk to the
simulated Open Web API (tests/helpers/open_web_api_server.py, synthetic
values, real HTTP on 127.0.0.1); nothing reaches the Open Web API, the
manufacturer cloud or a heating, and no real key is used. The registry row
of the Open Web API offers it since OA-ON; the tests switch it on themselves
unless they check the dark rule (switched off by monkeypatch).
"""

from __future__ import annotations

import json
import re
from collections.abc import AsyncIterator, Iterator
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import MappingProxyType
from typing import Any
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
import voluptuous as vol
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.selector import TextSelector
from homeassistant.helpers.translation import async_get_translations

from custom_components.bosch_buderus_heating import access_types, config_flow, repairs
from custom_components.bosch_buderus_heating import open_web_api_flow as owa_flow
from custom_components.bosch_buderus_heating import open_web_api_key_entry as entry_key
from custom_components.bosch_buderus_heating.config_flow import (
    BoschBuderusConfigFlow,
)
from custom_components.bosch_buderus_heating.configuration import (
    ConfigurationError,
    load_configuration,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.open_web_api_flow import (
    KEY_ENTRY_WAYS,
    KEYS_URL,
    PORTAL_URL,
    KeyEntryPoint,
)
from custom_components.bosch_buderus_heating.open_web_api_key_entry import (
    NEW_KEY_GATE,
    NEW_KEY_SCOPE,
    RATE_LIMITED,
    check_key,
)
from custom_components.bosch_buderus_heating.storage_compat import KNOWN_MAX_MINOR
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers import cloud_access_texts
from tests.helpers.cloud_kind import open_web_api_row
from tests.helpers.open_web_api_server import (
    DEFAULT_KEY,
    GATEWAYS,
    SimulatedOpenWebApi,
    default_gateway,
)
from tests.models.configuration_model import WEB, stored_entry

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")

PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
FIRST_PAGE = ["cloud", "cloud_local", "local_only"]
K40_A, K40_B, K30_A, ICOM_A = "100000201", "100000202", "100000203", "100000204"
OWA_STEPS = (
    "cloud_kind",
    "open_web_api_intro",
    "open_web_api_other_gateway",
    "open_web_api_key_steps",
    "open_web_api_key",
    "open_web_api_gateways",
    "open_web_api_reauth",
    "open_web_api_key_missing",
)
# The labels of the developer portal (plan/realtest/portal-beschriftungen.md)
# the texts name; every language quotes them in English.
PORTAL_LABELS = (
    "Console",
    "API Keys",
    "Create API key",
    "Key name",
    "Read & write",
    "Read only",
    "7 days",
    "30 days",
    "90 days",
    "180 days",
    "365 days",
    "No expiry",
    "Create",
    "Copy your API key now. You will not see it again.",
    "Gateways",
)
# The texts that keep the way to "Cloud access" in the list of connections.
INTERIM_WAY_TEXTS = (
    "config.error.reauth_targets_missing",
    "options.error.reauth_targets_missing",
    "options.error.write_authentication_failed",
)
# Straight quotes, „…“, «…», “…” and ”…” (Finnish, Swedish).
_QUOTED = re.compile(
    r'"([^"\n]+)"|„([^“”\n]+)[“”]|«\s?([^»\n]+?)\s?»|“([^”\n]+)”|”([^”\n]+)”'
)


# ------------------------------------------------------------- fixtures
@pytest.fixture
def offered(monkeypatch: pytest.MonkeyPatch) -> None:
    """The registry row of the Open Web API switched on (OA-ON)."""
    rows = dict(access_types.ACCESS_TYPES)
    rows["open_web_api"] = replace(rows["open_web_api"], offered=True)
    monkeypatch.setattr(access_types, "ACCESS_TYPES", MappingProxyType(rows))


@pytest.fixture
def dark(monkeypatch: pytest.MonkeyPatch) -> None:
    """The registry row of the Open Web API switched dark (B-101: offered
    since OA-ON, switching it dark must go)."""
    open_web_api_row(monkeypatch, offered=False)


@pytest.fixture
def requests() -> Iterator[list[Any]]:
    """A spy on every HTTP request of the session; a request fails."""
    calls: list[Any] = []

    async def spy(self: aiohttp.ClientSession, *args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        raise AssertionError(f"a request was sent: {args}")

    with patch.object(aiohttp.ClientSession, "_request", spy):
        yield calls


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


@pytest.fixture
def wired(open_web_api: SimulatedOpenWebApi, session: aiohttp.ClientSession):
    """The key check talks to the simulator; a new entry is not set up."""
    with (
        patch.object(entry_key, "OPEN_WEB_API_BASE_URL", open_web_api.base_url),
        patch.object(entry_key, "async_get_clientsession", lambda hass: session),
        patch(
            "custom_components.bosch_buderus_heating.async_setup_entry",
            AsyncMock(return_value=True),
        ),
    ):
        yield open_web_api


def _gateways(sim: SimulatedOpenWebApi, *items: tuple[str, str]) -> None:
    sim.gateways.clear()
    for gateway_id, gateway_type in items:
        sim.add_gateway(default_gateway(gateway_id, gateway_type=gateway_type))


async def _start(hass) -> Any:
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def _choose(hass, result: Any, step: str) -> Any:
    assert step in result["menu_options"], (step, result["menu_options"])
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": step}
    )


async def _send(hass, result: Any, data: dict[str, Any]) -> Any:
    return await hass.config_entries.flow.async_configure(result["flow_id"], data)


def _flow(hass, result: Any) -> BoschBuderusConfigFlow:
    return hass.config_entries.flow._progress[result["flow_id"]]


async def _key_form(hass, mode: str = "cloud") -> Any:
    result = await _choose(hass, await _start(hass), mode)
    result = await _choose(hass, result, "open_web_api_intro")
    return await _choose(hass, result, "open_web_api_key")


async def _rendered(hass, language: str, result: Any) -> str:
    texts = await async_get_translations(hass, language, "config", [DOMAIN])
    text = texts[f"component.{DOMAIN}.config.step.{result['step_id']}.description"]
    return text.format(**(result.get("description_placeholders") or {}))


def _shown(result: Any) -> str:
    """Everything a flow result shows or carries, as text."""
    return json.dumps(
        {key: value for key, value in result.items() if key != "data_schema"},
        default=str,
    ) + repr(result.get("data_schema"))


def _texts(language: str) -> dict[str, Any]:
    name = "strings.json" if language == "strings" else f"translations/{language}.json"
    return json.loads((PACKAGE / name).read_text("utf-8"))


def _owa_entry(hass, shape: str = "O") -> MockConfigEntry:
    data, options = stored_entry(shape)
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


def _gateway_of(entry: MockConfigEntry) -> str:
    return str(entry.data["bindings"][WEB]["locator"]["value"])


# ------------------------------------------------------------- dark rule
async def test_oa_ux_18_the_switched_off_api_shows_no_page(
    hass, requests, dark
) -> None:
    """OA-UX-18 (OA-UX1-S01): with the row switched off the first page is
    unchanged, "Cloud access" leads straight to the brand of the app account
    (no ``cloud_kind``), every page of the Open Web API falls back to the first
    page, the reauthentication of a stored access names no step, and
    nothing is sent."""
    assert not owa_flow.open_web_api_offered()
    first = await _start(hass)
    assert first["menu_options"] == FIRST_PAGE
    brand = await _choose(hass, first, "cloud")
    assert brand["type"] is FlowResultType.FORM and brand["step_id"] == "cloud"
    hass.config_entries.flow.async_abort(brand["flow_id"])
    local = await _choose(hass, await _start(hass), "cloud_local")
    assert local["step_id"] == "cloud"
    flow = _flow(hass, local)
    for step in (*OWA_STEPS[:5], "open_web_api_gateways"):
        shown = await getattr(flow, f"async_step_{step}")()
        assert shown["step_id"] == "user", step
    for purpose in ("credential", "reauth"):
        assert flow.access_step(owa_flow.KIND, purpose) is None
    hass.config_entries.flow.async_abort(local["flow_id"])
    entry = _owa_entry(hass)
    reauth = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": SOURCE_REAUTH,
            "entry_id": entry.entry_id,
            "connection_id": WEB,
        },
        data=dict(entry.data),
    )
    assert reauth == {**reauth, "type": FlowResultType.ABORT}
    assert reauth["reason"] == "connection_settings_required"
    assert requests == []


# ---------------------------------------------- gateway question first
async def test_oa_ux_04_the_gateway_comes_first_and_others_leave_early(
    hass, offered, requests
) -> None:
    """OA-UX-04 (M-18): "Cloud access" asks how to sign in; the Open Web API
    asks the gateway first: a K30/K40 with a key leads to the key, without
    one to the steps that get it, any other device (iCom, K21, unknown)
    leaves before the portal with the app account or local access only.
    The page names the facts of the matrix; nothing is sent."""
    kind = await _choose(hass, await _start(hass), "cloud")
    assert kind["step_id"] == "cloud_kind"
    assert kind["menu_options"] == ["cloud_app", "open_web_api_intro", "user"]
    intro = await _choose(hass, kind, "open_web_api_intro")
    assert intro["menu_options"] == [
        "open_web_api_key",
        "open_web_api_key_steps",
        "open_web_api_other_gateway",
        "cloud_kind",
    ]
    for language in ("en", "de"):
        text = await _rendered(hass, language, intro)
        assert "K30/K30RF (MX300)" in text and "K40/K40RF (MX400)" in text
        for fact in ("15", "10", PORTAL_URL):
            assert fact in text, (language, fact)
    other = await _choose(hass, intro, "open_web_api_other_gateway")
    assert other["menu_options"] == ["cloud_app", "local_only", "open_web_api_intro"]
    for language in ("en", "de"):
        text = await _rendered(hass, language, other)
        assert "K30/K30RF (MX300)" in text and "K40/K40RF (MX400)" in text
        assert "iCom" in text and "K21" in text
        assert PORTAL_URL not in text
    app = await _choose(hass, other, "cloud_app")
    assert app["step_id"] == "cloud" and app["type"] is FlowResultType.FORM
    hass.config_entries.flow.async_abort(app["flow_id"])
    local = await _choose(
        hass,
        await _choose(
            hass,
            await _choose(hass, await _start(hass), "cloud_local"),
            "open_web_api_intro",
        ),
        "open_web_api_other_gateway",
    )
    only = await _choose(hass, local, "local_only")
    assert only["step_id"] == "local_only"
    assert requests == []


async def test_oa_ux1_s02_the_guide_is_not_asked_again(hass, offered, requests) -> None:
    """OA-UX1-S02 (Plan 6.2): coming from the guide with a known K30/K40
    the gateway question is left out and "Back" leads to the guide; the app
    account chosen in the guide skips ``cloud_kind``; the first page starts
    the choice anew."""
    result = await _choose(hass, await _start(hass), "access_guide")
    questions = await _choose(hass, result, "access_guide_questions")
    answer = await _send(
        hass, questions, {"gateway": "k40", "in_app": "yes", "home_network": "no"}
    )
    assert "go_open_web_api" in answer["menu_options"]
    intro = await _choose(hass, answer, "go_open_web_api")
    assert intro["step_id"] == "open_web_api_intro"
    assert intro["menu_options"] == [
        "open_web_api_key",
        "open_web_api_key_steps",
        "access_guide",
    ]
    guide = await _choose(hass, intro, "access_guide")
    assert guide["step_id"] == "access_guide"
    app = await _choose(hass, guide, "go_app")
    assert app["step_id"] == "cloud"
    hass.config_entries.flow.async_abort(app["flow_id"])
    start = await _start(hass)
    flow = _flow(hass, start)
    flow.access_guide_choice = object()  # type: ignore[assignment]
    flow._then_local = True
    again = await flow.async_step_user()
    assert again["menu_options"][:3] == FIRST_PAGE
    assert flow.access_guide_choice is None and flow._then_local is False
    assert (await _choose(hass, again, "cloud"))["step_id"] == "cloud_kind"
    assert requests == []


# --------------------------------------------------------- back and Esc
async def test_oa_ux_02_back_leads_out_of_every_step(hass, offered, wired) -> None:
    """OA-UX-02: every menu ends with "Back" to the page before it, the
    steps page leads back with its button, the selection of gateways has
    "Back without saving"; the key form starts with an empty required field
    and is left through the menu before it."""
    sim = wired
    kind = await _choose(hass, await _start(hass), "cloud")
    assert (await _choose(hass, kind, "user"))["step_id"] == "user"
    intro = await _choose(
        hass, await _choose(hass, await _start(hass), "cloud"), "open_web_api_intro"
    )
    assert (await _choose(hass, intro, "cloud_kind"))["step_id"] == "cloud_kind"
    intro = await _choose(
        hass, await _choose(hass, await _start(hass), "cloud"), "open_web_api_intro"
    )
    other = await _choose(hass, intro, "open_web_api_other_gateway")
    assert (await _choose(hass, other, "open_web_api_intro"))["step_id"] == (
        "open_web_api_intro"
    )
    intro = await _choose(
        hass, await _choose(hass, await _start(hass), "cloud"), "open_web_api_intro"
    )
    steps = await _choose(hass, intro, "open_web_api_key_steps")
    assert steps["type"] is FlowResultType.FORM
    assert (await _send(hass, steps, {}))["step_id"] == "open_web_api_intro"
    _gateways(sim, (K40_A, "k40"), (K40_B, "k40"))
    form = await _key_form(hass)
    marker = next(m for m in form["data_schema"].schema if str(m) == "api_key")
    assert isinstance(marker, vol.Required) and "back" not in {
        str(m) for m in form["data_schema"].schema
    }
    selection = await _send(hass, form, {"api_key": DEFAULT_KEY, "key_validity": "365"})
    assert selection["step_id"] == "open_web_api_gateways"
    back = await _send(hass, selection, {"gateway_ids": [K40_A, K40_B], "back": True})
    assert back.get("step_id") == "open_web_api_intro"
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_oa_ux_02_x_closes_every_step_without_effect(
    hass, offered, wired
) -> None:
    """OA-UX-02: closing the dialog (X/Esc) on the key form or on the
    selection after a check stores nothing and sends nothing more."""
    sim = wired
    _gateways(sim, (K40_A, "k40"), (K40_B, "k40"))
    form = await _key_form(hass)
    hass.config_entries.flow.async_abort(form["flow_id"])
    assert sim.journal == []
    form = await _key_form(hass)
    selection = await _send(hass, form, {"api_key": DEFAULT_KEY, "key_validity": "90"})
    sent = len(sim.journal)
    hass.config_entries.flow.async_abort(selection["flow_id"])
    assert len(sim.journal) == sent == 1
    assert hass.config_entries.async_entries(DOMAIN) == []
    assert not hass.config_entries.flow.async_progress()


# ------------------------------------------------------------ the key
async def test_oa_ux_03_the_key_field_is_masked_and_never_shown(
    hass, offered, wired, caplog: pytest.LogCaptureFixture
) -> None:
    """OA-UX-03 (AK-25 in the flow): the key is a required password field
    without a default or suggested value; after each refusal (line break,
    401, no served gateway) the form is empty again, the validity stays,
    and neither the form, its errors and placeholders nor the log hold the
    key."""
    sim = wired
    secret = "owa-test-key-wrong-5d1c"
    sim.set_key(secret, "revoked")
    form = await _key_form(hass)
    for attempt, error in (
        (
            {"api_key": f"{DEFAULT_KEY}\nx", "key_validity": "180"},
            ("api_key", "open_web_api_key_invalid_chars"),
        ),
        (
            {"api_key": secret, "key_validity": "180"},
            ("api_key", "open_web_api_invalid_key"),
        ),
    ):
        hass.data.pop(NEW_KEY_GATE, None)
        form = await _send(hass, form, attempt)
        assert form["step_id"] == "open_web_api_key"
        assert form["errors"] == dict([error])
        markers = {str(m): m for m in form["data_schema"].schema}
        key = markers["api_key"]
        assert key.default is vol.UNDEFINED
        assert not (key.description or {}).get("suggested_value")
        selector = form["data_schema"].schema[key]
        assert isinstance(selector, TextSelector)
        assert selector.config["type"] == "password"
        assert markers["key_validity"].description == {"suggested_value": "180"}
        for value in (attempt["api_key"], DEFAULT_KEY, secret):
            assert value not in _shown(form)
    _gateways(sim, (ICOM_A, "icom"))
    hass.data.pop(NEW_KEY_GATE, None)
    form = await _send(hass, form, {"api_key": DEFAULT_KEY, "key_validity": "7"})
    assert form["errors"] == {"base": "open_web_api_no_supported_gateway"}
    assert DEFAULT_KEY not in _shown(form) and DEFAULT_KEY not in caplog.text
    assert secret not in caplog.text


# ---------------------------------------------------- several gateways
async def test_oa_ux_05_several_gateways_and_one_of_another_entry(
    hass, offered, wired
) -> None:
    """OA-UX-05 (rest of OA-I-07): several gateways of the key are offered
    for selection, all selected at first; a gateway of another entry is
    only named (``cloud_target_owned``), and a key whose every gateway belongs
    to another entry ends the setup with that reason."""
    sim = wired
    other = _owa_entry(hass)
    owned = _gateway_of(other)
    _gateways(sim, (K40_A, "k40"), (K40_B, "k40"), (owned, "k40"), (ICOM_A, "icom"))
    form = await _key_form(hass)
    selection = await _send(hass, form, {"api_key": DEFAULT_KEY, "key_validity": "365"})
    assert selection["step_id"] == "open_web_api_gateways"
    field = next(m for m in selection["data_schema"].schema if str(m) == "gateway_ids")
    choices = selection["data_schema"].schema[field].config["options"]
    assert [item["value"] for item in choices] == [K40_A, K40_B]
    assert [item["label"] for item in choices] == ["K40 · …0201", "K40 · …0202"]
    assert field.default() == [K40_A, K40_B]
    for language, words in (("en", "another entry"), ("de", "anderen Eintrag")):
        hass.config.language = language
        shown = await _send(hass, selection, {"gateway_ids": []})
        assert shown["errors"] == {"base": "select_gateway"}
        text = await _rendered(hass, language, shown)
        assert f"K40 · …{owned[-4:]}" in text and words in text
        assert "iCom · …0204" in text
        assert owned not in text and K40_A not in text
    hass.config.language = "en"
    created = await _send(hass, selection, {"gateway_ids": [K40_B]})
    assert created["type"] is FlowResultType.CREATE_ENTRY
    data = created["data"]
    assert [b["locator"]["value"] for b in data["bindings"].values()] == [K40_B]
    hass.data.pop(NEW_KEY_GATE, None)
    _gateways(sim, (owned, "k40"))
    form = await _key_form(hass)
    ended = await _send(hass, form, {"api_key": DEFAULT_KEY, "key_validity": "365"})
    assert ended["type"] is FlowResultType.ABORT
    assert ended["reason"] == "cloud_target_owned"


async def test_oa_ux_11_other_devices_are_never_offered(hass, offered, wired) -> None:
    """OA-UX-11 (M-18): the dialog never offers an iCom gateway, a K21, a
    room controller, a wallbox or another device for the Open Web API; they
    are named as not usable, and a key with only such devices fails the
    check (no served gateway)."""
    sim = wired
    _gateways(
        sim,
        (K40_A, "k40"),
        (K30_A, "k30"),
        (ICOM_A, "icom"),
        ("100000205", "k21"),
        ("100000206", "rrc2"),
        ("100000207", "wallbox"),
        ("100000208", "unsupported"),
    )
    form = await _key_form(hass)
    selection = await _send(hass, form, {"api_key": DEFAULT_KEY, "key_validity": "30"})
    field = next(m for m in selection["data_schema"].schema if str(m) == "gateway_ids")
    choices = selection["data_schema"].schema[field].config["options"]
    assert [item["value"] for item in choices] == [K40_A, K30_A]
    text = await _rendered(hass, "en", selection)
    for suffix in ("0204", "0205", "0206", "0207", "0208"):
        assert f"…{suffix}" in text
    sim.gateways.pop(K40_A)
    sim.gateways.pop(K30_A)
    hass.data.pop(NEW_KEY_GATE, None)
    form = await _key_form(hass)
    refused = await _send(hass, form, {"api_key": DEFAULT_KEY, "key_validity": "30"})
    assert refused["errors"] == {"base": "open_web_api_no_supported_gateway"}


def _takes_over(hass, gateway: str, how: str) -> MockConfigEntry:
    """Another entry takes a gateway: an entry of the cloud with its plant,
    or a plant set up locally first (synthetic values)."""
    if how == "cloud":
        data, options = stored_entry("O")
        old = json.dumps(str(data["bindings"][WEB]["locator"]["value"]))
        data = json.loads(json.dumps(data).replace(old, json.dumps(gateway)))
        options = json.loads(json.dumps(options).replace(old, json.dumps(gateway)))
        minor = KNOWN_MAX_MINOR
    else:
        target = {
            "kind": "local_installation",
            "identities": [
                {
                    "namespace": "local_system_gateway",
                    "value": gateway,
                    "evidence": "verified_local_setup",
                }
            ],
            "local_details": {"brand": "buderus", "model": "MX400"},
        }
        data = {
            "revision": 0,
            "connections": {},
            "targets": {"target_local_a": target},
            "bindings": {},
            "legacy_extra": {},
        }
        options = {
            "connections": {},
            "targets": {"target_local_a": {"read_order": [], "local_plant": True}},
            "bindings": {},
        }
        minor = 2
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Heating",
        version=4,
        minor_version=minor,
        data=data,
        options=options,
    )
    entry.add_to_hass(hass)
    return entry


async def test_oa_ux1_s09_a_gateway_taken_meanwhile_is_not_stored_twice(
    hass, offered, wired
) -> None:
    """OA-UX1-S09 (rest of OA-I-07): another entry takes a gateway while the
    selection is open. A gateway of another cloud entry is named as taken
    and the selection is shown again with the others; when none is left the
    setup ends with ``cloud_target_owned``; a plant set up locally first in
    another entry ends it with ``cloud_local_first_other_entry``. No entry
    is created."""
    sim = wired
    _gateways(sim, (K40_A, "k40"), (K40_B, "k40"))
    form = await _key_form(hass)
    selection = await _send(hass, form, {"api_key": DEFAULT_KEY, "key_validity": "365"})
    other = _takes_over(hass, K40_A, "cloud")
    again = await _send(hass, selection, {"gateway_ids": [K40_A]})
    assert again["type"] is FlowResultType.FORM
    assert again["step_id"] == "open_web_api_gateways"
    assert again["errors"] == {"base": "select_gateway"}
    field = next(m for m in again["data_schema"].schema if str(m) == "gateway_ids")
    choices = again["data_schema"].schema[field].config["options"]
    assert [item["value"] for item in choices] == [K40_B]
    assert "K40 · …0201" in await _rendered(hass, "en", again)
    hass.config_entries.flow.async_abort(again["flow_id"])
    await hass.config_entries.async_remove(other.entry_id)
    hass.data.pop(NEW_KEY_GATE, None)
    _gateways(sim, (K40_A, "k40"), (ICOM_A, "icom"))
    form = await _key_form(hass)
    selection = await _send(hass, form, {"api_key": DEFAULT_KEY, "key_validity": "365"})
    assert selection["step_id"] == "open_web_api_gateways"
    other = _takes_over(hass, K40_A, "cloud")
    ended = await _send(hass, selection, {"gateway_ids": [K40_A]})
    assert ended["type"] is FlowResultType.ABORT
    assert ended["reason"] == "cloud_target_owned"
    await hass.config_entries.async_remove(other.entry_id)
    hass.data.pop(NEW_KEY_GATE, None)
    _gateways(sim, (K40_A, "k40"), (K40_B, "k40"))
    form = await _key_form(hass)
    selection = await _send(hass, form, {"api_key": DEFAULT_KEY, "key_validity": "365"})
    local = _takes_over(hass, K40_A, "local")
    ended = await _send(hass, selection, {"gateway_ids": [K40_A]})
    assert ended["type"] is FlowResultType.ABORT
    assert ended["reason"] == "cloud_local_first_other_entry"
    assert hass.config_entries.async_entries(DOMAIN) == [local]


async def test_oa_ux1_s10_the_new_configuration_refuses_a_gateway_of_another_entry(
    hass,
) -> None:
    """OA-UX1-S10 (rest of OA-I-07): the configuration of a new entry itself
    refuses a gateway another entry holds (``cloud_target_owned``) and a
    plant set up locally first in another entry
    (``cloud_local_first_other_entry``), whatever the page before it
    offered; a free gateway is accepted."""
    _takes_over(hass, K40_A, "cloud")
    _takes_over(hass, K40_B, "local")
    for gateway, reason in (
        (K40_A, "cloud_target_owned"),
        (K40_B, "cloud_local_first_other_entry"),
    ):
        with pytest.raises(ConfigurationError) as refused:
            owa_flow.new_open_web_api_configuration(
                hass, "new-flow", DEFAULT_KEY, "365", [gateway, K30_A]
            )
        assert str(refused.value) == reason
    accepted = owa_flow.new_open_web_api_configuration(
        hass, "new-flow", DEFAULT_KEY, "365", [K30_A]
    )
    assert len(accepted.targets) == 1


# ---------------------------------------------------------- new entry
@pytest.mark.parametrize(
    ("mode", "kind", "local"),
    [
        ("cloud", "k40", False),
        ("cloud_local", "k40", True),
        ("cloud_local", "k30", False),
    ],
)
async def test_oa_ux1_s03_one_gateway_creates_the_entry(
    hass, offered, wired, mode: str, kind: str, local: bool
) -> None:
    """OA-UX1-S03 (Plan 6.2 step 7): one served gateway creates the entry
    at once: one access with the checked key and the validity, the plant
    under the identity of the app cloud, the unique ID of the installation
    and a title with the gateway type, stored as 4.3. "Cloud and local"
    with a K40 opens the local setup; with only a K30 the entry says that a
    K30 has no local access."""
    sim = wired
    _gateways(sim, (K40_A if kind == "k40" else K30_A, kind))
    form = await _key_form(hass, mode)
    # The local setup itself is tested with the app cloud (P49b step 7).
    opened = AsyncMock(return_value={"type": FlowResultType.ABORT, "flow_id": "x"})
    with patch.object(hass.config_entries.options, "async_init", opened):
        created = await _send(
            hass, form, {"api_key": f" {DEFAULT_KEY} ", "key_validity": "never"}
        )
    assert created["type"] is FlowResultType.CREATE_ENTRY
    assert created["title"] == f"Home Comfort {kind.upper()}"
    assert created["minor_version"] == KNOWN_MAX_MINOR
    entry = created["result"]
    assert entry.unique_id == "installation_" + created["flow_id"]
    snapshot = load_configuration(
        entry.entry_id, entry.data, entry.options, minor_version=entry.minor_version
    )
    (connection,) = snapshot.connections.values()
    assert connection.kind == "open_web_api"
    assert connection.to_data()["credentials"] == {"api_key": DEFAULT_KEY}
    (settings,) = entry.options["connections"].values()
    assert settings["key_validity"] == "never" and "key_expiry" not in settings
    (target,) = entry.data["targets"].values()
    assert target["legacy_identity"]["format"] == "pointt_v3"
    assert DEFAULT_KEY not in created["title"] and DEFAULT_KEY not in str(entry.options)
    assert opened.await_count == (1 if local else 0)
    if mode == "cloud_local" and kind == "k30":
        assert created["description"] == "open_web_api_no_local"
        texts = await async_get_translations(hass, "de", "config", [DOMAIN])
        assert (
            "K30"
            in texts[f"component.{DOMAIN}.config.create_entry.open_web_api_no_local"]
        )
    else:
        assert created.get("description") is None
    assert [item.path for item in sim.journal] == [GATEWAYS]


# ----------------------------------------------------- the seven ways
def test_oa_ux_13_the_seven_ways_have_one_return_menu_each() -> None:
    """OA-UX-13: the seven ways to a key of Plan 6.3, each with the dialog it
    belongs to and the menu its key pages lead back to."""
    assert [way.point for way in KEY_ENTRY_WAYS] == list(KeyEntryPoint)
    assert {way.point: way.package for way in KEY_ENTRY_WAYS} == {
        KeyEntryPoint.SETUP: "OA-UX1",
        KeyEntryPoint.REAUTH: "OA-UX1",
        KeyEntryPoint.ADD_ACCESS: "OA-UX2",
        KeyEntryPoint.CLOUD_CHANGE: "OA-UX2",
        KeyEntryPoint.MANAGE_KEY: "OA-UX2",
        KeyEntryPoint.REPAIR_EXPIRES: "OA-UX3",
        KeyEntryPoint.REPAIR_READ_ONLY: "OA-UX3",
    }
    assert all(way.return_to for way in KEY_ENTRY_WAYS)


async def test_oa_ux_13_setup_and_reauth_reach_the_key_and_its_steps(
    hass, offered, requests
) -> None:
    """OA-UX-13 (M-30 stays with OA-4b): the setup and the reauthentication
    reach the key form and the steps that get a key; the reauthentication
    is a menu with the kind in its title and the links to the key list and
    the documentation (German pages for German); the steps page leads back
    to the menu it was opened from."""
    intro = await _choose(
        hass, await _choose(hass, await _start(hass), "cloud"), "open_web_api_intro"
    )
    assert {"open_web_api_key", "open_web_api_key_steps"} <= set(intro["menu_options"])
    entry = _owa_entry(hass)
    reauth = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": SOURCE_REAUTH,
            "entry_id": entry.entry_id,
            "connection_id": WEB,
        },
        data=dict(entry.data),
    )
    assert reauth["step_id"] == "open_web_api_reauth"
    assert reauth["menu_options"] == ["open_web_api_key", "open_web_api_key_steps"]
    for language, site in (("en", "/get-started/"), ("de", "/de/get-started/")):
        hass.config.language = language
        shown = await _flow(hass, reauth).async_step_open_web_api_reauth()
        text = await _rendered(hass, language, shown)
        assert KEYS_URL in text and f"{site}open-web-api-key/" in text
        titles = await async_get_translations(hass, language, "config", [DOMAIN])
        assert (
            "Open Web API"
            in titles[f"component.{DOMAIN}.config.step.open_web_api_reauth.title"]
        )
        steps = await _choose(hass, shown, "open_web_api_key_steps")
        steps_text = await _rendered(hass, language, steps)
        assert PORTAL_URL in steps_text and KEYS_URL in steps_text
        assert f"{site}open-web-api-key/" in steps_text
        back = await _send(hass, steps, {})
        assert back["step_id"] == "open_web_api_reauth"
    key = await _choose(hass, back, "open_web_api_key")
    assert key["step_id"] == "open_web_api_key"
    assert requests == []


async def test_oa_ux1_s04_the_key_pages_lead_back_to_a_given_menu(
    hass, offered, requests
) -> None:
    """OA-UX1-S04 (hook OA-RES): a flow opens the key pages with a menu of
    its own as the target; the steps page leads back there."""
    start = await _start(hass)
    flow = _flow(hass, start)
    assert flow.access_step(owa_flow.KIND, "credential") is not None
    flow.open_key_pages(KeyEntryPoint.SETUP, "local_only")
    page = await flow.async_step_open_web_api_key_steps()
    assert page["step_id"] == "open_web_api_key_steps"
    back = await flow.async_step_open_web_api_key_steps({})
    assert back["step_id"] == "local_only"
    assert requests == []


@pytest.mark.parametrize(
    "way",
    [way for way in KEY_ENTRY_WAYS if way.package == "OA-UX3"],
    ids=lambda way: way.point.value,
)
def test_oa_ux_13_the_other_ways_open_the_key_pages(way: Any) -> None:
    """OA-UX-13: the ways of the repairs open the key pages (their dialog
    runs as real flow tests in tests/test_oa_ux3_repairs.py; the ways of the
    options are real flow tests in tests/test_oa_ux2_flows.py, RV-OA-UX1
    KL-3)."""
    flows = {
        "options": config_flow.BoschBuderusOptionsFlow,
        "repair": repairs.OpenWebApiKeyRepairFlow,
    }
    assert issubclass(flows[way.dialog], owa_flow.OpenWebApiKeyPages)


# ---------------------------------------------------- reauthentication
async def test_oa_ux1_s05_the_reauthentication_saves_a_new_key(
    hass, offered, wired
) -> None:
    """OA-UX1-S05 (Plan 6.3, 6.5): the new key of an access is checked in
    its scope and saved with the next key epoch; a switched-on gateway the
    key does not reach is named and confirmed first, "Back" leads to the
    key form again; the key never shows."""
    sim = wired
    entry = _owa_entry(hass)
    gateway = _gateway_of(entry)
    data, options = deepcopy(dict(entry.data)), deepcopy(dict(entry.options))
    plant = deepcopy(data["targets"][data["bindings"][WEB]["target_id"]])
    plant["identities"] = [
        {"namespace": "pointt_gateway", "value": K40_B, "evidence": "synthetic"}
    ]
    plant.pop("legacy_identity", None)
    data["targets"]["plant-two"] = plant
    data["bindings"]["web-two"] = {
        **deepcopy(data["bindings"][WEB]),
        "target_id": "plant-two",
        "locator": {"namespace": "pointt_gateway", "value": K40_B},
    }
    options["targets"]["plant-two"] = {"read_order": ["web-two"]}
    options["bindings"]["web-two"] = {"enabled": True}
    hass.config_entries.async_update_entry(entry, data=data, options=options)
    epoch = entry.data["connections"][WEB]["auth_epoch"]
    _gateways(sim, (gateway, "k40"))
    new_key = "owa-test-key-new-9e2b"
    sim.set_key(new_key, "valid")
    reauth = await hass.config_entries.flow.async_init(
        DOMAIN,
        context={
            "source": SOURCE_REAUTH,
            "entry_id": entry.entry_id,
            "connection_id": WEB,
        },
        data=dict(entry.data),
    )
    form = await _choose(hass, reauth, "open_web_api_key")
    missing = await _send(hass, form, {"api_key": new_key, "key_validity": "365"})
    assert missing["step_id"] == "open_web_api_key_missing"
    assert missing["menu_options"] == ["open_web_api_key_save", "open_web_api_key"]
    assert missing["description_placeholders"] == {"missing": "…0202"}
    assert new_key not in _shown(missing)
    again = await _choose(hass, missing, "open_web_api_key")
    assert again["step_id"] == "open_web_api_key"
    assert entry.data["connections"][WEB]["auth_epoch"] == epoch
    # The access scope keeps its spacing: the same answer once more.
    checked = AsyncMock(return_value=_flow(hass, missing)._owa_check)
    with patch.object(owa_flow, "check_key", checked):
        missing = await _send(hass, again, {"api_key": new_key, "key_validity": "365"})
    done = await _choose(hass, missing, "open_web_api_key_save")
    assert done["type"] is FlowResultType.ABORT
    assert done["reason"] == "reauth_successful_targets_missing"
    assert entry.data["connections"][WEB]["auth_epoch"] == epoch + 1
    assert entry.data["connections"][WEB]["credentials"]["api_key"] == new_key
    assert entry.options["connections"][WEB]["key_validity"] == "365"
    assert all(item.path == GATEWAYS for item in sim.journal)


# --------------------------------------------------------------- texts
def _pairs(english: Any, text: Any) -> Iterator[tuple[str, str]]:
    """The texts of one key in English and in a language, path by path."""
    if isinstance(english, str) and isinstance(text, str):
        yield english, text
    elif isinstance(english, dict) and isinstance(text, dict):
        for key, value in english.items():
            if key in text:
                yield from _pairs(value, text[key])


def _quoted(text: str) -> set[str]:
    return {next(g for g in m.groups() if g) for m in _QUOTED.finditer(text)}


@pytest.mark.parametrize(
    "language", sorted(p.stem for p in (PACKAGE / "translations").glob("*.json"))
)
def test_oa_ux_17_portal_labels_stay_english_in_quotes(language: str) -> None:
    """OA-UX-17: each label of the developer portal that an English text of
    these pages names stands in English and in quotes in every language
    (translated with OA-UX3); so do the notes of the
    Open Web API with their repair flow and the pages that end a key in the
    options (RV-OA-UX3 KL-6)."""
    english, texts = _texts("en")["config"], _texts(language)["config"]
    errors = [k for k in english["error"] if k.startswith("open_web_api")]
    checked = 0
    for section, names in (("step", OWA_STEPS), ("error", errors)):
        for name in names:
            found = texts[section].get(name)
            for source, text in _pairs(english[section][name], found):
                labels = _quoted(source) & set(PORTAL_LABELS)
                checked += len(labels)
                assert labels <= _quoted(text), (language, name, labels)
    whole_en, whole = _texts("en"), _texts(language)
    issues = [k for k in whole_en["issues"] if k.startswith("open_web_api")]
    assert issues
    ends = ("connection_remove_key", "result_connection_removed_key")
    noted = 0
    for part, section, names in (
        (("issues",), "issues", issues),
        (("options", "step"), "step", ("result_key_replaced", *ends)),
    ):
        source_part, part_texts = whole_en, whole
        for level in part:
            source_part, part_texts = source_part[level], part_texts.get(level, {})
        for name in names:
            for source, text in _pairs(source_part[name], part_texts.get(name)):
                labels = _quoted(source) & set(PORTAL_LABELS)
                noted += len(labels)
                assert labels <= _quoted(text), (language, section, name, labels)
    if language in ("en", "de"):
        assert checked >= len(PORTAL_LABELS)
        assert noted >= len(PORTAL_LABELS)


def test_oa_ux1_s06_no_dialog_text_treats_the_cloud_access_as_the_app() -> None:
    """OA-UX1-S06 (Plan 6.1): no text of the setup and options dialogs says
    "cloud access" and means the sign-in of the app account; the texts name
    the cloud access and its kind (app account, Open Web API). Until the
    list of connections names the kind (OA-UX2) and the way to renew comes
    from the registry (OA-11b, OA-UX3), two texts keep the way to the entry
    "Cloud access" of that list: the reauthentication that found no system
    and the refused write (review of OA-UX1, warnings 1 and 2)."""
    rows = [
        row
        for row in cloud_access_texts.scan()
        if row.get("key", "").startswith(("config.", "options."))
    ]
    assert {row["key"] for row in rows} <= set(INTERIM_WAY_TEXTS)
    buttons = {"**Sign in again**", "**Erneut anmelden**"}
    for row in rows:
        if row["key"] == "options.error.write_authentication_failed":
            assert any(button in row["text"] for button in buttons), row
        else:
            assert "(app account)" in row["text"] or "(App-Konto)" in row["text"], row
    for language, button in (
        ("en", "**Sign in again**"),
        ("de", "**Erneut anmelden**"),
    ):
        found = _texts(language)["options"]["error"]["write_authentication_failed"]
        assert button in found, language


# ------------------------------------------------ one gate of new keys
async def test_oa_ux1_s07_one_gate_holds_every_check_of_a_new_key(
    hass, offered, wired
) -> None:
    """OA-UX1-S07 (RV-OA-4b W-1): the gate of new keys is one per run of Home
    Assistant: a second check at once is held back without a request; a 429
    of the list holds the next check back as well, with the end of the
    pause; nothing of it is stored."""
    sim = wired
    first = await check_key(hass, DEFAULT_KEY)
    assert first.error is None
    second = await check_key(hass, DEFAULT_KEY)
    assert second.error == RATE_LIMITED and second.retry_at is None
    assert len(sim.journal) == 1
    gate = hass.data[NEW_KEY_GATE]
    hass.data.pop(NEW_KEY_GATE)
    sim.platform_status_next = [429]
    refused = await check_key(hass, DEFAULT_KEY)
    assert refused.error == RATE_LIMITED and refused.retry_at is not None
    held = await check_key(hass, DEFAULT_KEY)
    assert held.error == RATE_LIMITED and held.retry_at == pytest.approx(
        refused.retry_at, abs=1
    )
    assert hass.data[NEW_KEY_GATE].paused_until(NEW_KEY_SCOPE) is not None
    assert gate is not hass.data[NEW_KEY_GATE]
    assert len(sim.journal) == 2


async def test_oa_ux1_s11_a_check_without_an_answer_holds_no_next_check(
    hass, offered, wired
) -> None:
    """OA-UX1-S11 (OA-MOD4-S06): a check of a new key whose list got no
    answer (the platform answers 503) holds back no next check: once the
    platform answers again the next check goes out at once and finds the
    gateway; after an answer the spacing of the gate holds again."""
    sim = wired
    sim.platform_status_next = [503, 503, 503]
    down = await check_key(hass, DEFAULT_KEY)
    assert down.error == entry_key.CANNOT_CONNECT
    sim.platform_status_next = []
    back = await check_key(hass, DEFAULT_KEY)
    assert back.error is None and back.offered
    held = await check_key(hass, DEFAULT_KEY)
    assert held.error == RATE_LIMITED


async def test_oa_ux1_s08_a_held_check_says_when_to_try_again(
    hass, offered, wired
) -> None:
    """OA-UX1-S08 (RV-OA-4b K-5): a check held back at once says "in a few
    seconds"; after a 429 the form names the time the pause ends; the key
    field is empty again (AK-25)."""
    sim = wired
    _gateways(sim, (K40_A, "k40"), (K40_B, "k40"))
    await check_key(hass, DEFAULT_KEY)
    form = await _key_form(hass)
    held = await _send(hass, form, {"api_key": DEFAULT_KEY, "key_validity": "365"})
    assert held["errors"] == {"base": "open_web_api_rate_limited"}
    assert held["description_placeholders"]["retry_time"] == ""
    hass.data.pop(NEW_KEY_GATE)
    sim.platform_status_next = [429]
    paused = await _send(hass, held, {"api_key": DEFAULT_KEY, "key_validity": "365"})
    assert paused["errors"] == {"base": "open_web_api_rate_limited_until"}
    assert re.fullmatch(r"\d\d:\d\d", paused["description_placeholders"]["retry_time"])
    for language in ("en", "de"):
        texts = await async_get_translations(hass, language, "config", [DOMAIN])
        text = texts[f"component.{DOMAIN}.config.error.open_web_api_rate_limited_until"]
        assert "{retry_time}" in text
    assert DEFAULT_KEY not in _shown(paused)
