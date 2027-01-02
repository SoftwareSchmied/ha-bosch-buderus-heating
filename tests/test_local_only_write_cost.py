"""A local sensor writes its state without work for every other reading.

A K40 with local access can report well over a thousand signals, and one
pass of new local readings writes every local-only entity whose reading
changed. Each state write reads availability, value, unit, class, options
and attributes; within one update pass the shown reading cannot change, so
it is worked out once per entity and pass, and no entity walks the readings
of the other signals. The checks count calls instead of measuring time; a
generous time limit only backs them up.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import ExitStack, contextmanager
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import async_get_platforms

from custom_components.bosch_buderus_heating import local_only_sensor
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_api.catalog import request_for_path
from custom_components.bosch_buderus_heating.local_api.decoder import decode_resource
from custom_components.bosch_buderus_heating.local_only_sensor import (
    BoschBuderusLocalOnlySensor,
)
from tests.helpers.local_passes import passes_at_once
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import Clock, cloud_patches
from tests.test_local_capture import CONTEXT, OBSERVED_AT, observations
from tests.test_local_selection import LOCAL_BINDING, FakeSnapshot
from tests.test_x40_golden import FROZEN, PLANTS, managed_entry

# Above the about 1250 signals a K40 with local access reports.
MANY = 1300
FEW = 100
# Home Assistant reports a state write that takes longer than 0.4 s.
CPU_LIMIT = 0.1
# Walks through the published readings in one pass, independent of the
# number of sensors (0f no. 26, ON-2: one more for the readings only the
# local access has, which fill the gaps of the cloud).
WALKS = 6
# Properties one state write outside a pass reads the reading for.
OUTSIDE_READS = 20


def _signal(index: int, value: float) -> Any:
    """A synthetic controller signal: a temperature, a run time or a count."""
    letters = "".join(chr(97 + (index // 26**place) % 26) for place in range(3))
    kind = index % 3
    name = f"SRC.CUHP.HP1.Probe{letters.capitalize()}{('Temp', 'Time', 'Count')[kind]}"
    path = f"/signals/{name}"
    body: dict[str, Any] = {
        "id": path,
        "type": "floatValue" if kind == 0 else "integerValue",
        "writeable": 0,
        "value": value if kind == 0 else int(value),
    }
    if kind < 2:
        body["unitOfMeasure"] = ("C", "s")[kind]
    return decode_resource(
        request_for_path(path, signal_ids=(name,)),
        json.dumps(body).encode(),
        context=CONTEXT,
        observed_at=OBSERVED_AT,
        observed_monotonic=1000.0 + index,
    )


def _readings(count: int, base: float) -> tuple[Any, ...]:
    return (*observations(), *(_signal(i, base + i % 7) for i in range(count)))


class _State:
    """A published local state; counts each walk through its readings."""

    def __init__(self, readings: tuple[Any, ...], walks: Counter[str]) -> None:
        self._readings = readings
        self._walks = walks

    @property
    def current_observations(self) -> tuple[Any, ...]:
        self._walks["walks"] += 1
        return self._readings


class _Runtime:
    """Publishes states like the connection runtime: replaced, never changed."""

    def __init__(self, target: str, readings: tuple[Any, ...]) -> None:
        self.snapshot = FakeSnapshot(enabled=True, target=target)
        self.walks: Counter[str] = Counter()
        self.publish(readings)

    def publish(self, readings: tuple[Any, ...]) -> None:
        self.state = _State(readings, self.walks)

    def local_state(self, binding_id: str) -> _State | None:
        return self.state if binding_id == LOCAL_BINDING else None

    def subscribe(self, _listener: Any, **_kwargs: Any) -> Callable[[], None]:
        return lambda: None


@contextmanager
def _local_access(count: int, holder: dict[str, Any]) -> Iterator[None]:
    from custom_components.bosch_buderus_heating.local_selection import (
        LocalSelection,
    )
    from custom_components.bosch_buderus_heating.managed_pointt import (
        ManagedPointTCoordinator,
    )

    original = ManagedPointTCoordinator.__init__

    def init(self: Any, source: Any, client: Any, gateway: Any) -> None:
        original(self, source, client, gateway)
        passes_at_once(self)  # P71: the measured pass runs at once
        target = source.binding.target_id
        runtime = _Runtime(target, _readings(count, 20.0))
        self.local_selection = LocalSelection(runtime, target)
        holder["coordinator"], holder["runtime"] = self, runtime

    with patch.object(ManagedPointTCoordinator, "__init__", init):
        yield


class _Count:
    """Counts state writes of local-only sensors and the work behind them."""

    def __init__(self) -> None:
        self.calls: Counter[str] = Counter()
        self.slowest = 0.0

    def patches(self) -> list[Any]:
        sensor = BoschBuderusLocalOnlySensor
        write = sensor.async_write_ha_state
        shape = sensor._current_shape
        selected = sensor._selected_reading
        value = local_only_sensor.native_value

        def counted_write(entity: Any) -> None:
            self.calls["writes"] += 1
            start = time.thread_time()
            write(entity)
            self.slowest = max(self.slowest, time.thread_time() - start)

        def counted(name: str, function: Callable[..., Any]) -> Callable[..., Any]:
            def wrapper(*args: Any, **kwargs: Any) -> Any:
                self.calls[name] += 1
                return function(*args, **kwargs)

            return wrapper

        return [
            patch.object(sensor, "async_write_ha_state", counted_write),
            patch.object(sensor, "_current_shape", counted("shapes", shape)),
            patch.object(sensor, "_selected_reading", counted("readings", selected)),
            patch.object(local_only_sensor, "native_value", counted("values", value)),
        ]


async def _pass(hass: HomeAssistant, signals: int) -> dict[str, Any]:
    """Set up the K40 with every local-only sensor enabled, then publish new
    readings for every signal and count one pass of local readings."""
    plant = PLANTS["k40_cloud_local"]
    holder: dict[str, Any] = {}
    entry = managed_entry(hass, plant.gateway)
    count = _Count()
    with ExitStack() as stack:
        stack.enter_context(cloud_patches(plant.build(), Clock(), plant.gateway))
        stack.enter_context(_local_access(signals, holder))
        stack.enter_context(
            patch.object(
                BoschBuderusLocalOnlySensor,
                "entity_registry_enabled_default",
                property(lambda _self: True),
            )
        )
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        coordinator, runtime = holder["coordinator"], holder["runtime"]
        sensors = [
            entity
            for platform in async_get_platforms(hass, DOMAIN)
            for entity in platform.entities.values()
            if isinstance(entity, BoschBuderusLocalOnlySensor)
        ]
        for item in count.patches():
            stack.enter_context(item)
        runtime.publish(_readings(signals, 30.0))
        runtime.walks.clear()
        coordinator._local_updated()
        result: dict[str, Any] = {
            "sensors": len(sensors),
            "pass": {**count.calls, "walks": runtime.walks["walks"]},
            "slowest": count.slowest,
        }
        # Outside a pass (for example after a registry update): every
        # local-only sensor writes again without new readings.
        count.calls.clear()
        runtime.walks.clear()
        for sensor in sensors:
            sensor.async_write_ha_state()
        result["outside"] = {**count.calls, "walks": runtime.walks["walks"]}
        result["slowest"] = max(result["slowest"], count.slowest)
        # Removed, so a second plant in the same test starts from scratch.
        assert await hass.config_entries.async_remove(entry.entry_id)
        await hass.async_block_till_done()
    return result


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_one_pass_works_out_each_shown_reading_once(
    hass: HomeAssistant, freezer: Any
) -> None:
    freezer.move_to(FROZEN)
    many = await _pass(hass, MANY)
    # Every generated signal has its enabled local-only sensor.
    assert many["sensors"] > MANY
    written = many["pass"]["writes"]
    # Every generated signal changed; only changed ones are written (X16).
    assert MANY <= written <= many["sensors"]
    # One reading, one shape and one value per written sensor, although Home
    # Assistant reads availability, value, unit, class and attributes.
    assert many["pass"]["readings"] == written
    assert many["pass"]["shapes"] == written
    assert many["pass"]["values"] == written
    # The readings of the published state are walked a fixed number of times
    # per pass, never once for each sensor.
    assert many["pass"]["walks"] <= WALKS
    # A write outside a pass (entity added, registry entry changed) asks for
    # its own reading only and finds the readings of the unchanged state.
    assert many["outside"]["writes"] == many["sensors"]
    assert many["outside"]["walks"] == 0
    assert many["slowest"] < CPU_LIMIT


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_work_per_sensor_does_not_grow_with_the_signals(
    hass: HomeAssistant, freezer: Any
) -> None:
    freezer.move_to(FROZEN)
    few = await _pass(hass, FEW)
    many = await _pass(hass, MANY)

    def per_write(result: dict[str, Any], scope: str) -> dict[str, float]:
        calls = result[scope]
        return {
            name: calls[name] / calls["writes"]
            for name in ("readings", "shapes", "values")
        }

    once = dict.fromkeys(("readings", "shapes", "values"), 1.0)
    assert per_write(few, "pass") == per_write(many, "pass") == once
    # Outside a pass each property Home Assistant reads asks again; how often
    # depends on the kind of reading, never on the number of signals.
    for result in (few, many):
        assert max(per_write(result, "outside").values()) <= OUTSIDE_READS
    # A few walks per pass (the change check, the cached local-only readings,
    # the connection state), the same bound for 100 and for 1300 signals.
    assert few["pass"]["walks"] <= WALKS and many["pass"]["walks"] <= WALKS
    assert few["outside"]["walks"] == many["outside"]["walks"] == 0
    assert many["sensors"] - few["sensors"] == MANY - FEW
