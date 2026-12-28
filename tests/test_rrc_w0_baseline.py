"""W0 changes nothing for existing installations: entities and requests.

The entity registry and the cloud requests of a real setup and one regular
cycle are compared with ``w0-entity-baseline.json``, recorded with the same
test at the state before W0 (alpha.5 integration state ``83fa1b1``) for a
CT200-class controller, a TC100.2-shaped controller and a K40 heat pump.
Record it again only on purpose (``W0_WRITE_BASELINE=1``), after a review.
The packages W1 to W6 add entities and requests to the RRC plants on
purpose; the snapshot is recorded again after they are merged and pins the
shipped state. The K40 heat pump must stay unchanged; the 0.9.0 entity
review changed it on purpose: a fresh setup creates the totals of its only
heat source and its burner status disabled, and the request sensors carry
neutral names. 0.9.1 adds the heat generator sensor of the module list on
purpose, without a request of its own, and corrected the name of its system
supply temperature (before "Supply temperature"); its unique ID stays.
0.9.2 moves fixed icons to ``icons.json`` on purpose: those entities record
no icon of their own any more (``original_icon`` empty); nothing else changes.
0.9.2 also adds the calculated activity, defrost, net heat and run time
entities of the K40 heat pump on purpose (new unique IDs only); its empty
``/ventilation/zone1`` directory is a valid answer and is not probed, so the
requests of setup and cycle stay the same. 0.9.2 also adds the 21 calculated
performance factors of the K40 heat pump on purpose (new unique IDs only, no
request). A fresh setup enables the time program sensors the gateway reports
as writable (existing entities keep their state), and every temperature
number carries the device class ``temperature`` (an offset
``temperature_delta``); unique IDs, names and requests stay the same.
The wallbox and air-conditioner controls of 0.9.2 (including the programs
of an air conditioner) add no entity and no request to these three plants.
0.9.3-beta.6 reads ``/system/info`` in the first batch of the discovery on
purpose (targeted reads): the CT200 and TC100.2 trees, whose ``/system`` does
not list it, read it once more at setup (the CT200 tree answers it with a
server error, so it is read once more on its own); entities, the cycle and
the K40 heat pump stay the same. The capture of the K40 heat pump has the
hardware type of every module blanked: since 0.9.3-beta.6 its outdoor unit
gets its role from its type number, so it gets the outdoor unit software
version sensor on purpose (as the K40 with hardware types has had since
0.9.2); nothing else changes. Since 0.9.3-beta.6 a room controller zone shows
its measured room temperature also when the reading reports ``used`` false:
the CT200 tree gets the room temperature sensors of its zones 3, 6 and 9 on
purpose (new unique IDs only); requests, the TC100.2 tree and the K40 heat
pump stay the same.
0.9.3-beta.7 changes these plants on purpose. The discovery reads the Wi-Fi
and HmIP module versions of a room controller once at setup (CT200 and
TC100.2 trees); the CT200 tree gets the disabled HmIP application version
sensor. Both room controller trees get the disabled heat generator
connection sensor. The CT200 tree also reads the refill flag, the heat source
state, the status icons and the bus connection at setup (one bulk request
more), and its circuit supply temperature setpoint gets a translated name
and a measurement state class and is enabled by a fresh setup (same unique
ID, no longer diagnostic). The K40
heat pump reads the solar tank temperature of its solar circuit once at
setup; its entities and the cycle stay the same. Its extra hot water
duration is set in full hours on purpose (step 60 instead of 15, from a
one-hour minimum); its unique ID, name and limits stay the same. Its heating
circuit and its hot water circuit each get the holiday sensor on purpose (new
unique IDs only, no request). The program selects of the CT200 and TC100.2
trees offer the option 0 (no schedule) on purpose, as their selection reports
a minimum of 0 (P07.7); unique IDs, names and requests stay the same.
The CT200 and TC100.2 trees also probe the energy settings of the
controller at the end of the setup discovery (P14, one bulk request more
with ``/energy`` and its eleven settings); their trees answer none of them,
so entities and the cycle stay the same and the K40 heat pump is unchanged.
P16e renames the controls of the CT200 tree and the K40 heat pump on purpose:
like every other entity of their group ("Hot water 1 - Operating mode",
"System - Away mode" instead of "DHW 1: Operating mode", "System: Away
mode"); only these names changed in the file (the entity ID of a new entity
stays, see test_p16e_names.py). K-E3 names a reading next to a control of
the same value as its state on purpose ("Hot water 1 - Extra hot water
(state)"); only these 83 names changed in the file (see test_state_twins.py).
Z2-F5 shows the readings of the CT200 tree with the value "true" or "false"
as on or off on purpose (child locks, whisper mode, away mode): device class
enum and the options on and off, the child locks with the key of the on/off
readings; only these 16 entries changed in the file (see
test_rrc_flag_readings.py).
The zone controls of the CT200 and TC100.2 trees are named like the value
they show and change on purpose ("Raum 1 - Heating mode", "... - Manual
heating setpoint", "... - Selected heating schedule" instead of "Set ..." and
"Select ..."); only these 38 names changed in the file, the entity ID of a new
entity stays (see test_control_value_names.py).
X96 (0.9.3-beta.8): the CT200 tree keeps the settings of its room thermostat
and its underfloor heating actuator below ``wth`` and ``bwth``, the
subfolders the code reads for these device types (before: ``etrv``). Their
child lock and offset (switch, number and their two readings each) and the
four cycle reads of these leaves were added to the CT200 part of the file on
purpose; nothing else changed, the TC100.2 tree and the K40 heat pump stay
the same.
X99 names the heat pump types of the K40 heat pump like the attribute
heat_pump_type of the heat generator sensor on purpose (``exhaust_air_water``
instead of ``exhaust_air``, and ``water_water``); only these options changed
in the file (see test_heat_source_kind_types.py). X99 also gives the heat
source types and the system type of the K40 heat pump their own states
(``hybrid_gas``, ``hybrid_oil``, ``ehybrid``), and X44.1 removes the empty
option of its heat demand; only these options changed in the file.
X67 (0.9.3-beta.8) enables the everyday controls by default on purpose: the
child locks and the automatic absence of the CT200 tree and the boost switch
and boost duration of the K40 heat pump are registered enabled; only their
``disabled_by`` changed in the file. X94.3 (P04-F1) offers the boost of the
K40 heat pump's circuit as a preset of its climate: only the capability
``preset_modes`` was added to that climate. Requests stay the same.
P19 (0.9.3-beta.8) reads two readings whose directory the cloud does not
list (the auxiliary heater power and the fallback operation of a hybrid) once
at setup on purpose, after every other path: the CT200 tree and the K40 heat
pump read both once more at setup (the K40 heat pump in one bulk request
more); neither tree answers them, so entities and the cycle stay the same.
P90 (0.9.4-beta.5) offers the control type of the K40 heat pump's heating
circuit as a selection of its advertised values on purpose, disabled by
default and in the configuration category; its reading is named as its
state ("Heating circuit 1 - Control type (state)", same unique ID). Only
these two entries changed in the file; requests stay the same.
G3 (GA095 questions 3 and 7) changes the CT200 tree on purpose: every radio
device reads its radio protocol once at setup and each radiator thermostat
its temperature gradient (setup, and hourly while its sensor is disabled),
after every other device leaf (one bulk request more at setup); the firmware
build of the controller is read once at setup instead of in every cycle.
Only the 19 disabled diagnostic sensors of these readings (protocol,
temperature gradient, firmware build) and these requests were added to the
CT200 part of the file; the TC100.2 tree and the K40 heat pump stay the same.
The app parity packages (Phase 9) add disabled entities on purpose, new
unique IDs only: the gateway part number of every plant (B-08, read by the
enabled sensor only, so no request here), and for the K40 heat pump the
registered single-room devices per device kind (L-27) and the calculated
total power limitation (L-01) and hot water state (L-06), which read only
values the cycle already has. The file was recorded again after these
packages were merged; it pins their setup and cycle requests. The time zone
selection of the gateway offers the fixed names of ``tests/conftest.py``
(``TEST_ZONE_NAMES``), not the time zone database of the machine; recording
that change altered only its options.
The final test before 0.9.6-beta.1 found that the cleanup at the start
removed the disabled Wi-Fi IPv4 address sensor of the K40 heat pump again
(R-39, a reading the gateway keeps private); it now stays, and only this
entry was added to the file.
I201 (TB-1) names two readings of the K40 heat pump as the apps on purpose
("Heat source total operating time" instead of "Total system runtime",
"Current heating/cooling status" instead of "Summer/winter mode"); only
these two names changed in the file (unique IDs stay; an existing entity
keeps its entity ID, see test_i201_tb1_names.py).
"""

