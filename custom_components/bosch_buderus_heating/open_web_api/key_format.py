"""The format of an Open Web API key (Plan 6.3, FR-29).

The key is checked before anything is sent: not empty, not too long, only
printable ASCII without spaces. An error names the reason only, never the
key. ``normalize_key`` takes a key as it was pasted: spaces around it and the
invisible characters of a copy (no-break space, zero-width characters) go;
a line break or another control character is an error (OA-U-31). Without
Home Assistant.
"""

from __future__ import annotations

from typing import Final

# Generously above the measured keys; a longer text is no key.
MAX_KEY_LENGTH: Final = 256
REASONS: Final = frozenset({"empty", "too_long", "invalid_characters"})
# What a copy brings along unseen: the no-break space and the zero-width
# characters (space, non-joiner, joiner, word joiner, byte order mark).
INVISIBLE: Final = frozenset("\u00a0\u200b\u200c\u200d\u2060\ufeff")


class KeyFormatError(ValueError):
    """The text is no Open Web API key; ``reason`` is one of ``REASONS``."""

    def __init__(self, reason: str) -> None:
        self.reason = reason
        super().__init__(f"The Open Web API key is not valid ({reason})")


def check_key_format(key: object) -> str:
    """The key without surrounding spaces, or ``KeyFormatError``."""
    if not isinstance(key, str):
        raise KeyFormatError("invalid_characters")
    text = key.strip()
    if not text:
        raise KeyFormatError("empty")
    if len(text) > MAX_KEY_LENGTH:
        raise KeyFormatError("too_long")
    if not all("!" <= char <= "~" for char in text):
        raise KeyFormatError("invalid_characters")
    return text


def normalize_key(raw: object) -> str:
    """The key as it was pasted, cleaned (Plan 6.3): spaces around it and
    invisible characters anywhere go; a line break, a tab or another control
    character gives ``KeyFormatError("invalid_characters")``, as does any
    other character outside printable ASCII. Never sends, never echoes."""
    if not isinstance(raw, str):
        raise KeyFormatError("invalid_characters")
    if any(char < " " or "\x7f" <= char <= "\x9f" for char in raw):
        raise KeyFormatError("invalid_characters")
    return check_key_format("".join(char for char in raw if char not in INVISIBLE))
