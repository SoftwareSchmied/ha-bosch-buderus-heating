"""X143 (#155): the controller signals of a PointT gateway, for the diagnostics.

The local access of a K40 lists internal values of the controller below
``/signals`` (for example ``SC.HC1.FlowTempSetp``, the supply setpoint of heating
circuit 1). Whether the cloud offers them as well is not known. So once after
the start (``START_DELAY`` after the first cycle with data) and then once a day,
this module reads ``/signals`` through the cloud. Only when the gateway answers
it with a list, the listed signals are read, at most ``MAX_BULK_PATHS`` per
bulk request and one request per cycle, for the diagnostics of the entry:

* the name, type and unit of each signal (at most ``MAX_SIGNALS``; only names
  of letters, digits, dots and underscores);
* a value only for a short list of controller setpoints and states
  (``VALUE_SIGNALS``): the supply and room setpoints of a heating circuit,
  its requested supply temperature and the states of its eco prevention and
  heat-up optimisation, so that an early heat-up can be told apart. Only a
  number, a boolean, "true" or "false" (as the K40 reports its states) or a
  text the reading itself offers (``allowedValues``).

When the cloud refuses the list (HTTP 403, 404 or 405), a few known signals
are read directly instead (``PROBE_NAMES``, option A of #155): in the cycle
after the refused list, at most ``MAX_PROBE_PATHS`` of them in one bulk
request, only for the heating circuits the gateway has and never while a
local access of the gateway reads the signals itself. A refused signal is
asked again only with the next list, the next day; a failed request like the
list (an hour later, after ``MAX_FAILURES`` the next day). The probe shows,
per signal, its path and the gateway's answer, and type, unit and value as
above.

No entities, nothing stored, no identifiers, never a value of another signal.
Only on gateways of the K30/K40 family (by their reported type), whose local
access documents the signals; never on iCom gateways or room controllers.
The caller reads only outside the cloud pauses; a rate limit starts the pause
of the other reads (``on_rate_limit``) and the read goes on after it.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Final

from .pointt.const import MAX_BULK_PATHS
from .pointt.exceptions import RateLimited, SourceStopped
from .tbso_hours import Outcome, classify

if TYPE_CHECKING:
    from .pointt import BatchItemResult, PointTClient, Resource

_LOGGER = logging.getLogger(__name__)

SIGNALS_PATH: Final = "/signals"
REQUEST_TYPE: Final = "signals"
# A K40 lists 108 signals locally; more than this are not read.
MAX_SIGNALS: Final = 256
DAY_SECONDS: Final = 24 * 3600.0
RETRY_SECONDS: Final = 3600.0
# Not in the first minutes after a start, when every other read is due.
START_DELAY: Final = 600.0
# Failed requests in a row before the run waits for the next day.
MAX_FAILURES: Final = 3
_NAME: Final = re.compile(r"[A-Za-z0-9_.]{1,64}")
_UNIT: Final = re.compile(r"[ -~°%³²µ/]{1,16}")
_TYPE: Final = re.compile(r"[A-Za-z]{1,32}")
VALUE_SIGNALS: Final = re.compile(
    r"SC\.HC\d{1,2}\.(?:FlowTempSetp|RTSD\.CurrentRoomTempSetp"
    r"|RTSD\.PreventionEcoModeActive"
    r"|(?:[A-Za-z]+\.)?[A-Za-z]*(?:Optim|PreHeat|Preheat|HeatUp)[A-Za-z]*)"
    r"|SRC\.HC\d{1,2}\.FlowCtrl\.ReqFlowTemp"
)
_MAX_TEXT: Final = 32
_BOOLEAN_TEXTS: Final = frozenset({"true", "false"})
# Answers that tell the path is not offered: asked again the next day.
_REFUSED: Final = frozenset({403, 404, 405})
# Option A (#155): the signals read directly when the cloud refuses the list,
# by priority; ``{n}`` is the number of a heating circuit. The names are
# those the local access of a K40 reads, all of them in ``VALUE_SIGNALS``:
# the supply setpoint of the circuit (missing over the cloud, #155), the
# supply temperature it requests, the room setpoint the controller uses (an
# early heat-up shows there) and the state of its eco prevention.
PROBE_NAMES: Final = (
    "SC.HC{n}.FlowTempSetp",
    "SRC.HC{n}.FlowCtrl.ReqFlowTemp",
    "SC.HC{n}.RTSD.CurrentRoomTempSetp",
    "SC.HC{n}.RTSD.PreventionEcoModeActive",
)
# At most this many signals in the one request of a probe.
MAX_PROBE_PATHS: Final = 8


def _failure(status: int | None) -> str:
    """The result class of an item without a resource."""
    if status is None:
        return Outcome.NO_ANSWER.value
    if 500 <= status <= 599:
        return Outcome.SERVER_ERROR.value
    return Outcome.UNEXPECTED_STATUS.value


def signal_names(resource: Resource) -> tuple[tuple[str, ...], int]:
    """The names listed below ``/signals`` (sorted, at most ``MAX_SIGNALS``) and
    the number of listed entries left out (another form, too many)."""
    names: set[str] = set()
    skipped = 0
    prefix = SIGNALS_PATH + "/"
    for reference in resource.references:
        name = reference.path.removeprefix(prefix)
        if reference.path.startswith(prefix) and _NAME.fullmatch(name):
            names.add(name)
        else:
            skipped += 1
    kept = tuple(sorted(names))
    return kept[:MAX_SIGNALS], skipped + max(0, len(kept) - MAX_SIGNALS)


def _text(value: object, pattern: re.Pattern[str]) -> str | None:
    return value if isinstance(value, str) and pattern.fullmatch(value) else None


def shown_value(name: str, resource: Resource) -> tuple[bool, object]:
    """Whether a value of the signal is shown, and the value: only for a
    name of ``VALUE_SIGNALS``, and only a finite number, a boolean (also
    as the text "true" or "false", as the K40 reports its states) or a short
    text the reading offers itself."""
    if not VALUE_SIGNALS.fullmatch(name) or not resource.has_value:
        return False, None
    value = resource.value
    if isinstance(value, bool):
        return True, value
    if isinstance(value, int | float):
        return (True, value) if math.isfinite(value) else (False, None)
    if isinstance(value, str) and (
        value in _BOOLEAN_TEXTS
        or (len(value) <= _MAX_TEXT and value in resource.metadata.allowed_values)
    ):
        return True, value
    return False, None


def signal_entry(name: str, result: BatchItemResult | None) -> dict[str, object]:
    """One signal in the diagnostics."""
    if result is None or result.resource is None:
        return {"name": name, "status": result.status if result is not None else None}
    resource = result.resource
    metadata = resource.metadata
    entry: dict[str, object] = {
        "name": name,
        "type": _text(metadata.resource_type, _TYPE),
        "unit": _text(metadata.unit, _UNIT),
    }
    shown, value = shown_value(name, resource)
    if shown:
        entry["value"] = value
    return entry


def probe_names(circuits: Iterable[int]) -> tuple[str, ...]:
    """The signals of a probe for the given heating circuits: each name of
    ``PROBE_NAMES`` for every circuit before the next name, at most
    ``MAX_PROBE_PATHS``."""
    numbers = sorted({number for number in circuits if 1 <= number <= 99})
    names = [
        template.format(n=number) for template in PROBE_NAMES for number in numbers
    ]
    return tuple(names[:MAX_PROBE_PATHS])


def probe_entry(path: str, result: BatchItemResult | None) -> dict[str, object]:
    """One signal of a probe: its path, the gateway's answer and, with a
    resource, type, unit and value as for a listed signal."""
    entry: dict[str, object] = {
        "path": path,
        "status": result.status if result is not None else None,
    }
    if result is not None and result.resource is not None:
        shown = signal_entry(path.removeprefix(SIGNALS_PATH + "/"), result)
        shown.pop("name", None)
        entry.update(shown)
    return entry


@dataclass(slots=True)
class _Run:
    """A read of the list and its signals in progress."""

    names: tuple[str, ...]
    pending: list[str]
    entries: dict[str, dict[str, object]]
    skipped: int


class CloudSignals:
    """The last complete read of the signals and the state of the next one."""

    def __init__(self) -> None:
        self.outcome: str | None = None
        self.status: int | None = None
        self.attempts = 0
        self.listed: int | None = None
        self.skipped = 0
        self.signals: tuple[dict[str, object], ...] = ()
        self.read_at: float | None = None
        self._due: float | None = None
        self._failures = 0
        self._run: _Run | None = None
        # Option A (#155): the direct reads after a refused list.
        self.probe_outcome: str | None = None
        self.probe_status: int | None = None
        self.probe_attempts = 0
        self.probe_signals: tuple[dict[str, object], ...] = ()
        self.probe_read_at: float | None = None
        self._probe_names: tuple[str, ...] = ()
        self._probe_due: float | None = None
        self._probe_failures = 0

    def due(self, now: float) -> bool:
        """A request is due; the first one ``START_DELAY`` after the first ask."""
        if self._due is None:
            self._due = now + START_DELAY
        return now >= self._due

    async def async_refresh(
        self,
        client: PointTClient,
        gateway_id: str,
        now: float,
        on_rate_limit: Callable[[RateLimited], None],
        probe_circuits: Callable[[], Iterable[int]] | None = None,
    ) -> None:
        """One request when due: the list, the next signals of a run or the
        probe after a refused list. ``probe_circuits`` gives the heating
        circuits to probe (none: no probe); asked only after a refused list."""
        if self._probe_due is not None and now >= self._probe_due:
            await self._async_probe(client, gateway_id, now, on_rate_limit)
            return
        if not self.due(now):
            return
        run = self._run
        paths = (
            (SIGNALS_PATH,)
            if run is None
            else tuple(
                SIGNALS_PATH + "/" + name for name in run.pending[:MAX_BULK_PATHS]
            )
        )
        self.attempts += 1
        try:
            results = await client.get_resources_bulk(
                gateway_id, paths, request_type=REQUEST_TYPE
            )
        except SourceStopped:
            return
        except Exception as error:  # one failed request never breaks the cycle
            if isinstance(error, RateLimited):
                on_rate_limit(error)
                return
            self._failed(classify(error).value, getattr(error, "status", None), now)
            return
        by_path = {item.path: item for item in results}
        if any(item.status == 429 for item in results):
            # X122: a rate limit of a single item pauses like a whole request.
            on_rate_limit(RateLimited(retry_after=None))
        if run is None:
            self._listed(by_path.get(SIGNALS_PATH), now, probe_circuits)
        else:
            self._read(run, paths, by_path, now)

    def _listed(
        self,
        item: BatchItemResult | None,
        now: float,
        probe_circuits: Callable[[], Iterable[int]] | None = None,
    ) -> None:
        if item is None or item.status == 429:
            return
        self._probe_due = None
        if item.resource is None:
            status = item.status
            if status in _REFUSED:
                self._done(Outcome.REFUSED.value, status, now, listed=None)
                self._plan_probe(probe_circuits, now)
            else:
                self._failed(_failure(status), status, now)
            return
        names, skipped = signal_names(item.resource)
        if not names:
            # No list: nothing to read, asked again the next day.
            self._done("no_list", None, now, listed=0, skipped=skipped)
            return
        self._failures = 0
        self._run = _Run(names, list(names), {}, skipped)
        self._due = now  # the signals follow from the next cycle on
        _LOGGER.debug("The cloud lists %d controller signals", len(names))

    def _read(
        self,
        run: _Run,
        paths: Sequence[str],
        by_path: dict[str, BatchItemResult],
        now: float,
    ) -> None:
        prefix = len(SIGNALS_PATH) + 1
        limited = False
        for path in paths:
            item = by_path.get(path)
            name = path[prefix:]
            if item is not None and item.status == 429:
                limited = True
                continue
            run.entries[name] = signal_entry(name, item)
            run.pending.remove(name)
        if limited and run.pending:
            return
        if not run.pending:
            self._run = None
            self.signals = tuple(run.entries[name] for name in run.names)
            self._done(
                Outcome.OK.value, None, now, listed=len(run.names), skipped=run.skipped
            )

    def _done(
        self,
        outcome: str,
        status: int | None,
        now: float,
        *,
        listed: int | None,
        skipped: int = 0,
    ) -> None:
        self.outcome, self.status = outcome, status
        self.listed, self.skipped = listed, skipped
        if outcome != Outcome.OK.value:
            self.signals = ()
        self.read_at = now
        self._failures = 0
        self._due = now + DAY_SECONDS

    def _failed(self, outcome: str, status: int | None, now: float) -> None:
        """A request without a usable answer: once more an hour later, after
        ``MAX_FAILURES`` in a row the next day; a run keeps what it read."""
        self.outcome, self.status = outcome, status
        self._failures += 1
        if self._failures >= MAX_FAILURES:
            self._failures = 0
            self._run = None
            self._due = now + DAY_SECONDS
        else:
            self._due = now + RETRY_SECONDS

    def _plan_probe(
        self, probe_circuits: Callable[[], Iterable[int]] | None, now: float
    ) -> None:
        """After a refused list: the probe in the next cycle, if there are
        circuits to probe."""
        names = probe_names(probe_circuits()) if probe_circuits is not None else ()
        if not names:
            return
        self._probe_names = names
        self._probe_failures = 0
        self._probe_due = now  # the next cycle, one request per cycle

    async def _async_probe(
        self,
        client: PointTClient,
        gateway_id: str,
        now: float,
        on_rate_limit: Callable[[RateLimited], None],
    ) -> None:
        """The one request of a probe; a rate limit asks again after the
        pause, a refused signal only with the next list."""
        paths = tuple(SIGNALS_PATH + "/" + name for name in self._probe_names)
        self.probe_attempts += 1
        try:
            results = await client.get_resources_bulk(
                gateway_id, paths, request_type=REQUEST_TYPE
            )
        except SourceStopped:
            return
        except Exception as error:  # one failed request never breaks the cycle
            if isinstance(error, RateLimited):
                on_rate_limit(error)
                return
            self._probe_failed(
                classify(error).value, getattr(error, "status", None), now
            )
            return
        if any(item.status == 429 for item in results):
            # X122: a rate limit of a single item pauses like a whole request;
            # the probe follows once more after the pause.
            on_rate_limit(RateLimited(retry_after=None))
            return
        by_path = {item.path: item for item in results}
        items = [by_path.get(path) for path in paths]
        answered = sum(
            1 for item in items if item is not None and item.resource is not None
        )
        if not answered:
            failed = [
                item.status if item is not None else None
                for item in items
                if item is None or item.status not in _REFUSED
            ]
            if failed:
                # No resource and not only refusals: like a failed request.
                self._probe_failed(_failure(failed[0]), failed[0], now)
                return
        self.probe_outcome = Outcome.OK.value if answered else Outcome.REFUSED.value
        self.probe_status = None
        self.probe_signals = tuple(
            probe_entry(path, item) for path, item in zip(paths, items, strict=True)
        )
        self.probe_read_at = now
        self._probe_failures = 0
        self._probe_due = None
        _LOGGER.debug(
            "Direct reads of %d controller signals: %d answered", len(paths), answered
        )

    def _probe_failed(self, outcome: str, status: int | None, now: float) -> None:
        """A probe without a usable answer: once more an hour later, after
        ``MAX_FAILURES`` in a row with the next list; the last probe stays."""
        self.probe_outcome, self.probe_status = outcome, status
        self._probe_failures += 1
        if self._probe_failures >= MAX_FAILURES:
            self._probe_failures = 0
            self._probe_due = None
        else:
            self._probe_due = now + RETRY_SECONDS

    def probe_diagnostics(self, now: float) -> dict[str, object]:
        """The last probe: paths, answers, types and units, values only of
        ``VALUE_SIGNALS``."""
        return {
            "outcome": self.probe_outcome,
            "status": self.probe_status,
            "attempts": self.probe_attempts,
            "read_age_seconds": int(now - self.probe_read_at)
            if self.probe_read_at is not None
            else None,
            "pending": self._probe_due is not None,
            "signals": list(self.probe_signals),
        }

    def diagnostics(self, now: float) -> dict[str, object]:
        """The result of the last read; names, types and units, values only of
        ``VALUE_SIGNALS``."""
        return {
            "outcome": self.outcome,
            "status": self.status,
            "attempts": self.attempts,
            "listed": self.listed,
            "names_left_out": self.skipped,
            "read_age_seconds": int(now - self.read_at)
            if self.read_at is not None
            else None,
            "running": self._run is not None,
            "signals": list(self.signals),
            "direct_probe": self.probe_diagnostics(now),
        }
