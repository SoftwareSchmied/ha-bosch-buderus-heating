"""P16.1: an iCom gateway set up and run without a cloud account (beta).

The dialog checks the gateway by its answers alone (simulated gateway: real
HTTP and encryption); nothing is saved unless the check passes. The new
entry holds one local installation, shown from its local readings; the
running access reads without any cloud connection.
"""

import json
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType

from custom_components.bosch_buderus_heating import icom_setup
from custom_components.bosch_buderus_heating import managed_local as module
from custom_components.bosch_buderus_heating.connection_runtime import (
    ConnectionRuntime,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.icom_access import load_icom_access
from custom_components.bosch_buderus_heating.icom_identity import PROOF_PATHS
from custom_components.bosch_buderus_heating.icom_plan import UUID_PATH
from custom_components.bosch_buderus_heating.icom_setup import (
    IcomSetupError,
    IcomVerification,
    entered_gateway_id,
    local_only_configuration,
)
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from tests.ha_test_helpers import MockConfigEntry
from tests.test_configuration import OWNER
from tests.test_connection_runtime import Harness
from tests.test_icom_setup import PROOF_ANSWERS, answer_every_proof_path
from tests.test_icom_source import (
    GATEWAY_PASSWORD,
    PRIVATE_PASSWORD,
    fast,
    gateway,
    until,
)

__all__ = ("fast", "gateway")
# P82: no second between two requests to the simulated gateway.
pytestmark = pytest.mark.usefixtures(
    "enable_custom_integrations", "socket_enabled", "icom_requests_without_gap"
)
SETUP = "custom_components.bosch_buderus_heating.async_setup_entry"
STRINGS = (
    Path(__file__).parents[1] / "custom_components/bosch_buderus_heating/strings.json"
)


@pytest.fixture
def loopback(monkeypatch, gateway):
    # The simulated gateway listens on the loopback address, which a real
    # entry never accepts.
    monkeypatch.setattr(icom_setup, "normalize_icom_host", lambda value: str(value))
    monkeypatch.setattr(icom_setup, "SETUP_PORT", gateway.port)


async def open_form(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "local_only"}
    )
    assert result["type"] is FlowResultType.MENU
    assert result["menu_options"] == ["local_only_k40", "p16_icom_local"]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "p16_icom_local"}
    )
    assert result["step_id"] == "p16_icom_local"
    return result


async def submit(hass, result, **changes):
    values = {
        "host": "127.0.0.1",
        "gateway_id": "000123",
        "gateway_password": GATEWAY_PASSWORD,
        "private_password": PRIVATE_PASSWORD,
        **changes,
    }
    with patch(SETUP, AsyncMock(return_value=True)):
        return await hass.config_entries.flow.async_configure(result["flow_id"], values)


def access_of(entry):
    connection = next(iter(entry.data["connections"].values()))
    return load_icom_access(connection)


# ------------------------------------------------------------------ dialog


async def test_a_gateway_with_its_own_id_is_set_up_without_a_cloud(
    hass, gateway, loopback
):
    result = await submit(hass, await open_form(hass), gateway_id="00-01 23")
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    data, options = entry.data, entry.options
    ((target_id, target),) = data["targets"].items()
    assert target["kind"] == "local_installation"
    assert target["identities"][0]["namespace"] == "local_system_gateway"
    assert target["identities"][0]["value"] == "0001" + "23"
    assert target["local_details"] == {"device_type": "icom"}
    assert options["targets"][target_id]["local_plant"] is True
    (connection,) = data["connections"].values()
    assert connection["kind"] == "k40_local" and "icom_access" in connection
    assert access_of(entry).identity_method == "uuid"
    # Only the gateway was asked: its own ID, nothing else.
    assert gateway.requests == [UUID_PATH]
    # The passwords stay in the entry's secrets, not in its options.
    assert PRIVATE_PASSWORD not in str(options)


