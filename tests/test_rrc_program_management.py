"""P07.6: create, rename, copy and delete room controller heating schedules.

Offered only while the program list reads validly and every listed
``/programs/pgN/name`` is reported writable (U-14). Names are cut to 32
bytes of UTF-8 like the app, never inside a character (U-14 q2). Every
request goes out once and is read back (the write contract). Every value
is synthetic.
"""

from __future__ import annotations

import asyncio
import base64
import json
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.bosch_buderus_heating import rrc_events, write_window
from custom_components.bosch_buderus_heating.config_flow import BoschBuderusOptionsFlow
from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
from custom_components.bosch_buderus_heating.discovery_inventory import (
    RECOVERY_SCHEDULE,
)
from custom_components.bosch_buderus_heating.pointt import (
    RateLimited,
    RequestTimeout,
    WriteNotConfirmed,
    WriteRefused,
    WriteValidationError,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.request_gate import (
    HELD_BY_LEVEL,
    HeldBack,
)
from custom_components.bosch_buderus_heating.rrc_program_admin import (
    MAX_PROGRAMS,
    RrcProgramCopyPartial,
    management_issue,
    name_of,
    program_name,
    suggested_name,
    zones_using,
)
from custom_components.bosch_buderus_heating.rrc_programs import (
    program_names as rrc_program_names,
)
from custom_components.bosch_buderus_heating.rrc_write import RrcWritePending
from custom_components.bosch_buderus_heating.runtime import BoschBuderusRuntimeData
from custom_components.bosch_buderus_heating.write_policies import ContractRejected
from tests.helpers.options_menu import outcome
from tests.helpers.write_contract import (
    ALL_FAILURES,
    RATE_LIMIT_STATUS,
    REFUSED_STATUSES,
    TIMEOUT,
    ContractGateway,
    contract_coordinator,
    reads_back_after,
    write_error,
)

LIST = "/programs/list"


def b64(text: str) -> str:
    return base64.b64encode(text.encode("utf-8")).decode("ascii")


def item(path: str, kind: str, value: Any, **fields: Any):
    return parse_resource(
        {"id": path, "type": kind, "value": value, **fields}, path=path
    )


def week(points):
    return [
        {"d": day, "t": minute, "Th": temperature}
        for day, minute, temperature in points
    ]


WEEK_1 = week([("Mo", 360, 21.0), ("Mo", 1320, 16.0), ("Sa", 480, 21.0)])


def resources(*, count: int = 2, writable: int = 1):
    found = [
        item(
            LIST,
            "programArray",
            [{"id": n, "name": b64(f"Programm {n}")} for n in range(1, count + 1)],
            writeable=0,
        )
    ]
    for n in range(1, count + 1):
        found.append(
            item(
                f"/programs/pg{n}/name",
                "stringValue",
                b64(f"Programm {n}"),
                writeable=writable,
            )
        )
        found.append(
            item(
                f"/programs/pg{n}/week",
                "weekProgram",
                WEEK_1 if n == 1 else [],
                writeable=1,
            )
        )
    found += [
        item(
            "/zones/zn1/clockProgram",
            "floatValue",
            1.0,
            writeable=1,
            minValue=0.0,
            maxValue=24.0,
        ),
        item(
            "/zones/zn2/clockProgram",
            "floatValue",
            2.0,
            writeable=1,
            minValue=0.0,
            maxValue=24.0,
        ),
        item("/zones/zn1/name", "stringValue", b64("Wohnzimmer"), writeable=1),
    ]
    return found


class ProgramGateway(ContractGateway):
    """A controller that creates, renames and deletes programs."""

    def __init__(self, *found):
        super().__init__(*found)
        self.apply = self._programs
        self.answer: Any = None

    def _list(self):
        return list(self.state[LIST].value)

    def _programs(self, method, path, value):
        if method == "POST" and path == "/programs":
            identifier = max((entry["id"] for entry in self._list()), default=0) + 1
            self.state[LIST] = replace(
                self.state[LIST],
                value=[*self._list(), {"id": identifier, "name": value}],
            )
            self.state[f"/programs/pg{identifier}/name"] = item(
                f"/programs/pg{identifier}/name", "stringValue", value, writeable=1
            )
            self.state[f"/programs/pg{identifier}/week"] = item(
                f"/programs/pg{identifier}/week", "weekProgram", [], writeable=1
            )
        elif method == "DELETE":
            identifier = int(path.rsplit("pg", 1)[1])
            self.state[LIST] = replace(
                self.state[LIST],
                value=[entry for entry in self._list() if entry["id"] != identifier],
            )
        elif method == "PUT" and (current := self.state.get(path)) is not None:
            self.state[path] = replace(current, value=value, has_value=True)
            if path.endswith("/name"):
                identifier = int(path.split("/")[2][2:])
                self.state[LIST] = replace(
                    self.state[LIST],
                    value=[
                        {**entry, "name": value} if entry["id"] == identifier else entry
                        for entry in self._list()
                    ],
                )

    def _writer(self, method):
        write = super()._writer(method)

        async def answered(gateway_id, path, value, **kwargs):
            await write(gateway_id, path, value, **kwargs)
            return self.answer

        return answered


@pytest.fixture
def gateway():
    return ProgramGateway(*resources())


@pytest.fixture
def coordinator(hass, gateway):
    coordinator = contract_coordinator(hass, gateway, device_type="rrc2")
    coordinator._rrc_program_service.sleep = gateway.sleep
    return coordinator


# Names -----------------------------------------------------------------------


EMOJI = chr(0x1F600)
THUMB_TONED = chr(0x1F44D) + chr(0x1F3FD)
HEART = chr(0x2764) + chr(0xFE0F)
FLAG = chr(0x1F1E9) + chr(0x1F1EA)


@pytest.mark.parametrize(
    ("entered", "stored"),
    [
        ("a" * 32, "a" * 32),
        ("a" * 33, "a" * 32),
        ("a" * 31 + "ä", "a" * 31),
        ("a" * 30 + "äb", "a" * 30 + "ä"),
        ("a" * 30 + EMOJI, "a" * 30),
        ("a" * 28 + EMOJI, "a" * 28 + EMOJI),
        ("a" * 26 + THUMB_TONED, "a" * 26),
        ("a" * 28 + HEART, "a" * 28),
        ("a" * 26 + FLAG, "a" * 26),
        ("  Wohnzimmer  ", "Wohnzimmer"),
        ("Bad und Küche", "Bad und Küche"),
    ],
)
def test_names_are_cut_to_32_bytes_between_characters(entered, stored):
    name = program_name(entered)
    assert name.text == stored
    assert len(name.text.encode("utf-8")) <= 32
    assert name.shortened is (stored != entered.strip())
    # Standard Base64 without line breaks that decodes to valid UTF-8.
    assert "\n" not in name.wire
    assert base64.b64decode(name.wire, validate=True).decode("utf-8") == stored


@pytest.mark.parametrize("entered", ["", "   ", "bell" + chr(7), None, 12])
def test_empty_or_unprintable_names_are_refused(entered):
    with pytest.raises(ContractRejected, match="rrc_program_name_invalid"):
        program_name(entered)


def test_event_names_over_32_bytes_stay_refused():
    with pytest.raises(ContractRejected, match="rrc_event_invalid_name"):
        rrc_events.encode_name("a" * 33)
    assert rrc_events.encode_name("ä" * 16) == b64("ä" * 16)


def test_suggested_names_keep_their_number_within_32_bytes():
    long = "x" * 32
    assert suggested_name(long, [long]) == "x" * 30 + " 2"
    # The cut name of an earlier copy counts on.
    assert suggested_name(long, [long, "x" * 30 + " 2"]) == "x" * 30 + " 3"
    umlauts = "ä" * 16
    assert suggested_name(umlauts, [umlauts]) == "ä" * 15 + " 2"
    assert len(suggested_name("y" * 32, ["y" * 32, "y" * 32 + " 9"]).encode()) <= 32


def test_suggested_names_count_like_the_app():
    assert suggested_name("New schedule", ["Programm 1"]) == "New schedule"
    assert suggested_name("New schedule", ["New schedule"]) == "New schedule 2"
    assert (
        suggested_name("New schedule", ["New schedule", "New schedule 4", "x 9"])
        == "New schedule 5"
    )


def _created_names(base: str, count: int) -> list[str]:
    """The names of ``count`` programs, each created with the suggestion
    while the earlier ones exist, as the controller stores them."""
    names: list[str] = []
    for _ in range(count):
        suggestion = suggested_name(base, names)
        stored = program_name(suggestion)
        assert stored.text == suggestion and not stored.shortened
        names.append(stored.text)
    return names


def test_a_suggestion_longer_than_32_bytes_is_cut_and_stays_distinct():
    """A base over 32 bytes is cut before it is suggested, so the stored
    name of the first program still counts when the next one is created."""
    base = "Нова времева програма"  # 40 bytes
    names = _created_names(base, 4)
    assert names[0] == rrc_events.shorten_utf8(base, 32)
    assert len(set(names)) == 4
    assert all(len(name.encode("utf-8")) <= 32 for name in names)


TRANSLATIONS = (
    Path(__file__).parents[1]
    / "custom_components"
    / "bosch_buderus_heating"
    / "translations"
)


@pytest.mark.parametrize(
    "language", sorted(path.stem for path in TRANSLATIONS.glob("*.json"))
)
def test_every_language_suggests_distinct_names_within_the_limit(language):
    texts = json.loads((TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8"))
    base = texts["selector"]["rrc_program_admin"]["options"]["suggestion"]
    # The text fits with a number of up to four digits, so it is never cut.
    assert len(f"{base} 9999".encode()) <= 32
    assert _created_names(base, 3) == [base, f"{base} 2", f"{base} 3"]


def test_the_suggestion_is_checked_in_all_19_languages():
    assert len(list(TRANSLATIONS.glob("*.json"))) == 19


# Gating ------------------------------------------------------------------------


def names_of(found):
    return {
        int(res.path.split("/")[2][2:]): res
        for res in found
        if res.path.endswith("/name") and res.path.startswith("/programs")
    }


def test_management_needs_a_valid_list_and_writable_names():
    found = resources()
    programs = next(res for res in found if res.path == LIST)
    assert management_issue(programs, names_of(found)) is None
    assert management_issue(None, names_of(found)) == "program_list_missing"
    broken = replace(programs, value=[{"id": "x"}])
    assert management_issue(broken, names_of(found)) == "program_list_invalid"
    assert management_issue(programs, {1: names_of(found)[1]}) == "name_missing"
    locked = resources(writable=0)
    assert management_issue(programs, names_of(locked)) == "name_not_writable"
    empty = replace(programs, value=[])
    # S-17: a validly read empty list allows a creation, like the app.
    assert management_issue(empty, {}) is None


async def test_without_writable_names_nothing_is_offered_or_sent(hass):
    gateway = ProgramGateway(*resources(writable=0))
    coordinator = contract_coordinator(hass, gateway, device_type="rrc2")
    assert coordinator.rrc_program_admin_issue() == "name_not_writable"
    with pytest.raises(WriteValidationError):
        await coordinator.async_create_rrc_program(program_name("Neu"))
    assert gateway.sent == []
    flow = make_flow(hass, coordinator, gateway)
    assert flow._rrc_admin_choices() == {}


def test_zones_that_use_a_program():
    found = {res.path: res for res in resources()}
    assert zones_using(found, 1) == (1,)
    assert zones_using(found, 2) == (2,)
    assert zones_using(found, 3) == ()


# Create --------------------------------------------------------------------------


async def test_create_sends_one_post_with_base64_utf8(coordinator, gateway):
    identifier = await coordinator.async_create_rrc_program(program_name("Küche"))
    assert identifier == 3
    assert [(s.method, s.path, s.value) for s in gateway.sent] == [
        ("POST", "/programs", b64("Küche"))
    ]
    # The list that shows it is published, and a search follows.
    assert 3 in [entry["id"] for entry in coordinator.data[LIST].resource.value]
    assert coordinator.rescan_result == "planned"


@pytest.mark.parametrize(
    "answer", [{"id": 3}, {"value": {"id": 3, "name": "x"}}, None, {"id": 7}, "?"]
)
async def test_the_list_decides_never_the_answer(coordinator, gateway, answer):
    gateway.answer = answer
    assert await coordinator.async_create_rrc_program(program_name("Neu")) == 3


def created_twice(gateway):
    """Another program with the same name appears at the same time."""
    original = gateway._programs

    def twice(method, path, value):
        original(method, path, value)
        if method == "POST":
            original(method, path, value)

    gateway.apply = twice


async def test_two_new_programs_with_the_name_take_the_answer(coordinator, gateway):
    created_twice(gateway)
    gateway.answer = {"id": 4}
    assert await coordinator.async_create_rrc_program(program_name("Neu")) == 4


async def test_two_new_programs_with_the_name_and_no_answer_stay_open(
    coordinator, gateway
):
    created_twice(gateway)
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_create_rrc_program(program_name("Neu"))
    assert gateway.write_count("POST") == 1


async def test_an_answer_alone_never_confirms_a_creation(coordinator, gateway):
    """The list does not show the new program: an ID in the answer is not
    taken (no guessed ID)."""
    gateway.apply = lambda method, path, value: None
    gateway.answer = {"id": 3, "name": b64("Neu")}
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_create_rrc_program(program_name("Neu"))
    assert gateway.write_count("POST") == 1


async def test_no_program_beyond_the_app_limit(hass):
    gateway = ProgramGateway(*resources(count=MAX_PROGRAMS))
    coordinator = contract_coordinator(hass, gateway, device_type="rrc2")
    flow = make_flow(hass, coordinator, gateway)
    assert flow._rrc_admin_choices() == {}
    with pytest.raises(ContractRejected, match="rrc_program_limit"):
        await coordinator.async_create_rrc_program(program_name("Neu"))
    assert gateway.sent == []


async def test_a_lost_creation_is_never_sent_twice(coordinator, gateway):
    gateway.fail_next_write(TIMEOUT, method="POST")
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_create_rrc_program(program_name("Neu"))
    # Until the next regular reading the list is not current: nothing offered.
    assert coordinator.data[LIST].available is False
    assert coordinator.rrc_program_admin_issue() == "program_list_missing"
    # The next regular reading shows the list again, still without it.
    coordinator.data[LIST] = ResourceSnapshot(
        gateway.state[LIST], True, datetime.now(UTC)
    )
    with pytest.raises(RrcWritePending):
        await coordinator.async_create_rrc_program(program_name("Neu"))
    assert gateway.write_count("POST") == 1


@pytest.mark.parametrize("failure", ALL_FAILURES)
async def test_a_creation_is_sent_once_whatever_the_answer(
    coordinator, gateway, failure
):
    gateway.fail_next_write(failure, method="POST")
    expected = (
        WriteRefused
        if isinstance(failure, int) and failure in REFUSED_STATUSES
        else RateLimited
        if failure == RATE_LIMIT_STATUS
        else WriteNotConfirmed
    )
    with pytest.raises(expected):
        await coordinator.async_create_rrc_program(program_name("Neu"))
    assert gateway.write_count("POST") == 1
    assert (gateway.read_back_count() > 0) is reads_back_after(failure)


# Rename --------------------------------------------------------------------------


async def test_rename_sends_one_put_and_reads_it_back(coordinator, gateway):
    await coordinator.async_rename_rrc_program(1, "Programm 1", program_name("Wohnen"))
    assert [(s.method, s.path, s.value) for s in gateway.sent] == [
        ("PUT", "/programs/pg1/name", b64("Wohnen"))
    ]


async def test_rename_shows_the_new_name_from_the_list_at_once(coordinator, gateway):
    """The list names the programs, and its name comes first: it is read
    back with the name, so the selects show the new name at once."""
    coordinator.data[LIST] = ResourceSnapshot(
        resource=gateway.state[LIST],
        available=True,
        last_success=datetime.now(UTC),
        last_attempt=datetime.now(UTC),
    )
    await coordinator.async_rename_rrc_program(1, "Programm 1", program_name("Wohnen"))
    assert gateway.write_count("PUT", "/programs/pg1/name") == 1
    assert LIST in gateway.read_backs
    shown = coordinator.data[LIST].resource
    assert rrc_program_names(shown)[1] == "Wohnen"


async def test_rename_without_names_in_the_list_reads_only_the_name(
    hass,
):
    found = [
        replace(entry, value=[{"id": 1}, {"id": 2}]) if entry.path == LIST else entry
        for entry in resources()
    ]
    gateway = ProgramGateway(*found)
    coordinator = contract_coordinator(hass, gateway, device_type="rrc2")
    coordinator._rrc_program_service.sleep = gateway.sleep
    await coordinator.async_rename_rrc_program(1, "Programm 1", program_name("Wohnen"))
    assert gateway.write_count("PUT", "/programs/pg1/name") == 1
    assert LIST not in gateway.read_backs


async def test_an_unreadable_list_after_a_rename_still_confirms_it(
    coordinator, gateway
):
    single = gateway.client.get_resource.side_effect

    async def list_down(gateway_id, path, **kwargs):
        if path == LIST and gateway.sent:
            raise write_error(500, path)
        return await single(gateway_id, path, **kwargs)

    gateway.client.get_resource.side_effect = list_down
    await coordinator.async_rename_rrc_program(1, "Programm 1", program_name("Wohnen"))
    assert gateway.write_count("PUT") == 1
    assert name_of(coordinator.data["/programs/pg1/name"].resource, 1) == "Wohnen"


@pytest.mark.parametrize("status", [429, 401])
async def test_a_refused_list_after_a_confirmed_rename_keeps_it_confirmed(
    coordinator, gateway, status
):
    """The name already reads back; only the list read after it is refused.
    The rename stays confirmed and shows the new name, while a rate limit
    still pauses the cloud access and a refused sign-in still asks for a new
    one."""
    single = gateway.client.get_resource.side_effect
    refused: list[str] = []

    async def list_refused(gateway_id, path, **kwargs):
        if path == LIST and gateway.sent:
            refused.append(path)
            raise write_error(status, path)
        return await single(gateway_id, path, **kwargs)

    gateway.client.get_resource.side_effect = list_refused
    with patch.object(coordinator, "_request_reauthentication") as sign_in:
        await coordinator.async_rename_rrc_program(
            1, "Programm 1", program_name("Wohnen")
        )
    assert gateway.write_count("PUT") == 1
    assert refused == [LIST]
    shown = coordinator.data["/programs/pg1/name"]
    assert shown.available and name_of(shown.resource, 1) == "Wohnen"
    assert (coordinator._cloud_backoff_until > 0) is (status == 429)
    assert sign_in.called is (status == 401)


@pytest.mark.parametrize("status", [429, 401])
async def test_a_refused_name_read_back_leaves_the_rename_unconfirmed(
    coordinator, gateway, status
):
    """The read-back of the name itself is refused: the outcome is unknown,
    nothing is sent again, and the rate limit or the refused sign-in behind
    it still pauses the cloud access or asks for a new sign-in."""
    path = "/programs/pg1/name"
    single = gateway.client.get_resource.side_effect

    async def name_refused(gateway_id, read, **kwargs):
        if read == path and gateway.sent:
            raise write_error(status, read)
        return await single(gateway_id, read, **kwargs)

    gateway.client.get_resource.side_effect = name_refused
    with (
        patch.object(coordinator, "_request_reauthentication") as sign_in,
        pytest.raises(WriteNotConfirmed),
    ):
        await coordinator.async_rename_rrc_program(
            1, "Programm 1", program_name("Wohnen")
        )
    assert gateway.write_count("PUT") == 1
    assert (coordinator._cloud_backoff_until > 0) is (status == 429)
    assert sign_in.called is (status == 401)


async def test_an_unusable_list_after_a_rename_is_not_shown(coordinator, gateway):
    single = gateway.client.get_resource.side_effect
    before = coordinator.data[LIST].resource

    async def list_broken(gateway_id, path, **kwargs):
        if path == LIST and gateway.sent:
            return item(LIST, "programArray", "not a list", writeable=0)
        return await single(gateway_id, path, **kwargs)

    gateway.client.get_resource.side_effect = list_broken
    await coordinator.async_rename_rrc_program(1, "Programm 1", program_name("Wohnen"))
    assert gateway.write_count("PUT") == 1
    assert coordinator.data[LIST].resource == before


async def test_rename_to_the_same_name_sends_nothing(coordinator, gateway):
    await coordinator.async_rename_rrc_program(
        1, "Programm 1", program_name("Programm 1" + " " * 3)
    )
    assert gateway.sent == []


async def test_a_name_changed_elsewhere_stops_the_rename(coordinator, gateway):
    gateway.state["/programs/pg1/name"] = replace(
        gateway.state["/programs/pg1/name"], value=b64("Anders")
    )
    with pytest.raises(ContractRejected, match="rrc_program_changed"):
        await coordinator.async_rename_rrc_program(
            1, "Programm 1", program_name("Wohnen")
        )
    assert gateway.sent == []


@pytest.mark.parametrize("writable", [True, False])
async def test_a_name_read_fresh_as_not_writable_is_not_sent(
    coordinator, gateway, writable
):
    """The last poll shows the name writable; the fresh reading of the rename
    decides: not writable, nothing is sent; writable, exactly one PUT."""
    path = "/programs/pg1/name"
    current = gateway.state[path]
    gateway.state[path] = replace(
        current, metadata=replace(current.metadata, writable=writable)
    )
    if writable:
        await coordinator.async_rename_rrc_program(
            1, "Programm 1", program_name("Wohnen")
        )
        assert gateway.write_count("PUT") == 1
        return
    with pytest.raises(ContractRejected, match="rrc_program_changed"):
        await coordinator.async_rename_rrc_program(
            1, "Programm 1", program_name("Wohnen")
        )
    assert gateway.sent == []
    assert path in gateway.reads


async def test_a_long_name_is_stored_shortened(coordinator, gateway):
    name = program_name("a" * 31 + "ä")
    await coordinator.async_rename_rrc_program(1, "Programm 1", name)
    ((sent,),) = [gateway.sent]
    assert base64.b64decode(sent.value).decode("utf-8") == "a" * 31


@pytest.mark.parametrize("failure", ALL_FAILURES)
async def test_a_rename_is_sent_once_whatever_the_answer(coordinator, gateway, failure):
    gateway.fail_next_write(failure)
    with pytest.raises((WriteRefused, RateLimited, WriteNotConfirmed)):
        await coordinator.async_rename_rrc_program(
            1, "Programm 1", program_name("Wohnen")
        )
    assert gateway.write_count("PUT") == 1


# Delete --------------------------------------------------------------------------


async def test_delete_sends_one_delete_and_leaves_the_zones(coordinator, gateway):
    await coordinator.async_delete_rrc_program(2)
    assert [(s.method, s.path) for s in gateway.sent] == [("DELETE", "/programs/pg2")]
    assert [entry["id"] for entry in coordinator.data[LIST].resource.value] == [1]
    # The zone keeps its assignment; nothing is written to it.
    assert gateway.write_count("PUT") == 0
    assert coordinator.rescan_result == "planned"


@pytest.mark.parametrize("failure", ALL_FAILURES)
async def test_a_deletion_is_sent_once_whatever_the_answer(
    coordinator, gateway, failure
):
    gateway.fail_next_write(failure, method="DELETE")
    with pytest.raises((WriteRefused, RateLimited, WriteNotConfirmed)):
        await coordinator.async_delete_rrc_program(2)
    assert gateway.write_count("DELETE") == 1
    assert (gateway.read_back_count() > 0) is reads_back_after(failure)


async def test_a_program_no_longer_listed_is_not_deleted(coordinator, gateway):
    gateway.state[LIST] = replace(gateway.state[LIST], value=[{"id": 1}])
    with pytest.raises(ContractRejected, match="rrc_program_changed"):
        await coordinator.async_delete_rrc_program(2)
    assert gateway.sent == []


# Copy ----------------------------------------------------------------------------


async def test_copy_creates_and_writes_the_week_once(coordinator, gateway):
    source = gateway.state["/programs/pg1/week"]
    identifier = await coordinator.async_copy_rrc_program(source, program_name("Kopie"))
    assert identifier == 3
    assert [(s.method, s.path) for s in gateway.sent] == [
        ("POST", "/programs"),
        ("PUT", "/programs/pg3/week"),
    ]
    assert gateway.sent[1].value == WEEK_1
    assert gateway.state["/programs/pg3/week"].value == WEEK_1


@pytest.mark.parametrize("failure", [400, 412, 500, TIMEOUT])
async def test_a_failed_week_leaves_the_created_program(coordinator, gateway, failure):
    gateway.fail_next_write(failure, method="PUT")
    source = gateway.state["/programs/pg1/week"]
    with pytest.raises(RrcProgramCopyPartial) as partial:
        await coordinator.async_copy_rrc_program(source, program_name("Kopie"))
    assert partial.value.identifier == 3
    # Never deleted or repeated.
    assert gateway.write_count("POST") == 1
    assert gateway.write_count("PUT") == 1
    assert gateway.write_count("DELETE") == 0


async def test_a_week_the_rules_refuse_creates_no_program(coordinator, gateway):
    """Seven switch points on one day: refused before the creation, so no
    empty program is left behind."""
    source = gateway.state["/programs/pg1/week"]
    crowded = week([("Mo", 60 * hour, 20.0) for hour in range(1, 8)])
    gateway.state[source.path] = replace(source, value=crowded)
    source = gateway.state[source.path]
    with pytest.raises(WriteValidationError):
        await coordinator.async_copy_rrc_program(source, program_name("Kopie"))
    assert gateway.sent == []


@pytest.mark.parametrize("failure", [404, 500, TIMEOUT])
async def test_a_new_week_shown_late_still_gets_the_copy(coordinator, gateway, failure):
    """The week of the program just created answers an error once: it is
    read again after the read-back wait, and the copy is complete."""
    single = gateway.client.get_resource.side_effect
    failed: list[str] = []

    async def late(gateway_id, path, **kwargs):
        if path == "/programs/pg3/week" and not failed:
            failed.append(path)
            raise write_error(failure, path)
        return await single(gateway_id, path, **kwargs)

    gateway.client.get_resource.side_effect = late
    source = gateway.state["/programs/pg1/week"]
    identifier = await coordinator.async_copy_rrc_program(source, program_name("Kopie"))
    assert identifier == 3 and failed
    assert [(s.method, s.path) for s in gateway.sent] == [
        ("POST", "/programs"),
        ("PUT", "/programs/pg3/week"),
    ]
    assert gateway.state["/programs/pg3/week"].value == WEEK_1


async def test_a_new_week_never_shown_leaves_a_partial_copy(coordinator, gateway):
    single = gateway.client.get_resource.side_effect
    reads: list[str] = []

    async def missing(gateway_id, path, **kwargs):
        if path == "/programs/pg3/week":
            reads.append(path)
            raise write_error(404, path)
        return await single(gateway_id, path, **kwargs)

    gateway.client.get_resource.side_effect = missing
    source = gateway.state["/programs/pg1/week"]
    with pytest.raises(RrcProgramCopyPartial):
        await coordinator.async_copy_rrc_program(source, program_name("Kopie"))
    # Read once and after each of the four read-back waits; never sent again.
    assert len(reads) == 5
    assert gateway.sleeps[-4:] == [1.0, 2.0, 4.0, 8.0]
    assert [(s.method, s.path) for s in gateway.sent] == [("POST", "/programs")]


async def test_a_rate_limit_on_the_new_week_is_not_waited_out(coordinator, gateway):
    single = gateway.client.get_resource.side_effect
    reads: list[str] = []

    async def limited(gateway_id, path, **kwargs):
        if path == "/programs/pg3/week":
            reads.append(path)
            raise write_error(429, path)
        return await single(gateway_id, path, **kwargs)

    gateway.client.get_resource.side_effect = limited
    source = gateway.state["/programs/pg1/week"]
    with pytest.raises(RrcProgramCopyPartial):
        await coordinator.async_copy_rrc_program(source, program_name("Kopie"))
    assert len(reads) == 1


@pytest.mark.parametrize("status", [429, 401])
@pytest.mark.parametrize("step", ["new_week", "written_week"])
async def test_a_refused_read_of_a_partial_copy_still_pauses_or_asks_to_sign_in(
    coordinator, gateway, status, step
):
    """The week of the new program cannot be read for a rate limit or a
    refused sign-in, before it was written or in its read-back: the copy
    stays partly done, and the cloud access still pauses or a new sign-in is
    asked for."""
    single = gateway.client.get_resource.side_effect

    async def refused(gateway_id, path, **kwargs):
        if path == "/programs/pg3/week" and (
            step == "new_week" or gateway.write_count("PUT")
        ):
            raise write_error(status, path)
        return await single(gateway_id, path, **kwargs)

    gateway.client.get_resource.side_effect = refused
    source = gateway.state["/programs/pg1/week"]
    with (
        patch.object(coordinator, "_request_reauthentication") as sign_in,
        pytest.raises(RrcProgramCopyPartial),
    ):
        await coordinator.async_copy_rrc_program(source, program_name("Kopie"))
    assert gateway.write_count("POST") == 1
    assert gateway.write_count("PUT") == (1 if step == "written_week" else 0)
    assert (coordinator._cloud_backoff_until > 0) is (status == 429)
    assert sign_in.called is (status == 401)


class _Clock:
    """The loop time the send window of the transaction sees."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.mark.parametrize("shown_at", [1, 3])
async def test_a_slow_controller_still_gets_the_copied_week(
    coordinator, gateway, shown_at
):
    """Creating the program and writing its week each wait for their own
    read-back. A controller that lists the new program only at the third
    read-back, on a cloud that takes 1.5 s per request, still gets the week:
    the copy is never left empty for want of time."""
    clock = _Clock()
    before = gateway.state[LIST]
    single = gateway.client.get_resource.side_effect
    list_reads = 0

    async def slow_read(gateway_id, path, **kwargs):
        nonlocal list_reads
        clock.now += 1.5
        if path == LIST and gateway.write_count("POST"):
            list_reads += 1
            if list_reads < shown_at:
                return before
        return await single(gateway_id, path, **kwargs)

    async def wait(delay):
        clock.now += delay

    gateway.client.get_resource.side_effect = slow_read
    coordinator._rrc_program_service.sleep = wait
    coordinator.rrc_struct_writes._sleep = wait
    source = gateway.state["/programs/pg1/week"]
    with patch.object(write_window, "_now", clock):
        identifier = await coordinator.async_copy_rrc_program(
            source, program_name("Kopie")
        )
    assert identifier == 3
    assert list_reads == shown_at
    assert [(s.method, s.path) for s in gateway.sent] == [
        ("POST", "/programs"),
        ("PUT", "/programs/pg3/week"),
    ]
    assert gateway.state["/programs/pg3/week"].value == WEEK_1


async def test_a_changed_source_stops_the_copy(coordinator, gateway):
    source = gateway.state["/programs/pg1/week"]
    gateway.state[source.path] = replace(source, value=week([("Mo", 300, 20.0)]))
    with pytest.raises(ContractRejected, match="rrc_program_changed"):
        await coordinator.async_copy_rrc_program(source, program_name("Kopie"))
    assert gateway.sent == []


# The dialog ----------------------------------------------------------------------


def make_flow(hass, coordinator, gateway):
    entry = coordinator.config_entry
    entry.runtime_data = BoschBuderusRuntimeData(
        client=gateway.client,
        token_manager=AsyncMock(),
        gateways=(coordinator.gateway,),
        coordinators=(coordinator,),
    )
    flow = BoschBuderusOptionsFlow(entry)
    flow.hass = hass
    return flow


async def open_program(flow, number=1):
    first = await flow.async_step_rrc_programs()
    options = first["data_schema"].schema["program"].config["options"]
    key = next(
        item["value"]
        for item in options
        if item["value"].endswith(f"/programs/pg{number}/week")
    )
    return await flow.async_step_rrc_programs({"program": key})


async def test_dialog_creates_a_program_with_a_suggested_name(
    hass, coordinator, gateway
):
    flow = make_flow(hass, coordinator, gateway)
    first = await flow.async_step_rrc_programs()
    options = [
        item["value"]
        for item in first["data_schema"].schema["program"].config["options"]
    ]
    assert "new:1" in options
    form = await flow.async_step_rrc_programs({"program": "new:1"})
    assert form["step_id"] == "rrc_program_new"
    defaults = {str(key): key.default() for key in form["data_schema"].schema}
    assert defaults == {"name": "New schedule", "back": False}
    result = await flow.async_step_rrc_program_new({"name": "a" * 33})
    assert result["step_id"] == "result_rrc_program_created"
    # The stored (shortened) name is reported.
    assert result["description_placeholders"]["name"] == "a" * 32
    assert gateway.write_count("POST") == 1


async def test_dialog_offers_program_actions_only_with_writable_names(hass):
    for writable, offered in ((1, True), (0, False)):
        gateway = ProgramGateway(*resources(writable=writable))
        coordinator = contract_coordinator(hass, gateway, device_type="rrc2")
        flow = make_flow(hass, coordinator, gateway)
        schedule = await open_program(flow)
        actions = schedule["data_schema"].schema["action"].config["options"]
        assert ("delete" in actions) is offered
        assert ("rename" in actions) is offered
        assert ("copy_program" in actions) is offered


async def test_dialog_asks_for_a_day_only_to_edit_or_copy_one(
    hass, coordinator, gateway
):
    flow = make_flow(hass, coordinator, gateway)
    await open_program(flow)
    shown = await flow.async_step_rrc_schedule({"action": "copy"})
    assert shown["step_id"] == "rrc_schedule"
    assert shown["errors"] == {"day": "switch_program_day_required"}
    rename = await flow.async_step_rrc_schedule({"action": "rename"})
    assert rename["step_id"] == "rrc_program_rename"


async def test_dialog_renames_and_reports_the_stored_name(hass, coordinator, gateway):
    flow = make_flow(hass, coordinator, gateway)
    await open_program(flow)
    form = await flow.async_step_rrc_schedule({"action": "rename"})
    assert form["step_id"] == "rrc_program_rename"
    defaults = {str(key): key.default() for key in form["data_schema"].schema}
    assert defaults == {"name": "Programm 1", "back": False}
    same = await flow.async_step_rrc_program_rename({"name": " Programm 1 "})
    assert same["errors"] == {"base": "switch_program_no_changes"}
    result = await flow.async_step_rrc_program_rename({"name": "Wohnen"})
    assert result["step_id"] == "result_rrc_program_renamed"
    assert gateway.write_count("PUT", "/programs/pg1/name") == 1


async def test_dialog_deletes_only_after_the_confirmation(hass, coordinator, gateway):
    flow = make_flow(hass, coordinator, gateway)
    await open_program(flow)
    ask = await flow.async_step_rrc_schedule({"action": "delete"})
    assert ask["step_id"] == "rrc_program_delete"
    # The zones that use it, by their names.
    assert ask["description_placeholders"]["zones"] == "Wohnzimmer"
    refused = await flow.async_step_rrc_program_delete({"confirm": False})
    assert refused["errors"] == {"confirm": "rrc_program_delete_confirm_required"}
    assert gateway.sent == []
    result = await flow.async_step_rrc_program_delete({"confirm": True})
    assert await outcome(hass, result) == "rrc_program_deleted"
    assert [(s.method, s.path) for s in gateway.sent] == [("DELETE", "/programs/pg1")]


async def test_dialog_copy_reports_a_partial_copy(hass, coordinator, gateway):
    flow = make_flow(hass, coordinator, gateway)
    await open_program(flow)
    form = await flow.async_step_rrc_schedule({"action": "copy_program"})
    defaults = {str(key): key.default() for key in form["data_schema"].schema}
    assert defaults == {"name": "Programm 1 2", "back": False}
    gateway.fail_next_write(400, method="PUT")
    result = await flow.async_step_rrc_program_copy({"name": "Kopie"})
    # Not the form again: sending the same copy once more would create a
    # second program.
    assert result["step_id"] == "result_rrc_program_copy_partial"
    assert result["description_placeholders"] == {"name": "Kopie"}
    assert await outcome(hass, result) == "rrc_program_copy_partial"
    again = await flow.async_step_rrc_program_copy({"name": "Kopie"})
    assert again["step_id"] == "rrc_programs"
    assert gateway.write_count("POST") == 1
    assert gateway.write_count("PUT") == 1


async def test_dialog_copy_with_an_open_creation_is_not_sent_again(
    hass, coordinator, gateway
):
    """The creation timed out and the list does not show it yet: perhaps
    created, so the dialog does not offer to send it again."""
    flow = make_flow(hass, coordinator, gateway)
    await open_program(flow)
    await flow.async_step_rrc_schedule({"action": "copy_program"})
    gateway.fail_next_write(TIMEOUT, method="POST")
    result = await flow.async_step_rrc_program_copy({"name": "Kopie"})
    assert await outcome(hass, result) == "rrc_program_copy_partial"
    assert gateway.write_count("POST") == 1
    assert gateway.write_count("PUT") == 0


async def test_the_only_program_needs_a_second_confirmation(hass):
    """S-17: like the app, the only program can be deleted, but only after
    a second confirmation that names the zones left without a program."""
    gateway = ProgramGateway(*resources(count=1))
    coordinator = contract_coordinator(hass, gateway, device_type="rrc2")
    flow = make_flow(hass, coordinator, gateway)
    await open_program(flow)
    ask = await flow.async_step_rrc_schedule({"action": "delete"})
    assert ask["step_id"] == "rrc_program_delete"
    assert ask["errors"] == {}
    last = await flow.async_step_rrc_program_delete({"confirm": True})
    assert last["step_id"] == "rrc_program_delete_last"
    assert last["description_placeholders"]["zones"] == "Wohnzimmer"
    assert gateway.sent == []
    refused = await flow.async_step_rrc_program_delete_last({"confirm": False})
    assert refused["errors"] == {"confirm": "rrc_program_delete_confirm_required"}
    assert gateway.sent == []
    # Without the confirmation the service sends nothing either.
    with pytest.raises(ContractRejected) as unconfirmed:
        await coordinator.async_delete_rrc_program(1)
    assert unconfirmed.value.reason == "rrc_program_last"
    assert gateway.sent == []
    result = await flow.async_step_rrc_program_delete_last({"confirm": True})
    assert await outcome(hass, result) == "rrc_program_deleted"
    assert [(s.method, s.path) for s in gateway.sent] == [("DELETE", "/programs/pg1")]
    assert gateway.write_count("DELETE") == 1


async def test_an_empty_program_list_allows_a_new_program(hass):
    """S-17: a validly read empty list can be filled, like the app."""
    gateway = ProgramGateway(*resources(count=1))
    gateway.state[LIST] = replace(gateway.state[LIST], value=[])
    coordinator = contract_coordinator(hass, gateway, device_type="rrc2")
    assert coordinator.rrc_program_admin_issue() is None
    flow = make_flow(hass, coordinator, gateway)
    form = await flow.async_step_rrc_programs()
    options = [
        option["value"] if isinstance(option, dict) else option
        for option in form["data_schema"].schema["program"].config["options"]
    ]
    assert "new:1" in options
    new = await flow.async_step_rrc_programs({"program": "new:1"})
    assert new["step_id"] == "rrc_program_new"
    result = await flow.async_step_rrc_program_new({"name": "Neu"})
    assert result["step_id"] == "result_rrc_program_created"
    assert gateway.write_count("POST") == 1


async def test_a_program_left_alone_meanwhile_is_not_deleted(
    hass, coordinator, gateway
):
    """The dialog showed two programs; another one was deleted elsewhere
    since: the fresh list decides, nothing is sent."""
    flow = make_flow(hass, coordinator, gateway)
    await open_program(flow)
    ask = await flow.async_step_rrc_schedule({"action": "delete"})
    assert ask["errors"] == {}
    gateway.state[LIST] = replace(
        gateway.state[LIST], value=[{"id": 1, "name": b64("Programm 1")}]
    )
    refused = await flow.async_step_rrc_program_delete({"confirm": True})
    assert refused["errors"] == {"base": "rrc_program_last"}
    assert gateway.sent == []


@pytest.mark.parametrize("action", ["rename", "copy_program", "delete"])
async def test_program_steps_end_when_the_controller_was_reloaded(
    hass, coordinator, gateway, action
):
    """The entry was reloaded while the dialog was open: nothing is sent
    through the old coordinator."""
    flow = make_flow(hass, coordinator, gateway)
    await open_program(flow)
    form = await flow.async_step_rrc_schedule({"action": action})
    other = contract_coordinator(hass, gateway, device_type="rrc2")
    flow._entry.runtime_data = replace(flow._entry.runtime_data, coordinators=(other,))
    step = {
        "rename": flow.async_step_rrc_program_rename,
        "copy_program": flow.async_step_rrc_program_copy,
        "delete": flow.async_step_rrc_program_delete,
    }[action]
    values = {"confirm": True} if action == "delete" else {"name": "Neu"}
    assert form["type"] == "form"
    result = await step(values)
    assert result["type"] == "abort"
    assert result["reason"] == "no_rrc_schedules"
    assert gateway.sent == []


@pytest.mark.parametrize(
    ("status", "key"),
    [(409, "switch_program_rejected"), (412, "write_refused_precondition")],
)
async def test_dialog_names_a_refused_creation(hass, coordinator, gateway, status, key):
    gateway.fail_next_write(status, method="POST")
    flow = make_flow(hass, coordinator, gateway)
    await flow.async_step_rrc_programs({"program": "new:1"})
    result = await flow.async_step_rrc_program_new({"name": "Neu"})
    assert result["errors"] == {"base": key}
    invalid = await flow.async_step_rrc_program_new({"name": " "})
    assert invalid["errors"] == {"base": "rrc_program_name_invalid"}
    assert gateway.write_count("POST") == 1


async def test_diagnostics_name_the_reason_never_a_name(hass):
    gateway = ProgramGateway(*resources(writable=0))
    coordinator = contract_coordinator(hass, gateway, device_type="rrc2")
    assert coordinator.rrc_program_admin_issue() == "name_not_writable"


# The search after a program change (P07.6) -------------------------------------
#
# Real coordinator cycles with the real discovery on a controller tree; a
# command's search is never planned or ended by hand.

COORDINATOR = "custom_components.bosch_buderus_heating.coordinator"


def container(path: str, *children: str):
    return item(path, "refEnum", None, references=[{"id": c} for c in children])


class TreeGateway(ProgramGateway):
    """A controller whose containers the discovery walks; a new program
    appears in them like in the list."""

    def __init__(self, *found):
        super().__init__(*found)
        self.pause_until = 0.0
        self.pause_on_write: float | None = None
        self._containers()

    def _containers(self) -> None:
        listed = [entry["id"] for entry in self._list()]
        for path in [path for path in self.state if path.startswith("/programs/pg")]:
            if path.count("/") == 2:
                del self.state[path]
        self.state["/programs"] = container(
            "/programs", LIST, *(f"/programs/pg{n}" for n in listed)
        )
        for n in listed:
            self.state[f"/programs/pg{n}"] = container(
                f"/programs/pg{n}", f"/programs/pg{n}/name", f"/programs/pg{n}/week"
            )
        self.state["/zones"] = container("/zones", "/zones/zn1", "/zones/zn2")
        for zone in ("/zones/zn1", "/zones/zn2"):
            self.state[zone] = container(
                zone, *(path for path in self.state if path.startswith(zone + "/"))
            )

    def _programs(self, method, path, value):
        super()._programs(method, path, value)
        self._containers()
        if method in ("POST", "DELETE") and self.pause_on_write is not None:
            # Meanwhile another gateway of the account meets the rate limit.
            self.pause_until, self.pause_on_write = self.pause_on_write, None


class _Backoff:
    """The pause of the whole cloud access, on the test clock."""

    def __init__(self, gateway: TreeGateway, clock: _Clock) -> None:
        self._gateway, self._clock = gateway, clock

    @property
    def remaining(self) -> float:
        return max(0.0, self._gateway.pause_until - self._clock.now)


@pytest.fixture
def clock():
    clock = _Clock()
    with (
        patch(f"{COORDINATOR}.monotonic", clock),
        patch(f"{COORDINATOR}.fault_resource_candidates", return_value=()),
    ):
        yield clock


def tree_coordinator(hass, clock, *, count: int = 2):
    gateway = TreeGateway(*resources(count=count))
    gateway.client.backoff = _Backoff(gateway, clock)
    coordinator = contract_coordinator(hass, gateway, device_type="rrc2")
    coordinator._rrc_program_service.sleep = gateway.sleep
    searches: list[float] = []
    discover = coordinator._async_discover_data_once

    async def counted(**kwargs):
        searches.append(clock.now)
        return await discover(**kwargs)

    coordinator._async_discover_data_once = counted
    return coordinator, gateway, searches


async def started(hass, clock, *, count: int = 2):
    """``tree_coordinator`` after its first discovery, as after a start."""
    coordinator, gateway, searches = tree_coordinator(hass, clock, count=count)
    coordinator.resources, coordinator.data = {}, None
    await coordinator.async_refresh()
    assert coordinator.last_update_success and len(searches) == 1
    assert coordinator.rrc_program_admin_issue() is None
    searches.clear()
    return coordinator, gateway, searches


async def cycle(coordinator, clock, seconds: float = 60.0) -> None:
    clock.now += seconds
    coordinator._next_update = dict.fromkeys(coordinator._poll_intervals, 0)
    await coordinator.async_refresh()


def new_name_read(coordinator, identifier: int = 3) -> bool:
    snapshot = (coordinator.data or {}).get(f"/programs/pg{identifier}/name")
    return snapshot is not None and snapshot.available


async def test_a_new_program_is_searched_once_and_managed_again(hass, clock):
    coordinator, _gateway, searches = await started(hass, clock)
    assert await coordinator.async_create_rrc_program(program_name("Neu")) == 3
    # Its name is read only by a search: until then nothing is managed.
    assert coordinator.rrc_program_admin_issue() == "name_missing"
    await cycle(coordinator, clock)
    assert len(searches) == 1 and coordinator.rescan_result == "success"
    assert new_name_read(coordinator)
    assert coordinator.rrc_program_admin_issue() is None
    for _ in range(3):
        await cycle(coordinator, clock)
    assert len(searches) == 1  # no search loop


@pytest.mark.parametrize("refusal", ["limit", "changed"])
async def test_a_command_refused_before_sending_plans_no_search(hass, clock, refusal):
    coordinator, gateway, searches = await started(
        hass, clock, count=MAX_PROGRAMS if refusal == "limit" else 2
    )
    with pytest.raises(ContractRejected):
        if refusal == "limit":
            await coordinator.async_create_rrc_program(program_name("Neu"))
        else:
            await coordinator.async_delete_rrc_program(7)
    assert gateway.sent == []
    assert coordinator.rescan_result is None
    for _ in range(2):
        await cycle(coordinator, clock)
    assert searches == []


async def test_a_pending_creation_plans_no_further_search(hass, clock):
    coordinator, gateway, searches = await started(hass, clock)
    gateway.fail_next_write(TIMEOUT, method="POST")
    with pytest.raises(WriteNotConfirmed):
        await coordinator.async_create_rrc_program(program_name("Neu"))
    # Sent, outcome open: one search reads the list again.
    await cycle(coordinator, clock)
    assert len(searches) == 1
    with pytest.raises(RrcWritePending):
        await coordinator.async_create_rrc_program(program_name("Neu"))
    assert gateway.write_count("POST") == 1
    for _ in range(2):
        await cycle(coordinator, clock)
    assert len(searches) == 1


async def test_a_change_during_a_pause_is_searched_after_it_once(hass, clock):
    """Several commands while the cloud access pauses: one search after the
    pause, and the new program is managed again."""
    coordinator, gateway, searches = await started(hass, clock)
    gateway.pause_on_write = clock.now + 600
    await coordinator.async_delete_rrc_program(2)
    assert coordinator.rescan_state() == "paused"
    assert coordinator.rescan_result is None  # nothing planned in the pause
    await coordinator.async_rename_rrc_program(1, "Programm 1", program_name("Wohnen"))
    assert await coordinator.async_create_rrc_program(program_name("Neu")) == 2
    assert gateway.write_count() == 3
    await cycle(coordinator, clock)  # held back by the pause
    assert searches == [] and not coordinator.last_update_success
    for _ in range(12):
        await cycle(coordinator, clock)
    assert len(searches) == 1
    assert new_name_read(coordinator, 2)
    assert coordinator.rrc_program_admin_issue() is None


async def test_a_change_while_a_search_runs_is_searched_again_after_it(hass, clock):
    """The command waits for the running search, which read the programs
    before it: one more search follows and reads the new one."""
    coordinator, gateway, searches = await started(hass, clock)
    assert coordinator.request_rescan() == "planned"
    bulk = gateway.client.get_resources_bulk.side_effect
    entered, release = asyncio.Event(), asyncio.Event()

    async def held(gateway_id, paths, **kwargs):
        if "/programs" in paths and not release.is_set():
            entered.set()
            await release.wait()
        return await bulk(gateway_id, paths, **kwargs)

    gateway.client.get_resources_bulk.side_effect = held
    running = asyncio.create_task(cycle(coordinator, clock))
    await entered.wait()
    assert coordinator.rescan_result == "running"
    created = asyncio.create_task(
        coordinator.async_create_rrc_program(program_name("Neu"))
    )
    for _ in range(5):
        await asyncio.sleep(0)
    assert gateway.sent == []  # the command waits for the search
    release.set()
    await running
    assert await created == 3
    assert len(searches) == 1 and not new_name_read(coordinator)
    await cycle(coordinator, clock)
    assert len(searches) == 2 and new_name_read(coordinator)
    assert coordinator.rrc_program_admin_issue() is None
    await cycle(coordinator, clock)
    assert len(searches) == 2


async def test_a_discovery_due_only_later_does_not_hold_the_search_back(hass, clock):
    coordinator, _gateway, searches = await started(hass, clock)
    # A failed firmware discovery is tried again in an hour.
    coordinator.firmware.due = clock.now + 3600
    assert coordinator.rescan_state() == "running"
    await coordinator.async_create_rrc_program(program_name("Neu"))
    await cycle(coordinator, clock)
    assert len(searches) == 1 and new_name_read(coordinator)


def unanswered(gateway: TreeGateway, *, search_only: bool = False) -> list[bool]:
    """While the returned flag is set, every read of the gateway times out
    (``search_only``: the reads of a search, the regular ones answer)."""
    down = [False]
    bulk = gateway.client.get_resources_bulk.side_effect
    single = gateway.client.get_resource.side_effect

    async def bulk_read(gateway_id, paths, **kwargs):
        if down[0] and (not search_only or "/programs" in paths):
            raise RequestTimeout("no answer")
        return await bulk(gateway_id, paths, **kwargs)

    async def single_read(gateway_id, path, **kwargs):
        if down[0] and (not search_only or path == "/programs"):
            raise RequestTimeout("no answer")
        return await single(gateway_id, path, **kwargs)

    gateway.client.get_resources_bulk.side_effect = bulk_read
    gateway.client.get_resource.side_effect = single_read
    return down


async def test_a_failed_search_after_a_new_program_is_tried_again(hass, clock):
    """The search a creation asked for fails once: it is not lost, but tried
    again after a wait (no search in every cycle)."""
    coordinator, gateway, searches = await started(hass, clock)
    assert await coordinator.async_create_rrc_program(program_name("Neu")) == 3
    down = unanswered(gateway)
    down[0] = True
    await cycle(coordinator, clock)
    down[0] = False
    assert len(searches) == 1 and coordinator.rescan_result == "failed"
    assert not new_name_read(coordinator)
    for _ in range(4):
        await cycle(coordinator, clock)  # within the first wait of 5 minutes
    assert len(searches) == 1
    await cycle(coordinator, clock)
    assert len(searches) == 2 and coordinator.rescan_result == "success"
    assert new_name_read(coordinator)
    assert coordinator.rrc_program_admin_issue() is None
    for _ in range(6):
        await cycle(coordinator, clock, 600.0)
    assert len(searches) == 2  # no search loop


async def test_failed_searches_wait_longer_each_time(hass, clock):
    coordinator, gateway, searches = await started(hass, clock)
    await coordinator.async_delete_rrc_program(2)
    down = unanswered(gateway, search_only=True)
    down[0] = True
    await cycle(coordinator, clock)
    assert len(searches) == 1
    for _ in range(5):
        await cycle(coordinator, clock)  # 5 minutes after the first failure
    assert len(searches) == 2
    for _ in range(14):
        await cycle(coordinator, clock)  # less than 15 minutes later
    assert len(searches) == 2
    await cycle(coordinator, clock)
    assert len(searches) == 3
    down[0] = False
    for _ in range(61):
        await cycle(coordinator, clock)  # the next wait is an hour
    assert len(searches) == 4 and coordinator.rescan_result == "success"
    assert coordinator.rrc_program_admin_issue() is None
    # A later failure starts the waits from the beginning.
    await coordinator.async_create_rrc_program(program_name("Neu"))
    down[0] = True
    await cycle(coordinator, clock)
    down[0] = False
    assert len(searches) == 5
    for _ in range(5):
        await cycle(coordinator, clock)
    assert len(searches) == 6 and new_name_read(coordinator, 2)


def search_fails(gateway: TreeGateway) -> list[Exception | None]:
    """While the returned slot holds an error, the reads of a search raise it
    (the regular reads answer)."""
    error: list[Exception | None] = [None]
    bulk = gateway.client.get_resources_bulk.side_effect
    single = gateway.client.get_resource.side_effect

    async def bulk_read(gateway_id, paths, **kwargs):
        if error[0] is not None and "/programs" in paths:
            raise error[0]
        return await bulk(gateway_id, paths, **kwargs)

    async def single_read(gateway_id, path, **kwargs):
        if error[0] is not None and path == "/programs":
            raise error[0]
        return await single(gateway_id, path, **kwargs)

    gateway.client.get_resources_bulk.side_effect = bulk_read
    gateway.client.get_resource.side_effect = single_read
    return error


@pytest.mark.parametrize("held", [True, False], ids=["held", "failed"])
async def test_oa_ll_s53_a_program_search_the_gate_holds_back_is_no_failure(
    hass, clock, held: bool
):
    """OA-LL-S53 (RV-OA-LL round 21 point 8, coordinator decision; P1, P7): a
    request gate holds the search a new program asked for back for half an
    hour. No hold counts as a failed search: the search goes on (deferred)
    and, after one search that then fails for real, waits only the first
    step (5 minutes) before the search that reads the new program. The
    counter-check: searches that fail for real in that half hour wait
    longer each time, so the next one is not due within 5 minutes."""
    coordinator, gateway, searches = await started(hass, clock)
    assert await coordinator.async_create_rrc_program(program_name("Neu")) == 3
    error = search_fails(gateway)
    error[0] = HeldBack(HELD_BY_LEVEL) if held else RequestTimeout("no answer")
    for _ in range(30):
        await cycle(coordinator, clock)
    assert coordinator.last_update_success
    if held:
        assert coordinator.rescan_result == "deferred" and len(searches) > 3
        error[0] = RequestTimeout("no answer")
        while coordinator.rescan_result != "failed":
            await cycle(coordinator, clock)
    else:
        assert coordinator.rescan_result == "failed" and len(searches) == 3
    error[0] = None
    asked = len(searches)
    for _ in range(int(RECOVERY_SCHEDULE[0] // 60)):
        await cycle(coordinator, clock)
    assert new_name_read(coordinator) is held
    assert len(searches) == asked + held


async def test_a_search_that_succeeds_ends_the_wait(hass, clock):
    """A search asked for by hand during the wait reads the programs; the
    next command is searched in the next cycle again."""
    coordinator, gateway, searches = await started(hass, clock)
    assert await coordinator.async_create_rrc_program(program_name("Neu")) == 3
    down = unanswered(gateway, search_only=True)
    down[0] = True
    await cycle(coordinator, clock)
    down[0] = False
    assert len(searches) == 1 and not new_name_read(coordinator)
    assert coordinator.request_rescan() == "planned"
    await cycle(coordinator, clock)
    assert len(searches) == 2 and new_name_read(coordinator)
    await coordinator.async_delete_rrc_program(3)
    await cycle(coordinator, clock)
    assert len(searches) == 3
