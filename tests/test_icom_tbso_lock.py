"""The SmartGrid tariff optimisation (TBSO) of an iCom gateway and the
heating circuits (P11.1, R-30).

Every mode or setpoint write of a heating circuit (climate, number, select,
clear button, dialog) reads the state again with its guards in the same
request. While the gateway reports ``/application/tbso/enable`` as on:

- a new operating mode switches the optimisation off first (read back) and
  is then written once (``tbso_control``); a switch that cannot be written
  leaves the mode unsent;
- a setpoint (also the off with 0) is refused only while the current hour
  has a known tariff status (``tbso_hours.status_known``, like the older
  apps); then the climate offers no setpoint on its heating side (its
  cooling side stays free). Without a known status it is written.

Temperature levels and hot water stay free; a missing path, another gateway
family or an unknown value locks nothing. Every value is synthetic; the
writes run through the real coordinator and write service
(``tests/helpers/write_contract``).
"""

from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import patch

import pytest
from homeassistant.components.climate.const import ClimateEntityFeature, HVACMode
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating import coordinator as coordinator_module
from custom_components.bosch_buderus_heating import heating_climate, tbso_control
from custom_components.bosch_buderus_heating.config_flow import BoschBuderusOptionsFlow
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
    HeatingCircuitTemporaryClearButton,
)
from custom_components.bosch_buderus_heating.number import (
    BoschBuderusNumber,
    build_number_descriptions,
)
from custom_components.bosch_buderus_heating.pointt import ResourceNotFound
from custom_components.bosch_buderus_heating.runtime import BoschBuderusRuntimeData
from custom_components.bosch_buderus_heating.select import (
    BoschBuderusSelect,
    build_select_descriptions,
)
from custom_components.bosch_buderus_heating.variable_tariff import (
    TARIFF_ENABLE_PATH,
    TariffOptimisationActive,
    tariff_locks_write,
)
from custom_components.bosch_buderus_heating.variable_tariff_entities import (
    VariableTariffActiveBinarySensor,
)
from custom_components.bosch_buderus_heating.writes import number_policy_for_resource
from tests.helpers.write_contract import (
    ContractGateway,
    contract_coordinator,
)
from tests.test_heating_controls import scalar

ROOT = "/heatingCircuits/hc1"
MODE = ROOT + "/operationMode"
MANUAL = ROOT + "/manualRoomSetpoint"
TEMPORARY = ROOT + "/temporaryRoomSetpoint"
ECO = ROOT + "/temperatureLevels/eco"
DHW_HIGH = "/dhwCircuits/dhw1/temperatureLevels/high"
COOLING_MODE = ROOT + "/cooling/operationMode"
COOLING_SETPOINT = ROOT + "/cooling/roomTempSetpoint"
FEATURE = ClimateEntityFeature


def tbso(value: object) -> object:
    return scalar(TARIFF_ENABLE_PATH, value, options=("on", "off"))


def readings(
    *,
    mode: str = "manual",
    options: tuple[str, ...] = ("off", "manual", "auto"),
    tariff: object | None = "off",
    temporary: float | None = None,
    extra: tuple = (),
):
    items = [
        scalar(MODE, mode, options=options),
        scalar(MANUAL, 20),
        scalar(ROOT + "/roomtemperature", 21, writable=False),
        scalar(ROOT + "/currentRoomSetpoint", 20, writable=False),
        scalar(ECO, 17, minimum=5, maximum=20),
        scalar(DHW_HIGH, 50, minimum=40, maximum=60),
        *extra,
    ]
    if temporary is not None:
        items.append(scalar(TEMPORARY, temporary, minimum=5, maximum=30))
    if tariff is not None:
        items.append(tbso(tariff))
    return items


def plant(hass, *items, device_type: str | None = "icom"):
    gateway = ContractGateway(*items)
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    entity = HeatingCircuitClimate(coordinator, ROOT)
    entity.hass = hass
    return gateway, coordinator, entity


def switch_on_in_the_app(gateway: ContractGateway, value: str = "on") -> None:
    """The app switches TBSO on after the last poll (the gateway only)."""
    gateway.state[TARIFF_ENABLE_PATH] = tbso(value)


