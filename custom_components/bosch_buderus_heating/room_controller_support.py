"""A room controller the cloud reports as not supported (P01.9, L-11).

The cloud answers the product type of such a controller
(``/gateway/productType``) with HTTP 400 while its other paths answer. Only
then a repair notice says so; a 400 without any other answer stays the
original error. The notice ends with an answer of the product type or a
reload of the integration.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Final

from .pointt.models import BatchItemResult
from .rrc import PRODUCT_TYPE_PATH

ISSUE_PREFIX: Final = "room_controller_not_supported_"
ISSUE_TRANSLATION_KEY: Final = "room_controller_not_supported"
NOT_SUPPORTED_STATUS: Final = 400


def product_type_answer(
    results: Iterable[BatchItemResult],
) -> tuple[int | None, bool]:
    """The status of the product type in these results (None: not read),
    and whether another path answered with data."""
    status: int | None = None
    answered = False
    for result in results:
        if result.path == PRODUCT_TYPE_PATH:
            status = 200 if result.resource is not None else result.status
        elif result.resource is not None:
            answered = True
    return status, answered


def discovery_answer(
    paths: Mapping[str, object], discovered: bool
) -> tuple[int | None, bool]:
    """The same from a discovery report (path -> report with
    ``bulk_result``, ``fallback_result`` and ``discovered``)."""
    report = paths.get(PRODUCT_TYPE_PATH)
    if report is None:
        return None, discovered
    if getattr(report, "discovered", False):
        return 200, discovered
    result = getattr(report, "fallback_result", None) or getattr(
        report, "bulk_result", None
    )
    if isinstance(result, str) and result.startswith("http_") and result[5:].isdigit():
        return int(result[5:]), discovered
    return None, discovered


def not_supported(status: int | None, answered: bool, room_controller: bool) -> bool:
    """Whether these answers report a room controller as not supported."""
    return room_controller and answered and status == NOT_SUPPORTED_STATUS
