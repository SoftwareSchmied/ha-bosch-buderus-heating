"""Test names without words that read as private data (P9).

The name of a collected test (its file, class, function and parameter id)
never contains one of the blocked words. The tests themselves still use such
values where the fields of the real interfaces are named so; only the names
avoid them. ``tests/conftest.py`` fails a test whose name has one, in every
xdist worker and in every CI part, and ``tests/test_collected_names.py``
checks all names collected in a run.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

import pytest

BLOCKED_WORDS = ("token", "passw", "secret", "credential", "apikey", "api_key")
_BLOCKED = re.compile("|".join(map(re.escape, BLOCKED_WORDS)), re.IGNORECASE)


def blocked_word(name: str) -> str | None:
    """The first blocked word in a test name, as written there, or None."""
    match = _BLOCKED.search(name)
    return match[0] if match else None


def names_with_blocked_words(names: Iterable[str]) -> list[str]:
    return [name for name in names if blocked_word(name) is not None]


def refuse_a_blocked_name(name: str) -> None:
    """Fail the test of this name when it contains a blocked word."""
    word = blocked_word(name)
    if word is not None:
        pytest.fail(
            f"The test name {name!r} contains {word!r}: rename the test or give"
            " its parameter an explicit id (tests/helpers/name_words.py)",
            pytrace=False,
        )