def number(hass, coordinator, path):
    resource = coordinator.data[path].resource
    (description,) = build_number_descriptions({path: resource})
    entity = BoschBuderusNumber(coordinator, description)
    entity.hass = hass
    return entity


def select(hass, coordinator, path):
    resource = coordinator.data[path].resource
    (description,) = build_select_descriptions({path: resource})
    entity = BoschBuderusSelect(coordinator, description)
    entity.hass = hass
    return entity


def button(hass, coordinator):
    entity = HeatingCircuitTemporaryClearButton(coordinator, ROOT)
    entity.hass = hass
    return entity


@contextmanager
def status_known(known: bool = True):
    """The current hour has a known tariff status (or not), for the climate
    and the write transaction alike."""
    with (
        patch.object(heating_climate, "tariff_status_known", return_value=known),
        patch.object(coordinator_module, "tariff_status_known", return_value=known),
    ):
        yield


@pytest.fixture(autouse=True)
def _notices():
    with patch.object(tbso_control.pn, "async_create") as created:
        yield created


async def _refused(call) -> None:
    with pytest.raises(ServiceValidationError) as caught:
        await call()
    assert caught.value.translation_key == "tbso_active"


def test_the_locked_writes():
    for path in (MODE, MANUAL, TEMPORARY, "/heatingCircuits/hc4/operationMode"):
        assert tariff_locks_write(path)
    for path in (
        ECO,
        ROOT + "/temperatureLevels/comfort2",
        ROOT + "/suWiSwitchMode",
        COOLING_MODE,
        DHW_HIGH,
        "/dhwCircuits/dhw1/operationMode",
        TARIFF_ENABLE_PATH,
        ROOT + "/operationModeX",
    ):
        assert not tariff_locks_write(path)


# --- TBSO on in the last reading: the climate offers no change ---------------


@pytest.mark.parametrize("value", ["on", "On", "ON"])
async def test_with_a_known_status_the_climate_offers_no_setpoint(hass, value):
    gateway, _, entity = plant(hass, *readings(tariff=value))
    with status_known():
        assert entity.hvac_mode == HVACMode.HEAT
        # R-30: the modes stay offered (they switch the optimisation off).
        assert entity.hvac_modes == [HVACMode.OFF, HVACMode.HEAT, HVACMode.AUTO]
        assert not entity.supported_features & FEATURE.TARGET_TEMPERATURE
        assert entity.extra_state_attributes["write_lock"] == "tbso"
        await _refused(lambda: entity.async_set_temperature(temperature=21))
    assert gateway.sent == [] and gateway.reads == []


@pytest.mark.parametrize("value", ["on", "ON"])
async def test_without_a_known_status_the_setpoint_stays_offered(hass, value):
    gateway, _, entity = plant(hass, *readings(tariff=value))
    with status_known(False):
        assert "write_lock" not in entity.extra_state_attributes
        assert entity.supported_features & FEATURE.TARGET_TEMPERATURE
        await entity.async_set_temperature(temperature=21.5)
    assert [(item.path, item.value) for item in gateway.sent] == [(MANUAL, 21.5)]


async def test_the_lock_also_covers_the_icom_off_with_zero(hass):
    """P10.3: a circuit without the mode off is switched off with 0, a
    setpoint; with a known status neither the off nor the on again is
    sent."""
    items = readings(options=("manual", "auto"), tariff="off")
    gateway, _coordinator, entity = plant(hass, *items)
    assert HVACMode.OFF in entity.hvac_modes
    assert entity.supported_features & FEATURE.TURN_OFF
    locked = readings(options=("manual", "auto"), tariff="on")
    gateway, _coordinator, entity = plant(hass, *locked)
    with status_known():
        await _refused(entity.async_turn_off)
        await _refused(lambda: entity.async_set_hvac_mode(HVACMode.OFF))
    assert gateway.sent == []
    # Switched off with 0 already: switching on again is refused as well.
    off = readings(options=("manual", "auto"), tariff="on")
    off[1] = scalar(MANUAL, 0)
    gateway, _coordinator, entity = plant(hass, *off)
    entity._last_manual = 20.0
    with status_known():
        await _refused(lambda: entity.async_set_hvac_mode(HVACMode.HEAT))
    assert gateway.sent == []


