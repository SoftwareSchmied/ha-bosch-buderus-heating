"""X106: the keys that make the unique IDs of the entities.

The description key of a reading's entity is part of its unique ID
(``<gateway>:<key>…``); a different key orphans the entity of every
installation. The platforms take it from here, not from another platform.
"""

from __future__ import annotations


def semantic_key(path: str, subkey: str | None) -> str:
    """The key of a reading: its path with ``:`` instead of ``/``, and the key of
    a value within it (``/a/b``, ``x`` → ``a:b:x``)."""
    normalized = path.strip("/").replace("/", ":")
    return f"{normalized}:{subkey}" if subkey else normalized
