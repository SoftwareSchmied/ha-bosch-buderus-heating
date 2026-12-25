"""Two wording gates of the public texts.

- The sentence on the origin of the component names appears only where it
  belongs: once in English and once in German on the page of the system
  components, at most once in the changelog and nowhere else. Scanned: the
  changelog, the README, the documentation and every text file of the
  integration and of the tests.
- OA-D-10: every word of the access vocabulary (``GLOSSARY`` in
  access_matrix.py) has exactly one meaning, and the translations of every
  language and the published documentation use none of the variants it rules
  out. The vocabulary is read from the source as literals, so this file stays
  a documentation test that imports nothing of the integration.
"""

from __future__ import annotations

import ast
import json
import re
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
COMPONENT_PAGE = ROOT / "docs" / "system-components.md"
CHANGELOG = ROOT / "CHANGELOG.md"
_TEXT_SUFFIXES = {
    ".md",
    ".json",
    ".py",
    ".js",
    ".cjs",
    ".mjs",
    ".yaml",
    ".yml",
    ".txt",
    ".toml",
    ".html",
    ".css",
    "",
}
_SKIPPED_DIRS = {"__pycache__", "node_modules"}

# One match per sentence: the English and the German form with their usual
# variants. The singular ("make the change in the manufacturer app") names
# where a system is operated and stays allowed everywhere.
ORIGIN = re.compile(
    r"(?:as\s+used\s+in\s+the\s+)?manufacturer(?:'s)?\s+apps\b"
    r"|as\s+used\s+in\s+the\s+apps?\b"
    r"|(?:wie\s+(?:sie\s+)?in\s+den\s+)?hersteller-?\s*apps\b(?:\s+verwendet)?"
    r"|wie\s+(?:sie\s+)?in\s+den\s+apps\b",
    re.IGNORECASE,
)


def _public_files() -> list[Path]:
    files = [CHANGELOG, *sorted(ROOT.glob("README*")), ROOT / "info.md"]
    for folder in ("docs", "custom_components", "tests"):
        files += sorted(
            path
            for path in (ROOT / folder).rglob("*")
            if path.is_file()
            and path.suffix in _TEXT_SUFFIXES
            and not _SKIPPED_DIRS & set(path.parts)
        )
    return [path for path in files if path.is_file()]


def _text(path: Path) -> str:
    return " ".join(path.read_text(encoding="utf-8").split())


def _hits(text: str) -> list[str]:
    return [match.group(0) for match in ORIGIN.finditer(text)]


@pytest.fixture(scope="module")
def public_texts() -> dict[Path, str]:
    texts = {path: _text(path) for path in _public_files()}
    assert COMPONENT_PAGE in texts
    assert (
        ROOT / "custom_components" / "bosch_buderus_heating" / "system_components.json"
        in texts
    )
    return texts


def test_the_origin_sentence_only_on_the_component_page(public_texts) -> None:
    found = {
        str(path.relative_to(ROOT)): hits
        for path, text in public_texts.items()
        if path not in (COMPONENT_PAGE, CHANGELOG) and (hits := _hits(text))
    }
    assert found == {}


def test_the_changelog_has_the_origin_sentence_at_most_once(public_texts) -> None:
    assert len(_hits(public_texts[CHANGELOG])) <= 1


def test_the_component_page_has_it_once_per_language() -> None:
    english, separator, german = _text(COMPONENT_PAGE).partition("## Deutsch ")
    assert separator
    assert len(_hits(english)) == 1
    assert len(_hits(german)) == 1


# OA-D-10: the access vocabulary.

INTEGRATION = ROOT / "custom_components" / "bosch_buderus_heating"
ACCESS_MATRIX = INTEGRATION / "access_matrix.py"
PAGES = ROOT / "website" / "pages.json"
_TERM_FIELDS = (
    "key",
    "de",
    "en",
    "meaning_de",
    "meaning_en",
    "avoid",
    "check_de",
    "check_en",
    "check_all",
)

# Written out by hand from the vocabulary (plan 6.1): the words of its table
# with German and English, then the three words of its delimitation.
VOCABULARY_TABLE = {
    ("Zugang", "access"),
    ("App-Konto (SingleKey ID)", "app account (SingleKey ID)"),
    ("Open Web API", "Open Web API"),
    ("lokaler Zugang", "local access"),
    ("Schlüssel", "key"),
    ("Cloud-Zugang einer Anlage ändern", "change the cloud access of a system"),
    ("Abfragetakt", "polling"),
    ("Anfragen des Tages", "daily requests"),
    ("gesperrt über diesen Zugang", "not changeable through this access"),
}
VOCABULARY_DELIMITATION = {
    ("Cloud-Zugang", "cloud access"),
    ("Open Local API", "Open Local API"),
    ("Spezifikation", "specification"),
}

