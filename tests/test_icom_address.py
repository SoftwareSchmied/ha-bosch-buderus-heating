"""P16.3: find an iCom gateway in the home network and follow a new address.

Real HTTP and encryption against simulated gateways; only the announcements
of the home network are given by the test. A device counts only when its
answer decrypts with the passwords; a running access offers a found address
as a repair and never changes it by itself.
"""

import json
from pathlib import Path

import pytest
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating import icom_address, icom_setup
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.icom_access import load_icom_access
from custom_components.bosch_buderus_heating.icom_address import (
    Candidate,
    issue_id,
    masked,
    setup_search,
)
from custom_components.bosch_buderus_heating.icom_crypto import derive_key
from custom_components.bosch_buderus_heating.icom_identity import PROOF_PATHS
from custom_components.bosch_buderus_heating.icom_plan import UUID_PATH
from custom_components.bosch_buderus_heating.icom_setup import IcomSetupError
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from tests.helpers.icom_gateway import SimulatedIcomGateway
from tests.test_icom_local_only import loopback, open_form, submit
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
from tests.test_local_flow import supported as supported

__all__ = ("fast", "gateway", "loopback")
pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")
MANIFEST = (
    Path(__file__).parents[1] / "custom_components/bosch_buderus_heating/manifest.json"
)


@pytest.fixture
async def foreign():
    """Another web device: an iCom gateway with other passwords."""
    other = SimulatedIcomGateway(
        gateway_password="zzzz-zzzz-zzzz-zzzz", private_password="other-secret"
    )
    await other.start()
    yield other
    await other.stop()


@pytest.fixture
def network(monkeypatch):
    """The announcements of the home network (address, port, name)."""
    announced: list[Candidate] = []
    calls: list[int] = []

    async def browse(hass, seconds=0.0, *, until=None):
        calls.append(1)
        return list(announced)

    monkeypatch.setattr(icom_address, "browse_http", browse)
    monkeypatch.setattr(icom_setup, "normalize_icom_host", lambda value: str(value))
    return announced, calls


# ------------------------------------------------------------------- setup


async def test_only_the_gateway_whose_answer_decrypts_is_taken(
    hass, gateway, foreign, network
):
    announced, _ = network
    announced += [
        Candidate("127.0.0.1", foreign.port, "printer-01._http._tcp.local."),
        Candidate("127.0.0.1", gateway.port, "Gateway-7a._http._tcp.local."),
    ]
    found = await setup_search(hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD)
    assert found.port == gateway.port
    # The other device got one request without any data, nothing else.
    assert foreign.requests == [UUID_PATH] and foreign.writes == []
    for headers in foreign.headers_seen:
        assert PRIVATE_PASSWORD not in json.dumps(headers)
    diagnostics = icom_address.diagnostics(hass)
    assert diagnostics["hits"] == 1 and diagnostics["checked"] == 2
    # Only the form of the found gateway's name, never the name itself.
    assert diagnostics["found_name"] == masked("Gateway-7a")
    assert "Gateway" not in json.dumps(diagnostics)
    assert "printer" not in json.dumps(diagnostics)


async def test_no_gateway_or_several_are_named(hass, gateway, foreign, network):
    announced, _ = network
    announced.append(Candidate("127.0.0.1", foreign.port, "x"))
    with pytest.raises(IcomSetupError, match="p16_icom_not_found"):
        await setup_search(hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD)
    second = SimulatedIcomGateway(
        gateway_password=GATEWAY_PASSWORD, private_password=PRIVATE_PASSWORD
    )
    await second.start()
    announced[:] = [
        Candidate("127.0.0.1", gateway.port, "a"),
        Candidate("127.0.0.1", second.port, "b"),
    ]
    with pytest.raises(IcomSetupError, match="p16_icom_several_found") as raised:
        await setup_search(hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD)
    await second.stop()
    assert raised.value.found == f"127.0.0.1:{gateway.port}, 127.0.0.1:{second.port}"


