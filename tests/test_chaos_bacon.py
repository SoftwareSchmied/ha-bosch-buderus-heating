"""Stateful chaos runs over a separately connected cloud device (MQTT).

A Hypothesis state machine drives an air conditioner of the additional cloud
(real config entry, real platforms, the real account session) through random
sequences of changes through Home Assistant's actions, answers of the device
(confirmed, only desired, retained, rejected, none, a lost acknowledgement,
the device going offline, the connection dropping), new device states,
connections lost and back, time passing, two changes at once, reloads and
restarts. After every step it checks:

- a change publishes at most one update (two changes at once: two);
- nothing logs an error or a traceback, and no action raises anything but
  Home Assistant's own errors;
- once the connection is back and the device reports, the air conditioner
  and its connection reading are available again;
- an unloaded entry leaves no task, timer or listener behind and no
  listener on the account.

The profile "chaos" runs long sequences; ``BBH_CHAOS_EXAMPLES`` limits how
many.
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
from contextlib import ExitStack, suppress
from datetime import timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import aiomqtt
import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st
from hypothesis.stateful import (
    RuleBasedStateMachine,
    invariant,
    precondition,
    rule,
    run_state_machine_as_test,
)

from custom_components.bosch_buderus_heating.config_flow import BoschBuderusConfigFlow
from tests.ha_test_helpers import async_fire_time_changed
from tests.helpers.chaos_coordinator import (
    Leftovers,
    LogWatch,
    LoopBridge,
    choices,
    run_machine,
)
from tests.test_bacon_ha import entry as bacon_entry
from tests.test_bacon_rac import configured
from tests.test_bacon_session import emit

pytestmark = [pytest.mark.chaos, pytest.mark.usefixtures("enable_custom_integrations")]

CHAOS = os.environ.get("BBH_HYPOTHESIS_PROFILE") == "chaos"
PACKAGE = "custom_components.bosch_buderus_heating"
SERIAL = "serial-A"
CLIMATE = "climate.appliance_rial_a_air_conditioner"
CONNECTION = "binary_sensor.appliance_rial_a_device_connection"
# How the device and the cloud answer an update.
OUTCOMES = (
    "reported",
    "desired",
    "retained",
    "rejected",
    "silent",
    "lost_acknowledgement",
    "offline",
    "disconnect",
)


class Broker:
    """The MQTT broker of the account: answers reads and updates."""

    def __init__(self, account: Any, data: dict[str, Any]) -> None:
        self.account = account
        self.data = data
        self.outcome = "reported"
        self.updates: list[dict[str, Any]] = []
        # X70: a command left unconfirmed is taken back ({field: null}); that
        # is no second command.
        self.withdrawals: list[dict[str, Any]] = []

    def attach(self) -> None:
        self.account._mqtt = SimpleNamespace(publish=self.publish)

    async def publish(self, name: str, payload: Any, **kwargs: Any) -> None:
        assert kwargs == {"qos": 1, "retain": False}
        account, data = self.account, self.data
        if name.endswith("/get"):
            if self.outcome not in ("silent", "offline", "disconnect"):
                emit(account, "shadows/state/get/accepted", data["shadow"], SERIAL)
            return
        desired = json.loads(payload)["state"]["desired"]
        if desired and all(value is None for value in desired.values()):
            self.withdrawals.append(desired)
        else:
            self.updates.append(desired)
        # The shadow of the cloud: its version only grows.
        response = copy.deepcopy(data["shadow"])
        response["version"] += 1
        outcome = self.outcome
        if outcome in ("reported", "lost_acknowledgement"):
            response["state"]["reported"].update(desired)
            data["shadow"] = response
            emit(account, "shadows/state/update/accepted", response, SERIAL)
            if outcome == "lost_acknowledgement":
                raise aiomqtt.MqttError("PUBACK lost")
        elif outcome == "retained":
            # Only the stored copy comes again; the device answers nothing.
            emit(
                account,
                "shadows/state/update/accepted",
                data["shadow"],
                SERIAL,
                retained=True,
            )
        elif outcome == "desired":
            response["state"]["desired"] = desired
            data["shadow"] = response
            emit(account, "shadows/state/update/accepted", response, SERIAL)
        elif outcome == "rejected":
            emit(account, "shadows/state/update/rejected", {"code": 400}, SERIAL)
        elif outcome == "offline":
            emit(account, "topics/info", {**data["info"], "online": False}, SERIAL)
        elif outcome == "disconnect":
            account._disconnected()


class AirConditioner(RuleBasedStateMachine):
    """One installation with an air conditioner of the additional cloud."""

    hass: Any = None
    freezer: Any = None
    # The run before the run, which loads the components (no checks).
    warming_up = False

    def __init__(self) -> None:
        super().__init__()
        self.bridge = LoopBridge(self.hass, self.freezer)
        self.account, _entity, self.data = configured("ac_186i3")
        self.broker = Broker(self.account, self.data)
        self.broker.attach()
        self.stamp = 10
        self.stack = ExitStack()

        async def wait() -> None:
            await asyncio.Event().wait()

        for item in (
            patch.object(BoschBuderusConfigFlow, "VERSION", 3),
            patch(f"{PACKAGE}.BaconAccount", return_value=self.account),
            patch.object(self.account, "run", side_effect=wait),
        ):
            self.stack.enter_context(item)
        self.watch = LogWatch()
        self.stack.enter_context(self.watch.watching())
        self.leftovers = Leftovers(self.hass)
        self.entry = bacon_entry(self.hass)
        self.loaded = False
        try:
            self.bridge.run(self._start)
            assert self._available() >= {CLIMATE, CONNECTION}, self._available()
        except BaseException:
            self.stack.close()
            raise

    # ------------------------------------------------------------ helpers
    async def _start(self) -> None:
        self.leftovers.mark()
        assert await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.hass.async_block_till_done()
        self.loaded = True

    async def _stop(self) -> None:
        self.loaded = False
        assert await self.hass.config_entries.async_unload(self.entry.entry_id)
        await self.hass.async_block_till_done()
        self.freezer.tick(timedelta(hours=1))
        async_fire_time_changed(self.hass)
        await self.hass.async_block_till_done()
        left = self.leftovers.found()
        assert self.warming_up or not left, f"An unloaded entry left behind: {left}"
        assert not self.account._listeners, "The account still has listeners"

    def _reconnect(self) -> None:
        """A new connection of the account; the device reports on it."""
        self.account.connected = True
        self.account.generation += 1
        self.broker.attach()
        self.stamp += 1
        data = self.data
        emit(self.account, "topics/info", {**data["info"], "timestamp": self.stamp})
        emit(self.account, "topics/meta", data["metadata"], retained=True)
        emit(
            self.account,
            "topics/sensor",
            {"items": [{**data["sensor"]["items"][0], "timestamp": self.stamp}]},
        )
        emit(self.account, "shadows/state/get/accepted", data["shadow"])

    def _available(self) -> set[str]:
        return {
            item.entity_id
            for item in er.async_entries_for_config_entry(
                er.async_get(self.hass), self.entry.entry_id
            )
            if item.disabled_by is None
            and (state := self.hass.states.get(item.entity_id)) is not None
            and state.state != STATE_UNAVAILABLE
        }

    def _action(self, data: st.DataObject) -> tuple[str, dict[str, Any]] | None:
        _which, kind, value, _extra = choices(data)
        state = self.hass.states.get(CLIMATE)
        if state is None or state.state == STATE_UNAVAILABLE:
            return None
        attributes = state.attributes
        kind_name = ("temperature", "hvac", "fan", "swing", "turn_on", "turn_off")[
            kind % 6
        ]
        for name, key, service in (
            ("hvac", "hvac_modes", "set_hvac_mode"),
            ("fan", "fan_modes", "set_fan_mode"),
            ("swing", "swing_modes", "set_swing_mode"),
        ):
            options = list(attributes.get(key) or ())
            if kind_name == name and options:
                return service, {key[:-1]: options[value % len(options)]}
        if kind_name in ("turn_on", "turn_off"):
            return kind_name, {}
        low, high = int(attributes["min_temp"]), int(attributes["max_temp"])
        return "set_temperature", {"temperature": low + value % (high - low + 1)}

    async def _call(self, action: tuple[str, dict[str, Any]]) -> None:
        service, service_data = action
        with suppress(HomeAssistantError):
            await self.hass.services.async_call(
                "climate",
                service,
                {"entity_id": CLIMATE, **service_data},
                blocking=True,
            )

    def _published_at_most(self, since: int, times: int, what: Any) -> None:
        sent = len(self.broker.updates) - since
        assert sent <= times, f"{what}: {sent} updates published"
        # A withdrawal takes back only a field a command set.
        commanded = {field for update in self.broker.updates for field in update}
        for withdrawal in self.broker.withdrawals:
            assert set(withdrawal) <= commanded, (
                f"{what}: withdrawal {withdrawal} of a field never commanded"
            )

    # ------------------------------------------------------------- rules
    @rule(outcome=st.sampled_from(OUTCOMES))
    def device_answers(self, outcome: str) -> None:
        self.broker.outcome = outcome

    @precondition(lambda self: self.loaded)
    @rule(data=st.data())
    def change(self, data: st.DataObject) -> None:
        action = self._action(data)
        if action is None:
            return
        since = len(self.broker.updates)

        async def run() -> None:
            await self._call(action)
            await self.hass.async_block_till_done()

        self.bridge.run(run)
        self._published_at_most(since, 1, action)

    @precondition(lambda self: self.loaded)
    @rule(data=st.data())
    def two_changes_at_once(self, data: st.DataObject) -> None:
        first, second = self._action(data), self._action(data)
        if first is None or second is None:
            return
        since = len(self.broker.updates)

        async def run() -> None:
            await asyncio.gather(self._call(first), self._call(second))
            await self.hass.async_block_till_done()

        self.bridge.run(run)
        self._published_at_most(since, 2, (first, second))

    @precondition(lambda self: self.loaded)
    @rule(
        setpoint=st.integers(17, 30),
        room=st.floats(10, 35, allow_nan=False).map(lambda value: round(value, 1)),
    )
    def device_reports(self, setpoint: int, room: float) -> None:
        async def run() -> None:
            shadow = copy.deepcopy(self.data["shadow"])
            shadow["version"] += 1
            shadow["state"]["reported"]["tempSetpoint"] = setpoint
            self.data["shadow"] = shadow
            self.stamp += 1
            emit(self.account, "shadows/state/update/accepted", shadow)
            item = {**self.data["sensor"]["items"][0], "timestamp": self.stamp}
            if "roomTemp" in item:
                item["roomTemp"] = room
            emit(self.account, "topics/sensor", {"items": [item]})
            await self.hass.async_block_till_done()

        self.bridge.run(run)

    @precondition(lambda self: self.loaded)
    @rule()
    def connection_lost(self) -> None:
        async def run() -> None:
            self.account._disconnected()
            await self.hass.async_block_till_done()

        self.bridge.run(run)

    @precondition(lambda self: self.loaded)
    @rule()
    def connection_back(self) -> None:
        async def run() -> None:
            self._reconnect()
            await self.hass.async_block_till_done()

        self.bridge.run(run)

    @precondition(lambda self: self.loaded)
    @rule(seconds=st.sampled_from((5, 60, 900, 3700)))
    def time_passes(self, seconds: int) -> None:
        async def run() -> None:
            self.freezer.tick(timedelta(seconds=seconds))
            async_fire_time_changed(self.hass)
            await self.hass.async_block_till_done()

        self.bridge.run(run)

    @precondition(lambda self: self.loaded)
    @rule(restart=st.booleans())
    def reload(self, restart: bool) -> None:
        async def run() -> None:
            if restart:
                await self._stop()
                self._reconnect()
                await self._start()
            else:
                assert await self.hass.config_entries.async_reload(self.entry.entry_id)
                self._reconnect()
                await self.hass.async_block_till_done()
                self.loaded = True

        self.bridge.run(run)

    @precondition(lambda self: self.loaded)
    @rule(data=st.data(), wait=st.integers(0, 10))
    def reload_while_changing(self, data: st.DataObject, wait: int) -> None:
        action = self._action(data)
        if action is None:
            return
        since = len(self.broker.updates)

        async def run() -> None:
            change = asyncio.ensure_future(self._call(action))
            for _ in range(wait):
                await asyncio.sleep(0)
            assert await self.hass.config_entries.async_reload(self.entry.entry_id)
            self._reconnect()
            await change
            await self.hass.async_block_till_done()

        self.bridge.run(run)
        self._published_at_most(since, 1, action)

    # -------------------------------------------------------- invariants
    @invariant()
    def nothing_logged_an_error(self) -> None:
        assert not self.watch.records, self.watch.lines()

    def teardown(self) -> None:
        try:
            if self.loaded:
                self.broker.outcome = "reported"

                async def run() -> None:
                    self._reconnect()
                    await self.hass.async_block_till_done()

                self.bridge.run(run)
                missing = {CLIMATE, CONNECTION} - self._available()
                assert not missing, (
                    f"Still unavailable after the device reported: {missing}"
                )
                self.bridge.run(self._stop)
        finally:
            try:

                async def remove() -> None:
                    await self.hass.config_entries.async_remove(self.entry.entry_id)
                    await self.hass.async_block_till_done()

                self.bridge.run(remove)
            finally:
                self.stack.close()


def _settings() -> settings:
    if CHAOS:
        return settings(
            settings.default,
            max_examples=int(os.environ.get("BBH_CHAOS_EXAMPLES", "1000")),
            stateful_step_count=100,
            suppress_health_check=(HealthCheck.too_slow,),
        )
    return settings(
        settings.default,
        max_examples=6,
        stateful_step_count=12,
        suppress_health_check=(HealthCheck.too_slow,),
    )


async def test_the_air_conditioner_stays_consistent_through_random_sequences(
    hass, freezer
) -> None:
    freezer.move_to("2026-11-20T10:00:00+00:00")
    AirConditioner.hass, AirConditioner.freezer = hass, freezer
    # Once before the run: the components of Home Assistant the entry loads
    # stay loaded with their listeners, which no entry leaves behind.
    AirConditioner.warming_up = True
    await run_machine(hass, lambda: AirConditioner().teardown())
    AirConditioner.warming_up = False
    try:
        await run_machine(
            hass,
            lambda: run_state_machine_as_test(AirConditioner, settings=_settings()),
        )
    finally:
        AirConditioner.hass = AirConditioner.freezer = None
