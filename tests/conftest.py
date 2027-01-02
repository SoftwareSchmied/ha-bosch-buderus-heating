"""Explicit compatibility fixtures for tests that inject a legacy runtime."""

import functools
import ipaddress
import logging
import os
import sys
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch
from weakref import WeakKeyDictionary

import aiohttp
import pytest
from homeassistant.core import CoreState, HomeAssistant
from homeassistant.helpers import aiohttp_client
from homeassistant.helpers import translation as translation_helper
from hypothesis import settings as hypothesis_settings
from hypothesis.database import DirectoryBasedExampleDatabase

from custom_components.bosch_buderus_heating.bacon import session as bacon_session
from custom_components.bosch_buderus_heating.config_flow import BoschBuderusConfigFlow
from custom_components.bosch_buderus_heating.pointt import PointTClient
from tests.helpers import ci_selection, hang_guard, name_words, runtime_rule
from tests.helpers.deprecation_guard import (
    DeprecationReports,
    check_the_collected_classes,
    guard_the_whole_run,
    guarded_test,
)
from tests.helpers.local_passes import every_pass_at_once
from tests.helpers.open_patches import close_open_stacks

# Hypothesis profiles: "ci" (the default) runs few examples in a fixed order,
# so the suite stays quick and gives the same result on every run; "chaos"
# runs many random examples and long stateful runs and keeps the examples
# that failed in a database under ~/.cache. Choose one with the environment
# variable BBH_HYPOTHESIS_PROFILE (CONTRIBUTING.md).
hypothesis_settings.register_profile(
    "ci", derandomize=True, max_examples=30, deadline=None, database=None
)
hypothesis_settings.register_profile(
    "chaos",
    max_examples=2000,
    stateful_step_count=100,
    deadline=None,
    print_blob=True,
    database=DirectoryBasedExampleDatabase(
        os.path.expanduser("~/.cache/bosch-hypothesis-db")
    ),
)
hypothesis_settings.load_profile(os.environ.get("BBH_HYPOTHESIS_PROFILE", "ci"))


def pytest_addoption(parser: pytest.Parser) -> None:
    """P82: --shard and --docs-tests for CI (tests/helpers/ci_selection.py)."""
    ci_selection.addoption(parser)
    # OA-T0: --multiday (tests/helpers/runtime_rule.py).
    runtime_rule.addoption(parser)


def _not_a_slow_step(record: logging.LogRecord) -> bool:
    return not str(record.msg).startswith("Executing %s took")


def pytest_configure(config: pytest.Config) -> None:
    ci_selection.configure(config)
    runtime_rule.configure(config)
    # FIX-TH (RV-FIX-TH W2): a hang that the signal of pytest-timeout does
    # not end still ends (tests/helpers/hang_guard.py).
    if not config.pluginmanager.is_registered(hang_guard):
        config.pluginmanager.register(hang_guard, "bbh_hang_guard")
    # The debug event loop of the Home Assistant tests warns about every step
    # slower than 0.1 s, a matter of how busy the machine is. Tests that count
    # warnings or look for a secret in the log text would fail at random, also
    # through the task the warning shows with its result. Only this log line
    # goes: Home Assistant switches on its blocking-call check only at a real
    # start, so a search for blocking calls in tests needs the filter removed.
    logging.getLogger("asyncio").addFilter(_not_a_slow_step)
    # Reports outside a test, such as a class defined while collecting
    # (tests/helpers/deprecation_guard.py).
    guard_the_whole_run()


def pytest_collection_finish(session: pytest.Session) -> None:
    # m21: classes defined before the guard listened (imported by this file).
    check_the_collected_classes()


def pytest_runtest_setup(item: pytest.Item) -> None:
    # P9: a test whose name contains a blocked word fails, in every worker and
    # every CI part (tests/helpers/name_words.py).
    name_words.refuse_a_blocked_name(item.nodeid)
    runtime_rule.setup(item)


@pytest.hookimpl(wrapper=True)
def pytest_runtest_call(item: pytest.Item):
    """TL-20 (AR-12): tests with a catalog ID never wait in real time."""
    return (yield from runtime_rule.call(item))


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo):
    report = yield
    runtime_rule.makereport(item, report)
    return report


