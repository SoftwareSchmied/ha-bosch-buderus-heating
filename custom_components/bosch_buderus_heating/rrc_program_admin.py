"""P07.6: create, rename, copy and delete the heating schedules of an RRC
room controller, like the app.

- Create: ``POST /programs`` with the Base64 name as ``{"value": ...}``;
  confirmed when the program list shows a new ID with this name. An ID in
  the answer is taken only when it is that one; no ID is guessed.
- Rename: ``PUT /programs/pgN/name``; read back and compared decoded.
- Copy: the source week read fresh, a creation as above, then one
  ``PUT /programs/pgN/week`` of the new program with the source's points.
  If that fails, the new program stays (nothing is deleted or repeated).
- Delete: ``DELETE /programs/pgN``; confirmed when the list no longer
  shows the ID. The zones that use the program are not changed. S-17: the
  only program of the controller is deleted only with a confirmation of its
  own (``last_confirmed``), like the app; zones may then have no program.

The body forms are expected, untested on a real controller. Everything is
offered only while the program list reads validly and the controller
reports the name of every listed program as writable (U-14): POST and
DELETE have no flag of their own. S-17: an empty list that reads validly
allows a creation, like the app (at most 24 programs). Names are trimmed
and, like the app, cut to at most 32 bytes of UTF-8 at a boundary between two characters
(``rrc_events.name_text``); an empty or unprintable name is refused. Names
never go into logs or diagnostics.

Pure apart from the client: no Home Assistant import.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Final

from . import rrc, rrc_events
from .pointt import (
    AuthenticationError,
    PointTClient,
    PointTError,
    ProtocolError,
    RateLimited,
    Resource,
    WriteError,
    WriteValidationError,
    refusal_from,
)
from .pointt.models import JsonValue
from .rrc_programs import (
    Schedule,
    SwitchPoint,
    parse_schedule,
    program_names,
    sorted_week,
    week_body,
    week_shows,
)
from .rrc_write import RrcStructWrite
from .write_policies import RRC_READ_BACK_DELAYS, ContractRejected

# The most programs the app creates (a limit of the app, not reported).
MAX_PROGRAMS: Final = 24
PROGRAMS_ROOT: Final = "/programs"
NAME_PATH: Final = re.compile(rf"^/programs/pg({rrc.RRC_ID})/name$")
# The guard of a creation (C36): while one is unresolved, no other is sent.
GUARD: Final = "programs"
PENDING: Final = "rrc_program_pending"
# The refusal tokens, also the dialog errors.
LIMIT: Final = "rrc_program_limit"
INVALID_NAME: Final = "rrc_program_name_invalid"
CHANGED: Final = "rrc_program_changed"
# S-17: the only program of the controller is deleted only after its own
# confirmation (zones may then follow no program).
LAST: Final = "rrc_program_last"


class RrcProgramCopyPartial(WriteError):
    """A copied program was created, but its week was not written or not
    confirmed; it stays as created and nothing is repeated."""

    def __init__(self, identifier: int) -> None:
        super().__init__("The program was created; its content was not copied")
        self.identifier = identifier


@dataclass(frozen=True, slots=True)
class ProgramName:
    """A checked program name: the text as stored and its wire form."""

    text: str
    wire: str
    shortened: bool


def program_name(entered: object) -> ProgramName:
    """The name as the controller will store it, cut to 32 bytes like the
    app; ``rrc_program_name_invalid`` for an empty or unprintable one."""
    try:
        text = rrc_events.name_text(entered, shorten=True)
    except ContractRejected as err:
        raise ContractRejected(INVALID_NAME) from err
    assert isinstance(entered, str)
    return ProgramName(
        text, rrc_events.wire_name(text), shortened=text != entered.strip()
    )


def name_path(identifier: int) -> str:
    return f"/programs/pg{identifier}/name"


def name_of(resource: Resource | None, identifier: int) -> str | None:
    """The decoded name of ``/programs/pgN/name``, as the selects show it."""
    if (
        resource is None
        or resource.path != name_path(identifier)
        or resource.metadata.resource_type != "stringValue"
        or not rrc.available(resource)
        or not resource.has_value
    ):
        return None
    return rrc.display_name(resource.value)


def management_issue(
    programs: Resource | None, names: Mapping[int, Resource | None]
) -> str | None:
    """U-14: why programs are not created, renamed, copied or deleted, as a
    value-free token, or ``None``: the list must read validly, and every
    listed name must be reported writable. S-17: an empty list allows a
    creation, like the app."""
    if programs is None or programs.path != rrc.PROGRAM_LIST:
        return "program_list_missing"
    if rrc.list_issue(programs) is not None:
        return "program_list_invalid"
    for identifier in rrc.listed_ids(programs) or ():
        resource = names.get(identifier)
        if resource is None or resource.path != name_path(identifier):
            return "name_missing"
        if (
            resource.metadata.resource_type != "stringValue"
            or not rrc.available(resource)
            or not resource.metadata.writable
        ):
            return "name_not_writable"
    return None


def suggested_name(base: str, taken: Iterable[str]) -> str:
    """A new program's name like the app: ``base``, or with a number one
    higher than the highest found (``base`` alone counts as 1)."""
    # A base over 32 bytes is cut first, as the controller stores it, so the
    # name of a program created with it still counts.
    base = rrc_events.shorten_utf8(base.strip(), rrc_events.MAX_NAME_BYTES)
    pattern = re.compile(rf"^{re.escape(base)}(?: ([0-9]{{1,4}}))?$")
    numbers = [
        int(match[1]) if match[1] else 1
        for name in taken
        if (match := pattern.fullmatch(name.strip())) is not None
    ]
    if not numbers:
        return base
    names = {name.strip() for name in taken}
    number = max(numbers) + 1
    while True:
        # A long base is cut so that the number stays within the 32 bytes
        # a name keeps; a cut name already taken counts on.
        suffix = f" {number}"
        candidate = (
            rrc_events.shorten_utf8(
                base, rrc_events.MAX_NAME_BYTES - len(suffix.encode("utf-8"))
            )
            + suffix
        )
        if candidate not in names:
            return candidate
        number += 1


def zones_using(resources: Mapping[str, Resource], identifier: int) -> tuple[int, ...]:
    """The zones whose ``clockProgram`` reads this program."""
    zones: list[int] = []
    for path, resource in resources.items():
        match = rrc.ZONE.match(path)
        if (
            match is not None
            and rrc.scalar_field(path) == "clockProgram"
            and rrc.scalar_value(resource) == identifier
        ):
            zones.append(int(match[1]))
    return tuple(sorted(zones))


def _answer_id(answer: JsonValue) -> int | None:
    """The ID of a POST answer, ``{id, name}`` directly or under ``value``."""
    for item in (answer, answer.get("value") if isinstance(answer, dict) else None):
        if isinstance(item, dict):
            identifier = item.get("id")
            if type(identifier) is int:
                return identifier
    return None


class RrcProgramAdminService:
    """Fresh preflight, exactly one request each, read-back; no retry."""

    def __init__(
        self,
        client: PointTClient,
        writer: RrcStructWrite,
        *,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        delays: tuple[float, ...] = RRC_READ_BACK_DELAYS,
    ) -> None:
        self.client = client
        # The coordinator's writer: its guard outlives one dialog.
        self.writer = writer
        self.sleep = sleep
        self.delays = delays

    def _single(self) -> RrcStructWrite:
        return RrcStructWrite(sleep=self.sleep, delays=self.delays)

    async def _names(
        self, gateway_id: str, programs: Resource, identifiers: Iterable[int]
    ) -> dict[int, str]:
        """The decoded names of these programs: from the list, else read."""
        listed = program_names(programs)
        result: dict[int, str] = {}
        for identifier in identifiers:
            if identifier in listed:
                result[identifier] = listed[identifier]
                continue
            reading = await self.client.get_resource(gateway_id, name_path(identifier))
            named = name_of(reading, identifier)
            if named is not None:
                result[identifier] = named
        return result

    async def create(
        self,
        gateway_id: str,
        name: ProgramName,
        *,
        on_sent: Callable[[], None] | None = None,
    ) -> tuple[tuple[Resource, ...], int]:
        """One POST; the new ID and the list that shows it."""
        answers: list[JsonValue] = []

        async def preflight() -> tuple[int, ...]:
            programs = await self.client.get_resource(gateway_id, rrc.PROGRAM_LIST)
            identifiers = rrc.listed_ids(programs)
            if programs.path != rrc.PROGRAM_LIST or identifiers is None:
                raise WriteValidationError("The program list cannot be read")
            if len(identifiers) >= MAX_PROGRAMS:
                raise ContractRejected(LIMIT)
            return identifiers

        async def send(_before: tuple[int, ...]) -> None:
            try:
                answers.append(
                    await self.client.post_resource(
                        gateway_id, PROGRAMS_ROOT, name.wire
                    )
                )
            except ProtocolError:
                # Accepted with an answer that cannot be read: the list decides.
                return

        async def confirm(
            before: tuple[int, ...],
        ) -> tuple[tuple[Resource, ...], int] | None:
            programs = await self.client.get_resource(gateway_id, rrc.PROGRAM_LIST)
            identifiers = rrc.listed_ids(programs)
            if programs.path != rrc.PROGRAM_LIST or identifiers is None:
                return None
            new = [item for item in identifiers if item not in before]
            names = await self._names(gateway_id, programs, new)
            matching = [item for item in new if names.get(item) == name.text]
            answered = _answer_id(answers[0]) if answers else None
            if len(matching) == 1:
                return (programs,), matching[0]
            if answered in matching:
                return (programs,), answered
            return None

        return await _refused(
            self.writer.async_write(
                preflight=preflight,
                send=send,
                confirm=confirm,
                guard=GUARD,
                pending_reason=PENDING,
                on_sent=on_sent,
            )
        )

    async def rename(
        self,
        gateway_id: str,
        identifier: int,
        shown: str | None,
        name: ProgramName,
        *,
        on_sent: Callable[[], None] | None = None,
        read_list: bool = False,
        on_list_error: Callable[[PointTError], None] | None = None,
    ) -> tuple[Resource, ...]:
        """One PUT of the name; read back and compared decoded. With
        ``read_list`` (a controller that names its programs in the list,
        whose name the selects show first) the list is read too once the
        name shows, so the new name is shown at once. A failed list read
        leaves the confirmed name confirmed; its error goes to
        ``on_list_error``, so a rate limit or a refused sign-in still takes
        effect."""
        path = name_path(identifier)

        def decoded(resource: Resource) -> str | None:
            return name_of(resource, identifier)

        current = await self.client.get_resource(gateway_id, path)
        if (
            current.path != path
            or current.metadata.resource_type != "stringValue"
            or not current.metadata.writable
            or not rrc.available(current)
            or decoded(current) != shown
        ):
            raise ContractRejected(CHANGED)
        if shown == name.text:
            return (current,)

        async def preflight() -> None:
            return None

        async def send(_state: None) -> None:
            try:
                await self.client.put_resource_value(gateway_id, path, name.wire)
            except ProtocolError:
                return

        async def confirm(_state: None) -> tuple[Resource, ...] | None:
            reading = await self.client.get_resource(gateway_id, path)
            if decoded(reading) != name.text:
                return None
            if not read_list:
                return (reading,)
            try:
                programs = await self.client.get_resource(gateway_id, rrc.PROGRAM_LIST)
            except PointTError as err:
                # The name is confirmed; the list shows it with the next poll.
                if on_list_error is not None:
                    on_list_error(err)
                return (reading,)
            if programs.path != rrc.PROGRAM_LIST or rrc.listed_ids(programs) is None:
                return (reading,)
            return (reading, programs)

        return await _refused(
            self._single().async_write(
                preflight=preflight, send=send, confirm=confirm, on_sent=on_sent
            )
        )

    async def delete(
        self,
        gateway_id: str,
        identifier: int,
        *,
        last_confirmed: bool = False,
        on_sent: Callable[[], None] | None = None,
    ) -> tuple[Resource, ...]:
        """One DELETE; confirmed when the list no longer shows the ID. The
        zones are not written. The only program of the controller only with
        ``last_confirmed`` (S-17); without it nothing is sent."""
        programs = await self.client.get_resource(gateway_id, rrc.PROGRAM_LIST)
        identifiers = rrc.listed_ids(programs)
        if (
            programs.path != rrc.PROGRAM_LIST
            or identifiers is None
            or identifier not in identifiers
        ):
            raise ContractRejected(CHANGED)
        if identifiers == (identifier,) and not last_confirmed:
            raise ContractRejected(LAST)

        async def preflight() -> None:
            return None

        async def send(_state: None) -> None:
            try:
                await self.client.delete_resource(
                    gateway_id, f"{PROGRAMS_ROOT}/pg{identifier}"
                )
            except ProtocolError:
                return

        async def confirm(_state: None) -> tuple[Resource, ...] | None:
            reading = await self.client.get_resource(gateway_id, rrc.PROGRAM_LIST)
            listed = rrc.listed_ids(reading)
            if reading.path != rrc.PROGRAM_LIST or listed is None:
                return None
            return (reading,) if identifier not in listed else None

        return await _refused(
            self._single().async_write(
                preflight=preflight, send=send, confirm=confirm, on_sent=on_sent
            )
        )

    async def copy(
        self,
        gateway_id: str,
        source: Resource,
        name: ProgramName,
        *,
        on_sent: Callable[[], None] | None = None,
    ) -> tuple[tuple[Resource, ...], int]:
        """The source week read fresh, a creation, then one week PUT of the
        new program; ``RrcProgramCopyPartial`` when only the creation
        succeeded."""
        shown = parse_schedule(source)
        current_source = await self.client.get_resource(gateway_id, source.path)
        current = parse_schedule(current_source)
        if (
            shown is None
            or current is None
            or current_source.path != source.path
            or current.points != shown.points
        ):
            raise ContractRejected(CHANGED)
        points: tuple[SwitchPoint, ...] = sorted_week(current.points)
        # The rules of a week are checked before anything is sent: a week
        # they refuse never leaves an empty new program behind.
        week_body(current, points)
        created, identifier = await self.create(gateway_id, name, on_sent=on_sent)
        week = f"{PROGRAMS_ROOT}/pg{identifier}/week"
        try:
            parsed = await self._new_week(gateway_id, week)
            if parsed is None:
                raise RrcProgramCopyPartial(identifier)
            body = week_body(parsed, points)
            shows = week_shows(week, points)

            async def preflight() -> None:
                return None

            async def send(_state: None) -> None:
                try:
                    await self.client.put_resource_value(gateway_id, week, body)
                except ProtocolError:
                    return

            async def confirm(_state: None) -> tuple[Resource, ...] | None:
                reading = await self.client.get_resource(gateway_id, week)
                return (reading,) if shows(reading) else None

            written = await self._single().async_write(
                preflight=preflight, send=send, confirm=confirm, on_sent=on_sent
            )
        except RrcProgramCopyPartial:
            raise
        except PointTError as err:
            raise RrcProgramCopyPartial(identifier) from err
        return (*created, *written), identifier

    async def _new_week(self, gateway_id: str, week: str) -> Schedule | None:
        """The week of a program just created; a controller that does not
        show it at once is asked again after the read-back waits."""
        for delay in (0.0, *self.delays):
            if delay:
                await self.sleep(delay)
            try:
                target = await self.client.get_resource(gateway_id, week)
            except RateLimited, AuthenticationError:
                raise
            except PointTError:
                continue
            parsed = parse_schedule(target)
            if target.path == week and parsed is not None and parsed.editable:
                return parsed
        return None


async def _refused[R](write: Awaitable[R]) -> R:
    """P03.3: a request the cloud refused (HTTP 4xx) as ``WriteRefused``."""
    try:
        return await write
    except PointTError as err:
        if (refused := refusal_from(err)) is not None:
            raise refused from err
        raise