# Texts each check of a word has to find ("de": check_de, "en": check_en,
# "all": check_all); every check finds at least one of them.
RULED_OUT = {
    "app_account": [
        ("de", "Die Integration nutzt die Cloud-Schnittstelle der Heizungs-Apps."),
        ("de", "Melde dich über den App-Eingang an."),
        ("de", "Die Cloud-Schnittstellen der Heizungs-Apps."),
        ("en", "The integration uses the cloud interface of the heating apps."),
        ("en", "Sign in through the app entrance."),
        ("en", "The cloud interfaces of the heating apps."),
    ],
    "open_web_api": [
        ("all", "Einen Schlüssel für die Open API holen."),
        ("all", "Get a key for the Open-API."),
        ("all", "Die OpenAPI des Herstellers."),
        ("all", "Keys for the Open APIs."),
        ("de", "Die offizielle Schnittstelle statt des App-Kontos."),
        ("de", "Über die offizielle API."),
        ("de", "Die offiziellen Schnittstellen des Herstellers."),
        ("en", "The official API instead of the app account."),
        ("en", "The official interfaces of the manufacturer."),
    ],
    "local_access": [
        ("de", "Gib einen Zugriffstoken für die lokale API ein."),
        ("de", "Die lokalen APIs der Gateways."),
        ("en", "Enter a local API access token."),
        ("en", "The local APIs of the gateways."),
    ],
    "key": [
        ("de", "Füge den API-Token ein."),
        ("de", "Der Schlüssel-Token läuft ab."),
        ("de", "Die API-Tokens laufen ab."),
        ("en", "Paste the API token."),
        ("en", "The key token expires."),
    ],
    "change_cloud_access": [
        ("de", "Zur Open API wechseln"),
        ("de", "Die Anlage auf die Open Web API umstellen."),
        ("en", "Switch to the Open Web API."),
        ("en", "Changing to Open API keeps the entities."),
    ],
    "polling": [
        ("de", "Der Leseplan der Anlage."),
        ("de", "Die Lesepläne der Anlagen."),
        ("de", "Die Stufen des Leseplans."),
        ("en", "The read plan of the system."),
    ],
    "daily_requests": [
        ("de", "Das Tagesbudget ist aufgebraucht."),
        ("de", "Das tägliche Kontingent des Gateways."),
        ("de", "Das Kontingent pro Tag."),
        ("en", "The daily quota is used up."),
        ("en", "The daily request budget of the gateway."),
        ("en", "1,000 requests budget per day."),
    ],
    "blocked": [
        ("de", "Der Wert ist nicht verfügbar über diesen Zugang."),
        ("de", "Über diesen Zugang nicht verfügbar."),
        ("en", "The value is not available through this access."),
        ("en", "Unavailable via this access."),
    ],
}
# Correct texts that no check may find, among them the other meanings of
# words such as interface, input, token and budget.
ALLOWED = [
    "Open Web API",
    "Schlüssel für die Open Web API holen",
    "Change the cloud access of a system.",
    "Die Open Local API des Herstellers ist eine lokale Schnittstelle.",
    "The documented local interface of the K40 gateway.",
    "Für diese IPv6-Adresse fehlt die Netzwerkschnittstelle des Hosts.",
    "Netzdienlicher Eingang aktiv",
    "Behalte den aktuellen Token nur, wenn du sicher bist.",
    "Keep the current token of the local access.",
    "The local read budget pauses.",
    "Discovery-Kontingent von höchstens 400 Pfaden",
    "Schlage den Code in der offiziellen Fehlercode-Suche nach.",
    "Is it an official integration?",
    "Der Wert ist nicht verfügbar.",
    "The Open Web API is not available for this gateway.",
    "Open Local API specification",
]


def _literal(node: ast.expr) -> Any:
    """A literal of access_matrix.py; a call of ``Term`` with keywords becomes
    a dict with every field."""
    if isinstance(node, ast.Call):
        assert isinstance(node.func, ast.Name) and node.func.id == "Term"
        assert not node.args, "Term takes keywords only"
        given = {keyword.arg: _literal(keyword.value) for keyword in node.keywords}
        assert set(given) <= set(_TERM_FIELDS)
        return {field: given.get(field, ()) for field in _TERM_FIELDS}
    if isinstance(node, ast.Tuple):
        return tuple(_literal(item) for item in node.elts)
    return ast.literal_eval(node)


