"""OA-UX-15, OA-UX-20: the guide "Not sure which access?" of the setup
(Plan 6.2, N6).

The expected recommendations are written out by hand from the rule of
recommendation of the plan (6.2), not derived from access_matrix.py. The
guide is dark until the Open Web API is switched on (Plan 7.1): the tests
switch its menu entry on, and stand in for the registry row of the Open Web
API and its first setup step, which later packages add.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Iterator
from dataclasses import replace
from types import MappingProxyType
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_USER
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.translation import async_get_translations

from custom_components.bosch_buderus_heating import access_guide_flow as guide
from custom_components.bosch_buderus_heating import access_matrix, access_types
from custom_components.bosch_buderus_heating.access_matrix import (
    ACCESS_MATRIX,
    GLOSSARY,
    GuideAnswers,
    Recommendation,
    recommend,
)
from custom_components.bosch_buderus_heating.access_types import AccessType
from custom_components.bosch_buderus_heating.cloud_auth_flow import (
    DOCS_SITE_URL,
    DOCS_SITE_URL_DE,
)
from custom_components.bosch_buderus_heating.config_flow import (
    BoschBuderusConfigFlow,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.ha_schema import validation as vol
from tests.helpers.cloud_kind import app_account

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

# Gateway, in the heating app, same home network -> recommended mode, the
# alternatives below it (best first), reason. 5 x 2 x 3 = 30 rows.
ORACLE = [
    ("k40", True, "yes", "AL", ("OL", "L"), "app_and_local"),
    ("k40", True, "no", "A", ("O",), "other_network"),
    ("k40", True, "unknown", "A", ("O",), "other_network"),
    ("k40", False, "yes", "L", (), "local_without_app"),
    ("k40", False, "no", "A", (), "register_first"),
    ("k40", False, "unknown", "A", (), "register_first"),
    ("k30", True, "yes", "A", ("O",), "no_local_access"),
    ("k30", True, "no", "A", ("O",), "no_local_access"),
    ("k30", True, "unknown", "A", ("O",), "no_local_access"),
    ("k30", False, "yes", "A", (), "register_first"),
    ("k30", False, "no", "A", (), "register_first"),
    ("k30", False, "unknown", "A", (), "register_first"),
    ("k21", True, "yes", "A", (), "no_local_access"),
    ("k21", True, "no", "A", (), "no_local_access"),
    ("k21", True, "unknown", "A", (), "no_local_access"),
    ("k21", False, "yes", "A", (), "register_first"),
    ("k21", False, "no", "A", (), "register_first"),
    ("k21", False, "unknown", "A", (), "register_first"),
    ("icom", True, "yes", "AL", ("L",), "app_and_local"),
    ("icom", True, "no", "A", (), "other_network"),
    ("icom", True, "unknown", "A", (), "other_network"),
    ("icom", False, "yes", "L", (), "local_without_app"),
    ("icom", False, "no", "A", (), "register_first"),
    ("icom", False, "unknown", "A", (), "register_first"),
    ("unknown", True, "yes", "A", (), "unknown_gateway"),
    ("unknown", True, "no", "A", (), "unknown_gateway"),
    ("unknown", True, "unknown", "A", (), "unknown_gateway"),
    ("unknown", False, "yes", "A", (), "unknown_gateway"),
    ("unknown", False, "no", "A", (), "unknown_gateway"),
    ("unknown", False, "unknown", "A", (), "unknown_gateway"),
]
GO = {
    "AL": "go_app_local",
    "A": "go_app",
    "OL": "go_open_web_api_local",
    "O": "go_open_web_api",
    "L": "go_local",
}
OPEN_WEB_API_MODES = frozenset({"O", "OL"})
FIRST_PAGE = ["cloud", "cloud_local", "local_only"]


def _row_id(row: tuple[Any, ...]) -> str:
    gateway, in_app, home = row[:3]
    return f"{gateway}-{'app' if in_app else 'no_app'}-{home}"


@pytest.fixture
def shown(monkeypatch: pytest.MonkeyPatch) -> None:
    """The menu entry of the guide on the first page, whatever the registry
    offers (offered since OA-ON)."""
    monkeypatch.setattr(guide, "access_guide_shown", lambda: True)


@pytest.fixture
def requests() -> Iterator[list[Any]]:
    """A spy on every HTTP request of the test; a request fails the step."""
    calls: list[Any] = []

    async def spy(self: aiohttp.ClientSession, *args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        raise AssertionError(f"the guide sent a request: {args}")

    with patch.object(aiohttp.ClientSession, "_request", spy):
        yield calls


def _open_web_api_row(*, offered: bool) -> AccessType:
    return AccessType(
        kind="open_web_api",
        role_in_plant="cloud",
        adapters=MappingProxyType({}),
        target_kinds=(),
        credentials_schema="open_web_api_key",
        driver_factory="open_web_api",
        credential_step="open_web_api_intro",
        offered=offered,
    )


def _register(monkeypatch: pytest.MonkeyPatch, *, offered: bool) -> list[Any]:
    """Stand in for the registry row of the Open Web API (OA-3) and its first
    setup step (OA-4b); returns what that step saw of the flow."""
    rows = dict(access_types.ACCESS_TYPES)
    rows["open_web_api"] = _open_web_api_row(offered=offered)
    monkeypatch.setattr(access_types, "ACCESS_TYPES", MappingProxyType(rows))
    seen: list[Any] = []

    async def intro(self: BoschBuderusConfigFlow, user_input: Any = None) -> Any:
        seen.append((self._then_local, self.access_guide_choice))
        return self.async_show_form(
            step_id="open_web_api_intro", data_schema=vol.Schema({})
        )

    monkeypatch.setattr(
        BoschBuderusConfigFlow, "async_step_open_web_api_intro", intro, raising=False
    )
    return seen


def _unregister(monkeypatch: pytest.MonkeyPatch) -> None:
    """A registry without the row of the Open Web API (as before OA-3)."""
    rows = dict(access_types.ACCESS_TYPES)
    del rows["open_web_api"]
    monkeypatch.setattr(access_types, "ACCESS_TYPES", MappingProxyType(rows))


@pytest.fixture
def offered(monkeypatch: pytest.MonkeyPatch) -> list[Any]:
    return _register(monkeypatch, offered=True)


async def _start(hass) -> Any:
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )


async def _choose(hass, result: Any, step: str) -> Any:
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": step}
    )


async def _result_page(hass, gateway: str, in_app: bool, home: str) -> Any:
    result = await _choose(hass, await _start(hass), "access_guide")
    result = await _choose(hass, result, "access_guide_questions")
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "gateway": gateway,
            "in_app": "yes" if in_app else "no",
            "home_network": home,
        },
    )


def _flow(hass, result: Any) -> BoschBuderusConfigFlow:
    return hass.config_entries.flow._progress[result["flow_id"]]


async def _rendered(hass, language: str, result: Any) -> str:
    texts = await async_get_translations(hass, language, "config", [DOMAIN])
    text = texts[f"component.{DOMAIN}.config.step.{result['step_id']}.description"]
    return text.format(**result["description_placeholders"])


# ---------------------------------------------------------------- OA-UX-15


def test_oa_ux_15_the_table_has_every_combination_once() -> None:
    """OA-UX-15: the handwritten table covers 5 gateways x 2 x 3 answers."""
    combinations = [row[:3] for row in ORACLE]
    assert len(combinations) == len(set(combinations)) == 30
    assert set(combinations) == set(
        itertools.product(
            ("k40", "k30", "k21", "icom", "unknown"),
            (True, False),
            ("yes", "no", "unknown"),
        )
    )


@pytest.mark.parametrize("row", ORACLE, ids=_row_id)
def test_oa_ux_15_the_recommendation_follows_the_handwritten_table(
    row: tuple[Any, ...],
) -> None:
    """OA-UX-15: recommend() gives the mode, the alternatives and the reason
    of the rule of recommendation (Plan 6.2) for every combination."""
    gateway, in_app, home, mode, alternatives, reason = row
    assert recommend(GuideAnswers(gateway, in_app, home)) == Recommendation(
        mode, reason, alternatives
    )


def test_oa_ux_15_every_recommendation_is_possible_by_the_matrix() -> None:
    """OA-UX-15: the recommended mode and each alternative are offered by the
    matrix for the gateway (the app account, for an unknown one, by every
    class); the Open Web API is never the recommendation, and iCom and K21
    never get it, not even as an alternative."""
    for gateway, in_app, home in itertools.product(
        (*access_matrix.GUIDE_GATEWAYS, "other", "K40"), (True, False), ("yes", "no")
    ):
        found = recommend(GuideAnswers(gateway, in_app, home))
        assert found.mode not in OPEN_WEB_API_MODES
        classes = (
            [gateway]
            if gateway in ("k40", "k30", "k21", "icom")
            else list(ACCESS_MATRIX)
        )
        for mode in (found.mode, *found.alternatives):
            assert all(ACCESS_MATRIX[item][mode].offered for item in classes), (
                gateway,
                mode,
            )
        if gateway in ("icom", "k21"):
            assert not OPEN_WEB_API_MODES & {found.mode, *found.alternatives}


@pytest.mark.parametrize("row", ORACLE, ids=_row_id)
async def test_oa_ux_15_the_result_page_lists_the_table(
    hass, shown, offered, requests, row: tuple[Any, ...]
) -> None:
    """OA-UX-15: the result page shows the recommended way first and the
    alternatives below it, then "Back", with the sentence and the reason of
    the recommendation; no request is sent."""
    gateway, in_app, home, mode, alternatives, reason = row
    result = await _result_page(hass, gateway, in_app, home)
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "access_guide_result"
    assert result["menu_options"] == [
        GO[mode],
        *(GO[item] for item in alternatives),
        "user",
    ]
    placeholders = result["description_placeholders"]
    assert placeholders["recommendation"] == guide.recommendation_text("en", mode)
    assert placeholders["reason"] == guide.reason_text("en", reason)
    assert placeholders["hints"] == ""
    assert requests == []


# ---------------------------------------------------------------- OA-UX-20


async def test_oa_ux_20_the_first_page_offers_the_guide_only_while_it_is_shown(
    hass, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-UX-20: switched on with the Open Web API (OA-ON): as the registry
    offers it, the guide is the last entry, so switching on the Open Web API
    cannot leave the guide out; without its row in the registry and with its
    row switched off the first page is as before."""
    assert guide.access_guide_shown()
    result = await _start(hass)
    assert result["menu_options"] == [*FIRST_PAGE, "access_guide"]
    hass.config_entries.flow.async_abort(result["flow_id"])
    _unregister(monkeypatch)
    assert not guide.access_guide_shown()
    result = await _start(hass)
    assert result["menu_options"] == FIRST_PAGE
    hass.config_entries.flow.async_abort(result["flow_id"])
    _register(monkeypatch, offered=False)
    result = await _start(hass)
    assert result["menu_options"] == FIRST_PAGE
    hass.config_entries.flow.async_abort(result["flow_id"])
    _register(monkeypatch, offered=True)
    assert guide.access_guide_shown()
    result = await _start(hass)
    assert result["menu_options"] == [*FIRST_PAGE, "access_guide"]


