"""The room influence of a heating circuit in the controls dialog.

0 shows as "Aus" (off), 0 can be chosen only where the gateway reports the
minimum 0, and applying another setting leaves the room influence at "Aus".
A loopback Home Assistant test server and a simulated gateway; every value is
made up. The browser part is ``ha-room-influence.test.cjs``.
"""

import asyncio
import os
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from homeassistant.setup import async_setup_component

from custom_components.bosch_buderus_heating.holiday_ui import async_setup_controls_ui
from custom_components.bosch_buderus_heating.pointt.models import BatchItemResult
from custom_components.bosch_buderus_heating.resource_catalog import PollGroup
from custom_components.bosch_buderus_heating.writes import WriteService
from tests.test_heating_controls import MODE, ROOT, TARGET, scalar, setup

INFLUENCE = ROOT + "/roomInfluence"

# With the Home Assistant start and the frontend a scenario can need more than
# the suite's 120 s limit (D49).
pytestmark = pytest.mark.timeout(300)


@pytest.mark.parametrize(
    ("minimum", "scenario", "writes"),
    [(1, "min1", []), (0, "min0", [3, 0]), (1, "other", [])],
)
async def test_room_influence_dialog(
    recorder_mock,
    hass,
    hass_client,
    hass_access_token,
    enable_custom_integrations,
    minimum,
    scenario,
    writes,
):
    hass.config.language = "de"
    _entry, coordinator, _ = setup(hass)
    influence = scalar(INFLUENCE, 0, unit="K", minimum=minimum, maximum=10)
    control_type = scalar(
        ROOT + "/controlType",
        "outdoorTemperature",
        options=("outdoorTemperature", "roomTemperature", "constants"),
    )
    for item in (influence, control_type):
        coordinator.resources[item.path] = item
        coordinator.data[item.path] = replace(coordinator.data[TARGET], resource=item)
    coordinator.room_controller_checked = True
    plant = dict(coordinator.resources)

    async def read(_gateway, path):
        return plant[path]

    async def write(_gateway, path, value):
        plant[path] = replace(plant[path], value=value)

    async def poll(gateway, paths):
        return tuple(BatchItemResult(gateway, path, 200, plant[path]) for path in paths)

    coordinator.client.get_resource.side_effect = read
    coordinator.client.put_resource_value.side_effect = write
    coordinator.client.get_resources_bulk.side_effect = poll
    coordinator._paths_by_group[PollGroup.CONTROL] = (MODE, TARGET, INFLUENCE)
    coordinator._write_service = WriteService(
        coordinator.client, sleep=AsyncMock(), read_back_attempts=1
    )
    for component in (
        "homeassistant",
        "frontend",
        "config",
        "brands",
        "labs",
        "logger",
        "persistent_notification",
    ):
        assert await async_setup_component(hass, component, {})
    hass.data["onboarding"].onboarded = True
    await async_setup_controls_ui(hass)
    await hass.async_block_till_done()
    client = await hass_client()
    environment = dict(
        os.environ,
        CONTROLS_URL=str(client.make_url("/")),
        CONTROLS_TOKEN=hass_access_token,
        SCENARIO=scenario,
    )
    process = await asyncio.create_subprocess_exec(
        "node",
        str(Path(__file__).with_name("ha-room-influence.test.cjs")),
        env=environment,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output = []
    try:
        async with asyncio.timeout(90):
            async for line in process.stdout:
                output.append(line.decode().rstrip())
            await process.wait()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()
        await coordinator.async_shutdown()
    assert process.returncode == 0, "\n".join(output)
    puts = [call.args for call in coordinator.client.put_resource_value.await_args_list]
    assert [args[2] for args in puts if args[1] == INFLUENCE] == writes
    others = [args[1:] for args in puts if args[1] != INFLUENCE]
    assert others == ([(TARGET, 20)] if scenario == "other" else [])
