"""B3 (#155): a boiler alone gets no performance factors (synthetic).

Its collections count the burner's fuel and the boiler's auxiliary
electricity, so a factor of them never had a value. Waiting while the plant
kind is not known, factors once a heat pump shows, heat pumps and hybrid
systems as before, and the removal of the entries earlier versions left on
a boiler: only the integration's own, unchanged ones, only by current
readings and only when the run before was a boiler as well, never one in
use.
"""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify

from custom_components.bosch_buderus_heating import performance_history
from custom_components.bosch_buderus_heating import performance_sensors as ps
from custom_components.bosch_buderus_heating.capabilities import ViewSource
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.performance_history import Period
from custom_components.bosch_buderus_heating.plant_detection import PlantResult
from tests.ha_test_helpers import MockConfigEntry
from tests.test_boiler_efficiency import _created, boiler, counters
from tests.test_derived_values import TOTAL, Plant, air

PLANT = "custom_components.bosch_buderus_heating.plant_inputs.current_plant"
MODES = ("total", "ch", "dhw")


@pytest.fixture(autouse=True)
async def _stop_engines(hass: HomeAssistant) -> AsyncGenerator[None]:
    yield
    for engine in tuple(hass.data.get(performance_history._ENGINES, {}).values()):
        engine.stop()


