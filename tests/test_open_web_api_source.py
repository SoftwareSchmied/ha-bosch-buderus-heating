"""OA-5a: the runtime source of an Open Web API binding
(managed_open_web_api.OpenWebApiSource) in Home Assistant.

The entries are synthetic (tests/models/configuration_model.py, the key a
marker); the network is a spy that never answers or refuses; nothing is
sent to the Open Web API, a cloud or a heating. The registry row
offers the kind since OA-ON; these tests switch it on themselves.
"""

from __future__ import annotations

import asyncio
import contextlib
import time
from datetime import timedelta
from typing import Any
from unittest.mock import Mock, patch

import aiohttp
import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating import managed_open_web_api
from custom_components.bosch_buderus_heating.connection_runtime import (
    ConnectionPhase,
    SourceFailure,
)
from custom_components.bosch_buderus_heating.const import CONF_POLLING_PROFILE, DOMAIN
from custom_components.bosch_buderus_heating.discovery_inventory import (
    DiscoveryInventory,
    discovery_inventory,
)
from custom_components.bosch_buderus_heating.local_selection import eligible_path
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    CONFIRM_RETRY_SECONDS,
    REBUILD_DISCOVERY,
    OpenWebApiConnection,
    OpenWebApiCoordinator,
    OpenWebApiSource,
)
from custom_components.bosch_buderus_heating.open_web_api.client import (
    OPEN_WEB_API_BASE_URL,
    OpenWebApiClient,
    in_bulk_query,
)
from custom_components.bosch_buderus_heating.open_web_api.discovery import (
    DiscoveryResult,
    OpenWebApiDiscovery,
    PlantShape,
)
from custom_components.bosch_buderus_heating.open_web_api.policy import FALLBACK_QUOTA
from custom_components.bosch_buderus_heating.open_web_api.provider import (
    OpenWebApiResourceClient,
)
from custom_components.bosch_buderus_heating.platform_gate import PlatformGate
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.exceptions import ApiKeyRejected
from custom_components.bosch_buderus_heating.pointt.models import BatchItemResult
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.read_plan import (
    ExplicitMode,
    PairedReads,
    PauseOwner,
    apply_read_plan,
    daily_requests,
    open_web_api_read_plan,
    recordings_per_day,
)
from custom_components.bosch_buderus_heating.request_gate import Purpose
from custom_components.bosch_buderus_heating.storage_compat import KNOWN_MAX_MINOR
from tests.ha_test_helpers import MockConfigEntry, async_fire_time_changed
from tests.helpers.background import hold_until_waited, released, until
from tests.helpers.cloud_kind import open_web_api_row
from tests.helpers.legacy_loader.bosch_buderus_heating import (
    configuration as legacy_configuration,
)
from tests.helpers.mode_harness import mode_harness
from tests.models.configuration_model import stored_entry
from tests.test_cloud_polling_plan import _capture
from tests.test_managed_open_web_api import _connection, _runtime
from tests.test_mode_harness import TABLE, VARIANTS, _run_row
from tests.test_open_web_api_discovery import described
from tests.test_request_gate import exchange, rate

# At most this many requests to the Open Web API when the entry starts
# (OA-M-15, AK-38).
START_REQUESTS = 10
# Paired readings a control or a calculation reads from the cloud: the cloud
# reads them in OL too (coordinator._CLOUD_COPY_IN_USE), so the plan counts
# them (OA-5a-N4).
_READ_FROM_THE_CLOUD = frozenset(
    {
        "/dhwCircuits/dhw1/currentSetpoint",
        "/heatingCircuits/hc1/currentSuWiMode",
        "/heatSources/systemPressure",
    }
)


def _entry(hass: HomeAssistant, constellation: str = "O") -> tuple[Any, str, str]:
    data, options = stored_entry(constellation)
    bindings: dict[str, Any] = data["bindings"]  # type: ignore[assignment]
    binding_id, binding = next(
        (key, value)
        for key, value in bindings.items()
        if value["locator"]["value"] and value.get("adapter") != "k40_local"
    )
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Heating",
        version=4,
        minor_version=KNOWN_MAX_MINOR,
        data=data,
        options=options,
    )
    entry.add_to_hass(hass)
    return entry, binding_id, binding["locator"]["value"]


async def _inventory(hass: HomeAssistant, entry: Any, gateway_id: str) -> int:
    inventory = discovery_inventory(hass, entry.entry_id)
    await inventory.async_load()
    resources = _capture()
    inventory.record(Gateway(gateway_id, device_type="k40"), resources)
    return len(resources)


