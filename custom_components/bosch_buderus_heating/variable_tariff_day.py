"""The price list of the current day of a K30/K40, read like the app (F-07).

The regular reading of ``/system/variableTariff/priceInfo`` comes without a
period. Like the HomeCom Easy app, the list of the current day is read once a
day with ``?interval=<day>`` (the day of Home Assistant), after a cycle and
only where the gateway reported the path; never on an iCom gateway, in a
read-only view or during a pause of the cloud access. After a failure once
more each hour; after a refusal (403, 404, 405), a needed sign-in, an empty
list or an answer of another form on the next day, so such an answer costs
one request a day; a rate limit pauses the cloud access as every request
does. The
answer counts for its day (``variable_tariff_prices``), the regular reading
otherwise. The diagnostics keep the result class, the attempts and the number
of entries; no price. Expected, untested on a real installation.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from time import monotonic
from typing import TYPE_CHECKING, Final

from homeassistant.util import dt as dt_util

from .icom_profile import is_icom_gateway
from .pointt import Resource
from .pointt.exceptions import RateLimited, SourceStopped
from .tbso_hours import Outcome, classify
from .variable_tariff_prices import PRICE_INFO_PATH, entries

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)
RETRY_INTERVAL: Final = timedelta(hours=1)
# Not asked again on the same day: an empty list or another form is an
# answer for the day as well.
_DAILY: Final = frozenset(
    {Outcome.REFUSED, Outcome.SIGN_IN_REQUIRED, Outcome.UNEXPECTED_FORM}
)


@dataclass(slots=True)
class PriceDay:
    """The list of the current day and the result of the last request."""

    day: date | None = None
    resource: Resource | None = None
    outcome: Outcome | None = None
    attempts: int = 0
    _asked: date | None = None
    _next_try: float = 0.0

    def for_day(self, day: date) -> Resource | None:
        """The answer for ``day``, if it was read."""
        return self.resource if self.day == day else None

    def due(self, day: date, now: float) -> bool:
        """Whether the list of ``day`` is to be asked for now."""
        if self.for_day(day) is not None:
            return False
        return self._asked != day or now >= self._next_try

    def diagnostics(self) -> dict[str, object]:
        """The result class, the attempts and the number of entries."""
        return {
            "outcome": self.outcome.value if self.outcome is not None else None,
            "attempts": self.attempts,
            "entries": len(entries(self.resource))
            if self.resource is not None
            else None,
        }


def applies(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    """A gateway (no iCom gateway) that reported the price list."""
    return (
        not is_icom_gateway(coordinator.gateway)
        and PRICE_INFO_PATH in coordinator.resources
    )


async def async_read_price_day(
    coordinator: BoschBuderusDataUpdateCoordinator,
    on_rate_limit: Callable[[RateLimited], None] | None = None,
) -> None:
    """After a cycle: read the list of today when it is due."""
    holder = coordinator.price_day
    if not applies(coordinator):
        holder.day = holder.resource = None
        return
    day = dt_util.now().date()
    now = monotonic()
    if not holder.due(day, now):
        return
    holder._asked = day
    holder.attempts += 1
    try:
        resource = await coordinator.app_client.get_price_info(
            coordinator.gateway.gateway_id, day
        )
    except SourceStopped:
        return
    except Exception as error:  # one failed request never breaks the cycle
        outcome = classify(error)
        if isinstance(error, RateLimited) and on_rate_limit is not None:
            on_rate_limit(error)
        _LOGGER.debug(
            "The price list of the day was not read: %s (%s)",
            outcome.value,
            type(error).__name__,
        )
        _failed(holder, outcome, now)
        return
    if not isinstance(resource, Resource) or not entries(resource):
        _failed(holder, Outcome.UNEXPECTED_FORM, now)
        return
    holder.day, holder.resource, holder.outcome = day, resource, Outcome.OK


def _failed(holder: PriceDay, outcome: Outcome, now: float) -> None:
    holder.day = holder.resource = None
    holder.outcome = outcome
    holder._next_try = (
        math.inf if outcome in _DAILY else now + RETRY_INTERVAL.total_seconds()
    )