async def test_oa_ux_20_back_leads_to_the_first_page_from_every_step(
    hass, shown, requests
) -> None:
    """OA-UX-20: "Back" leads to the first page from the overview, the
    questions and the result."""
    overview = await _choose(hass, await _start(hass), "access_guide")
    assert overview["menu_options"][-1] == "user"
    first = await _choose(hass, overview, "user")
    assert first["step_id"] == "user"
    assert first["menu_options"] == [*FIRST_PAGE, "access_guide"]
    questions = await _choose(
        hass, await _choose(hass, first, "access_guide"), "access_guide_questions"
    )
    assert questions["step_id"] == "access_guide_questions"
    assert questions["last_step"] is False
    assert [str(key) for key in questions["data_schema"].schema][-1] == "back"
    first = await hass.config_entries.flow.async_configure(
        questions["flow_id"],
        {"gateway": "k40", "in_app": "yes", "home_network": "yes", "back": True},
    )
    assert first["type"] is FlowResultType.MENU and first["step_id"] == "user"
    result = await _result_page(hass, "k30", True, "no")
    assert result["menu_options"][-1] == "user"
    first = await _choose(hass, result, "user")
    assert first["step_id"] == "user"
    assert requests == []


@pytest.mark.parametrize(
    ("answers", "go", "step", "then_local", "choice"),
    [
        (None, "go_app", "cloud", False, ("A", None)),
        (("k40", True, "yes"), "go_app_local", "cloud", True, ("AL", "k40")),
        (("k40", True, "yes"), "go_local", "local_only_entry", None, ("L", "k40")),
        (("k30", True, "no"), "go_app", "cloud", False, ("A", "k30")),
        (("icom", False, "yes"), "go_local", "p16_icom_local", None, ("L", "icom")),
        (None, "go_local", "local_only", None, ("L", None)),
        (None, "go_open_web_api", "open_web_api_intro", False, ("O", None)),
        (
            ("k40", True, "yes"),
            "go_open_web_api_local",
            "open_web_api_intro",
            True,
            ("OL", "k40"),
        ),
        (
            ("k30", True, "yes"),
            "go_open_web_api",
            "open_web_api_intro",
            False,
            ("O", "k30"),
        ),
    ],
)
async def test_oa_ux_20_one_click_leads_into_each_setup(
    hass,
    shown,
    offered,
    requests,
    monkeypatch: pytest.MonkeyPatch,
    answers: tuple[Any, ...] | None,
    go: str,
    step: str,
    then_local: bool | None,
    choice: tuple[str, str | None],
) -> None:
    """OA-UX-20: one click on the overview or the result leads straight into
    the setup step of the way (the sign-in of its cloud access, the local
    setup of the gateway answered), past the first page; the flow keeps the
    mode and the gateway, so nothing is asked again."""

    async def local_only_entry(self: BoschBuderusConfigFlow) -> Any:
        return self.async_abort(reason="local_only_entry")

    monkeypatch.setattr(
        BoschBuderusConfigFlow, "_create_local_only_entry", local_only_entry
    )
    if answers is None:
        page = await _choose(hass, await _start(hass), "access_guide")
    else:
        page = await _result_page(hass, *answers)
    assert go in page["menu_options"]
    flow = _flow(hass, page)
    result = await _choose(hass, page, go)
    assert result.get("step_id", result.get("reason")) == step
    assert flow.access_guide_choice == guide.GuideChoice(*choice)
    if then_local is not None:
        assert flow._then_local is then_local
    if step == "open_web_api_intro":
        assert offered == [(then_local, guide.GuideChoice(*choice))]
    assert requests == []


