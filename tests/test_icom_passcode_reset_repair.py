"""R-12: set a new private password on an iCom gateway after a reset.

The repair is offered only while the running access sees the gateway answer
in the reset state. Right before the one request the gateway is checked
again; nothing is sent when it is no longer reset. A read with the new
password confirms it before it is saved. Real HTTP and encryption against a
simulated gateway; expected, untested on a real gateway.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from aiohttp import web
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.bosch_buderus_heating import icom_private_passcode, repairs
from custom_components.bosch_buderus_heating.configuration_management import (
    ConfigurationManagement,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.icom_client import IcomError, IcomProblem
from custom_components.bosch_buderus_heating.icom_crypto import (
    decrypt,
    derive_key,
    reset_key,
)
from custom_components.bosch_buderus_heating.icom_private_passcode import (
    NOT_CONFIRMED,
    NOT_RESET,
    REFUSED,
    SET,
    UNREACHABLE,
    USER_PASSWORD_PATH,
    async_set_private_password,
    issue_id,
    valid_new_password,
)
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from tests.helpers.icom_gateway import SimulatedIcomGateway
from tests.test_icom_source import (
    GATEWAY_PASSWORD,
    PRIVATE_PASSWORD,
    build,
    source,
    state,
    until,
)
from tests.test_icom_source import fast as fast

pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")
NEW = "Neu-Pass 7!"


class ResettableGateway(SimulatedIcomGateway):
    """Takes a new private password only in the reset state."""

    def reset(self) -> None:
        self.key = reset_key(GATEWAY_PASSWORD)

    def set_private(self, private: str) -> None:
        self.key = derive_key(GATEWAY_PASSWORD, private)

    async def _write(self, request: web.Request) -> web.StreamResponse:
        if request.path != USER_PASSWORD_PATH:
            return await super()._write(request)
        body = await request.read()
        if self.key != reset_key(GATEWAY_PASSWORD):
            self.writes.append((request.method, request.path, None))
            return web.Response(status=403)
        value = json.loads(decrypt(self.key, body).rstrip(b"\x00").decode())["value"]
        self.writes.append((request.method, request.path, value))
        if self.write_status is not None:
            return web.Response(status=self.write_status)
        if not self.ignore_writes:
            self.set_private(value)
        # The connection is gone after the accepted request: the reads hang
        # or answer with this status.
        if self.hang_after_write:
            self.hang = True
        if self.status_after_write is not None:
            self.status = self.status_after_write
        if self.hang_writes:
            await self._released.wait()
        return web.Response(status=204)


@pytest.fixture
async def gateway():
    simulated = ResettableGateway(
        gateway_password=GATEWAY_PASSWORD, private_password=PRIVATE_PASSWORD
    )
    await simulated.start()
    yield simulated
    await simulated.stop()


def stored(p) -> dict:
    data = ConfigurationManagement(p.hass, p.entry).current().to_data()
    return data["connections"]["local"]


def issue(p):
    return ir.async_get(p.hass).async_get_issue(
        DOMAIN, issue_id(p.entry.entry_id, "local")
    )


async def reset_access(hass, gateway):
    """A running access whose gateway was reset; the repair is shown."""
    p = build(hass, gateway)
    p.hass = hass
    p.entry.runtime_data = SimpleNamespace(connections=p.runtime)
    p.runtime.start()
    await until(hass, lambda: state(p) and state(p).current_observations)
    gateway.reset()
    await until(
        hass, lambda: state(p).condition is LocalCondition.AUTH_REQUIRED, seconds=15
    )
    assert source(p).private_password_reset is True
    return p


async def open_repair(p):
    found = issue(p)
    assert found is not None and found.is_fixable
    assert found.translation_key == "icom_private_password_reset"
    flow = await repairs.async_create_fix_flow(p.hass, found.issue_id, found.data)
    assert isinstance(flow, repairs.IcomPrivatePasswordRepairFlow)
    flow.hass = p.hass
    flow.handler = DOMAIN
    flow.flow_id = "repair"
    return flow


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        ("abcd", True),
        ("A" * 16, True),
        ("Neu-Pass 7!", True),
        ("abc", False),
        ("A" * 17, False),
        ("Pässwort", False),
        ("tab\there", False),
        (None, False),
    ],
)
def test_the_rules_of_a_new_private_passcode(value, valid) -> None:
    assert valid_new_password(value) is valid


async def test_a_reset_gateway_gets_its_new_passcode(hass, gateway, fast) -> None:
    p = await reset_access(hass, gateway)
    try:
        flow = await open_repair(p)
        form = await flow.async_step_init()
        assert form["step_id"] == "password"
        assert not gateway.writes
        mismatch = await flow.async_step_password(
            {"new_password": NEW, "repeat_password": NEW + "x"}
        )
        assert mismatch["errors"] == {"repeat_password": "icom_password_mismatch"}
        short = await flow.async_step_password(
            {"new_password": "abc", "repeat_password": "abc"}
        )
        assert short["errors"] == {"new_password": "icom_password_invalid"}
        assert not gateway.writes
        done = await flow.async_step_password(
            {"new_password": NEW, "repeat_password": NEW}
        )
        assert done["type"] == "create_entry"
        # One PUT, encrypted with the key of the reset state.
        assert gateway.writes == [("PUT", USER_PASSWORD_PATH, NEW)]
        assert gateway.key == derive_key(GATEWAY_PASSWORD, NEW)
        saved = stored(p)
        assert saved["credentials"]["private_password"] == NEW
        assert saved["icom_access"]["private_password_variant"] == "exact"
        assert issue(p) is None
    finally:
        await p.runtime.close()


async def test_nothing_is_sent_when_the_gateway_is_no_longer_reset(
    hass, gateway, fast
) -> None:
    p = await reset_access(hass, gateway)
    try:
        flow = await open_repair(p)
        await flow.async_step_init()
        # The password was set elsewhere meanwhile (for example in an app).
        gateway.set_private("set-elsewhere")
        result = await flow.async_step_password(
            {"new_password": NEW, "repeat_password": NEW}
        )
        assert result == {**result, "type": "abort", "reason": NOT_RESET}
        assert not gateway.writes
        assert stored(p)["credentials"]["private_password"] == PRIVATE_PASSWORD
    finally:
        await p.runtime.close()


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        pytest.param(
            lambda gateway: setattr(gateway, "write_status", 403),
            REFUSED,
            id="status_403-refused",
        ),
        pytest.param(
            lambda gateway: setattr(gateway, "ignore_writes", True),
            NOT_CONFIRMED,
            id="ignored_write-not_confirmed",
        ),
        pytest.param(
            lambda gateway: setattr(gateway, "write_status", 500),
            NOT_CONFIRMED,
            id="status_500-not_confirmed",
        ),
    ],
)
async def test_an_unconfirmed_passcode_is_never_saved_or_sent_again(
    hass, gateway, fast, setup, reason
) -> None:
    p = await reset_access(hass, gateway)
    try:
        flow = await open_repair(p)
        await flow.async_step_init()
        setup(gateway)
        result = await flow.async_step_password(
            {"new_password": NEW, "repeat_password": NEW}
        )
        assert result == {**result, "type": "abort", "reason": reason}
        assert len(gateway.writes) == 1  # never repeated
        assert stored(p)["credentials"]["private_password"] == PRIVATE_PASSWORD
    finally:
        await p.runtime.close()


@pytest.mark.parametrize(
    "gone",
    [
        lambda gateway: setattr(gateway, "hang_after_write", True),
        lambda gateway: setattr(gateway, "status_after_write", 503),
    ],
    ids=["no answer", "busy"],
)
async def test_an_accepted_passcode_without_a_confirming_read_is_not_saved(
    hass, gateway, fast, monkeypatch, gone
) -> None:
    """The gateway takes the request, but the read with the new password
    gets no answer: not confirmed, nothing saved, the repair stays open."""
    saved: list[tuple] = []
    monkeypatch.setattr(
        ConfigurationManagement,
        "update_icom_private_password",
        lambda self, *args: saved.append(args),
    )
    p = await reset_access(hass, gateway)
    try:
        flow = await open_repair(p)
        await flow.async_step_init()
        gone(gateway)
        result = await flow.async_step_password(
            {"new_password": NEW, "repeat_password": NEW}
        )
        assert result == {**result, "type": "abort", "reason": NOT_CONFIRMED}
        # The gateway took it, but nothing confirmed it.
        assert gateway.writes == [("PUT", USER_PASSWORD_PATH, NEW)]
        assert gateway.key == derive_key(GATEWAY_PASSWORD, NEW)
        assert saved == []
        assert stored(p)["credentials"]["private_password"] == PRIVATE_PASSWORD
        assert issue(p) is not None
    finally:
        gateway._released.set()
        await p.runtime.close()


async def test_a_write_without_an_answer_is_confirmed_by_reading(
    hass, gateway, fast
) -> None:
    p = await reset_access(hass, gateway)
    try:
        gateway.hang_writes = True
        access = source(p).access
        outcome = await async_set_private_password(
            async_get_clientsession(hass), access, NEW
        )
        assert outcome == SET
        assert len(gateway.writes) == 1
    finally:
        gateway._released.set()
        await p.runtime.close()


async def test_an_unreachable_gateway_changes_nothing(hass, gateway, fast) -> None:
    p = await reset_access(hass, gateway)
    try:
        flow = await open_repair(p)
        await flow.async_step_init()
        await gateway.stop()
        result = await flow.async_step_password(
            {"new_password": NEW, "repeat_password": NEW}
        )
        assert result == {**result, "type": "abort", "reason": UNREACHABLE}
        assert not gateway.writes
        assert stored(p)["credentials"]["private_password"] == PRIVATE_PASSWORD
    finally:
        await p.runtime.close()


async def test_without_the_reset_state_the_repair_ends(hass, gateway, fast) -> None:
    p = await reset_access(hass, gateway)
    try:
        flow = await open_repair(p)
        source(p)._reset_seen = False
        result = await flow.async_step_init()
        assert result == {**result, "type": "abort", "reason": NOT_RESET}
        assert not gateway.writes
        assert issue(p) is None
    finally:
        await p.runtime.close()


async def test_a_set_passcode_is_never_changed(hass, gateway, fast) -> None:
    p = await reset_access(hass, gateway)
    try:
        gateway.set_private(PRIVATE_PASSWORD)
        outcome = await async_set_private_password(
            async_get_clientsession(hass), source(p).access, NEW
        )
        assert outcome == NOT_RESET
        assert not gateway.writes
        with pytest.raises(ValueError):
            await async_set_private_password(
                async_get_clientsession(hass), source(p).access, "abc"
            )
    finally:
        await p.runtime.close()


async def test_the_repair_goes_with_the_access(hass, gateway, fast) -> None:
    p = await reset_access(hass, gateway)
    assert issue(p) is not None
    await p.runtime.close()
    assert issue(p) is None


async def test_a_wrong_passcode_shows_no_repair(hass, gateway, fast) -> None:
    p = build(hass, gateway, password="wrong-one")
    p.hass = hass
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: state(p) and state(p).condition is LocalCondition.AUTH_REQUIRED,
        )
        assert issue(p) is None
    finally:
        await p.runtime.close()


async def test_only_its_own_issue_opens_the_repair(hass, gateway, fast) -> None:
    p = build(hass, gateway)
    entry_id = p.entry.entry_id
    good = {"entry_id": entry_id, "connection_id": "local"}
    for wrong, data in (
        (issue_id(entry_id, "other"), good),
        (issue_id(entry_id, "local"), {**good, "binding_id": "local"}),
        (issue_id(entry_id, "local"), {"entry_id": entry_id}),
    ):
        flow = await repairs.async_create_fix_flow(hass, wrong, data)
        assert isinstance(flow, repairs.InvalidRepairFlow)
    flow = await repairs.async_create_fix_flow(hass, issue_id(entry_id, "local"), good)
    assert isinstance(flow, repairs.IcomPrivatePasswordRepairFlow)


class _Answers:
    """A client that answers each read with the next outcome."""

    def __init__(self, *outcomes: IcomError | None) -> None:
        self.outcomes = list(outcomes)
        self.reads: list[str] = []

    async def get(self, path: str, *, first: bool = False) -> None:
        assert first  # before the reads that wait
        self.reads.append(path)
        outcome = self.outcomes.pop(0)
        if outcome is not None:
            raise outcome


@pytest.mark.parametrize(
    ("outcomes", "fits", "reads"),
    [
        ((None,), True, 1),
        ((IcomError(IcomProblem.UNUSABLE, 200),), True, 1),
        ((IcomError(IcomProblem.UNDECRYPTABLE, 200),), False, 1),
        ((IcomError(IcomProblem.NOT_FOUND, 404), None), True, 2),
        ((IcomError(IcomProblem.FORBIDDEN, 403),) * 3, None, 3),
        ((IcomError(IcomProblem.TIMEOUT),), None, 1),
    ],
)
async def test_which_answer_decides_the_key(outcomes, fits, reads) -> None:
    client = _Answers(*outcomes)
    assert await icom_private_passcode._key_fits(client) is fits  # type: ignore[arg-type]
    assert len(client.reads) == reads


async def test_a_request_that_never_left_changes_nothing(monkeypatch) -> None:
    sent: list[str] = []

    class _Client:
        def __init__(self, session, host, key, *, port) -> None:
            self.key = key

        async def get(self, path, *, first=False):
            if self.key != reset_key(GATEWAY_PASSWORD):
                raise IcomError(IcomProblem.UNDECRYPTABLE, 200)

        async def write(self, path, value, *, method):
            sent.append(method)
            raise IcomError(IcomProblem.CONNECT, sent=False)

    monkeypatch.setattr(icom_private_passcode, "IcomClient", _Client)
    access = SimpleNamespace(
        host="127.0.0.1", port=80, gateway_password=GATEWAY_PASSWORD
    )
    outcome = await async_set_private_password(None, access, NEW)  # type: ignore[arg-type]
    assert outcome == UNREACHABLE
    assert sent == ["PUT"]


async def test_without_a_running_access_or_entry_the_repair_ends(
    hass, gateway, fast
) -> None:
    p = build(hass, gateway)
    flow = repairs.IcomPrivatePasswordRepairFlow(
        p.entry.entry_id, issue_id(p.entry.entry_id, "local"), "local"
    )
    flow.hass = hass
    result = await flow.async_step_init()
    assert result == {**result, "type": "abort", "reason": NOT_RESET}
    gone = repairs.IcomPrivatePasswordRepairFlow("missing", "x", "local")
    gone.hass = hass
    result = await gone.async_step_init()
    assert result == {**result, "type": "abort", "reason": "entry_not_found"}
    assert not gateway.writes
