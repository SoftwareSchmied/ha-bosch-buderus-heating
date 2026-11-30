"""A repair note when the device at an iCom gateway's address keeps refusing.

The running access checks its gateway at the start, hourly and after every
pause. A check the device at the address refuses (an HTTP error such as 400
or 410, by the rule of the setup) pauses the access and is tried again, as
before; three such checks in a row show a repair note that names the
address and points to Change iCom access data. Any other end of a check
starts the count again; the note goes once the gateway is recognised, when
the entry is unloaded or removed, and when the access gets new data. Real
cycles against a simulated gateway (real HTTP and encryption).
"""

import pytest
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating import icom_setup, icom_source
from custom_components.bosch_buderus_heating.connection_runtime import ConnectionPhase
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.icom_identity import PROOF_PATHS
from custom_components.bosch_buderus_heating.icom_plan import UUID_PATH
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from tests.helpers.icom_gateway import SimulatedIcomGateway
from tests.helpers.options_menu import outcome
from tests.test_icom_local_only import loopback, open_form
from tests.test_icom_local_only_access_data import access_form, open_access_data
from tests.test_icom_source import (
    GATEWAY_PASSWORD,
    PRIVATE_PASSWORD,
    build,
    fast,
    gateway,
    source,
    state,
    until,
)

__all__ = ("fast", "gateway", "loopback")
pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")
NOTE = "icom_address_refused"


class _IdAnswers:
    """The answers of the gateway's ID path, one per request; the last one
    stays. An int is a status, b"" an empty answer, None the gateway's own."""

    def __init__(self, answers):
        self.answers = list(answers)

    def next(self):
        return self.answers[0]

    def take(self):
        return self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]

    def hold(self, answer):
        self.answers = [answer]


class _Statuses(dict):
    def __init__(self, script):
        super().__init__()
        self.script = script

    def __contains__(self, path):
        if path != UUID_PATH:
            return super().__contains__(path)
        answer = self.script.next()
        if answer is None:
            self.script.take()  # the gateway's own answer
        return isinstance(answer, int)

    def __getitem__(self, path):
        return self.script.take() if path == UUID_PATH else super().__getitem__(path)


class _Bodies(dict):
    def __init__(self, script):
        super().__init__()
        self.script = script

    def __contains__(self, path):
        if path != UUID_PATH:
            return super().__contains__(path)
        return isinstance(self.script.next(), bytes)

    def __getitem__(self, path):
        return self.script.take() if path == UUID_PATH else super().__getitem__(path)


def answer_id_path(gateway, *answers):
    """The gateway answers its ID path as scripted, every other path as before."""
    script = _IdAnswers(answers)
    statuses, bodies = _Statuses(script), _Bodies(script)
    statuses.update(gateway.path_status)
    bodies.update(gateway.path_raw)
    gateway.path_status, gateway.path_raw = statuses, bodies
    return script


def notes(hass):
    return [
        key
        for domain, key in ir.async_get(hass).issues
        if domain == DOMAIN and key.startswith(NOTE)
    ]


def note_id(entry_id, connection_id):
    """One note per entry and iCom access; it names neither."""
    return f"{NOTE}_{entry_id}_{connection_id}"


def note(hass, p):
    identifier = note_id(p.entry.entry_id, "local")
    return ir.async_get(hass).async_get_issue(DOMAIN, identifier)


async def ready(hass, gateway, monkeypatch):
    """A running access of a system with a cloud, checked every 0.2 s."""
    p = build(hass, gateway)
    p.runtime.start()
    await until(
        hass,
        lambda: state(p) is not None and state(p).condition is LocalCondition.READY,
    )
    monkeypatch.setattr(icom_source, "IDENTITY_PERIOD", 0.2)
    return p


async def checks_done(hass, p, gateway, count):
    """Wait until the given check of the ID path ended in a pause."""
    await until(
        hass,
        lambda: (
            gateway.count(UUID_PATH) >= count and source(p).pause_reason is not None
        ),
        seconds=15,
    )
    assert gateway.count(UUID_PATH) == count


