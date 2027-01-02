"""P16b.1: an iCom system without a cloud, read in full from its gateway (beta).

The entry runs through Home Assistant with its real platforms; the gateway is
simulated (``tests/helpers/icom_gateway.py``: real HTTP and encryption) and
serves the tree of the golden iCom plant (``tests/fixtures/x40-golden/
icom_gateway.json``, recorded against a cloud serving the same tree). The
system gets the cloud's devices and entities with the cloud's unique IDs,
names and categories; no cloud request is made. Failures are checked over
real cycles of the coordinator against the simulated gateway.
"""

import asyncio
import json
import re
from collections import Counter
from datetime import date
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import gateway_clock_action as clock_action
from custom_components.bosch_buderus_heating import icom_plant, icom_source
from custom_components.bosch_buderus_heating.can_holiday_action import (
    async_set_holiday,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.icom_plant import (
    IcomPlantCoordinator,
    IcomTreeClient,
)
from custom_components.bosch_buderus_heating.icom_setup import (
    IcomVerification,
    local_only_configuration,
)
from custom_components.bosch_buderus_heating.icom_write import LocalWriteUnavailable
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    InvalidPayload,
    RequestTimeout,
    ResourceForbidden,
    ResourceNotFound,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.state_twins import control_unique_id
from tests.ha_test_helpers import MockConfigEntry
from tests.test_configuration import OWNER
from tests.test_icom_source import (
    GATEWAY_PASSWORD,
    PRIVATE_PASSWORD,
    fast,
    gateway,
)
from tests.test_x40_golden import (
    NAMED_EXCEPTIONS,
    P16E_CONTROL_NAME,
    Difference,
    _allows,
)

__all__ = ("fast", "gateway")
pytestmark = pytest.mark.usefixtures(
    "enable_custom_integrations", "socket_enabled", "fast"
)
GOLDEN = Path(__file__).parent / "fixtures/x40-golden/icom_gateway.json"
GATEWAY_ID = "000123"
TRANSPORT = (
    "custom_components.bosch_buderus_heating.pointt.transport."
    "PointTTransport.request_json_with_sequence"
)
ROOM = f"{GATEWAY_ID}:heatingCircuits:hc1:roomtemperature"
OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
PRESSURE = "/heatSources/systemPressure"
# Only the cloud counts its own requests.
CLOUD_ONLY = re.compile(r"<entry>:request_metrics:.*")


def golden() -> dict:
    return json.loads(GOLDEN.read_text(encoding="utf-8"))


def ours(value: str) -> str:
    return value.replace("gateway-one", GATEWAY_ID)


def cloud_entities() -> dict[str, dict]:
    """The golden iCom plant's entities, with the gateway ID of this test."""
    return {ours(item["unique_id"]): item for item in golden()["entities"]}


def cloud_additions() -> tuple[re.Pattern[str], ...]:
    """Entities the cloud gained after the recording (named exceptions)."""
    return tuple(
        re.compile(ours(allow.pattern))
        for row in NAMED_EXCEPTIONS
        if "icom_gateway" in row.plants
        for allow in row.allows
        if allow.kind == "new_entity"
    )


def named_change(
    item: dict, field: str, after: object, entries: tuple[str, ...]
) -> bool:
    """Whether a named exception of the golden master (one of ``entries``)
    allows this change of a registry field of the cloud entity."""
    change = Difference(
        "entity_changed",
        f"{item['platform']} {item['unique_id']}",
        field,
        item[field],
        after,
    )
    return any(
        _allows(allow, change)
        for row in NAMED_EXCEPTIONS
        if row.entry in entries and "icom_gateway" in row.plants
        for allow in row.allows
    )


def named_threshold_name(item: dict, name: str | None) -> bool:
    """Z3-F2: the summer/winter threshold of a circuit is named like its
    value; Z4-H1: the readings of a holiday slot are named with the number of
    their slot; P98: the supply temperature setpoint of a circuit has its
    name; GA96 and I201: the readings named like in the app. The named exceptions of
    the golden master allow only these names."""
    return named_change(
        item,
        "original_name",
        name,
        ("Z3-F2", "Z4-H1", "P98", "GA96.Q7", "GA96.Q7s", "I201"),
    )


def entry_for(hass, gateway):
    proof = IcomVerification(
        "",
        GATEWAY_ID,
        GATEWAY_ID,
        "127.0.0.1",
        gateway.port,
        GATEWAY_PASSWORD,
        PRIVATE_PASSWORD,
        1.0,
        identity_method="uuid",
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
    return entry


def registered(hass, entry) -> dict[str, er.RegistryEntry]:
    return {
        item.unique_id: item
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


async def until(hass, predicate, *, seconds=20.0):
    async with asyncio.timeout(seconds):
        while not predicate():
            await hass.async_block_till_done()
            await asyncio.sleep(0.05)


def view_of(entry) -> IcomPlantCoordinator:
    (view,) = entry.runtime_data.connections.target_views().values()
    assert isinstance(view, IcomPlantCoordinator)
    return view


def source_of(entry):
    (source,) = (
        source
        for key in entry.runtime_data.connections.snapshot.bindings
        if (source := entry.runtime_data.connections.source_driver(key)) is not None
    )
    return source


async def started(hass, gateway):
    entry = entry_for(hass, gateway)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await until(hass, lambda: ROOM in registered(hass, entry))
    view = view_of(entry)
    await until(hass, lambda: view.last_update_success and bool(view.data))
    return entry, view


async def cycle(hass, view):
    """One regular cycle with every group due."""
    view._next_update = {}
    await view.async_refresh()
    await hass.async_block_till_done()


async def open_local_polling(hass, entry, connection):
    """The options dialog at the local polling of one access."""
    from tests.helpers.options_menu import connection_choice

    manager = hass.config_entries.options
    result = await manager.async_init(entry.entry_id)
    result = await manager.async_configure(
        result["flow_id"], {"next_step_id": "connections"}
    )
    result = await manager.async_configure(
        result["flow_id"], connection_choice(hass, result, connection)
    )
    assert result["step_id"] == "connection"
    result = await manager.async_configure(
        result["flow_id"], {"next_step_id": "local_polling"}
    )
    return manager, result


async def tree_dialogs(hass, entry, connection, view) -> None:
    """#166: the access reads the whole system for its view. Its menu and its
    polling dialog count the view's readings (not 0 of 0) and say that the
    intervals are fixed; the dialog offers no interval and changes nothing."""
    from custom_components.bosch_buderus_heating.connection_status import (
        access_status,
        connection_description,
    )

    snapshots = tuple(view.data.values())
    status = access_status(entry, connection)
    assert status.known == len(snapshots) > 0
    assert status.available == sum(item.available for item in snapshots) > 0
    assert status.last_success is not None
    assert status.last_success >= max(item.last_success for item in snapshots)
    text = connection_description(hass, entry, connection)
    assert f"Values available locally: {status.available} of {status.known}." in text
    assert "none yet" not in text and "Target interval" not in text
    assert "This access reads the whole system at fixed intervals." in text
    before = dict(entry.options["connections"].get(connection, {}))
    manager, result = await open_local_polling(hass, entry, connection)
    assert result["step_id"] == "local_polling_tree"
    assert result["data_schema"]({}) == {}
    placeholders = result["description_placeholders"]
    assert 0 < int(placeholders["available"]) <= int(placeholders["known"])
    result = await manager.async_configure(result["flow_id"], {})
    assert result["step_id"] == "connection"
    assert dict(entry.options["connections"].get(connection, {})) == before
    manager.async_abort(result["flow_id"])


async def cycles_until(hass, view, predicate, *, limit=4):
    """Regular cycles until the access reacted; the cloud's own breaker
    (an iCom gateway pauses after a failed cycle) is not under test here."""
    for _ in range(limit):
        if predicate():
            return
        view._circuit_open_until = 0.0
        await cycle(hass, view)
    assert predicate()


# ---------------------------------------------------------------- inventory


async def test_the_system_gets_the_cloud_entities_without_a_cloud(
    hass, gateway, caplog
):
    cloud_request = AsyncMock(side_effect=AssertionError("no cloud request"))
    with patch(TRANSPORT, cloud_request):
        entry, view = await started(hass, gateway)
        # The first discovery waited for the access: no failed cycle.
        assert "refresh failed" not in caplog.text
        await cycle(hass, view)
        entities = registered(hass, entry)
    cloud = cloud_entities()
    missing = {key for key in cloud if key not in entities}
    extra = {key for key in entities if key not in cloud}
    # Named difference: the cloud's request counters. P16c: the controls
    # are there, they take the local access like the readings.
    assert missing == {key for key in cloud if CLOUD_ONLY.fullmatch(key)}
    assert all(
        any(pattern.fullmatch(key) for pattern in cloud_additions()) for key in extra
    )
    for key, entity in entities.items():
        if key not in cloud:
            continue
        item = cloud[key]
        assert entity.domain == item["platform"]
        assert entity.translation_key == item["translation_key"]
        if entity.original_name == f"{item['original_name']} (state)":
            # K-E3: a reading next to a control of its value is its state.
            assert control_unique_id(key) in entities
        elif entity.original_name != item["original_name"] and not (
            named_threshold_name(item, entity.original_name)
        ):
            # P16e: a control is named like every other entity of its group.
            assert re.fullmatch(P16E_CONTROL_NAME.pattern, item["unique_id"])
            assert P16E_CONTROL_NAME.before(item["original_name"])
            assert P16E_CONTROL_NAME.after(entity.original_name)
        disabled_by = entity.disabled_by.value if entity.disabled_by else None
        # P98: the supply temperature setpoint of a circuit is enabled now.
        assert disabled_by == item["disabled_by"] or named_change(
            item, "disabled_by", disabled_by, ("P98",)
        )
        assert (
            entity.entity_category.value if entity.entity_category else None
        ) == item["entity_category"]
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert sorted(sorted(d.identifiers) for d in devices) == sorted(
        sorted((domain, ours(key)) for domain, key in d["identifiers"])
        for d in golden()["devices"]
    )
    # Never a cloud request; the readings come from the gateway.
    cloud_request.assert_not_called()
    assert view.client.metrics.requests_total == 0
    state = hass.states.get(entities[ROOM].entity_id)
    assert float(state.state) == float(
        gateway.documents["/heatingCircuits/hc1/roomtemperature"]["value"]
    )
    await hass.config_entries.async_unload(entry.entry_id)


async def test_the_diagnostics_report_the_system_without_its_id(hass, gateway):
    from custom_components.bosch_buderus_heating.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    entry, _view = await started(hass, gateway)
    report = await async_get_config_entry_diagnostics(hass, entry)
    (gateway_report,) = report["gateways"]
    assert gateway_report["local_tree"] is True
    assert gateway_report["local_control"] is True
    assert report["local_plant_targets"] == 1
    text = json.dumps(report)
    # Never the gateway ID, an address or a password.
    for secret in (GATEWAY_ID, "127.0.0.1", GATEWAY_PASSWORD, PRIVATE_PASSWORD):
        assert secret not in text
    await hass.config_entries.async_unload(entry.entry_id)


async def test_the_first_discovery_waits_for_the_access(hass, gateway, caplog):
    # A slow first answer: the view is there before the access recognised
    # its gateway.
    gateway.delay = 0.3
    entry = entry_for(hass, gateway)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await until(hass, lambda: source_of(entry).write_ready() is not None)
    gateway.delay = 0.0
    await until(hass, lambda: ROOM in registered(hass, entry))
    assert "refresh failed" not in caplog.text
    assert view_of(entry).resources
    await hass.config_entries.async_unload(entry.entry_id)


async def test_the_access_itself_reads_only_the_gateway_id(hass, gateway):
    entry, view = await started(hass, gateway)
    source = source_of(entry)
    assert source.tree_mode()
    before = len(gateway.requests)
    await cycle(hass, view)
    read = Counter(gateway.requests[before:])
    # Each reading once per cycle: the access reads nothing alongside.
    assert read and max(read.values()) == 1
    state = entry.runtime_data.connections.local_state(
        next(iter(entry.runtime_data.connections.snapshot.bindings))
    )
    assert state.condition is LocalCondition.READY
    assert state.current_observations == ()
    await hass.config_entries.async_unload(entry.entry_id)


async def test_the_access_counts_the_readings_of_the_system(hass, gateway):
    entry, view = await started(hass, gateway)
    (connection,) = entry.runtime_data.connections.snapshot.connections
    assert source_of(entry).tree_mode()
    await tree_dialogs(hass, entry, connection, view)
    await hass.config_entries.async_unload(entry.entry_id)


# ----------------------------------------------------------------- failures


async def test_a_hanging_gateway_pauses_the_reads_of_the_system(
    hass, gateway, monkeypatch
):
    # Long enough to look at the pause, short enough for the test.
    monkeypatch.setattr(icom_source, "PAUSES", (2.0,))
    entry, view = await started(hass, gateway)
    source = source_of(entry)
    gateway.hang = True
    before = len(gateway.requests)
    await cycles_until(hass, view, lambda: source.pause_reason is not None)
    # Two requests without an answer pause the access; nothing else is sent.
    assert len(gateway.requests) - before == icom_source.FAILURES_BEFORE_PAUSE
    assert not view.last_update_success
    assert source.pause_reason == "connection"
    sent = len(gateway.requests)
    view._circuit_open_until = 0.0  # the cloud's breaker, not under test
    await cycle(hass, view)
    assert len(gateway.requests) == sent  # nothing while paused
    gateway.hang = False
    gateway._released.set()
    await until(hass, lambda: source.write_ready() is not None)
    view._circuit_open_until = 0.0
    await cycle(hass, view)
    assert view.last_update_success
    await hass.config_entries.async_unload(entry.entry_id)


async def test_one_unusable_answer_fails_only_its_reading(hass, gateway):
    entry, view = await started(hass, gateway)
    gateway.path_status[OUTDOOR] = 500
    before = len(gateway.requests)
    await cycle(hass, view)
    assert view.last_update_success
    # Asked once in the cycle, not again at once; the others are current.
    assert gateway.requests[before:].count(OUTDOOR) == 1
    assert not view.data[OUTDOOR].available
    assert view.data[PRESSURE].available
    await hass.config_entries.async_unload(entry.entry_id)


def _available(hass, entry) -> set[str]:
    return {
        item.entity_id
        for item in registered(hass, entry).values()
        if item.disabled_by is None
        and (state := hass.states.get(item.entity_id)) is not None
        and state.state != "unavailable"
    }


@pytest.mark.parametrize("status", [403, 404])
async def test_a_gateway_refusing_every_reading_pauses_no_reading(
    hass, gateway, status
):
    """Found by the chaos run: a gateway that refused every request for two
    cycles (for example another device at its address) paused every reading
    for a day as one the gateway does not offer; after the gateway answered
    again, the holidays, the climate and most controls stayed unavailable.
    Such a refusal fails the cycle like a gateway without an answer."""
    entry, view = await started(hass, gateway)
    await cycle(hass, view)
    before, paused = _available(hass, entry), set(view._negative_until)
    holidays = {
        path for path in view.data if path.startswith("/system/holidayModes/hm")
    }
    assert holidays and before
    gateway.status = status
    for _ in range(3):
        view._circuit_open_until = 0.0  # the breaker's pause, not under test
        await cycle(hass, view)
        assert not view.last_update_success
    assert set(view._negative_until) == paused
    gateway.status = None
    view._circuit_open_until = 0.0
    await cycle(hass, view)
    assert view.last_update_success
    assert set(view._negative_until) == paused
    assert all(view.data[path].available for path in holidays)
    assert before <= _available(hass, entry)
    await hass.config_entries.async_unload(entry.entry_id)


async def test_wrong_passcodes_stop_the_reads_of_the_system(hass, gateway):
    entry, view = await started(hass, gateway)
    source = source_of(entry)
    gateway.noise = True
    await cycles_until(hass, view, lambda: source.write_ready() is None)
    await until(
        hass,
        lambda: (
            entry.runtime_data.connections.local_state(source.binding_id).condition
            is LocalCondition.AUTH_REQUIRED
        ),
    )
    sent = len(gateway.requests)
    view._circuit_open_until = 0.0
    await cycle(hass, view)
    assert len(gateway.requests) == sent
    assert view.control_status()[0] == "auth_required"
    await hass.config_entries.async_unload(entry.entry_id)


@pytest.mark.parametrize(
    ("service", "data"),
    [
        ("set_gateway_clock", {"confirm": True}),
        ("set_gateway_clock", {"validate_only": True}),
        (
            "set_can_bus_holiday",
            {"circuit": "hc1", "start_date": "2031-07-01", "end_date": "2031-07-14"},
        ),
        ("set_can_bus_holiday", {"circuit": "hc1", "active": False}),
    ],
)
async def test_the_cloud_only_actions_say_so_without_a_cloud(
    hass, gateway, service, data
):
    """The gateway clock and the holiday of a CAN circuit are set only
    through the cloud. A system without a cloud account refuses them with
    that reason, before any request."""
    entry, view = await started(hass, gateway)
    identifier = (DOMAIN, view.plant_model.gateway_device.identifier)
    (device,) = (
        item
        for item in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
        if identifier in item.identifiers
    )
    sent, written = len(gateway.requests), len(gateway.writes)
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN,
            service,
            {"device_id": device.id, **data},
            blocking=True,
            return_response=service == "set_gateway_clock",
        )
    assert raised.value.translation_key == "action_needs_cloud_account"
    asked = [
        path
        for path in gateway.requests[sent:]
        if "holidayMode" in str(path) or "ateTime" in str(path)
    ]
    assert asked == [] and gateway.writes[written:] == []
    # Another device of the entry is no gateway: the usual message.
    other = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "another-device")}
    )
    with pytest.raises(ServiceValidationError) as raised:
        await hass.services.async_call(
            DOMAIN,
            service,
            {"device_id": other.id, **data},
            blocking=True,
            return_response=service == "set_gateway_clock",
        )
    assert raised.value.translation_key.endswith("_no_target")
    await hass.config_entries.async_unload(entry.entry_id)


