"""The quota policy of the Open Web API (Plan 3.3, 3.7; package OA-2a).

The one definition of the admission table (purpose x level, with the minimum
spacings), the limits as shares of q and the reading of the answer headers
for the request gate (request_gate.py). The positive list and the PUT list
come in from the pinned specification (package OA-1b generates them); the
list of the platform is the client's (``GET /gateways``).

A 429 is read exactly as the client classifies it (open_web_api/errors.py,
Plan 3.12): a PUT that broke its write rule -> cooldown of that path; the
daily rule broken, or a rate limit header without a recognisable broken rule
-> pause of the gateway for ``Retry-After`` (no PUT repeated); only the rule
per second -> burst (the client sends once more); no header at all (the edge
of the network) -> pause of every access. A 2xx PUT whose write rule has
nothing left starts the cooldown of the path as well (Plan 3.10).

Imports neither Home Assistant nor aiohttp itself.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from typing import Final

from ..cloud_http import ErrorAnswer
from ..pointt.exceptions import GatewayRateLimited, RateLimited, WriteLimited
from ..request_gate import (
    ALLOW,
    DENY,
    AnswerFacts,
    Budget,
    PathCheck,
    PauseKind,
    Purpose,
    QuotaPolicy,
    Row,
    Rule,
    Subset,
    Thresholds,
)
from .client import PLATFORM_PATHS, path_not_offered
from .errors import BurstLimited, classify
from .headers import (
    BURST_RULE,
    DEFAULT_RULE,
    WRITE_RULE,
    RateLimits,
    parse_rate_limits,
)

# The policy of the specification when no header names one (Plan 3.7).
FALLBACK_QUOTA: Final = 1000
FALLBACK_WINDOW: Final = 86400
BURST_QUOTA: Final = 10
BURST_WINDOW: Final = 1

THRESHOLDS: Final = Thresholds()

# Zulassung je Zweck und Stufe (Plan 3.7): normal, low, critical, exhausted.
# The order is the rank of the purposes in the queue (write first).
ADMISSION: Final[Mapping[Purpose, Row]] = {
    # The guard values, PUT and reading back; exhausted: refused with a message.
    Purpose.WRITE: (ALLOW, ALLOW, ALLOW, DENY),
    # Dialog probes (G2, gateway and key check).
    Purpose.PROBE_USER: (ALLOW, ALLOW, Rule(every_seconds=1800.0), DENY),
    # The button and update_entity: replaces the next cycle; one full read per
    # main interval; in low only settings; in critical answered without a
    # request.
    Purpose.EXPLICIT: (
        Rule(every_main=1.0, spaced=frozenset({Subset.ALL})),
        Rule(subsets=frozenset({Subset.SETTINGS})),
        DENY,
        DENY,
    ),
    # The main readings, the stand-in in OL and the first read after a start;
    # in critical only without local readings (O), shorter than the validity.
    Purpose.POLL_CORE: (
        ALLOW,
        Rule(every_main=2.0),
        Rule(every_main=3.0, only_without_local=True),
        DENY,
    ),
    # Settings and /notifications.
    Purpose.POLL_SETTINGS: (ALLOW, ALLOW, Rule(every_seconds=3600.0), DENY),
    # Probes after an outage, the new check after 404/422/401.
    Purpose.PROBE_RECOVERY: (ALLOW, ALLOW, Rule(every_seconds=1800.0), DENY),
    # Discovery (at most 0.2 q of own requests per 24 h); in low the core only.
    Purpose.DISCOVERY: (ALLOW, Rule(subsets=frozenset({Subset.CORE})), DENY, DENY),
    Purpose.RECORDING: (ALLOW, DENY, DENY, DENY),
    # Counted in the diagnostics; never in a test (INV-36).
    Purpose.UNCLASSIFIED: (ALLOW, DENY, DENY, DENY),
}

# The pause of a 429 by the class the client gives it (exact classes).
_PAUSES: Final[Mapping[type, PauseKind]] = {
    WriteLimited: "path",
    BurstLimited: "burst",
    GatewayRateLimited: "gateway",
    RateLimited: "access",
}


def _budget(limits: RateLimits | None, name: str) -> Budget | None:
    if limits is None or name not in limits.rules:
        return None
    policy = limits.policies.get(name)
    return Budget(
        limits.rules[name].available,
        policy.quota if policy else None,
        policy.window if policy else None,
    )


# The pinned write limit (quota, window) of a concrete PUT path, None for a
# path without one (OA-1b, _spec_catalog.WebCatalog.write_limit).
type WriteLimits = Callable[[str], tuple[int, int] | None]


def fallback_wait(write_limits: WriteLimits | None, path: str) -> float | None:
    """Plan 3.10: the cooldown of a path whose evidence names no time: the
    window of its pinned write rule divided by its quota (the distance to the
    next token at a steady refill, 12 h for 2 in 24 h); None without a rule."""
    limit = write_limits(path) if write_limits is not None else None
    if limit is None or limit[0] <= 0:
        return None
    return limit[1] / limit[0]


def read_answer(
    method: str,
    path: str,
    status: int,
    headers: Mapping[str, str],
    now: float,
    write_limits: WriteLimits | None = None,
) -> AnswerFacts:
    """The facts of one answer for the gate; ``now`` is the wall clock (for
    a ``Retry-After`` date and the end of a write cooldown). Evidence for
    the cooldown of a path without a time falls back to its pinned rule
    (``write_limits``, Plan 3.10); the next answer that names one counts."""
    limits = parse_rate_limits(headers)
    pause: PauseKind | None = None
    wait: float | None = None
    if status == 429:
        error = classify(ErrorAnswer(method.upper(), 429, headers, path), now=now)
        pause = _PAUSES.get(type(error))
        if isinstance(error, WriteLimited):
            wait = None if error.until is None else max(0.0, error.until - now)
        else:
            wait = getattr(error, "retry_after", None)
    elif (
        method.upper() == "PUT"
        and 200 <= status < 300
        and limits is not None
        and WRITE_RULE in limits.rules
        and not limits.rules[WRITE_RULE].available
    ):
        pause = "path"
        wait = limits.wait_of((WRITE_RULE,))
    if pause == "path" and wait is None:
        wait = fallback_wait(write_limits, path)
    return AnswerFacts(
        budget=_budget(limits, DEFAULT_RULE),
        burst=_budget(limits, BURST_RULE),
        pause=pause,
        wait=wait,
    )


def open_web_api_policy(
    allowed: PathCheck,
    put_paths: Iterable[str],
    write_limits: WriteLimits | None = None,
) -> QuotaPolicy:
    """The policy of the Open Web API with the positive list, the PUT list
    and the write limits of the pinned specification."""

    def answer(
        method: str, path: str, status: int, headers: Mapping[str, str], now: float
    ) -> AnswerFacts:
        return read_answer(method, path, status, headers, now, write_limits)

    return QuotaPolicy(
        allowed_paths=allowed,
        put_paths=frozenset(put_paths),
        platform_paths=PLATFORM_PATHS,
        thresholds=THRESHOLDS,
        purposes=ADMISSION,
        read_answer=answer,
        refusal=path_not_offered,
        quota=FALLBACK_QUOTA,
        window=FALLBACK_WINDOW,
        burst_quota=BURST_QUOTA,
        burst_window=BURST_WINDOW,
    )