async def test_a_gateway_with_another_own_id_is_not_taken(hass, gateway, network):
    announced, _ = network
    announced.append(Candidate("127.0.0.1", gateway.port, "a"))
    with pytest.raises(IcomSetupError, match="p16_icom_not_found"):
        await setup_search(hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD, expected="999999")
    found = await setup_search(
        hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD, expected="000123"
    )
    assert found.host == "127.0.0.1"


async def test_the_dialog_without_an_address_searches_and_saves_the_found_one(
    hass, gateway, network
):
    announced, calls = network
    announced.append(Candidate("127.0.0.1", gateway.port, "a"))
    result = await submit(hass, await open_form(hass), host="")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    connection = next(iter(result["result"].data["connections"].values()))
    access = load_icom_access(connection)
    assert (access.host, access.port) == ("127.0.0.1", gateway.port)
    assert calls == [1]


async def test_an_entered_address_is_never_searched(
    hass, gateway, network, monkeypatch
):
    _, calls = network
    monkeypatch.setattr(icom_setup, "SETUP_PORT", gateway.port)
    result = await submit(hass, await open_form(hass), host="127.0.0.1")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert calls == []


async def test_the_access_dialog_of_a_cloud_system_searches_without_an_address(
    hass, supported, gateway, foreign, network
):
    from tests.helpers.options_menu import outcome
    from tests.test_icom_setup import open_icom, registered

    announced, calls = network
    announced += [
        Candidate("127.0.0.1", foreign.port, "x"),
        Candidate("127.0.0.1", gateway.port, "y"),
    ]
    entry, management, _cloud, _target = registered(hass)
    manager, result = await open_icom(hass, entry)
    done = await manager.async_configure(
        result["flow_id"],
        {
            "host": "",
            "gateway_password": GATEWAY_PASSWORD,
            "private_password": PRIVATE_PASSWORD,
        },
    )
    assert await outcome(hass, done) == "icom_connected"
    access = next(
        load_icom_access(item.to_data())
        for item in management.current().connections.values()
        if "icom_access" in item.to_data()
    )
    assert (access.host, access.port) == ("127.0.0.1", gateway.port)
    assert calls == [1]


async def test_the_repair_saves_the_address_only_after_confirmation(
    hass, gateway, network
):
    from custom_components.bosch_buderus_heating.repairs import (
        IcomAddressRepairFlow,
    )

    p = build(hass, gateway)
    identifier = issue_id(p.entry.entry_id, "local")
    flow = IcomAddressRepairFlow(identifier)
    flow.hass = hass
    expired = await flow.async_step_init()
    assert expired["reason"] == "p16_icom_address_expired"
    icom_address._state(hass).offers[identifier] = (
        p.entry.entry_id,
        "local",
        "127.0.0.1",
        gateway.port,
    )
    form = await flow.async_step_init()
    assert form["step_id"] == "confirm"
    again = await flow.async_step_confirm({"confirm": False})
    assert again["errors"] == {"base": "confirmation_required"}
    assert icom_address.offered(hass, identifier) is not None
    done = await flow.async_step_confirm({"confirm": True})
    assert done["type"] is FlowResultType.CREATE_ENTRY


def test_the_checks_of_a_running_access_are_bounded(hass):
    state = icom_address._state(hass)
    assert state.admit("a", 0.0)
    assert not state.admit("a", 100.0)  # the same address within five minutes
    assert state.admit("a", 301.0)
    for number in range(6):
        assert state.admit(f"h{number}", 302.0)
    assert not state.admit("other", 303.0)  # eight in ten minutes
    assert state.admit("other", 700.0)


async def test_the_search_never_starts_an_mdns_of_its_own(hass, monkeypatch):
    from homeassistant.components import zeroconf

    from custom_components.bosch_buderus_heating.icom_address import browse_http

    async def started(*_args):
        raise AssertionError("no mDNS of its own")

    monkeypatch.setattr(zeroconf, "async_get_async_instance", started)
    assert "zeroconf" not in hass.config.components
    assert await browse_http(hass) == []
    assert "zeroconf" not in hass.config.components


