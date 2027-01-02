"""P21.1: the sign-in dialog takes the app address out of a pasted text."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from homeassistant import config_entries

from custom_components.bosch_buderus_heating.const import CONF_REDIRECT_URL, DOMAIN
from custom_components.bosch_buderus_heating.local_setup_history import (
    cloud_sign_in_history,
)
from custom_components.bosch_buderus_heating.pointt import (
    Brand,
    OAuthCodeWithoutAddress,
    OAuthFlow,
    OAuthRedirectError,
    OAuthStateMismatch,
    parse_redirect_url,
    redirect_candidates,
)
from tests.helpers.cloud_kind import app_account
from tests.test_cloud_setup import backend as backend
from tests.test_cloud_setup import connect_dialog, empty_entry
from tests.test_config_flow import _redirect_from_result

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

STATE = "s-T4te_value"
BOSCH = f"{Brand.BOSCH.redirect_uri}?code=c0de.one&state={STATE}"
BUDERUS = f"{Brand.BUDERUS.redirect_uri}?code=c0de.one&state={STATE}"


@pytest.mark.parametrize(
    "pasted",
    [
        BOSCH,
        f"  {BOSCH}  ",
        f"'{BOSCH}'",
        f'"{BOSCH}"',
        f"<{BOSCH}>",
        # Chrome and Edge
        f"Failed to launch '{BOSCH}' because the scheme does not have a"
        " registered handler.",
        f"login:1 Failed to launch '{BOSCH}' because the scheme does not have a"
        " registered handler.",
        f"Connecting to '{BOSCH}' violates the following Content Security Policy"
        " directive",
        # Firefox, with typographic quotes
        f"Prevented navigation to \N{LEFT DOUBLE QUOTATION MARK}{BOSCH}"
        "\N{RIGHT DOUBLE QUOTATION MARK} due to an unknown protocol.",
        # Line breaks around and inside the pasted line
        f"\nFailed to launch\n'{BOSCH}'\r\nbecause",
        f"Failed to launch '{BOSCH[:40]}\n{BOSCH[40:]}' because",
        # An unquoted address at the end of a sentence
        f"The address is {BOSCH}.",
        # The scheme in another case, also inside a console line
        BOSCH.replace("com.bosch", "COM.Bosch", 1),
        f"Failed to launch '{BOSCH.replace('com.bosch', 'COM.Bosch', 1)}' because",
        # The same address twice
        f"{BOSCH} {BOSCH}",
    ],
)
def test_the_address_is_taken_from_the_pasted_text(pasted: str) -> None:
    assert parse_redirect_url(Brand.BOSCH, pasted, expected_state=STATE) == "c0de.one"


def test_the_buderus_address_is_found_in_a_console_line() -> None:
    pasted = f"Failed to launch '{BUDERUS}' because the scheme does not have"
    assert redirect_candidates(Brand.BUDERUS, pasted) == [BUDERUS]
    assert parse_redirect_url(Brand.BUDERUS, pasted, expected_state=STATE) == "c0de.one"
    # The address of the other brand is not used.
    with pytest.raises(OAuthRedirectError, match="brand"):
        parse_redirect_url(Brand.BOSCH, pasted, expected_state=STATE)


def test_the_state_check_stays_mandatory_in_a_console_line() -> None:
    wrong = BOSCH.replace(STATE, "other-state")
    with pytest.raises(OAuthStateMismatch):
        parse_redirect_url(
            Brand.BOSCH, f"Failed to launch '{wrong}' because", expected_state=STATE
        )
    without = f"{Brand.BOSCH.redirect_uri}?code=c0de.one"
    with pytest.raises(OAuthStateMismatch):
        parse_redirect_url(
            Brand.BOSCH, f"Failed to launch '{without}' because", expected_state=STATE
        )


def test_of_two_addresses_the_one_of_this_attempt_is_used() -> None:
    older = BOSCH.replace(STATE, "older-state").replace("c0de.one", "old")
    pasted = f"Failed to launch '{older}'\nFailed to launch '{BOSCH}'"
    assert redirect_candidates(Brand.BOSCH, pasted) == [older, BOSCH]
    assert parse_redirect_url(Brand.BOSCH, pasted, expected_state=STATE) == "c0de.one"
    # Only older addresses: the first error is reported.
    with pytest.raises(OAuthStateMismatch):
        parse_redirect_url(
            Brand.BOSCH,
            f"'{older}' '{older.replace('older', 'oldest')}'",
            expected_state=STATE,
        )


def test_an_oauth_error_in_the_pasted_line_stays_an_error() -> None:
    error = f"{Brand.BOSCH.redirect_uri}?error=access_denied&state={STATE}"
    with pytest.raises(OAuthRedirectError, match="OAuth error"):
        parse_redirect_url(
            Brand.BOSCH, f"Failed to launch '{error}' because", expected_state=STATE
        )


@pytest.mark.parametrize(
    "pasted",
    [
        "c0de.one-0123456789",
        "  'c0de.one-0123456789'  ",
        "code=c0de.one-0123456789",
        "?code=c0de.one-0123456789",
    ],
)
def test_only_a_code_is_refused_with_its_own_error(pasted: str) -> None:
    with pytest.raises(OAuthCodeWithoutAddress):
        parse_redirect_url(Brand.BOSCH, pasted, expected_state=STATE)
    # It is still an invalid redirect for everything that handles those.
    assert issubclass(OAuthCodeWithoutAddress, OAuthRedirectError)


@pytest.mark.parametrize(
    "pasted",
    [
        "",
        "short",
        "https://example.test/callback?code=c",
        f"code=c0de.one&state={STATE}",
        "Failed to launch because",
    ],
)
def test_other_texts_stay_an_ordinary_invalid_address(pasted: str) -> None:
    with pytest.raises(OAuthRedirectError) as raised:
        parse_redirect_url(Brand.BOSCH, pasted, expected_state=STATE)
    assert not isinstance(raised.value, OAuthCodeWithoutAddress)


def test_the_flow_consumes_a_console_line_once() -> None:
    flow = OAuthFlow.create(Brand.BOSCH, now=100.0)
    address = f"{Brand.BOSCH.redirect_uri}?code=c&state={flow.context.state}"
    with pytest.raises(OAuthCodeWithoutAddress):
        flow.consume_redirect("c0de.one-0123456789", now=101.0)
    grant = flow.consume_redirect(f"Failed to launch '{address}' because", now=102.0)
    assert grant.code == "c"


async def test_setup_accepts_the_whole_console_line(hass, backend) -> None:
    manager = hass.config_entries.flow
    result = await manager.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await manager.async_configure(result["flow_id"], {"next_step_id": "cloud"})
    result = await app_account(manager, result)
    first = await manager.async_configure(result["flow_id"], {"brand": "buderus"})
    address = _redirect_from_result(first, Brand.BUDERUS)
    result = await manager.async_configure(
        first["flow_id"],
        {
            CONF_REDIRECT_URL: f"Failed to launch '{address}' because the scheme"
            " does not have a registered handler."
        },
    )
    assert result["step_id"] == "gateways"
    backend.oauth.assert_awaited_once()


async def test_setup_names_a_pasted_code_and_keeps_the_link(hass, backend) -> None:
    manager = hass.config_entries.flow
    result = await manager.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await manager.async_configure(result["flow_id"], {"next_step_id": "cloud"})
    result = await app_account(manager, result)
    first = await manager.async_configure(result["flow_id"], {"brand": "buderus"})
    result = await manager.async_configure(
        first["flow_id"], {CONF_REDIRECT_URL: "one-time-code-0123"}
    )
    assert result["step_id"] == "auth"
    assert result["errors"] == {"base": "code_without_address"}
    assert result["description_placeholders"]["redirect_scheme"]
    link = first["description_placeholders"]["authorization_url"]
    assert result["description_placeholders"]["authorization_url"] == link
    backend.oauth.assert_not_awaited()
    result = await manager.async_configure(
        first["flow_id"],
        {CONF_REDIRECT_URL: _redirect_from_result(first, Brand.BUDERUS)},
    )
    assert result["step_id"] == "gateways"


async def test_options_sign_in_names_a_pasted_code(hass, backend) -> None:
    entry = empty_entry(hass)
    first = await connect_dialog(hass, entry, authenticate=False)
    manager = hass.config_entries.options
    result = await manager.async_configure(
        first["flow_id"], {CONF_REDIRECT_URL: "code=one-time-code-0123"}
    )
    assert result["step_id"] == "cloud_auth"
    assert result["errors"] == {"base": "code_without_address"}
    backend.oauth.assert_not_awaited()
    await hass.async_block_till_done()
    attempts = await cloud_sign_in_history(hass, entry.entry_id).async_attempts()
    assert [(a["step"], a["error"]) for a in attempts] == [
        ("redirect_submitted", "code_without_address")
    ]
    assert "one-time-code-0123" not in json.dumps(attempts)
    address = _redirect_from_result(first, Brand.BUDERUS)
    result = await manager.async_configure(
        first["flow_id"], {CONF_REDIRECT_URL: f"Connecting to '{address}' violates"}
    )
    assert result["step_id"] == "cloud_select"


async def test_a_line_with_the_sign_in_page_and_the_app_address_is_used(
    hass, backend
) -> None:
    """Both addresses pasted: the app address wins over the page hint."""
    manager = hass.config_entries.flow
    result = await manager.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await manager.async_configure(result["flow_id"], {"next_step_id": "cloud"})
    result = await app_account(manager, result)
    first = await manager.async_configure(result["flow_id"], {"brand": "buderus"})
    address = _redirect_from_result(first, Brand.BUDERUS)
    result = await manager.async_configure(
        first["flow_id"],
        {
            CONF_REDIRECT_URL: "https://singlekey-id.com/redirection?f=1 "
            f"Failed to launch '{address}' because"
        },
    )
    assert result["step_id"] == "gateways"


async def test_the_sign_in_page_alone_still_gets_its_hint(hass, backend) -> None:
    manager = hass.config_entries.flow
    result = await manager.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await manager.async_configure(result["flow_id"], {"next_step_id": "cloud"})
    result = await app_account(manager, result)
    first = await manager.async_configure(result["flow_id"], {"brand": "buderus"})
    result = await manager.async_configure(
        first["flow_id"],
        {CONF_REDIRECT_URL: "https://singlekey-id.com/redirection?f=1"},
    )
    assert result["errors"] == {"base": "singlekey_page"}


HEX = "0123456789abcdef" * 4


@pytest.mark.parametrize("cut", [HEX, f"{HEX}-", HEX.upper()])
def test_a_code_cut_before_its_final_digit_is_completed(cut: str) -> None:
    """The codes end in "-1"; a copy that lost it is completed (P21.1)."""
    address = f"{Brand.BOSCH.redirect_uri}?code={cut}&state={STATE}"
    code = parse_redirect_url(Brand.BOSCH, address, expected_state=STATE)
    assert code == f"{cut.removesuffix('-')}-1"
    # The state check still comes first.
    with pytest.raises(OAuthStateMismatch):
        parse_redirect_url(Brand.BOSCH, address, expected_state="other")


@pytest.mark.parametrize(
    "code", [f"{HEX}-1", f"{HEX}-2", "c0de.one", "0123456789abcdef", f"{HEX}x"]
)
def test_other_codes_stay_as_they_are(code: str) -> None:
    address = f"{Brand.BOSCH.redirect_uri}?code={code}&state={STATE}"
    assert parse_redirect_url(Brand.BOSCH, address, expected_state=STATE) == code


def test_the_sign_in_dialog_names_the_network_method_without_a_message() -> None:
    package = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
    for name, word in (
        ("strings.json", "or does not appear, sign in again with the [network method]"),
        (
            "translations/de.json",
            "oder erscheint sie nicht, melde dich mit der [Netzwerk-Methode]",
        ),
    ):
        strings = json.loads((package / name).read_text("utf-8"))
        assert word in strings["config"]["step"]["auth"]["description"]
        assert word in strings["options"]["step"]["cloud_auth"]["description"]