async def test_the_cloud_only_actions_refuse_the_system_itself(hass, gateway):
    """Called with the system's own coordinator, each action refuses it as
    well, before any request."""
    entry, view = await started(hass, gateway)
    sent = len(gateway.requests)
    with pytest.raises(ServiceValidationError) as raised:
        await async_set_holiday(
            view, "hc1", start=date(2031, 7, 1), end=date(2031, 7, 14), active=True
        )
    assert raised.value.translation_key == "action_needs_cloud_account"
    with pytest.raises(ServiceValidationError) as raised:
        await clock_action._async_set_one(
            hass, view, {"confirm": True, "validate_only": False}
        )
    assert raised.value.translation_key == "action_needs_cloud_account"
    asked = [
        path
        for path in gateway.requests[sent:]
        if "holidayMode" in str(path) or "ateTime" in str(path)
    ]
    assert asked == []
    await hass.config_entries.async_unload(entry.entry_id)


# ------------------------------------------------------------------- client


class _Source:
    def __init__(self, answers):
        self.answers = list(answers)
        self.paths = []

    async def tree_read(self, path):
        self.paths.append(path)
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException) or (
            isinstance(answer, type) and issubclass(answer, BaseException)
        ):
            raise answer
        return answer


def client_with(hass, monkeypatch, source):
    client = IcomTreeClient(hass, object(), "target", GATEWAY_ID)
    monkeypatch.setattr(client, "source", lambda: source)
    return client