@pytest.mark.parametrize("reported", ["-1", "", 0, None])
async def test_without_a_usable_own_id_the_entered_one_is_kept(
    hass, gateway, loopback, reported
):
    gateway.value(UUID_PATH, reported)
    result = await submit(hass, await open_form(hass))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    access = access_of(result["result"])
    assert access.identity_method == "entered" and access.gateway_id == "000123"


@pytest.mark.parametrize("status", [404, 403])
async def test_a_gateway_without_the_id_path_keeps_the_entered_id(
    hass, gateway, loopback, status
):
    gateway.path_status[UUID_PATH] = status
    result = await submit(hass, await open_form(hass))
    assert access_of(result["result"]).identity_method == "entered"
    # The passwords were proved on the first path every gateway answers.
    assert gateway.requests == [UUID_PATH, PROOF_PATHS[0]]


@pytest.mark.parametrize("status", [404, 500])
async def test_without_the_id_path_the_next_answer_that_decrypts_proves_the_gateway(
    hass, gateway, loopback, status
):
    gateway.path_status[UUID_PATH] = 404
    gateway.path_status[PROOF_PATHS[0]] = status
    result = await submit(hass, await open_form(hass))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert gateway.requests == [UUID_PATH, *PROOF_PATHS[:2]]


async def test_without_the_id_path_a_wrong_private_passcode_saves_nothing(
    hass, gateway, loopback
):
    gateway.path_status[UUID_PATH] = 404
    result = await submit(hass, await open_form(hass), private_password="wrong-one")
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "p16_icom_invalid_auth"}
    assert hass.config_entries.async_entries(DOMAIN) == []


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_a_device_refusing_every_path_is_not_set_up_as_the_gateway(
    hass, gateway, loopback, status
):
    # Another web device at the address: it answers, but nothing decrypts.
    gateway.status = status
    result = await submit(hass, await open_form(hass))
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "p16_icom_no_gateway_answer"}
    assert gateway.requests == [UUID_PATH, *PROOF_PATHS]
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_a_gateway_failing_every_proof_path_with_server_errors_is_busy(
    hass, gateway, loopback
):
    # Server errors are no refusal: the gateway may only be busy, so the
    # dialog asks to try again later instead of to check the address.
    gateway.path_status[UUID_PATH] = 404
    for path in PROOF_PATHS:
        gateway.path_status[path] = 500
    result = await submit(hass, await open_form(hass))
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "p16_icom_busy"}
    assert gateway.requests == [UUID_PATH, *PROOF_PATHS]
    assert hass.config_entries.async_entries(DOMAIN) == []


@pytest.mark.parametrize(("answer", "code", "asked"), PROOF_ANSWERS)
async def test_each_answer_of_the_passcode_check_names_its_cause(
    hass, gateway, loopback, answer, code, asked
):
    # Without the ID path the paths every gateway answers must prove the
    # passwords, by the rule of the ID path. Nothing is saved.
    gateway.path_status[UUID_PATH] = 404
    answer_every_proof_path(gateway, answer)
    result = await submit(hass, await open_form(hass))
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "p16_" + code}
    assert gateway.requests == [UUID_PATH, *PROOF_PATHS[:asked]]
    assert hass.config_entries.async_entries(DOMAIN) == []


