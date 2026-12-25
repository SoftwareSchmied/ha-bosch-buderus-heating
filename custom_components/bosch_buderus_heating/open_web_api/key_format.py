"""The format of an Open Web API key (Plan 6.3, FR-29).

The key is checked before anything is sent: not empty, not too long, only
printable ASCII without spaces. An error names the reason only, never the
key. Without Home Assistant.
"""

from __future__ import annotations

from typing import Final

# Generously above the measured keys; a longer text is no key.
MAX_KEY_LENGTH: Final = 256
REASONS: Final = frozenset({"empty", "too_long", "invalid_characters"})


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