def _reply(path, value=1.0):
    from custom_components.bosch_buderus_heating.icom_client import IcomReply

    return IcomReply(b"", {"id": path, "type": "floatValue", "value": value})


async def test_the_client_maps_the_gateway_answers(hass, monkeypatch):
    from custom_components.bosch_buderus_heating.icom_client import (
        IcomError,
        IcomProblem,
    )

    source = _Source(
        [
            _reply("/a"),
            IcomError(IcomProblem.NOT_FOUND, 404),
            IcomError(IcomProblem.FORBIDDEN, 403),
            IcomError(IcomProblem.TIMEOUT),
            IcomError(IcomProblem.HTTP_ERROR, 500),
        ]
    )
    client = client_with(hass, monkeypatch, source)
    results = await client.get_resources_bulk(
        GATEWAY_ID, ("/a", "/b", "/c", "/d", "/e")
    )
    assert [item.status for item in results] == [200, 404, 403, None, None]
    assert results[0].resource.value == 1.0
    assert isinstance(results[3].error, RequestTimeout)
    # Never read again at once (no single read after a bulk item).
    assert all(item.fallback_reason is None for item in results)
    for problem, error in (
        (IcomProblem.NOT_FOUND, ResourceNotFound),
        (IcomProblem.FORBIDDEN, ResourceForbidden),
        (IcomProblem.TIMEOUT, RequestTimeout),
        (IcomProblem.EMPTY, InvalidPayload),
        (IcomProblem.BUSY, ServiceUnavailable),
        (IcomProblem.CONNECT, ServiceUnavailable),
    ):
        client = client_with(hass, monkeypatch, _Source([IcomError(problem)]))
        with pytest.raises(error):
            await client.get_resource(GATEWAY_ID, "/x")


