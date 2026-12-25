"""Inventory of texts that treat the cloud access as the app account (OA-T0).

With the Open Web API a cloud access can also be an API key, so every text
that says "cloud access" and means the sign-in of the app account has to be
reviewed by the later packages. This module finds those sentences in the
dialog texts (strings.json, translations/en.json and de.json), the README and
the user documentation (docs/**/*.md) and keeps them in
tests/fixtures/open_web_api/cloud_access_texts.json:

    python -m tests.helpers.cloud_access_texts --write

tests/test_open_web_api_infra.py fails when the list and the texts differ:
a new sentence of this kind needs a decision, a rewritten one leaves the list.
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any, Final

ROOT: Final = Path(__file__).resolve().parents[2]
PACKAGE: Final = ROOT / "custom_components" / "bosch_buderus_heating"
LIST: Final = ROOT / "tests" / "fixtures" / "open_web_api" / "cloud_access_texts.json"
DIALOG_FILES: Final = (
    PACKAGE / "strings.json",
    PACKAGE / "translations" / "en.json",
    PACKAGE / "translations" / "de.json",
)
CLOUD: Final = re.compile(
    r"\bcloud[ -](access|connection|sign-in|sign in|account|login)\b"
    r"|\bCloud-(Zugang|Zugangs|Verbindung|Anmeldung|Konto|Kontos)\b|\bCloudzugang",
    re.IGNORECASE,
)
ACCOUNT: Final = re.compile(
    r"\b(sign(s|ed)?[ -]in|log(s|ged)?[ -]in|account|SingleKey|app|password"
    r"|Konto|Kontos|anmelde\w*|Anmeldung\w*|angemeldet|App|Passwort|Zugangsdaten)\b",
    re.IGNORECASE,
)
_SENTENCE: Final = re.compile(r"(?<=[.!?])\s+|\n+")


_ACCOUNT_TERM: Final = re.compile(
    r"sign-in|sign in|account|login|Anmeldung|Konto|Kontos", re.IGNORECASE
)


def flagged(text: str) -> list[str]:
    """The sentences that name a cloud access and the account or sign-in.

    A cloud term that is itself an account variant ("cloud sign-in",
    "Cloud-Konto") is enough; after a neutral term ("cloud access",
    "Cloud-Verbindung") the rest of the sentence must name the account.
    """
    found = []
    for sentence in _SENTENCE.split(text):
        sentence = " ".join(sentence.split())
        terms = [match.group(0) for match in CLOUD.finditer(sentence)]
        if not terms:
            continue
        if any(_ACCOUNT_TERM.search(term) for term in terms):
            found.append(sentence[:300])
            continue
        rest = CLOUD.sub("", sentence)
        if ACCOUNT.search(rest):
            found.append(sentence[:300])
    return found


def _strings(value: Any, prefix: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(value, Mapping):
        for key, item in value.items():
            yield from _strings(item, f"{prefix}.{key}" if prefix else str(key))
    elif isinstance(value, str):
        yield prefix, value


def scan() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for path in DIALOG_FILES:
        data = json.loads(path.read_text(encoding="utf-8"))
        for key, text in _strings(data):
            for sentence in flagged(text):
                rows.append(
                    {
                        "source": path.relative_to(ROOT).as_posix(),
                        "key": key,
                        "text": sentence,
                    }
                )
    docs = [ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md"))]
    for path in docs:
        for sentence in flagged(path.read_text(encoding="utf-8")):
            rows.append({"source": path.relative_to(ROOT).as_posix(), "text": sentence})
    unique = {json.dumps(row, sort_keys=True): row for row in rows}
    return sorted(
        unique.values(),
        key=lambda row: (row["source"], row.get("key", ""), row["text"]),
    )


def stored() -> list[dict[str, str]]:
    return json.loads(LIST.read_text(encoding="utf-8"))["texts"]


def write() -> int:
    rows = scan()
    LIST.parent.mkdir(parents=True, exist_ok=True)
    LIST.write_text(
        json.dumps(
            {
                "about": "Sentences that treat the cloud access as the app account "
                "(sign-in); to review for the Open Web API (API key). Made by "
                "python -m tests.helpers.cloud_access_texts --write.",
                "count": len(rows),
                "texts": rows,
            },
            indent=1,
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return len(rows)


if __name__ == "__main__":
    if sys.argv[1:] == ["--write"]:
        print(write())
    else:
        print(json.dumps(scan(), indent=1, ensure_ascii=False))