from __future__ import annotations

import json
import os
from contextlib import nullcontext
from enum import Enum
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.pointt import Gateway
from tests.ha_test_helpers import TEMPERATURE_UNIT_CAPABILITY
from tests.helpers.rrc_cloud import (
    Clock,
    RrcCloud,
    cloud_patches,
    load_tree,
    with_containers,
)
from tests.test_entry import _entry
from tests.test_rrc_tc100_setup import plant as tc100_plant

# Not a resource fixture, so outside tests/fixtures/contracts.
BASELINE = Path(__file__).parent / "fixtures" / "w0-entity-baseline.json"
PACKAGE = "custom_components.bosch_buderus_heating"
PLANTS = {
    "ct200": (
        lambda: RrcCloud(load_tree("rrc/ct200-shapes.json")),
        Gateway("gateway-one"),
    ),
    # The TC100.2 wire format of test_rrc_tc100_setup (string flags, no
    # allowedValues, Base64 names), with the string-flag fixture's leaves.
    "tc100": (
        lambda: RrcCloud(
            {
                **with_containers(load_tree("rrc/tc100-string-flags.json")),
                **tc100_plant(),
            },
            forbidden=set(),
            missing_as_500=False,
        ),
        Gateway("gateway-one", model="MX400"),
    ),
    "k40": (
        lambda: RrcCloud(
            load_tree("captures/k40-cloud-2026-11-05.json"),
            forbidden=set(),
            missing_as_500=False,
        ),
        Gateway("gateway-one", device_type="k40"),
    ),
}

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def legacy_setup_path():
    with patch(f"{PACKAGE}.async_migrate_entry", AsyncMock(return_value=True)):
        yield


