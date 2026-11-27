"""P12.1: the valve calibration of a radiator thermostat as a button.

Real setups and coordinator cycles against the fake cloud with
``device_settings.json`` (eight radiator thermostats with a writable
calibration trigger). A press reads the trigger and the valve status again,
sends "true" exactly once and reads the status every 10 seconds, at most six
times. Everything is synthetic; nothing here is confirmed on hardware.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import rrc_device_setting_entities
from custom_components.bosch_buderus_heating.pointt import PointTError, Resource
from custom_components.bosch_buderus_heating.rrc_device_settings import (
    calibration_step,
    valve_states,
)
from tests.helpers.rrc_cloud import Clock, RrcCloud
from tests.helpers.write_contract import write_error
from tests.test_rrc_device_settings import (
    _enable,
    _entries,
    _setup,
    _teardown,
    legacy_setup_path,  # noqa: F401 - the autouse fixture of these setups
    tree,
    wire,
)

CALIBRATION = "/devices/device2/etrv/valveCalibration"
STATUS = "/devices/device2/etrv/status"
BUTTON_ID = ("button", "gateway-one:devices:device2:etrv:valveCalibration:control")
TOO_TIGHT = ["VALVE_TOO_TIGHT"]
DONE = ["VALVE_ADAPTION_SUCESSFUL"]
RUNNING = ["VALVE_ADAPTION_IN_PROGRESS"]

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


class SequenceCloud(RrcCloud):
    """The fake cloud; the single reads of a path answer from a sequence
    (a value, or an HTTP status for an error), a PUT may fail."""

    def __init__(self, resources: dict[str, Resource]) -> None:
        super().__init__(resources)
        self.sequence: dict[str, list[Any]] = {}
        self.put_errors: dict[str, PointTError] = {}

    async def get_resource(self, gateway_id, path, **kwargs):
        queue = self.sequence.get(path)
        if queue:
            item = queue.pop(0)
            if isinstance(item, int):
                self.down[path] = item
            else:
                self.down.pop(path, None)
                self.tree[path] = replace(self.tree[path], value=item, has_value=True)
        return await super().get_resource(gateway_id, path, **kwargs)

    async def put_resource_value(self, gateway_id, path, value, **kwargs):
        if path in self.put_errors:
            self._write("PUT", path, value)
            raise self.put_errors[path]
        return await super().put_resource_value(gateway_id, path, value, **kwargs)


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """The waits between the status reads, without waiting."""
    recorded: list[float] = []

    async def sleep(delay: float) -> None:
        recorded.append(delay)

    monkeypatch.setattr(rrc_device_setting_entities, "_sleep", sleep)
    return recorded


def status_reads(cloud: RrcCloud) -> int:
    return cloud.single.count(STATUS)


async def _ready(hass: HomeAssistant, cloud: RrcCloud):
    entry, stack = await _setup(hass, cloud, Clock())
    await _enable(hass, entry, BUTTON_ID)
    return entry, stack


def _button(hass: HomeAssistant, entry):
    return hass.states.get(_entries(hass, entry)[BUTTON_ID].entity_id)


async def _press(hass: HomeAssistant, entry) -> None:
    await hass.services.async_call(
        "button", "press", {"entity_id": _button(hass, entry).entity_id}, blocking=True
    )
    await hass.async_block_till_done(wait_background_tasks=True)


# ------------------------------------------------------------ pure parts


@pytest.mark.parametrize(
    ("before", "after", "step"),
    [
        (set(), RUNNING, "started"),
        (set(), ["VALVE_RUN_TO_STARTING_POSITION"], "started"),
        (set(), DONE, "finished"),
        (set(), ["VALVE_ADAPTION_SUCCESSFUL"], "finished"),
        (set(DONE), DONE, None),
        (set(DONE), RUNNING, "started"),
        (set(), TOO_TIGHT, "problem"),
        (set(TOO_TIGHT), TOO_TIGHT, None),
        (set(TOO_TIGHT), [*TOO_TIGHT, *RUNNING], "started"),
        (set(), [*RUNNING, "VALVE_ERROR_POSITION"], "problem"),
        (set(), [], None),
        (set(), None, None),
    ],
)
def test_one_status_reading_after_the_press(
    before: set[str], after: list[str] | None, step: str | None
) -> None:
    states = (
        None
        if after is None
        else valve_states(wire(STATUS, type="stringArray", value=after))
    )
    assert calibration_step(frozenset(before), states) == step


def test_the_states_come_from_both_forms() -> None:
    objects = wire(
        STATUS,
        type="stringArray",
        value=[{"id": 2, "valve": "valve_adaption_in_progress", "battery": "ok"}],
    )
    assert valve_states(objects) == frozenset(RUNNING)
    assert valve_states(wire(STATUS, type="stringArray", value=[1])) is None
    assert valve_states(None) is None


# ------------------------------------------------------------ real setups


async def test_a_button_only_for_a_writable_trigger(hass: HomeAssistant) -> None:
    resources = tree()
    resources["/devices/device3/etrv/valveCalibration"] = replace(
        resources["/devices/device3/etrv/valveCalibration"],
        metadata=replace(
            resources["/devices/device3/etrv/valveCalibration"].metadata,
            writable=False,
        ),
    )
    # Device 4 does not report the trigger at all (TC100.2 diagnostics).
    del resources["/devices/device4/etrv/valveCalibration"]
    cloud = SequenceCloud(resources)
    entry, stack = await _setup(hass, cloud, Clock())
    try:
        entries = _entries(hass, entry)
        buttons = {
            key[1]: item
            for key, item in entries.items()
            if key[0] == "button" and key[1].endswith(":valveCalibration:control")
        }
        assert sorted(buttons) == sorted(
            f"gateway-one:devices:device{n}:etrv:valveCalibration:control"
            for n in (2, 5, 6, 7, 8, 9)
        )
        assert all(
            item.disabled_by is er.RegistryEntryDisabler.INTEGRATION
            and item.entity_category is EntityCategory.CONFIG
            and item.translation_key == "rrc_valve_calibration"
            for item in buttons.values()
        )
        # Reading the trigger sends nothing; its reading is a disabled mirror.
        assert not cloud.written()
        mirror = entries[
            ("sensor", "gateway-one:devices:device2:etrv:valveCalibration")
        ]
        assert mirror.disabled_by is er.RegistryEntryDisabler.INTEGRATION
        assert mirror.entity_category is EntityCategory.DIAGNOSTIC
        diagnostics = entry.runtime_data.coordinators[0]
        from custom_components.bosch_buderus_heating.rrc_device_settings import (
            diagnostics as settings_diagnostics,
        )

        counted = settings_diagnostics(diagnostics.resources)
        assert counted["leaves"]["etrv/valveCalibration"] == 7
        assert counted["valve_calibration_writable"] == 6
    finally:
        await _teardown(hass, entry, stack)


async def test_adapting_then_successful_confirms(
    hass: HomeAssistant, waits: list[float]
) -> None:
    cloud = SequenceCloud(tree())
    entry, stack = await _ready(hass, cloud)
    try:
        before = status_reads(cloud)
        cloud.sequence[STATUS] = [[], RUNNING, DONE]
        await _press(hass, entry)
        assert cloud.written() == [("PUT", CALIBRATION, "true")]
        # One read before the PUT, two after it: finished with the second.
        assert status_reads(cloud) - before == 3
        assert waits == [10.0, 10.0]
        state = _button(hass, entry)
        assert state.attributes["calibration_result"] == "confirmed"
        assert state.attributes["calibration_finished_at"] is not None
        # Counted with the RRC writes outside a contract write rule.
        stats = entry.runtime_data.coordinators[0].rrc_write_stats.snapshot("core")
        assert stats["writes_sent"] == 1
    finally:
        await _teardown(hass, entry, stack)


async def test_successful_before_and_after_is_not_confirmed(
    hass: HomeAssistant, waits: list[float]
) -> None:
    cloud = SequenceCloud(tree())
    entry, stack = await _ready(hass, cloud)
    try:
        before = status_reads(cloud)
        cloud.sequence[STATUS] = [DONE] * 7
        await _press(hass, entry)
        assert len(cloud.written()) == 1
        # At most six reads after the PUT, 10 s apart: one minute.
        assert status_reads(cloud) - before == 7
        assert waits == [10.0] * 6
        assert _button(hass, entry).attributes["calibration_result"] == (
            "sent_not_confirmed"
        )
    finally:
        await _teardown(hass, entry, stack)


async def test_a_new_valve_problem_is_reported(
    hass: HomeAssistant, waits: list[float]
) -> None:
    cloud = SequenceCloud(tree())
    entry, stack = await _ready(hass, cloud)
    try:
        cloud.sequence[STATUS] = [[], RUNNING, TOO_TIGHT]
        await _press(hass, entry)
        assert _button(hass, entry).attributes["calibration_result"] == "problem"
        assert len(waits) == 2
    finally:
        await _teardown(hass, entry, stack)


async def test_the_object_form_confirms_a_start(
    hass: HomeAssistant, waits: list[float]
) -> None:
    cloud = SequenceCloud(tree())
    entry, stack = await _ready(hass, cloud)
    try:
        adapting = [{"id": 2, "valve": "VALVE_ADAPTION_IN_PROGRESS", "battery": "ok"}]
        cloud.sequence[STATUS] = [[], adapting, *[adapting] * 5]
        await _press(hass, entry)
        assert _button(hass, entry).attributes["calibration_result"] == "confirmed"
        assert waits == [10.0] * 6
    finally:
        await _teardown(hass, entry, stack)


async def test_a_missing_status_leaves_it_unconfirmed(
    hass: HomeAssistant, waits: list[float]
) -> None:
    cloud = SequenceCloud(tree())
    entry, stack = await _ready(hass, cloud)
    try:
        before = status_reads(cloud)
        cloud.sequence[STATUS] = [404]
        await _press(hass, entry)
        assert cloud.written() == [("PUT", CALIBRATION, "true")]
        assert status_reads(cloud) - before == 1
        assert waits == []
        assert _button(hass, entry).attributes["calibration_result"] == (
            "sent_not_confirmed"
        )
    finally:
        await _teardown(hass, entry, stack)


async def test_failed_status_reads_after_the_press_leave_it_unconfirmed(
    hass: HomeAssistant, waits: list[float]
) -> None:
    cloud = SequenceCloud(tree())
    entry, stack = await _ready(hass, cloud)
    try:
        cloud.sequence[STATUS] = [[], *[500] * 6]
        await _press(hass, entry)
        assert len(cloud.written()) == 1
        assert waits == [10.0] * 6
        assert _button(hass, entry).attributes["calibration_result"] == (
            "sent_not_confirmed"
        )
    finally:
        await _teardown(hass, entry, stack)


@pytest.mark.parametrize("status", [400, 403, 404, 409])
async def test_a_refused_press_reads_nothing_after_it(
    hass: HomeAssistant, waits: list[float], status: int
) -> None:
    """P03: a client error refused the trigger; nothing is read back or
    sent again."""
    cloud = SequenceCloud(tree())
    entry, stack = await _ready(hass, cloud)
    try:
        cloud.put_errors[CALIBRATION] = write_error(status, CALIBRATION)
        before = status_reads(cloud)
        with pytest.raises(HomeAssistantError) as refused:
            await _press(hass, entry)
        assert refused.value.translation_key == "write_refused"
        assert cloud.written() == [("PUT", CALIBRATION, "true")]
        assert status_reads(cloud) - before == 1
        assert waits == []
        assert _button(hass, entry).attributes["calibration_result"] is None
    finally:
        await _teardown(hass, entry, stack)


async def test_a_timed_out_press_is_decided_by_the_valve_status(
    hass: HomeAssistant, waits: list[float]
) -> None:
    cloud = SequenceCloud(tree())
    entry, stack = await _ready(hass, cloud)
    try:
        cloud.timeout_after_write[CALIBRATION] = True
        cloud.sequence[STATUS] = [[], RUNNING, DONE]
        await _press(hass, entry)
        assert len(cloud.written()) == 1
        assert _button(hass, entry).attributes["calibration_result"] == "confirmed"
    finally:
        await _teardown(hass, entry, stack)


async def test_a_second_press_while_checking_is_refused_unsent(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = asyncio.Event()

    async def sleep(_delay: float) -> None:
        await release.wait()

    monkeypatch.setattr(rrc_device_setting_entities, "_sleep", sleep)
    cloud = SequenceCloud(tree())
    entry, stack = await _ready(hass, cloud)
    try:
        cloud.sequence[STATUS] = [[], DONE]
        entity_id = _button(hass, entry).entity_id
        await hass.services.async_call(
            "button", "press", {"entity_id": entity_id}, blocking=True
        )
        assert _button(hass, entry).attributes["calibration_result"] == "running"
        with pytest.raises(ServiceValidationError) as refused:
            await hass.services.async_call(
                "button", "press", {"entity_id": entity_id}, blocking=True
            )
        assert refused.value.translation_key == "rrc_valve_calibration_running"
        assert len(cloud.written()) == 1
        release.set()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert _button(hass, entry).attributes["calibration_result"] == "confirmed"
    finally:
        release.set()
        await _teardown(hass, entry, stack)


class SlowTriggerCloud(SequenceCloud):
    """The fresh read of the trigger takes a moment, so that a second press
    arrives while the first one has not sent yet."""

    async def get_resource(self, gateway_id, path, **kwargs):
        if path == CALIBRATION:
            await asyncio.sleep(0.05)
        return await super().get_resource(gateway_id, path, **kwargs)


async def test_two_presses_at_once_send_one_request(
    hass: HomeAssistant, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A double click or two automations: the second press arrives before
    the first one has sent; it is refused and sends nothing."""
    release = asyncio.Event()

    async def sleep(_delay: float) -> None:
        await release.wait()

    monkeypatch.setattr(rrc_device_setting_entities, "_sleep", sleep)
    cloud = SlowTriggerCloud(tree())
    entry, stack = await _ready(hass, cloud)
    try:
        cloud.sequence[STATUS] = [[], DONE]
        entity_id = _button(hass, entry).entity_id
        results = await asyncio.gather(
            *(
                hass.services.async_call(
                    "button", "press", {"entity_id": entity_id}, blocking=True
                )
                for _ in range(2)
            ),
            return_exceptions=True,
        )
        assert cloud.written() == [("PUT", CALIBRATION, "true")]
        refused = [item for item in results if isinstance(item, Exception)]
        assert len(refused) == 1
        assert isinstance(refused[0], ServiceValidationError)
        assert refused[0].translation_key == "rrc_valve_calibration_running"
        release.set()
        await hass.async_block_till_done(wait_background_tasks=True)
        assert _button(hass, entry).attributes["calibration_result"] == "confirmed"
    finally:
        release.set()
        await _teardown(hass, entry, stack)