async def test_the_cooling_side_stays_free_while_tbso_is_on(hass):
    """The tariff optimisation locks only the writes it locks for the
    single controls (``tariff_locks_write``); the cooling side of a circuit
    is not among them."""
    from tests.test_heating_climate_cooling import (
        climate,
    )
    from tests.test_heating_climate_cooling import (
        readings as cooling_readings,
    )

    # An iCom circuit that cools is shown only (P10.1); it stays so, for
    # its season and not for the tariff.
    items = [*cooling_readings(cooling="manual"), tbso("on")]
    gateway, _, entity = climate(hass, *items, device_type="icom")
    assert entity.extra_state_attributes["write_lock"] == "season"
    assert entity.supported_features == FEATURE(0)
    with pytest.raises(ServiceValidationError):
        await entity.async_set_temperature(temperature=22.5)
    assert gateway.sent == []
    # A cooling side that offers changes (a K30/K40 circuit) keeps them while
    # the optimisation is on: none of its writes is a locked one.
    for path in (
        COOLING_MODE,
        COOLING_SETPOINT,
        ROOT + "/cooling/temperatureLevels/on",
    ):
        assert not tariff_locks_write(path)
    items = [*cooling_readings(cooling="manual"), tbso("on")]
    gateway, _, entity = climate(hass, *items)
    with patch.object(
        HeatingCircuitClimate, "_tariff_optimisation_on", return_value=True
    ):
        assert "write_lock" not in entity.extra_state_attributes
        assert entity.supported_features & FEATURE.TARGET_TEMPERATURE
        assert HVACMode.OFF in entity.hvac_modes
        await entity.async_set_temperature(temperature=22.5)
    assert [(item.path, item.value) for item in gateway.sent] == [
        (COOLING_SETPOINT, 22.5)
    ]


@pytest.mark.parametrize("locked", [MANUAL, TEMPORARY])
async def test_the_climate_lock_follows_the_locked_writes(hass, locked):
    """The climate asks the same rule as the single controls; a heating
    write the rule does not lock is not locked by the climate either, and
    the operating mode never locks the side (R-30)."""
    _gateway, _, entity = plant(hass, *readings(tariff="on"))
    with status_known():
        assert entity.extra_state_attributes["write_lock"] == "tbso"
        with patch.object(heating_climate, "tariff_locks_write", return_value=False):
            assert "write_lock" not in entity.extra_state_attributes
            assert entity.supported_features & FEATURE.TARGET_TEMPERATURE
        with patch.object(
            heating_climate,
            "tariff_locks_write",
            side_effect=lambda path: path == locked,
        ):
            # One locked write of the side is enough to lock the side.
            assert entity.extra_state_attributes["write_lock"] == "tbso"
        with patch.object(
            heating_climate,
            "tariff_locks_write",
            side_effect=lambda path: path == MODE,
        ):
            assert "write_lock" not in entity.extra_state_attributes
    _gateway, _, entity = plant(hass, *readings(tariff="off"))
    with status_known():
        assert "write_lock" not in entity.extra_state_attributes


# --- TBSO switched on after the last poll: the live value counts -------------


async def test_a_mode_change_switches_the_optimisation_off_first(hass, _notices):
    """R-30: like the apps, the optimisation goes off first (read back), then
    the mode is sent once, and a notice says so."""
    gateway, coordinator, entity = plant(hass, *readings())
    sensor = VariableTariffActiveBinarySensor(coordinator)
    assert sensor.is_on is False
    switch_on_in_the_app(gateway, "On")
    await entity.async_set_hvac_mode(HVACMode.AUTO)
    assert [(item.path, item.value) for item in gateway.sent] == [
        (TARIFF_ENABLE_PATH, "off"),
        (MODE, "auto"),
    ]
    # The first request read the mode, its guards and the tariff state.
    (paths,) = gateway.client.get_resources_bulk.await_args_list[0].args[1:]
    assert MODE in paths and TARIFF_ENABLE_PATH in paths
    assert gateway.read_back_count(TARIFF_ENABLE_PATH) >= 1
    assert sensor.is_on is False
    _notices.assert_called_once()
    assert _notices.call_args.args[3] == tbso_control.notification_id(
        coordinator.config_entry.entry_id
    )