def _plain(value: object) -> object:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in sorted(value.items())}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    return value


async def _snapshot(hass: HomeAssistant, plant: str) -> dict[str, object]:
    build, gateway = PLANTS[plant]
    cloud = build()
    clock = Clock()
    entry = _entry(hass)
    faults = (
        # As test_rrc_tc100_setup: no fault probes for the small tree.
        patch(f"{PACKAGE}.coordinator.fault_resource_candidates", return_value=())
        if plant == "tc100"
        else nullcontext()
    )
    with cloud_patches(cloud, clock, gateway), faults:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        setup_requests = sorted(cloud.all_requested())
        setup_calls = {"bulk": len(cloud.requests), "single": len(cloud.single)}
        cloud.requests.clear()
        cloud.single.clear()
        coordinator = entry.runtime_data.coordinators[0]
        clock.now += 3600
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        registry = er.async_get(hass)
        entities = sorted(
            (
                {
                    "domain": item.domain,
                    # Some IDs carry the random entry ID.
                    "unique_id": item.unique_id.replace(entry.entry_id, "<entry>"),
                    "disabled_by": _plain(item.disabled_by),
                    "entity_category": _plain(item.entity_category),
                    "original_name": item.original_name,
                    "translation_key": item.translation_key,
                    "original_icon": item.original_icon,
                    "device_class": item.original_device_class,
                    "unit": item.unit_of_measurement,
                    "capabilities": _plain(item.capabilities),
                }
                for item in er.async_entries_for_config_entry(registry, entry.entry_id)
            ),
            key=lambda item: (item["domain"], item["unique_id"]),
        )
        snapshot = {
            "entities": entities,
            "setup_requests": setup_requests,
            "setup_calls": setup_calls,
            # X143: the daily read of the controller signals of a K30/K40
            # family gateway is no part of the W0 baseline.
            "cycle_requests": sorted(
                path for path in cloud.all_requested() if path != "/signals"
            ),
            "writes": len(cloud.writes),
        }
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    return snapshot


def _with_temperature_unit(
    entities: list[dict[str, Any]], unit: str | None
) -> list[dict[str, Any]]:
    """The entities with the temperature unit among the capabilities of every
    climate and water heater (``unit``), or without it (None).

    The file is kept as Home Assistant 2026.11 registers the entities. From
    2026.12 Home Assistant lists the temperature unit among the capabilities
    (``TEMPERATURE_UNIT_CAPABILITY``); nothing else changes.
    """
    rows = []
    for row in entities:
        if TEMPERATURE_UNIT_CAPABILITY.get(row["domain"]):
            capabilities = dict(row["capabilities"] or {})
            capabilities.pop("temperature_unit", None)
            if unit is not None:
                capabilities["temperature_unit"] = unit
            row = {**row, "capabilities": capabilities}
        rows.append(row)
    return rows


@pytest.mark.parametrize("plant", sorted(PLANTS))
async def test_entities_and_requests_match_the_state_before_w0(
    hass: HomeAssistant, plant: str
) -> None:
    snapshot = await _snapshot(hass, plant)
    if os.environ.get("W0_WRITE_BASELINE"):
        stored = (
            json.loads(BASELINE.read_text(encoding="utf-8"))
            if BASELINE.exists()
            else {
                "provenance": {
                    "kind": "test_snapshot",
                    "physical_device_verified": False,
                    "recorded_at": "83fa1b1",
                    "note": "entity registry and requests before W0",
                },
                "plants": {},
            }
        )
        stored["plants"][plant] = {
            **snapshot,
            "entities": _with_temperature_unit(snapshot["entities"], None),
        }
        BASELINE.write_text(
            json.dumps(stored, indent=1, sort_keys=True) + "\n", encoding="utf-8"
        )
        return
    expected = json.loads(BASELINE.read_text(encoding="utf-8"))["plants"][plant]
    assert snapshot["entities"] == _with_temperature_unit(
        expected["entities"], hass.config.units.temperature_unit
    )
    assert snapshot["setup_requests"] == expected["setup_requests"]
    assert snapshot["setup_calls"] == expected["setup_calls"]
    assert snapshot["cycle_requests"] == expected["cycle_requests"]
    assert snapshot["writes"] == expected["writes"] == 0
