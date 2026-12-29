"""OA-DOC: the documentation of the Open Web API and the explainer
"Which access suits me?" (catalog OA-D-01 to OA-D-09).

The explainer on the website (website/src/components/AccessGuide.astro) reads
website/src/data/access-matrix.json. That file is written from
access_matrix (the matrix and recommend()) and from the texts of the
guide in the setup dialog, so dialog and explainer ask the same questions and
give the same recommendation. After a change of the matrix or of these texts
write it again with write_access_guide_data() of this module, for example::

    python -c "import tests.test_docs_access_guide as t; t.write_access_guide_data()"
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
import yaml

from custom_components.bosch_buderus_heating import access_matrix as matrix
from custom_components.bosch_buderus_heating.access_guide_flow import (
    reason_text,
    recommendation_text,
)
from tests.test_access_guide import ORACLE

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
WEBSITE = ROOT / "website"
DATA = WEBSITE / "src" / "data" / "access-matrix.json"
COMPONENT = WEBSITE / "src" / "components" / "AccessGuide.astro"
PAGES = json.loads((WEBSITE / "pages.json").read_text(encoding="utf-8"))
TRANSLATIONS = ROOT / "custom_components" / "bosch_buderus_heating" / "translations"
MARKER = re.compile(r"^<!--\s*site:([\w-]+)\s*-->\s*$", re.MULTILINE)
PORTAL = "developer.bosch-homecomfortgroup.com"

# The answer of the optional fourth question -> the kind of cloud access it
# prefers (None: no cloud, the local access).
PREFERENCES: dict[str, str | None] = {
    "app": "singlekey_cloud",
    "key": "open_web_api",
    "none": None,
}
# The pages of the website a mode is set up on (below the site of the
# language); the local access by gateway.
SETUP_PAGES: dict[str, Any] = {
    matrix.MODE_APP_LOCAL: "get-started/add-integration/",
    matrix.MODE_APP: "get-started/add-integration/",
    matrix.MODE_OPEN_WEB_API_LOCAL: "get-started/open-web-api-key/",
    matrix.MODE_OPEN_WEB_API: "get-started/open-web-api-key/",
    matrix.MODE_LOCAL: {
        matrix.GATEWAY_K40: "local/k40/",
        matrix.GATEWAY_ICOM: "local/icom/",
        "default": "local/",
    },
}
# The texts of the explainer the dialog does not have: the optional fourth
# question (Plan 6.9) and the names of the five ways.
OWN_TEXTS: dict[str, dict[str, Any]] = {
    "en": {
        "optional": "Optional: how should Home Assistant sign in?",
        "preference": "How should Home Assistant sign in to the manufacturer's cloud?",
        "preference_hint": (
            "Both cloud ways need a SingleKey ID and the system in the heating "
            "app. The answer changes only the order of the alternatives."
        ),
        "preferences": {
            "": "No preference",
            "app": "With my app account",
            "key": "With a key of my own (Open Web API)",
            "none": "Not at all",
        },
        "alternatives": "Alternatives",
        "mode_names": {
            "L": "local access only",
            "AL": "app account and local access",
            "OL": "Open Web API and local access",
            "A": "app account",
            "O": "Open Web API",
        },
    },
    "de": {
        "optional": "Optional: Wie soll sich Home Assistant anmelden?",
        "preference": "Wie soll sich Home Assistant bei der Hersteller-Cloud anmelden?",
        "preference_hint": (
            "Beide Cloud-Wege brauchen eine SingleKey ID und die Anlage in der "
            "Heizungs-App. Die Antwort ändert nur die Reihenfolge der "
            "Alternativen."
        ),
        "preferences": {
            "": "Keine Vorliebe",
            "app": "Mit meinem App-Konto",
            "key": "Mit einem eigenen Schlüssel (Open Web API)",
            "none": "Gar nicht",
        },
        "alternatives": "Alternativen",
        "mode_names": {
            "L": "nur lokaler Zugang",
            "AL": "App-Konto und lokaler Zugang",
            "OL": "Open Web API und lokaler Zugang",
            "A": "App-Konto",
            "O": "Open Web API",
        },
    },
}
_GO = {
    "AL": "go_app_local",
    "A": "go_app",
    "OL": "go_open_web_api_local",
    "O": "go_open_web_api",
    "L": "go_local",
}


def ordered(alternatives: tuple[str, ...], preference: str) -> list[str]:
    """The alternatives in the order of the fourth answer: those of the
    preferred kind first, the others after them, each in their own order."""
    if not preference:
        return list(alternatives)
    kind = PREFERENCES[preference]
    first = [mode for mode in alternatives if matrix.ACCESS_MODES[mode].cloud == kind]
    return first + [mode for mode in alternatives if mode not in first]


def _texts(language: str) -> dict[str, Any]:
    data = json.loads((TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8"))
    step = data["config"]["step"]
    questions = step["access_guide_questions"]
    result = step["access_guide_result"]["menu_options"]
    return {
        "title": questions["title"],
        "description": questions["description"],
        "questions": {
            name: questions["data"][name]
            for name in ("gateway", "in_app", "home_network")
        },
        "hints": {
            name: questions["data_description"][name]
            for name in ("gateway", "home_network")
        },
        "gateways": data["selector"]["access_guide_gateway"]["options"],
        "answers": data["selector"]["access_guide_answer"]["options"],
        "recommendation": {
            mode: recommendation_text(language, mode) for mode in matrix.MODES
        },
        "reasons": {
            reason: reason_text(language, reason) for reason in matrix.GUIDE_REASONS
        },
        "hint_texts": {
            hint: german if language == "de" else english
            for hint, (german, english) in matrix.HINT_TEXTS.items()
        },
        "setup": {mode: result[_GO[mode]] for mode in matrix.MODES},
        **OWN_TEXTS[language],
    }


def access_guide_data() -> dict[str, Any]:
    """The data of the explainer, from the matrix and the texts of the guide."""
    recommendations: dict[str, Any] = {}
    for gateway in matrix.GUIDE_GATEWAYS:
        for in_app in (matrix.ANSWER_YES, matrix.ANSWER_NO):
            for home in matrix.HOME_NETWORK_ANSWERS:
                found = matrix.recommend(
                    matrix.GuideAnswers(gateway, in_app == matrix.ANSWER_YES, home)
                )
                recommendations[f"{gateway}|{in_app}|{home}"] = {
                    "mode": found.mode,
                    "reason": found.reason,
                    "hint": found.hint,
                    "alternatives": {
                        preference: ordered(found.alternatives, preference)
                        for preference in ("", *PREFERENCES)
                    },
                }
    return {
        "comment": (
            "Written from access_matrix.py and the texts of the setup dialog by "
            "tests/test_docs_access_guide.py; do not edit by hand."
        ),
        "modes": list(matrix.MODES),
        "matrix": {
            gateway: {mode: cell.offered for mode, cell in row.items()}
            for gateway, row in matrix.ACCESS_MATRIX.items()
        },
        "guide": {
            "gateways": list(matrix.GUIDE_GATEWAYS),
            "in_app": [matrix.ANSWER_YES, matrix.ANSWER_NO],
            "home_network": list(matrix.HOME_NETWORK_ANSWERS),
            "preferences": ["", *PREFERENCES],
            "default": {
                "gateway": matrix.GUIDE_UNKNOWN,
                "in_app": matrix.ANSWER_YES,
                "home_network": matrix.GUIDE_UNKNOWN,
                "preference": "",
            },
            "recommendations": recommendations,
        },
        "setup_pages": SETUP_PAGES,
        "texts": {language: _texts(language) for language in ("en", "de")},
    }


def write_access_guide_data() -> None:
    """Write website/src/data/access-matrix.json (not a test)."""
    DATA.parent.mkdir(parents=True, exist_ok=True)
    DATA.write_text(
        json.dumps(access_guide_data(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _pages() -> dict[str, dict[str, Any]]:
    return {page["slug"]: page for group in PAGES["groups"] for page in group["pages"]}


def _part(file: str, part: str | None) -> str:
    text = (DOCS / file).read_text(encoding="utf-8")
    if part is None:
        return text
    pieces = MARKER.split(text)
    return dict(zip(pieces[1::2], pieces[2::2], strict=True))[part]


def _published() -> dict[str, str]:
    """The text of every page source the website shows, by file and part."""
    texts: dict[str, str] = {}
    for page in _pages().values():
        for language in ("en", "de"):
            for source in page[language]["sources"]:
                for part in source.get("parts", [None]):
                    texts[f"{source['file']}#{part}"] = _part(source["file"], part)
    return texts


def _table(markdown: str, heading: str) -> list[list[str]]:
    """The body rows of the first table below a heading, as cells."""
    lines = markdown.split("\n")
    start = lines.index(heading)
    rows: list[list[str]] = []
    for line in lines[start + 1 :]:
        if line.startswith("|"):
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
        elif rows:
            break
    return rows[2:]


# ---------------------------------------------------------------------------
# OA-D-01, OA-D-09: the pages, the menu and the site build


@pytest.mark.parametrize(
    ("slug", "group", "files"),
    [
        (
            "get-started/choose-access",
            "get-started",
            ("access-guide.md", "access-guide.de.md"),
        ),
        (
            "get-started/open-web-api-key",
            "get-started",
            ("open-web-api.md", "open-web-api.de.md"),
        ),
        ("help/open-web-api", "help", ("open-web-api.md", "open-web-api.de.md")),
    ],
)
def test_oa_d_01_the_open_web_api_pages_exist_in_both_languages_in_the_menu(
    slug: str, group: str, files: tuple[str, str]
) -> None:
    """OA-D-01, OA-DOC-S01: the three new pages exist in English and German
    and stand in the menu (the sidebar is built from the groups)."""
    groups = {g["id"]: [p["slug"] for p in g["pages"]] for g in PAGES["groups"]}
    assert slug in groups[group]
    page = _pages()[slug]
    for language, file in zip(("en", "de"), files, strict=True):
        assert [source["file"] for source in page[language]["sources"]] == [file]
        assert (DOCS / file).is_file()


def test_oa_d_09_the_explainer_page_is_built_with_its_component() -> None:
    """OA-D-09, OA-DOC-S02: get-started/choose-access is in the sidebar of the
    built site: the page has its component, the sync writes index.mdx for it,
    the sidebar takes index.md or index.mdx, and the build checks the sidebar
    of every built page."""
    page = _pages()["get-started/choose-access"]
    assert page["component"] == "AccessGuide"
    assert COMPONENT.is_file()
    for file in ("access-guide.md", "access-guide.de.md"):
        text = (DOCS / file).read_text(encoding="utf-8")
        assert len(re.findall(r"(?m)^<!-- component -->$", text)) == 1, file
    sync = (WEBSITE / "scripts" / "sync-docs.mjs").read_text(encoding="utf-8")
    assert "'index.mdx' : 'index.md'" in sync
    config = (WEBSITE / "astro.config.mjs").read_text(encoding="utf-8")
    assert "['index.md', 'index.mdx']" in config
    build = json.loads((WEBSITE / "package.json").read_text(encoding="utf-8"))
    assert build["scripts"]["build"].endswith("&& node scripts/check-site.mjs")
    check = (WEBSITE / "scripts" / "check-site.mjs").read_text(encoding="utf-8")
    assert 'aria-current="page"' in check
    assert "data-component" in check
    assert 'data-component="AccessGuide"' in COMPONENT.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# OA-D-07: the explainer


def test_oa_d_07_the_data_of_the_explainer_is_written_from_the_matrix() -> None:
    """OA-D-07, OA-DOC-S03: website/src/data/access-matrix.json equals the
    data from access_matrix and the texts of the dialog."""
    assert json.loads(DATA.read_text(encoding="utf-8")) == access_guide_data(), (
        "write it again: see the docstring of this module"
    )


@pytest.mark.parametrize("row", ORACLE, ids=lambda row: "-".join(map(str, row[:3])))
def test_oa_d_07_the_explainer_recommends_like_the_handwritten_table(
    row: tuple[Any, ...],
) -> None:
    """OA-D-07, OA-DOC-S04: every combination of the three questions gives the
    recommendation of the table of OA-UX-15; the fourth answer only changes the
    order of the alternatives (K30 in the app with a key of its own: the Open
    Web API first)."""
    gateway, in_app, home, mode, alternatives, reason = row
    data = json.loads(DATA.read_text(encoding="utf-8"))
    found = data["guide"]["recommendations"][
        f"{gateway}|{'yes' if in_app else 'no'}|{home}"
    ]
    assert (found["mode"], found["reason"]) == (mode, reason)
    assert found["alternatives"][""] == list(alternatives)
    for preference, kind in PREFERENCES.items():
        order = found["alternatives"][preference]
        preferred = [m for m in alternatives if matrix.ACCESS_MODES[m].cloud == kind]
        rest = [m for m in alternatives if m not in preferred]
        assert order == preferred + rest, preference
    if gateway == "k30" and in_app:
        assert found["alternatives"]["key"][0] == "O"


def test_oa_d_07_the_explainer_asks_the_three_questions_and_sends_nothing() -> None:
    """OA-D-07, OA-DOC-S05: the component asks the three questions and the
    optional fourth one from the data, takes the recommendation from it, sends
    no request and has a dark mode."""
    source = COMPONENT.read_text(encoding="utf-8")
    assert "access-matrix.json" in source
    for name in ("gateway", "in_app", "home_network", "preference"):
        assert f"'{name}'" in source, name
    assert "recommendations[" in source
    assert "alternatives[" in source
    assert ":root[data-theme='dark']" in source
    for request in ("fetch(", "XMLHttpRequest", "sendBeacon", "WebSocket", "<form"):
        assert request not in source


_MODE_NAMES = {
    language: {name: mode for mode, name in texts["mode_names"].items()}
    for language, texts in OWN_TEXTS.items()
}
_WORDS: dict[str, dict[str, Any]] = {
    "en": {
        "yes": ["yes"],
        "no": ["no"],
        "no or I don't know": ["no", "unknown"],
        "any": ["yes", "no", "unknown"],
        "I don't know": "unknown",
    },
    "de": {
        "ja": ["yes"],
        "nein": ["no"],
        "nein oder weiß ich nicht": ["no", "unknown"],
        "beliebig": ["yes", "no", "unknown"],
        "Weiß ich nicht": "unknown",
    },
}
_GATEWAY_CELLS = {
    "K40/K40RF (MX400)": "k40",
    "K30/K30RF (MX300)": "k30",
    "K21/K21RF": "k21",
    "iCom": "icom",
}


@pytest.mark.parametrize(
    ("file", "language", "heading"),
    [
        ("access-guide.md", "en", "## The recommendation"),
        ("access-guide.de.md", "de", "## Die Empfehlung"),
    ],
)
def test_oa_d_07_the_text_version_recommends_like_the_handwritten_table(
    file: str, language: str, heading: str
) -> None:
    """OA-D-07, OA-DOC-S06: the table of the page without JavaScript gives
    every combination the recommendation and alternatives of OA-UX-15."""
    words = _WORDS[language]
    found: dict[tuple[str, bool, str], tuple[str, tuple[str, ...]]] = {}
    for device, app, home, recommendation, alternatives in _table(
        (DOCS / file).read_text(encoding="utf-8"), heading
    ):
        gateway = _GATEWAY_CELLS.get(device) or words[device]
        bold = re.match(r"\*\*(.+?)\*\*", recommendation)
        assert bold is not None, recommendation
        mode = _MODE_NAMES[language][bold[1]]
        others = tuple(
            _MODE_NAMES[language][name.strip()]
            for name in alternatives.split(";")
            if name.strip() != "\N{EN DASH}"  # an empty cell
        )
        for in_app in [answer for answer in words[app] if answer != "unknown"]:
            for network in words[home]:
                key = (gateway, in_app == "yes", network)
                assert key not in found, key
                found[key] = (mode, others)
    assert found == {row[:3]: (row[3], row[4]) for row in ORACLE}


@pytest.mark.parametrize(
    ("file", "language", "heading"),
    [
        ("access-guide.md", "en", "## What each gateway supports"),
        ("access-guide.de.md", "de", "## Was jedes Gateway kann"),
    ],
)
def test_oa_d_07_the_text_version_shows_the_matrix(
    file: str, language: str, heading: str
) -> None:
    """OA-D-07, OA-DOC-S07: the table of the five ways per gateway is the
    matrix of the code."""
    yes = "yes" if language == "en" else "ja"
    rows = _table((DOCS / file).read_text(encoding="utf-8"), heading)
    shown = {
        _GATEWAY_CELLS.get(row[0], matrix.GATEWAY_OTHER): [
            cell.split(" ")[0] == yes for cell in row[1:]
        ]
        for row in rows
    }
    assert shown == {
        gateway: [cells[mode].offered for mode in matrix.MODES]
        for gateway, cells in matrix.ACCESS_MATRIX.items()
    }


# ---------------------------------------------------------------------------
# OA-D-03: the column of compatibility.md

_PREFIXES = (("K40", "k40"), ("K30", "k30"), ("K21", "k21"), ("iCom", "icom"))


@pytest.mark.parametrize(
    ("file", "heading"),
    [
        (
            "compatibility.md",
            "| Gateway or device | App account | Open Web API | Local access |",
        ),
        (
            "compatibility.de.md",
            "| Gateway oder Gerät | App-Konto | Open Web API | Lokaler Zugang |",
        ),
    ],
)
def test_oa_d_03_the_open_web_api_column_follows_the_gateway_classes(
    file: str, heading: str
) -> None:
    """OA-D-03, OA-DOC-S08: the table of accesses per gateway names the Open
    Web API exactly for the gateways the code serves with it (and the app
    account and the local access likewise)."""
    lines = (DOCS / file).read_text(encoding="utf-8").split("\n")
    start = lines.index(heading)
    shown = {}
    for line in lines[start + 2 :]:
        if not line.startswith("|"):
            break
        row = [cell.strip() for cell in line.strip().strip("|").split("|")]
        gateway = next(
            (cls for prefix, cls in _PREFIXES if row[0].startswith(prefix)),
            matrix.GATEWAY_OTHER,
        )
        shown[gateway] = tuple(cell == "✅" for cell in row[1:])
    assert shown == {
        gateway: (
            cells[matrix.MODE_APP].offered,
            cells[matrix.MODE_OPEN_WEB_API].offered,
            cells[matrix.MODE_LOCAL].offered,
        )
        for gateway, cells in matrix.ACCESS_MATRIX.items()
    }


# ---------------------------------------------------------------------------
# OA-D-04: the five ways and the changes in source-selection.md

# The sections of source-selection.md, in English and German.
_SECTIONS = {
    "five": ("### The five ways", "### Die fünf Wege"),
    "change": (
        "### Change the cloud access of a system",
        "### Cloud-Zugang einer Anlage ändern",
    ),
    "add_cloud": (
        "### Add a cloud access to a local system",
        "### Einer lokalen Anlage einen Cloud-Zugang hinzufügen",
    ),
    "local": (
        "### Add or remove the local access",
        "### Lokalen Zugang hinzufügen oder entfernen",
    ),
    "two_steps": ("### Changes in two steps", "### Wechsel in zwei Schritten"),
    "stays": ("### What stays after a change", "### Was nach einem Wechsel bleibt"),
}
# The changes of the catalog (OA-T-01 to OA-T-31 without the dropped OA-T-25)
# and the section that describes each.
CHANGES = {
    "OA-T-01": "add_cloud",
    "OA-T-02": "add_cloud",
    "OA-T-03": "add_cloud",
    "OA-T-04": "add_cloud",
    "OA-T-05": "local",
    "OA-T-06": "change",
    "OA-T-07": "local",
    "OA-T-08": "two_steps",
    "OA-T-09": "local",
    "OA-T-10": "change",
    "OA-T-11": "two_steps",
    "OA-T-12": "local",
    "OA-T-13": "local",
    "OA-T-14": "local",
    "OA-T-15": "two_steps",
    "OA-T-16": "change",
    "OA-T-17": "local",
    "OA-T-18": "two_steps",
    "OA-T-19": "local",
    "OA-T-20": "change",
    "OA-T-21": "change",
    "OA-T-22": "change",
    "OA-T-23": "change",
    "OA-T-24": "change",
    "OA-T-26": "change",
    "OA-T-27": "change",
    "OA-T-28": "five",
    "OA-T-29": "stays",
    "OA-T-30": "stays",
    "OA-T-31": "stays",
}


@pytest.mark.parametrize(
    ("file", "index", "language"),
    [("source-selection.md", 0, "en"), ("source-selection.de.md", 1, "de")],
)
def test_oa_d_04_source_selection_describes_the_five_ways_and_every_change(
    file: str, index: int, language: str
) -> None:
    """OA-D-04, OA-DOC-S09: source-selection.md describes the five ways (one
    row each) and has a section for every change of the catalog."""
    assert sorted(CHANGES) == [
        f"OA-T-{number:02d}" for number in range(1, 32) if number != 25
    ]
    text = (DOCS / file).read_text(encoding="utf-8")
    lines = text.split("\n")
    for section in set(CHANGES.values()):
        assert _SECTIONS[section][index] in lines, (file, section)
    ways = [row[0].strip("*") for row in _table(text, _SECTIONS["five"][index])]
    names = {name.lower(): mode for name, mode in _MODE_NAMES[language].items()}
    assert sorted(names[way.lower()] for way in ways) == sorted(matrix.MODES)


# ---------------------------------------------------------------------------
# OA-D-05: the rules for public texts

_SINCE = re.compile(
    r"(?i)\b(?:since|as of|new in|introduced in|seit|neu in)\s+"
    r"(?:version\s+|v)?\d+\.\d+(?:\.\d+)?\b"
)
_STORE = re.compile(r"(?i)\b(?:integration|community|add-on|addon) store\b")
_AI = re.compile(
    r"\b(?:AI|KI|ChatGPT|Claude|Copilot|LLM)\b"
    r"|(?i:künstliche[nr]? Intelligenz|artificial intelligence)"
)
_OTHER_PROJECTS = re.compile(r"(?i)ems-?esp|bosch-thermostat|km200[_-]?py")
_REPOSITORY = re.compile(
    r"github\.com/(?!SoftwareSchmied/ha-bosch-buderus-heating)[\w.-]+/[\w.-]+"
)
NEW_PAGES = (
    "access-guide.md",
    "access-guide.de.md",
    "open-web-api.md",
    "open-web-api.de.md",
)


def _unreleased() -> str:
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    return changelog.split("## [Unreleased]", 1)[1].split("\n## [", 1)[0]


def test_oa_d_05_the_published_documentation_keeps_the_rules_for_public_texts() -> None:
    """OA-D-05, OA-DOC-S10: no "since version" in the user documentation, no
    other store name than the Marketplace, no AI, and the developer portal
    linked once per language, on the page of the Open Web API; the new pages
    name no other project and no other repository."""
    published = _published()
    for name, text in published.items():
        for rule in (_SINCE, _STORE, _AI):
            assert not rule.search(text), (name, rule.search(text))
    portal = {
        name: text.count(PORTAL) for name, text in published.items() if PORTAL in text
    }
    assert portal == {"open-web-api.md#key": 1, "open-web-api.de.md#key": 1}
    for file in NEW_PAGES:
        text = (DOCS / file).read_text(encoding="utf-8")
        assert not _OTHER_PROJECTS.search(text), file
        assert not _REPOSITORY.search(text), file
        assert "HACS" not in text, file
    for file in ("open-web-api.md", "open-web-api.de.md"):
        # The labels of the portal are quoted in English in both languages.
        text = (DOCS / file).read_text(encoding="utf-8")
        assert '"API Keys"' in text or "„API Keys“" in text, file


def test_oa_d_05_the_changelog_and_the_bug_form_keep_the_rules() -> None:
    """OA-D-05, OA-DOC-S11: the unreleased CHANGELOG section and the bug form
    mention no AI, no other project and no other repository."""
    for name, text in (
        ("CHANGELOG [Unreleased]", _unreleased()),
        (
            "bug.yml",
            (ROOT / ".github/ISSUE_TEMPLATE/bug.yml").read_text(encoding="utf-8"),
        ),
    ):
        assert not _AI.search(text), name
        assert not _OTHER_PROJECTS.search(text), name
        assert not _REPOSITORY.search(text), name


# ---------------------------------------------------------------------------
# OA-D-06: the key and the diagnostics, the license of the specification


def test_oa_d_06_the_key_stays_out_of_diagnostics_and_fixtures_name_a_license() -> None:
    """OA-D-06, OA-DOC-S12: diagnostics.md says that the key is never in the
    diagnostics; privacy-and-fixtures.md names the license and the NOTICE of
    the specification fixtures, and these files exist."""
    for file, never in (("diagnostics.md", "never"), ("diagnostics.de.md", "nie")):
        text = (DOCS / file).read_text(encoding="utf-8")
        section = text.split("\n## Open Web API\n", 1)[1].split("\n## ", 1)[0]
        assert re.search(
            rf"(?i)(?:key|Schlüssel)[^.\n]*\b{never}\b|\b{never}\b[^.\n]*(?:key|Schlüssel)",
            section,
        ), file
    privacy = (DOCS / "privacy-and-fixtures.md").read_text(encoding="utf-8")
    assert "Apache" in privacy
    for notice in (
        "custom_components/bosch_buderus_heating/open_web_api/NOTICE",
        "tests/fixtures/contracts/open-web-api/NOTICE",
    ):
        assert notice in privacy
        assert (ROOT / notice).is_file()


# ---------------------------------------------------------------------------
# OA-D-08: CHANGELOG and the notes of the beta


def test_oa_d_08_the_changelog_names_switching_and_limits() -> None:
    """OA-D-08, OA-DOC-S13: the unreleased section opens with the box of the
    beta (way back, switching back before a downgrade, the closed list of
    changes to existing behaviour) and names the Open Web API with switching
    and its limits."""
    section = _unreleased().lstrip()
    assert section.startswith("> [!IMPORTANT]\n> **Before you update**")
    box = section.split("\n\n", 1)[0]
    for needed in (
        "0.9.5",
        "0.9.6-beta.1",
        "backup",
        "app account",
        "saved by a newer version",
        "_2",
    ):
        assert needed in box, needed
    for needed in (
        "Open Web API",
        "change the cloud access of a system",
        "daily requests",
        "10 settings",
        "time programs",
    ):
        assert needed in section, needed


def test_oa_doc_the_bug_form_asks_for_the_cloud_access() -> None:
    """OA-DOC-S14 (B-103): the bug form lets the reporter choose the app account
    or the Open Web API."""
    form = yaml.safe_load(
        (ROOT / ".github/ISSUE_TEMPLATE/bug.yml").read_text(encoding="utf-8")
    )
    fields = {field.get("id"): field for field in form["body"]}
    options = fields["connection"]["attributes"]["options"]
    assert any(option.startswith("App account") for option in options)
    assert any(option.startswith("Open Web API") for option in options)