async def test_a_press_refused_by_the_cloud_allows_the_next_press(
    hass: HomeAssistant, waits: list[float]
) -> None:
    """The lock of a press ends with it: after a refusal a later press is
    sent again."""
    cloud = SequenceCloud(tree())
    entry, stack = await _ready(hass, cloud)
    try:
        cloud.put_errors[CALIBRATION] = write_error(403, CALIBRATION)
        with pytest.raises(HomeAssistantError):
            await _press(hass, entry)
        del cloud.put_errors[CALIBRATION]
        cloud.sequence[STATUS] = [[], DONE]
        await _press(hass, entry)
        assert cloud.written() == [("PUT", CALIBRATION, "true")] * 2
        assert _button(hass, entry).attributes["calibration_result"] == "confirmed"
    finally:
        await _teardown(hass, entry, stack)


async def test_a_trigger_no_longer_writable_is_refused_unsent(
    hass: HomeAssistant, waits: list[float]
) -> None:
    cloud = SequenceCloud(tree())
    entry, stack = await _ready(hass, cloud)
    try:
        current = cloud.tree[CALIBRATION]
        cloud.tree[CALIBRATION] = replace(
            current, metadata=replace(current.metadata, writable=False)
        )
        with pytest.raises(ServiceValidationError):
            await _press(hass, entry)
        assert cloud.written() == []
    finally:
        await _teardown(hass, entry, stack)