@pytest.mark.parametrize("catalogs", ["loaded", "held"])
async def test_oa_i27_the_entry_loads_from_the_inventory_while_the_api_hangs(
    hass: HomeAssistant,
    enable_custom_integrations,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    catalogs: str,
) -> None:
    """OA-I-27 (M-70, AK-58): with every request of the Open Web API hanging
    the entry is loaded in less than 10 s: the source starts from the stored
    inventory without waiting for the list of gateways or a first read; its
    entities exist at once, the list and the first read go on in the
    background. An unload while they hang cancels them (RV-OA-5a K2), the
    flight of the list of gateways included (OA-5a-N2). The
    platforms carry the coordinator of the Open Web API: no platform fails
    on its resource client, which has no request counts (RV-OA-5a-2 W3).
    Variant "held": the catalogs load only once the test waits for the
    source, as with a slow import executor; a check right after the setup
    then fails every time (RV-FIX-TH round 6 W1)."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    held = hold_until_waited(
        monkeypatch, managed_open_web_api, "async_web_catalogs", hold=catalogs == "held"
    )
    entry, binding_id, gateway_id = _entry(hass)
    assert await _inventory(hass, entry, gateway_id) > 10
    release = asyncio.Event()
    calls: list[Any] = []

    async def hang(self: Any, *args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        await release.wait()
        raise aiohttp.ClientConnectionError("released")

    flights = _flights(monkeypatch)

    with patch.object(aiohttp.ClientSession, "_request", hang):
        # Everything up to the end of the flights stays within the fake of
        # the network: a flight that outlived it would reach the network
        # (RV-OA-6 round 5, i27).
        try:
            started = time.monotonic()
            setup = asyncio.ensure_future(
                hass.config_entries.async_setup(entry.entry_id)
            )
            done, _pending = await asyncio.wait({setup}, timeout=10)
            if not done:
                release.set()
                await setup
            assert done, "the setup waited for the Open Web API"
            assert setup.result()
            await asyncio.sleep(0)
            assert time.monotonic() - started < 10
            names = {"home_comfort_first_read", "home_comfort_open_web_api_gateways"}

            def waiting() -> list[str]:
                return [
                    task.get_name()
                    for task in asyncio.all_tasks()
                    if task.get_name() in names and not task.done()
                ] + ["the list of gateways" for item in flights if not item.done()]

            def registered_now() -> list[Any]:
                return [
                    item
                    for item in er.async_get(hass).entities.values()
                    if item.config_entry_id == entry.entry_id
                ]

            # The source starts in the background after the setup (FIX-TH
            # R2-W4); every request still hangs, so whatever it reaches it
            # reached without an answer of the Open Web API.
            await until(
                hass,
                lambda: (
                    released(held)
                    and isinstance(
                        entry.runtime_data.connections.source_driver(binding_id),
                        OpenWebApiSource,
                    )
                    and any(item.domain == "sensor" for item in registered_now())
                    and calls
                    and waiting()
                ),
                "the source did not start from the inventory while the requests hang",
            )
            driver = entry.runtime_data.connections.source_driver(binding_id)
            assert isinstance(driver, OpenWebApiSource)
            coordinator = driver.coordinator
            assert isinstance(coordinator, OpenWebApiCoordinator)
            assert coordinator.startup_mode == "inventory"
            assert coordinator.read_plan.start_from_inventory
            registered = registered_now()
            assert registered
            assert [item for item in registered if item.domain == "sensor"]
            failed_platforms = [
                record.getMessage()
                for record in caplog.records
                if record.levelname in ("ERROR", "CRITICAL")
                and "platform" in record.getMessage()
            ]
            assert failed_platforms == []
            assert calls  # the list (and the first read) wait in the background
            assert waiting()
            assert flights  # the list of gateways was asked
            # RV-OA-5a K2: a reload while they hang leaves no task of the
            # source; the list nobody waits for any more is cancelled
            # (OA-5a-N2).
            try:
                await asyncio.wait_for(
                    hass.config_entries.async_unload(entry.entry_id), timeout=10
                )
            except TimeoutError:
                pytest.fail("the unload waited for the hanging requests")
            for _ in range(3):
                await asyncio.sleep(0)
            assert waiting() == []
            assert all(item.cancelled() for item in flights)
        finally:
            release.set()
            held.set()
            if entry.state is ConfigEntryState.LOADED:
                await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()
            # Only the clean-up after a failure: the checks stand above.
            with contextlib.suppress(AssertionError):
                await until(
                    hass,
                    lambda: all(item.done() for item in flights),
                    "a flight of the list of gateways did not end",
                )


def _flights(
    monkeypatch: pytest.MonkeyPatch, go: asyncio.Event | None = None
) -> list[asyncio.Task[Any]]:
    """The flights of the list of gateways (``PlatformGate._request``), each
    with its task; with ``go`` each waits for it before it is admitted and
    asks, as under load (OA-5a-N2)."""
    flights: list[asyncio.Task[Any]] = []
    original = PlatformGate._request

    async def request(self: Any, purpose: Purpose) -> Any:
        task = asyncio.current_task()
        assert task is not None
        flights.append(task)
        if go is not None:
            await go.wait()
        return await original(self, purpose)

    monkeypatch.setattr(PlatformGate, "_request", request)
    return flights


async def test_oa_5a_n2_s03_an_unload_cancels_the_list_nobody_waits_for(
    hass: HomeAssistant,
    enable_custom_integrations,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-N2-S03 (RV-OA-6 round 5, i27): the list of gateways is held
    before it is admitted and sent, as under load; meanwhile the entry is
    unloaded. Its flight has no waiter left and is cancelled with the last
    one: when the hold ends after the fake of the network is gone, nothing
    reaches aiohttp (a spy stands in, so nothing reaches the network)."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    entry, binding_id, gateway_id = _entry(hass)
    await _inventory(hass, entry, gateway_id)
    go = asyncio.Event()
    flights = _flights(monkeypatch, go)
    release = asyncio.Event()
    late: list[Any] = []

    async def hang(self: Any, *args: Any, **kwargs: Any) -> Any:
        await release.wait()
        raise aiohttp.ClientConnectionError("released")

    async def after(self: Any, *args: Any, **kwargs: Any) -> Any:
        late.append(args)
        raise aiohttp.ClientConnectionError("after the unload")

    try:
        with patch.object(aiohttp.ClientSession, "_request", hang):
            assert await asyncio.wait_for(
                hass.config_entries.async_setup(entry.entry_id), timeout=10
            )
            await until(
                hass,
                lambda: (
                    isinstance(
                        entry.runtime_data.connections.source_driver(binding_id),
                        OpenWebApiSource,
                    )
                    and flights
                ),
                "the source did not ask for the list of gateways",
            )
            assert not any(item.done() for item in flights)
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()
        with patch.object(aiohttp.ClientSession, "_request", after):
            go.set()
            await until(
                hass,
                lambda: all(item.done() for item in flights),
                "a flight of the list of gateways did not end",
            )
            await hass.async_block_till_done()
            assert late == []
            assert all(item.cancelled() for item in flights)
    finally:
        go.set()
        release.set()
        await hass.async_block_till_done()


async def test_oa_f01_a_rejected_key_in_a_cycle_asks_home_assistant_once(
    hass: HomeAssistant, enable_custom_integrations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-F-01, OA-I-10 (rest of OA-4a, M-17): a key the provider rejects in
    a cycle of the coordinator ends the source through SourceUpdates with
    "sign-in required"; Home Assistant's reauthentication of the access
    starts exactly once, also after further cycles."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    entry, binding_id, gateway_id = _entry(hass)
    await _inventory(hass, entry, gateway_id)
    reauths: list[Any] = []

    async def refuse(self: Any, *args: Any, **kwargs: Any) -> Any:
        raise aiohttp.ClientConnectionError("no network in tests")

    async def rejected(*args: Any, **kwargs: Any) -> Any:
        raise ApiKeyRejected("invalid")

    with (
        patch.object(aiohttp.ClientSession, "_request", refuse),
        patch.object(OpenWebApiResourceClient, "get_resources_bulk", rejected),
        patch.object(OpenWebApiResourceClient, "get_resource", rejected),
    ):
        init = hass.config_entries.flow.async_init

        async def counted(
            handler: str, *, context: Any = None, data: Any = None
        ) -> Any:
            if (context or {}).get("source") == "reauth":
                reauths.append(context.get("connection_id"))
            return await init(handler, context=context, data=data)

        monkeypatch.setattr(hass.config_entries.flow, "async_init", counted)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        runtime = entry.runtime_data.connections
        # The first read in the background met the rejected key: the source
        # ended through SourceUpdates with "sign-in required" (the access
        # runs in the background: wait for it, FIX-TH R2-W4).
        connection_id = runtime.snapshot.bindings[binding_id].connection_id
        await until(
            hass,
            lambda: (
                runtime.connection_phase(connection_id) is ConnectionPhase.AUTH_REQUIRED
                and reauths
            ),
            "the rejected key did not end in sign-in required with a reauthentication",
        )
        assert runtime.connection_phase(connection_id) is ConnectionPhase.AUTH_REQUIRED
        assert runtime.source_driver(binding_id) is None
        assert len(reauths) == 1, reauths
        assert reauths == [connection_id]
        await hass.async_block_till_done()
        assert len(reauths) == 1
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


def test_oa_5a_s09_a_confirmation_held_back_is_planned_again() -> None:
    """OA-5a-S09 (RV-OA-4a K-4): a held 401 whose confirmation could not be
    sent (the gate held it back) plans its timer again, not before
    CONFIRM_RETRY_SECONDS; a confirmed or ended hold plans nothing more."""
    hass = Mock()
    connection = _connection(_runtime(), hass)
    state = {"holding": True, "due": 0.0}

    async def confirm() -> bool:
        return True

    class Provider:
        permission = "unknown"

        @property
        def holding(self) -> bool:
            return state["holding"]

        def confirmation_in(self) -> float:
            return state["due"]

        async def async_confirm_key(self) -> bool:
            return await confirm()

    connection.provider = Provider()  # type: ignore[assignment]
    connection._schedule_confirmation()
    delay, fire = hass.loop.call_later.call_args.args
    assert delay == pytest.approx(0.1)
    fire()
    coroutine = hass.async_create_background_task.call_args.args[0]
    asyncio.run(coroutine)
    assert hass.loop.call_later.call_args.args[0] == pytest.approx(
        CONFIRM_RETRY_SECONDS + 0.1
    )
    state["holding"] = False
    fire = hass.loop.call_later.call_args.args[1]
    fire()
    asyncio.run(hass.async_create_background_task.call_args.args[0])
    assert hass.loop.call_later.call_count == 2


async def test_oa_5a_n2_s04_closing_the_access_cancels_its_confirmation() -> None:
    """OA-5a-N2-S04: a confirmation of a held 401 that is running when the
    access closes (unload, removal, a new key) is cancelled with it; it does
    not stay a waiter of the list of gateways after the unload."""
    loop = asyncio.get_running_loop()
    hass = Mock()
    tasks: list[asyncio.Task[Any]] = []

    def background(coroutine: Any, name: str, eager_start: bool = True) -> Any:
        task = loop.create_task(coroutine, name=name)
        tasks.append(task)
        return task

    hass.async_create_background_task.side_effect = background
    connection = _connection(_runtime(), hass)
    asked = asyncio.Event()
    release = asyncio.Event()

    class Provider:
        permission = "unknown"
        holding = True

        def confirmation_in(self) -> float:
            return 0.0

        async def async_confirm_key(self) -> bool:
            asked.set()
            await release.wait()
            return True

    connection.provider = Provider()  # type: ignore[assignment]
    connection._schedule_confirmation()
    hass.loop.call_later.call_args.args[1]()
    await asked.wait()
    await connection.close()
    for _ in range(3):
        await asyncio.sleep(0)
    release.set()
    assert len(tasks) == 1
    assert tasks[0].cancelled()


async def test_oa_5a_s10_the_source_is_dark_and_computes_its_plan_when_built(
    hass: HomeAssistant,
) -> None:
    """OA-5a-S10 (RV-OA-5a W2, W4): a binding starts its source only once the
    registry row offers the kind. The plan of its coordinator is computed by
    the source: the profile of the access in the configuration of the
    runtime, the paths of the stored inventory the positive list offers, q
    of the gateway (the pin without a header). q halved builds a plan with
    intervals at least as long (OA-U-35); with local readings (OL) the
    paired readings are not counted and a day stays at or below 0.25 q with
    the recordings and the reserve, without counting anything by hand
    (OA-P-02)."""
    runtime = _runtime()
    for item in runtime.snapshot.bindings.values():
        item.target_id, item.adapter = "plant", "cloud"  # no local access
    settings = runtime.snapshot.to_options()["connections"]["owa"]
    settings[CONF_POLLING_PROFILE] = "cloud_friendly"
    connection = _connection(runtime, hass)
    # The registry row offers the kind since OA-ON; switched dark (B-101)
    # the binding starts no source.
    with (
        patch.object(managed_open_web_api, "source_offered", lambda: False),
        pytest.raises(SourceFailure),
    ):
        connection.source("plant-1", Mock())
    assert managed_open_web_api.source_offered()
    source = connection.source("plant-1", Mock(target_id="plant"))
    assert isinstance(source, OpenWebApiSource)
    connection.catalogs = await managed_open_web_api.async_web_catalogs(hass)
    gateway = Gateway("100000001", device_type="k40")
    inventory = DiscoveryInventory(hass, "entry-1")
    resources = _capture()
    inventory.record(gateway, resources)
    source._inventory = inventory
    catalog = connection.catalog(gateway)
    assert catalog is not None
    stored = inventory.resources(gateway.gateway_id)
    offered = [path for path in stored if catalog.allows("GET", path)]
    counts = source.plan_counts(gateway)
    assert offered and sum(counts.values()) == len(offered)
    assert connection.quota(gateway.gateway_id) == 1000
    plan = source.read_plan(gateway)
    friendly = open_web_api_read_plan("cloud_friendly", local=False)
    assert plan == apply_read_plan(friendly, counts, 1000)
    assert plan.recovery.pause_owner is PauseOwner.GATE
    assert plan.explicit_mode is ExplicitMode.REPLACE_NEXT_CYCLE
    settings[CONF_POLLING_PROFILE] = "standard"
    full = source.read_plan(gateway)
    with patch.object(connection, "quota", return_value=500):
        halved = source.read_plan(gateway)
    assert halved.intervals[PollGroup.HOURLY] > full.intervals[PollGroup.HOURLY]
    assert all(halved.intervals[key] >= full.intervals[key] for key in full.intervals)
    paired = [path for path in offered if eligible_path(path)]
    with patch.object(managed_open_web_api, "LocalSelection") as local:
        local.return_value.has_local_access = True
        # The local inventory gives every paired reading (OA-5a-N4: only
        # those count off that the cloud skips, local_skipped).
        local.return_value.offered_paths.return_value = frozenset(paired)
        local_counts = source.plan_counts(gateway)
        ol = source.read_plan(gateway)
    skipped = [
        path
        for path in paired
        if not stored[path].metadata.writable and path not in _READ_FROM_THE_CLOUD
    ]
    assert skipped and sum(local_counts.values()) == len(offered) - len(skipped)
    assert ol.paired_reads is PairedReads.SKIP_WHILE_LOCAL
    day = (
        daily_requests(ol.intervals, local_counts, ol.max_batch)
        + recordings_per_day(ol)
        + ol.quota_reserve * 1000
    )
    assert day <= 0.25 * 1000
    coordinator = object.__new__(OpenWebApiCoordinator)
    coordinator._plan = plan
    assert coordinator.plan_for("standard") is plan


@pytest.mark.parametrize("shape", ["A", "AL"])
async def test_oa_i14_oa_f23_without_an_open_web_api_access_nothing_asks_it(
    hass: HomeAssistant,
    enable_custom_integrations,
    monkeypatch: pytest.MonkeyPatch,
    shape: str,
) -> None:
    """OA-I-14 (M-20), OA-F-23 (dark): an entry with the app cloud (A) or the
    app cloud and the local access (AL) and no Open Web API access sends no
    request to the Open Web API, also while the app cloud fails and pauses
    (its sign-in unreachable here); no client, no gate of the Open Web API is
    built and the connections stay those of the entry."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    data, options = stored_entry(shape)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Heating",
        version=4,
        minor_version=KNOWN_MAX_MINOR,
        data=data,
        options=options,
    )
    entry.add_to_hass(hass)
    urls: list[str] = []
    built: list[Any] = []

    async def refuse(self: Any, method: str, url: Any, *args: Any, **kw: Any) -> Any:
        urls.append(str(url))
        raise aiohttp.ClientConnectionError("no network in tests")

    client_class = managed_open_web_api.OpenWebApiClient

    def spy(*args: Any, **kwargs: Any) -> Any:
        built.append(args)
        return client_class(*args, **kwargs)

    monkeypatch.setattr(managed_open_web_api, "OpenWebApiClient", spy)
    with patch.object(aiohttp.ClientSession, "_request", refuse):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        # The app cloud connects in the background (FIX-TH R2-W4): the checks
        # below mean something only once it asked.
        await until(hass, lambda: urls, "the app cloud was not asked")
        for _ in range(3):
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=20))
            await hass.async_block_till_done()
        runtime = entry.runtime_data.connections
        kinds = {item.kind for item in runtime.snapshot.connections.values()}
        assert managed_open_web_api.OPEN_WEB_API_KIND not in kinds
        assert built == []
        assert managed_open_web_api.GATE not in hass.data
        assert urls  # the app cloud was asked (and refused)
        assert not any(url.startswith(OPEN_WEB_API_BASE_URL) for url in urls)
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_oa_5a_ol_without_inventory_shows_the_local_plant_while_the_api_fails(
    hass: HomeAssistant,
    enable_custom_integrations,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """OA-5a (RV-OA-5a-2, found by the mode harness in OL): with a local
    access, no stored inventory and the list of gateways failing for a
    temporary reason, the source of the Open Web API builds the local plant
    view (2A) with its own resource client; before, the view asked the
    connection for sign-in tokens the Open Web API does not have and the
    source failed with an AttributeError. No platform fails on the view and
    no request sensor of the app's kind is made for the access (RV-OA-5a-2
    W3; its own request and quota sensors are OA-UX1)."""
    from custom_components.bosch_buderus_heating import managed_local_plant

    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    entry, _binding_id, _gateway_id = _entry(hass, "OL")
    built: list[Any] = []
    failed: list[BaseException] = []
    build = managed_local_plant.async_build_local_plant

    async def spy(host: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            coordinator = await build(host, *args, **kwargs)
        except Exception as err:
            failed.append(err)
            raise
        built.append((host, coordinator))
        return coordinator

    async def refuse(self: Any, *args: Any, **kwargs: Any) -> Any:
        raise aiohttp.ClientConnectionError("no network in tests")

    monkeypatch.setattr(managed_local_plant, "async_build_local_plant", spy)
    with patch.object(aiohttp.ClientSession, "_request", refuse):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        # The source starts in the background (FIX-TH R2-W4).
        await until(
            hass,
            lambda: built or failed,
            "the source did not ask for the local plant view",
        )
        assert failed == []
        assert built, "the source did not ask for the local plant view"
        host, coordinator = built[0]
        assert isinstance(host, OpenWebApiSource)
        assert coordinator is not None
        assert isinstance(coordinator.client, OpenWebApiResourceClient)
        assert not hasattr(coordinator.client, "metrics")
        errors = [
            record.getMessage()
            for record in caplog.records
            if record.levelname in ("ERROR", "CRITICAL")
        ]
        assert not [text for text in errors if "platform" in text], errors
        registered = [
            item
            for item in er.async_get(hass).entities.values()
            if item.config_entry_id == entry.entry_id
        ]
        assert not [item for item in registered if "request_metrics" in item.unique_id]
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_oa_5a_the_cycle_rebuilds_after_the_discovery_and_holds_once_a_day(
    hass: HomeAssistant,
    enable_custom_integrations,
    monkeypatch: pytest.MonkeyPatch,
    freezer: Any,
) -> None:
    """RV-OA-5a-2 W1 (S14, OA-I-23 in the real cycle): the coordinator of a
    started source reads through its cycle (async_refresh); the first
    complete discovery with other paths per group leads, after the cycle, to
    exactly one new start of the source for a new plan (REBUILD_DISCOVERY);
    each cycle asks the inventory to hold the unoffered descriptions of the
    registered entities once a day: again only after a day."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    entry, binding_id, gateway_id = _entry(hass)
    await _inventory(hass, entry, gateway_id)
    resources = _capture()
    gateway = Gateway(gateway_id, device_type="k40")
    second = {
        path.replace("/hc1/", "/hc2/"): resource
        for path, resource in resources.items()
        if path.startswith("/heatingCircuits/hc1/")
    }
    assert second

    async def refuse(self: Any, *args: Any, **kwargs: Any) -> Any:
        raise aiohttp.ClientConnectionError("no network in tests")

    async def answer(
        self: Any, gateway: str, paths: Any, **_options: Any
    ) -> tuple[BatchItemResult, ...]:
        return tuple(
            BatchItemResult(gateway, path, 200, resource=resources[path])
            if path in resources
            else BatchItemResult(gateway, path, 404)
            for path in paths
        )

    async def gateways(self: Any) -> tuple[Gateway, ...]:
        return (gateway,)

    runs: list[bool] = []

    async def discover(self: Any, *, fresh: bool = False) -> DiscoveryResult:
        runs.append(fresh)
        return DiscoveryResult("complete", found=second, shape=PlantShape(2, 1))

    rebuild = Mock(return_value=True)
    held: list[tuple[str, ...]] = []
    hold = DiscoveryInventory.hold_unoffered

    def spy(self: Any, gateway: str, paths: Any, offered: Any) -> Any:
        paths = tuple(paths)
        held.append(paths)
        return hold(self, gateway, paths, offered)

    monkeypatch.setattr(OpenWebApiConnection, "rebuild_read_plan", rebuild)
    monkeypatch.setattr(OpenWebApiConnection, "gateways", gateways)
    monkeypatch.setattr(OpenWebApiDiscovery, "async_run", discover)
    monkeypatch.setattr(DiscoveryInventory, "hold_unoffered", spy)
    # The captured plant would start a setpoint recovery (it waits seconds).
    monkeypatch.setattr(
        OpenWebApiCoordinator,
        "_queue_manual_setpoint_recovery",
        lambda self, *args, **kwargs: None,
    )
    with (
        patch.object(aiohttp.ClientSession, "_request", refuse),
        patch.object(OpenWebApiResourceClient, "get_resources_bulk", answer),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        # The source and its first cycle run in the background (FIX-TH R2-W4).
        await until(
            hass,
            lambda: (
                getattr(
                    entry.runtime_data.connections.source_driver(binding_id),
                    "coordinator",
                    None,
                )
                is not None
                and held
            ),
            "the source did not start and run its first cycle",
        )
        driver = entry.runtime_data.connections.source_driver(binding_id)
        coordinator = driver.coordinator
        assert isinstance(coordinator, OpenWebApiCoordinator)
        rebuild.reset_mock()
        held.clear()
        coordinator._held_at = None
        await coordinator._discover_resources()
        rebuild.assert_not_called()  # not within the discovery
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        rebuild.assert_called_once_with(binding_id, REBUILD_DISCOVERY)
        assert len(held) == 1 and held[0], held
        await coordinator.async_refresh()
        assert len(held) == 1  # once a day
        rebuild.assert_called_once()
        freezer.tick(timedelta(days=1, seconds=1))
        await coordinator.async_refresh()
        assert len(held) == 2
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.parametrize("shape", ["O", "OL"])
async def test_oa_m_07_m_08_back_and_forth_keeps_the_entities_and_the_budget(
    hass: HomeAssistant,
    enable_custom_integrations,
    monkeypatch: pytest.MonkeyPatch,
    shape: str,
) -> None:
    """OA-M-07, OA-M-15 (AK-38) and OA-M-08 (AK-39), the parts of the
    running source (RV-W4 W3): an O entry starts from its inventory with at
    most 10 requests to the Open Web API (each fails at once here); after
    going back to a released version (its loader stores the entry as it
    loaded it) and up again the entry starts with the same entity IDs and
    again at most 10 requests, and the budget of the gateway comes from the
    store of the request gate: the requests booked before the reload are
    booked after it and the tokens left are those of the last answer.
    (Restoring from the file after a restart of Home Assistant is OA-U-15.)
    OL (AK-39, a restored backup started again): the same entity IDs (one
    driver per access and one source per binding: OA-M-08)."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    entry, binding_id, gateway_id = _entry(hass, shape)
    await _inventory(hass, entry, gateway_id)
    sent: list[str] = []

    async def offline(self: Any, method: str, url: Any, *args: Any, **kw: Any) -> Any:
        sent.append(str(url))
        raise aiohttp.ClientConnectionError("no network in tests")

    def entity_ids() -> list[str]:
        return sorted(
            item.entity_id
            for item in er.async_get(hass).entities.values()
            if item.config_entry_id == entry.entry_id
        )

    def started() -> bool:
        # The source starts from its inventory in the background (FIX-TH
        # R2-W4): its entities exist and it serves the stored data.
        runtime = entry.runtime_data.connections
        return bool(entity_ids()) and runtime.source_data(binding_id) is not None

    with patch.object(aiohttp.ClientSession, "_request", offline):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await until(hass, started, "the source did not start from its inventory")
        first = entity_ids()
        assert first
        assert len(sent) <= START_REQUESTS, sent
        runtime = entry.runtime_data.connections
        connection_id = runtime.snapshot.bindings[binding_id].connection_id
        connection = runtime.connection_driver(connection_id)
        assert isinstance(connection, OpenWebApiConnection)
        assert connection.quota(gateway_id) == FALLBACK_QUOTA
        gate = connection.gate
        assert gate is not None and gate.view(gateway_id) is not None
        answered = await exchange(
            gate,
            scope=gateway_id,
            purpose=Purpose.PROBE_USER,
            path="/system/basicInfo",
            headers=rate(400),
        )
        assert answered == "admitted"
        before = gate.view(gateway_id)
        assert before is not None and before.book.get(Purpose.PROBE_USER)
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
        old = legacy_configuration.load_configuration(
            entry.entry_id,
            dict(entry.data),
            dict(entry.options),
            version=4,
            minor_version=KNOWN_MAX_MINOR,
        )
        assert (old.to_data(), old.to_options()) == (
            dict(entry.data),
            dict(entry.options),
        )
        hass.config_entries.async_update_entry(
            entry, data=old.to_data(), options=old.to_options()
        )
        sent.clear()
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        await until(hass, started, "the source did not start again from its inventory")
        assert entity_ids() == first
        assert len(sent) <= START_REQUESTS, sent
        runtime = entry.runtime_data.connections
        for step in range(1, 6):
            connection = runtime.connection_driver(connection_id)
            if isinstance(connection, OpenWebApiConnection) and connection.provider:
                break
            # The access starts anew after its retry time (offline here).
            async_fire_time_changed(hass, dt_util.utcnow() + timedelta(minutes=step))
            await hass.async_block_till_done()
        assert isinstance(connection, OpenWebApiConnection)
        # The access builds its gate (and with it what the store kept) for
        # its first request, also while its source waits for a new start.
        connection.resource_client(gateway_id)
        gate = connection.gate
        after = None if gate is None else gate.view(gateway_id)
        assert after is not None, "the budget of the gateway was not restored"
        assert after.book.get(Purpose.PROBE_USER) == pytest.approx(
            before.book[Purpose.PROBE_USER]
        ), (before.book, after.book)
        # The tokens left are those of the answer before the reload (a=400),
        # not a fresh budget of the pin.
        assert after.available == pytest.approx(before.available, abs=5)
        assert after.available < FALLBACK_QUOTA / 2
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


_FIX_TH_ROWS = {t.row: t for t in TABLE + VARIANTS}


@pytest.mark.usefixtures("socket_enabled")
@pytest.mark.parametrize("row", ["T02", "T04", "T12", "T20"])
async def test_oa_5a_fix_no_bulk_query_holds_a_single_path(
    hass: HomeAssistant,
    enable_custom_integrations,
    hass_storage: dict[str, Any],
    tmp_path: Any,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    row: str,
) -> None:
    """OA-5a-FIX (FIX-TH): with the source switched on (only here) the rows
    of the mode harness that FIX-TH saw failing run in real cycles against
    the simulator: ``/system/basicInfo`` and the paths under
    ``/recordings`` (read alone by the discovery, so they are resources of
    the plant) never go into a bulk query of a cycle, also not in the
    refresh after a write; no cycle fails on them."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    asked: list[str] = []
    query = OpenWebApiClient.query

    async def spy(self: Any, gateway_id: str, paths: Any, **options: Any) -> Any:
        asked.extend(paths)
        return await query(self, gateway_id, paths, **options)

    monkeypatch.setattr(OpenWebApiClient, "query", spy)
    await _run_row(hass, hass_storage, tmp_path, caplog, _FIX_TH_ROWS[row])
    assert asked, "no cycle read through the Open Web API"
    assert [path for path in asked if not in_bulk_query(path)] == []
    assert [
        path
        for path in asked
        if path == "/system/basicInfo" or path.startswith("/recordings")
    ] == []
    assert not [
        record.getMessage()
        for record in caplog.records
        if "never read in a bulk query" in record.getMessage()
        or (record.exc_info and "never read in a bulk query" in str(record.exc_info[1]))
    ]


@pytest.mark.usefixtures("socket_enabled")
async def test_oa_5a_fix_a_single_read_path_is_in_no_poll_group(
    hass: HomeAssistant,
    enable_custom_integrations,
    hass_storage: dict[str, Any],
    tmp_path: Any,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-FIX (FIX-TH): ``/system/basicInfo`` (the discovery stored it as
    a resource) and a recording stay resources of the Open Web API
    coordinator but are in no poll group, neither after a rebuild of the
    groups nor after the start-up readings were merged (that regrouping
    follows every discovery)."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    single = ("/system/basicInfo", "/recordings/heatSources/emon/ch/compressor")
    row = _FIX_TH_ROWS["T20"]
    async with mode_harness(
        hass, row.start, hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await harness.advance(300, step=60)
        await harness.change(row.steps, caplog=caplog, write=True)
        assert harness.entry is not None
        connections = harness.entry.runtime_data.connections
        coordinators = [
            driver.coordinator
            for key in connections.snapshot.bindings
            if isinstance(driver := connections.source_driver(key), OpenWebApiSource)
        ]
        assert len(coordinators) == 1
        coordinator = coordinators[0]
        assert isinstance(coordinator, OpenWebApiCoordinator)
        assert single[0] in coordinator.resources, (
            len(coordinator.resources),
            len(harness.simulator.journal),
            coordinator.last_update_success,
        )
        coordinator.resources[single[1]] = described(single[1], "kWh")
        for regroup in (
            coordinator._rebuild_poll_groups,
            lambda: coordinator._merge_startup_resources({}),
        ):
            regroup()
            polled = {
                path for group in coordinator._paths_by_group.values() for path in group
            }
            assert polled
            assert not polled & set(single), polled & set(single)
            assert set(single) <= set(coordinator.resources)


def test_on_3_k4_the_registry_row_alone_switches_the_source(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """ON-3-K K4 (RV-ON-3): the source of the Open Web API reads its registry
    row through access_type, so the row alone switches it (one place in
    tests/helpers/cloud_kind): dark, no binding of the kind starts a source;
    offered, it does."""
    open_web_api_row(monkeypatch, offered=False)
    assert not managed_open_web_api.source_offered()
    open_web_api_row(monkeypatch, offered=True)
    assert managed_open_web_api.source_offered()