@pytest.fixture
def broken_mdns(hass, monkeypatch):
    """Home Assistant's mDNS is loaded, but fails when it is asked."""
    from homeassistant.components import zeroconf

    async def failing(*_args):
        raise OSError("mdns")

    monkeypatch.setattr(zeroconf, "async_get_async_instance", failing)
    hass.config.components.add("zeroconf")


@pytest.mark.usefixtures("broken_mdns")
async def test_a_failing_mdns_ends_the_search_with_its_own_message(hass, loopback):
    assert await icom_address.browse_http(hass, seconds=0.0) == []
    result = await submit(hass, await open_form(hass), host="")
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "p16_icom_not_found"}


async def test_a_name_that_cannot_be_resolved_is_left_out(hass, monkeypatch):
    import zeroconf.asyncio as zeroconf_asyncio
    from homeassistant.components import zeroconf
    from zeroconf import ServiceStateChange

    class Instance:
        zeroconf = object()

    async def instance(_hass):
        return Instance()

    class Browser:
        def __init__(self, zc, service_type, handlers):
            for name in ("broken._http._tcp.local.", "good._http._tcp.local."):
                handlers[0](
                    zeroconf=zc,
                    service_type=service_type,
                    name=name,
                    state_change=ServiceStateChange.Added,
                )

        async def async_cancel(self):
            return None

    class Info:
        def __init__(self, service_type, name):
            self.name, self.port = name, 8080

        async def async_request(self, *_args):
            if self.name.startswith("broken"):
                raise OSError("no answer")
            return True

        def parsed_addresses(self):
            # X90: a loopback or public address is never contacted; the
            # first home network address of the device is taken.
            return ["127.0.0.1", "192.0.2.10", "192.168.1.10", "10.0.0.7"]

    monkeypatch.setattr(zeroconf, "async_get_async_instance", instance)
    monkeypatch.setattr(zeroconf_asyncio, "AsyncServiceBrowser", Browser)
    monkeypatch.setattr(zeroconf_asyncio, "AsyncServiceInfo", Info)
    hass.config.components.add("zeroconf")
    found = await icom_address.browse_http(hass, seconds=0.0)
    assert found == [Candidate("192.168.1.10", 8080, "good._http._tcp.local.")]
    # Resolving the names ends at its time limit.
    monkeypatch.setattr(icom_address, "RESOLVE_SECONDS", 0.0)
    assert await icom_address.browse_http(hass, seconds=0.0) == []


async def test_a_long_search_ends_at_its_time_limit(
    hass, gateway, fast, network, monkeypatch
):
    announced, _calls = network
    # Ten announced devices that never answer.
    gateway.hang = True
    announced += [Candidate("127.0.0.1", gateway.port, str(n)) for n in range(10)]
    monkeypatch.setattr(icom_address, "SEARCH_SECONDS", 0.5)
    with pytest.raises(IcomSetupError, match="p16_icom_not_found"):
        await setup_search(hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD)
    assert 1 <= icom_address.diagnostics(hass)["checked"] < 10


def test_web_devices_never_start_a_setup():
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    assert "_http._tcp.local." not in json.dumps(manifest.get("zeroconf", []))


# ------------------------------------------------------- follow an address


async def test_a_reachable_gateway_is_never_searched(hass, gateway, fast, network):
    _, calls = network
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: state(p) is not None and state(p).condition is LocalCondition.READY,
        )
        await until(hass, lambda: len(gateway.requests) > 20)
        assert calls == []
    finally:
        await p.runtime.close()


async def test_a_moved_gateway_is_offered_and_withdrawn_when_it_answers_again(
    hass, gateway, fast, network
):
    announced, _calls = network
    moved = SimulatedIcomGateway(
        gateway_password=GATEWAY_PASSWORD, private_password=PRIVATE_PASSWORD
    )
    await moved.start()
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: state(p) is not None and state(p).condition is LocalCondition.READY,
        )
        identifier = issue_id(p.entry.entry_id, "local")
        registry = ir.async_get(hass)
        # The same gateway now answers at another address only.
        announced += [
            Candidate("127.0.0.1", gateway.port, "old"),
            Candidate("127.0.0.1", moved.port, "new"),
        ]
        gateway.hang = True
        await until(hass, lambda: registry.async_get_issue(DOMAIN, identifier))
        issue = registry.async_get_issue(DOMAIN, identifier)
        assert issue.is_fixable and issue.translation_key == "p16_icom_address_moved"
        assert issue.translation_placeholders == {"address": f"127.0.0.1:{moved.port}"}
        # Its own address is never asked by the search; nothing is changed
        # until the owner confirms.
        assert source(p).access.port == gateway.port
        assert moved.requests == [UUID_PATH]
        # The gateway answers at its address again: the note goes.
        gateway.hang = False
        await until(hass, lambda: not registry.async_get_issue(DOMAIN, identifier))
        assert icom_address.offered(hass, identifier) is None
    finally:
        await p.runtime.close()
        await moved.stop()


