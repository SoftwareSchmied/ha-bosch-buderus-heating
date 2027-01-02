"""What a test leaves alive in its worker (OA-T1d-N7): no Home Assistant of
an earlier test (OA-T1d-S29; no method of an ended harness either,
OA-T1d-S30 in tests/test_mode_harness.py), none in a cache of one entry of
Home Assistant (OA-T1d-S34) or a weak registry of the integration
(OA-T1d-S35); the cleanup of the mocks of the test plugin takes hold
(OA-T1d-S36). Each kept the whole
runtime of its test (entities, coordinators, recordings, stores) until the
worker ended; the workers of a full suite grew to 2.4 to 4.8 GB, and the
out-of-memory killer ended runs on 29 and 30 Dec 2026."""

from __future__ import annotations

import gc
from unittest.mock import Mock

from homeassistant import loader
from homeassistant.components.network import util as network_util
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers import translation as translation_helper
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from custom_components.bosch_buderus_heating import derived_defrost, plant_inputs
from custom_components.bosch_buderus_heating.const import DOMAIN
from tests.conftest import (
    forget_resolver_calls,
    forget_singleton_caches,
    forget_source_ip_calls,
    forget_stopped_registries,
    forget_translation_calls,
    singleton_caches,
    weak_registries,
)


def _alive_home_assistants() -> list[HomeAssistant]:
    gc.collect()
    return [item for item in gc.get_objects() if isinstance(item, HomeAssistant)]


async def test_oa_t1d_s29_a_test_leaves_no_home_assistant_behind(hass) -> None:
    """OA-T1d-S29: the resolver mock of the Home Assistant test plugin (one
    per worker, fixture mock_zeroconf_resolver) keeps every call with the
    Home Assistant of its test; after each test the calls are cleared and its
    answer stays (forget_resolver_calls), so in this test only its own Home
    Assistant lives, whatever ran before it in the worker. The only test of
    its module: a test of the same module just before it may still hold its
    own Home Assistant until the next test ends (measured; never more than
    one)."""
    resolver = aiohttp_client._async_make_resolver
    assert isinstance(resolver, Mock)
    answer = resolver.return_value
    async_get_clientsession(hass)
    assert any(call.args[:1] == (hass,) for call in resolver.call_args_list)
    forget_resolver_calls()
    assert resolver.call_args_list == []
    assert resolver.return_value is answer
    assert _alive_home_assistants() == [hass]


async def test_oa_t1d_s34_no_cache_of_home_assistant_keeps_a_home_assistant(
    hass,
) -> None:
    """OA-T1d-S34: the helpers of Home Assistant keep the last Home Assistant
    they were asked with in a cache of one entry (the registries among them);
    after each test these caches are emptied (forget_singleton_caches), and
    the helpers then give the same objects from hass.data again. Before, the
    caches kept 12 of 20 Home Assistants of test_mode_harness alive."""
    entities = er.async_get(hass)
    areas = ar.async_get(hass)
    caches = singleton_caches()
    assert er.async_get in caches
    assert ar.async_get in caches
    assert er.async_get.cache_info().currsize == 1
    forget_singleton_caches()
    assert [cache for cache in caches if cache.cache_info().currsize] == []
    assert er.async_get(hass) is entities
    assert ar.async_get(hass) is areas


class _Coordinator:
    """Stands for a coordinator as the key of a weak registry."""

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass


async def test_oa_t1d_s35_a_weak_registry_drops_the_entries_of_a_stopped_home_assistant(
    hass,
) -> None:
    """OA-T1d-S35: a weak registry of the integration (one per module, keyed
    by the coordinator) keeps what it holds as long as the coordinator lives;
    that holds the Home Assistant, whose data still hold the coordinator once
    the test has stopped it, so before this every Home Assistant of
    test_mode_harness stayed (27 after 66 tests, 0 now). After each test the
    entries of a stopped Home Assistant go (forget_stopped_registries); those
    of a Home Assistant that still runs stay, in every registry of the
    integration."""
    stopped = Mock(spec=HomeAssistant)
    stopped.state = CoreState.stopped
    ended = _Coordinator(stopped)
    running = _Coordinator(hass)
    registries = weak_registries()
    assert derived_defrost._MONITORS in registries
    assert plant_inputs._TRACKERS in registries
    held_ended, held_running = object(), object()
    derived_defrost._MONITORS[ended] = held_ended  # type: ignore[assignment]
    plant_inputs._TRACKERS[ended] = held_ended  # type: ignore[assignment]
    derived_defrost._MONITORS[running] = held_running  # type: ignore[assignment]
    try:
        forget_stopped_registries()
        assert ended not in derived_defrost._MONITORS
        assert ended not in plant_inputs._TRACKERS
        assert derived_defrost._MONITORS.get(running) is held_running
    finally:
        derived_defrost._MONITORS.pop(running, None)


async def test_oa_t1d_s36_the_cleanup_of_the_plugin_mocks_takes_hold(
    hass, enable_custom_integrations
) -> None:
    """OA-T1d-S36 (RV-OA-T1d-N7 a): the cleanup of the translation mock and of
    the mock of the source address takes hold, so a change of the test plugin
    cannot switch it off unseen (forget_translation_calls and
    forget_source_ip_calls skip what is no mock and keep only calls of four
    arguments). The plugin wraps the reading of the component strings in a
    mock that notes this Home Assistant with each call (hass, languages,
    components, integrations); after the cleanup no call holds it, and the
    components and the file path of each integration stay for the eviction
    at the end of the module. The mock of the source address notes this Home
    Assistant with each call; after the cleanup its calls are gone and its
    answer stays."""
    strings = translation_helper._async_get_component_strings
    assert isinstance(strings, Mock), "the plugin no longer wraps the strings"
    cache = translation_helper._async_get_translations_cache(hass).cache_data
    for loaded in cache.loaded.values():
        loaded.discard(DOMAIN)
    mark = len(strings.mock_calls)
    await translation_helper.async_get_translations(hass, "en", "entity", {DOMAIN})
    asked = [entry for entry in strings.mock_calls[mark:] if DOMAIN in entry.args[2]]
    assert asked, strings.mock_calls[mark:]
    assert all(entry.args[0] is hass and len(entry.args) == 4 for entry in asked)
    integration = await loader.async_get_integration(hass, DOMAIN)
    forget_translation_calls()
    assert not [
        entry for entry in strings.mock_calls if any(arg is hass for arg in entry.args)
    ]
    kept = [entry for entry in strings.mock_calls if DOMAIN in entry.args[2]]
    assert kept, strings.mock_calls
    assert all(
        entry.args[3][DOMAIN].file_path == integration.file_path for entry in kept
    )
    source_ip = network_util.async_get_source_ip
    assert isinstance(source_ip, Mock), "the plugin no longer mocks the address"
    answer = source_ip.return_value
    source_ip(hass)
    assert source_ip.call_args_list[-1].args == (hass,)
    forget_source_ip_calls()
    assert source_ip.call_args_list == []
    assert source_ip.return_value is answer