@pytest.fixture(scope="module")
def glossary() -> tuple[dict[str, Any], ...]:
    tree = ast.parse(ACCESS_MATRIX.read_text(encoding="utf-8"))
    for node in tree.body:
        if (
            isinstance(node, ast.AnnAssign)
            and isinstance(node.target, ast.Name)
            and node.target.id == "GLOSSARY"
            and node.value is not None
        ):
            terms = _literal(node.value)
            assert isinstance(terms, tuple) and terms
            return terms
    raise AssertionError("access_matrix.py has no GLOSSARY")


def _checks(
    glossary: tuple[dict[str, Any], ...], language: str | None
) -> list[tuple[str, re.Pattern[str]]]:
    """The checks for texts of one language: the English checks apply to every
    language but German, whose untranslated fallback texts are English; None:
    every check (the documentation mixes English and German)."""
    fields = ["check_all"]
    if language in (None, "de"):
        fields.append("check_de")
    if language != "de":
        fields.append("check_en")
    return [
        (term["key"], re.compile(pattern))
        for term in glossary
        for field in fields
        for pattern in term[field]
    ]


def _leaves(data: object) -> Iterator[str]:
    if isinstance(data, dict):
        for value in data.values():
            yield from _leaves(value)
    elif isinstance(data, list):
        for value in data:
            yield from _leaves(value)
    elif isinstance(data, str):
        yield data


def _translation_files() -> list[tuple[Path, str]]:
    """Every translation with its language; strings.json is English."""
    files = [(INTEGRATION / "strings.json", "en")]
    for folder in ("translations", "i18n"):
        files += [
            (path, path.stem) for path in sorted((INTEGRATION / folder).glob("*.json"))
        ]
    return files


def _published_documents() -> list[Path]:
    """The documents the website publishes, the README and the landing pages."""
    pages = json.loads(PAGES.read_text(encoding="utf-8"))
    names = {
        source["file"]
        for group in pages["groups"]
        for page in group["pages"]
        for language in ("en", "de")
        for source in page.get(language, {}).get("sources", [])
    }
    landing = ROOT / "website" / "src" / "landing"
    return [
        *sorted(ROOT / "docs" / name for name in names),
        *sorted(ROOT.glob("README*.md")),
        *sorted(landing.glob("*.mdx")),
    ]


_CODE_BLOCK = re.compile(r"(?s)```.*?```")
_INLINE_CODE = re.compile(r"`[^`\n]*`")
_LINK_TARGET = re.compile(r"\]\([^)]*\)")
_TAG = re.compile(r"<[^>]+>")
_URL = re.compile(r"https?://\S+")


def _prose(markdown: str) -> str:
    """The prose of a document: without code, link targets, tags and URLs."""
    for pattern in (_CODE_BLOCK, _INLINE_CODE, _LINK_TARGET, _TAG, _URL):
        markdown = pattern.sub(" ", markdown)
    return " ".join(markdown.split())


def _found(
    texts: Iterator[tuple[str, str, str | None]],
    glossary: tuple[dict[str, Any], ...],
) -> tuple[Counter[tuple[str, str]], list[str]]:
    counts: Counter[tuple[str, str]] = Counter()
    shown: list[str] = []
    for name, text, language in texts:
        for key, check in _checks(glossary, language):
            for match in check.finditer(text):
                counts[name, key] += 1
                around = text[max(0, match.start() - 40) : match.end() + 40]
                shown.append(f"{name} [{key}]: ...{around}...")
    return counts, shown


def _translation_texts() -> Iterator[tuple[str, str, str | None]]:
    for path, language in _translation_files():
        data = json.loads(path.read_text(encoding="utf-8"))
        name = path.relative_to(ROOT).as_posix()
        for text in _leaves(data):
            yield name, " ".join(text.split()), language


def _document_texts() -> Iterator[tuple[str, str, str | None]]:
    for path in _published_documents():
        name = path.relative_to(ROOT).as_posix()
        yield name, _prose(path.read_text(encoding="utf-8")), None


