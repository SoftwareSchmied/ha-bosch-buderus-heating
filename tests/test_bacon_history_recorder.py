"""P18.3: the daily and monthly electricity use in Home Assistant's recorder.

A real setup of an additional-cloud air conditioner (synthetic profile) with a
recorder and a local history service: older months become one row on their
first day, the days rows at local midnight, all in one statistic with a
running sum in kWh. Expected, untested on a real device. The recorder is set
up before Home Assistant, so this module has no module-wide fixtures.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime, timedelta
from unittest.mock import patch

import aiohttp
import pytest
from aiohttp import web
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util

from custom_components.bosch_buderus_heating.bacon import history
from custom_components.bosch_buderus_heating.bacon.history import (
    START_DELAY,
    statistic_id,
)
from custom_components.bosch_buderus_heating.bacon.models import device_key
from custom_components.bosch_buderus_heating.rrc_energy_statistics import (
    async_gateway_digest,
    day_start,
)
from tests.helpers.deprecation_guard import ha_deprecation_guard  # noqa: F401
from tests.test_bacon_ha import entry as bacon_entry
from tests.test_bacon_rac import configured
from tests.test_pointt_transport_and_client import serve
from tests.test_rrc_energy_statistics import advance
from tests.test_start_counters import (
    recorder_runtime_annotations,  # noqa: F401 - fixture
)

ROOT = "custom_components.bosch_buderus_heating"
pytestmark = pytest.mark.usefixtures("ha_deprecation_guard")
EPOCH = date(1970, 1, 1)
HEAT = "totalElectricalEnergyConsumptionHeat"


class Service:
    """A local history service answering with the offset it is sent."""

    def __init__(self, days, months):
        self.days, self.months = days, months
        self.requests = []

    async def __call__(self, request):
        payload = await request.json()
        self.requests.append(payload)
        variables = payload["variables"]
        offset = variables["currentTimeZoneOffset"] * 60
        monthly = "Monthly" in payload["operationName"]
        source = self.months if monthly else self.days
        items = [
            {
                "timestamp": (day - EPOCH).days * 86400 - offset,
                HEAT: value,
                "totalElectricalEnergyConsumptionCool": 0,
                "totalElectricalEnergyConsumptionDry": 0,
                "totalElectricalEnergyConsumptionFan": 0,
            }
            for day, value in source.items()
            if variables["start"]
            <= (day - EPOCH).days * 86400 - offset
            <= variables["end"]
        ]
        alias = (
            "monthlyExtendedConsumptions" if monthly else "dailyExtendedConsumptions"
        )
        return web.json_response({"data": {alias: {"items": items, "nextToken": None}}})


async def statistic(hass: HomeAssistant) -> str:
    digest = await async_gateway_digest(hass, device_key("account-A", "serial-A"))
    return statistic_id(digest, "rac_electricity_heating")


async def rows(hass: HomeAssistant, wanted: str) -> list[dict]:
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import statistics_during_period

    found = await get_instance(hass).async_add_executor_job(
        statistics_during_period,
        hass,
        datetime(2015, 1, 1, tzinfo=UTC),
        None,
        {wanted},
        "hour",
        None,
        {"sum", "state"},
    )
    return found.get(wanted, [])


async def settle(hass: HomeAssistant, account=None) -> None:
    """Wait for the import cycles (the account's own task runs on)."""
    from tests.ha_recorder_helpers import async_wait_recording_done

    await hass.async_block_till_done()
    if account is not None:
        for item in tuple(history._HISTORIES.get(account.client, {}).values()):
            if item._task is not None:
                await item._task
    await async_wait_recording_done(hass)


@pytest.mark.usefixtures("socket_enabled", "legacy_platform_runtime")
@pytest.mark.parametrize("zone", ["Europe/Berlin", "Asia/Kolkata"])
async def test_months_and_days_become_one_statistic_with_a_running_sum(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
    zone,
) -> None:
    from homeassistant.components.recorder import get_instance
    from homeassistant.components.recorder.statistics import get_metadata

    await hass.config.async_update(time_zone=zone)
    freezer.move_to(datetime(2026, 10, 28, 7, 0, tzinfo=UTC))
    tz = dt_util.get_default_time_zone()
    # Across the end of summer time (25 October); today is never imported.
    service = Service(
        days={
            date(2026, 10, 24): 2.0,
            date(2026, 10, 25): 3.0,
            date(2026, 10, 26): 4.0,
            date(2026, 10, 28): 9.0,
        },
        months={date(2025, 7, 1): 40.0, date(2025, 8, 1): 10.0},
    )
    config = bacon_entry(hass)
    account, _climate, _data = configured("cl_7000i")

    async def wait():
        await asyncio.Event().wait()

    async with (
        serve([("POST", "/graphql", service)]) as url,
        aiohttp.ClientSession() as http,
    ):
        account.client.session = http
        account.client.url = url + "/devices"
        with (
            patch(ROOT + ".BaconAccount", return_value=account),
            patch.object(account, "run", side_effect=wait),
        ):
            assert await hass.config_entries.async_setup(config.entry_id)
            await hass.async_block_till_done()
            assert service.requests == []  # nothing before the start delay
            await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
            await settle(hass, account)
            for _ in range(2):
                await advance(hass, freezer, history.CADENCE)
                await settle(hass, account)
            wanted = await statistic(hass)
            found = await rows(hass, wanted)
            starts = [dt_util.utc_from_timestamp(row["start"]) for row in found]
            expected_days = [
                date(2025, 7, 1),
                date(2025, 8, 1),
                date(2026, 10, 24),
                date(2026, 10, 25),
                date(2026, 10, 26),
            ]
            assert starts == [day_start(day, tz) for day in expected_days]
            assert [row["state"] for row in found] == [40.0, 10.0, 2.0, 3.0, 4.0]
            assert [row["sum"] for row in found] == [40.0, 50.0, 52.0, 55.0, 59.0]
            metadata = await get_instance(hass).async_add_executor_job(
                get_metadata, hass
            )
            meta = metadata[wanted][1]
            assert meta["unit_of_measurement"] == "kWh" and meta["has_sum"] is True
            assert meta["name"].startswith("Appliance")
            assert meta["name"].endswith("Electricity heating (kWh expected)")
            assert "serial-A" not in wanted
            # Statistics without a value above zero are never created.
            cooling = wanted.replace("heating", "cooling")
            assert cooling not in metadata
            # No request outside the budget, never one for today.
            report = account.diagnostics()["bacon_history"]["rac"]
            assert report["devices"] == 1 and report["imported_months"] == 2
            assert report["last_cycle_requests"] <= history.MAX_REQUESTS
            # 27 October has no value: the newest day is two days back.
            assert report["days_behind"] == 2
            # A restart reads only the last days again and keeps the sums.
            assert await hass.config_entries.async_unload(config.entry_id)
            await hass.async_block_till_done()
            service.requests.clear()
            assert await hass.config_entries.async_setup(config.entry_id)
            await hass.async_block_till_done()
            await advance(hass, freezer, history.CADENCE + START_DELAY)
            await settle(hass, account)
            assert len(service.requests) == 1
            assert not any("Monthly" in r["operationName"] for r in service.requests)
            assert [row["sum"] for row in await rows(hass, wanted)] == [
                40.0,
                50.0,
                52.0,
                55.0,
                59.0,
            ]
            assert await hass.config_entries.async_unload(config.entry_id)
            await hass.async_block_till_done()


@pytest.mark.usefixtures("socket_enabled", "legacy_platform_runtime")
async def test_an_empty_import_state_continues_the_recorded_sums(
    recorder_runtime_annotations,  # noqa: F811
    recorder_mock,
    enable_custom_integrations,
    hass: HomeAssistant,
    freezer,
) -> None:
    from homeassistant.components.recorder.models import (
        StatisticData,
        StatisticMeanType,
        StatisticMetaData,
    )
    from homeassistant.components.recorder.statistics import (
        async_add_external_statistics,
    )

    await hass.config.async_update(time_zone="Europe/Berlin")
    freezer.move_to(datetime(2026, 10, 28, 7, 0, tzinfo=UTC))
    tz = dt_util.get_default_time_zone()
    wanted = await statistic(hass)
    async_add_external_statistics(
        hass,
        StatisticMetaData(
            mean_type=StatisticMeanType.NONE,
            has_sum=True,
            name="Electricity heating (kWh expected)",
            source="bosch_buderus_heating",
            statistic_id=wanted,
            unit_class="energy",
            unit_of_measurement="kWh",
        ),
        [
            StatisticData(start=day_start(date(2026, 10, 24), tz), state=1, sum=480.0),
            StatisticData(start=day_start(date(2026, 10, 25), tz), state=1, sum=500.0),
        ],
    )
    await settle(hass)
    service = Service(
        days={
            date(2026, 10, 24): 2.0,
            date(2026, 10, 25): 3.0,
            date(2026, 10, 26): 4.0,
        },
        months={date(2025, 7, 1): 40.0},
    )
    config = bacon_entry(hass)
    account, _climate, _data = configured("cl_7000i")

    async def wait():
        await asyncio.Event().wait()

    async with (
        serve([("POST", "/graphql", service)]) as url,
        aiohttp.ClientSession() as http,
    ):
        account.client.session = http
        account.client.url = url + "/devices"
        with (
            patch(ROOT + ".BaconAccount", return_value=account),
            patch.object(account, "run", side_effect=wait),
        ):
            assert await hass.config_entries.async_setup(config.entry_id)
            await hass.async_block_till_done()
            await advance(hass, freezer, START_DELAY + timedelta(minutes=1))
            await settle(hass, account)
            # The recorded days stay as they were; the sum goes on from 500.
            assert [row["sum"] for row in await rows(hass, wanted)] == [
                480.0,
                500.0,
                504.0,
            ]
            assert not any("Monthly" in r["operationName"] for r in service.requests)
            assert await hass.config_entries.async_unload(config.entry_id)
            await hass.async_block_till_done()