async def test_oa_ux_20_the_overview_forgets_the_gateway_answered_before(
    hass, shown, requests, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-UX-20: after the questions and "Back" the overview no longer knows
    the gateway: "local access only" there leads to the choice of the gateway
    instead of setting up the K40 answered before."""

    async def local_only_entry(self: BoschBuderusConfigFlow) -> Any:
        return self.async_abort(reason="local_only_entry")

    monkeypatch.setattr(
        BoschBuderusConfigFlow, "_create_local_only_entry", local_only_entry
    )
    result = await _result_page(hass, "k40", False, "yes")
    assert result["menu_options"][0] == "go_local"
    first = await _choose(hass, result, "user")
    overview = await _choose(hass, first, "access_guide")
    flow = _flow(hass, overview)
    result = await _choose(hass, overview, "go_local")
    assert result["type"] is FlowResultType.MENU
    assert result["step_id"] == "local_only"
    assert flow.access_guide_choice == guide.GuideChoice("L", None)
    assert requests == []


async def test_oa_ux_20_after_the_jump_the_setup_goes_on_as_from_the_first_page(
    hass, shown, requests
) -> None:
    """OA-UX-20: after "cloud and local with the app account" the brand form
    leads to the same sign-in as after the first page: no further question
    about the kind of cloud access."""
    page = await _result_page(hass, "k40", True, "yes")
    from_guide = await _choose(hass, page, "go_app_local")
    from_guide = await hass.config_entries.flow.async_configure(
        from_guide["flow_id"], {"brand": "buderus"}
    )
    first = await _choose(hass, await _start(hass), "cloud_local")
    # The first page asks how to sign in (OA-ON); the guide already did.
    first = await app_account(hass.config_entries.flow, first)
    first = await hass.config_entries.flow.async_configure(
        first["flow_id"], {"brand": "buderus"}
    )
    assert from_guide["type"] is first["type"] is FlowResultType.FORM
    assert from_guide["step_id"] == first["step_id"] == "auth"
    assert _flow(hass, from_guide)._then_local is _flow(hass, first)._then_local is True
    assert requests == []


@pytest.mark.parametrize("registered", [False, True], ids=["no_row", "row_off"])
async def test_oa_ux_20_without_the_switch_the_guide_names_no_open_web_api(
    hass, shown, requests, monkeypatch: pytest.MonkeyPatch, registered: bool
) -> None:
    """OA-UX-20 (with OA-UX-18): while the registry does not offer the Open
    Web API (no row, a row switched off), neither the overview nor any
    result offers or names it, and its steps lead back to the overview
    instead of its setup."""
    if registered:
        seen = _register(monkeypatch, offered=False)
    else:
        _unregister(monkeypatch)
    overview = await _choose(hass, await _start(hass), "access_guide")
    assert overview["menu_options"] == [
        "access_guide_questions",
        "go_app",
        "go_local",
        "user",
    ]
    assert overview["description_placeholders"]["open_web_api"] == ""
    for language in ("en", "de"):
        rendered = await _rendered(hass, language, overview)
        assert "Open Web API" not in rendered
        # The page names no number of accesses it would not show.
        assert not re.search(r"(?i)\b(?:two|three|zwei|drei)\b", rendered)
    for gateway, in_app, home, mode, alternatives, _ in ORACLE:
        result = await _result_page(hass, gateway, in_app, home)
        assert result["menu_options"] == [
            *(
                GO[item]
                for item in (mode, *alternatives)
                if item not in OPEN_WEB_API_MODES
            ),
            "user",
        ]
        assert "Open Web API" not in await _rendered(hass, "en", result)
    flow = _flow(hass, result)
    for step in (
        flow.async_step_go_open_web_api,
        flow.async_step_go_open_web_api_local,
    ):
        shown_again = await step()
        assert shown_again["step_id"] == "access_guide"
        assert flow.access_guide_choice is None
    if registered:
        assert seen == []
    assert requests == []


async def test_oa_ux_20_the_overview_names_the_facts_of_the_matrix(
    hass, shown, offered, requests
) -> None:
    """OA-UX-20: the overview lists the three accesses with pros and cons;
    the gateways, the polling and the number of settings of the Open Web API
    and the gateways of the local access come from the matrix, the link
    leads to the explainer of the documentation in the language of the
    system."""
    overview = await _choose(hass, await _start(hass), "access_guide")
    assert overview["menu_options"] == [
        "access_guide_questions",
        "go_app",
        "go_open_web_api",
        "go_local",
        "user",
    ]
    placeholders = overview["description_placeholders"]
    assert placeholders["local_gateways"] == "K40/K40RF (MX400), iCom"
    assert placeholders["explainer_url"] == (
        "https://softwareschmied.github.io/ha-bosch-buderus-heating/"
        "get-started/choose-access/"
    )
    english = await _rendered(hass, "en", overview)
    for part in (
        "**App account (SingleKey ID)**",
        "**Open Web API**",
        "**Local access only**",
        "Only K40/K40RF (MX400), K30/K30RF (MX300);",
        "up to 10 main settings",
        "about every 15 minutes",
        "daily requests",
        "Only with K40/K40RF (MX400), iCom;",
        "(https://softwareschmied.github.io/ha-bosch-buderus-heating/"
        "get-started/choose-access/)",
    ):
        assert part in english, part
    assert english.count("- Pro:") == 5 and english.count("- Con:") == 5
    hass.config.language = "de"
    overview = await _choose(hass, await _start(hass), "access_guide")
    german = await _rendered(hass, "de", overview)
    for part in (
        "**App-Konto (SingleKey ID)**",
        "bis zu 10 Haupteinstellungen",
        "etwa alle 15 Minuten",
        "Anfragen des Tages",
        "Nur mit K40/K40RF (MX400), iCom;",
        "(https://softwareschmied.github.io/ha-bosch-buderus-heating/de/"
        "get-started/choose-access/)",
    ):
        assert part in german, part
    assert requests == []


async def test_oa_ux_20_the_placeholders_match_every_translation(
    hass, shown, offered, caplog: pytest.LogCaptureFixture
) -> None:
    """OA-UX-20: each page of the guide fills exactly the placeholders of its
    texts, so Home Assistant shows no page in another language instead."""
    texts = await async_get_translations(hass, "en", "config", [DOMAIN])
    overview = await _choose(hass, await _start(hass), "access_guide")
    result = await _result_page(hass, "k40", True, "yes")
    for page in (overview, result):
        text = texts[f"component.{DOMAIN}.config.step.{page['step_id']}.description"]
        assert set(re.findall(r"\{(\w+)\}", text)) == set(
            page["description_placeholders"]
        )
    for language in ("de", "fr", "sk"):
        await async_get_translations(hass, language, "config", [DOMAIN])
    assert "Validation of translation placeholders" not in caplog.text


def test_oa_ux_20_every_way_has_its_texts() -> None:
    """OA-UX-20: every mode has a sentence and every reason a text, distinct
    and in German and English; the texts use only the fixed words (OA-D-10)."""
    for language in ("en", "de"):
        sentences = [guide.recommendation_text(language, mode) for mode in GO]
        reasons = [
            guide.reason_text(language, reason)
            for reason in access_matrix.GUIDE_REASONS
        ]
        assert len(set(sentences)) == 5 and len(set(reasons)) == 6
    assert guide.reason_text("de", "app_and_local") != guide.reason_text(
        "en", "app_and_local"
    )
    english = [
        *(guide.recommendation_text("en", mode) for mode in GO),
        *(guide.reason_text("en", reason) for reason in access_matrix.GUIDE_REASONS),
    ]
    german = [
        *(guide.recommendation_text("de", mode) for mode in GO),
        *(guide.reason_text("de", reason) for reason in access_matrix.GUIDE_REASONS),
    ]
    for texts, field in ((english, "check_en"), (german, "check_de")):
        for term in GLOSSARY:
            for pattern in (*getattr(term, field), *term.check_all):
                assert not [text for text in texts if re.search(pattern, text)], (
                    term.key
                )


async def test_oa_ux_20_the_hints_of_the_matrix_appear_with_their_mode(
    hass, shown, offered, requests, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-UX-20 (hook for OA-RES): a hint of a matrix cell shows below its
    access on the overview (once, for all gateways that have it) and on a
    result that recommends this mode for this gateway; a cell without a hint
    shows none."""
    rows = {gateway: dict(row) for gateway, row in ACCESS_MATRIX.items()}
    for gateway in ("k40", "k30"):
        rows[gateway]["A"] = replace(rows[gateway]["A"], hint="test_hint")
    monkeypatch.setattr(
        access_matrix,
        "ACCESS_MATRIX",
        MappingProxyType({key: MappingProxyType(row) for key, row in rows.items()}),
    )
    monkeypatch.setattr(
        access_matrix,
        "HINT_TEXTS",
        MappingProxyType({"test_hint": ("Tipp für den Test", "Tip for the test")}),
    )
    assert access_matrix.guide_hints("A") == ("test_hint",)
    assert access_matrix.guide_hints("L") == ()
    overview = await _choose(hass, await _start(hass), "access_guide")
    placeholders = overview["description_placeholders"]
    assert placeholders["app_account_hints"] == "\n\nTip for the test"
    assert placeholders["local_hints"] == ""
    assert (await _rendered(hass, "en", overview)).count("Tip for the test") == 1
    with_hint = await _result_page(hass, "k30", True, "no")
    assert with_hint["description_placeholders"]["hints"] == "\n\nTip for the test"
    without = await _result_page(hass, "k21", True, "no")
    assert without["description_placeholders"]["hints"] == ""
    assert guide.hint_lines("de", ("test_hint",)) == "\n\nTipp für den Test"
    assert guide.hint_lines("en", ("unknown_hint",)) == ""
    assert requests == []


def test_oa_ux_20_the_gateways_are_named_as_in_the_dialogs() -> None:
    """OA-UX-20: the labels of the classes of gateways and the explainer
    link of both languages."""
    assert [access_matrix.gateway_label(item) for item in ("k40", "k30", "k21")] == [
        "K40/K40RF (MX400)",
        "K30/K30RF (MX300)",
        "K21/K21RF (MX210)",
    ]
    assert access_matrix.gateway_label("icom") == "iCom"
    assert access_matrix.gateway_label("other") == "other"
    assert access_matrix.guide_gateways("O") == ("k40", "k30")
    assert guide.overview_placeholders("de")["explainer_url"] == (
        DOCS_SITE_URL_DE + guide.EXPLAINER_PATH
    )
    assert guide.overview_placeholders("sv")["explainer_url"] == (
        DOCS_SITE_URL + guide.EXPLAINER_PATH
    )


async def test_oa_ux_20_a_result_without_answers_shows_the_overview(
    hass, shown
) -> None:
    """OA-UX-20: the result step without answers (no question answered)
    shows the overview."""
    page = await _choose(hass, await _start(hass), "access_guide")
    flow = _flow(hass, page)
    assert (await flow.async_step_access_guide_result())["step_id"] == "access_guide"
