"""Each language addresses the reader one way and quotes Chrome as it is.

The translations use one form of address per language, the one most Home
Assistant translations of that language use. The sign-in guide quotes the
labels of Chrome and its developer tools in English, as Chrome shows them
in the screenshots of the guide. Only German also names the German labels,
each one first and with the English label in brackets.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
TRANSLATIONS = PACKAGE / "translations"
DATA_FILES = PACKAGE / "i18n"

# Words of the form of address a language does not use. A word that also has
# another meaning (German "Sie" for "they", Danish "De" for "they") only counts
# inside a sentence, where it cannot be capitalised for another reason.
_INSIDE = r"(?<=[\w,;)] )"
# An instruction in the singular at the start of a sentence, where the verb
# form differs from the third person; quoted labels such as the Apply button
# of Home Assistant are left out before the check.
_START = r"|(?:^|(?<=[.!?:] )|(?<=\n))"
OTHER_FORM: dict[str, str] = {
    "de": _INSIDE + r"(?:Sie|Ihnen|Ihre?[mnrs]?)\b",
    "bg": r"(?<!\w)(?:твой|твоя|твоят|твоята|твоето|твоите|можеш|искаш)(?!\w)",
    "cs": r"\b(?:tvůj|tvoje|tvého|tvému|tvým|tobě|tebe|můžeš|musíš|chceš)\b",
    "da": _INSIDE + r"(?:De|Dem|Deres)\b",
    "el": r"(?<!\w)(?:εσύ|σου|μπορείς|θέλεις|πρέπει να ελέγξεις)(?!\w)",  # noqa: RUF001
    "es": r"\b(?:[Uu]sted(?:es)?|[Cc]ompruebe|[Ss]eleccione|[Ii]ntroduzca|[Ee]lija"
    r"|[Uu]tilice|[Ii]nténtelo|[Dd]esactive)\b",
    "fi": r"\b(?:[Tt]eidän|voitte|valitkaa|tarkistakaa)\b",
    "fr": r"\b(?:[Tt]u|[Tt]on|[Tt]oi|[Tt]es paramètres)\b",
    "ga": r"\b(?:sibh|bhur|libh|daoibh)\b",
    "hr": r"\b(?:tvoj|tvoja|tvoje|tvog|tvojeg|tvojem|tebi|tebe|nisi|možeš|moraš"
    r"|želiš)\b" + _START + r"(?:Unesi|Odaberi)\b",
    "it": r"\b(?:Lei|La preghiamo|voglia)\b",
    "nb": _INSIDE + r"(?:De|Dem|Deres)\b",
    "nl": r"\b(?:[Uu]w|u)\b",
    "pl": r"\b(?:Pan|Pani|Państwo|Państwa|Proszę)\b",
    "pt": r"\b(?:[Tt]u|[Tt]eu|[Tt]ua|[Tt]eus|[Tt]uas|podes|deves|queres)\b",
    "sk": r"\b(?:tvoj|tvoje|tvojho|tvojej|tebe|tebou|môžeš|musíš|chceš)\b",
    "sl": r"\b(?:tvoj|tvoja|tvoje|tvojega|tebi|tebe|moraš|želiš)\b"
    + _START
    + r"(?:Izberi|Vnesi|Zapri|Odpri)\b",
    "sv": r"\b(?:Ni|Er|Ert|Era)\b",
}
# The labels of Chrome and its developer tools the sign-in texts quote.
CHROME_LABELS = (
    "Console",
    "Preserve log",
    "Filter",
    "Copy link address",
    "Failed to launch",
    "Connecting to",
    "Network",
)
# The labels a German Chrome shows, quoted before the English ones.
LOCAL_LABELS: dict[str, dict[str, str]] = {
    "de": {
        "Console": "Konsole",
        "Preserve log": "Protokoll beibehalten",
        "Copy link address": "Linkadresse kopieren",
        "Network": "Netzwerk",
    },
}
SIGN_IN_KEYS = tuple(
    f"{flow}.{key}"
    for flow, step in (("config", "auth"), ("options", "cloud_auth"))
    for key in (
        f"step.{step}.description",
        "error.invalid_redirect",
        "error.code_without_address",
        "error.singlekey_page",
    )
)
_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
# Placeholders, bold labels and quoted labels name things, they address nobody.
_NAMES = re.compile(r"\{[^{}]*\}|\*\*[^*]+\*\*|„[^“”]*[“”]|«[^»]*»|\"[^\"]*\"")
_BOLD = re.compile(r"\*\*([^*]+)\*\*")
# An image keeps its description; only the visible text quotes labels.
_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")


def _flat(data: dict[str, object], prefix: str = "") -> Iterator[tuple[str, str]]:
    for key, value in data.items():
        if isinstance(value, dict):
            yield from _flat(value, f"{prefix}{key}.")
        else:
            yield prefix + key, str(value)


def _read(path: Path) -> dict[str, object]:
    data = json.loads(path.read_text("utf-8"))
    assert isinstance(data, dict)
    return data


def _texts(language: str) -> dict[str, str]:
    texts = dict(_flat(_read(TRANSLATIONS / f"{language}.json")))
    texts.update(_flat(_read(DATA_FILES / f"{language}.json"), "i18n."))
    return texts


def _addresses_reader(key: str) -> bool:
    """Whether a text speaks to the reader; names and labels only name things.

    Entity, option and action names follow the button style of Home
    Assistant (for example the Apply button), whatever the form of address.
    """
    parts = key.split(".")
    if parts[0] in ("entity", "selector") or parts[-1] in ("name", "title"):
        return False
    if "menu_options" in parts or "data" in parts or "dialogs" in parts:
        return False
    # Built texts: the English source is the key; short ones are names.
    return not (parts[0] == "i18n" and len(key.split(".", 2)[-1]) < 50)


def test_every_translated_language_has_a_form_of_address() -> None:
    languages = {path.stem for path in TRANSLATIONS.glob("*.json")} - {"en"}
    assert languages == set(OTHER_FORM)


@pytest.mark.parametrize("language", sorted(OTHER_FORM))
def test_each_language_addresses_the_reader_one_way(language: str) -> None:
    other = re.compile(OTHER_FORM[language])
    found = {
        key: words
        for key, text in _texts(language).items()
        if _addresses_reader(key) and (words := other.findall(_NAMES.sub("", text)))
    }
    assert not found, found


@pytest.mark.parametrize("language", sorted([*OTHER_FORM, "en"]))
def test_sign_in_texts_quote_chrome_labels_in_english(language: str) -> None:
    english = dict(_flat(_read(TRANSLATIONS / "en.json")))
    texts = dict(_flat(_read(TRANSLATIONS / f"{language}.json")))
    for key in SIGN_IN_KEYS:
        source = _IMAGE.sub("", english[key])
        text = _IMAGE.sub("", texts[key])
        labels = [label for label in _BOLD.findall(source) if label in CHROME_LABELS]
        assert labels, key
        local = LOCAL_LABELS.get(language, {})
        bold = _BOLD.findall(text)
        # The same labels as often as in English, and no other bold text
        # than the English source has, apart from the German labels.
        assert [label for label in bold if label in CHROME_LABELS] == labels, (
            language,
            key,
        )
        extra = sum(label in local for label in labels)
        assert len(bold) == len(_BOLD.findall(source)) + extra, (language, key, bold)
        for label in labels:
            # No translated label in brackets after the English one.
            assert not re.search(re.escape(f"**{label}**") + r"[^\n(]{0,3}\(", text), (
                language,
                key,
                label,
            )
            if label in local:
                assert f"**{local[label]}** (**{label}**)" in text, (language, key)