class Kind:
    """The plant model's answer, switched by a test."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.result: PlantResult | None = None
        self.settled = True
        # The plant kind of the run before (its stored row).
        self.before: PlantResult | None = PlantResult("boiler")
        monkeypatch.setattr(ps, "current_plant", lambda _c: self.result)
        monkeypatch.setattr(ps, "previous_plant", lambda _c: self.before)
        monkeypatch.setattr(PLANT, lambda _c: self.result)
        monkeypatch.setattr(
            ps, "plant_settled", lambda _c: self.result is not None and self.settled
        )

    def set(self, kind: str | None, *conflicts: str) -> None:
        self.result = None if kind is None else PlantResult(kind, conflicts=conflicts)


def _factors(plant: Plant) -> list[str]:
    return sorted(key for key in _created(plant) if key.startswith("factor:"))


def _all_factors() -> list[str]:
    return sorted(
        f"factor:{mode}:{period.value}" for mode in MODES for period in Period
    )


# ------------------------------------------------------------- entities
async def test_a_boiler_alone_gets_no_factors(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch
) -> None:
    kind = Kind(monkeypatch)
    kind.set("boiler")
    plant = boiler(hass, freezer)
    created = _created(plant)
    assert not any(key.startswith("factor:") for key in created)
    # The boiler efficiency stays.
    assert sum(key.startswith("efficiency:") for key in created) == 21
    assert ps.boiler_alone(plant.coordinator) is True
    # A boiler's collections without burner energy (yet): still none.
    counters(plant, burner=0.0)
    assert _factors(plant) == []


async def test_unknown_kind_waits_and_a_heat_pump_found_later_adds_them(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch
) -> None:
    kind = Kind(monkeypatch)
    plant = boiler(hass, freezer)
    assert ps.boiler_alone(plant.coordinator) is None
    assert _factors(plant) == []  # waits: burner energy, kind not known
    # A burner part of zero while the kind is not known: at once, as before.
    counters(plant, burner=0.0)
    assert _factors(plant) == _all_factors()
    counters(plant)
    kind.set("boiler", ps.HEAT_PUMP_COMPONENT_ON_BOILER)
    assert ps.boiler_alone(plant.coordinator) is None  # not known either way
    assert _factors(plant) == []
    kind.set("hybrid")
    assert ps.boiler_alone(plant.coordinator) is False
    assert _factors(plant) == _all_factors()
    kind.set("heat_pump")
    assert _factors(plant) == _all_factors()
    # Kind not known, but the gateway's collection counts a compressor.
    kind.set(None)
    plant.cloud(
        TOTAL,
        values=(
            {"outputProduced": 900.0},
            {"burner": 1000.0},
            {"compressor": 300.0},
            {"electricity": 20.0},
        ),
    )
    assert ps.boiler_alone(plant.coordinator) is False
    assert "factor:total:today" in _factors(plant)
    # A plant kind "boiler" with a compressor counted: a hybrid system.
    kind.set("boiler")
    assert ps.boiler_alone(plant.coordinator) is False
    assert "factor:total:today" in _factors(plant)


@pytest.mark.parametrize("known", [None, "heat_pump"])
async def test_a_heat_pump_gets_its_factors_as_before(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch, known
) -> None:
    kind = Kind(monkeypatch)
    kind.set(known)
    plant = air(hass, freezer)
    assert _factors(plant) == _all_factors()
    # A burner part of zero is no burner energy: at once, also unknown.
    counters(plant, burner=0.0)
    assert _factors(plant) == _all_factors()


async def test_a_hybrid_system_gets_its_factors_as_before(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch
) -> None:
    kind = Kind(monkeypatch)
    kind.set("hybrid")
    plant = boiler(hass, freezer)
    assert _factors(plant) == _all_factors()
    assert ps.remove_boiler_factors(plant.coordinator, ()) == 0


# --------------------------------------------------------------- tracker
class Tracked:
    """``track_performance_sensors`` with its listener called by the test."""

    def __init__(self, plant: Plant) -> None:
        self.listeners: list[Callable[[], None]] = []
        self.added: list[Any] = []
        coordinator = plant.coordinator

        def add_listener(callback: Callable[[], None], _context: Any = None) -> Any:
            self.listeners.append(callback)
            return lambda: None

        coordinator.async_add_listener = add_listener  # type: ignore[method-assign]
        entry = SimpleNamespace(async_on_unload=lambda _unload: None)
        ps.track_performance_sensors(
            entry,  # type: ignore[arg-type]
            coordinator,
            lambda entities: self.added.extend(entities),  # type: ignore[arg-type]
        )

    def update(self) -> None:
        for listener in self.listeners:
            listener()

    @property
    def factors(self) -> int:
        return sum(isinstance(item, ps.PerformanceFactorSensor) for item in self.added)


async def test_factors_wait_then_come_once_and_never_flap(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch
) -> None:
    kind = Kind(monkeypatch)
    plant = boiler(hass, freezer)
    removals: list[Any] = []
    monkeypatch.setattr(
        ps, "remove_boiler_factors", lambda *args: removals.append(args) or 0
    )
    tracked = Tracked(plant)
    assert tracked.factors == 0
    kind.set("hybrid")
    tracked.update()
    assert tracked.factors == 21
    # Data missing for a while, the kind unknown again, a boiler answer:
    # nothing is added twice, nothing is removed.
    kind.set(None)
    for path in list(plant.coordinator.resources):
        plant.coordinator.resources.pop(path)
    tracked.update()
    kind.set("boiler")
    boiler_again = counters(plant)
    assert boiler_again is plant
    tracked.update()
    assert tracked.factors == 21
    assert removals == []


# -------------------------------------------------------------- registry
def _entry_of(
    registry: er.EntityRegistry,
    config_entry: Any,
    mode: str,
    period: Period,
    *,
    object_id: str | None = None,
    gateway: str = "gateway-one",
) -> er.RegistryEntry:
    name = f"{mode} performance factor {period.value} (calculated)"
    return registry.async_get_or_create(
        "sensor",
        DOMAIN,
        ps.factor_unique_id(gateway, mode, period),
        config_entry=config_entry,
        original_name=name,
        suggested_object_id=object_id or slugify(name),
    )


def _registered(registry: er.EntityRegistry, gateway: str = "gateway-one") -> set[str]:
    return {
        f"{mode}:{period.value}"
        for mode in MODES
        for period in Period
        if registry.async_get_entity_id(
            "sensor", DOMAIN, ps.factor_unique_id(gateway, mode, period)
        )
        is not None
    }


async def test_old_entries_of_a_boiler_go_unless_changed_by_the_user(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch
) -> None:
    kind = Kind(monkeypatch)
    kind.set("boiler")
    plant = boiler(hass, freezer)
    registry = er.async_get(hass)
    own = plant.coordinator.config_entry
    other = MockConfigEntry(domain=DOMAIN)
    other.add_to_hass(hass)
    for mode in MODES:
        for period in Period:
            # One of this gateway's entries belongs to another config entry.
            foreign = mode == "dhw" and period is Period.PREVIOUS_YEAR
            _entry_of(registry, other if foreign else own, mode, period)
    named = registry.async_get_entity_id(
        "sensor", DOMAIN, ps.factor_unique_id("gateway-one", "total", Period.TODAY)
    )
    registry.async_update_entity(named, name="My factor")
    off = registry.async_get_entity_id(
        "sensor", DOMAIN, ps.factor_unique_id("gateway-one", "ch", Period.TODAY)
    )
    registry.async_update_entity(off, disabled_by=er.RegistryEntryDisabler.USER)
    hidden = registry.async_get_entity_id(
        "sensor", DOMAIN, ps.factor_unique_id("gateway-one", "dhw", Period.TODAY)
    )
    registry.async_update_entity(hidden, hidden_by=er.RegistryEntryHider.USER)
    # An entity ID set in Home Assistant.
    moved = ps.factor_unique_id("gateway-one", "total", Period.CURRENT_YEAR)
    registry.async_update_entity(
        registry.async_get_entity_id("sensor", DOMAIN, moved),
        new_entity_id="sensor.my_own_boiler_factor",
    )
    # Another gateway's entries stay.
    _entry_of(registry, other, "total", Period.TODAY, gateway="gateway-two")
    # One in use right now stays.
    running = registry.async_get_entity_id(
        "sensor", DOMAIN, ps.factor_unique_id("gateway-one", "ch", Period.PREVIOUS_YEAR)
    )
    monkeypatch.setattr(
        "homeassistant.helpers.entity_platform.async_get_platforms",
        lambda _hass, _domain: [
            SimpleNamespace(domain="sensor", entities={running: object()})
        ],
    )
    assert ps.remove_boiler_factors(plant.coordinator, ()) == 21 - 6
    assert _registered(registry) == {
        "dhw:previous_year",
        "total:today",
        "ch:today",
        "dhw:today",
        "total:current_year",
        "ch:previous_year",
    }
    assert registry.async_get("sensor.my_own_boiler_factor") is not None
    assert _registered(registry, "gateway-two") == {"total:today"}
    # Nothing more to remove.
    assert ps.remove_boiler_factors(plant.coordinator, ()) == 0


@pytest.mark.parametrize(
    "case", ["not_settled", "unknown", "conflict", "hybrid", "read_only", "added"]
)
async def test_no_removal_without_a_settled_boiler_alone(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch, case: str
) -> None:
    kind = Kind(monkeypatch)
    kind.set("boiler")
    plant = boiler(hass, freezer)
    registry = er.async_get(hass)
    for mode in MODES:
        for period in Period:
            _entry_of(registry, plant.coordinator.config_entry, mode, period)
    added: tuple[str, ...] = ()
    if case == "not_settled":
        kind.settled = False
    elif case == "unknown":
        kind.set(None)
    elif case == "conflict":
        kind.set("boiler", ps.HEAT_PUMP_COMPONENT_ON_BOILER)
    elif case == "hybrid":
        kind.set("hybrid")
    elif case == "read_only":
        plant.coordinator.view_capabilities = replace(
            plant.coordinator.view_capabilities, source=ViewSource.LOCAL_READINGS
        )
    else:
        added = tuple(
            f"factor:{mode}:{period.value}" for mode in MODES for period in Period
        )
    assert ps.remove_boiler_factors(plant.coordinator, added) == 0
    assert len(_registered(registry)) == 21


async def test_the_tracker_removes_once_the_boiler_is_settled(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch
) -> None:
    kind = Kind(monkeypatch)
    plant = boiler(hass, freezer)
    registry = er.async_get(hass)
    for mode in MODES:
        for period in Period:
            _entry_of(registry, plant.coordinator.config_entry, mode, period)
    calls: list[int] = []
    remove = ps.remove_boiler_factors

    def counted(*args: Any) -> int:
        calls.append(1)
        return remove(*args)

    monkeypatch.setattr(ps, "remove_boiler_factors", counted)
    tracked = Tracked(plant)  # kind unknown: nothing
    assert len(_registered(registry)) == 21 and calls == []
    kind.set("boiler")
    kind.settled = False  # the stored row decides (outage): later
    tracked.update()
    assert len(_registered(registry)) == 21 and calls == [1]
    kind.settled = True
    tracked.update()
    assert _registered(registry) == set() and calls == [1, 1]
    tracked.update()  # once per run
    assert calls == [1, 1]
    assert tracked.factors == 0


@pytest.mark.parametrize(
    ("before", "conflicts", "removed"),
    [
        (None, (), 0),  # no stored row: a first run
        ("hybrid", (), 0),  # one run told as a boiler by mistake
        ("heat_pump", (), 0),
        ("boiler", (ps.HEAT_PUMP_COMPONENT_ON_BOILER,), 0),
        ("boiler", (), 21),
    ],
)
async def test_removal_needs_a_boiler_in_the_run_before_as_well(
    hass: HomeAssistant,
    freezer: FrozenDateTimeFactory,
    monkeypatch,
    before: str | None,
    conflicts: tuple[str, ...],
    removed: int,
) -> None:
    """CLOUD K2: a single run with a boiler result removes nothing; the stored
    row of the run before has to be a boiler alone as well."""
    kind = Kind(monkeypatch)
    kind.set("boiler")
    kind.before = None if before is None else PlantResult(before, conflicts=conflicts)
    plant = boiler(hass, freezer)
    registry = er.async_get(hass)
    for mode in MODES:
        for period in Period:
            _entry_of(registry, plant.coordinator.config_entry, mode, period)
    assert ps.boiler_before(plant.coordinator) is (removed > 0)
    assert ps.remove_boiler_factors(plant.coordinator, ()) == removed
    assert len(_registered(registry)) == 21 - removed


async def test_the_tracker_gives_up_for_the_run_after_another_kind_before(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch
) -> None:
    """CLOUD K2: the run before was a hybrid system; this run's boiler result
    removes nothing and is not checked again in this run (the stored row
    stays the same for the run). The next run, with a boiler stored, removes."""
    kind = Kind(monkeypatch)
    kind.before = PlantResult("hybrid")
    plant = boiler(hass, freezer)
    registry = er.async_get(hass)
    for mode in MODES:
        for period in Period:
            _entry_of(registry, plant.coordinator.config_entry, mode, period)
    calls: list[int] = []
    remove = ps.remove_boiler_factors

    def counted(*args: Any) -> int:
        calls.append(1)
        return remove(*args)

    monkeypatch.setattr(ps, "remove_boiler_factors", counted)
    tracked = Tracked(plant)  # kind unknown: nothing
    kind.set("boiler")
    kind.settled = False
    tracked.update()
    assert len(_registered(registry)) == 21 and calls == [1]
    kind.settled = True
    tracked.update()
    tracked.update()
    assert len(_registered(registry)) == 21 and calls == [1]
    # The next run: the stored row holds the boiler of this run.
    kind.before = PlantResult("boiler")
    again = Tracked(plant)
    again.update()
    assert _registered(registry) == set()
    assert calls == [1, 1]


async def test_a_failing_cleanup_never_stops_the_sensors(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, monkeypatch
) -> None:
    kind = Kind(monkeypatch)
    kind.set("boiler")
    plant = boiler(hass, freezer)
    calls: list[int] = []

    def fail(*_args: Any) -> int:
        calls.append(1)
        raise RuntimeError("registry")

    monkeypatch.setattr(ps, "remove_boiler_factors", fail)
    tracked = Tracked(plant)
    tracked.update()
    assert calls == [1]  # tried once, not again
    assert (
        sum(
            item.__class__.__name__ == "BoilerEfficiencySensor"
            for item in tracked.added
        )
        == 21
    )