async def test_without_any_answer_the_whole_request_failed(hass, monkeypatch):
    from custom_components.bosch_buderus_heating.icom_client import (
        IcomError,
        IcomProblem,
    )

    source = _Source(
        [IcomError(IcomProblem.TIMEOUT), icom_source.IcomTreeUnavailable()]
    )
    client = client_with(hass, monkeypatch, source)
    with pytest.raises(RequestTimeout):
        await client.get_resources_bulk(GATEWAY_ID, ("/a", "/b", "/c", "/d"))
    # Once the access is unavailable, nothing more is asked.
    assert source.paths == ["/a", "/b"]
    client = client_with(hass, monkeypatch, None)
    with pytest.raises(ServiceUnavailable):
        await client.get_resource(GATEWAY_ID, "/a")


def _refused(status=403):
    from custom_components.bosch_buderus_heating.icom_client import (
        IcomError,
        IcomProblem,
    )

    problem = IcomProblem.FORBIDDEN if status == 403 else IcomProblem.NOT_FOUND
    return IcomError(problem, status)


async def test_a_request_refused_in_full_after_answers_failed_as_a_whole(
    hass, monkeypatch
):
    """Every reading refused (403/404), among them one answered before: no
    word about single readings, the whole request failed; so do single reads
    of answered paths until the gateway answers again."""
    source = _Source([_reply("/a"), _reply("/b")])
    client = client_with(hass, monkeypatch, source)
    await client.get_resources_bulk(GATEWAY_ID, ("/a",))
    await client.get_resource(GATEWAY_ID, "/b")
    # "/b" answered a single read before.
    source.answers = [_refused(403), _refused(404)]
    with pytest.raises(ServiceUnavailable) as failed:
        await client.get_resources_bulk(GATEWAY_ID, ("/x", "/b"))
    assert not isinstance(failed.value, ResourceForbidden | ResourceNotFound)
    source.answers = [_refused(403)]
    with pytest.raises(ServiceUnavailable):
        await client.get_resource(GATEWAY_ID, "/a")
    # A path never answered says nothing either way: refused as asked.
    source.answers = [_refused(404)]
    with pytest.raises(ResourceNotFound):
        await client.get_resource(GATEWAY_ID, "/y")
    # The gateway answers again (a single read): a refusal is the word about
    # its path.
    source.answers = [_reply("/a"), _refused(403)]
    await client.get_resource(GATEWAY_ID, "/a")
    with pytest.raises(ResourceForbidden):
        await client.get_resource(GATEWAY_ID, "/b")
    # Refused everything again, then a bulk read with an answer: the same.
    source.answers = [_refused(403), _refused(403)]
    with pytest.raises(ServiceUnavailable):
        await client.get_resources_bulk(GATEWAY_ID, ("/a", "/b"))
    source.answers = [_refused(403), _reply("/b")]
    results = await client.get_resources_bulk(GATEWAY_ID, ("/a", "/b"))
    assert [item.status for item in results] == [403, 200]
    source.answers = [_refused(403)]
    with pytest.raises(ResourceForbidden):
        await client.get_resource(GATEWAY_ID, "/a")


