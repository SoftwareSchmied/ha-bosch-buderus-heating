"""P84: odd value shapes in every reading of a cloud system, over real
cycles of a set-up entry.

Each value-holding reading of a system behind the cloud is answered with one
odd value after the other (texts of NaN and infinity, numbers at and beyond
the float range, a comma decimal, padded numbers, booleans, long and Unicode
texts, NaN as a JSON token). Throughout, no log record carries a traceback or
an error, every entity keeps a state, no numeric sensor shows NaN or an
infinite number, no state exceeds Home Assistant's length, and the next
normal cycle restores the states.
"""

from __future__ import annotations

import logging
import math
import re
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from typing import Any

import pytest

from tests.helpers.chaos_external import to_wire
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import Clock, cloud_patches
from tests.test_chaos_coordinator_answers import FuzzCloud
from tests.test_p84_digit_texts import LONG_DIGITS
from tests.test_x40_golden import (
    PLANTS,
    close_local_view,
    managed_entry,
    open_local_view,
    source_of,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

PLANT_NAMES = (
    "k40_cloud",
    "connectkey_zone_climate",
    "connectkey_readings",
    "rrc_readings",
    "rrc_tc100",
    "icom_readings",
    "water_softener_readings",
    "wddw2_readings",
)
UNICODE = "".join(map(chr, (0xC4, 0x20AC, 0x1F600, 0x0)))
VALUES: tuple[Any, ...] = (
    "NaN",
    "Infinity",
    "-Infinity",
    "nan",
    "inf",
    "1e400",
    "21,5",
    " 21.5 ",
    True,
    False,
    1e308,
    -1e308,
    2**64,
    -(2**63),
    -40,
    "",
    "x" * 5000,
    UNICODE,
    float("nan"),
    float("inf"),
)
NOT_FINITE = {"nan", "inf", "-inf", "infinity", "-infinity"}


class _Records(logging.Handler):
    def __init__(self) -> None:
        super().__init__(logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@contextmanager
def _all_logs() -> Iterator[list[logging.LogRecord]]:
    """Every record of Home Assistant and the integration."""
    handler = _Records()
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        yield handler.records
    finally:
        root.removeHandler(handler)


# Home Assistant itself shows a text state beyond its length as unknown and
# logs that (a finding of P84, left as it is).
_TOO_LONG = re.compile(r"is longer than 255, falling back to unknown$")


def _problems(records: list[logging.LogRecord]) -> list[str]:
    return [
        f"{record.name}: {record.getMessage()[:300]}"
        for record in records
        if (record.exc_info is not None or record.levelno >= logging.ERROR)
        and not (
            record.name == "homeassistant.core"
            and _TOO_LONG.search(record.getMessage())
        )
    ]


def _states(hass: Any, own: set[str]) -> dict[str, Any]:
    return {entity_id: hass.states.get(entity_id) for entity_id in own}


def _odd_states(states: dict[str, Any]) -> list[str]:
    odd = []
    for entity_id, state in states.items():
        if state is None:
            odd.append(f"{entity_id}: gone")
            continue
        if len(state.state) > 255:
            odd.append(f"{entity_id}: state of {len(state.state)} characters")
        numeric = (
            "unit_of_measurement" in state.attributes
            or "state_class" in state.attributes
        )
        options = state.attributes.get("options")
        shown = (*(options or ()), "unknown", "unavailable")
        if options is not None and state.state not in shown:
            odd.append(f"{entity_id}: {state.state[:40]} is no option")
        if numeric and state.state.casefold() in NOT_FINITE:
            odd.append(f"{entity_id}: {state.state}")
        for name, value in state.attributes.items():
            if isinstance(value, float) and not math.isfinite(value):
                odd.append(f"{entity_id}: {name} {value}")
    return odd


@pytest.mark.parametrize("plant", PLANT_NAMES)
async def test_odd_values_in_every_reading_leave_the_states(hass, plant: str) -> None:
    built = PLANTS[plant].build()
    cloud = FuzzCloud(
        dict(built.tree), forbidden=built.forbidden, missing_as_500=built.missing_as_500
    )
    clock = Clock()
    gateway = PLANTS[plant].gateway
    entry = managed_entry(hass, gateway)
    found: dict[str, list[str]] = {}
    with _all_logs() as records, ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, gateway))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        source = source_of(entry)
        own = {state.entity_id for state in hass.states.async_all()}
        before = {k: v.state for k, v in _states(hass, own).items() if v}
        records.clear()
        for value in VALUES:
            cloud.answers = {
                path: {**to_wire(resource), "value": value}
                for path, resource in cloud.tree.items()
                if resource.has_value
            }
            clock.now += 3600
            await source.async_refresh()
            await hass.async_block_till_done()
            odd = _odd_states(_states(hass, own)) + _problems(records)
            if odd:
                found[repr(value)[:40]] = odd[:8]
            records.clear()
        cloud.answers = {}
        # Two normal cycles: a calculated state needs two readings in a row.
        for _ in range(2):
            clock.now += 3600
            await source.async_refresh()
            await hass.async_block_till_done()
        after = {k: v.state for k, v in _states(hass, own).items() if v}
        recovered = source.last_update_success
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    assert not found, "\n".join(f"{k}: {v}" for k, v in found.items())
    assert recovered
    assert {e for e, s in after.items() if s == "unavailable"} <= {
        e for e, s in before.items() if s == "unavailable"
    }