async def test_a_confirmed_address_is_proved_again_and_saved(
    hass, gateway, foreign, network
):
    p = build(hass, gateway)
    identifier = issue_id(p.entry.entry_id, "local")
    offers = icom_address._state(hass).offers
    # A device that does not decrypt is never saved.
    offers[identifier] = (p.entry.entry_id, "local", "127.0.0.1", foreign.port)
    assert await icom_address.apply(hass, identifier) == "p16_icom_address_not_proved"
    record = p.runtime.management.current().connections["local"].to_data()
    assert load_icom_access(record).port == gateway.port
    offers[identifier] = (p.entry.entry_id, "local", "127.0.0.1", gateway.port)
    assert await icom_address.apply(hass, identifier) == "applied"
    assert icom_address.offered(hass, identifier) is None
    assert await icom_address.apply(hass, "unknown") == "p16_icom_address_expired"


async def test_a_configuration_changed_during_the_repair_saves_nothing(
    hass, gateway, network
):
    import asyncio

    from custom_components.bosch_buderus_heating.repairs import (
        IcomAddressRepairFlow,
    )

    moved = SimulatedIcomGateway(
        gateway_password=GATEWAY_PASSWORD, private_password=PRIVATE_PASSWORD
    )
    await moved.start()
    p = build(hass, gateway)
    identifier = issue_id(p.entry.entry_id, "local")
    icom_address._state(hass).offers[identifier] = (
        p.entry.entry_id,
        "local",
        "127.0.0.1",
        moved.port,
    )
    flow = IcomAddressRepairFlow(identifier)
    flow.hass = hass
    try:
        assert (await flow.async_step_init())["step_id"] == "confirm"
        # The gateway is slow to answer the proof; meanwhile the access is
        # switched off in another dialog.
        moved.delay = 0.5
        confirmed = asyncio.create_task(flow.async_step_confirm({"confirm": True}))
        await until(hass, lambda: UUID_PATH in moved.requests)
        management = p.runtime.management
        management.set_enabled(management.edit("local"), False)
        result = await confirmed
    finally:
        await moved.stop()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "configuration_changed"
    record = management.current().connections["local"].to_data()
    assert load_icom_access(record).port == gateway.port
    strings = json.loads((MANIFEST.parent / "strings.json").read_text(encoding="utf-8"))
    aborts = strings["issues"]["p16_icom_address_moved"]["fix_flow"]["abort"]
    assert "configuration_changed" in aborts


def test_the_key_of_a_search_is_the_access_key():
    assert derive_key(GATEWAY_PASSWORD, PRIVATE_PASSWORD) != derive_key(
        GATEWAY_PASSWORD, "other"
    )


# ------------------------------- the forms of the private password (X37, X76)