# ------------------------------------------------------------- with a cloud


async def test_the_third_refusal_in_a_row_shows_one_note_until_recognised(
    hass, gateway, fast, monkeypatch
):
    p = await ready(hass, gateway, monkeypatch)
    try:
        cloud = p.runtime.connection_driver(p.cloud)
        base = gateway.count(UUID_PATH)
        script = answer_id_path(gateway, 400)
        # Two refusals pause the access and try again; no note yet.
        await checks_done(hass, p, gateway, base + 2)
        assert source(p).pause_reason == "identity_unavailable"
        assert note(hass, p) is None
        await until(hass, lambda: note(hass, p) is not None, seconds=15)
        assert gateway.count(UUID_PATH) == base + 3
        issue = note(hass, p)
        assert issue.translation_key == NOTE
        assert issue.severity is ir.IssueSeverity.WARNING
        # Only a hint: Change iCom access data is the way, nothing to repair
        # here, and nothing kept over a restart of Home Assistant.
        assert not issue.is_fixable and not issue.is_persistent
        address = f"127.0.0.1:{gateway.port}"
        assert issue.translation_placeholders == {"address": address}
        assert issue.data == {"entry_id": p.entry.entry_id, "connection_id": "local"}
        text = str(issue.translation_placeholders) + str(issue.data)
        for secret in (GATEWAY_PASSWORD, PRIVATE_PASSWORD, "000123"):
            assert secret not in text
        # Further refusals keep the one note; the access goes on pausing.
        await checks_done(hass, p, gateway, base + 5)
        assert notes(hass) == [issue.issue_id]
        assert source(p).pause_reason == "identity_unavailable"
        # The cloud reads on, untouched.
        assert p.runtime.connection_phase(p.cloud) is ConnectionPhase.READY
        assert p.runtime.connection_driver(p.cloud) is cloud and cloud.closed == 0
        # The gateway answers again: recognised, the note goes.
        script.hold(None)
        await until(hass, lambda: note(hass, p) is None, seconds=15)
        await until(hass, lambda: state(p).condition is LocalCondition.READY)
        assert state(p).identity_confirmed and notes(hass) == []
    finally:
        await p.runtime.close()


@pytest.mark.parametrize(
    "other",
    [
        # Busy: a request timeout, a server error, an overload answer, an
        # empty answer.
        408,
        500,
        429,
        b"",
        # The ID path is missing: another answer recognises the gateway.
        404,
    ],
)
async def test_any_other_end_of_a_check_starts_the_count_again(
    hass, gateway, fast, monkeypatch, other
):
    p = await ready(hass, gateway, monkeypatch)
    try:
        base = gateway.count(UUID_PATH)
        answer_id_path(gateway, 400, 400, other, 400, 400, 400)
        await checks_done(hass, p, gateway, base + 5)
        assert note(hass, p) is None
        await until(hass, lambda: note(hass, p) is not None, seconds=15)
        assert gateway.count(UUID_PATH) == base + 6
    finally:
        await p.runtime.close()


async def test_refused_paths_of_a_gateway_without_its_id_path_count_too(
    hass, gateway, fast, monkeypatch
):
    p = await ready(hass, gateway, monkeypatch)
    try:
        gateway.path_status[UUID_PATH] = 404
        for path in PROOF_PATHS:
            gateway.path_status[path] = 410
        await until(hass, lambda: note(hass, p) is not None, seconds=20)
        assert source(p).diagnostics()["identity_check"]["answer_decrypted"] is False
    finally:
        await p.runtime.close()


