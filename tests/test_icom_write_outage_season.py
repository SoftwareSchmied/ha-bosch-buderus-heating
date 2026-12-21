"""P16c.3: the season guards of the heating-circuit climate in a long cloud
outage of an iCom plant (beta).

The climate refuses a change while a season reading it depends on has no
current value. Besides the circuit's own pair, these are the central season
switching (``/system/seasonOptimizer/mode``, ``/system/globalSeasonOptimizer/
currentMode``) and the tariff optimisation (``/application/tbso/enable``),
also where the gateway reports them as read only. While the cloud does not
answer, the coordinator reads them through the local access like the
circuit's own readings, so the climate keeps working. The real coordinator
runs its own cycles against a failing cloud on a simulated clock; the local
access talks to the simulated gateway (real HTTP and encryption). Every value
is synthetic.
"""

from contextlib import ExitStack
from unittest.mock import patch

import pytest
from homeassistant.components.climate import HVACMode
from homeassistant.exceptions import ServiceValidationError

from custom_components.bosch_buderus_heating import heating_climate
from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.icom_write import write_route
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.variable_tariff import (
    TARIFF_ENABLE_PATH,
)
from tests.helpers.icom_gateway import SimulatedIcomGateway
from tests.helpers.write_contract import contract_coordinator
from tests.test_cloud_polling_plan import Clock, _patched
from tests.test_icom_local_write import local_values, ready, set_local_values
from tests.test_icom_source import (
    GATEWAY_PASSWORD,
    PRIVATE_PASSWORD,
    fast,
    source,
    until,
)
from tests.test_icom_write_outage_controls import CYCLES, HC, STEP, cloud_of, posts

__all__ = ("fast", "ready")
pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")

GLOBAL_OPTIMIZER = "/system/globalSeasonOptimizer/currentMode"
OPTIMIZER = "/system/seasonOptimizer/mode"


def document(path: str, value: str, options: list[str]) -> dict:
    """A reading the gateway reports as read only."""
    return {
        "id": path,
        "type": "stringValue",
        "value": value,
        "writeable": 0,
        "allowedValues": options,
    }


@pytest.fixture
def extra_documents() -> dict[str, dict]:
    return {}


@pytest.fixture
async def gateway(extra_documents):
    simulated = SimulatedIcomGateway(
        gateway_password=GATEWAY_PASSWORD, private_password=PRIVATE_PASSWORD
    )
    simulated.documents.update(extra_documents)
    await simulated.start()
    yield simulated
    await simulated.stop()


@pytest.fixture
async def outage(hass, gateway, ready):
    """The plant's coordinator after a long outage of its cloud."""
    p = ready
    set_local_values(hass, p, False)
    await until(hass, lambda: local_values(p) is False)
    await until(hass, lambda: source(p).write_ready() is not None)
    clock = Clock()
    with ExitStack() as stack:
        for item in _patched(clock):
            stack.enter_context(item)
        cloud = cloud_of(gateway)
        coordinator = contract_coordinator(hass, cloud, device_type="icom")
        coordinator.data = {
            path: ResourceSnapshot(snapshot.resource, True, clock.utc())
            for path, snapshot in coordinator.data.items()
        }
        coordinator.write_route = lambda: write_route(
            p.runtime, p.target, cloud_down=coordinator.cloud_unavailable()
        )
        climate = HeatingCircuitClimate(coordinator, HC)
        climate.hass = hass
        before = climate._view(strict=False)
        assert (before.season, before.lock) == ("heating", None)
        cloud.client.get_resources_bulk.side_effect = ServiceUnavailable(503)
        cloud.client.get_resource.side_effect = ServiceUnavailable(503)
        coordinator._rebuild_poll_groups()

        async def cycles(count: int = CYCLES) -> None:
            for _ in range(count):
                clock.now += STEP
                coordinator._next_update = {}
                await coordinator.async_refresh()
                await until(hass, lambda: coordinator._local_controls_task is None)

        yield coordinator, climate, cycles
        await coordinator.async_shutdown()


def test_the_local_guards_cover_every_season_reading_of_the_climate():
    from custom_components.bosch_buderus_heating import coordinator, heating_climate

    paths = {path for path, _allowed in heating_climate._SEASON_OPTIMIZERS}
    assert paths | {TARIFF_ENABLE_PATH} == set(coordinator._CONTROL_GUARDS)


@pytest.mark.parametrize(
    ("extra_documents", "path"),
    [
        pytest.param(
            {
                GLOBAL_OPTIMIZER: document(
                    GLOBAL_OPTIMIZER, "heating", ["off", "heating", "cooling"]
                )
            },
            GLOBAL_OPTIMIZER,
            id="global",
        ),
        pytest.param(
            {
                OPTIMIZER: document(
                    OPTIMIZER, "automatic", ["off", "automatic", "forcedHeat"]
                )
            },
            OPTIMIZER,
            id="optimizer",
        ),
    ],
)
async def test_a_read_only_season_optimizer_keeps_the_climate_usable(
    hass, gateway, outage, path
):
    coordinator, climate, cycles = outage
    assert path in coordinator.data
    await cycles()
    assert coordinator.controls_local() is True
    # The season reading is read through the local access as well.
    assert coordinator.local_control_snapshot(path) is not None
    view = climate._view(strict=False)
    assert (view.season, view.lock) == ("heating", None)
    assert HVACMode.HEAT in climate.hvac_modes
    start = len(gateway.writes)
    await climate.async_set_hvac_mode(HVACMode.HEAT)
    assert posts(gateway, start) == [("POST", HC + "/operationMode", "manual")]


@pytest.mark.parametrize(
    "extra_documents",
    [{TARIFF_ENABLE_PATH: document(TARIFF_ENABLE_PATH, "off", ["on", "off"])}],
)
async def test_a_read_only_tariff_state_is_read_locally_in_the_outage(
    hass, gateway, outage
):
    """SmartGrid switched on at the gateway while the cloud is down: the
    climate shows the lock from the local reading (R-30: the setpoint in an
    hour with a known tariff status) and sends no mode, as the read-only
    switch cannot be switched off first."""
    coordinator, climate, cycles = outage
    assert "write_lock" not in climate.extra_state_attributes
    gateway.documents[TARIFF_ENABLE_PATH] = document(
        TARIFF_ENABLE_PATH, "on", ["on", "off"]
    )
    await cycles()
    assert coordinator.controls_local() is True
    assert coordinator.local_control_snapshot(TARIFF_ENABLE_PATH) is not None
    with patch.object(heating_climate, "tariff_status_known", return_value=True):
        assert climate.extra_state_attributes["write_lock"] == "tbso"
    assert "write_lock" not in climate.extra_state_attributes
    start = len(gateway.writes)
    with pytest.raises(ServiceValidationError) as raised:
        await climate.async_set_hvac_mode(HVACMode.HEAT)
    assert raised.value.translation_key == "tbso_active"
    assert posts(gateway, start) == []