async def test_a_private_password_with_a_trailing_space_is_found_and_saved_trimmed(
    hass, gateway, foreign, network
):
    announced, _ = network
    announced += [
        Candidate("127.0.0.1", foreign.port, "other"),
        Candidate("127.0.0.1", gateway.port, "gateway"),
    ]
    found = await setup_search(hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD + " ")
    assert found.port == gateway.port and found.variant == "trimmed"
    # Tried offline with the same answer: no further request to either device.
    assert gateway.requests == [UUID_PATH] and foreign.requests == [UUID_PATH]
    assert icom_address.diagnostics(hass)["hits"] == 1
    # The dialog without an address sets the gateway up with the form that fitted.
    announced[:] = [Candidate("127.0.0.1", gateway.port, "gateway")]
    result = await submit(
        hass, await open_form(hass), host="", private_password=PRIVATE_PASSWORD + " "
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    connection = next(iter(result["result"].data["connections"].values()))
    access = load_icom_access(connection)
    assert access.private_password == PRIVATE_PASSWORD
    assert access.private_password_variant == "trimmed"


async def test_a_gateway_whose_private_password_was_reset_is_named(hass, network):
    announced, _ = network
    reset = SimulatedIcomGateway(gateway_password=GATEWAY_PASSWORD, private_password="")
    await reset.start()
    try:
        announced.append(Candidate("127.0.0.1", reset.port, "gateway"))
        with pytest.raises(IcomSetupError, match="icom_no_private_password"):
            await setup_search(hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD)
        assert reset.requests == [UUID_PATH] and reset.writes == []
        diagnostics = icom_address.diagnostics(hass)
        assert diagnostics["reset_found"] == 1 and diagnostics["hits"] == 0
        # The dialog names it instead of "no gateway answered".
        result = await submit(hass, await open_form(hass), host="")
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"base": "p16_icom_no_private_password"}
    finally:
        await reset.stop()


async def test_a_found_gateway_is_preferred_to_one_without_a_private_password(
    hass, gateway, network
):
    announced, _ = network
    reset = SimulatedIcomGateway(gateway_password=GATEWAY_PASSWORD, private_password="")
    await reset.start()
    try:
        announced += [
            Candidate("127.0.0.1", reset.port, "reset"),
            Candidate("127.0.0.1", gateway.port, "gateway"),
        ]
        found = await setup_search(hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD)
        assert found.port == gateway.port and found.variant == "exact"
    finally:
        await reset.stop()


async def test_a_running_access_never_takes_another_form_of_its_password(
    hass, gateway, network
):
    # Only the setup tries other forms: a running access searches with its key.
    from custom_components.bosch_buderus_heating.icom_address import search

    announced, _ = network
    reset = SimulatedIcomGateway(gateway_password=GATEWAY_PASSWORD, private_password="")
    await reset.start()
    try:
        announced.append(Candidate("127.0.0.1", reset.port, "reset"))
        key = derive_key(GATEWAY_PASSWORD, PRIVATE_PASSWORD)
        assert await search(hass, key, limited=False) == []
    finally:
        await reset.stop()


@pytest.mark.parametrize("text", [b'["a"]', b"7", b'{"value": "000123"'])
async def test_a_readable_answer_that_is_no_json_object_counts_as_found(
    hass, gateway, network, text
):
    # The passwords fit; the gateway only reports no usable ID there.
    announced, _ = network
    gateway.path_plain[UUID_PATH] = text
    announced.append(Candidate("127.0.0.1", gateway.port, "gateway"))
    found = await setup_search(
        hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD, expected="000123"
    )
    assert found.port == gateway.port
    assert gateway.requests == [UUID_PATH]


async def test_a_readable_proof_answer_that_is_no_json_object_counts_as_found(
    hass, gateway, network
):
    announced, _ = network
    gateway.path_status[UUID_PATH] = 404
    gateway.path_plain[PROOF_PATHS[0]] = b'["a"]'
    announced.append(Candidate("127.0.0.1", gateway.port, "gateway"))
    found = await setup_search(hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD)
    assert found.port == gateway.port
    assert gateway.requests == [UUID_PATH, PROOF_PATHS[0]]


async def test_a_moved_gateway_with_an_unreadable_id_is_saved(hass, gateway, network):
    moved = SimulatedIcomGateway(
        gateway_password=GATEWAY_PASSWORD, private_password=PRIVATE_PASSWORD
    )
    moved.path_plain[UUID_PATH] = b'["a"]'
    await moved.start()
    try:
        p = build(hass, gateway)
        identifier = issue_id(p.entry.entry_id, "local")
        icom_address._state(hass).offers[identifier] = (
            p.entry.entry_id,
            "local",
            "127.0.0.1",
            moved.port,
        )
        assert await icom_address.apply(hass, identifier) == "applied"
        assert moved.requests == [UUID_PATH]
    finally:
        await moved.stop()


