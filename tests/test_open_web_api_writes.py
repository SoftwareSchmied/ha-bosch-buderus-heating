"""OA-6: the write path of the Open Web API (Plan 3.10, 3.12, write_service.py).

The ways of a change (WriteWay), its one PUT and its read-back as bulk
queries after 3 s and 10 s, the locks only after the server's evidence, the
missing guards (B-044), the read-only key, the messages and the wiring in
the coordinator of an Open Web API binding. The provider, the request gate
and the client run against the simulated Open Web API
(tests/helpers/open_web_api_server.py, values synthetic, real HTTP on
127.0.0.1); the coordinator of a binding runs on the fake gateway of the
write contract (tests/helpers/write_contract.py) or on the simulator.
Nothing reaches the Open Web API, the manufacturer cloud or a heating; time
comes from the injected SteadyClock, nothing waits for real.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch
from zoneinfo import ZoneInfo

import aiohttp
import pytest
from homeassistant.components.climate import HVACMode
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating import write_service
from custom_components.bosch_buderus_heating import writes as writes_module
from custom_components.bosch_buderus_heating.capabilities import (
    APP_VIEW,
    LOCAL_READINGS_VIEW,
    AccessBlock,
)
from custom_components.bosch_buderus_heating.circuit_switch_off import (
    CENTRAL_SEASON_PATH,
)
from custom_components.bosch_buderus_heating.cloud_only_actions import refuse_unless
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.control import (
    async_set_control,
    track_control_entities,
)
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
    Freshness,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.managed_local_plant import (
    LocalPlantCoordinator,
)
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    ALONG_VALID_SECONDS,
    OpenWebApiCoordinator,
    pinned_limits,
)
from custom_components.bosch_buderus_heating.number import (
    BoschBuderusNumber,
    build_number_descriptions,
)
from custom_components.bosch_buderus_heating.open_web_api._spec_catalog import (
    K40_WEB,
    load_web_catalog,
)
from custom_components.bosch_buderus_heating.open_web_api.client import (
    MAX_QUERY_PATHS,
    GatewayKind,
    in_bulk_query,
)
from custom_components.bosch_buderus_heating.open_web_api.policy import (
    fallback_wait,
    open_web_api_policy,
)
from custom_components.bosch_buderus_heating.open_web_api.provider import (
    OpenWebApiProvider,
    OpenWebApiResourceClient,
)
from custom_components.bosch_buderus_heating.pointt import Resource
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    GatewayRateLimited,
    PointTError,
    RateLimited,
    RequestDeferred,
    SignInUnavailable,
    WriteLimited,
    WriteNotConfirmed,
    WriteRefused,
)
from custom_components.bosch_buderus_heating.pointt.models import (
    BatchItemResult,
    WriteRequest,
)
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.read_plan import open_web_api_read_plan
from custom_components.bosch_buderus_heating.request_gate import (
    Purpose,
    RequestGate,
    request_purpose,
)
from custom_components.bosch_buderus_heating.select import (
    BoschBuderusSelect,
    build_select_descriptions,
)
from custom_components.bosch_buderus_heating.switch import (
    BoschBuderusSwitch,
    build_switch_descriptions,
)
from custom_components.bosch_buderus_heating.variable_tariff import (
    TARIFF_ENABLE_PATH,
)
from custom_components.bosch_buderus_heating.write_policies import (
    OPEN_WEB_API_WRITE_PLAN,
    EnumWritePolicy,
    lock_wait,
    lock_wait_ends,
)
from custom_components.bosch_buderus_heating.write_service import (
    MISSING_GUARDS,
    ClientWay,
    GenerationChanged,
    WayWriteService,
    WriteBlocked,
    WriteDeferred,
    WriteWay,
    guard_rule,
    off_blocked,
    open_web_api_view,
    read_guards,
    service_error,
    translated,
    write_in_flight,
    write_lock,
    write_locked,
    write_ways,
)
from custom_components.bosch_buderus_heating.writes import WriteBusy, assess_control
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers import write_contract
from tests.helpers.open_web_api_server import (
    WRITE_ALT,
    Bucket,
    SimulatedOpenWebApi,
)
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.test_heating_climate_cooling import readings as cooling_readings
from tests.test_heating_controls import scalar
from tests.test_open_web_api_provider import build
from tests.test_request_gate import OUTDOOR, allowed, known, rate
from tests.test_write_guards import _Lifecycle

pytestmark = pytest.mark.usefixtures("socket_enabled")

TRANSLATIONS = (
    Path(__file__).parents[1] / "custom_components/bosch_buderus_heating/translations"
)
CATALOG = load_web_catalog(K40_WEB)
LIMITS = pinned_limits({GatewayKind.K40: CATALOG})
POLICY = open_web_api_policy(allowed, CATALOG.put_paths, LIMITS)

SETPOINT = "/heatingCircuits/hc1/manualRoomSetpoint"
HC_MODE = "/heatingCircuits/hc1/operationMode"
DHW_MODE = "/dhwCircuits/dhw1/operationMode"
CHARGE = "/dhwCircuits/dhw1/charge"
DURATION = "/dhwCircuits/dhw1/chargeDuration"
HEATER = "/heatSources/additionalHeater/operationMode"
AWAY = "/system/awayMode/enabled"
COOLING = "/heatingCircuits/hc1/cooling/operationMode"
SWITCHING = "/heatingCircuits/hc1/suWiSwitchMode"
THRESHOLD = "/heatingCircuits/hc1/suWiThreshold"
# The 7 PUT paths the reference plant reports and the 3 it lacks (Phase 0).
PRESENT = (SETPOINT, HC_MODE, DHW_MODE, CHARGE, DURATION, HEATER, AWAY)
MISSING = (COOLING, SWITCHING, THRESHOLD)
TEN = PRESENT + MISSING
# Readable and writable in the app, no PUT path of the Open Web API.
MAX_FLOW = "/heatingCircuits/hc1/maxFlowTemp"
CIRCUIT = "/heatingCircuits/hc1"
CONTROL_TYPE = CIRCUIT + "/controlType"
ROOM = CIRCUIT + "/roomtemperature"
TARGET = "target-1"
# The three settings the reference plant lacks, synthetic in the measured
# shapes of their neighbours.
SYNTHETIC = {
    COOLING: {
        "id": COOLING,
        "type": "stringValue",
        "writeable": 1,
        "value": "off",
        "allowedValues": ["off", "manual", "auto"],
    },
    SWITCHING: {
        "id": SWITCHING,
        "type": "stringValue",
        "writeable": 1,
        "value": "automatic",
        "allowedValues": ["off", "automatic"],
    },
    THRESHOLD: {
        "id": THRESHOLD,
        "type": "floatValue",
        "writeable": 1,
        "value": 17,
        "minValue": 10,
        "maxValue": 25,
        "unitOfMeasure": "C",
    },
}


@pytest.fixture
async def session() -> AsyncIterator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client:
        yield client


class Sleeps:
    """The waits of a read-back schedule, passed on the simulated clock."""

    def __init__(self, sim: SimulatedOpenWebApi) -> None:
        self.sim = sim
        self.delays: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.delays.append(seconds)
        await self.sim.clock.sleep(seconds)


def access(
    sim: SimulatedOpenWebApi,
    session: aiohttp.ClientSession,
    gate: RequestGate | None = None,
) -> tuple[OpenWebApiProvider, OpenWebApiResourceClient, RequestGate]:
    """The provider, the resource client of the gateway and the gate with
    the policy of the Open Web API (pinned write limits included)."""
    gate = gate or RequestGate(POLICY, clock=sim.clock)
    provider = build(sim, session, gate=gate)
    return provider, OpenWebApiResourceClient(provider, sim.gateway.gateway_id), gate


def service(client: Any, gateway_id: str, sleeps: Sleeps, **options: Any) -> Any:
    return WayWriteService(
        write_ways(ClientWay(client, gateway_id)), sleep=sleeps, **options
    )


def puts(sim: SimulatedOpenWebApi, path: str | None = None) -> list[Any]:
    return [
        entry
        for entry in sim.journal
        if entry.method == "PUT" and (path is None or entry.resource == path)
    ]


def other_value(resource: Resource, context: Any = None) -> tuple[Any, Any]:
    """The policy of a setting and a valid value other than its current."""
    assessment = assess_control(resource, context)
    assert assessment.policy is not None, resource.path
    policy = assessment.policy
    if isinstance(policy, EnumWritePolicy):
        value = next(item for item in assessment.options if item != resource.value)
        return policy, value
    step = assessment.ui_step or 1.0
    current = float(resource.value)
    maximum = assessment.maximum if assessment.maximum is not None else current + step
    return policy, current + step if current + step <= maximum else current - step


async def change(
    svc: Any,
    client: Any,
    gateway_id: str,
    path: str,
    value: Any = None,
    on_sent: Any = None,
) -> Any:
    """One change through the write service, as the coordinator runs it:
    the setting read live (purpose write), then the service."""
    with request_purpose(Purpose.WRITE):
        (item,) = await client.get_resources_bulk(gateway_id, [path])
        resource = item.resource
        policy, wanted = other_value(resource)
        if value is not None:
            wanted = value
        if isinstance(policy, EnumWritePolicy):
            return await svc.async_write_enum(
                gateway_id, resource, wanted, policy, current=resource, on_sent=on_sent
            )
        return await svc.async_write_number(
            gateway_id,
            resource,
            float(wanted),
            policy,
            current=resource,
            on_sent=on_sent,
        )


# ---------------------------------------------------------- coordinator
class OwaPlant(OpenWebApiCoordinator):
    """The coordinator of an Open Web API binding without its source (no
    start, no network): the real write path of the binding."""

    _plan = open_web_api_read_plan("standard", local=False)

    def __init__(self, hass: HomeAssistant, client: Any, gateway: Any, entry: Any):
        BoschBuderusDataUpdateCoordinator.__init__(self, hass, client, gateway, entry)


class Connection:
    """The connection of the binding as the coordinator reads it."""

    def __init__(self, provider: Any = None, gate: Any = None) -> None:
        self._provider = provider
        self.provider = provider or SimpleNamespace(epoch=0)
        self.gate = gate
        self.context: object = "source-1"
        self.runtime = SimpleNamespace(source_context=lambda _binding: self.context)

    @property
    def permission(self) -> str:
        return "unknown" if self._provider is None else str(self._provider.permission)


def owa_plant(
    hass: HomeAssistant,
    gateway: ContractGateway,
    *,
    client: Any = None,
    connection: Connection | None = None,
    sleep: Any = None,
) -> Any:
    """An Open Web API coordinator on ``gateway`` (or on ``client``, the
    resource client of the simulator), polled once with its state."""
    with patch.object(write_contract, "BoschBuderusDataUpdateCoordinator", OwaPlant):
        plant = contract_coordinator(hass, gateway)
    plant._owa_source = SimpleNamespace(
        connection=connection or Connection(),
        binding_id="binding-1",
        binding=SimpleNamespace(target_id=TARGET),
    )
    runtime = SimpleNamespace(connection_phase=lambda _connection: None)
    plant.source = SimpleNamespace(
        current=lambda: True,
        publish_partial=lambda _plant: None,
        authentication_failed=lambda: None,
        connection=SimpleNamespace(runtime=runtime, connection_id="owa"),
    )
    if client is not None:
        plant.client = client
    plant._wire_writes(CATALOG, client or gateway.client)
    plant._write_service._sleep = sleep or gateway.sleep
    # The lookup of the temporary setpoint after a setpoint change (P93)
    # waits in real time; not part of these tests.
    plant.circuit_temporary_lookup.allow = lambda *_args: False
    return plant


async def sim_plant(
    hass: HomeAssistant,
    sim: SimulatedOpenWebApi,
    session: aiohttp.ClientSession,
    paths: tuple[str, ...] = PRESENT,
) -> tuple[Any, OpenWebApiProvider, RequestGate, Sleeps]:
    """An Open Web API coordinator on the simulator: its readings of
    ``paths`` read once, every change through provider, gate and client."""
    provider, client, gate = access(sim, session)
    gateway_id = sim.gateway.gateway_id
    with request_purpose(Purpose.POLL_SETTINGS):
        found = await client.get_resources_bulk(gateway_id, list(paths))
    resources = [item.resource for item in found if item.resource is not None]
    sleeps = Sleeps(sim)
    plant = owa_plant(
        hass,
        ContractGateway(*resources, gateway_id=gateway_id),
        client=client,
        connection=Connection(provider, gate),
        sleep=sleeps,
    )
    return plant, provider, gate, sleeps


async def set_control(plant: Any, path: str, value: Any = None) -> None:
    resource = plant.resources[path]
    policy, wanted = other_value(resource, plant.control_context())
    await async_set_control(plant, path, wanted if value is None else value, policy)


def owa_gateway(*extra: Resource) -> ContractGateway:
    return ContractGateway(
        scalar(AWAY, "off", options=("on", "off")),
        scalar(SETPOINT, 21.0),
        scalar(MAX_FLOW, 50, minimum=25, maximum=75),
        *extra,
    )


def exhaust(sim: SimulatedOpenWebApi, path: str) -> None:
    """The server's write bucket of a path is empty (changes of other
    clients of the account)."""
    quota, window = LIMITS(path) or (0, 0)
    bucket = Bucket("write", quota, window, sim.clock.monotonic())
    bucket.take(sim.clock.monotonic(), quota)
    sim.gateway.write_buckets[path] = bucket


# ============================================================ OA-I-04
async def test_oa_i04_each_of_the_ten_settings_is_one_put_confirmed_by_reading(
    open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-I-04 (FR-18, FR-19, FR-26, RT-5): each of the 10 PUT settings
    (the 3 the reference plant lacks added synthetically): answered 204,
    confirmed by the read-back (a bulk query after 3 s), exactly one PUT."""
    sim = open_web_api
    for document in SYNTHETIC.values():
        sim.gateway.add(document)
    _provider, client, _gate = access(sim, session)
    gateway_id = sim.gateway.gateway_id
    sleeps = Sleeps(sim)
    svc = service(client, gateway_id, sleeps)
    for path in TEN:
        before = len(sim.journal)
        result = await change(svc, client, gateway_id, path)
        assert result.resource.path == path
        sent = sim.journal[before:]
        assert [e.status for e in sent if e.method == "PUT"] == [204], path
        # Read live, the PUT, one read-back as a bulk query: no single read.
        assert [e.method for e in sent] == ["GET", "PUT", "GET"], path
        assert all(e.paths == (path,) for e in sent if e.method == "GET"), path
    assert len(puts(sim)) == 10
    assert sleeps.delays == [3.0] * 10


