"""P16b.2: the controls of an iCom system without a cloud (beta).

The entry runs through Home Assistant with its real platforms against the
simulated gateway (real HTTP and encryption). A control writes through the
local write way of the access (P16.2): a fresh read, exactly one write
request, a read-back; never the cloud. Every failure runs through the real
write transaction against a gateway that refuses, fails, times out or keeps
its value.
"""

from datetime import timedelta
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import confirmation_reads, icom_source
from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from tests.ha_test_helpers import async_fire_time_changed
from tests.test_icom_local_plant import (
    CLOUD_ONLY,
    GATEWAY_ID,
    TRANSPORT,
    cloud_additions,
    cloud_entities,
    cycles_until,
    registered,
    source_of,
    started,
    until,
    view_of,
)
from tests.test_icom_source import fast, gateway

__all__ = ("fast", "gateway")
# The former choice of the way (beta.7 only), now ignored (P16c).
LOCAL_WRITES_KEY = "p16_local_writes"
pytestmark = pytest.mark.usefixtures(
    "enable_custom_integrations", "socket_enabled", "fast", "quick_read_back"
)
ECO = "/heatingCircuits/hc1/temperatureLevels/eco"
ECO_CONTROL = f"{GATEWAY_ID}:heatingCircuits:hc1:temperatureLevels:eco:control"
CLIMATE = f"{GATEWAY_ID}:heatingCircuits:hc1:climate"


@pytest.fixture
def quick_read_back(monkeypatch):
    monkeypatch.setattr(coordinator_module, "ICOM_READ_BACK_DELAYS", (0.01,) * 4)


@pytest.fixture
def no_cloud():
    request = AsyncMock(side_effect=AssertionError("no cloud request"))
    with patch(TRANSPORT, request):
        yield request


async def set_eco(hass, entry, value):
    entity_id = registered(hass, entry)[ECO_CONTROL].entity_id
    await hass.services.async_call(
        "number", "set_value", {"entity_id": entity_id, "value": value}, blocking=True
    )


def stats(entry):
    return source_of(entry).write_stats.as_dict()


async def test_with_local_control_the_system_gets_every_cloud_entity(
    hass, gateway, no_cloud
):
    entry, view = await started(hass, gateway)
    await until(hass, lambda: CLIMATE in registered(hass, entry))
    entities = registered(hass, entry)
    cloud = cloud_entities()
    # Only the cloud's request counters are missing.
    assert {key for key in cloud if key not in entities} == {
        key for key in cloud if CLOUD_ONLY.fullmatch(key)
    }
    assert all(
        any(pattern.fullmatch(key) for pattern in cloud_additions())
        for key in entities
        if key not in cloud
    )
    assert view.offers_controls and view.local_control
    no_cloud.assert_not_called()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_change_is_sent_once_and_read_back(hass, gateway, no_cloud):
    entry, view = await started(hass, gateway)
    await set_eco(hass, entry, 18.5)
    assert gateway.writes == [("POST", ECO, 18.5)]
    assert gateway.documents[ECO]["value"] == 18.5
    assert view.last_write_route == "local"
    assert stats(entry)["sent"] == 1 and stats(entry)["confirmed"] == 1
    state = hass.states.get(registered(hass, entry)[ECO_CONTROL].entity_id)
    assert float(state.state) == 18.5
    no_cloud.assert_not_called()
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("behaviour", "applied", "counter"),
    [
        ({"write_status": 403}, False, "refused"),
        ({"write_status": 404}, False, "refused"),
        ({"write_status": 500}, False, "not_confirmed"),
        ({"write_status": 429}, False, "not_confirmed"),
        ({"write_status": 503}, False, "not_confirmed"),
        ({"ignore_writes": True}, False, "not_confirmed"),
        ({"hang_writes": True, "ignore_writes": True}, False, "not_confirmed"),
    ],
)
async def test_a_failed_change_is_reported_and_never_sent_twice(
    hass, gateway, no_cloud, behaviour, applied, counter
):
    entry, _view = await started(hass, gateway)
    for name, value in behaviour.items():
        setattr(gateway, name, value)
    with pytest.raises(HomeAssistantError):
        await set_eco(hass, entry, 18.5)
    assert gateway.writes == [("POST", ECO, 18.5)]
    assert (gateway.documents[ECO]["value"] == 18.5) is applied
    assert stats(entry)[counter] == 1
    assert stats(entry)["confirmed"] == 0
    if counter == "not_confirmed":
        # An overload or a server error is no refusal: the reading decided.
        assert stats(entry)["refused"] == 0
    no_cloud.assert_not_called()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_lost_answer_is_decided_by_the_read_back(hass, gateway, no_cloud):
    entry, _view = await started(hass, gateway)
    # The gateway applies the value but never answers the write.
    gateway.hang_writes = True
    await set_eco(hass, entry, 18.5)
    assert gateway.writes == [("POST", ECO, 18.5)]
    assert stats(entry)["confirmed"] == 1
    no_cloud.assert_not_called()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_setting_the_gateway_reports_as_fixed_is_not_sent(
    hass, gateway, no_cloud
):
    entry, _view = await started(hass, gateway)
    # The fresh reading right before the write says it cannot be changed.
    gateway.documents[ECO] = {**gateway.documents[ECO], "writeable": 0}
    with pytest.raises(HomeAssistantError):
        await set_eco(hass, entry, 18.5)
    assert gateway.writes == []
    no_cloud.assert_not_called()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_paused_access_refuses_a_change_without_a_request(
    hass, gateway, monkeypatch, no_cloud
):
    monkeypatch.setattr(icom_source, "PAUSES", (5.0,))
    entry, view = await started(hass, gateway)
    source = source_of(entry)
    gateway.hang = True
    await cycles_until(hass, view, lambda: source.pause_reason is not None)
    sent = len(gateway.requests)
    with pytest.raises(HomeAssistantError):
        await set_eco(hass, entry, 18.5)
    # Neither the write nor its fresh read is sent.
    assert gateway.writes == [] and len(gateway.requests) == sent
    gateway.hang = False
    gateway._released.set()
    await hass.config_entries.async_unload(entry.entry_id)