class _StatusCloud(FuzzCloud):
    """The bulk answer with one item's status as a text of 5000 digits."""

    async def _decoded(self, body: bytes) -> Any:
        payload = await super()._decoded(body)
        if isinstance(payload, list) and payload and "resourcePaths" in payload[0]:
            payload[0]["resourcePaths"][0]["serverStatus"] = LONG_DIGITS
        return payload


async def test_a_status_no_int_reads_fails_only_its_reading(hass) -> None:
    built = PLANTS["k40_cloud"].build()
    cloud = _StatusCloud(
        dict(built.tree), forbidden=built.forbidden, missing_as_500=built.missing_as_500
    )
    clock = Clock()
    gateway = PLANTS["k40_cloud"].gateway
    entry = managed_entry(hass, gateway)
    with _all_logs() as records, ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, gateway))
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        source = source_of(entry)
        own = {state.entity_id for state in hass.states.async_all()}
        before = {k: v.state for k, v in _states(hass, own).items() if v}
        for _ in range(2):
            clock.now += 3600
            await source.async_refresh()
            await hass.async_block_till_done()
        after = {k: v.state for k, v in _states(hass, own).items() if v}
        recovered = source.last_update_success
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    assert _problems(records) == []
    assert recovered
    unavailable = {e for e, s in after.items() if s == "unavailable"} - {
        e for e, s in before.items() if s == "unavailable"
    }
    assert len(unavailable) <= 3, sorted(unavailable)


def _local_readings(value: Any) -> tuple[Any, ...]:
    """The local capture with every value replaced; an answer the decoder
    refuses is left out, as a failed read is."""
    from custom_components.bosch_buderus_heating.local_api.errors import (
        LocalResourceError,
    )
    from tests.test_local_capture import _decode, capture

    readings = []
    for index, (path, body) in enumerate(capture()):
        changed = {**body, "value": value} if "value" in body else body
        try:
            readings.append(_decode(index, path, changed))
        except LocalResourceError:
            continue
    return tuple(readings)


async def test_odd_values_in_every_local_reading_leave_the_states(hass) -> None:
    from tests.test_local_capture import observations

    found: dict[str, list[str]] = {}
    with _all_logs() as records:
        coordinator, runtime, platforms = await open_local_view(hass, observations())
        own = {state.entity_id for state in hass.states.async_all()}
        before = {k: v.state for k, v in _states(hass, own).items() if v}
        records.clear()
        for value in VALUES:
            runtime.publish(_local_readings(value))
            await coordinator.async_refresh()
            await hass.async_block_till_done()
            odd = _odd_states(_states(hass, own)) + _problems(records)
            if odd:
                found[repr(value)[:40]] = odd[:8]
            records.clear()
        for _ in range(2):
            runtime.publish(observations())
            await coordinator.async_refresh()
            await hass.async_block_till_done()
        after = {k: v.state for k, v in _states(hass, own).items() if v}
        recovered = coordinator.last_update_success
        await close_local_view(hass, coordinator, platforms)
    assert not found, "\n".join(f"{k}: {v}" for k, v in found.items())
    assert recovered
    assert {e for e, s in after.items() if s == "unavailable"} <= {
        e for e, s in before.items() if s == "unavailable"
    }