@pytest.mark.parametrize(
    ("answers", "error"),
    [
        ((400, 404, 403), "p16_icom_cannot_connect"),
        ((400, 500, 404), "p16_icom_busy"),
    ],
)
async def test_a_busy_path_of_the_passcode_check_outweighs_a_refusal(
    hass, gateway, loopback, answers, error
):
    gateway.path_status[UUID_PATH] = 404
    for path, status in zip(PROOF_PATHS, answers, strict=True):
        gateway.path_status[path] = status
    result = await submit(hass, await open_form(hass))
    assert result["errors"] == {"base": error}
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_a_refused_path_of_the_passcode_check_tries_the_next_one(
    hass, gateway, loopback
):
    gateway.path_status[UUID_PATH] = 404
    gateway.path_status[PROOF_PATHS[0]] = 410
    result = await submit(hass, await open_form(hass))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert gateway.requests == [UUID_PATH, *PROOF_PATHS[:2]]


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        # A server error, a request timeout or an empty answer: the gateway
        # may only be busy, so the dialog asks to try again later.
        (500, "p16_icom_busy"),
        (503, "p16_icom_busy"),
        (504, "p16_icom_busy"),
        (408, "p16_icom_busy"),
        (599, "p16_icom_busy"),
        (429, "p16_icom_busy"),
        ("empty", "p16_icom_busy"),
        # Another refusal of the path asks to check the address, as before.
        (400, "p16_icom_cannot_connect"),
        (410, "p16_icom_cannot_connect"),
        (409, "p16_icom_cannot_connect"),
        (499, "p16_icom_cannot_connect"),
    ],
)
async def test_only_a_server_error_timeout_or_empty_id_answer_says_busy(
    hass, gateway, loopback, answer, error
):
    # The gateway answers, only its own ID fails.
    if answer == "empty":
        gateway.path_raw[UUID_PATH] = b""
    else:
        gateway.path_status[UUID_PATH] = answer
    result = await submit(hass, await open_form(hass))
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}
    assert gateway.requests == [UUID_PATH]
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_a_gateway_that_cannot_be_reached_still_names_the_connection(
    hass, gateway, loopback
):
    await gateway.stop()
    result = await submit(hass, await open_form(hass))
    assert result["errors"] == {"base": "p16_icom_cannot_connect"}
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_a_text_of_the_gateway_instead_of_its_id_keeps_the_entered_id(
    hass, gateway, loopback
):
    # The answer decrypts with the passwords but is no JSON object: no ID,
    # like a gateway without the ID path; the answer proves the passwords.
    gateway.path_plain[UUID_PATH] = b'["not an object"]'
    result = await submit(hass, await open_form(hass))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    access = access_of(result["result"])
    assert access.identity_method == "entered" and access.gateway_id == "000123"
    assert gateway.requests == [UUID_PATH]


async def test_the_passcodes_are_hidden_while_typed(hass, gateway, loopback):
    schema = (await open_form(hass))["data_schema"].schema
    kinds = {str(key): value.config["type"] for key, value in schema.items()}
    assert kinds == {
        "host": "text",
        "gateway_id": "text",
        "gateway_password": "password",
        "private_password": "password",
    }


async def test_another_usable_id_saves_nothing(hass, gateway, loopback):
    gateway.value(UUID_PATH, "999999")
    result = await submit(hass, await open_form(hass))
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "p16_icom_other_id"}
    assert hass.config_entries.async_entries(DOMAIN) == []


@pytest.mark.parametrize(
    ("changes", "code"),
    [
        ({"private_password": "wrong-one"}, "p16_icom_invalid_auth"),
        ({"gateway_id": "x-"}, "p16_icom_invalid_id"),
        pytest.param(
            {"gateway_password": ""},
            "p16_icom_invalid_gateway_password",
            id="empty_gateway_code",
        ),
    ],
)
async def test_a_failed_check_names_its_cause_and_saves_nothing(
    hass, gateway, loopback, changes, code
):
    result = await submit(hass, await open_form(hass), **changes)
    assert result["errors"] == {"base": code}
    assert hass.config_entries.async_entries(DOMAIN) == []
    # The address and the ID are offered again; the passwords never.
    assert PRIVATE_PASSWORD not in str(result["data_schema"].schema)


async def test_a_reset_gateway_is_named_and_saves_nothing(hass, loopback):
    from tests.helpers.icom_gateway import SimulatedIcomGateway

    reset = SimulatedIcomGateway(gateway_password=GATEWAY_PASSWORD, private_password="")
    await reset.start()
    try:
        icom_setup.SETUP_PORT = reset.port
        result = await submit(hass, await open_form(hass))
    finally:
        await reset.stop()
    assert result["errors"] == {"base": "p16_icom_no_private_password"}
    assert hass.config_entries.async_entries(DOMAIN) == []


