"""A wave of HTTP 406 answers is a short refusal of the whole gateway (P21.9).

Some gateways answer HTTP 406 for every reading of a request for a while,
mostly right after a gateway timeout (504), for example of the firmware
version, while the appliance works and the app shows it. Such a wave says
nothing about a single reading. Its 406 items are turned into answers without
data for the reading (``RefusalWave``), so the polling holds the last good
values within their validity limit and treats the request like one in which
every reading answered a server error: no reading is ended, paused or marked
as not supported, and the circuit breaker handles the outage. The
supplementary reads keep such paths pending at first; a refusal that lasts
counts towards their missing answers, so they are not read for good.

A 406 in a request with fewer than three readings, or next to a reading with
data or another client error, stays an explicit answer for that reading. The
discovery keeps its own rules: there a refused directory (403 or 406) is
routine and its known children are read instead.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace
from typing import Final

from .pointt import BatchItemResult, RefusalWave
from .pointt.models import no_answer_in_time

NOT_ACCEPTABLE: Final = 406
# Answers that a path not offered by the device gives every time.
SETTLED_REFUSALS: Final = frozenset({403, 404})
_NONE: Final[Mapping[str, int]] = {}
# Fewer readings than this cannot tell a wave from readings that are refused
# for good; such answers stay explicit.
MIN_WAVE_ITEMS: Final = 3


def settled_refusal(item: BatchItemResult, settled: Mapping[str, int]) -> bool:
    """A reading of a path that answered 403 or 404 before, answering the same
    again (``settled``: such paths with that answer, see
    ``SETTLED_REFUSALS``)."""
    return settled.get(item.path) == item.status


def is_refusal_wave(
    results: Iterable[BatchItemResult], settled: Mapping[str, int] = _NONE
) -> bool:
    """At least three readings, none with data, each 406, a server error or no
    answer in time (408, 499), at least one 406. A path not offered by the
    device (``settled``) that answers 403 or 404 as before says nothing about a
    wave and is left out."""
    items = tuple(item for item in results if not settled_refusal(item, settled))
    return (
        len(items) >= MIN_WAVE_ITEMS
        and all(
            item.resource is None
            and item.status is not None
            and (
                item.status == NOT_ACCEPTABLE
                or item.status >= 500
                or no_answer_in_time(item.status)
            )
            for item in items
        )
        and any(item.status == NOT_ACCEPTABLE for item in items)
    )


def without_refusal_wave(
    results: tuple[BatchItemResult, ...], settled: Mapping[str, int] = _NONE
) -> tuple[BatchItemResult, ...]:
    """The results with the 406 items of a wave as answers without data."""
    if not is_refusal_wave(results, settled):
        return results
    return tuple(
        replace(item, status=None, error=RefusalWave())
        if item.status == NOT_ACCEPTABLE
        else item
        for item in results
    )


def is_wave_item(result: BatchItemResult) -> bool:
    """A reading of a request that was a refusal wave."""
    return result.resource is None and isinstance(result.error, RefusalWave)