async def test_a_mode_change_that_cannot_switch_it_off_sends_nothing(hass, _notices):
    """A switch the gateway reports as not writable: the mode is refused."""
    items = readings(
        tariff=None,
        extra=(
            scalar(TARIFF_ENABLE_PATH, "off", options=("on", "off"), writable=False),
        ),
    )
    gateway, _, entity = plant(hass, *items)
    gateway.state[TARIFF_ENABLE_PATH] = scalar(
        TARIFF_ENABLE_PATH, "on", options=("on", "off"), writable=False
    )
    await _refused(lambda: entity.async_set_hvac_mode(HVACMode.AUTO))
    assert gateway.sent == []
    _notices.assert_not_called()


@pytest.mark.parametrize("failure", [403, 404, 500])
async def test_a_failed_switch_off_sends_no_mode(hass, _notices, failure):
    """The switch-off is refused or stays open: the mode is not sent and the
    error of the switch is shown."""
    gateway, _, entity = plant(hass, *readings())
    switch_on_in_the_app(gateway)
    gateway.fail_next_write(failure, path=TARIFF_ENABLE_PATH)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_hvac_mode(HVACMode.AUTO)
    assert [item.path for item in gateway.sent] == [TARIFF_ENABLE_PATH]
    _notices.assert_not_called()


@pytest.mark.parametrize(
    ("mode", "temporary", "path"),
    [("manual", None, MANUAL), ("auto", -1.0, TEMPORARY)],
)
async def test_a_setpoint_change_sends_nothing_while_tbso_is_on(
    hass, mode, temporary, path
):
    gateway, _, entity = plant(hass, *readings(mode=mode, temporary=temporary))
    switch_on_in_the_app(gateway)
    with status_known():
        await _refused(lambda: entity.async_set_temperature(temperature=21.5))
    assert gateway.sent == []
    assert TARIFF_ENABLE_PATH in gateway.reads and path in gateway.reads


async def test_the_icom_off_with_zero_sends_nothing_while_tbso_is_on(hass):
    gateway, _, entity = plant(hass, *readings(options=("manual", "auto")))
    switch_on_in_the_app(gateway)
    with status_known():
        await _refused(entity.async_turn_off)
    assert gateway.sent == []


async def test_number_and_button_send_nothing_while_tbso_is_on(hass):
    gateway, coordinator, _ = plant(hass, *readings(mode="auto", temporary=22.0))
    switch_on_in_the_app(gateway)
    with status_known():
        await _refused(
            lambda: number(hass, coordinator, MANUAL).async_set_native_value(21)
        )
        await _refused(button(hass, coordinator).async_press)
    assert gateway.sent == []


async def test_the_mode_select_switches_the_optimisation_off_first(hass):
    gateway, coordinator, _ = plant(hass, *readings(mode="auto", temporary=22.0))
    switch_on_in_the_app(gateway)
    with status_known():
        await select(hass, coordinator, MODE).async_select_option("manual")
    assert [(item.path, item.value) for item in gateway.sent] == [
        (TARIFF_ENABLE_PATH, "off"),
        (MODE, "manual"),
    ]


async def test_the_dialog_sends_nothing_while_tbso_is_on(
    hass, enable_custom_integrations
):
    from tests.test_heating_controls import selector

    gateway, coordinator, _ = plant(hass, *readings())
    entry = coordinator.config_entry
    entry.runtime_data = BoschBuderusRuntimeData(
        gateway.client, gateway.client, (coordinator.gateway,), (coordinator,)
    )
    flow = BoschBuderusOptionsFlow(entry)
    flow.hass = hass
    await flow.async_step_controls()
    switch_on_in_the_app(gateway)
    with status_known():
        result = await flow.async_step_operate({"controls": {"changes": {MANUAL: 21}}})
    assert result["errors"] == {"base": "controls_tbso_active"}
    assert selector(result).status != "saved"
    assert gateway.sent == []


