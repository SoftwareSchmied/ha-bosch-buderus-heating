"""P16.1: the access data of an iCom system set up without a cloud account.

The system is set up by the real setup dialog; its gateway is simulated (real
HTTP and encryption). **Change iCom access data** checks new data by the rule
of that setup (the answers decrypt with both passwords; a usable own ID of the
gateway must be the system's gateway ID) and replaces only the address and the
passwords: the system, its gateway ID and its binding stay, and the access
starts again with the new data. A failed check names its cause on the form and
saves nothing.
"""

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.data_entry_flow import FlowResultType

from custom_components.bosch_buderus_heating import icom_flow
from custom_components.bosch_buderus_heating.configuration import load_configuration
from custom_components.bosch_buderus_heating.configuration_management import (
    ConfigurationManagement,
)
from custom_components.bosch_buderus_heating.icom_address import Candidate
from custom_components.bosch_buderus_heating.icom_crypto import derive_key
from custom_components.bosch_buderus_heating.icom_plan import UUID_PATH
from custom_components.bosch_buderus_heating.icom_setup import (
    IcomSetupError,
    IcomVerification,
    local_only_configuration,
    prepare_icom_configuration,
)
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from tests.helpers.icom_gateway import SimulatedIcomGateway
from tests.helpers.options_menu import leave_page, outcome, page_text
from tests.test_icom_address import network
from tests.test_icom_local_only import access_of, loopback, open_form, submit
from tests.test_icom_local_plant import cycles_until, until, view_of
from tests.test_icom_source import GATEWAY_PASSWORD, PRIVATE_PASSWORD, fast, gateway
from tests.test_local_enrollment import journal
from tests.test_local_flow import supported

__all__ = ("fast", "gateway", "journal", "loopback", "network", "supported")
pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")
NEW_PRIVATE_PASSWORD = "changed-in-the-app"


def stored(entry):
    """The system's stored configuration: connections, targets and bindings."""
    return {key: entry.data[key] for key in ("connections", "targets", "bindings")}


async def open_access_data(hass, entry):
    """Connections, the system's access, then **Change iCom access data**."""
    manager = hass.config_entries.options
    result = await manager.async_init(entry.entry_id)
    result = await manager.async_configure(
        result["flow_id"], {"next_step_id": "connections"}
    )
    (opened,) = (
        item
        for item in list(result["menu_options"])
        if item.startswith("connection_open_")
    )
    result = await manager.async_configure(result["flow_id"], {"next_step_id": opened})
    assert "icom_setup" in list(result["menu_options"])
    result = await manager.async_configure(
        result["flow_id"], {"next_step_id": "icom_setup"}
    )
    # One system fits: straight to the address and the passwords, with the
    # form of a system without a cloud.
    assert result.get("step_id") == "icom_access_local_only", result.get("reason")
    return manager, result


def access_form(**changes):
    return {
        "host": "127.0.0.1",
        "gateway_password": GATEWAY_PASSWORD,
        "private_password": NEW_PRIVATE_PASSWORD,
        **changes,
    }


async def a_system_without_a_cloud(hass):
    """Set up by the real dialog; the entry itself is not started."""
    result = await submit(hass, await open_form(hass))
    assert result["type"] is FlowResultType.CREATE_ENTRY
    return result["result"]


# ----------------------------------------------------------------- running