async def test_oa_i04_the_reference_plant_gets_no_control_and_no_put_for_the_3(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-I-04, reference plant (7 of 10, Phase 0): the 7 settings it
    reports are read; for the 3 it lacks there is no reading, so no control
    and no PUT: a change of them is refused before any request."""
    sim = open_web_api
    plant, _provider, _gate, _sleeps = await sim_plant(hass, sim, session, TEN)
    assert set(plant.resources) == set(PRESENT)
    before = len(sim.journal)
    for path in MISSING:
        example = (
            scalar(path, 18.0, minimum=10, maximum=25)
            if path == THRESHOLD
            else scalar(path, "off", options=("off", "automatic", "manual"))
        )
        policy = assess_control(example).policy
        assert policy is not None, path
        with pytest.raises(PointTError):
            await plant.async_write_control(path, "manual", policy)
    assert sim.journal[before:] == [] and puts(sim) == []


# ============================================================ OA-U-26
def test_oa_u26_a_second_way_hooks_in_without_changing_the_write_service() -> None:
    """OA-U-26 (FR-50, NFR-WA-07): the backup row hooks a second way into
    the list (only while the backup runs); the write service is the same
    class and takes the first way that is ready; the local access is never
    a way (it only reads)."""
    cloud = ClientWay(AsyncMock(), "gw")
    reserve = ClientWay(AsyncMock(), "gw")
    local = ClientWay(AsyncMock(), "gw")
    assert isinstance(cloud, WriteWay)
    assert write_ways(cloud, local=local, reserve=reserve) == (cloud,)
    assert write_ways(cloud, reserve=reserve, reserve_active=True) == (cloud, reserve)
    down = replace(cloud, usable=lambda: False)
    svc = WayWriteService(write_ways(down, reserve=reserve, reserve_active=True))
    assert type(svc) is WayWriteService and svc.way() is reserve
    alone = WayWriteService(write_ways(down))
    with pytest.raises(WriteDeferred) as caught:
        alone.way()
    assert caught.value.reason == "no_way"
    with pytest.raises(ValueError):
        WayWriteService(())


# ============================================================ OA-I-05
async def test_oa_i05_the_way_of_a_change_per_mode(hass: HomeAssistant) -> None:
    """OA-I-05 (FR-23, M-20, M-21): A and AL write through the app (the
    plain write service of the app client, no Open Web API way), O and OL
    through the Open Web API (OL never locally), L has no way and no
    control (a read-only view)."""
    app = owa_gateway()
    app_plant = contract_coordinator(hass, app)
    assert type(app_plant._write_service) is not WayWriteService
    await set_control(app_plant, AWAY)
    assert [item.path for item in app.sent] == [AWAY]
    # AL: the Open Web API is at most the backup, hooked in only while it
    # runs (M-20); the app's way comes first.
    app_way, owa_way = ClientWay(app.client, "gw"), ClientWay(AsyncMock(), "gw")
    assert write_ways(app_way, reserve=owa_way) == (app_way,)
    assert write_ways(app_way, reserve=owa_way, reserve_active=True)[0] is app_way
    # O and OL: one way, the client of the binding; the local access of OL
    # never takes a change (M-21).
    owa = owa_gateway()
    local = AsyncMock()
    plant = owa_plant(hass, owa)
    assert plant._write_service.ways == [plant._write_service.way()]
    assert plant._write_service.way().client is owa.client
    ol = write_ways(ClientWay(owa.client, "gw"), local=ClientWay(local, "gw"))
    assert len(ol) == 1 and ol[0].client is owa.client
    await set_control(plant, AWAY)
    assert [item.path for item in owa.sent] == [AWAY]
    local.put_resource_value.assert_not_called()
    # L: a read-only view from the local readings; it never requests.
    assert LocalPlantCoordinator.view_capabilities is LOCAL_READINGS_VIEW
    assert LOCAL_READINGS_VIEW.read_only_view


# ============================================================ OA-I-06
async def test_oa_i06_oa_f04_a_read_only_key_is_locked_after_its_first_403(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-I-06, OA-F-04 (FR-22, NFR-SI-05): the first 403 to a PUT makes the
    key read-only; the change says so, and every further change is refused
    with the reason (key_read_only) without a PUT until a new key."""
    sim = open_web_api
    plant, provider, _gate, _sleeps = await sim_plant(hass, sim, session)
    sim.set_key(next(iter(sim.keys)), "read_only")
    with pytest.raises(HomeAssistantError) as first:
        await set_control(plant, AWAY)
    assert isinstance(first.value.__cause__, WriteRefused)
    assert provider.permission == "read_only"
    assert len(puts(sim)) == 1
    assessment = assess_control(plant.resources[AWAY], plant.control_context())
    assert assessment.blocked_by_access is AccessBlock.KEY_READ_ONLY
    assert assessment.eligible  # the control stays, locked
    for path in (AWAY, SETPOINT):
        with pytest.raises(HomeAssistantError) as caught:
            await set_control(plant, path)
        assert caught.value.translation_key == "key_read_only"
    assert len(puts(sim)) == 1


# ============================================================ OA-I-08
async def test_oa_i08_controls_outside_the_ten_stay_locked_with_their_reason(
    hass: HomeAssistant,
) -> None:
    """OA-I-08 (FR-20, NFR-BE-02, M-19): a readable setting outside the 10
    stays a control (eligible) with ``blocked_by_access``; its change is
    refused with a translated message before any request; the services the
    Open Web API does not carry abort clearly."""
    gateway = owa_gateway()
    plant = owa_plant(hass, gateway)
    context = plant.control_context()
    assessment = assess_control(plant.resources[MAX_FLOW], context)
    assert assessment.eligible and assessment.platform == "number"
    assert assessment.blocked_by_access is AccessBlock.ACCESS_KIND
    assert assess_control(plant.resources[AWAY], context).blocked_by_access is None
    with pytest.raises(HomeAssistantError) as caught:
        await set_control(plant, MAX_FLOW)
    assert isinstance(caught.value, ServiceValidationError)
    assert caught.value.translation_key == "blocked_by_access"
    assert gateway.sent == [] and gateway.reads == []
    with pytest.raises(HomeAssistantError):
        refuse_unless(plant, "holidays")
    refuse_unless(plant, "gateway_settings")
    # Under the app the same setting is no matter of the access.
    app = contract_coordinator(hass, owa_gateway())
    assert assess_control(app.resources[MAX_FLOW], app.control_context()) == replace(
        assessment, blocked_by_access=None
    )


def _circuit() -> ContractGateway:
    return ContractGateway(
        scalar(HC_MODE, "manual", options=("off", "manual", "auto")),
        scalar(SETPOINT, 20),
        scalar(ROOM, 21, writable=False),
        scalar(CONTROL_TYPE, "room", writable=False),
    )


def _season_shown_locally(plant: Any) -> None:
    """OL with a valid local reading of the central season switching."""
    season = scalar(CENTRAL_SEASON_PATH, "off", options=("off", "automatic"))
    shown = ResourceSnapshot(season, True, datetime.now(UTC))
    original = plant.display_snapshot
    plant.display_snapshot = lambda path: (
        shown if path == CENTRAL_SEASON_PATH else original(path)
    )


@pytest.mark.parametrize("mode", ["A", "AL", "O", "OL", "OL_local", "L"])
async def test_oa_i08_the_climate_has_no_off_in_o_and_ol_per_mode(
    hass: HomeAssistant, mode: str
) -> None:
    """OA-I-08 (FR-43, B-044): the climate offers "off" under the app (A,
    AL); in O and OL, whose access lacks the central season switching, it
    offers no "off" and refuses one without a request, unless OL shows a
    valid local reading of it; L is a read-only view (no guard missing)."""
    gateway = _circuit()
    if mode == "L":
        # The local plant view: no guard missing, and no control at all.
        plant = contract_coordinator(hass, gateway)
        plant.view_capabilities = LOCAL_READINGS_VIEW
        assert not off_blocked(plant)
        return
    if mode in ("A", "AL"):
        plant = contract_coordinator(hass, gateway)
    else:
        plant = owa_plant(hass, gateway)
    if mode == "OL_local":
        _season_shown_locally(plant)
    entity = HeatingCircuitClimate(plant, CIRCUIT)
    entity.hass = hass
    blocked = mode in ("O", "OL")
    assert off_blocked(plant) is blocked
    assert (HVACMode.OFF in entity.hvac_modes) is not blocked
    if blocked:
        with pytest.raises(HomeAssistantError) as caught:
            await entity.async_set_hvac_mode(HVACMode.OFF)
        assert caught.value.translation_key == "blocked_by_access"
        with pytest.raises(HomeAssistantError):
            await entity.async_turn_off()
        assert gateway.sent == [] and gateway.reads == []


@pytest.mark.parametrize("mode", ["A", "AL", "O", "OL", "OL_local"])
async def test_oa_i08_the_cooling_side_keeps_its_off_per_mode(
    hass: HomeAssistant, mode: str
) -> None:
    """OA-I-08 (B-044, RV-OA-6 W2, decision of the coordinator): the missing
    season guard locks only the "off" of the heating side. While a circuit
    cools, its climate offers the "off" its cooling mode offers (a PUT path
    of the Open Web API) in every mode and sends it with one request."""
    gateway = ContractGateway(*cooling_readings(cooling="manual"))
    if mode in ("A", "AL"):
        plant = contract_coordinator(hass, gateway)
    else:
        plant = owa_plant(hass, gateway)
    if mode == "OL_local":
        _season_shown_locally(plant)
    entity = HeatingCircuitClimate(plant, CIRCUIT)
    entity.hass = hass
    assert off_blocked(plant) is (mode in ("O", "OL"))
    assert entity.hvac_mode == HVACMode.COOL
    assert HVACMode.OFF in entity.hvac_modes
    try:
        await entity.async_set_hvac_mode(HVACMode.OFF)
    except HomeAssistantError as err:
        pytest.fail(f"the cooling side refused its off: {err}")
    assert [(item.path, item.value) for item in gateway.sent] == [(COOLING, "off")]


async def test_oa_i08_a_circuit_that_is_off_keeps_off_as_its_state(
    hass: HomeAssistant,
) -> None:
    """OA-I-08 (B-044, RV-OA-6 K5): under O a heating circuit that is off
    keeps "off" among its modes (its state); choosing it is still refused
    without a request, the other modes stay."""
    gateway = ContractGateway(
        scalar(HC_MODE, "off", options=("off", "manual", "auto")),
        *list(_circuit().state.values())[1:],
    )
    plant = owa_plant(hass, gateway)
    entity = HeatingCircuitClimate(plant, CIRCUIT)
    entity.hass = hass
    assert off_blocked(plant)
    assert entity.hvac_mode == HVACMode.OFF
    assert HVACMode.OFF in entity.hvac_modes and HVACMode.HEAT in entity.hvac_modes
    with pytest.raises(HomeAssistantError) as caught:
        await entity.async_set_hvac_mode(HVACMode.OFF)
    assert caught.value.translation_key == "blocked_by_access"
    assert gateway.sent == [] and gateway.reads == []


# ============================================================ OA-I-13
async def test_oa_i13_a_lock_only_after_the_servers_evidence(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-I-13 (FR-21, NFR-BE-05, M-26, M-75): a 2xx with write tokens left
    locks nothing; a 2xx with 0 left for the write rule locks the path until
    the time the server names ("next change from HH:MM") and nothing is
    sent before it; then the next change goes out."""
    sim = open_web_api
    plant, _provider, gate, _sleeps = await sim_plant(hass, sim, session)
    gateway_id = sim.gateway.gateway_id
    await set_control(plant, AWAY)
    assert gate.cooldown_until(gateway_id, AWAY) is None  # a=1 left (M-26)
    await set_control(plant, AWAY)
    until = gate.cooldown_until(gateway_id, AWAY)
    assert until is not None and until > sim.clock.time()  # a=0: evidence
    with pytest.raises(HomeAssistantError) as caught:
        await set_control(plant, AWAY)
    assert caught.value.translation_key == "write_limited"
    assert caught.value.translation_placeholders == {
        "time": write_service._local_time(until)
    }
    assert len(puts(sim, AWAY)) == 2  # nothing before the time (M-75)
    await set_control(plant, SETPOINT)  # another path goes on
    sim.clock.advance(until - sim.clock.time() + 1)
    await set_control(plant, AWAY)
    assert len(puts(sim, AWAY)) == 3


async def test_oa_i13_without_evidence_no_lock_and_a_422_locks_nothing(
    hass: HomeAssistant, session
) -> None:
    """OA-I-13: a server that names no write rule (204 without header) gives
    no evidence: the own count past the pinned limit locks nothing, the next
    change is sent and the server's answer decides; a 422 to a PUT is a
    message without a lock."""
    async with SimulatedOpenWebApi(write=WRITE_ALT) as sim:
        plant, _provider, gate, _sleeps = await sim_plant(hass, sim, session)
        gateway_id = sim.gateway.gateway_id
        quota, window = LIMITS(AWAY) or (0, 0)
        for _turn in range(quota):
            await set_control(plant, AWAY)
        assert gate.cooldown_until(gateway_id, AWAY) is None
        sim.clock.advance(window)
        await set_control(plant, AWAY)  # no lock of our own counting
        assert len(puts(sim, AWAY)) == quota + 1
        sim.gateway.fail(SETPOINT, 422)
        with pytest.raises(HomeAssistantError) as caught:
            await set_control(plant, SETPOINT)
        assert isinstance(caught.value.__cause__, WriteRefused)
        assert gate.cooldown_until(gateway_id, SETPOINT) is None
        await set_control(plant, SETPOINT)
        assert [e.status for e in puts(sim, SETPOINT)] == [422, 204]


async def test_oa_i13_evidence_without_a_time_falls_back_to_window_by_quota(
    open_web_api: SimulatedOpenWebApi,
) -> None:
    """OA-I-13, OA-6-S01 (Plan 3.10): evidence that names no time (write
    rule at 0 without w) locks the path for the window of its pinned rule
    divided by its quota; after it the next answer with RateLimit decides
    again (tokens left: no lock)."""
    sim = open_web_api
    gate = RequestGate(POLICY, clock=sim.clock)
    gateway_id = sim.gateway.gateway_id
    known(gate, 900, gateway_id)
    quota, window = LIMITS(AWAY) or (0, 0)
    assert fallback_wait(LIMITS, AWAY) == window / quota
    assert fallback_wait(LIMITS, OUTDOOR) is None
    assert fallback_wait(None, AWAY) is None
    async with gate.admit(gateway_id, AWAY, "PUT", Purpose.WRITE):
        gate.observe(gateway_id, rate(899, write='"write";a=0'), 204)
    until = gate.cooldown_until(gateway_id, AWAY)
    assert until == pytest.approx(sim.clock.time() + window / quota)
    sim.clock.advance(window / quota + 1)
    assert gate.cooldown_until(gateway_id, AWAY) is None
    async with gate.admit(gateway_id, AWAY, "PUT", Purpose.WRITE):
        gate.observe(gateway_id, rate(898, write='"write";a=1;w=600'), 204)
    assert gate.cooldown_until(gateway_id, AWAY) is None


# ============================================================ OA-I-19
async def test_oa_i19_write_limited_pauses_only_this_path(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-I-19 (FR-21, RT-2, M-41): a 429 of the write rule of one path
    (WriteLimited) pauses that path only: no brake of the coordinator, no
    pause of the gateway; reading and the other paths go on."""
    sim = open_web_api
    plant, provider, gate, _sleeps = await sim_plant(hass, sim, session)
    gateway_id = sim.gateway.gateway_id
    exhaust(sim, AWAY)
    with pytest.raises(HomeAssistantError) as caught:
        await set_control(plant, AWAY)
    cause = caught.value.__cause__
    assert isinstance(cause, WriteLimited) and not isinstance(cause, RateLimited)
    assert plant._rate_limit_events == 0  # no brake of the reading
    assert gate.paused_until(gateway_id) is None
    assert gate.cooldown_until(gateway_id, AWAY) is not None
    with request_purpose(Purpose.POLL_SETTINGS):
        await provider.get_resource(gateway_id, OUTDOOR)
    await set_control(plant, SETPOINT)
    assert [e.status for e in puts(sim)] == [429, 204]


# ============================================================ OA-I-20
async def test_oa_i20_a_burst_429_to_a_put_is_sent_once_more_and_applied_once(
    open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-I-20 (FR-19, NFR-BS-01): a 429 of the burst rule to a PUT is sent
    exactly once more after its wait; one PUT is carried out."""
    sim = open_web_api
    _provider, client, _gate = access(sim, session)
    gateway_id = sim.gateway.gateway_id
    svc = service(client, gateway_id, Sleeps(sim))
    with request_purpose(Purpose.WRITE):
        (item,) = await client.get_resources_bulk(gateway_id, [AWAY])
    policy, value = other_value(item.resource)
    burst = sim.gateway.buckets["burst"]
    burst.take(sim.clock.monotonic(), burst.state(sim.clock.monotonic())[0])
    with request_purpose(Purpose.WRITE):
        await svc.async_write_enum(
            gateway_id, item.resource, value, policy, current=item.resource
        )
    assert [e.status for e in puts(sim)] == [429, 204]
    assert sum(e.counted for e in puts(sim)) == 1


# ============================================================ OA-F-10
async def test_oa_f10_a_429_to_a_put_says_when_and_is_never_sent_again(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-F-10 (FR-21, NFR-BS-01, M-09): a 429 of the write rule to a PUT:
    the message names the time, the PUT is not sent again (also not later
    by itself) and the value shown stays current."""
    sim = open_web_api
    plant, _provider, gate, _sleeps = await sim_plant(hass, sim, session)
    gateway_id = sim.gateway.gateway_id
    before = plant.data[SETPOINT]
    exhaust(sim, SETPOINT)
    with pytest.raises(HomeAssistantError) as caught:
        await set_control(plant, SETPOINT)
    assert caught.value.translation_key == "write_limited"
    until = gate.cooldown_until(gateway_id, SETPOINT)
    assert until is not None
    assert caught.value.translation_placeholders == {
        "time": write_service._local_time(until)
    }
    sim.clock.advance(7200)
    await asyncio.sleep(0)
    assert len(puts(sim, SETPOINT)) == 1
    shown = plant.data[SETPOINT]
    assert shown.available and shown.resource.value == before.resource.value


# ============================================================ OA-F-27
async def test_oa_f27_a_write_429_on_one_path_names_the_local_time(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-F-27 (FR-21, NFR-BE-05): after a write 429 on one path only that
    path waits; its message names the end in the local time of Home
    Assistant."""
    await hass.config.async_set_time_zone("Pacific/Auckland")
    sim = open_web_api
    plant, _provider, gate, _sleeps = await sim_plant(hass, sim, session)
    exhaust(sim, AWAY)
    with pytest.raises(HomeAssistantError):
        await set_control(plant, AWAY)
    with pytest.raises(HomeAssistantError) as caught:
        await set_control(plant, AWAY)
    until = gate.cooldown_until(sim.gateway.gateway_id, AWAY)
    assert until is not None
    local = datetime.fromtimestamp(until, UTC).astimezone(ZoneInfo("Pacific/Auckland"))
    shown = caught.value.translation_placeholders["time"]
    assert shown == write_service._local_time(until)
    assert shown.endswith(local.strftime("%H:%M"))
    await set_control(plant, DHW_MODE)
    assert len(puts(sim, AWAY)) == 1 and len(puts(sim, DHW_MODE)) == 1


# ============================================================ OA-F-31
class Restarting:
    """The way of the binding; the source starts anew right after the PUT."""

    def __init__(self, way: Any, connection: Connection) -> None:
        self.way = way
        self.connection = connection

    def ready(self) -> bool:
        return bool(self.way.ready())

    async def write(self, path: str, value: Any) -> None:
        await self.way.write(path, value)
        self.connection.context = "source-2"

    async def read_back(self, paths: Any, optional: Any = ()) -> Any:
        return await self.way.read_back(paths, optional)


async def test_oa_f31_a_new_generation_never_confirms_over_the_old_way(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-F-31 (NFR-ZU-05, M-58): a change sent, then the source of the
    binding starts anew: it is never confirmed over the old way (no
    read-back), the message says "not confirmed"."""
    sim = open_web_api
    plant, _provider, _gate, _sleeps = await sim_plant(hass, sim, session)
    svc = plant._write_service
    svc.ways[0] = Restarting(svc.ways[0], plant._owa_source.connection)
    before = len(sim.journal)
    with pytest.raises(HomeAssistantError) as caught:
        await set_control(plant, AWAY)
    assert caught.value.translation_key == "write_unconfirmed"
    cause = caught.value.__cause__
    assert isinstance(cause, WriteNotConfirmed)
    assert isinstance(cause.__cause__, GenerationChanged)
    # The guards are valid (no read), the PUT; no read-back after it.
    assert [e.method for e in sim.journal[before:]] == ["PUT"]


# ============================================================ OA-P-09
async def test_oa_p09_fifteen_changes_in_ten_minutes_send_at_most_ten_puts(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-P-09 (FR-21, NFR-BS-01, M-09): an automation changes the setpoint
    15 times in 10 minutes: at most 10 PUT (the write rule of the path),
    then the message; nothing is sent before the time the server names."""
    sim = open_web_api
    plant, _provider, gate, _sleeps = await sim_plant(hass, sim, session)
    gateway_id = sim.gateway.gateway_id
    refused = []
    for turn in range(15):
        try:
            await set_control(plant, SETPOINT, 21.0 + (turn % 2) * 0.5)
        except HomeAssistantError as err:
            refused.append(err.translation_key)
        sim.clock.advance(40)
    assert 0 < len(puts(sim, SETPOINT)) <= 10
    assert all(e.status == 204 for e in puts(sim))
    assert refused and set(refused) == {"write_limited"}
    until = gate.cooldown_until(gateway_id, SETPOINT)
    assert until is not None
    assert all(e.wall < until for e in puts(sim))


# ============================================================ OA-P-14
async def test_oa_p14_96_setpoint_changes_a_day_cost_no_default_429(
    open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-P-14 (NFR-LE-01, FR-21): 96 setpoint changes a day (every 15
    minutes) in O: no 429 of the default rule; once the writes pass their
    target a change is read back once after 10 s and the gate stretches the
    core reads (its hint)."""
    sim = open_web_api
    _provider, client, gate = access(sim, session)
    gateway_id = sim.gateway.gateway_id

    def above() -> bool:
        return gate.write_target_exceeded(gateway_id)

    svc = service(client, gateway_id, Sleeps(sim), above_target=above)
    schedules = []
    for turn in range(96):
        start = sim.clock.monotonic()
        schedules.append(svc.read_back_delays(None))
        await change(svc, client, gateway_id, SETPOINT, 21.0 + (turn % 2))
        sim.clock.advance(max(0.0, 900 - (sim.clock.monotonic() - start)))
    assert [e.status for e in sim.journal if e.status == 429] == []
    assert len(puts(sim)) == 96
    assert above()
    assert schedules[0] == (3.0, 7.0) and schedules[-1] == (10.0,)


# ============================================================ self-tests
async def test_oa_6_s02_a_lost_put_answer_is_not_sent_again(
    open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-6-S02 (R6): the answer of a PUT is lost: the PUT is not sent again
    (transport rule), it is counted once, the change counts as sent exactly
    once (``on_sent``, RV-OA-6 K1), and the read-back decides."""
    sim = open_web_api
    _provider, client, gate = access(sim, session)
    gateway_id = sim.gateway.gateway_id
    svc = service(client, gateway_id, Sleeps(sim))
    sim.lose_put_answer_next = 1
    sent: list[bool] = []
    result = await change(
        svc, client, gateway_id, AWAY, on_sent=lambda: sent.append(True)
    )
    assert result.resource.value == "on"
    assert sent == [True]
    assert len(puts(sim)) == 1 and sum(e.counted for e in puts(sim)) == 1
    view = gate.view(gateway_id)
    assert view is not None and view.book.get(Purpose.WRITE.value, 0) == 3


async def test_oa_6_s03_guards_are_read_once_and_a_held_read_sends_nothing(
    hass: HomeAssistant,
) -> None:
    """OA-6-S03 (Plan 3.10, S-19): guards within their validity are taken as
    they are; the others in one bulk query; a query the gate holds back is
    "deferred", not an error, and sends nothing (no PUT)."""
    gateway = owa_gateway()
    plant = owa_plant(hass, gateway)
    plant.data[SETPOINT] = replace(plant.data[SETPOINT], freshness=Freshness.STALE)
    expected = (plant.resources[AWAY], plant.resources[SETPOINT])
    found = await read_guards(plant, expected, frozenset(), gateway.client)
    assert set(found) == {AWAY, SETPOINT}
    assert gateway.client.get_resources_bulk.await_count == 1
    assert list(gateway.client.get_resources_bulk.await_args.args[1]) == [SETPOINT]
    held = AsyncMock()
    held.get_resources_bulk.side_effect = RequestDeferred("held")
    with pytest.raises(WriteDeferred):
        await read_guards(plant, expected, frozenset(), held)
    # In the coordinator: refused with its message, nothing sent, and the
    # readings stay as they are (no failed read recorded).
    until = datetime.now(UTC).timestamp() + 60
    plant._async_read_write_guards = AsyncMock(
        side_effect=WriteDeferred("paused_gateway", until)
    )
    plant._wire_writes(CATALOG, held)
    with pytest.raises(HomeAssistantError) as caught:
        await set_control(plant, AWAY)
    assert caught.value.translation_key == "cloud_rate_limited"
    assert plant.data[AWAY].available and plant.data[AWAY].freshness is Freshness.FRESH
    assert plant._capability_metrics.get(AWAY) is None  # no failed read
    held.put_resource_value.assert_not_called()


def test_oa_6_s04_every_missing_guard_has_a_rule_and_only_off_is_blocked() -> None:
    """OA-6-S04 (B-044): every guard the write code reads that the read list
    of k40-web lacks has a rule (fail-closed unless released with a reason);
    blocked is the climate's off only."""
    guards = (
        CENTRAL_SEASON_PATH,
        "/system/globalSeasonOptimizer/currentMode",
        CONTROL_TYPE,
        CIRCUIT + "/cooling/controlType",
        TARIFF_ENABLE_PATH,
    )
    for path in guards:
        assert path not in CATALOG.read_paths, path
        rule = guard_rule(path)
        assert rule is not None and rule.reason, path
    assert guard_rule("/heatingCircuits/hc3/controlType") is guard_rule(CONTROL_TYPE)
    assert guard_rule(OUTDOOR) is None
    assert [path for path, rule in MISSING_GUARDS.items() if rule.blocked] == [
        CENTRAL_SEASON_PATH
    ]


def test_oa_6_s05_the_read_back_schedule_of_the_open_web_api() -> None:
    """OA-6-S05 (Plan 3.10): read back after 3 s and 10 s; above the target
    of the writes once after 10 s; a policy with its own schedule keeps it."""
    above = [False]
    svc = WayWriteService(
        write_ways(ClientWay(AsyncMock(), "gw")), above_target=lambda: above[0]
    )
    assert svc.read_back_delays(None) == (3.0, 7.0)
    assert sum(OPEN_WEB_API_WRITE_PLAN.read_back_delays) == 10.0
    above[0] = True
    assert svc.read_back_delays(None) == (10.0,)
    own: Any = SimpleNamespace(read_back_delays=(1.0, 2.0))
    assert svc.read_back_delays(None, own) == (1.0, 2.0)


async def test_oa_6_s06_one_write_lock_per_plant(hass: HomeAssistant) -> None:
    """OA-6-S06 (hook OA-RES): a change holds the write lock of its plant;
    a change that cannot get it in time is refused as busy and sends
    nothing; then the next change goes out."""
    gateway = owa_gateway()
    plant = owa_plant(hass, gateway)
    lock = write_lock(hass, TARGET)
    assert lock is write_lock(hass, TARGET) and not write_in_flight(hass, TARGET)
    await lock.acquire()
    assert write_in_flight(hass, TARGET)
    policy, value = other_value(plant.resources[AWAY], plant.control_context())
    with (
        patch.object(write_service, "WRITE_LOCK_TIMEOUT", timedelta(seconds=0.01)),
        pytest.raises(WriteBusy),
    ):
        await plant.async_write_control(AWAY, value, policy)
    lock.release()
    assert gateway.sent == []
    await set_control(plant, AWAY)
    assert len(gateway.sent) == 1 and not write_in_flight(hass, TARGET)


async def test_oa_6_s11_the_write_lock_hook_for_the_cloud_change(
    hass: HomeAssistant,
) -> None:
    """OA-6-S11 (hook for OA-7, G8): the public lock of a plant: a step that
    must not run beside a change holds it (``write_locked``) and asks whether
    one runs (``write_in_flight``); it waits at most WRITE_LOCK_TIMEOUT (75 s)
    and then is refused as busy; other plants are free."""
    assert timedelta(seconds=75) == write_service.WRITE_LOCK_TIMEOUT
    # One value for every lock of a change (RV-OA-6 K4).
    assert write_service.WRITE_LOCK_TIMEOUT is coordinator_module.WRITE_LOCK_TIMEOUT
    async with write_locked(hass, TARGET):
        assert write_in_flight(hass, TARGET)
        assert not write_in_flight(hass, "target-2")
        with (
            patch.object(write_service, "WRITE_LOCK_TIMEOUT", timedelta(seconds=0.01)),
            pytest.raises(WriteBusy),
        ):
            async with write_locked(hass, TARGET):
                pytest.fail("entered a held lock")
        async with write_locked(hass, "target-2"):
            assert write_in_flight(hass, "target-2")
    assert not write_in_flight(hass, TARGET)
    assert not write_in_flight(hass, "target-2")


async def test_oa_6_s07_in_level_exhausted_a_change_is_refused_unsent(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-6-S07 (Plan 3.7, 3.12): in level exhausted the gate does not admit
    a write: the change is refused with its message, nothing is sent and
    nothing is repeated later."""
    sim = open_web_api
    plant, _provider, gate, _sleeps = await sim_plant(hass, sim, session)
    known(gate, 1, sim.gateway.gateway_id)
    before = len(sim.journal)
    with pytest.raises(HomeAssistantError) as caught:
        await set_control(plant, AWAY)
    assert isinstance(caught.value, ServiceValidationError)
    assert caught.value.translation_key == "write_throttled"
    sim.clock.advance(3600)
    await asyncio.sleep(0)
    assert sim.journal[before:] == []


def test_oa_6_s08_the_views_of_a_key_with_and_without_write_permission() -> None:
    """OA-6-S08 (Plan 3.5, 3.12): the view of the Open Web API reads its
    positive list and writes the PUT paths; a read-only key blocks every
    offered path with its reason; a path not offered is no matter of the
    access; the app's view blocks nothing."""
    view = open_web_api_view(CATALOG.read_paths, CATALOG.put_paths)
    locked = open_web_api_view(CATALOG.read_paths, CATALOG.put_paths, read_only=True)
    assert view.blocked_by_access(AWAY) is None
    assert view.blocked_by_access(MAX_FLOW) is AccessBlock.ACCESS_KIND
    assert locked.blocked_by_access(AWAY) is AccessBlock.KEY_READ_ONLY
    assert locked.blocked_by_access(MAX_FLOW) is AccessBlock.ACCESS_KIND
    assert view.blocked_by_access("/not/offered") is None
    assert APP_VIEW.blocked_by_access(AWAY) is None
    assert view.carries("gateway_settings") and view.lacks("holidays")


async def test_oa_6_s09_every_request_of_a_change_has_the_purpose_write(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-6-S09 (Plan 3.7, INV-36): the PUT and the read-back of a change
    are booked with the purpose write (its guards are valid: no read);
    none is unclassified."""
    sim = open_web_api
    plant, _provider, gate, _sleeps = await sim_plant(hass, sim, session)
    view = gate.view(sim.gateway.gateway_id)
    assert view is not None
    before = view.book.get(Purpose.WRITE.value, 0)
    await set_control(plant, AWAY)
    after = gate.view(sim.gateway.gateway_id)
    assert after is not None
    assert after.book.get(Purpose.WRITE.value, 0) - before == 2
    assert gate.unclassified == 0


def test_oa_6_s10_errors_of_other_accesses_keep_their_messages() -> None:
    """OA-6-S10 (L, A and AL unchanged): only the refusals of an access
    with a quota get the new messages; every other error stays as it is."""
    assert service_error(RateLimited(30.0)) is None
    assert service_error(WriteRefused(403)) is None
    assert service_error(WriteNotConfirmed("x")) is None
    blocked = service_error(WriteBlocked(AccessBlock.ACCESS_KIND))
    assert blocked is not None and blocked.translation_key == "blocked_by_access"
    paused = service_error(WriteDeferred("paused_gateway", None))
    assert paused is not None and paused.translation_key == "cloud_rate_limited_later"
    other = service_error(WriteDeferred("queue_full"))
    assert other is not None and other.translation_key == "cloud_unavailable"


async def test_oa_6_s12_a_message_never_has_an_empty_time(hass: HomeAssistant) -> None:
    """OA-6-S12 (Plan 3.12, OA-F-10, OA-F-27, RV-OA-6 W3): "next change from
    {time}" always names a time: a 429 of the gateway's rule from its
    Retry-After, else from the pause of the gate; a held-back change from its
    pause or cooldown; without any known time the message says "later"
    (own keys, no placeholder)."""
    wall = dt_util.now().replace(hour=23, minute=59, second=0).timestamp()

    def shown(error: BaseException, **times: Any) -> tuple[str | None, Any]:
        found = service_error(error, **times)
        assert found is not None
        return found.translation_key, found.translation_placeholders

    key, placeholders = shown(GatewayRateLimited(600.0))
    assert key == "cloud_rate_limited"
    assert re.fullmatch(r"\d\d:\d\d|\d{4}-\d\d-\d\d \d\d:\d\d", placeholders["time"])
    assert shown(GatewayRateLimited(None), paused=lambda: wall) == (
        "cloud_rate_limited",
        {"time": "23:59"},
    )
    assert shown(GatewayRateLimited(None)) == ("cloud_rate_limited_later", None)
    assert shown(WriteDeferred("paused_gateway"), paused=lambda: wall) == (
        "cloud_rate_limited",
        {"time": "23:59"},
    )
    assert shown(WriteDeferred("paused_access")) == ("cloud_rate_limited_later", None)
    assert shown(WriteDeferred("cooldown"), cooldown=lambda: wall) == (
        "write_limited",
        {"time": "23:59"},
    )
    assert shown(WriteDeferred("cooldown")) == ("write_limited_later", None)
    assert shown(WriteLimited()) == ("write_limited_later", None)
    # Through a coordinator that knows the pause of its gateway.
    owner = SimpleNamespace(
        write_cooldown_until=lambda _path: None, write_paused_until=lambda: wall
    )

    async def paused() -> None:
        raise GatewayRateLimited(None)

    with pytest.raises(HomeAssistantError) as caught:
        await translated(owner, AWAY, paused())
    assert caught.value.translation_placeholders == {"time": "23:59"}
    # Every key of the messages has its texts in English and German.
    for language in ("en", "de"):
        messages = json.loads(
            (TRANSLATIONS / f"{language}.json").read_text(encoding="utf-8")
        )["exceptions"]
        for key in ("cloud_rate_limited_later", "write_limited_later"):
            assert "{time}" not in messages[key]["message"], (language, key)
        for key in ("cloud_rate_limited", "write_limited"):
            assert "{time}" in messages[key]["message"], (language, key)


async def test_oa_6_s13_a_change_waits_for_its_locks_75_s_in_all(
    hass: HomeAssistant,
) -> None:
    """OA-6-S13 (Plan 3.10, RV-OA-6 K2): a change waits for the write lock of
    its plant and then for the lock of its coordinator at most
    WRITE_LOCK_TIMEOUT in all: the second wait gets only the rest. It is
    refused as busy and sends nothing."""
    assert lock_wait(timedelta(seconds=75)) == 75.0
    loop = asyncio.get_running_loop()
    with lock_wait_ends(loop.time() + 5):
        assert 0 < lock_wait(timedelta(seconds=75)) <= 5
    with lock_wait_ends(loop.time() - 1):
        assert lock_wait(timedelta(seconds=75)) == 0.0
    gateway = owa_gateway()
    plant = owa_plant(hass, gateway)
    policy, value = other_value(plant.resources[AWAY], plant.control_context())
    await plant._update_lock.acquire()  # a cycle holds the coordinator
    started = loop.time()
    try:
        with patch.object(write_service, "WRITE_LOCK_TIMEOUT", timedelta(seconds=0.05)):
            async with asyncio.timeout(0.5):
                with pytest.raises(WriteBusy):
                    await plant.async_write_control(AWAY, value, policy)
    except TimeoutError:
        pytest.fail("the lock of the coordinator was waited for a second time")
    finally:
        plant._update_lock.release()
    assert loop.time() - started < 0.5
    assert gateway.sent == []


async def test_oa_6_s14_the_read_back_after_10_s_takes_a_due_cycle_along(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-6-S14 (Plan 3.10, NFR-ZU-05, RV-OA-6 W4): the read-back after 10 s
    reads the readings of a cycle due by then in its one bulk query; the
    cycle after it asks only for the rest. The change still has one PUT and
    one read-back at the same time; the read-back after 3 s takes nothing
    along, nor does any read-back while the gate stints the cycles."""
    sim = open_web_api
    plant, _provider, gate, sleeps = await sim_plant(hass, sim, session)
    gateway_id = sim.gateway.gateway_id
    # A change confirmed after 3 s takes nothing along.
    plant._rebuild_poll_groups()
    plant._next_update = dict.fromkeys(plant._poll_intervals, 0.0)
    plant._budget_progress.clear()
    plant._spread_progress.clear()
    await set_control(plant, AWAY)
    assert sleeps.delays == [3.0] and plant._along == {}
    # Above the target of the writes: one read-back after 10 s, with the
    # readings of the due cycle.
    plant._write_service._above_target = lambda: True
    due = plant._due_reads()
    assert due and AWAY in due and len(due) <= 9
    before = len(sim.journal)
    await set_control(plant, AWAY)
    sent = sim.journal[before:]
    assert [entry.method for entry in sent] == ["PUT", "GET"]
    assert sleeps.delays[-1] == 10.0
    assert set(sent[1].paths) == set(due)
    along = [path for path in due if path != AWAY]
    assert set(plant._along) == set(along)
    # The cycle after it: what was taken along answers without a request.
    before = len(sim.journal)
    results = await plant._async_read_chunk(along, (PollGroup.FAST,))
    assert sim.journal[before:] == []
    assert [item.path for item in results] == along and all(item.ok for item in results)
    assert plant._along == {}
    with request_purpose(Purpose.POLL_CORE):
        again = await plant._async_read_chunk(along[:1], (PollGroup.FAST,))
    assert len(sim.journal) == before + 1 and again[0].ok
    # While the gate stints the cycles nothing is taken along.
    known(gate, 1, gateway_id)
    assert plant._due_reads() == ()


async def test_oa_i04_oa_i08_new_controls_only_for_what_an_access_writes(
    hass: HomeAssistant,
) -> None:
    """OA-I-04, OA-I-08 (Plan 3.10, RV-OA-6 W4): under the Open Web API a
    new control comes only for a path a configured access of the plant can
    write (the PUT paths); one already registered is created all the same,
    locked with its reason. The app creates every control as before."""
    lifecycle = _Lifecycle()

    def track(plant: Any) -> dict[str, Any]:
        added: list[Any] = []
        for build_descriptions, create in (
            (build_select_descriptions, BoschBuderusSelect),
            (build_number_descriptions, BoschBuderusNumber),
            (build_switch_descriptions, BoschBuderusSwitch),
        ):
            track_control_entities(
                lifecycle, plant, added.extend, build_descriptions, create
            )
        return {entity.entity_description.resource_path: entity for entity in added}

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    app = contract_coordinator(hass, owa_gateway())
    under_app = track(app)
    assert {AWAY, MAX_FLOW} <= set(under_app)
    plant = owa_plant(hass, owa_gateway())
    plant.config_entry = entry
    under_owa = track(plant)
    assert AWAY in under_owa and MAX_FLOW not in under_owa
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "number", DOMAIN, under_app[MAX_FLOW].unique_id, config_entry=entry
    )
    again = owa_plant(hass, owa_gateway())
    again.config_entry = entry
    registered = track(again)
    assert MAX_FLOW in registered and AWAY in registered
    assessment = assess_control(again.resources[MAX_FLOW], again.control_context())
    assert assessment.blocked_by_access is AccessBlock.ACCESS_KIND


async def test_oa_6_s15_one_way_per_change_and_an_unsent_request_is_not_counted() -> (
    None
):
    """OA-6-S15 (Plan 3.10, RV-OA-6 K1, K6): the way of a change is chosen
    once; its reads go over it as well. A request that certainly never left
    (no sign-in) does not count as sent."""
    first, second = AsyncMock(), AsyncMock()
    first.get_resources_bulk.return_value = ()
    second.get_resources_bulk.return_value = (
        BatchItemResult("gw", AWAY, 200, scalar(AWAY, "on", options=("on", "off"))),
    )
    ready = [True]
    one = ClientWay(first, "gw", usable=lambda: ready[0])
    two = ClientWay(second, "gw")
    svc = WayWriteService([one, two])
    svc._way = two
    try:
        reading = await svc._client.get_resource("gw", AWAY)
    except PointTError:
        pytest.fail("the read went over another way than the chosen one")
    assert reading.value == "on" and first.get_resources_bulk.await_count == 0
    calls: list[bool] = []
    failing = AsyncMock()
    failing.put_resource_value.side_effect = SignInUnavailable("no sign-in")
    svc = WayWriteService([ClientWay(failing, "gw")])
    resource = scalar(AWAY, "off", options=("on", "off"))
    with pytest.raises(PointTError):
        await svc._put(
            WriteRequest("gw", AWAY, "on"), resource, lambda: calls.append(True)
        )
    assert calls == []


# ============================================================ RV-OA-6 round 2
async def test_oa_6_s16_under_o_no_lookup_starts_for_a_path_not_offered(
    hass: HomeAssistant,
) -> None:
    """OA-6-S16 (Plan 3.11, RV-OA-6 R2-W1): under the Open Web API the
    look-up of a circuit's temporary setpoint after a change to auto (P93)
    never starts for a path the access does not offer: no task, no attempt.
    The app's plant starts it as before."""
    temporary = "/heatingCircuits/hc1/temporaryRoomSetpoint"
    plant = owa_plant(hass, owa_gateway(scalar(temporary, 21.0)))
    assert plant.offered_path is not None and not plant.offered_path(temporary)
    plant.circuit_temporary_lookup.allow = lambda *_args: True
    plant._queue_circuit_temporary_lookup(HC_MODE, temporary, {})
    assert plant._manual_setpoint_tasks == {}
    assert temporary not in plant._manual_setpoint_attempted
    app = contract_coordinator(hass, owa_gateway(scalar(temporary, 21.0)))
    app.circuit_temporary_lookup.allow = lambda *_args: True
    app._queue_circuit_temporary_lookup(HC_MODE, temporary, {})
    task = app._manual_setpoint_tasks.pop(temporary)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert temporary in app._manual_setpoint_attempted


def _all_due(plant: Any) -> None:
    plant._next_update = dict.fromkeys(plant._poll_intervals, 0.0)
    plant._budget_progress.clear()
    plant._spread_progress.clear()


async def bulk_plant(
    hass: HomeAssistant, sim: SimulatedOpenWebApi, session: aiohttp.ClientSession
) -> tuple[Any, RequestGate, Sleeps]:
    """The coordinator on every reading of the simulator a bulk query reads
    (16, more than a read-back takes along), all of them due."""
    leaves = [
        path
        for path in sim.gateway.documents
        if path.count("/") > 1 and in_bulk_query(path)
    ]
    provider, client, gate = access(sim, session)
    gateway_id = sim.gateway.gateway_id
    resources: list[Resource] = []
    with request_purpose(Purpose.POLL_SETTINGS):
        for start in range(0, len(leaves), MAX_QUERY_PATHS):
            found = await client.get_resources_bulk(
                gateway_id, leaves[start : start + MAX_QUERY_PATHS]
            )
            resources += [item.resource for item in found if item.resource]
    sleeps = Sleeps(sim)
    plant = owa_plant(
        hass,
        ContractGateway(*resources, gateway_id=gateway_id),
        client=client,
        connection=Connection(provider, gate),
        sleep=sleeps,
    )
    plant._rebuild_poll_groups()
    _all_due(plant)
    return plant, gate, sleeps


async def test_oa_6_s17_a_read_back_takes_along_only_what_a_cycle_may_ask(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-6-S17 (Plan 3.10, RV-OA-6 R2-W2): a read-back takes along at most
    9 due readings (one query of 10 paths), none that is paused and none a
    bulk query does not read (OA-5a-FIX); a change whose policy has its own
    read-back plan takes nothing along. What was taken answers a cycle for
    15 s; an older value is asked again."""
    sim = open_web_api
    plant, _gate, sleeps = await bulk_plant(hass, sim, session)
    due_now = {path for paths in plant._paths_by_group.values() for path in paths}
    assert len(due_now) > MAX_QUERY_PATHS
    due = plant._due_reads()
    assert len(due) == MAX_QUERY_PATHS - 1
    # A paused reading is not taken along.
    plant._negative_until[due[0]] = coordinator_module.monotonic() + 600.0
    assert due[0] not in plant._due_reads()
    plant._negative_until.clear()
    # A policy with its own read-back plan takes nothing along.
    plant._write_service._above_target = lambda: True
    resource = plant.resources[AWAY]
    policy, wanted = other_value(resource, plant.control_context())
    own = replace(policy, read_back_delays=(5.0,))
    assess = writes_module.assess_control

    def assessed(resource: Resource, context: Any = None) -> Any:
        found = assess(resource, context)
        return replace(found, policy=own) if resource.path == AWAY else found

    before = len(sim.journal)
    with patch.object(writes_module, "assess_control", assessed):
        await async_set_control(plant, AWAY, wanted, own)
    sent = sim.journal[before:]
    assert [entry.method for entry in sent] == ["PUT", "GET"]
    assert sent[1].paths == (AWAY,) and sleeps.delays[-1] == 5.0
    assert plant._along == {}
    # Above the target: 9 taken along; on the clock of the cycles they
    # answer for 15 s (RV-OA-6 K5), an older one is asked again.
    clock = [1e6]
    with patch.object(coordinator_module, "monotonic", lambda: clock[0]):
        await set_control(plant, AWAY)
        assert len(plant._along) == MAX_QUERY_PATHS - 1
        young, old = list(plant._along)[:2]
        clock[0] += ALONG_VALID_SECONDS - 1.0
        before = len(sim.journal)
        with request_purpose(Purpose.POLL_CORE):
            first = await plant._async_read_chunk([young], (None,))
        assert sim.journal[before:] == [] and first[0].ok
        clock[0] += 2.0
        with request_purpose(Purpose.POLL_CORE):
            second = await plant._async_read_chunk([old], (None,))
    assert [entry.paths for entry in sim.journal[before:]] == [(old,)]
    assert second[0].ok and plant._along == {}
    # A reading no bulk query reads is never taken along.
    unoffered = "/system/basicInfo"
    assert not in_bulk_query(unoffered)
    plant.resources[unoffered] = scalar(unoffered, "info")
    plant._paths_by_group[PollGroup.CONTROL] = (
        unoffered,
        *plant._paths_by_group[PollGroup.CONTROL],
    )
    plant._next_update = dict.fromkeys(plant._poll_intervals, 1e12)
    plant._next_update[PollGroup.CONTROL] = 0.0
    plant._budget_progress.clear()
    plant._spread_progress.clear()
    control = plant._due_reads()
    assert control and len(control) < MAX_QUERY_PATHS - 1
    assert unoffered not in control


async def test_oa_6_s18_the_cycle_after_a_bundled_read_back_asks_less(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-6-S18 (Plan 3.10, RV-OA-6 R2-W2, R2-K1): a real read cycle after a
    change above the target of the writes asks only for what the read-back
    did not take along, in fewer bulk queries than without it (the readings
    taken along leave the cycle before its queries are formed, also when
    they would have shared a query with others); no path is asked twice."""
    sim = open_web_api
    plant, _gate, _sleeps = await bulk_plant(hass, sim, session)
    due = {path for paths in plant._paths_by_group.values() for path in paths}
    plant._write_service._above_target = lambda: True
    before = len(sim.journal)
    await set_control(plant, AWAY)
    along = set(plant._along)
    assert [entry.method for entry in sim.journal[before:]] == ["PUT", "GET"]
    assert len(along) == MAX_QUERY_PATHS - 1
    # Without the read-back the cycle needs ceil(16 / 10) = 2 queries.
    assert len(due) > MAX_QUERY_PATHS
    taken = {path: entry[0] for path, entry in plant._along.items()}
    before = len(sim.journal)
    snapshots = await plant._async_update_data_locked()
    cycle = sim.journal[before:]
    asked = [path for entry in cycle for path in entry.paths]
    assert [entry.method for entry in cycle] == ["GET"]
    assert set(asked) == due - along and len(asked) == len(set(asked))
    assert plant._along == {}
    assert all(snapshots[path].available for path in along)
    assert all(snapshots[path].resource == taken[path] for path in along)


async def test_oa_6_s19_a_skipped_control_is_checked_again_only_for_new_writes(
    hass: HomeAssistant,
) -> None:
    """OA-6-S19 (Plan 3.10, RV-OA-6 R2-K3): a control no access writes is
    skipped once; a new reading does not build the descriptions a second
    time for it. Once the accesses write other paths it is checked again
    and comes."""
    lifecycle = _Lifecycle()
    builds: list[int] = []

    def counted(resources: Any, context: Any) -> Any:
        builds.append(len(resources))
        return build_number_descriptions(resources, context)

    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    plant = owa_plant(hass, owa_gateway())
    plant.config_entry = entry
    added: list[Any] = []
    track_control_entities(lifecycle, plant, added.extend, counted, BoschBuderusNumber)
    assert len(builds) == 2
    assert MAX_FLOW not in {item.entity_description.resource_path for item in added}
    snapshot = plant.data[SETPOINT]
    plant.async_set_updated_data(
        {**plant.data, SETPOINT: replace(snapshot, resource=scalar(SETPOINT, 22.0))}
    )
    assert len(builds) == 3
    views = plant._views
    plant._views = (
        replace(views[0], gateway=replace(views[0].gateway, paths_write=None)),
        views[1],
    )
    plant.async_set_updated_data(
        {**plant.data, SETPOINT: replace(snapshot, resource=scalar(SETPOINT, 23.0))}
    )
    assert len(builds) == 5
    assert MAX_FLOW in {item.entity_description.resource_path for item in added}


async def test_oa_6_s20_readings_left_out_of_a_cycle_never_cost_a_request(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-6-S20 (Plan 3.10, NFR-ZU-05, RV-OA-6 R3-W1): three readings were
    taken along 14.5 s before a real read cycle; before each of its queries a
    waiting change goes first for 1 s, so they pass 15 s while it runs. They
    were left out of its queries when it formed them and answer it all the
    same: the cycle never asks more queries than without the bundling (2 for
    16 readings) and never asks for them."""
    sim = open_web_api
    plant, _gate, _sleeps = await bulk_plant(hass, sim, session)
    due = list(
        dict.fromkeys(
            path for paths in plant._paths_by_group.values() for path in paths
        )
    )
    assert len(due) > MAX_QUERY_PATHS
    clock = [1e6]
    kept = due[:3]
    plant._along = {path: (plant.resources[path], clock[0] - 14.5) for path in kept}

    async def a_change_goes_first() -> None:
        clock[0] += 1.0

    plant._give_way_to_writes = a_change_goes_first
    before = len(sim.journal)
    with patch.object(coordinator_module, "monotonic", lambda: clock[0]):
        snapshots = await plant._async_update_data_locked()
    cycle = sim.journal[before:]
    asked = [path for entry in cycle for path in entry.paths]
    assert clock[0] - (1e6 - 14.5) > ALONG_VALID_SECONDS
    assert len(cycle) <= -(-len(due) // MAX_QUERY_PATHS)
    assert set(asked) == set(due) - set(kept) and len(asked) == len(set(asked))
    assert all(snapshots[path].available for path in kept)
    assert all(snapshots[path].resource == plant.resources[path] for path in kept)
    assert plant._stock == {}


async def test_oa_6_s21_values_taken_along_stay_when_the_rest_of_a_query_fails(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-6-S21 (Plan 3.10, RV-OA-6 R3-K1): a query whose rest fails (rate
    limit) does not use up what was taken along for it: the value of the
    stock and the one taken along during the cycle go back and answer a
    later query without a request (15 s). What a cycle left in its stock
    goes back when the next one forms its queries."""
    sim = open_web_api
    plant, _gate, _sleeps = await bulk_plant(hass, sim, session)
    first, second, third = list(plant.resources)[:3]
    now = coordinator_module.monotonic()
    plant._along = {first: (plant.resources[first], now)}
    chunks = list(plant._cycle_chunks([first, third], MAX_QUERY_PATHS))
    assert chunks == [(first,), (third,)] and set(plant._stock) == {first}
    # A cycle that did not read its stock gives it back to the next one.
    chunks = list(plant._cycle_chunks([first, third], MAX_QUERY_PATHS))
    assert chunks == [(first,), (third,)] and set(plant._stock) == {first}
    # Taken along during the cycle (a change in between).
    plant._along[second] = (plant.resources[second], now)
    plant.client = AsyncMock()
    plant.client.get_resources_bulk.side_effect = RateLimited(30.0)
    with pytest.raises(RateLimited):
        await plant._async_read_chunk([first, second, third], (None, None, None))
    assert set(plant._along) == {first, second} and plant._stock == {}
    plant.client.get_resources_bulk.reset_mock(side_effect=True)
    results = await plant._async_read_chunk([first, second], (None, None))
    assert [item.path for item in results] == [first, second]
    assert all(item.ok for item in results)
    assert plant.client.get_resources_bulk.await_count == 0


async def test_oa_p19_the_main_interval_forms_the_first_queries(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-P-19: the paths of the groups with the main interval form the first
    queries of a cycle, ahead of readings of an hour deferred before them;
    so the settings of the main interval go in the request of the main
    readings, not in one of the settings the gate spaces by an hour."""
    plant, _gate, _sleeps = await bulk_plant(hass, open_web_api, session)
    plant._along = {}
    main = plant._group_interval(PollGroup.FAST)
    groups = plant._paths_by_group
    longer = [
        path
        for group, items in groups.items()
        if plant._group_interval(group) > main
        for path in items
    ]
    shortest = [
        *groups.get(PollGroup.FAST, ()),
        *groups.get(PollGroup.CONTROL, ()),
    ]
    assert longer and shortest
    chunks = list(plant._cycle_chunks([*longer, *shortest], 3))
    queried = [path for chunk in chunks for path in chunk]
    assert queried[: len(shortest)] == shortest, queried


def _only_settings_due(plant: Any) -> None:
    plant._next_update = dict.fromkeys(plant._poll_intervals, 1e12)
    plant._next_update[PollGroup.CONTROL] = 0.0
    plant._budget_progress.clear()
    plant._spread_progress.clear()


async def _away_taken_along(
    hass: HomeAssistant, sim: SimulatedOpenWebApi, session: aiohttp.ClientSession
) -> Any:
    """The plant whose read-back of a change of another setting (above the
    target of the writes) took the away mode along."""
    plant, _gate, _sleeps = await bulk_plant(hass, sim, session)
    _only_settings_due(plant)
    plant._write_service._above_target = lambda: True
    await set_control(plant, DHW_MODE)
    assert AWAY in plant._along
    plant._write_service._above_target = lambda: False
    _only_settings_due(plant)
    return plant


async def test_oa_6_s22_a_change_after_a_bundled_read_back_keeps_its_value(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-6-S22 (Plan 3.10, RV-OA-6 R4-W1): the read-back of an earlier
    change took the away mode along; the away mode is changed after it,
    before the next cycle. The cycle shows the confirmed new value (read
    from the server), not the one taken along before the change."""
    sim = open_web_api
    plant = await _away_taken_along(hass, sim, session)
    old = plant._along[AWAY][0].value
    await set_control(plant, AWAY)
    confirmed = plant.data[AWAY].resource.value
    assert confirmed != old
    # The cycle of the next period of the settings (within the 15 s).
    _only_settings_due(plant)
    before = len(sim.journal)
    snapshots = await plant._async_update_data_locked()
    asked = [path for entry in sim.journal[before:] for path in entry.paths]
    assert snapshots[AWAY].resource.value == confirmed
    assert AWAY in asked


async def test_oa_6_s23_a_change_while_a_cycle_runs_keeps_its_value(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-6-S23 (Plan 3.10, U-07, RV-OA-6 R4-W1): the away mode was taken
    along and is in the stock of a running cycle when a change of it waits
    for the lock; the cycle gives way to it. The rest of the cycle reads the
    away mode from the server after the change and shows the confirmed new
    value, not the one of its stock."""
    sim = open_web_api
    plant = await _away_taken_along(hass, sim, session)
    old = plant._along[AWAY][0].value
    async with plant._poll_yield.cycle():
        change = asyncio.ensure_future(set_control(plant, AWAY))
        for _ in range(200):
            if plant._poll_yield.writes_waiting:
                break
            await asyncio.sleep(0)
        assert plant._poll_yield.writes_waiting, "the change does not wait"
        snapshots = await plant._async_update_data_locked()
        assert change.done(), "the cycle did not give way to the change"
    await change
    confirmed = sim.gateway.documents[AWAY]["value"]
    assert confirmed != old
    assert snapshots[AWAY].resource.value == confirmed
    assert plant._stock == {}


async def test_oa_6_s24_the_stock_of_a_cycle_lapses_and_never_beats_a_younger_value(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-6-S24 (Plan 3.10, RV-OA-6 R4-K1): what a cycle left in its stock
    goes back with its read time and lapses after 15 s: a cycle after that
    asks for it. A value taken along later than the stock's (during the
    cycle, or between two cycles) wins against it."""
    sim = open_web_api
    plant, _gate, _sleeps = await bulk_plant(hass, sim, session)
    first, second, third = list(plant.resources)[:3]
    old = scalar(first, "old")
    young = scalar(first, "young")
    clock = [1e6]
    with patch.object(coordinator_module, "monotonic", lambda: clock[0]):
        plant._along = {first: (old, clock[0]), second: (old, clock[0])}
        list(plant._cycle_chunks([first, second, third], MAX_QUERY_PATHS))
        assert set(plant._stock) == {first, second}
        # Taken along during the cycle: the younger value answers.
        plant._along[first] = (young, clock[0] + 1.0)
        results = await plant._async_read_chunk([first], (None,))
        assert results[0].resource is young
        # Not read in that cycle; a younger value came between two cycles.
        plant._along[second] = (young, clock[0] + 2.0)
        chunks = list(plant._cycle_chunks([second, third], MAX_QUERY_PATHS))
        assert chunks == [(second,), (third,)] and plant._stock[second][0] is young
        # A cycle more than 15 s after the stock's read time asks for it.
        plant._stock = {third: (old, clock[0])}
        clock[0] += ALONG_VALID_SECONDS + 1.0
        chunks = list(plant._cycle_chunks([third], MAX_QUERY_PATHS))
        assert chunks == [(third,)] and plant._stock == {}
        before = len(sim.journal)
        with request_purpose(Purpose.POLL_CORE):
            asked = await plant._async_read_chunk([third], (None,))
    assert [entry.paths for entry in sim.journal[before:]] == [(third,)]
    assert asked[0].ok and asked[0].resource is not old


async def test_oa_6_s25_the_follow_up_reads_of_a_change_ask_the_server(
    hass: HomeAssistant, open_web_api: SimulatedOpenWebApi, session
) -> None:
    """OA-6-S25 (Plan 3.10, P03.4, RV-OA-6 R5-W1): the read-back of an
    earlier change took the manual setpoint along; then the mode of the
    circuit is changed. The coordinator reads the values the change moves
    after it (the setpoint of the circuit): the cycle after the change asks
    the server for the setpoint and does not answer it with the value taken
    along before the change; nothing taken along before survives a sent
    change."""
    sim = open_web_api
    plant, _gate, _sleeps = await bulk_plant(hass, sim, session)
    _only_settings_due(plant)
    plant._write_service._above_target = lambda: True
    await set_control(plant, DHW_MODE)
    assert SETPOINT in plant._along
    taken = plant._along[SETPOINT][0]
    plant._write_service._above_target = lambda: False
    await set_control(plant, HC_MODE)
    assert SETPOINT in plant._zone_follow_up
    before = len(sim.journal)
    snapshots = await plant._async_update_data_locked()
    asked = [path for entry in sim.journal[before:] for path in entry.paths]
    assert SETPOINT in asked
    assert snapshots[SETPOINT].resource is not taken
    assert plant._along == {} and plant._stock == {}