async def test_the_setup_asks_for_no_choice_of_the_way(hass, gateway, loopback):
    # P16c: like its readings, the system's changes take the local access;
    # there is no switch for it and nothing of it is stored.
    form = await open_form(hass)
    assert {str(key) for key in form["data_schema"].schema} == {
        "host",
        "gateway_id",
        "gateway_password",
        "private_password",
    }
    result = await submit(hass, form)
    (options,) = result["result"].options["connections"].values()
    assert "p16_local_writes" not in options


async def test_a_gateway_already_set_up_is_not_added_twice(hass, gateway, loopback):
    first = await submit(hass, await open_form(hass))
    assert first["type"] is FlowResultType.CREATE_ENTRY
    second = await submit(hass, await open_form(hass), gateway_id="000-123")
    assert second["type"] is FlowResultType.ABORT
    assert second["reason"] == "p16_icom_already_configured"
    assert len(hass.config_entries.async_entries(DOMAIN)) == 1


async def test_the_k40_way_stays_as_it_was(hass):
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "user"}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"next_step_id": "local_only"}
    )
    with patch(SETUP, AsyncMock(return_value=True)):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"next_step_id": "local_only_k40"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["result"].data["targets"] == {}


def test_the_entered_id_is_kept_without_spaces():
    assert entered_gateway_id(" 0001 23 ") == "000123"
    for value in ("", "  ", "a", None, 123):
        with pytest.raises(IcomSetupError, match="p16_icom_invalid_id"):
            entered_gateway_id(value)


# ----------------------------------------------------------------- running


def local_only_runtime(hass, gateway, method="entered"):
    proof = IcomVerification(
        "",
        "000123",
        "000123",
        "127.0.0.1",
        gateway.port,
        GATEWAY_PASSWORD,
        PRIVATE_PASSWORD,
        1.0,
        identity_method=method,
    )
    snapshot = local_only_configuration(OWNER, proof)
    entry = MockConfigEntry(
        domain=DOMAIN,
        entry_id=OWNER,
        version=4,
        minor_version=2,
        data=snapshot.to_data(),
        options=snapshot.to_options(),
    )
    entry.add_to_hass(hass)
    harness = Harness()
    factory = module.LocalDriverFactory(hass, entry, lambda: runtime)
    runtime = ConnectionRuntime(
        hass,
        entry,
        {"singlekey_cloud": harness.factory, "k40_local": factory},
        sleep=harness.sleep,
    )
    binding = next(iter(snapshot.bindings))
    target = next(iter(snapshot.targets))
    return runtime, binding, target


@pytest.mark.parametrize("tree", [True, False])
async def test_the_view_of_the_system_reads_its_faults_by_the_icom_rules(
    hass, gateway, monkeypatch, tree
):
    from custom_components.bosch_buderus_heating import (
        icom_plant,
        icom_source,
        managed_local_plant,
    )
    from custom_components.bosch_buderus_heating.faults import (
        FaultFamily,
        fault_family,
    )
    from custom_components.bosch_buderus_heating.managed_local_plant import (
        PlantViewFactory,
    )

    # P16b.1: read in full from the gateway; behind its switch the view of
    # the paired readings as before.
    monkeypatch.setattr(icom_source, "LOCAL_PLANT_TREE", tree)
    runtime, _binding, target = local_only_runtime(hass, gateway)
    seen = {}

    async def build(host, gateway_id, inventory, **kwargs):
        seen.update(kwargs, gateway_id=gateway_id)

    async def build_tree(hass, entry, runtime, target_id, gateway_id, **kwargs):
        seen.update(device_type="icom", gateway_id=gateway_id, tree=True)

    monkeypatch.setattr(managed_local_plant, "async_build_local_plant", build)
    monkeypatch.setattr(icom_plant, "async_build_icom_plant", build_tree)
    factory = PlantViewFactory(hass, runtime.entry, lambda: runtime)
    await factory.build(target, "000123")
    assert seen["device_type"] == "icom" and seen["gateway_id"] == "000123"
    assert seen.get("tree", False) is tree
    from custom_components.bosch_buderus_heating.pointt import Gateway

    assert fault_family(Gateway("000123", device_type="icom")) is FaultFamily.ICOM


