"""X110 (18-F3): the menu and dialog names set in bold in the docs exist.

A name in bold that the integration shows (a menu entry, a dialog title, a
field) must be written as the integration writes it: the English docs with
the English texts, the German docs with the German ones (strings of the
dialogs, translations and the texts of the dialog modules). A path like
**Configure → Connections** is checked part by part. Only parts that read
like a name count: they start with a capital letter and do not end like a
sentence; a trailing note in brackets of a name, such as "(recommended)", may
be left out. Names of Home Assistant itself are listed in ``CORE``.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[1]
PACKAGE = ROOT / "custom_components" / "bosch_buderus_heating"
# The docs that describe the dialogs of the integration, with their language.
DOCS: dict[str, str] = {
    "docs/dialogs.md": "en",
    "docs/dialogs.de.md": "de",
    "docs/icom-local-access.md": "en",
    "docs/icom-local-access.de.md": "de",
    "docs/local-setup-dialogs.md": "en",
    "docs/reconfiguration.md": "en",
    "docs/reconfiguration.de.md": "de",
}
# Names Home Assistant shows itself (menus, buttons and pages of the core).
CORE: dict[str, frozenset[str]] = {
    "en": frozenset(
        {
            "Attention required",
            "Back",
            "Configure",
            "Devices & services",
            # X147: the menu entry of an entry's diagnostics.
            "Download diagnostics",
            "Next",
            "Reconfigure",
            "Repairs",
            "Submit",
        }
    ),
    "de": frozenset(
        {"Diagnosedaten herunterladen", "Geräte & Dienste", "Konfigurieren"}
    ),
}
_BOLD = re.compile(r"\*\*([^*\n]+?)\*\*")
_PATH = re.compile(r"\s*(?:→|>)\s*")
_NOTE = re.compile(r"\s*\([^)]*\)$")


def texts(language: str) -> frozenset[str]:
    """Every text the integration shows in the language, also without a
    trailing note in brackets."""
    found: set[str] = set()

    def walk(value: object) -> None:
        if isinstance(value, dict):
            for item in value.values():
                walk(item)
        elif isinstance(value, str):
            text = value.strip()
            found.update((text, _NOTE.sub("", text)))

    for path in (
        PACKAGE / "translations" / f"{language}.json",
        PACKAGE / "i18n" / f"{language}.json",
    ):
        walk(json.loads(path.read_text(encoding="utf-8")))
    return frozenset(found)


def names(text: str) -> list[str]:
    """The parts of the bold spans of a text that read like names."""
    return [
        part
        for span in _BOLD.findall(text)
        for part in (item.strip() for item in _PATH.split(span))
        if part and part[0].isupper() and not part.endswith((".", ":", "!", "?"))
    ]


@pytest.mark.parametrize(("doc", "language"), sorted(DOCS.items()))
def test_every_name_in_bold_is_one_the_integration_shows(doc: str, language: str):
    known = texts(language) | CORE[language]
    text = (ROOT / doc).read_text(encoding="utf-8")
    assert names(text), doc
    assert sorted(set(names(text)) - known) == []


def test_the_check_finds_a_name_that_is_not_shown():
    """The German name of the option of local values, as the docs had it."""
    known = texts("de") | CORE["de"]
    wrong = "**Lokale Werte für vorhandene Entitäten verwenden**"
    assert names(wrong) == ["Lokale Werte für vorhandene Entitäten verwenden"]
    assert "Lokale Werte für vorhandene Entitäten verwenden" not in known
    assert "Lokale Werte für vorhandene Entitäten" in known
    # A path is checked part by part; emphasis and sentences do not count.
    assert names("**Konfigurieren → Verbindungen**, **Nie doppelt.**, **an**") == [
        "Konfigurieren",
        "Verbindungen",
    ]
