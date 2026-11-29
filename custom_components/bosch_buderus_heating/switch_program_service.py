"""Z2: one write transaction for a PointT weekly switch program.

Fresh read of the program and, on a heating circuit that reports it, of its
program type, comparison with the program shown, exactly one PUT of the whole
week (a raw JSON array; for the WDDW2 hot water program the object
``{"switchPoints": [...]}``), read-back of the whole week. The PUT is never
repeated: a lost answer or a server error after sending is resolved only by
reading (``rrc_write.RrcStructWrite``, the same rules as the structured room
controller writes). The coordinator runs it under its polling/write lock and
its overall deadline (D25).

Pure: no Home Assistant import.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Mapping, Sequence
from time import monotonic

from .pointt import (
    AuthenticationError,
    PointTClient,
    PointTError,
    ProtocolError,
    RateLimited,
    Resource,
)
from .pointt.exceptions import SourceStopped, refusal_from
from .rrc_write import RrcStructWrite
from .switch_program_edit import (
    EditableProgram,
    editable_program,
    encode_body,
    fingerprint,
    mode_change_targets,
    program_mode_issue,
    program_mode_path,
    same_points,
    week_issue,
    wire_week,
)
from .switch_programs import SwitchPoint, assess_switch_program
from .write_policies import ContractRejected
from .writes import ControlUnused

DEFAULT_DELAYS = (0.5, 1.0, 2.0)

# TP-06: builds the new week from a fresh reading (the program, the gateway's
# readings, the fresh program type); ``None`` sends nothing.
type SwitchProgramPlan = Callable[
    [Resource, Mapping[str, Resource], Resource | None],
    tuple[SwitchPoint, ...] | None,
]


class SwitchProgramChanged(ContractRejected):
    """The program on the gateway is no longer the one shown; nothing sent."""

    def __init__(self) -> None:
        super().__init__("program_changed")


def program_shows(
    path: str, points: Sequence[SwitchPoint]
) -> Callable[[Resource], bool]:
    """Whether a reading of ``path`` holds exactly these points (any order),
    both as written (``wire_week``)."""
    desired = wire_week(path, points)

    def shows(resource: Resource) -> bool:
        if resource.path != path:
            return False
        assessment = assess_switch_program(resource)
        return assessment.supported and same_points(
            wire_week(path, assessment.points), desired
        )

    return shows


def _mode_value(resource: Resource | None) -> object:
    return resource.value if resource is not None and resource.has_value else None


class SwitchProgramService:
    """Fresh preflight, one PUT, bounded read-back; no guessed limits."""

    def __init__(
        self,
        client: PointTClient,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        clock: Callable[[], float] = monotonic,
    ) -> None:
        self.client = client
        self.sleep = sleep
        self._clock = clock
        # Diagnostics: how long the last confirmed read-back took (seconds).
        self.last_read_back_seconds: float | None = None

    async def async_write(
        self,
        gateway_id: str,
        expected: Resource,
        points: Sequence[SwitchPoint],
        resources: Mapping[str, Resource],
        *,
        program_mode: Resource | None = None,
        delays: tuple[float, ...] = DEFAULT_DELAYS,
        on_sent: Callable[[], None] | None = None,
    ) -> Resource:
        """Write the week ``points`` over the program ``expected`` was read as.

        ``resources`` are the gateway's readings for the level rules;
        ``program_mode`` the current ``switchProgramMode`` of a heating
        circuit, if reported. Returns the confirmed reading; a refusal raises
        a ``WriteValidationError`` before anything is sent.
        """
        if expected.metadata.used is False:
            raise ControlUnused("The gateway does not use this program now")
        shown = editable_program(expected, resources, program_mode=program_mode)
        if shown is None:
            raise ContractRejected("program_not_editable")
        if (reason := week_issue(points, shown)) is not None:
            raise ContractRejected(f"program_{reason}")
        path = expected.path
        # As written: the points the week gains or loses count as well.
        desired = wire_week(path, points)
        if (reason := week_issue(desired, shown)) is not None:
            raise ContractRejected(f"program_{reason}")
        shows = program_shows(path, desired)
        mode_path = program_mode_path(path)
        reads_mode = mode_path is not None and (
            shown.value_type in ("absolute", "mixed")
            or program_mode is not None
            or mode_path in resources
        )

        async def preflight() -> Resource:
            current = await self.client.get_resource(gateway_id, path)
            if (
                current.path != path
                or fingerprint(current) is None
                or fingerprint(current) != fingerprint(expected)
            ):
                raise SwitchProgramChanged
            if current.metadata.used is False:
                raise ControlUnused("The gateway does not use this program now")
            mode = program_mode
            if reads_mode and mode_path is not None:
                # The program type is read again with the program; an
                # absolute program or one whose type cannot be read is never
                # written as a level program.
                mode = await self.read_mode(gateway_id, mode_path)
                issue = program_mode_issue(path, mode, shown.value_type)
                if (
                    issue is None
                    and shown.mixed
                    and (
                        program_mode is None
                        or _mode_value(mode) != _mode_value(program_mode)
                    )
                ):
                    # P06.5: a mixed program is written only while its type
                    # stays the one it was shown with.
                    raise ContractRejected("program_mode_changed")
                if issue is not None:
                    raise ContractRejected(
                        "program_mode_unknown"
                        if issue == "program_mode_unknown"
                        else "program_mode_not_absolute"
                        if shown.value_type == "absolute"
                        else "program_mode_not_level"
                    )
            live: EditableProgram | None = editable_program(
                current, resources, program_mode=mode
            )
            if (
                live is None
                or live.body != shown.body
                or live.value_type != shown.value_type
                or week_issue(desired, live) is not None
            ):
                raise SwitchProgramChanged
            return current

        current = await preflight()
        if shows(current):
            # Nothing to change: no request.
            return current
        started: list[float] = []

        async def checked() -> Resource:
            return current

        async def send(_current: Resource) -> None:
            started.append(self._clock())
            body = encode_body(desired, shown)
            try:
                if isinstance(body, dict):
                    # Only the WDDW2 program is written as an object.
                    await self.client.put_resource_object(gateway_id, path, body)
                else:
                    await self.client.put_resource_raw_json(gateway_id, path, body)
            except ProtocolError:
                # The gateway accepted the request (2xx) but its answer could
                # not be read (not JSON, too large, an unexpected envelope):
                # only reading tells whether the week was stored.
                return

        async def confirm(_current: Resource) -> Resource | None:
            reading = await self.client.get_resource(gateway_id, path)
            return reading if shows(reading) else None

        writer = RrcStructWrite(sleep=self.sleep, delays=delays, clock=self._clock)
        try:
            confirmed = await writer.async_write(
                preflight=checked, send=send, confirm=confirm, on_sent=on_sent
            )
        except PointTError as err:
            if (refused := refusal_from(err)) is not None:
                # P03.3: refused, nothing changed and nothing is read back;
                # like the program type, with the 412 hint where it applies.
                raise refused from err
            raise
        if started:
            self.last_read_back_seconds = round(self._clock() - started[0], 1)
        return confirmed

    async def async_write_mode(
        self,
        gateway_id: str,
        expected: Resource,
        target: str,
        *,
        delays: tuple[float, ...] = DEFAULT_DELAYS,
        on_sent: Callable[[], None] | None = None,
        on_list_error: Callable[[PointTError], None] | None = None,
    ) -> tuple[Resource, ...]:
        """P06.6: change the program type of a heating circuit once.

        Fresh reading of the type, compared with the one shown (value,
        listed values, permission); one PUT ``{"value": target}``, no
        automatic retry; read-back until the type shows ``target``. The
        switch points are not converted: afterwards the programs A and B are
        read once as the gateway reports them. Returns the confirmed type
        and the programs read. A rate limit or a refused sign-in while the
        programs are read leaves the confirmed type confirmed (X64): its
        error goes to ``on_list_error``, so it still takes effect, and the
        programs follow with the next regular reading.
        """
        path = expected.path
        if target not in mode_change_targets(expected):
            raise ContractRejected("program_mode_changed")
        current = await self.client.get_resource(gateway_id, path)
        if (
            current.path != path
            or current.value != expected.value
            or current.metadata.allowed_values != expected.metadata.allowed_values
            or target not in mode_change_targets(current)
        ):
            raise ContractRejected("program_mode_changed")

        async def preflight() -> Resource:
            return current

        async def send(_current: Resource) -> None:
            try:
                await self.client.put_resource_value(gateway_id, path, target)
            except ProtocolError:
                # Accepted, but the answer could not be read: reading decides.
                return

        async def confirm(_current: Resource) -> Resource | None:
            reading = await self.client.get_resource(gateway_id, path)
            return reading if reading.has_value and reading.value == target else None

        writer = RrcStructWrite(sleep=self.sleep, delays=delays, clock=self._clock)
        try:
            confirmed = await writer.async_write(
                preflight=preflight, send=send, confirm=confirm, on_sent=on_sent
            )
        except PointTError as err:
            if (refused := refusal_from(err)) is not None:
                # P03.3: refused, nothing changed and nothing is read back.
                raise refused from err
            raise
        circuit = path.rsplit("/", 1)[0]
        programs: list[Resource] = []
        for letter in ("A", "B"):
            try:
                programs.append(
                    await self.client.get_resource(
                        gateway_id, f"{circuit}/switchPrograms/{letter}"
                    )
                )
            except SourceStopped:
                raise
            except (AuthenticationError, RateLimited) as err:
                # The type is confirmed; nothing more is asked now.
                if on_list_error is not None:
                    on_list_error(err)
                break
            except PointTError:
                # Read again with the next regular cycle.
                continue
        return (confirmed, *programs)

    async def read_mode(self, gateway_id: str, mode_path: str) -> Resource | None:
        """The current program type; ``None`` if it cannot be read now."""
        try:
            return await self.client.get_resource(gateway_id, mode_path)
        except AuthenticationError, RateLimited, SourceStopped:
            raise
        except PointTError:
            return None