async def test_a_mode_in_the_dialog_switches_the_optimisation_off_first(
    hass, enable_custom_integrations
):
    gateway, coordinator, _ = plant(hass, *readings())
    entry = coordinator.config_entry
    entry.runtime_data = BoschBuderusRuntimeData(
        gateway.client, gateway.client, (coordinator.gateway,), (coordinator,)
    )
    flow = BoschBuderusOptionsFlow(entry)
    flow.hass = hass
    await flow.async_step_controls()
    switch_on_in_the_app(gateway)
    await flow.async_step_operate({"controls": {"changes": {MODE: "auto"}}})
    assert [(item.path, item.value) for item in gateway.sent] == [
        (TARIFF_ENABLE_PATH, "off"),
        (MODE, "auto"),
    ]


# --- TBSO off, missing or unknown: unchanged ---------------------------------


@pytest.mark.parametrize("live", ["off", "OFF", "undefined", None])
async def test_without_tbso_on_every_write_sends_once(hass, live):
    gateway, _coordinator, entity = plant(hass, *readings())
    if live is None:
        # The gateway no longer has the path (404): no lock.
        del gateway.state[TARIFF_ENABLE_PATH]
    else:
        switch_on_in_the_app(gateway, live)
    await entity.async_set_temperature(temperature=21.5)
    assert [(item.path, item.value) for item in gateway.sent] == [(MANUAL, 21.5)]
    assert gateway.read_back_count(MANUAL) >= 1


async def test_a_failed_tbso_read_sends_nothing(hass):
    from custom_components.bosch_buderus_heating.pointt import ServiceUnavailable

    gateway, _, entity = plant(hass, *readings())

    async def bulk(gateway_id, paths, **_kwargs):
        raise ServiceUnavailable(503)

    async def single(gateway_id, path, **_kwargs):
        if path == TARIFF_ENABLE_PATH:
            raise ServiceUnavailable(503)
        return gateway.state[path]

    gateway.client.get_resources_bulk.side_effect = bulk
    gateway.client.get_resource.side_effect = single
    with pytest.raises(HomeAssistantError) as caught:
        await entity.async_set_temperature(temperature=21.5)
    # The read before the write failed: nothing is sent and it says so.
    assert caught.value.translation_key == "write_failed"
    assert gateway.sent == []


async def test_without_the_path_nothing_more_is_read(hass):
    gateway, _coordinator, entity = plant(hass, *readings(tariff=None))
    await entity.async_set_temperature(temperature=21.5)
    assert TARIFF_ENABLE_PATH not in gateway.reads
    assert [item.path for item in gateway.sent] == [MANUAL]


@pytest.mark.parametrize("device_type", ["K40", "rrc2", None])
async def test_other_gateways_never_read_or_lock_tbso(hass, device_type):
    gateway, coordinator, entity = plant(
        hass, *readings(tariff="on"), device_type=device_type
    )
    assert "write_lock" not in entity.extra_state_attributes
    await number(hass, coordinator, MANUAL).async_set_native_value(21)
    assert TARIFF_ENABLE_PATH not in gateway.reads
    assert [item.path for item in gateway.sent] == [MANUAL]


@pytest.mark.parametrize(("path", "value"), [(ECO, 16), (DHW_HIGH, 52)])
async def test_levels_and_hot_water_stay_free_while_tbso_is_on(hass, path, value):
    gateway, coordinator, _ = plant(hass, *readings(tariff="on"))
    resource = coordinator.data[path].resource
    policy = number_policy_for_resource(resource)
    assert policy is not None
    await coordinator.async_write_control(path, value, policy)
    assert TARIFF_ENABLE_PATH not in gateway.reads
    assert [(item.path, item.value) for item in gateway.sent] == [(path, value)]


async def test_the_refusal_is_a_write_validation_error(hass):
    gateway, coordinator, _ = plant(hass, *readings())
    switch_on_in_the_app(gateway)
    resource = coordinator.data[MANUAL].resource
    policy = number_policy_for_resource(resource)
    with status_known(), pytest.raises(TariffOptimisationActive):
        await coordinator.async_write_control(MANUAL, 21, policy)
    assert gateway.sent == []
    assert not isinstance(ResourceNotFound(MANUAL, 404), TariffOptimisationActive)
