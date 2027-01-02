"""The read cycle of a binding beside its due groups (plan 3.9, 3.12;
package OA-5a).

What a coordinator does between its wake-ups apart from reading the due
groups of its read plan, kept out of the coordinator (plan 7.2, criterion 8).
Every value comes from the read plan; nothing here asks the kind of access:

- each request of a cycle carries its purpose and the mark of its cycle
  (``ReadingMark``). The request gate counts the bulk queries of one cycle as
  one reading; a probe is a reading of its own (decision of 26.12.2026: the
  producer marks its readings, probes have the window 0). Purpose and mark
  travel as context variables to the provider of the access;
- the probes after a failed main cycle (``RecoveryPolicy.probe_delays``): one
  request with exactly the failed paths after each delay, then the normal
  cadence again; a failed cycle advances its groups, so an outage costs no
  request per wake-up;
- an explicit refresh that takes the place of the next cycle
  (``ExplicitMode.REPLACE_NEXT_CYCLE``) asks with the purpose ``explicit``;
- a reading the gate deferred (nothing sent) stays valid one interval of its
  group longer, until it is read again; a request the gate holds back for its
  purpose alone (its spacing or level) does not end the cycle, the requests of
  the other purposes still go to the gate (OA-P-19: the fault list, read first
  and spaced by an hour in critical, never holds back the main readings);
- past the hold limit after a failed main cycle (state unavailable) one
  read of ``RecoveryPolicy.unavailable_probe`` replaces each main cycle
  until it answers; the due groups keep their pace (RV-OA-5a W1);
- a stand-in read of a paired reading whose local value ended, at most once
  per main interval and path, for a plan that skips paired reads;
- the settings after a change of the active fault codes, at most once per
  ``ReadPlan.event_spacing`` (bundled per wake-up).

The app cloud's plans have no probes, no events and the explicit refresh as
before; marks and purposes are set there as well, but no gate reads them.
Imports no Home Assistant.
"""

from __future__ import annotations

import itertools
from collections.abc import (
    Awaitable,
    Callable,
    Hashable,
    Iterable,
    Iterator,
    MutableMapping,
    Sequence,
)
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Final, cast

from .pointt.exceptions import RequestDeferred
from .pointt.models import BatchItemResult
from .poll_group import PollGroup
from .read_plan import ExplicitMode, PairedReads, ReadPlan
from .request_gate import HELD_BY_LEVEL, Purpose, Subset, reading, request_purpose
from .resource_client import ResourceClient, SubsetResourceClient

# The groups whose requests are main readings (``poll_core``); the others
# (settings, the fault list, slow readings) are ``poll_settings``.
CORE_GROUPS: Final = frozenset({PollGroup.FAST})
# OA-P-19: the reasons of the gate that hold back only the requests of one
# purpose (its minimum spacing, its cell of the level); any other reason (a
# pause, a cap of the book, a deferral without a reason) holds back the rest
# of the cycle as well.
PURPOSE_REASONS: Final = frozenset({"spacing", HELD_BY_LEVEL})
# K-2: the item answers of a bulk query the plant gives for good (not found,
# not allowed); a path with one of them counts as read.
SETTLED_STATUSES: Final = frozenset({403, 404})

_OWNERS = itertools.count(1)


@dataclass(frozen=True, slots=True)
class ReadingMark:
    """The mark of one read cycle of one coordinator."""

    owner: int
    number: int


def cycle_purpose(groups: Iterable[PollGroup | None]) -> Purpose:
    """The purpose of a request with readings of these groups."""
    return (
        Purpose.POLL_CORE
        if any(group in CORE_GROUPS for group in groups)
        else Purpose.POLL_SETTINGS
    )