async def test_new_passcodes_bring_a_stopped_access_of_the_system_back(
    hass, gateway, loopback, fast
):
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
    await until(hass, lambda: getattr(entry, "runtime_data", None) is not None)
    view = view_of(entry)
    await until(hass, lambda: view.last_update_success and bool(view.data))
    ((binding, _),) = entry.data["bindings"].items()
    runtime = entry.runtime_data.connections
    assert runtime.local_state(binding).condition is LocalCondition.READY
    identities, bindings = entry.data["targets"], entry.data["bindings"]
    # The private password was changed in the app: no answer decrypts any more.
    gateway.key = derive_key(GATEWAY_PASSWORD, NEW_PRIVATE_PASSWORD)
    await cycles_until(
        hass,
        view,
        lambda: (
            entry.runtime_data.connections.local_state(binding).condition
            is LocalCondition.AUTH_REQUIRED
        ),
    )
    manager, result = await open_access_data(hass, entry)
    # The address is offered again.
    host = next(key for key in result["data_schema"].schema if key == "host")
    assert host.default() == "127.0.0.1"
    done = await manager.async_configure(result["flow_id"], access_form())
    assert await outcome(hass, done) == "icom_local_only_connected"
    access = access_of(entry)
    assert access.private_password == NEW_PRIVATE_PASSWORD
    assert access.gateway_id == "000123" and access.identity_method == "uuid"
    # The system, its gateway ID and its binding stay as they were.
    assert entry.data["targets"] == identities
    assert entry.data["bindings"] == bindings
    await until(
        hass,
        lambda: (
            (state := entry.runtime_data.connections.local_state(binding)) is not None
            and state.condition is LocalCondition.READY
            and state.identity_confirmed
        ),
    )
    view = view_of(entry)
    await cycles_until(hass, view, lambda: view.last_update_success)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_system_without_a_cloud_offers_no_choice_of_local_values(
    hass, gateway, loopback, fast
):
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
    entry = result["result"]
    await until(hass, lambda: getattr(entry, "runtime_data", None) is not None)
    manager = hass.config_entries.options
    result = await manager.async_init(entry.entry_id)
    result = await manager.async_configure(
        result["flow_id"], {"next_step_id": "connections"}
    )
    (opened,) = (
        item
        for item in list(result["menu_options"])
        if item.startswith("connection_open_")
    )
    result = await manager.async_configure(result["flow_id"], {"next_step_id": opened})
    # Its readings and its changes always take the local access: the choice
    # would change nothing, and its status names none.
    assert "local_values" not in list(result["menu_options"])
    assert "local_polling" in list(result["menu_options"])
    status = result["description_placeholders"]["status"]
    assert "Last local answer" in status
    assert "Local values for existing entities" not in status
    await hass.config_entries.async_unload(entry.entry_id)


# ------------------------------------------------------------------ dialog


async def test_the_dialog_keeps_the_system_and_restarts_its_access(
    hass, gateway, loopback, supported
):
    entry = await a_system_without_a_cloud(hass)
    before = ConfigurationManagement(hass, entry).current()
    (connection_id,) = before.connections
    gateway.key = derive_key(GATEWAY_PASSWORD, NEW_PRIVATE_PASSWORD)
    gateway.requests.clear()
    manager, result = await open_access_data(hass, entry)
    with patch(
        icom_flow.__name__ + ".verify_icom_access",
        AsyncMock(side_effect=AssertionError("no check against a cloud")),
    ):
        done = await manager.async_configure(result["flow_id"], access_form())
    assert await outcome(hass, done) == "icom_local_only_connected"
    # Only the gateway was asked, by the rule of the setup without a cloud.
    assert gateway.requests == [UUID_PATH]
    after = ConfigurationManagement(hass, entry).current()
    assert after.targets == before.targets and after.bindings == before.bindings
    old = before.connections[connection_id].to_data()
    new = after.connections[connection_id].to_data()
    # The access starts again with the new data.
    assert new["config_revision"] == old["config_revision"] + 1
    assert new["auth_epoch"] == old["auth_epoch"] + 1
    assert new["credentials"]["private_password"] == NEW_PRIVATE_PASSWORD
    assert new["endpoint"] == old["endpoint"]
    assert entry.options == before.to_options()


@pytest.mark.parametrize(
    ("change", "error"),
    [
        pytest.param(
            "wrong_password", "icom_invalid_auth", id="wrong_passcode-icom_invalid_auth"
        ),
        ("other_gateway", "icom_other_gateway"),
        # Without the ID path the passwords are proved on another answer.
        pytest.param(
            "no_id_path_wrong_password",
            "icom_invalid_auth",
            id="no_id_path_wrong_passcode-icom_invalid_auth",
        ),
        # Another device at the address refuses every path: no answer
        # decrypts, so it is never taken for the gateway.
        ("other_device", "icom_no_gateway_answer"),
    ],
)
async def test_a_failed_check_names_its_cause_and_saves_nothing(
    hass, gateway, loopback, supported, change, error
):
    entry = await a_system_without_a_cloud(hass)
    before = stored(entry)
    if change == "other_gateway":
        # Another gateway with the same passwords answers at the address.
        gateway.value(UUID_PATH, "999999")
        form = access_form(private_password=PRIVATE_PASSWORD)
    elif change == "other_device":
        gateway.status = 401
        form = access_form(private_password=PRIVATE_PASSWORD)
    else:
        if change == "no_id_path_wrong_password":
            gateway.path_status[UUID_PATH] = 404
        form = access_form(private_password="wrong-one")
    manager, result = await open_access_data(hass, entry)
    failed = await manager.async_configure(result["flow_id"], form)
    assert failed["type"] is FlowResultType.FORM
    assert failed["step_id"] == "icom_access_local_only"
    assert failed["errors"] == {"base": error}
    assert stored(entry) == before
    # X90: the passwords typed are offered again in this answer only (like
    # the label sign-in); nothing of them is saved.
    suggested = {
        str(key): (key.description or {}).get("suggested_value")
        for key in failed["data_schema"].schema
    }
    assert suggested["gateway_password"] == form["gateway_password"]
    assert suggested["private_password"] == form["private_password"]


