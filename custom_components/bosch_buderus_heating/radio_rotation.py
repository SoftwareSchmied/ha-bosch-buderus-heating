"""#131: the readings of single radio devices, read in turn.

Radio room thermostats and valves of a K30/K40 gateway (for example 13
RT10RF on an MX400/K40RF) each report their own readings below
``/devices/<id>/`` (temperature, humidity and, locally, the valve and its
radio state). They are no longer all read every minute:

- At most five devices are read per minute, in turn, so each device is read
  every ⌈N/5⌉ minutes (13 devices: every 3 minutes, 16: every 4).
- No device waits longer than five minutes: with more than 25 devices more
  are read per minute (⌈N/5⌉).
- All the readings of a device that are read in turn are read together.
- The order is stable (sorted by device ID). A device added goes to the
  turn with the fewest devices, a device removed leaves the others where
  they are; only a changed round length plans all devices again, evenly.

The zone readings (room temperature, setpoints and mode of a zone) keep their
own groups. Pure logic without Home Assistant: the cloud coordinator and the
local polling plan use it each in their own way.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Final

DEVICES_PER_MINUTE: Final = 5
LONGEST_ROUND_SECONDS: Final = 300.0
MINUTE: Final = 60.0
# A reading of one device below /devices/<id>/; the lists and lookups of the
# devices themselves are no device.
_DEVICE_PATH: Final = re.compile(
    r"^/devices/(?!(?:list|inclusionWhitelist|productLookup)(?:/|$))([^/]+)/[^/].*$"
)
_DIGITS: Final = re.compile(r"([0-9]+)")


def device_of(path: str) -> str | None:
    """The radio device a path belongs to, or None."""
    match = _DEVICE_PATH.fullmatch(path)
    return match.group(1) if match is not None else None


def device_order(device: str) -> tuple[tuple[int, int | str], ...]:
    """Natural order of device IDs: device2 before device10."""
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part)
        for part in _DIGITS.split(device)
        if part
    )


def round_turns(count: int, turn_seconds: float) -> int:
    """How many turns one round of ``count`` devices takes.

    One turn every ``turn_seconds`` reads at most five devices per minute;
    a round never takes longer than five minutes (at least one turn).
    """
    if count <= 0 or turn_seconds <= 0:
        return 1
    longest = max(1, math.floor(LONGEST_ROUND_SECONDS / turn_seconds + 1e-9))
    per_turn = max(1, math.floor(DEVICES_PER_MINUTE * turn_seconds / MINUTE + 1e-9))
    return max(1, min(longest, math.ceil(count / per_turn)))


@dataclass(frozen=True, slots=True)
class RoundPlan:
    """The turn (slot) of each device within a round of ``turns`` turns."""

    turns: int
    per_turn: int
    slots: Mapping[str, int] = field(default_factory=lambda: MappingProxyType({}))

    def devices(self, slot: int) -> tuple[str, ...]:
        """The devices of one turn, in their stable order."""
        return tuple(
            sorted(
                (device for device, own in self.slots.items() if own == slot),
                key=device_order,
            )
        )


EMPTY_PLAN: Final = RoundPlan(1, 0)


def plan_round(
    devices: Iterable[str], turns: int, previous: RoundPlan | None = None
) -> RoundPlan:
    """Plan the turn of each device; keep the turns of ``previous`` where
    the round length stays and no turn gets too full.

    A new device joins the turn with the fewest devices (the earliest of
    them); a removed one simply leaves. A turn may hold at most
    max(⌈N/turns⌉, five) devices, so a removal does not plan everything
    again; with a changed round length, or a turn above that, all devices
    are planned again in their stable order.
    """
    ordered = sorted(set(devices), key=device_order)
    turns = max(1, turns)
    if not ordered:
        return RoundPlan(turns, 0)
    per_turn = math.ceil(len(ordered) / turns)
    limit = max(per_turn, DEVICES_PER_MINUTE)
    if previous is not None and previous.turns == turns:
        slots = {
            device: previous.slots[device]
            for device in ordered
            if device in previous.slots and 0 <= previous.slots[device] < turns
        }
        load = [0] * turns
        for slot in slots.values():
            load[slot] += 1
        for device in ordered:
            if device in slots:
                continue
            slot = min(range(turns), key=lambda index: (load[index], index))
            slots[device] = slot
            load[slot] += 1
        if max(load) <= limit:
            return RoundPlan(turns, max(load), MappingProxyType(slots))
    slots = {device: index // per_turn for index, device in enumerate(ordered)}
    return RoundPlan(turns, per_turn, MappingProxyType(slots))


def next_turn(epoch: float, slot: int, turns: int, after: float) -> float:
    """The first start of this slot's minute at or after ``after``.

    The minutes count from ``epoch``; slot ``slot`` of a round of
    ``turns`` minutes starts at epoch + (slot + k * turns) minutes.
    """
    period = turns * MINUTE
    first = epoch + slot * MINUTE
    count = math.ceil((after - first) / period - 1e-9)
    return first + max(0, count) * period


class CloudRotation:
    """The turns of the radio devices of one cloud gateway.

    One turn per wake-up of the live group; ``position`` counts the turns.
    """

    def __init__(self) -> None:
        self.plan = EMPTY_PLAN
        self.turn_seconds = MINUTE
        self.position = 0
        self._paths: dict[str, tuple[str, ...]] = {}
        self._device: dict[str, str] = {}
        self._source: tuple[str, ...] | None = None
        # Diagnostics: turns taken, devices read out of turn (catch-up after
        # a missing or expired reading) and reads of every device at once.
        self.turns_taken = 0
        self.catch_up_devices = 0
        self.full_reads = 0

    def update(self, paths: tuple[str, ...], turn_seconds: float) -> None:
        """Follow the live paths; plan again only when they change."""
        if paths is self._source and turn_seconds == self.turn_seconds:
            return
        grouped: dict[str, list[str]] = {}
        for path in paths:
            device = device_of(path)
            if device is not None:
                grouped.setdefault(device, []).append(path)
        self._paths = {device: tuple(items) for device, items in grouped.items()}
        self._device = {
            path: device for device, items in self._paths.items() for path in items
        }
        self._source, self.turn_seconds = paths, turn_seconds
        self.plan = plan_round(
            self._paths, round_turns(len(self._paths), turn_seconds), self.plan
        )

    def device(self, path: str) -> str | None:
        """The device of a path read in turn, None for any other path."""
        return self._device.get(path)

    def paths(self, device: str) -> tuple[str, ...]:
        return self._paths.get(device, ())

    @property
    def devices(self) -> tuple[str, ...]:
        return tuple(sorted(self._paths, key=device_order))

    @property
    def round_seconds(self) -> float:
        return self.plan.turns * self.turn_seconds

    def take_turn(self) -> tuple[str, ...]:
        """The devices of the next turn; moves on by one turn."""
        if not self._paths:
            return ()
        slot = self.position % self.plan.turns
        self.position += 1
        self.turns_taken += 1
        return self.plan.devices(slot)

    def diagnostics(self) -> dict[str, object]:
        """Counts and seconds only, never a device ID."""
        count = len(self._paths)
        return {
            "devices": count,
            "paths": len(self._device),
            "devices_per_turn": self.plan.per_turn if count else 0,
            "devices_per_minute": round(
                self.plan.per_turn * MINUTE / self.turn_seconds, 1
            )
            if count
            else 0,
            "turn_seconds": self.turn_seconds,
            "round_seconds": self.round_seconds if count else None,
            "next_turn": self.position % self.plan.turns if count else None,
            "turns_taken": self.turns_taken,
            "catch_up_devices": self.catch_up_devices,
            "full_reads": self.full_reads,
        }
