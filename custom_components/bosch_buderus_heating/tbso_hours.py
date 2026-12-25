"""The optimised hours of the tariff optimisation of an iCom heat pump (P11.5).

While the tariff optimisation (SmartGrid, TBSO) of an iCom gateway is on and
a tariff is chosen (``variable_tariff.tariff_selected``), the manufacturer's
tariff service tells for each hour of a day whether it is an optimised hour.
This module asks it through the cloud, read only, in two ways (``Route``):
first the way the HomeCom Easy app takes
(``tariff/gateways/{gateway}/hcRetroBridge/gservice_tariff/relativePrice/
{tariff}?recording-type=average``, without a day), and when that one does not
answer, the way through the resources of the gateway
(``/gservice_tariff/relativePrice/{tariff}?interval={day}``, for the day of
Home Assistant). The way that answered is asked first afterwards. Either
answer lists up to 24 hours like a recording (``y`` and ``c``): an hour
with ``c`` 0 counts 0, otherwise ``y / c``; the value 1 is an optimised
hour. The answer of the first way counts for the day it was asked on.
The current hour is the hour of the gateway clock (the time of Home
Assistant plus the deviation of the gateway clock while it is
read, see ``gateway_clock``), on the day of that clock. An answer with one
place per hour of the day (23 or 25 on the days the summer time starts or
ends) counts in hours since local midnight, like a recording; on those days
an hour that an answer of another length does not place clearly has no
value.

One request a day (two while the first way does not answer). After a failure
one more each hour; a way that refused (401, 403, 404, 405) is asked again
only on the next day, and the other way is still asked then: a needed
sign-in ends the day only when the last way answers so. While no way has
answered yet, a way that asked for a sign-in is asked last, so a refused
way does not force a new sign-in token every day.

Prices (disabled by default): only while an enabled price entity listens
(``prices_wanted``), the prices of each hour of the day are read once a day
over the way that answered the hours (``recording-type=actual``; on the
second way with ``sample-rate=P1H`` for the hours of the day). An hour with
``c`` 0 has no price. The same retry rules apply; a failed price read
changes nothing else.

The current hour has a known tariff status while the hours of the current day
are read and the current hour has a value (``status_known``); the setpoints
of the heating circuits are not changed then (P11.1). The tariff readings
count as the entities show them: a failed hourly read of them keeps the
last values within their validity limit, so the hours of the day stay; only
the optimisation switched off, another tariff or readings past that limit
end them. Without the tariff optimisation, with tariff 0 or 5, on a plant
that is not a heat pump and on every other gateway nothing is asked.
Without an answer for the current day there is no value.
The diagnostics keep the way that answered, the result class and the HTTP
status of each way and the number of hours and prices only: no prices, no
tariff name, no identifier. Expected, untested on
a real installation.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta, tzinfo
from enum import StrEnum
from time import monotonic
from typing import TYPE_CHECKING, Final

from homeassistant.util import dt as dt_util

from .icom_profile import is_icom_gateway
from .numbers import finite_number as _finite
from .pointt.exceptions import (
    AuthenticationError,
    InvalidPayload,
    RateLimited,
    RequestTimeout,
    ResourceForbidden,
    ResourceNotAcceptable,
    ResourceNotFound,
    ServiceUnavailable,
    SourceStopped,
    TransportError,
    UnexpectedHttpStatus,
)
from .variable_tariff import (
    TARIFF_ENABLE_PATH,
    TARIFF_ID_PATH,
    tariff_enabled,
    tariff_id,
    tariff_selected,
)

if TYPE_CHECKING:
    from .coordinator import BoschBuderusDataUpdateCoordinator, ResourceSnapshot
    from .pointt import Resource

_LOGGER = logging.getLogger(__name__)

RETRY_INTERVAL: Final = timedelta(hours=1)
# The most hours of a day: 25 on the day the summer time ends.
MAX_HOURS_PER_DAY: Final = 25
# The plant kinds with a heat pump.
HEAT_PUMP_KINDS: Final = frozenset({"heat_pump", "hybrid"})
_OPTIMISED: Final = 1.0
_TOLERANCE: Final = 1e-6


class Outcome(StrEnum):
    """The result class of one request (diagnostics)."""

    OK = "ok"
    REFUSED = "refused"
    SIGN_IN_REQUIRED = "sign_in_required"
    RATE_LIMITED = "rate_limited"
    NO_ANSWER = "no_answer"
    SERVER_ERROR = "server_error"
    UNEXPECTED_STATUS = "unexpected_status"
    UNEXPECTED_FORM = "unexpected_form"
    ERROR = "error"


# Not asked again on the same day.
_DAILY: Final = frozenset({Outcome.REFUSED, Outcome.SIGN_IN_REQUIRED})


def classify(error: Exception) -> Outcome:
    """The result class of a failed request."""
    if isinstance(error, ResourceForbidden | ResourceNotFound) or (
        isinstance(error, UnexpectedHttpStatus) and error.status == 405
    ):
        return Outcome.REFUSED
    if isinstance(error, AuthenticationError):
        return Outcome.SIGN_IN_REQUIRED
    if isinstance(error, RateLimited):
        return Outcome.RATE_LIMITED
    if isinstance(error, InvalidPayload):
        return Outcome.UNEXPECTED_FORM
    if isinstance(error, ServiceUnavailable):
        return Outcome.SERVER_ERROR
    if isinstance(error, UnexpectedHttpStatus | ResourceNotAcceptable):
        return Outcome.UNEXPECTED_STATUS
    if isinstance(error, RequestTimeout | TransportError):
        return Outcome.NO_ANSWER
    return Outcome.ERROR


def _status(error: Exception) -> int | None:
    status = getattr(error, "status", None)
    if isinstance(error, AuthenticationError) and status is None:
        return 401
    if isinstance(error, RateLimited) and status is None:
        return 429
    return status if isinstance(status, int) and not isinstance(status, bool) else None


def _hour(item: object) -> float | None:
    """One hour: 0 with ``c`` 0, otherwise ``y / c``; None when unreadable."""
    if not isinstance(item, Mapping):
        return None
    count = _finite(item.get("c"))
    if count is None:
        return None
    if abs(count) <= _TOLERANCE:
        return 0.0
    value = _finite(item.get("y"))
    return None if value is None else value / count


def parse_hours(payload: object) -> tuple[float | None, ...] | None:
    """The hours of an answer (at most 25); None for another form. An hour
    that cannot be read has no value; the others stay."""
    if not isinstance(payload, Mapping):
        return None
    items = payload.get("recording")
    if not isinstance(items, list):
        return None
    return tuple(_hour(item) for item in items[:MAX_HOURS_PER_DAY])


def is_optimised(value: float | None) -> bool | None:
    """Whether an hour is optimised (value 1); None without a value."""
    if value is None:
        return None
    return abs(value - _OPTIMISED) <= _TOLERANCE


def _fresh(
    snapshots: Mapping[str, ResourceSnapshot | None], path: str
) -> Resource | None:
    from .coordinator import Freshness

    snapshot = snapshots.get(path)
    if (
        snapshot is None
        or not snapshot.available
        or snapshot.freshness is not Freshness.FRESH
        or snapshot.resource.path != path
    ):
        return None
    return snapshot.resource


def requested_tariff(
    coordinator: BoschBuderusDataUpdateCoordinator,
    snapshots: Mapping[str, ResourceSnapshot | None],
) -> int | None:
    """The tariff number to ask for, or None: an iCom heat pump whose tariff
    optimisation is on with a tariff other than 0."""
    if not is_icom_gateway(coordinator.gateway):
        return None
    if tariff_enabled(_fresh(snapshots, TARIFF_ENABLE_PATH)) is not True:
        return None
    reading = _fresh(snapshots, TARIFF_ID_PATH)
    number = tariff_id(reading)
    if number is None or tariff_selected(reading) is not True:
        return None
    from . import plant_inputs

    plant = plant_inputs.current_plant(coordinator)
    if plant is None or plant.plant_kind not in HEAT_PUMP_KINDS:
        return None
    return number


def _current_or_shown(
    coordinator: BoschBuderusDataUpdateCoordinator,
    snapshots: Mapping[str, ResourceSnapshot | None],
) -> dict[str, ResourceSnapshot | None]:
    """The tariff readings of this cycle where they are current, otherwise
    the ones the entities show (X76): a failed read keeps the last values
    within their validity limit, like ``shown_tariff``."""
    from .coordinator import Freshness

    found: dict[str, ResourceSnapshot | None] = {}
    for path in (TARIFF_ENABLE_PATH, TARIFF_ID_PATH):
        snapshot = snapshots.get(path)
        if (
            snapshot is not None
            and snapshot.available
            and snapshot.freshness is Freshness.FRESH
        ):
            found[path] = snapshot
        else:
            found[path] = coordinator.display_snapshot(path)
    return found


def shown_tariff(coordinator: BoschBuderusDataUpdateCoordinator) -> int | None:
    """``requested_tariff`` over the readings an entity shows."""
    return requested_tariff(
        coordinator,
        {
            path: coordinator.display_snapshot(path)
            for path in (TARIFF_ENABLE_PATH, TARIFF_ID_PATH)
        },
    )


def gateway_time(
    coordinator: BoschBuderusDataUpdateCoordinator, now: datetime
) -> datetime:
    """The time of the gateway clock: ``now`` plus the deviation of the
    gateway clock while it is read; both the day and the hour come from it."""
    from .gateway_clock import clock_path, deviation_seconds

    data = coordinator.data or {}
    path = clock_path(data)
    deviation = None
    if path is not None and (resource := _fresh(data, path)) is not None:
        snapshot = data[path]
        deviation = deviation_seconds(
            resource.value, snapshot.last_success, dt_util.get_default_time_zone()
        )
    # In UTC: local time arithmetic would lose the second reading of the hour
    # that comes twice when the summer time ends.
    return now.astimezone(UTC) + timedelta(seconds=deviation or 0)


def _places(count: int, day: date, moment: datetime, zone: tzinfo) -> tuple[int, ...]:
    """The places in an answer of ``count`` hours for ``day`` that may hold
    the hour of ``moment``.

    An answer with one place per hour of the day (23 or 25 on the days the
    summer time starts or ends) is counted in hours since local midnight,
    like a recording. Any other answer may count in hours since midnight or
    in hours of the clock: both places, which are the same on every other
    day; they must agree.
    """
    from .recordings.parse import HOUR, day_hours, local_midnight

    midnight = local_midnight(day, zone).astimezone(UTC)
    elapsed = int((moment.astimezone(UTC) - midnight).total_seconds() // HOUR)
    if count == day_hours(day, zone):
        return (elapsed,)
    return tuple(dict.fromkeys((moment.astimezone(zone).hour, elapsed)))


def optimised_at(
    hours: tuple[float | None, ...], day: date, moment: datetime, zone: tzinfo
) -> bool | None:
    """Whether the hour of ``moment`` is optimised in the hours of ``day``;
    None for another day, a place without a value or an hour whose places do
    not agree (an answer of unclear form on a day the summer time starts or
    ends)."""
    if moment.astimezone(zone).date() != day:
        return None
    states = {
        is_optimised(hours[place]) if place < len(hours) else None
        for place in _places(len(hours), day, moment, zone)
    }
    return states.pop() if len(states) == 1 else None


def optimised_hours(
    hours: tuple[float | None, ...], day: date, zone: tzinfo
) -> list[int]:
    """The hours of the clock of ``day`` that are optimised (an hour that
    comes twice counts once)."""
    from .recordings.parse import day_hours, local_midnight

    midnight = local_midnight(day, zone).astimezone(UTC)
    shown: list[int] = []
    for index in range(day_hours(day, zone)):
        moment = midnight + timedelta(hours=index)
        hour = moment.astimezone(zone).hour
        if optimised_at(hours, day, moment, zone) and hour not in shown:
            shown.append(hour)
    return shown


class Route(StrEnum):
    """The two ways to the tariff service (diagnostics)."""

    BRIDGE = "bridge"
    RESOURCE = "resource"


@dataclass(slots=True)
class _Attempt:
    """The result of the last request of one way."""

    outcome: Outcome | None = None
    status: int | None = None
    refused_on: date | None = None


def _values_of(
    payload: object, value: Callable[[object], float | None]
) -> tuple[float | None, ...] | None:
    if not isinstance(payload, Mapping):
        return None
    items = payload.get("recording")
    if not isinstance(items, list):
        return None
    return tuple(value(item) for item in items[:MAX_HOURS_PER_DAY])


def _price(item: object) -> float | None:
    """One price: ``y / c``; no price with ``c`` 0 or unreadable."""
    if not isinstance(item, Mapping):
        return None
    count = _finite(item.get("c"))
    value = _finite(item.get("y"))
    if count is None or value is None or abs(count) <= _TOLERANCE:
        return None
    return value / count


def parse_prices(payload: object) -> tuple[float | None, ...] | None:
    """The prices of an answer (at most 25); None for another form."""
    return _values_of(payload, _price)


class OptimisedHours:
    """The hours of the current day and the result of the last request."""

    def __init__(self) -> None:
        self.tariff: int | None = None
        self.day: date | None = None
        self.hours: tuple[float | None, ...] | None = None
        self.outcome: Outcome | None = None
        self.status: int | None = None
        self.attempts = 0
        # The way that answered last; asked first.
        self.route: Route | None = None
        self._routes: dict[Route, _Attempt] = {item: _Attempt() for item in Route}
        self._asked: tuple[int, date] | None = None
        self._next_try = 0.0
        # R-31: the prices of the day, only while an entity listens.
        self.prices_wanted = 0
        self.prices: tuple[float | None, ...] | None = None
        self.prices_key: tuple[int, date] | None = None
        self.prices_outcome: Outcome | None = None
        self.prices_status: int | None = None
        self.prices_attempts = 0
        self._prices_asked: tuple[int, date] | None = None
        self._prices_next_try = 0.0

    def hours_for(self, tariff: int, day: date) -> tuple[float | None, ...] | None:
        """The hours of this tariff and day, if they were read."""
        if self.hours is None or (self.tariff, self.day) != (tariff, day):
            return None
        return self.hours

    def prices_for(self, tariff: int, day: date) -> tuple[float | None, ...] | None:
        """The prices of this tariff and day, if they were read."""
        if self.prices is None or self.prices_key != (tariff, day):
            return None
        return self.prices

    def _due(self, tariff: int, day: date, now: float) -> bool:
        if self.hours_for(tariff, day) is not None:
            return False
        return self._asked != (tariff, day) or now >= self._next_try

    def _order(self, day: date) -> tuple[Route, ...]:
        """The ways to ask now: the one that answered last first; while none
        answered, a way that asked for a sign-in last; a way that refused
        today is left out."""
        first = self.route or Route.BRIDGE
        order = (first, *(item for item in Route if item is not first))
        if self.route is None:
            order = (
                *(item for item in order if not self._signed_out(item)),
                *(item for item in order if self._signed_out(item)),
            )
        return tuple(item for item in order if self._routes[item].refused_on != day)

    def _signed_out(self, route: Route) -> bool:
        return self._routes[route].outcome is Outcome.SIGN_IN_REQUIRED

    async def _fetch(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        route: Route,
        tariff: int,
        day: date,
        *,
        prices: bool,
    ) -> object:
        client = coordinator.app_client
        gateway_id = coordinator.gateway.gateway_id
        if route is Route.BRIDGE:
            return await client.get_tariff_bridge(
                gateway_id, tariff, "actual" if prices else "average"
            )
        if prices:
            return await client.get_tariff_prices(gateway_id, tariff, day)
        return await client.get_tariff_hours(gateway_id, tariff, day)

    async def async_refresh(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        snapshots: Mapping[str, ResourceSnapshot | None],
        on_rate_limit: Callable[[RateLimited], None] | None = None,
    ) -> None:
        """After a cycle: ask for the hours of today when they are due, then
        for the prices of today when an entity wants them."""
        tariff = requested_tariff(
            coordinator, _current_or_shown(coordinator, snapshots)
        )
        if tariff is None:
            # Off, no tariff, no heat pump, or the tariff readings are past
            # their validity limit: nothing shown, nothing asked.
            self.tariff = self.day = self.hours = None
            self.prices = self.prices_key = None
            return
        day = dt_util.now().date()
        now = monotonic()
        if self._due(tariff, day, now) and not await self._async_read_hours(
            coordinator, tariff, day, now, on_rate_limit
        ):
            return
        if (
            self.prices_wanted > 0
            and self.hours_for(tariff, day) is not None
            and self.route is not None
        ):
            await self._async_read_prices(
                coordinator, tariff, day, now, self.route, on_rate_limit
            )

    async def _async_read_hours(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        tariff: int,
        day: date,
        now: float,
        on_rate_limit: Callable[[RateLimited], None] | None,
    ) -> bool:
        """Ask the ways in order until one answers; False when the cycle
        should ask nothing more (stopped, rate limited, no way answered).

        A refusal or a needed sign-in (401) of one way leaves that way out
        for the day and the next way is asked; only when the last way asks
        for a sign-in as well, the day ends."""
        self._asked = (tariff, day)
        self.attempts += 1
        last: tuple[Outcome, int | None] = (Outcome.REFUSED, None)
        for route in self._order(day):
            attempt = self._routes[route]
            try:
                payload = await self._fetch(
                    coordinator, route, tariff, day, prices=False
                )
            except SourceStopped:
                return False
            except Exception as error:  # one failed request never breaks the cycle
                outcome = classify(error)
                status = _status(error)
                attempt.outcome, attempt.status = outcome, status
                if outcome in _DAILY:
                    attempt.refused_on = day
                _LOGGER.debug(
                    "The optimised hours were not read (%s): %s (%s)",
                    route.value,
                    outcome.value,
                    type(error).__name__,
                )
                last = (outcome, status)
                if isinstance(error, RateLimited):
                    if on_rate_limit is not None:
                        on_rate_limit(error)
                    break
                continue
            hours = parse_hours(payload)
            if hours is None:
                attempt.outcome, attempt.status = Outcome.UNEXPECTED_FORM, None
                last = (Outcome.UNEXPECTED_FORM, None)
                continue
            attempt.outcome, attempt.status = Outcome.OK, None
            self.tariff, self.day, self.hours = tariff, day, hours
            self.outcome, self.status = Outcome.OK, None
            self.route = route
            return True
        self._failed(last[0], last[1], now, all_refused=not self._order(day))
        return False

    async def _async_read_prices(
        self,
        coordinator: BoschBuderusDataUpdateCoordinator,
        tariff: int,
        day: date,
        now: float,
        route: Route,
        on_rate_limit: Callable[[RateLimited], None] | None,
    ) -> None:
        """R-31: the prices of today over the way that answered the hours."""
        key = (tariff, day)
        if self.prices_for(tariff, day) is not None or (
            self._prices_asked == key and now < self._prices_next_try
        ):
            return
        self._prices_asked = key
        self.prices_attempts += 1
        try:
            payload = await self._fetch(coordinator, route, tariff, day, prices=True)
        except SourceStopped:
            return
        except Exception as error:  # one failed request never breaks the cycle
            outcome = classify(error)
            if isinstance(error, RateLimited) and on_rate_limit is not None:
                on_rate_limit(error)
            self._prices_failed(outcome, _status(error), now)
            return
        prices = parse_prices(payload)
        if prices is None:
            self._prices_failed(Outcome.UNEXPECTED_FORM, None, now)
            return
        self.prices, self.prices_key = prices, key
        self.prices_outcome, self.prices_status = Outcome.OK, None

    def _prices_failed(self, outcome: Outcome, status: int | None, now: float) -> None:
        self.prices = self.prices_key = None
        self.prices_outcome, self.prices_status = outcome, status
        self._prices_next_try = (
            math.inf if outcome in _DAILY else now + RETRY_INTERVAL.total_seconds()
        )

    def _failed(
        self, outcome: Outcome, status: int | None, now: float, *, all_refused: bool
    ) -> None:
        self.tariff = self.day = self.hours = None
        self.outcome, self.status = outcome, status
        # A way that asked for a sign-in is out for the day (refused_on); a
        # way that failed only for now is asked again after the interval.
        self._next_try = (
            math.inf if all_refused else now + RETRY_INTERVAL.total_seconds()
        )

    def diagnostics(self) -> dict[str, object]:
        """The way that answered, the result class and status of each way,
        the number of hours and prices; no values."""
        return {
            "outcome": self.outcome.value if self.outcome is not None else None,
            "status": self.status,
            "hours": len(self.hours) if self.hours is not None else None,
            "attempts": self.attempts,
            "route": self.route.value if self.route is not None else None,
            "routes": {
                route.value: {
                    "outcome": attempt.outcome.value
                    if attempt.outcome is not None
                    else None,
                    "status": attempt.status,
                }
                for route, attempt in self._routes.items()
            },
            "prices": {
                "wanted": self.prices_wanted > 0,
                "outcome": self.prices_outcome.value
                if self.prices_outcome is not None
                else None,
                "status": self.prices_status,
                "count": len(self.prices) if self.prices is not None else None,
                "attempts": self.prices_attempts,
            },
        }


def status_known(coordinator: BoschBuderusDataUpdateCoordinator) -> bool:
    """P11.1: whether the current hour has a known tariff status: the hours
    of the current day are read and the current hour of the gateway clock
    has a value in them."""
    tariff = shown_tariff(coordinator)
    if tariff is None:
        return False
    now = dt_util.now()
    day = now.date()
    hours = coordinator.tbso_hours.hours_for(tariff, day)
    if hours is None:
        return False
    moment = gateway_time(coordinator, now)
    return optimised_at(hours, day, moment, dt_util.get_default_time_zone()) is not None


def value_at(
    values: tuple[float | None, ...], day: date, moment: datetime, zone: tzinfo
) -> float | None:
    """The value of the hour of ``moment`` in the values of ``day`` (the
    prices of the day); None for another day, a place without a value or
    places that do not agree."""
    if moment.astimezone(zone).date() != day:
        return None
    found = {
        values[place] if place < len(values) else None
        for place in _places(len(values), day, moment, zone)
    }
    return found.pop() if len(found) == 1 else None
