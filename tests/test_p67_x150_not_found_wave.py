"""X150: a short wave of HTTP 404 for readings with a good value is bridged
like a wave of 406: the last values stay within their validity limit.

Seen on 01.12.2026: the gateway had no data for about five minutes (the local
access answered HTTP 5xx, the cloud 404 for readings it had just delivered).
The cycles are real: a coordinator refreshes against a synthetic cloud with
a clock and a wall clock the tests move. Every value is synthetic.
"""

from __future__ import annotations

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    NotFoundWave,
    RefusalWave,
    Resource,
)
from custom_components.bosch_buderus_heating.refusal_wave import (
    is_not_found_wave,
    is_wave_item,
    without_waves,
)
from tests.test_discovery_recovery import (
    Clock,
    Cloud,
    _coordinator,
    clock,
    container,
    leaf,
)

__all__ = ["clock"]

TEMPERATURES = "/system/sensors/temperatures"
LEAVES = tuple(f"{TEMPERATURES}/t{number}" for number in range(1, 5))


def _tree() -> dict[str, Resource]:
    return {
        "/system": container("/system", "/system/sensors"),
        "/system/sensors": container("/system/sensors", TEMPERATURES),
        TEMPERATURES: container(TEMPERATURES, *LEAVES),
        **{path: leaf(path, 20.0 + index) for index, path in enumerate(LEAVES)},
    }


# The synthetic temperatures are slow readings: polled every 15 minutes,
# valid for 45.
INTERVAL = 900


def _step(
    clock: Clock, freezer: FrozenDateTimeFactory, seconds: float = INTERVAL
) -> None:
    clock.now += seconds
    freezer.tick(timedelta(seconds=seconds))


async def _started(hass: HomeAssistant, clock: Clock):
    cloud = Cloud(_tree())
    coordinator = _coordinator(hass, cloud)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert all(coordinator.data[path].available for path in LEAVES)
    return cloud, coordinator


def _shown(coordinator, path: str):
    return coordinator.displayed_cloud_snapshot(path)


async def test_short_404_wave_holds_the_last_values(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory
) -> None:
    cloud, coordinator = await _started(hass, clock)
    for path in LEAVES:
        cloud.down[path] = 404
    _step(clock, freezer)
    await coordinator.async_refresh()
    for index, path in enumerate(LEAVES):
        stored = coordinator.data[path]
        assert not stored.ended
        assert stored.last_error_category == "no_answer_notfoundwave"
        shown = _shown(coordinator, path)
        assert shown is not None and shown.available
        assert shown.resource.value == 20.0 + index
    summary = coordinator.diagnostics_summary()
    assert summary["answer_waves"]["not_found"] >= 1
    assert summary["answer_waves"]["not_acceptable"] == 0
    assert coordinator._capability_metrics[LEAVES[0]].last_result == "not_found_wave"
    # No reading is paused for a day: each is read again with its group.
    assert not any(path in coordinator._negative_until for path in LEAVES)

    # The gateway has its data again.
    cloud.down.clear()
    _step(clock, freezer)
    await coordinator.async_refresh()
    assert coordinator.last_update_success
    assert all(coordinator.data[path].available for path in LEAVES)
    assert all(cloud.requested(path) >= 3 for path in LEAVES)


async def test_404_beyond_the_validity_limit_ends_the_readings(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory
) -> None:
    """No hiding of a real loss: once a value is too old, 404 ends it."""
    cloud, coordinator = await _started(hass, clock)
    for path in LEAVES:
        cloud.down[path] = 404
    limit = coordinator.validity_limit(coordinator.data[LEAVES[0]])
    assert limit is not None
    held_cycles = 0
    for _ in range(10):
        _step(clock, freezer)
        await coordinator.async_refresh()
        if coordinator.data[LEAVES[0]].ended:
            break
        held_cycles += 1
    # Held while the values are within their limit (three intervals), then
    # ended by the next 404.
    assert held_cycles == limit.total_seconds() // INTERVAL
    for path in LEAVES:
        assert coordinator.data[path].ended
        shown = _shown(coordinator, path)
        assert shown is not None and not shown.available


async def test_404_next_to_data_stays_an_answer(
    hass: HomeAssistant, clock: Clock, freezer: FrozenDateTimeFactory
) -> None:
    """A request that delivers data for one reading is no wave: the 404 of
    the others ends them at once, as before."""
    cloud, coordinator = await _started(hass, clock)
    for path in LEAVES[1:]:
        cloud.down[path] = 404
    _step(clock, freezer)
    await coordinator.async_refresh()
    assert coordinator.data[LEAVES[0]].available
    for path in LEAVES[1:]:
        assert coordinator.data[path].ended
        shown = _shown(coordinator, path)
        assert shown is not None and not shown.available
    assert coordinator.diagnostics_summary()["answer_waves"]["not_found"] == 0


def _item(path: str, status: int | None, resource: Resource | None = None):
    return BatchItemResult("gw", path, status, resource=resource)


def test_wave_needs_three_held_readings_and_no_data() -> None:
    held = frozenset({"/a", "/b", "/c"})
    wave = (_item("/a", 404), _item("/b", 404), _item("/c", 404), _item("/n", 404))
    assert is_not_found_wave(wave, held)
    # Two held readings are not enough, even with server errors beside them.
    assert not is_not_found_wave(
        (_item("/a", 404), _item("/b", 404), _item("/c", 504)), held
    )
    # A reading with data or a refusal (403) is an answer of the gateway.
    data = Resource("/d", value=1.0, has_value=True)
    assert not is_not_found_wave((*wave, _item("/d", 200, data)), held)
    assert not is_not_found_wave((*wave, _item("/f", 403)), held)
    # 406, server errors and no answer in time may come beside them.
    assert is_not_found_wave(
        (*wave, _item("/x", 406), _item("/y", 503), _item("/z", 499)), held
    )


def test_only_held_readings_and_406_turn_into_wave_items() -> None:
    held = frozenset({"/a", "/b", "/c"})
    results = (
        _item("/a", 404),
        _item("/b", 404),
        _item("/c", 404),
        _item("/new", 404),
        _item("/x", 406),
    )
    converted, kind = without_waves(results, held)
    assert kind == "not_found"
    assert [isinstance(item.error, NotFoundWave) for item in converted] == [
        True,
        True,
        True,
        False,
        False,
    ]
    assert isinstance(converted[4].error, RefusalWave) and is_wave_item(converted[4])
    # A reading without a good value keeps its explicit 404.
    assert converted[3].status == 404
    # A 406 wave stays one; nothing else is a wave.
    refusal = tuple(_item(path, 406) for path in ("/a", "/b", "/c"))
    assert without_waves(refusal, frozenset())[1] == "not_acceptable"
    assert without_waves(results[:2], held) == (results[:2], None)