async def test_a_busy_path_of_the_check_outweighs_refused_ones(
    hass, gateway, fast, monkeypatch
):
    p = await ready(hass, gateway, monkeypatch)
    try:
        gateway.path_status[UUID_PATH] = 404
        for path, status in zip(PROOF_PATHS, (400, 500, 400), strict=True):
            gateway.path_status[path] = status
        base = gateway.count(PROOF_PATHS[2])
        await until(hass, lambda: gateway.count(PROOF_PATHS[2]) >= base + 4, seconds=20)
        assert source(p).pause_reason in (None, "identity_unavailable")
        assert notes(hass) == []
    finally:
        await p.runtime.close()


# -------------------------------------------------------- without a cloud


async def a_running_system_without_a_cloud(hass):
    form = await open_form(hass)
    result = await hass.config_entries.flow.async_configure(
        form["flow_id"],
        {
            "host": "127.0.0.1",
            "gateway_id": "000123",
            "gateway_password": GATEWAY_PASSWORD,
            "private_password": PRIVATE_PASSWORD,
        },
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    ((binding, _),) = entry.data["bindings"].items()

    def local_state():
        runtime = getattr(entry, "runtime_data", None)
        return runtime.connections.local_state(binding) if runtime else None

    await until(
        hass,
        lambda: (
            (current := local_state()) is not None
            and current.condition is LocalCondition.READY
        ),
        seconds=20,
    )
    (connection_id,) = entry.data["connections"]
    return entry, local_state, note_id(entry.entry_id, connection_id)


async def test_unloading_takes_the_note_and_a_new_start_decides_again(
    hass, gateway, loopback, fast, monkeypatch
):
    entry, local_state, identifier = await a_running_system_without_a_cloud(hass)
    registry = ir.async_get(hass)
    monkeypatch.setattr(icom_source, "IDENTITY_PERIOD", 0.2)
    gateway.path_status[UUID_PATH] = 400
    await until(hass, lambda: registry.async_get_issue(DOMAIN, identifier), seconds=20)
    assert await hass.config_entries.async_unload(entry.entry_id)
    assert registry.async_get_issue(DOMAIN, identifier) is None
    # Started again, as after a restart: the checks decide anew.
    assert await hass.config_entries.async_setup(entry.entry_id)
    await until(hass, lambda: local_state() is not None, seconds=20)
    assert registry.async_get_issue(DOMAIN, identifier) is None
    await until(hass, lambda: registry.async_get_issue(DOMAIN, identifier), seconds=20)
    # Removing the entry removes its note.
    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()
    assert registry.async_get_issue(DOMAIN, identifier) is None


async def test_new_access_data_take_the_note_away(
    hass, gateway, loopback, fast, monkeypatch
):
    entry, local_state, identifier = await a_running_system_without_a_cloud(hass)
    registry = ir.async_get(hass)
    monkeypatch.setattr(icom_source, "IDENTITY_PERIOD", 0.2)
    gateway.path_status[UUID_PATH] = 400
    await until(hass, lambda: registry.async_get_issue(DOMAIN, identifier), seconds=20)
    # The gateway answers at another address now; the old one keeps refusing.
    moved = SimulatedIcomGateway(
        gateway_password=GATEWAY_PASSWORD, private_password=PRIVATE_PASSWORD
    )
    await moved.start()
    try:
        # The dialog's check is answered; then the gateway is busy, so the
        # new access is not recognised yet and takes no note away by itself.
        moved.fail_after = 1
        monkeypatch.setattr(icom_setup, "SETUP_PORT", moved.port)
        manager, result = await open_access_data(hass, entry)
        done = await manager.async_configure(
            result["flow_id"], access_form(private_password=PRIVATE_PASSWORD)
        )
        assert await outcome(hass, done) == "icom_local_only_connected"
        # The access with the old data ends and takes its note along.
        await until(hass, lambda: registry.async_get_issue(DOMAIN, identifier) is None)
        await until(hass, lambda: moved.count(UUID_PATH) >= 2, seconds=20)
        current = local_state()
        assert current is None or not current.identity_confirmed
        assert registry.async_get_issue(DOMAIN, identifier) is None
        await hass.config_entries.async_unload(entry.entry_id)
    finally:
        await moved.stop()