async def open_controls(hass, entry):
    manager = hass.config_entries.options
    result = await manager.async_init(entry.entry_id)
    return manager, await manager.async_configure(
        result["flow_id"], {"next_step_id": "controls"}
    )


async def test_the_controls_dialog_operates_the_system_through_its_local_access(
    hass, gateway, no_cloud
):
    entry, view = await started(hass, gateway)
    manager, result = await open_controls(hass, entry)
    # The only system: straight to its controls, never "only through the cloud".
    assert result["type"] is FlowResultType.FORM, result.get("reason")
    assert result["step_id"] == "operate"
    result = await manager.async_configure(
        result["flow_id"], {"controls": {"changes": {ECO: 18.5}}}
    )
    assert not result["errors"]
    assert gateway.writes == [("POST", ECO, 18.5)]
    assert view.data[ECO].resource.value == 18.5
    assert view.last_write_route == "local"
    no_cloud.assert_not_called()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_the_controls_dialog_names_the_local_access_when_it_cannot_write(
    hass, gateway, monkeypatch, no_cloud
):
    monkeypatch.setattr(icom_source, "PAUSES", (5.0,))
    entry, view = await started(hass, gateway)
    source = source_of(entry)
    gateway.hang = True
    await cycles_until(hass, view, lambda: source.pause_reason is not None)
    _manager, result = await open_controls(hass, entry)
    assert result["type"] is FlowResultType.ABORT
    # The reason is the local access, never one of the cloud.
    assert result["reason"] == "controls_local_unavailable"
    assert gateway.writes == []
    gateway.hang = False
    gateway._released.set()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_the_controls_dialog_names_the_local_access_when_it_pauses_while_open(
    hass, gateway, monkeypatch, no_cloud
):
    """The dialog was opened while the access was ready; then it paused. A
    change names the local access instead of an invalid input, and nothing
    is sent."""
    monkeypatch.setattr(icom_source, "PAUSES", (5.0,))
    entry, view = await started(hass, gateway)
    manager, result = await open_controls(hass, entry)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "operate"
    source = source_of(entry)
    gateway.hang = True
    await cycles_until(hass, view, lambda: source.pause_reason is not None)
    result = await manager.async_configure(
        result["flow_id"], {"controls": {"changes": {ECO: 18.5}}}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "local_busy"}
    assert gateway.writes == []
    gateway.hang = False
    gateway._released.set()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_the_controls_dialog_names_the_local_access_when_a_change_finds_it_paused(
    hass, gateway, monkeypatch, no_cloud
):
    """The access stops being ready between two cycles of the system (its
    hourly check finds another device at the address): the change itself
    finds the access unable to write and the dialog names it."""
    entry, view = await started(hass, gateway)
    manager, result = await open_controls(hass, entry)
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "operate"
    source = source_of(entry)
    monkeypatch.setattr(icom_source, "IDENTITY_PERIOD", 0.2)
    gateway.status = 401
    await until(hass, lambda: source.pause_reason == "connection")
    # No cycle of the system since: it still offers its controls.
    assert view.control_status() == (None, None)
    result = await manager.async_configure(
        result["flow_id"], {"controls": {"changes": {ECO: 18.5}}}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "local_busy"}
    assert gateway.writes == []
    gateway.status = None
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_holiday_is_not_written_through_the_local_access(
    hass, gateway, no_cloud
):
    entry, _view = await started(hass, gateway)
    calendar = f"{GATEWAY_ID}:holiday_periods"
    await until(hass, lambda: calendar in registered(hass, entry))
    entity_id = registered(hass, entry)[calendar].entity_id
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "calendar",
            "create_event",
            {
                "entity_id": entity_id,
                "summary": "Holiday",
                "start_date": "2031-02-01",
                "end_date": "2031-02-08",
            },
            blocking=True,
        )
    # Nothing is sent, neither to the gateway nor to the cloud.
    assert gateway.writes == []
    no_cloud.assert_not_called()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_former_choice_of_the_way_changes_nothing(hass, gateway):
    # P16c: the choice of beta.7 is gone; a stored value of it, whatever it
    # says, neither removes the controls nor rebuilds the view.
    entry, view = await started(hass, gateway)
    await until(hass, lambda: CLIMATE in registered(hass, entry))
    owner = entry.runtime_data
    (connection_id,) = owner.connections.snapshot.connections
    for stored in ("off", "cloud_outage", "local_only", "nonsense", 3):
        options = {
            **entry.options,
            "connections": {
                connection_id: {
                    **entry.options["connections"][connection_id],
                    LOCAL_WRITES_KEY: stored,
                }
            },
        }
        hass.config_entries.async_update_entry(entry, options=options)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        assert view_of(entry) is view
        assert view.local_control and view.offers_controls
        route = view.write_route()
        assert route.local_first is True and route.cloud is False
        # Only the local way: there is no other to take a change over.
        assert route.ways() == (route.local,)
    assert CLIMATE in registered(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_a_change_taken_over_late_is_read_again_without_a_cloud(
    hass, gateway, no_cloud
):
    """I194-17: the case of #194, an iCom system without a cloud. The gateway
    takes the change over only after the read-back: the number keeps its
    last value marked awaiting confirmation, only the setting is read again
    from the gateway 5 and 15 seconds later, and the second read confirms
    it. Nothing is sent twice and no notice comes."""
    entry, view = await started(hass, gateway)
    entity_id = registered(hass, entry)[ECO_CONTROL].entity_id
    before = hass.states.get(entity_id).state
    gateway.ignore_writes = True
    with (
        patch.object(confirmation_reads.pn, "async_create") as created,
        patch.object(confirmation_reads.pn, "async_dismiss"),
    ):
        start = dt_util.utcnow()
        with pytest.raises(HomeAssistantError):
            await set_eco(hass, entry, 18.5)
        state = hass.states.get(entity_id)
        assert state.state == before
        assert state.attributes["awaiting_confirmation"] is True
        reads = gateway.count(ECO)
        async_fire_time_changed(hass, start + timedelta(seconds=5.5))
        await until(hass, lambda: gateway.count(ECO) > reads)
        await hass.async_block_till_done()
        assert view.awaiting(ECO)
        assert hass.states.get(entity_id).attributes["awaiting_confirmation"]
        # Taken over late by the gateway.
        gateway.value(ECO, 18.5)
        async_fire_time_changed(hass, start + timedelta(seconds=15.5))
        await until(hass, lambda: not view.awaiting(ECO))
        await hass.async_block_till_done()
        state = hass.states.get(entity_id)
        assert float(state.state) == 18.5
        assert "awaiting_confirmation" not in state.attributes
        created.assert_not_called()
    report = view.write_confirmations.diagnostics()
    assert report["late_confirmed"] == 1 and report["awaiting"] == 0
    assert gateway.writes == [("POST", ECO, 18.5)]
    no_cloud.assert_not_called()
    await hass.config_entries.async_unload(entry.entry_id)