# Texts written before the vocabulary, by file and word, with the number of
# matches: OA-UX1 rewrites the translations, OA-DOC the documentation. Each
# list only shrinks; a new match anywhere else fails.
_STRINGS = "custom_components/bosch_buderus_heating/strings.json"
_TRANSLATIONS = "custom_components/bosch_buderus_heating/translations"
KNOWN_TRANSLATIONS: dict[tuple[str, str], int] = {
    # "local API access token" in config/options.step.local_token
    (_STRINGS, "local_access"): 2,
    (f"{_TRANSLATIONS}/de.json", "local_access"): 2,
    (f"{_TRANSLATIONS}/en.json", "local_access"): 2,
}
KNOWN_DOCUMENTS: dict[tuple[str, str], int] = {
    # "cloud interface" for the cloud of the heating apps
    ("docs/compatibility.de.md", "app_account"): 1,
    ("docs/compatibility.md", "app_account"): 1,
    # "local API" for the Open Local API of the manufacturer
    ("docs/compatibility.md", "local_access"): 1,
    ("docs/entities.de.md", "local_access"): 2,
    ("docs/entities.md", "local_access"): 2,
    ("docs/request-behavior.md", "local_access"): 1,
    ("docs/setup.de.md", "local_access"): 1,
    ("docs/setup.md", "local_access"): 1,
}


def test_the_glossary_holds_the_words_of_the_vocabulary(glossary) -> None:
    """OA-D-10: the glossary has exactly the words of the vocabulary, and each
    word of its table names the variants not to use."""
    words = {(term["de"], term["en"]) for term in glossary}
    assert words == VOCABULARY_TABLE | VOCABULARY_DELIMITATION
    for term in glossary:
        if (term["de"], term["en"]) in VOCABULARY_TABLE:
            assert term["avoid"], term["key"]


def test_every_word_has_exactly_one_meaning(glossary) -> None:
    """OA-D-10: one entry and one meaning per word, in German and English."""
    for field in ("key", "de", "en", "meaning_de", "meaning_en"):
        values = [term[field] for term in glossary]
        assert all(isinstance(value, str) and value.strip() for value in values)
        assert len(set(values)) == len(values), field
    for term in glossary:
        for field in ("meaning_de", "meaning_en"):
            assert term[field].endswith("."), (term["key"], field)
        for field in ("check_de", "check_en", "check_all"):
            for pattern in term[field]:
                re.compile(pattern)


def test_no_fixed_word_is_a_variant_ruled_out(glossary) -> None:
    """OA-D-10: the fixed words and their meanings pass every check."""
    for term in glossary:
        for language in ("de", "en"):
            checks = _checks(glossary, language)
            for text in (term[language], term[f"meaning_{language}"]):
                assert not [key for key, check in checks if check.search(text)], text


def test_each_check_finds_its_variants_and_nothing_else(glossary) -> None:
    """OA-D-10: every check finds the variants it stands for (none is dead), and
    no check finds a correct text."""
    terms = {term["key"]: term for term in glossary}
    assert set(RULED_OUT) == {
        term["key"]
        for term in glossary
        if term["check_de"] or term["check_en"] or term["check_all"]
    }
    for key, samples in RULED_OUT.items():
        for language in ("de", "en", "all"):
            texts = [text for scope, text in samples if scope == language]
            for pattern in terms[key][f"check_{language}"]:
                assert any(re.search(pattern, text) for text in texts), pattern
            for text in texts:
                patterns = terms[key][f"check_{language}"]
                assert any(re.search(pattern, text) for pattern in patterns), text
    every = _checks(glossary, None)
    for text in ALLOWED:
        assert not [key for key, check in every if check.search(text)], text


def test_the_translations_use_only_the_fixed_words(glossary) -> None:
    """OA-D-10: no translation of any language uses a variant ruled out,
    apart from the known texts written before the vocabulary."""
    files = _translation_files()
    assert len([path for path, _ in files if path.parent.name == "translations"]) > 2
    counts, shown = _found(_translation_texts(), glossary)
    assert dict(counts) == KNOWN_TRANSLATIONS, "\n".join(shown)


def test_the_published_documentation_uses_only_the_fixed_words(glossary) -> None:
    """OA-D-10: the published documentation uses no variant ruled out, apart
    from the known texts written before the vocabulary."""
    documents = _published_documents()
    assert ROOT / "docs" / "setup.de.md" in documents
    assert ROOT / "README.md" in documents
    counts, shown = _found(_document_texts(), glossary)
    assert dict(counts) == KNOWN_DOCUMENTS, "\n".join(shown)


@pytest.mark.xfail(
    strict=True,
    reason="OA-UX1 rewrites the known translations, OA-DOC the known documents",
)
def test_no_text_from_before_the_vocabulary_is_left() -> None:
    """OA-D-10: the known texts written before the vocabulary are rewritten."""
    assert not KNOWN_TRANSLATIONS
    assert not KNOWN_DOCUMENTS
