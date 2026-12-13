"""#138: a hybrid strategy other than cost explains energy prices the gateway
does not offer; the repair notice of missing controls does not name them.

An MX300 offered no prices with the strategy ``maxRenewableShare``; a few
minutes after the switch to ``cost`` they came back. A start in that time
named the price controls an hour later. The cycles are real, against the
synthetic cloud of the discovery recovery tests; every value is synthetic.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.hybrid_controls import (
    price_gaps_from,
    prices_explained,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from tests.ha_test_helpers import MockConfigEntry
from tests.test_discovery_recovery import (
    MODULATION,
    OUTDOOR,
    Clock,
    Cloud,
    _coordinator,
    _inventory,
    clock,
    container,
    leaf,
    tree,
)
from tests.test_p67_x149_missing_controls import _issues, _register, _step

__all__ = ["clock"]

STRATEGY = "/heatSources/hybrid/controlStrategy"
TARIFF = "/system/energyTariff"
ELECTRICITY = f"{TARIFF}/electricity"
GAS = f"{TARIFF}/gas"
PRICES = (ELECTRICITY, GAS)


def _strategy(value: str) -> Resource:
    return Resource(
        STRATEGY,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )


def _tree(strategy: str) -> dict[str, Resource]:
    resources = tree()
    resources["/system"] = container("/system", "/system/sensors", TARIFF)
    resources[TARIFF] = container(TARIFF, *PRICES)
    for path in PRICES:
        resources[path] = leaf(path, 0.3, "EUR/kWh")
    resources["/heatSources"] = container(
        "/heatSources", MODULATION, "/heatSources/hybrid"
    )
    resources["/heatSources/hybrid"] = container("/heatSources/hybrid", STRATEGY)
    resources[STRATEGY] = _strategy(strategy)
    return resources


def _key(path: str) -> str:
    return path.strip("/").replace("/", ":")


async def _start_without_prices(hass: HomeAssistant, strategy: str, *, known: bool):
    """A start while the gateway offers no prices. ``known``: a previous
    start read them (the search looks for them); otherwise only the registry
    entries of their controls are left (R111)."""
    entry = MockConfigEntry(domain=DOMAIN, version=3)
    entry.add_to_hass(hass)
    inventory = _inventory(hass)
    before = Cloud(_tree("cost"))
    if not known:
        before.down.update(dict.fromkeys(PRICES, 404))
    first = _coordinator(hass, before, inventory, entry)
    await first.async_refresh()
    assert first.last_update_success
    assert OUTDOOR in first.resources
    controls = [
        _register(hass, entry, "number", f"{_key(path)}:control", name=path)
        for path in PRICES
    ]
    cloud = Cloud(_tree(strategy))
    cloud.down.update(dict.fromkeys(PRICES, 404))
    coordinator = _coordinator(hass, cloud, inventory, entry)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert not any(path in coordinator.resources for path in PRICES)
    assert coordinator.resources[STRATEGY].value == strategy
    if known:
        assert set(PRICES) <= set(coordinator.discovery_recovery.missing_since())
    else:
        assert coordinator._unoffered == frozenset(PRICES)
    return cloud, coordinator, controls


async def _run(
    coordinator, clock: Clock, freezer: FrozenDateTimeFactory, seconds: int
) -> None:
    for _ in range(seconds // 900):
        _step(clock, freezer, 900)
        await coordinator.async_refresh()


@pytest.mark.parametrize("known", [True, False], ids=["searched", "not_offered"])
async def test_prices_the_strategy_hides_are_not_named(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory, known: bool
) -> None:
    cloud, coordinator, _controls = await _start_without_prices(
        hass, "maxRenewableShare", known=known
    )
    await _run(coordinator, clock, freezer, 3 * 3600)
    assert _issues(hass) == []
    assert coordinator.missing_controls_named == 0

    # Switched to cost: the prices come back and nothing was ever named.
    cloud.tree[STRATEGY] = _strategy("cost")
    for path in PRICES:
        del cloud.down[path]
    if not known:
        assert coordinator.request_rescan() == "planned"
    for _ in range(40):
        _step(clock, freezer, 900)
        await coordinator.async_refresh()
        assert _issues(hass) == []
        if all(path in coordinator.resources for path in PRICES):
            break
    assert all(path in coordinator.resources for path in PRICES)
    assert coordinator.missing_controls_named == 0


@pytest.mark.parametrize("known", [True, False], ids=["searched", "not_offered"])
async def test_missing_prices_with_strategy_cost_are_named(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory, known: bool
) -> None:
    started = datetime.now(UTC)
    _cloud, coordinator, controls = await _start_without_prices(
        hass, "cost", known=known
    )
    await _run(coordinator, clock, freezer, 3600)
    issues = _issues(hass)
    assert len(issues) == 1
    entities = (issues[0].translation_placeholders or {})["entities"]
    for control in controls:
        assert (
            f"({control.entity_id}): {dt_util.as_local(started):%Y-%m-%d %H:%M}"
            in entities
        )
    assert coordinator.missing_controls_named == len(PRICES)


@pytest.mark.parametrize("known", [True, False], ids=["searched", "not_offered"])
async def test_prices_still_missing_after_the_switch_count_from_it(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory, known: bool
) -> None:
    cloud, coordinator, controls = await _start_without_prices(
        hass, "maxRenewableShare", known=known
    )
    await _run(coordinator, clock, freezer, 2 * 3600)
    assert _issues(hass) == []

    switched = datetime.now(UTC)
    cloud.tree[STRATEGY] = _strategy("cost")
    # Read within one slow poll; under an hour after the switch no notice.
    await _run(coordinator, clock, freezer, 2700)
    assert coordinator.data[STRATEGY].resource.value == "cost"
    assert _issues(hass) == []

    await _run(coordinator, clock, freezer, 3600)
    issues = _issues(hass)
    assert len(issues) == 1
    entities = (issues[0].translation_placeholders or {})["entities"]
    assert all(control.entity_id in entities for control in controls)
    # Named from the last time the strategy explained them, not from the start.
    shown = entities.rpartition(": ")[2]
    earliest = dt_util.as_local(switched - timedelta(minutes=15))
    assert shown >= f"{earliest:%Y-%m-%d %H:%M}"

    # Back to a strategy that explains them: the notice goes.
    cloud.tree[STRATEGY] = _strategy("maxRenewableShare")
    await _run(coordinator, clock, freezer, 1800)
    assert _issues(hass) == []


def test_which_strategies_explain_missing_prices() -> None:
    assert prices_explained(_strategy("maxRenewableShare"))
    assert prices_explained(_strategy("heatPumpOnly"))
    assert not prices_explained(_strategy("cost"))
    assert not prices_explained(_strategy(" Cost "))
    assert not prices_explained(_strategy(""))
    assert not prices_explained(None)
    assert not prices_explained(Resource(STRATEGY))
    assert not prices_explained(
        Resource(STRATEGY, value=1, has_value=True, metadata=ResourceMetadata())
    )


def test_price_gaps_count_from_the_last_explanation() -> None:
    start = datetime(2026, 12, 1, 8, tzinfo=UTC)
    explained = start + timedelta(hours=2)
    gaps = {ELECTRICITY: start, OUTDOOR: start}
    assert price_gaps_from(gaps, None) == gaps
    assert price_gaps_from(gaps, explained) == {ELECTRICITY: explained, OUTDOOR: start}
    later = start + timedelta(hours=3)
    assert price_gaps_from({GAS: later}, explained) == {GAS: later}