async def test_the_dialog_names_neither_a_cloud_nor_local_values(
    hass, gateway, loopback, supported
):
    """A system without a cloud has neither a cloud way nor the choice of
    local values: the form and the result page name its local access only,
    and the result page leads back to its connections."""
    entry = await a_system_without_a_cloud(hass)
    manager, result = await open_access_data(hass, entry)
    form = await page_text(hass, result)
    done = await manager.async_configure(
        result["flow_id"], access_form(private_password=PRIVATE_PASSWORD)
    )
    assert await outcome(hass, done) == "icom_local_only_connected"
    page = await page_text(hass, done)
    for text in (form, page):
        assert "cloud first" not in text
        assert "local values" not in text
        assert "local access" in text
    assert "Enter the gateway's address" in form
    menu = await leave_page(hass, done)
    assert menu["type"] is FlowResultType.MENU and menu["step_id"] == "connections"
    (opened,) = (
        item
        for item in list(menu["menu_options"])
        if item.startswith("connection_open_")
    )
    menu = await manager.async_configure(menu["flow_id"], {"next_step_id": opened})
    assert "local_values" not in list(menu["menu_options"])
    assert not any(
        connection["kind"] == "singlekey_cloud"
        for connection in entry.data["connections"].values()
    )
    await hass.config_entries.async_unload(entry.entry_id)


async def test_without_an_address_only_the_system_s_own_gateway_is_found(
    hass, gateway, loopback, supported, network
):
    entry = await a_system_without_a_cloud(hass)
    other = SimulatedIcomGateway(
        gateway_password=GATEWAY_PASSWORD,
        private_password=PRIVATE_PASSWORD,
        gateway_id="999999",
    )
    await other.start()
    try:
        announced, calls = network
        announced += [
            Candidate("127.0.0.1", other.port, "a"),
            Candidate("127.0.0.1", gateway.port, "b"),
        ]
        manager, result = await open_access_data(hass, entry)
        done = await manager.async_configure(
            result["flow_id"], access_form(host="", private_password=PRIVATE_PASSWORD)
        )
    finally:
        await other.stop()
    assert await outcome(hass, done) == "icom_local_only_connected"
    assert calls == [1]
    access = access_of(entry)
    assert (access.host, access.port) == ("127.0.0.1", gateway.port)


async def test_a_k40_system_without_a_cloud_is_not_offered(hass, supported, journal):
    """A system without a cloud whose access is a K40/MX400 one: no iCom data."""
    from tests.test_local_first import empty_entry, local_setup
    from tests.test_local_flow import submit as next_step

    entry, management = empty_entry(hass)
    manager, result = await local_setup(hass, entry)
    await next_step(hass, manager, result, {"confirm": True})
    (target,) = management.current().targets.values()
    assert target.kind == "local_installation"
    result = await manager.async_init(entry.entry_id)
    result = await manager.async_configure(
        result["flow_id"], {"next_step_id": "connections"}
    )
    # X77: no plant fits an iCom access, so the menu does not offer it.
    assert "icom_setup" not in result["menu_options"]
    assert "local_setup" in result["menu_options"]


def test_a_system_without_a_cloud_never_gets_a_new_icom_access(hass):
    """Only the data of an iCom access it has can change; none is added."""
    with_access = local_only_configuration(
        "owner_test",
        IcomVerification(
            "",
            "000123",
            "000123",
            "127.0.0.1",
            80,
            GATEWAY_PASSWORD,
            PRIVATE_PASSWORD,
            0.0,
        ),
    )
    data, options = with_access.to_data(), with_access.to_options()
    (target_id,) = data["targets"]
    for section in ("connections", "bindings"):
        data[section].clear()
        options[section].clear()
    options["targets"][target_id]["read_order"] = []
    without_access = load_configuration(
        with_access.owner_id,
        data,
        options,
        minor_version=with_access.minor_version,
    )
    verification = IcomVerification(
        target_id,
        "000123",
        "000123",
        "127.0.0.1",
        80,
        GATEWAY_PASSWORD,
        NEW_PRIVATE_PASSWORD,
        0.0,
    )
    with pytest.raises(IcomSetupError, match="local_target_unavailable"):
        prepare_icom_configuration(without_access, verification)
    # The same system with its access gets the new data.
    changed = prepare_icom_configuration(with_access, verification)
    (connection,) = changed.connections.values()
    assert connection.to_data()["credentials"]["private_password"] == (
        NEW_PRIVATE_PASSWORD
    )