async def test_refusals_beside_an_answer_or_a_failure_stay_single(hass, monkeypatch):
    """Refusals stay the word about their readings when another reading
    answered, failed otherwise, or none of them answered before."""
    from custom_components.bosch_buderus_heating.icom_client import (
        IcomError,
        IcomProblem,
    )

    source = _Source([_reply("/a")])
    client = client_with(hass, monkeypatch, source)
    await client.get_resources_bulk(GATEWAY_ID, ("/a",))
    for answers, statuses in (
        ([_refused(403), _reply("/b")], [403, 200]),
        ([_refused(403), IcomError(IcomProblem.TIMEOUT)], [403, None]),
        ([_refused(404), IcomError(IcomProblem.EMPTY)], [404, None]),
    ):
        source.answers = list(answers)
        results = await client.get_resources_bulk(GATEWAY_ID, ("/a", "/b"))
        assert [item.status for item in results] == statuses
    # Never answered (a first discovery of optional parts): refused as asked.
    client = client_with(hass, monkeypatch, _Source([_refused(403), _refused(404)]))
    results = await client.get_resources_bulk(GATEWAY_ID, ("/pool", "/pv"))
    assert [item.status for item in results] == [403, 404]
    client = client_with(hass, monkeypatch, _Source([_refused(404)]))
    with pytest.raises(ResourceNotFound):
        await client.get_resource(GATEWAY_ID, "/pool")


async def test_the_client_never_asks_the_cloud_and_never_writes(hass, monkeypatch):
    cloud_request = AsyncMock(side_effect=AssertionError("no cloud request"))
    client = client_with(hass, monkeypatch, _Source([]))
    with patch(TRANSPORT, cloud_request):
        with pytest.raises(ResourceNotFound):
            await client.get_firmware_updates(GATEWAY_ID)
        with pytest.raises(ResourceNotFound):
            await client.get_recording(GATEWAY_ID, "/recordings/x", "2026-11-01")
        for write in (
            client.put_resource_value(GATEWAY_ID, "/a", 1),
            client.put_resource_json(GATEWAY_ID, "/a", {"b": 1}),
            client.post_resource(GATEWAY_ID, "/a", {"b": 1}),
            client.delete_resource(GATEWAY_ID, "/a"),
        ):
            with pytest.raises(LocalWriteUnavailable):
                await write
    cloud_request.assert_not_called()


def test_the_switch_brings_back_the_paired_view(monkeypatch):
    monkeypatch.setattr(icom_source, "LOCAL_PLANT_TREE", False)
    assert not icom_plant.icom_plant_target(object(), "target")