# --------------------------------------------- a gateway without its ID path


@pytest.mark.parametrize("status", [404, 403])
async def test_a_gateway_without_the_id_path_is_found_by_its_next_answer(
    hass, gateway, foreign, network, status
):
    announced, _ = network
    gateway.path_status[UUID_PATH] = status
    foreign.path_status[UUID_PATH] = status
    announced += [
        Candidate("127.0.0.1", foreign.port, "other"),
        Candidate("127.0.0.1", gateway.port, "gateway"),
    ]
    found = await setup_search(
        hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD, expected="000123"
    )
    # Only the device whose answer decrypts counts; no ID to compare.
    assert found.port == gateway.port
    assert gateway.requests == [UUID_PATH, PROOF_PATHS[0]]
    # The other device's answer does not decrypt: it is asked no further.
    assert foreign.requests == [UUID_PATH, PROOF_PATHS[0]]
    assert gateway.writes == [] and foreign.writes == []


async def test_a_missing_proof_path_tries_the_next_one(hass, gateway, network):
    announced, _ = network
    gateway.path_status[UUID_PATH] = 404
    gateway.path_status[PROOF_PATHS[0]] = 500
    gateway.path_status[PROOF_PATHS[1]] = 404
    announced.append(Candidate("127.0.0.1", gateway.port, "gateway"))
    found = await setup_search(hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD)
    assert found.port == gateway.port
    assert gateway.requests == [UUID_PATH, *PROOF_PATHS]


async def test_a_device_without_any_proof_path_is_not_taken(hass, gateway, network):
    announced, _ = network
    for path in (UUID_PATH, *PROOF_PATHS):
        gateway.path_status[path] = 404
    announced.append(Candidate("127.0.0.1", gateway.port, "printer"))
    with pytest.raises(IcomSetupError, match="p16_icom_not_found"):
        await setup_search(hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD)
    assert gateway.requests == [UUID_PATH, *PROOF_PATHS]


async def test_a_failing_id_path_is_not_taken_for_a_missing_one(hass, gateway, network):
    # Like the setup: only a missing or refused ID path is passed over.
    announced, _ = network
    gateway.path_status[UUID_PATH] = 500
    announced.append(Candidate("127.0.0.1", gateway.port, "gateway"))
    with pytest.raises(IcomSetupError, match="p16_icom_not_found"):
        await setup_search(hass, GATEWAY_PASSWORD, PRIVATE_PASSWORD)
    assert gateway.requests == [UUID_PATH]


async def test_a_moved_gateway_without_the_id_path_is_offered_and_saved(
    hass, gateway, fast, network
):
    announced, _calls = network
    moved = SimulatedIcomGateway(
        gateway_password=GATEWAY_PASSWORD, private_password=PRIVATE_PASSWORD
    )
    moved.path_status[UUID_PATH] = 404
    await moved.start()
    p = build(hass, gateway)
    p.runtime.start()
    try:
        await until(
            hass,
            lambda: state(p) is not None and state(p).condition is LocalCondition.READY,
        )
        identifier = issue_id(p.entry.entry_id, "local")
        registry = ir.async_get(hass)
        announced.append(Candidate("127.0.0.1", moved.port, "new"))
        gateway.hang = True
        await until(hass, lambda: registry.async_get_issue(DOMAIN, identifier))
        issue = registry.async_get_issue(DOMAIN, identifier)
        assert issue.translation_placeholders == {"address": f"127.0.0.1:{moved.port}"}
        assert moved.requests == [UUID_PATH, PROOF_PATHS[0]]
        # Confirmed: proved there once more the same way, then saved.
        assert await icom_address.apply(hass, identifier) == "applied"
        assert moved.requests[2:] == [UUID_PATH, PROOF_PATHS[0]]
        record = p.runtime.management.current().connections["local"].to_data()
        assert load_icom_access(record).port == moved.port
        assert moved.writes == []
    finally:
        gateway.hang = False
        gateway._released.set()
        await p.runtime.close()
        await moved.stop()
