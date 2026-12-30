"""What a test leaves alive in its worker (OA-T1d-N7): no Home Assistant of
an earlier test (OA-T1d-S29; no method of an ended harness either,
OA-T1d-S30 in tests/test_mode_harness.py). Each kept the whole
runtime of its test (entities, coordinators, recordings, stores) until the
worker ended; the workers of a full suite grew to 2.4 to 4.8 GB, and the
out-of-memory killer ended runs on 29 and 30 Dec 2026."""

from __future__ import annotations

import gc
from unittest.mock import Mock

from homeassistant.core import HomeAssistant
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from tests.conftest import forget_resolver_calls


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
