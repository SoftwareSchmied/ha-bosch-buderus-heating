"""TP-19: changing the hot water week program of an RRC 2.0 room controller.

``/dhwCircuits/dhwN/programs/pg1/week`` holds ``{d, t, dhw}`` points. The
whole week is written at once as
``{"value": [{d, t, dhw}, ...]}``, sorted by day and time, always program 1.
The levels are program levels, not temperatures: ``high`` and ``off`` are
offered for new points; ``low`` and ``eco`` are kept where the program
already uses them (their meaning depends on the heat source). With a heat
pump alone as the heat source (not a hybrid system, P07.1) all four levels
are offered, as Eco (``low``) and Eco+ (``eco``), like the app. A level as
read is never re-coded.

Limits: six points per day (a fixed limit, not reported by the
controller), times on the five-minute grid, one point per time and day. A
week read out of order is sorted first, like the app (S-14); a week with two
points of a day at the same time stays read-only. A
day may be left without points (P07.2, like the heating schedules); the week
view shows such a day with the level of the day before, like the app. What
the controller does on such a day is not confirmed. The week is read fresh
and compared with the one shown; one PUT, read-back of the week with the RRC
schedule, no retry; a refusal (HTTP 4xx) changes nothing. P07.4: the week
can be reset to the controller's default program (one DELETE, read back).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from contextlib import suppress
from typing import Final

from .pointt import (
    PointTClient,
    PointTError,
    ProtocolError,
    Resource,
    WriteValidationError,
    refusal_from,
)
from .pointt.models import JsonValue
from .rrc_dhw import PROGRAM_WEEK, DhwSwitchPoint, parse_program
from .rrc_programs import APP_MAX_POINTS_PER_DAY
from .rrc_write import RrcStructWrite
from .switch_program_edit import EditableProgram, week_issue
from .switch_programs import DAYS, SwitchPoint
from .write_policies import (
    RRC_READ_BACK_DELAYS,
    ContractRejected,
    RrcWriteNotConfirmed,
)

# The levels a new point may have, and those kept only where used.
NEW_LEVELS: Final = ("high", "off")
KEPT_LEVELS: Final = ("low", "eco")
# P07.1: a heat pump alone offers every level for new points, in the order
# Off, Eco, Eco+, Comfort.
HEAT_PUMP_LEVELS: Final = ("off", "low", "eco", "high")
# Levels as read, by the key the dialog uses ("Off" is read as "off").
_READS: Final = {"off": "off", "Off": "off", "low": "low", "high": "high", "eco": "eco"}
RASTER: Final = 5
# Seven days of at most six points.
MAX_IN_ALL: Final = APP_MAX_POINTS_PER_DAY * len(DAYS)


def edit_issue(resource: Resource | None) -> str | None:
    """Why a hot water week program cannot be changed, as a token, or ``None``."""
    if resource is None:
        return "not_a_program"
    match = PROGRAM_WEEK.fullmatch(resource.path)
    if match is None:
        return "not_a_program"
    if match[2] != "1":
        # Only program 1 is written; another ID is never guessed.
        return "program_id_unexpected"
    program = parse_program(resource)
    if program is None:
        return "program_unreadable"
    if not resource.metadata.writable:
        return "not_writable"
    if program.unknown_fields:
        return "unknown_fields"
    if program.duplicates:
        # S-14: a week read out of order is sorted and stays editable; two
        # points of a day at the same time keep it read-only.
        return "duplicate_time"
    if any(point.level not in _READS for point in program.points):
        return "unknown_levels"
    if any(point.minute % RASTER for point in program.points):
        return "off_grid_minute"
    counts = [0] * len(DAYS)
    for point in program.points:
        counts[DAYS.index(point.day)] += 1
    if any(count > APP_MAX_POINTS_PER_DAY for count in counts):
        return "too_many_per_day"
    return None


def points_of(resource: Resource) -> tuple[SwitchPoint, ...]:
    """The program as dialog points; the level key as the dialog names it."""
    program = parse_program(resource)
    if program is None:
        return ()
    return tuple(
        SwitchPoint(
            DAYS.index(point.day), point.minute, _READS.get(point.level, point.level)
        )
        for point in program.points
    )


def editable(resource: Resource, *, heat_pump: bool = False) -> EditableProgram | None:
    """The program for the dialog, or ``None`` where it cannot be changed.

    ``heat_pump``: the heat source is a heat pump alone (P07.1); then Eco and
    Eco+ are offered for new points as well.
    """
    if edit_issue(resource) is not None:
        return None
    points = points_of(resource)
    used = {point.level for point in points}
    levels = (
        HEAT_PUMP_LEVELS
        if heat_pump
        else (*NEW_LEVELS, *(level for level in KEPT_LEVELS if level in used))
    )
    return EditableProgram(
        resource.path,
        tuple(sorted(points, key=lambda point: (point.day, point.minute))),
        MAX_IN_ALL,
        APP_MAX_POINTS_PER_DAY,
        RASTER,
        levels,
        kind="rrc_dhw",
        value_type="level",
        body="value",
    )


def encode_week(resource: Resource, points: Sequence[SwitchPoint]) -> list[JsonValue]:
    """The whole week as ``{d, t, dhw}``, sorted; a point as read keeps its
    level text as read (``Off`` stays ``Off``)."""
    program = parse_program(resource)
    raw: dict[tuple[int, int, str], str] = {}
    if program is not None:
        for point in program.points:
            raw[
                (
                    DAYS.index(point.day),
                    point.minute,
                    _READS.get(point.level, point.level),
                )
            ] = point.level
    return [
        {
            "d": DAYS[point.day],
            "t": point.minute,
            "dhw": raw.get((point.day, point.minute, point.level), point.level),
        }
        for point in sorted(points, key=lambda item: (item.day, item.minute))
    ]


def _normalized(resource: Resource) -> frozenset[tuple[int, int, str]] | None:
    program = parse_program(resource)
    if program is None:
        return None
    return frozenset(
        (DAYS.index(point.day), point.minute, _READS.get(point.level, point.level))
        for point in program.points
    )


def week_shows(path: str, points: Sequence[SwitchPoint]) -> Callable[[Resource], bool]:
    """Whether a reading shows exactly these points (levels as the dialog
    names them; any order)."""
    desired = frozenset((point.day, point.minute, point.level) for point in points)

    def shows(resource: Resource) -> bool:
        return resource.path == path and _normalized(resource) == desired

    return shows


def reset_shows(expected: Resource) -> Callable[[Resource], bool]:
    """P07.4: whether a later reading shows a reset: a valid week that
    differs from the one shown before."""
    before = _normalized(expected)

    def shows(resource: Resource) -> bool:
        return (
            resource.path == expected.path
            and (current := _normalized(resource)) is not None
            and current != before
        )

    return shows


class RrcDhwProgramService:
    """Fresh preflight, one PUT of the week, read-back; never a second PUT."""

    def __init__(
        self,
        client: PointTClient,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        delays: tuple[float, ...] = RRC_READ_BACK_DELAYS,
    ) -> None:
        self.client = client
        self.sleep = sleep
        self.delays = delays

    async def write(
        self,
        gateway_id: str,
        expected: Resource,
        points: Sequence[SwitchPoint],
        *,
        heat_pump: bool = False,
        on_sent: Callable[[], None] | None = None,
    ) -> tuple[Resource, ...]:
        shown = editable(expected, heat_pump=heat_pump)
        if shown is None:
            raise WriteValidationError("The hot water program cannot be changed")
        if (issue := week_issue(points, shown)) is not None:
            raise ContractRejected(f"program_{issue}")
        path = expected.path
        current = await self.client.get_resource(gateway_id, path)
        live = editable(current, heat_pump=heat_pump)
        if (
            current.path != path
            or live is None
            or _normalized(current) != _normalized(expected)
            or current.metadata.used is False
            or current.metadata.available is False
        ):
            raise ContractRejected("program_changed")
        shows = week_shows(path, points)
        if shows(current):
            return (current,)
        body = encode_week(current, points)

        async def preflight() -> None:
            return None

        async def send(_state: None) -> None:
            try:
                await self.client.put_resource_value(gateway_id, path, body)
            except ProtocolError:
                # Accepted (2xx) with an answer that cannot be read: only the
                # read-back tells whether the week was stored.
                return

        async def confirm(_state: None) -> tuple[Resource, ...] | None:
            reading = await self.client.get_resource(gateway_id, path)
            return (reading,) if shows(reading) else None

        writer = RrcStructWrite(sleep=self.sleep, delays=self.delays)
        try:
            return await writer.async_write(
                preflight=preflight, send=send, confirm=confirm, on_sent=on_sent
            )
        except PointTError as err:
            if (refused := refusal_from(err)) is not None:
                # P03.3: refused, nothing changed and nothing is read back.
                raise refused from err
            raise

    async def reset(
        self,
        gateway_id: str,
        expected: Resource,
        *,
        on_sent: Callable[[], None] | None = None,
    ) -> tuple[tuple[Resource, ...], bool]:
        """P07.4: reset the week to the controller's default program, like
        the app (``DELETE`` of the week); the controller decides its content.

        The week is read fresh and must still show what was shown. One
        DELETE, never repeated; then the week is read with the RRC schedule.
        Confirmed (U-17) is a valid week after the request was answered: a
        changed week (``True``), or an unchanged one once the read-back is
        over (``False``, probably already the default program). A week that
        cannot be read validly leaves it unconfirmed.
        """
        if editable(expected) is None:
            raise WriteValidationError("The hot water program cannot be reset")
        path = expected.path
        current = await self.client.get_resource(gateway_id, path)
        if (
            current.path != path
            or editable(current) is None
            or _normalized(current) != _normalized(expected)
            or current.metadata.used is False
            or current.metadata.available is False
        ):
            raise ContractRejected("program_changed")
        shows = reset_shows(current)
        answered: list[bool] = []
        valid: list[Resource] = []

        async def preflight() -> None:
            return None

        async def send(_state: None) -> None:
            # Accepted (2xx) with an answer that cannot be read still counts.
            with suppress(ProtocolError):
                await self.client.delete_resource(gateway_id, path)
            answered.append(True)

        async def confirm(_state: None) -> tuple[Resource, ...] | None:
            reading = await self.client.get_resource(gateway_id, path)
            if reading.path != path or _normalized(reading) is None:
                return None
            valid[:] = [reading]
            return (reading,) if shows(reading) else None

        writer = RrcStructWrite(sleep=self.sleep, delays=self.delays)
        try:
            confirmed = await writer.async_write(
                preflight=preflight, send=send, confirm=confirm, on_sent=on_sent
            )
        except RrcWriteNotConfirmed:
            if answered and valid:
                # Answered and read back validly, but unchanged.
                return (valid[-1],), False
            raise
        except PointTError as err:
            if (refused := refusal_from(err)) is not None:
                raise refused from err
            raise
        return confirmed, True


__all__ = ["DhwSwitchPoint", "RrcDhwProgramService", "edit_issue", "editable"]
