"""JSON answers from outside the integration, read within fixed bounds.

Python's own reader stops on a text nested deeper than its stack allows with
a RecursionError, which is no JSON error; here it is an unusable answer like
any text that is no JSON (JsonAnswerError, a ValueError). An integer beyond
the range of a float, also one with more digits than Python converts, is read
as an infinite number, as 1e400 is: no reading can have it, and every reader
already knows what an infinite number in its answers means. Nesting is
bounded so that the readers after this one may walk an answer without running
out of stack. An object that names the same key twice is no answer either: it
has no single value, and the local reader refuses it the same way.

Pure logic: no Home Assistant import, no I/O, no state.
"""

from __future__ import annotations

import json
import math
from typing import Final

# Far deeper than any answer of a gateway or a cloud service (they nest a
# handful of levels), far below the stack of the readers after this one.
MAX_DEPTH: Final = 64


class JsonAnswerError(ValueError):
    """A fixed reason, never the text of the answer."""


class _DuplicateKey(ValueError):
    pass


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """X106: an object with a key named twice is refused, as locally."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise _DuplicateKey
    return result


def _integer(text: str) -> int | float:
    """An integer of the answer; beyond the float range an infinite number."""
    try:
        number = int(text)
    except ValueError:  # more digits than Python converts at all
        return -math.inf if text.startswith("-") else math.inf
    try:
        float(number)
    except OverflowError:
        return -math.inf if number < 0 else math.inf
    return number


def load_answer(
    text: bytes | str, *, strict: bool = True, max_depth: int = MAX_DEPTH
) -> object:
    """The JSON value of an answer. Raises JsonAnswerError for a text that is
    no JSON (also no UTF-8 or UTF-16/32 text), that names a key of an object
    twice or that nests deeper than ``max_depth`` arrays and objects."""
    try:
        value: object = json.loads(
            text, parse_int=_integer, strict=strict, object_pairs_hook=_unique
        )
    except RecursionError:
        raise JsonAnswerError("nested_too_deeply") from None
    except _DuplicateKey:
        raise JsonAnswerError("duplicate_key") from None
    except ValueError:
        raise JsonAnswerError("invalid_json") from None
    pending: list[tuple[object, int]] = [(value, 0)]
    while pending:
        item, depth = pending.pop()
        if isinstance(item, dict):
            children = list(item.values())
        elif isinstance(item, list):
            children = item
        else:
            continue
        if depth >= max_depth:
            raise JsonAnswerError("nested_too_deeply")
        pending.extend((child, depth + 1) for child in children)
    return value