_MISSING = object()
_CLIENT = dict(vars(PointTClient))
_RESOLVE_HOST = aiohttp.TCPConnector._resolve_host
# Host names a test tried to look up for a real connection.
_LOOKUPS: list[str] = []
# Hosts Home Assistant core itself contacts in the browser tests (the brand
# image proxy of the frontend). Their lookup is refused as well, but it is
# not the integration reaching the network, so the test does not fail.
_CORE_HOSTS = frozenset({"brands.home-assistant.io"})


def _local(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return False
    return True


async def _no_real_lookup(self, host, port, traces=None):
    """Refuse the name lookup of a real connection (local test servers pass).

    The socket guard of the test plugin does not cover the name lookup,
    which runs outside Python's sockets. A request reaching the real
    network (a client method no fake answers) would otherwise depend on
    the runner's network and on resolver state left by earlier tests: a
    quick error on one machine, a hang until the test timeout on another.
    """
    if _local(host):
        return await _RESOLVE_HOST(self, host, port, traces=traces)
    if host not in _CORE_HOSTS:
        _LOOKUPS.append(host)
    raise OSError(f"A test tried to reach {host}")


@pytest.fixture(autouse=True, scope="session")
def no_real_network():
    with patch.object(aiohttp.TCPConnector, "_resolve_host", _no_real_lookup):
        yield


def forget_resolver_calls() -> None:
    """Clear the calls of the resolver mock of the Home Assistant test plugin.

    Its fixture mock_zeroconf_resolver patches the resolver of Home
    Assistant's client sessions once per worker; each call keeps its
    arguments, so the Home Assistant of every test that built a client
    session stayed alive until the worker ended (a whole runtime per test:
    workers of 2.4 to 4.8 GB and out-of-memory kills on 29 and 30 Dec 2026).
    The answer (return_value) stays."""
    resolver = aiohttp_client._async_make_resolver
    if isinstance(resolver, Mock):
        resolver.reset_mock()


def forget_translation_calls() -> None:
    """Clear the calls of the translation mock of the Home Assistant test
    plugin, keeping what its eviction needs.

    Its module fixture evict_faked_translations wraps the reading of the
    component strings in a mock and, when the module ends, evicts the
    strings of every integration of its calls that is not one of Home
    Assistant's own. Each call keeps its arguments, the Home Assistant of the
    test and its integrations among them: every test of a module stayed alive
    until the module ended (test_mode_harness: about 5 MB a test, 1.3 GB in
    one worker). The calls are replaced by ones that keep only the
    components and the file path of each integration."""
    strings = translation_helper._async_get_component_strings
    if not isinstance(strings, Mock):
        return
    kept = [
        call(
            None,
            None,
            set(entry.args[2]),
            {
                domain: SimpleNamespace(file_path=integration.file_path)
                for domain, integration in entry.args[3].items()
                if domain in entry.args[2]
            },
        )
        for entry in strings.mock_calls
        if len(entry.args) >= 4
    ]
    strings.reset_mock()
    strings.mock_calls.extend(kept)


def forget_source_ip_calls() -> None:
    """Clear the calls of the mock of async_get_source_ip the test plugin
    puts in for the whole run (each keeps the Home Assistant it was asked
    with); the answer stays."""
    network = sys.modules.get("homeassistant.components.network.util")
    source_ip = getattr(network, "async_get_source_ip", None)
    if isinstance(source_ip, Mock):
        source_ip.reset_mock()


_SINGLETON_CACHES: dict[str, object] = {"modules": -1, "caches": ()}


def singleton_caches() -> tuple[functools._lru_cache_wrapper, ...]:
    """The caches of one entry (lru_cache(maxsize=1)) in the loaded modules
    of Home Assistant; looked up again when modules were loaded since."""
    loaded = len(sys.modules)
    if _SINGLETON_CACHES["modules"] != loaded:
        found: dict[int, functools._lru_cache_wrapper] = {}
        for name, module in list(sys.modules.items()):
            if not name.startswith("homeassistant") or module is None:
                continue
            for value in list(vars(module).values()):
                if (
                    isinstance(value, functools._lru_cache_wrapper)
                    and value.cache_parameters()["maxsize"] == 1
                ):
                    found[id(value)] = value
        _SINGLETON_CACHES["modules"] = loaded
        _SINGLETON_CACHES["caches"] = tuple(found.values())
    caches = _SINGLETON_CACHES["caches"]
    assert isinstance(caches, tuple)
    return caches


def forget_singleton_caches() -> None:
    """Empty the caches of one entry of Home Assistant.

    Its helpers keep the last Home Assistant they were asked with in a cache
    of one entry (the registries, the translation cache, entity_sources, the
    notifications, the resolver and others): every cache last used by
    another test kept that test's Home Assistant with its whole runtime
    until a test of a later module used it (test_mode_harness: 12 of 20
    alive). An empty cache only asks hass.data again."""
    for cache in singleton_caches():
        cache.cache_clear()


_WEAK_REGISTRIES: dict[str, object] = {"modules": -1, "registries": ()}


def weak_registries() -> tuple[WeakKeyDictionary, ...]:
    """The module registries of the integration that hold what they keep
    per coordinator in a WeakKeyDictionary; looked up again when modules were
    loaded since."""
    loaded = len(sys.modules)
    if _WEAK_REGISTRIES["modules"] != loaded:
        found: dict[int, WeakKeyDictionary] = {}
        for name, module in list(sys.modules.items()):
            if not name.startswith("custom_components.") or module is None:
                continue
            for value in list(vars(module).values()):
                if isinstance(value, WeakKeyDictionary):
                    found[id(value)] = value
        _WEAK_REGISTRIES["modules"] = loaded
        _WEAK_REGISTRIES["registries"] = tuple(found.values())
    registries = _WEAK_REGISTRIES["registries"]
    assert isinstance(registries, tuple)
    return registries


def forget_stopped_registries() -> None:
    """Drop the entries of a stopped Home Assistant from the weak registries
    of the integration.

    A registry is weak in its coordinator, but what it keeps (a monitor with
    its store, a tracker) holds the Home Assistant, whose data still hold the
    coordinator once the test has stopped it: the entry never went, and with
    it the whole runtime of the test stayed alive until the worker ended
    (test_mode_harness: one per test, 27 after 66 tests). Entries of a Home
    Assistant that still runs stay."""
    for registry in weak_registries():
        for key in list(registry.keys()):
            hass = getattr(key, "hass", None)
            if isinstance(hass, HomeAssistant) and hass.state is CoreState.stopped:
                registry.pop(key, None)


@pytest.fixture(autouse=True)
def resolver_calls_forgotten() -> Iterator[None]:
    """After each test: no Home Assistant of it stays in a mock of the test
    plugin or a cache of Home Assistant that outlives the test
    (forget_resolver_calls, forget_translation_calls, forget_source_ip_calls,
    forget_singleton_caches, forget_stopped_registries; OA-T1d-S29,
    OA-T1d-S34, OA-T1d-S35)."""
    yield
    forget_resolver_calls()
    forget_translation_calls()
    forget_source_ip_calls()
    forget_singleton_caches()
    forget_stopped_registries()


@pytest.fixture(autouse=True)
def no_sign_in_discovery():
    """L-49: a sign-in dialog reads the SingleKey ID configuration; in tests it
    gives the fixed addresses unless a test patches its own answer
    (tests/test_p9_gw_sign_in_discovery.py)."""
    from custom_components.bosch_buderus_heating.pointt.oidc_discovery import (
        FIXED_ENDPOINTS,
    )

    with patch(
        "custom_components.bosch_buderus_heating.cloud_auth_flow.async_discover_sign_in",
        AsyncMock(return_value=FIXED_ENDPOINTS),
    ):
        yield


@pytest.fixture(autouse=True)
def ha_deprecation_guard() -> Iterator[DeprecationReports]:
    """Fail every test whose code uses a deprecated Home Assistant API of this
    integration (tests/helpers/deprecation_guard.py)."""
    yield from guarded_test()


# L-21, R-34: a fixed set of IANA names stands for the time zone database of
# the system, so no snapshot depends on the time zone data of the machine.
TEST_ZONE_NAMES: tuple[str, ...] = (
    "America/New_York",
    "Asia/Tokyo",
    "Australia/Sydney",
    "Europe/Berlin",
    "Europe/London",
    "Europe/Prague",
    "Europe/Vienna",
    "UTC",
)


@pytest.fixture(autouse=True, scope="session")
def time_zone_names_loaded() -> Iterator[None]:
    """L-21, R-34: the IANA names as loaded once before a selection is built
    (``TEST_ZONE_NAMES``, not the database of the machine); a test that checks
    the time before the loading, or the reading itself, patches them."""
    from custom_components.bosch_buderus_heating import time_zone_names

    time_zone_names._ZONE_NAMES[:] = [TEST_ZONE_NAMES]
    yield


@pytest.fixture(autouse=True)
def bacon_fields_left_open() -> Iterator[None]:
    """X134: own open command fields outlive a session; never a test."""
    bacon_session._LEFT_OPEN.clear()
    yield
    bacon_session._LEFT_OPEN.clear()


@pytest.fixture
def local_passes_at_once() -> Iterator[None]:
    """P82: passes of local readings at once (tests/helpers/local_passes.py)."""
    with every_pass_at_once():
        yield


@pytest.fixture
def icom_requests_without_gap(monkeypatch: pytest.MonkeyPatch) -> None:
    """P82: no second of real time between two requests to the simulated iCom
    gateway. The gap protects a real gateway; tests/test_icom_client.py checks
    that it is kept."""
    from custom_components.bosch_buderus_heating import icom_client

    monkeypatch.setattr(icom_client, "REQUEST_GAP", 0.0)


@pytest.fixture
def legacy_platform_runtime():
    """Keep injected v3 platform fixtures distinct from actual v4 setup tests."""
    with patch.object(BoschBuderusConfigFlow, "VERSION", 3):
        yield


def _restore_client() -> list[str]:
    """Put back what a test left patched on the PointT client."""
    now = dict(vars(PointTClient))
    left = sorted(
        name
        for name in _CLIENT.keys() | now.keys()
        if _CLIENT.get(name, _MISSING) is not now.get(name, _MISSING)
    )
    for name in left:
        if name in _CLIENT:
            setattr(PointTClient, name, _CLIENT[name])
        else:
            delattr(PointTClient, name)
    return left


# The logger of the integration and of all its modules.
PACKAGE_LOGGER = "custom_components.bosch_buderus_heating"


@pytest.fixture
def assert_not_logged(caplog: pytest.LogCaptureFixture) -> Callable[..., None]:
    """X104: the privacy check of the log, with the debug lines.

    A user with debug logging attaches those lines to an issue, so a secret
    must not appear at any level. The fixture switches debug logging of the
    integration on before the test runs, on its own and not only through the
    ``caplog`` fixture of the Home Assistant test plugin (which sets debug
    today); the returned check fails for each text that was logged."""
    caplog.set_level(logging.DEBUG, logger=PACKAGE_LOGGER)

    def check(*secrets: str) -> None:
        assert secrets
        logged = caplog.text
        found = [secret for secret in secrets if secret in logged]
        assert found == [], f"logged: {found}"

    return check


@pytest.hookimpl(wrapper=True)
def pytest_runtest_teardown(item, nextitem):
    """Fail the test that leaves patches behind and undo them.

    Checked after all fixtures of the test are finished. Open fake-cloud
    patches (a test that failed before its own teardown) are closed first;
    whatever is still patched on the PointT client is then put back. Without
    this, every later test of the same run talks to the leftover fake answers
    and waits for sources that never come up. A test that tried to reach
    the real network fails as well.
    """
    try:
        result = yield
    finally:
        try:
            stacks = close_open_stacks()
        finally:
            left = _restore_client()
    lookups = sorted(set(_LOOKUPS))
    _LOOKUPS.clear()
    if lookups:
        pytest.fail(f"The test tried to reach the network: {', '.join(lookups)}")
    if stacks:
        pytest.fail(f"The test left {stacks} fake-cloud patch stack(s) open")
    if left:
        pytest.fail(f"The test left PointTClient patched: {', '.join(left)}")
    return result


@pytest.fixture
def steady_clock():
    """OA-T0: the injected test clock (tests/helpers/fake_clock.py)."""
    from tests.helpers.fake_clock import SteadyClock

    return SteadyClock()


@pytest.fixture
async def open_web_api(steady_clock, socket_enabled):
    """OA-T0: the simulated Open Web API on 127.0.0.1 (plan 8.1). After the
    test: every answer kept to the contract, every key only in a header and
    only paths of the positive list requested (check_paths = False for a test
    that sends others on purpose)."""
    from tests.helpers.open_web_api_server import SimulatedOpenWebApi

    server = SimulatedOpenWebApi(clock=steady_clock)
    await server.start()
    try:
        yield server
    finally:
        await server.stop()
    assert server.schema_problems == [], server.schema_problems[:5]
    for key in server.keys:
        server.assert_secret_only_in_header(key)
    if server.check_paths:
        server.assert_only_offered_paths()