class ReadCycle:
    """The state of the read cycle of one coordinator (module docstring)."""

    def __init__(self, plan: ReadPlan) -> None:
        self.plan = plan
        self._owner = next(_OWNERS)
        self._number = 0
        self.mark: ReadingMark | None = None
        # An explicit refresh asked for (``explicit_pending``) becomes the
        # next cycle when it begins under the lock of the coordinator
        # (``explicit`` True until it ends); the deadlines it moved forward.
        self.explicit_pending = False
        self.explicit = False
        self._explicit_moved: tuple[float, dict[PollGroup, float | None]] | None = None
        # W-2 (RV-OA-5a-N4): when a bulk query of each group last gave a
        # reading, and the time of the running cycle.
        self._read_at: dict[PollGroup, float] = {}
        self._now = 0.0
        # K-2: the groups of the running cycle with a path without an answer;
        # W-3: the paths whose run of errors already took back their group.
        self._unread: set[PollGroup] = set()
        self._failing: set[str] = set()
        # Due times of the probes left after a failed main cycle, the paths
        # they read, and the paths the probe of the running cycle reads.
        self._probes: list[float] = []
        self._probe_paths: tuple[str, ...] = ()
        self._probing: frozenset[str] = frozenset()
        # Since when the main cycles fail, for a plan with an unavailable probe.
        self._down_since: float | None = None
        # Readings the gate deferred: since when (until read again).
        self._deferred: dict[str, datetime] = {}
        # OA-P-19: the purposes of the running cycle the gate held back for
        # themselves (PURPOSE_REASONS); None once it held back the cycle.
        self._held: set[Purpose] | None = set()
        # Stand-in reads of paired readings: when last.
        self._stand_in: dict[str, float] = {}
        # The active fault codes last seen and the last event read.
        self._codes: frozenset[str] | None = None
        self._event_at: float | None = None
        self.probes_sent = 0
        self.events = 0

    @property
    def replaces_next_cycle(self) -> bool:
        """An explicit refresh takes the place of the next cycle."""
        return self.plan.explicit_mode is ExplicitMode.REPLACE_NEXT_CYCLE

    @property
    def probes(self) -> bool:
        """The plan probes after a failed main cycle."""
        return bool(self.plan.recovery.probe_delays)

    # ------------------------------------------------------------ requests
    def begin(
        self,
        deadlines: MutableMapping[PollGroup, float] | None = None,
        groups: Iterable[PollGroup] = (),
        now: float = 0.0,
    ) -> ReadingMark:
        """A new cycle: a new mark; no probe is running yet. An explicit
        refresh asked for becomes this cycle: every group in ``groups`` is
        due ``now`` in ``deadlines`` (RV-OA-5a K3: only here, under the lock
        of the coordinator), except a group a cycle read with success less
        than the spacing of the gate ago (``read_lately``, OA-5a-N4 OA-P-13):
        the explicit refresh takes the place of a cycle and never reads a
        group a cycle just read again."""
        self._now = now
        self._held = set()
        self._unread = set()
        self._number += 1
        self.mark = ReadingMark(self._owner, self._number)
        self._probing = frozenset()
        if self.explicit_pending and deadlines is not None:
            self.explicit_pending = False
            self.explicit = True
            groups = tuple(
                group for group in groups if not self.read_lately(group, now)
            )
            self._explicit_moved = (
                now,
                {group: deadlines.get(group) for group in groups},
            )
            for group in groups:
                deadlines[group] = now
        return self.mark

    def read_lately(self, group: PollGroup, now: float) -> bool:
        """OA-5a-N4 (OA-P-13, AK-22): whether a cycle read this group with
        success less than the spacing of the gate ago (its main interval
        less half a wake-up, as ``RequestGate`` spaces the readings of one
        purpose). An explicit refresh every minute then reads a group at most
        once per main interval together with the cycles of the plan, instead
        of a full reading of its own beside them. Only a bulk query that
        answered counts (``read``, RV-OA-5a-N4 W-2): after a failed cycle,
        whose deadlines moved on without a reading, the refresh reads them."""
        last = self._read_at.get(group)
        if last is None:
            return False
        spacing = self._main_seconds() - self.plan.wake_interval.total_seconds() / 2
        return now - last < spacing

    def _answered(
        self,
        chunk: Sequence[str],
        groups: tuple[PollGroup | None, ...],
        results: tuple[BatchItemResult, ...],
    ) -> tuple[BatchItemResult, ...]:
        """W-2: the groups of a bulk query that gave at least one reading
        were read now (the time of the running cycle). K-2 (RV-OA-5a-N4):
        in a partial answer a group counts only when each of its paths came
        with a value or with an answer the plant gives for good (not found,
        not allowed: ``SETTLED_STATUSES``). A path without an answer (an
        item error of the cloud or the gateway, no item) leaves its group
        unread for the whole cycle, so an explicit refresh reads it again
        and the missing value does not wait for the next deadline; a path
        the plant does not have does not make every refresh read its group.
        W-3 (round 3): only the first error of a run of errors of a path does
        so (one read again at once per fault); while the path keeps failing
        it counts as done, until it answers again (``_failing``)."""
        if not any(item.resource is not None for item in results):
            return results
        settled = {
            item.path
            for item in results
            if item.resource is not None or item.status in SETTLED_STATUSES
        }
        for path, group in zip(chunk, groups, strict=False):
            if path in settled:
                self._failing.discard(path)
            elif path in self._failing:
                continue
            else:
                self._failing.add(path)
                if group is not None:
                    self._unread.add(group)
                    self._read_at.pop(group, None)
        for group in groups:
            if group is not None and group not in self._unread:
                self._read_at[group] = self._now
        return results

    def end(self, deadlines: MutableMapping[PollGroup, float]) -> None:
        """The cycle ended. Groups an explicit refresh did not read (the gate
        let nothing through) get their deadlines back, so no extra cycle
        follows."""
        if self._explicit_moved is not None:
            moved_to, before = self._explicit_moved
            for group, due in before.items():
                if due is not None and deadlines.get(group) == moved_to:
                    deadlines[group] = due
            self._explicit_moved = None
        self.explicit = False

    async def explicit_cycle(self, refresh: Callable[[], Awaitable[None]]) -> None:
        """Plan 3.9: the explicit refresh takes the place of the next cycle and
        asks with the purpose ``explicit``; groups it did not read (the gate
        let nothing through) keep their deadlines, so no extra cycle follows."""
        self.explicit_pending = True
        try:
            await refresh()
        finally:
            # Not taken up (a pause, a discovery cycle): it lapses.
            self.explicit_pending = False

    @contextmanager
    def request(
        self, groups: Iterable[PollGroup | None], paths: Iterable[str]
    ) -> Iterator[None]:
        """Purpose and mark of one request of the running cycle: a probe
        (only probe paths), an explicit refresh or a reading of its groups."""
        purpose, mark = self._purpose(groups, paths)
        with request_purpose(purpose), reading(mark):
            yield

    def _purpose(
        self, groups: Iterable[PollGroup | None], paths: Iterable[str]
    ) -> tuple[Purpose, Hashable | None]:
        chunk = frozenset(paths)
        mark: Hashable | None = self.mark
        if self._probing and chunk <= self._probing:
            purpose, mark = Purpose.PROBE_RECOVERY, None
        elif self.explicit:
            purpose = Purpose.EXPLICIT
        else:
            purpose = cycle_purpose(groups)
        return purpose, mark

    def goes_on(self) -> bool:
        """After a request the gate held back (nothing sent; its readings
        are ``deferred``): whether the cycle goes on with its next requests
        (OA-P-19). It does unless the gate held back the cycle as a whole;
        an explicit refresh always tries its other requests (RV-OA-5a W5:
        ``_hold`` leaves it out).
        A request of a purpose held back in this cycle is not asked again
        (``read``): the gate would hold it back for the same reason, so
        the cycle sends nothing more than before and the gate counts one
        deferral per purpose and cycle."""
        return self._held is not None

    def _hold(self, purpose: Purpose, error: RequestDeferred) -> None:
        if self.explicit or self._held is None:
            return
        if getattr(error, "reason", None) in PURPOSE_REASONS:
            self._held.add(purpose)
        else:
            self._held = None

    def settings_subset(
        self, groups: Iterable[PollGroup | None], error: BaseException
    ) -> Subset | None:
        """The subset an explicit refresh asks again with when the level of the
        gate does not admit its request as a whole (RV-OA-5a W5: in level low
        only settings): ``Subset.SETTINGS`` for a request of settings alone,
        else None. In level normal nothing is asked again, so the spacing of
        the full readings stays as the admission table has it."""
        groups = tuple(groups)
        if (
            self.explicit
            and getattr(error, "reason", None) == HELD_BY_LEVEL
            and groups
            and all(group is PollGroup.CONTROL for group in groups)
        ):
            return Subset.SETTINGS
        return None

    async def read(
        self,
        client: ResourceClient,
        gateway_id: str,
        chunk: Sequence[str],
        groups: tuple[PollGroup | None, ...],
    ) -> tuple[BatchItemResult, ...]:
        """One bulk query of the cycle with its purpose and mark; an explicit
        refresh of settings alone that the level of the gate does not admit
        as a whole asks again for the settings (RV-OA-5a W5)."""
        purpose, _mark = self._purpose(groups, chunk)
        if self._held is not None and purpose in self._held:
            raise RequestDeferred(f"{purpose} was held back in this cycle")
        with self.request(groups, chunk):
            try:
                results = await client.get_resources_bulk(gateway_id, chunk)
            except RequestDeferred as err:
                self._hold(purpose, err)
                subset = self.settings_subset(groups, err)
                if subset is None:
                    raise
                subset_client = cast(SubsetResourceClient, client)
                results = await subset_client.get_resources_bulk(
                    gateway_id, chunk, subset=subset
                )
            return self._answered(chunk, groups, tuple(results))

    # ------------------------------------------------------------ probes
    def failed(self, paths: Iterable[str], now: float) -> bool:
        """A cycle read nothing. With probes in the plan they are planned
        after a failed main cycle (a failed probe keeps the ones left) and
        True is returned: the caller advances the due groups."""
        if self.plan.recovery.unavailable_probe and self._down_since is None:
            self._down_since = now
        delays = self.plan.recovery.probe_delays
        if not delays:
            return False
        if self._probing:
            return True
        failed = tuple(dict.fromkeys(paths))[: self.plan.max_batch]
        if failed:
            self._probe_paths = failed
            self._probes = [now + delay.total_seconds() for delay in delays]
        return True

    def take_probe(self, now: float, tolerance: float = 0.0) -> tuple[str, ...]:
        """The paths of a probe due now (one request; overdue ones are not
        caught up), or nothing."""
        if not self._probes or now + tolerance < self._probes[0]:
            return ()
        while self._probes and now + tolerance >= self._probes[0]:
            self._probes.pop(0)
        self._probing = frozenset(self._probe_paths)
        self.probes_sent += 1
        return self._probe_paths

    def recovered(self) -> None:
        """A cycle answered: no probe is left."""
        self._probes.clear()
        self._probe_paths = ()
        self._down_since = None

    def unavailable(self, now: float) -> bool:
        """Past the hold limit since the first failed main cycle (state
        unavailable); only for a plan with an unavailable probe."""
        return (
            self._down_since is not None
            and now - self._down_since >= self.plan.hold_max.total_seconds()
        )

    def take_unavailable_probe(self) -> str | None:
        """The path of the probe that replaces a main cycle while unavailable;
        its request is a probe (no mark)."""
        path = self.plan.recovery.unavailable_probe
        if path is not None:
            self._probing = frozenset({path})
            self.probes_sent += 1
        return path

    # ------------------------------------------------------------ validity
    def deferred(self, paths: Iterable[str], at: datetime) -> None:
        """The gate deferred these readings (nothing was sent)."""
        for path in paths:
            self._deferred.setdefault(path, at)

    def extension(
        self, path: str, last_success: datetime, interval: timedelta
    ) -> timedelta:
        """How much longer a reading stays valid: one interval of its group
        when the gate deferred it since its last answer."""
        since = self._deferred.get(path)
        if since is None:
            return timedelta(0)
        if since < last_success:
            del self._deferred[path]
            return timedelta(0)
        return interval

    # ------------------------------------------------------------ OL
    def stand_in(self, path: str, now: float) -> bool:
        """Whether a paired reading whose local value ended is read from the
        cloud now: for a plan that skips paired reads at most once per main
        interval and path (OA-P-17), else always."""
        if self.plan.paired_reads is not PairedReads.SKIP_WHILE_LOCAL:
            return True
        last = self._stand_in.get(path)
        if last is not None and now - last < self._main_seconds():
            return False
        self._stand_in[path] = now
        return True

    def codes_changed(self, codes: Iterable[str], now: float) -> bool:
        """Whether the settings are read now after a change of the active
        fault codes (at most once per ``event_spacing``; a change within it
        waits for its end)."""
        spacing = self.plan.event_spacing
        if spacing is None:
            return False
        current = frozenset(codes)
        before = self._codes
        if before is None or before == current:
            self._codes = current
            return False
        if (
            self._event_at is not None
            and now - self._event_at < spacing.total_seconds()
        ):
            return False
        self._codes, self._event_at = current, now
        self.events += 1
        return True

    def _main_seconds(self) -> float:
        return self.plan.intervals[PollGroup.FAST].total_seconds()

    def diagnostics(self) -> dict[str, object]:
        """Counts only: probes sent and planned, event reads, deferred readings."""
        return {
            "probes_sent": self.probes_sent,
            "probes_planned": len(self._probes),
            "outage": self._down_since is not None,
            "event_reads": self.events,
            "deferred_readings": len(self._deferred),
        }
