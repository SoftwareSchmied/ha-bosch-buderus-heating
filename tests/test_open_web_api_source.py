"""OA-5a: the runtime source of an Open Web API binding
(managed_open_web_api.OpenWebApiSource) in Home Assistant.

The entries are synthetic (tests/models/configuration_model.py, the key a
marker); the network is a spy that never answers or refuses; nothing is
sent to the Open Web API, a cloud or a heating. The source is dark until
the registry row offers the kind (OA-ON); these tests switch it on.
"""

from __future__ import annotations

import asyncio
import time
from datetime import timedelta
from typing import Any
from unittest.mock import Mock, patch

import aiohttp
import pytest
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
    OpenWebApiCoordinator,
    OpenWebApiSource,
)
from custom_components.bosch_buderus_heating.open_web_api.client import (
    OPEN_WEB_API_BASE_URL,
)
from custom_components.bosch_buderus_heating.open_web_api.provider import (
    OpenWebApiResourceClient,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.exceptions import ApiKeyRejected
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
from custom_components.bosch_buderus_heating.storage_compat import KNOWN_MAX_MINOR
from tests.ha_test_helpers import MockConfigEntry, async_fire_time_changed
from tests.models.configuration_model import stored_entry
from tests.test_cloud_polling_plan import _capture
from tests.test_managed_open_web_api import _connection, _runtime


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


async def test_oa_i27_the_entry_loads_from_the_inventory_while_the_api_hangs(
    hass: HomeAssistant, enable_custom_integrations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-I-27 (M-70, AK-58): with every request of the Open Web API hanging
    the entry is loaded in less than 10 s: the source starts from the stored
    inventory without waiting for the list of gateways or a first read; its
    entities exist at once, the list and the first read go on in the
    background. An unload while they hang cancels them (RV-OA-5a K2)."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    entry, binding_id, gateway_id = _entry(hass)
    assert await _inventory(hass, entry, gateway_id) > 10
    release = asyncio.Event()
    calls: list[Any] = []

    async def hang(self: Any, *args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        await release.wait()
        raise aiohttp.ClientConnectionError("released")

    with patch.object(aiohttp.ClientSession, "_request", hang):
        started = time.monotonic()
        setup = asyncio.ensure_future(hass.config_entries.async_setup(entry.entry_id))
        done, _pending = await asyncio.wait({setup}, timeout=10)
        if not done:
            release.set()
            await setup
        assert done, "the setup waited for the Open Web API"
        assert setup.result()
        await asyncio.sleep(0)
        assert time.monotonic() - started < 10
        driver = entry.runtime_data.connections.source_driver(binding_id)
        assert isinstance(driver, OpenWebApiSource)
        coordinator = driver.coordinator
        assert isinstance(coordinator, OpenWebApiCoordinator)
        assert coordinator.startup_mode == "inventory"
        assert coordinator.read_plan.start_from_inventory
        registered = [
            item
            for item in er.async_get(hass).entities.values()
            if item.config_entry_id == entry.entry_id
        ]
        assert registered
        assert calls  # the list (and the first read) wait in the background
        names = {"home_comfort_first_read", "home_comfort_open_web_api_gateways"}

        def waiting() -> list[str]:
            return [
                task.get_name()
                for task in asyncio.all_tasks()
                if task.get_name() in names and not task.done()
            ]

        assert waiting()
        # RV-OA-5a K2: a reload while they hang leaves no task of the source.
        try:
            try:
                await asyncio.wait_for(
                    hass.config_entries.async_unload(entry.entry_id), timeout=10
                )
            except TimeoutError:
                pytest.fail("the unload waited for the hanging requests")
            for _ in range(3):
                await asyncio.sleep(0)
            assert waiting() == []
        finally:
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
        # ended through SourceUpdates with "sign-in required".
        connection_id = runtime.snapshot.bindings[binding_id].connection_id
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
    with pytest.raises(SourceFailure):
        connection.source("plant-1", Mock())
    with patch.object(managed_open_web_api, "source_offered", lambda: True):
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
    with patch.object(managed_open_web_api, "LocalSelection") as local:
        local.return_value.has_local_access = True
        local_counts = source.plan_counts(gateway)
        ol = source.read_plan(gateway)
    paired = [path for path in offered if eligible_path(path)]
    assert paired and sum(local_counts.values()) == len(offered) - len(paired)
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