@pytest.mark.parametrize("tree", [True, False])
@pytest.mark.parametrize("method", ["entered", "uuid"])
async def test_the_access_reads_without_any_cloud(
    hass, gateway, fast, method, tree, monkeypatch
):
    from custom_components.bosch_buderus_heating import icom_source

    monkeypatch.setattr(icom_source, "LOCAL_PLANT_TREE", tree)
    if method == "entered":
        gateway.value(UUID_PATH, "-1")
    runtime, binding, target = local_only_runtime(hass, gateway, method)
    runtime.start()
    try:
        await until(
            hass,
            lambda: (
                runtime.local_state(binding) is not None
                and runtime.local_state(binding).identity_confirmed
                # P16b.1: the system's view reads everything through the
                # access, which then reads only the gateway's ID itself.
                and bool(runtime.local_state(binding).current_observations) is not tree
            ),
        )
        state = runtime.local_state(binding)
        assert state.condition is LocalCondition.READY and state.identity_confirmed
        if tree:
            assert gateway.requests == [UUID_PATH]
        # The system is shown from its local readings (R1 view).
        assert runtime.target_view_gateways() == {target: "000123"}
        assert not any(
            connection.kind != "k40_local"
            for connection in runtime.snapshot.connections.values()
        )
    finally:
        await runtime.close()


# ------------------------------------------------- holidays and schedules


async def options_flow(hass, entry):
    manager = hass.config_entries.options
    menu = await manager.async_init(entry.entry_id)
    assert menu["type"] is FlowResultType.MENU
    return manager, menu


def cloud_account_text():
    strings = json.loads(STRINGS.read_text(encoding="utf-8"))
    return strings["options"]["abort"]["needs_cloud_account"]


async def test_holidays_and_schedules_name_the_missing_cloud_account(
    hass, gateway, loopback, fast
):
    # The system is set up through the real dialog and loaded for real.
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
    await until(hass, lambda: entry.state is ConfigEntryState.LOADED)
    try:
        manager, menu = await options_flow(hass, entry)
        assert "holidays" in menu["menu_options"]
        result = await manager.async_configure(
            menu["flow_id"], {"next_step_id": "holidays"}
        )
        # Never "wait until the installation has provided its holiday
        # settings": without a cloud they never come.
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "needs_cloud_account"
        assert "only possible through the app account" in cloud_account_text()
        # The schedules are not offered; a dialog opened from an earlier
        # menu says the same.
        for step in ("switch_programs", "rrc_programs"):
            manager, menu = await options_flow(hass, entry)
            assert step not in menu["menu_options"]
            handler = manager._progress[menu["flow_id"]]
            result = await getattr(handler, f"async_step_{step}")()
            assert result["type"] is FlowResultType.ABORT
            assert result["reason"] == "needs_cloud_account"
            manager.async_abort(menu["flow_id"])
        assert gateway.writes == []
    finally:
        await hass.config_entries.async_unload(entry.entry_id)


def test_only_an_entry_without_any_cloud_access_is_without_a_cloud_account(hass):
    from custom_components.bosch_buderus_heating.entry_sources import (
        without_cloud_account,
    )

    cloud = MockConfigEntry(domain=DOMAIN, version=3, data={}, options={})
    assert without_cloud_account(cloud) is False
    unreadable = MockConfigEntry(
        domain=DOMAIN, version=4, minor_version=2, data={"connections": 3}
    )
    assert without_cloud_account(unreadable) is False
