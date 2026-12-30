"""X40 baseline: golden master of entities, devices, states and requests.

Recorded on the state before the plant model (``7eb6094``), so that every later
package of the plant model can show what it changes on my own K40 heat pump and
on every fixture plant: nothing except the new attribute keys of the heat
generator sensor, the diagnostics block and one stored row.

Procedure (the same for recording and comparing)
------------------------------------------------
Each plant runs once in a fresh Home Assistant test instance with the wall clock
frozen at ``FROZEN`` and the coordinator clock at a fixed start:

1. setup: the entry is set up through Home Assistant; the first discovery and
   the first data read run inside it. A PointT plant runs as a managed entry
   (format 4) against the fake cloud of ``tests/helpers/rrc_cloud.py``;
2. cycle: the coordinator clock moves on by one hour and the coordinator runs
   one regular cycle (``async_refresh``).

The local plant view of the K40 runs through the platform builders of the
managed runtime with the local capture published as current readings; the
cloud-and-local K40 is the managed cloud entry whose coordinator shows the
local capture as current local readings. Wallboxes run as managed entries
against their section reads, the separately connected cloud devices through
their account (pushed messages, no requests).

Recorded per plant (``tests/fixtures/x40-golden/<plant>.json``):

- ``entities``: entity registry entries of the entry (platform, unique ID,
  entity ID, device identifiers, category, disabled_by, translation key,
  original name); a disabled entity has no state, so its row also keeps what
  decides its long-term statistics (``statistics``: unit, state class and
  device class from the entity registry; STATS nit 1). They are compared
  while the entity is disabled before and after; a disabled entity whose row
  has none yet is a difference. ``X40_GOLDEN_STATISTICS=1`` adds only these
  missing ``statistics`` to the golden files (from the running code, on the
  Home Assistant of the golden files) and fails on purpose; it changes
  nothing else. A change of them is a named exception (``changed_entity``,
  name ``statistics``);
- ``devices``: device registry entries (identifiers, parent, name, model,
  manufacturer, versions; never a serial number);
- ``states``: state and every attribute of each enabled entity after the cycle;
- ``writes``: state writes per entity in setup and cycle;
- ``requests``: per phase how often each cloud path was read (bulk and
  single), the number of bulk requests and their paths (sorted), query reads,
  recordings and writes; local requests where the harness makes any (none of
  the current harnesses reads over a local transport: ``local`` is ``None``).

Normalisation: the random config entry ID becomes ``<entry>``, the random
binding, connection, target and owner IDs of a managed entry become
``<binding>``, ``<connection>``, ``<target>`` and ``<owner>``. The wall clock
is frozen, so dates and times are not normalised. The response time sensor of
the request metrics measures real time; its state becomes ``<volatile>``
(``VOLATILE_STATES``, attribute keys in ``VOLATILE``). Bulk requests are kept as
a sorted list of sorted path lists; everything else is sorted by key.

Not part of the golden master: diagnostics (own tests), log output (only
checked for entities Home Assistant refuses to add: none may be), the restore
cache.

Home Assistant versions: the files are recorded on 2026.11. On an older
Home Assistant (down to the minimum version 2026.5) two parts that Home
Assistant makes itself are taken out of the golden state before comparing:
the state attribute ``temperature_unit`` of climate and water heater entities
and the area in front of a generated entity ID. Both are detected by the
feature (``HA_TEMPERATURE_UNIT``, ``HA_AREA_IN_ENTITY_ID``); on 2026.11
nothing is taken out, on 2026.9 only the temperature unit. Each run checks
that the detected temperature unit is what the running Home Assistant shows.
Recording needs 2026.11.

Instructions for packages
-------------------------
Run ``tests/test_x40_golden.py``. A difference fails with a list of what
changed per plant. Never record again to make a difference go away. Instead,
extend exactly one of these allowances, each limited to what the plant model
is meant to change:

- ``NEW_ATTRIBUTES``: unique ID pattern (``re.fullmatch``) -> attribute keys an
  entity may gain. Existing attributes keep their values; the state stays. The
  plant model adds to the heat generator sensor (``r".*:heat_generator"``):
  ``contract_version``, ``state_basis``, ``plant_kind``,
  ``plant_kind_evidence``, ``fuel``, ``cascade``, ``components``,
  ``components_source``, ``components_table_version`` (a test keeps it to
  these).
- ``WRITE_DELTAS``: plant -> unique ID pattern -> state writes an entity may add
  in each phase (for example one more write of the heat generator sensor in
  the phase that adds its new attributes).
- ``EXPECTED_NEW``: plant -> ``{"entities": (...), "devices": (...),
  "requests": (...)}`` with patterns of new entities (unique ID), new devices
  (one identifier joined with ``:``) and new request paths. Only for fixture
  plants; the K40 plants (``k40_*``) never get an entry (a test checks this).
  The two /system/info variants of the iCom fixture gain the heat generator
  sensor: the fixture now reports its boiler as ``GasBoiler`` (the value a
  device reports), and the plant kind boiler gives the sensor.
- ``CHANGED_ATTRIBUTES``: plant -> unique ID pattern -> attribute keys whose
  value may change. Only for fixture plants, never a K40 plant (a test checks
  this).
- Reading tolerantly, changing strictly (0.9.3, ``EXPECTED_NEW`` entities):
  the boost switch of the absence fixture and the setpoint optimization switch of
  the circuit fixture report no ``allowedValues`` and a current ``off``/
  ``on``, so on and off stand for both (neither fixture is recognised as a
  room controller in this harness, which would keep both as readings); the
  hot water circuit 2 of the RRC hot water fixture (``off`` where this
  harness expects ``Off``, shown as off) and the hot water circuit of the
  WDDW2 program fixture (``scheduling``, shown as no operation) report a
  mode not known to the water heater, which now stays shown with its
  temperatures and offers no operation.
- ``NUMBER_HEAT_DEMAND_PLANTS``: fixture plants whose heat demand is a number
  (0.9.3-beta.6). Its sensor is a measurement now; before, Home Assistant
  refused it (unit and device class enum), so the recorded file has no state
  for it. Never a K40 plant (a test checks this).
- ``POSITION_FREE``: request paths that may move to another bulk request; the
  number of bulk requests and the reads of every path stay the same
  (``/system/info``, I3).
- ``CAPTURE_ROLE_PLANTS``: the exception for K40 plants from before the named
  exceptions (E3, #138). The capture behind ``k40_cloud`` and
  ``k40_cloud_local`` has every hardware type blanked; with the role from the
  type number these two plants show the roles, outdoor unit, outdoor power and
  outdoor unit software version entity my own K40 (``k40_own_cloud``) shows.
  Exactly these values are listed; everything else stays forbidden, and
  ``k40_own_cloud`` and ``k40_local_view`` stay unchanged (tests check both).
- ``NAMED_EXCEPTIONS``: the only way a K40 plant (``k40_*``) may differ from
  now on, and the preferred way for a fixture plant. One row
  (``GoldenException``) per work item and set of plants: the work item ID
  (``P09.2``: ``P`` and two digits, optionally a letter as in ``P16e``,
  a dot and a number; or an entry of a review fix round such as ``K-E3`` or
  ``Z2-F6``),
  the affected plants only (golden file names), the rules (``Allow``) and
  one sentence why. Rule kinds:

  - ``new_entity``: unique ID pattern, optionally the platform (only the
    entity is checked here, not its state: the state of a new entity is
    checked by the tests of its work item);
  - ``new_device``: one device identifier joined with ``:``;
  - ``changed_device``: one device identifier joined with ``:``, the
    registry field (such as ``model``), the old and the new value;
  - ``new_attribute``: entity pattern and attribute, optionally its value;
  - ``changed_attribute``, ``changed_entity`` (a registry field such as
    ``translation_key``) and ``changed_state``: entity pattern, the old and
    the new value, each a value or a check (a callable);
  - ``changed_writes``: entity pattern, the phase (``setup`` or ``cycle``)
    and the old and the new number of state writes in it (X41);
  - ``removed_entity``: only on ``icom_gateway_hmi800_hp_light`` and only
    for ``REMOVABLE_ENTITIES`` (P08.9), or on a plant of
    ``REMOVABLE_ELSEWHERE`` for its entities: the entity, its state and its
    writes;
  - ``requests``: request path pattern: new or changed reads of these paths
    are allowed, and the bulk requests are compared without them (paths that
    move to another bulk request, a bulk request of their own).

  Each difference is covered by at most one row; a difference two rows cover
  fails, and so does a rule that covers nothing on one of its plants (no
  dead exceptions: the rule comes with the change, in the same commit).
  Tests keep the rows narrow and named. Example::

      NAMED_EXCEPTIONS = (
          # P09.2: extra hot water in full hours on the K40.
          GoldenException(
              "P09.2",
              frozenset({"k40_own_cloud", "k40_cloud", "k40_cloud_local"}),
              (
                  Allow(
                      "changed_attribute",
                      r"gateway-one:dhwCircuits:dhw1:chargeDuration:control",
                      name="step",
                      before=15,
                      after=60,
                  ),
              ),
              "Extra hot water is set in full hours.",
          ),
      )

A new plant gets its golden file with ``X40_GOLDEN_UPDATE=1`` (that run writes
the files and fails on purpose). Recording an existing plant again is only for
a reviewed reason that is not part of the plant model.
"""

from __future__ import annotations

import copy
import json
import os
import re
from collections import Counter
from collections.abc import Awaitable, Callable, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field, replace
from datetime import timedelta
from enum import Enum
from itertools import groupby
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.components.climate import const as climate_const
from homeassistant.components.water_heater import const as water_heater_const
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, StateMachine
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util
from homeassistant.util import slugify

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.data import tokens_to_data
from custom_components.bosch_buderus_heating.local_pacing import LOCAL_PASS_SPACING
from custom_components.bosch_buderus_heating.pointt import (
    AuthTokens,
    Gateway,
    Resource,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from tests.ha_test_helpers import (
    TEMPERATURE_UNIT_CAPABILITY,
    MockConfigEntry,
    async_fire_time_changed,
)
from tests.helpers.heat_generator_contract import check_contract
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import (
    FIXTURES,
    Clock,
    RrcCloud,
    cloud_patches,
    load_tree,
    with_containers,
)

GOLDEN = Path(__file__).parent / "fixtures" / "x40-golden"
PACKAGE = "custom_components.bosch_buderus_heating"
FROZEN = "2026-11-20T10:00:00+00:00"
RECORDED_AT = "7eb6094"
GATEWAY_ID = "gateway-one"
DEFAULT_GATEWAY = Gateway(GATEWAY_ID)
UPDATE = os.environ.get("X40_GOLDEN_UPDATE") == "1"
# STATS nit 1: add only the missing statistics of disabled entities.
ADD_STATISTICS = os.environ.get("X40_GOLDEN_STATISTICS") == "1"
STATISTICS = "statistics"

# ----------------------------------------------------------------- allowances
# Empty on the baseline. Extend only with what the plant model is meant to
# change (see above).
# Contract 1 of the heat generator sensor (S2): the new keys, and the keys of
# 0.9.1 to 0.9.3-beta.5 where a sensor without a named module showed only
# ``heat_source_type`` and ``known`` (contract 1 always has every key; a
# key that was there keeps its value).
HEAT_GENERATOR_CONTRACT_KEYS: frozenset[str] = frozenset(
    {
        "contract_version",
        "state_basis",
        "plant_kind",
        "plant_kind_evidence",
        "fuel",
        "cascade",
        "components",
        "components_source",
        "components_table_version",
        "heat_generators",
        "primary",
        "outdoor_unit",
        "source",
        "table_version",
        "known",
        "heat_source_type",
    }
)
NEW_ATTRIBUTES: dict[str, frozenset[str]] = {
    r".*:heat_generator": HEAT_GENERATOR_CONTRACT_KEYS,
}
WRITE_DELTAS: dict[str, dict[str, int]] = {
    # X117: the maintenance readings of the appliance are enabled by default,
    # so each writes its state once in setup and once in the cycle.
    "rrc_system": {
        r"gateway-one:system:appliance:(?:firstMaintenanceRequest|lockingError"
        r"|maintenanceRequest)": 1,
    },
}
# Targeted reads (module_probes): a fixture tree whose /system does not list
# /system/info reads it once in the first batch, and a heating plant whose hot
# water list names no circuit asks for the operation mode of dhw1 and dhw2 (R5).
_SYSTEM_INFO: tuple[str, ...] = (r"/system/info",)
_HOT_WATER: tuple[str, ...] = (r"/dhwCircuits/dhw[12]/operationMode",)
# A path whose answer does not fit the expected schema is read once an hour
# instead of never again (strictness A4): the battery state and the radio
# signal of the zone fixture's room devices, which the generic catalog does
# not show (their own radio entities read them).
_RADIO_DEVICES: tuple[str, ...] = (r"/devices/device\d+/(?:battery|signal)",)
EXPECTED_NEW: dict[str, dict[str, tuple[str, ...]]] = {
    **{
        name: {"requests": _SYSTEM_INFO}
        for name in (
            "connectkey_programs_ab",
            "connectkey_variable_tariff",
            "connectkey_ventilation_program",
            "connectkey_zone_controls",
            "connectkey_zone_programs",
            "holidays_legacy",
            "icom_readings",
            "icom_season_circuit",
            "icom_tbso",
            "icom_temperature_levels",
            "rrc_device_settings",
            "rrc_dhw",
            "rrc_dhw_week_program",
            "rrc_extras",
            "rrc_readings",
            "rrc_tc100",
            "rrc_zone_climate",
            "rrc_zones_programs",
            "wddw2_readings",
            "wddw2_switch_program",
        )
    },
    **{
        name: {"requests": (*_SYSTEM_INFO, *_HOT_WATER)}
        for name in (
            "connectkey_cooling_programs",
            "connectkey_programs_absolute",
            "connectkey_readings",
            "rrc_absence",
            "rrc_circuit",
            "rrc_system",
        )
    },
    "connectkey_zone_climate": {"requests": (*_HOT_WATER, *_RADIO_DEVICES)},
    # The iCom fixture (icom/gateway-shapes.json) reports its boiler with the
    # heat source type GasBoiler; its constructed value BOILER_GAS before was
    # no value a device reports. With the plant kind boiler, the two
    # /system/info variants without a component at the heat generator's place
    # get the heat generator sensor the base variant already has.
    **{
        name: {"entities": (r"gateway-one:heat_generator",)}
        for name in ("icom_gateway_circuit_code_16", "icom_gateway_hmi800_hp_light")
    },
}
# Reading tolerantly, changing strictly (0.9.3): see the module docstring.
for _plant, _entities in {
    "rrc_absence": (r"gateway-one:heatingCircuits:hc1:boostMode:control",),
    "rrc_circuit": (r"gateway-one:heatingCircuits:hc1:setpointOptimization:control",),
    "rrc_dhw": (r"gateway-one:dhwCircuits:dhw2:water_heater",),
    "wddw2_switch_program": (r"gateway-one:dhwCircuits:dhw1:water_heater",),
}.items():
    EXPECTED_NEW[_plant] = {**EXPECTED_NEW.get(_plant, {}), "entities": _entities}
# G1 (decision 3 B of 2026-12-08): every text the cloud of a gateway other
# than iCom sends becomes a disabled diagnostic sensor. These fixtures have
# the readings of a room controller without the devices that show one, so
# they are set up as such a gateway: their texts without declared values
# become such sensors (a room controller keeps its own rules). The gateway
# clock and the holiday periods have functions of their own and stay without
# one.
for _plant, _entities in {
    "rrc_absence": (r"gateway-one:gateway:time:timeZone",),
    "rrc_circuit": (
        r"gateway-one:heatingCircuits:hc1:"
        r"(?:control|type|typeRoomControl)",
        r"gateway-one:heatingCircuits:hc[12]:"
        r"(?:buildingHeatup|nightSwitchMode|operatingSeason)",
    ),
    "rrc_dhw": (
        r"gateway-one:dhwCircuits:dhw[1-4]:"
        r"(?:extraDhw|hotWaterSystem|state|thermalDisinfect:"
        r"(?:lastResult|state|weekDay))",
    ),
    "rrc_extras": (
        r"gateway-one:dhwCircuits:dhw1:hotWaterSystem",
        r"gateway-one:gateway:pirSensitivity",
    ),
    "rrc_system": (r"gateway-one:system:appliance:displayCode",),
}.items():
    _new = EXPECTED_NEW.get(_plant, {})
    EXPECTED_NEW[_plant] = {
        **_new,
        "entities": (*_new.get("entities", ()), *_entities),
    }
CHANGED_ATTRIBUTES: dict[str, dict[str, frozenset[str]]] = {}
POSITION_FREE: frozenset[str] = frozenset({"/system/info"})
# E3 (#138): the capture behind k40_cloud and k40_cloud_local
# (captures/k40-cloud-2026-11-05.json) has the hardware type
# (ModuleHwIdentStr) of every module blanked. Since 0.9.3-beta.6 a module
# without a hardware type gets its role from its type number at its place, so
# these two plants now show the roles my own K40 with hardware types
# (k40_own_cloud) shows already. Exactly these differences are allowed there,
# nothing else; k40_own_cloud and k40_local_view stay unchanged.
CAPTURE_ROLE_PLANTS: frozenset[str] = frozenset({"k40_cloud", "k40_cloud_local"})
CAPTURE_ROLE_SENSOR = "sensor gateway-one:heat_generator"
# heat_generators[].role: other -> this role, per product name.
CAPTURE_ROLES: dict[str, str] = {
    "Logatherm WLW176i-12 TP70": "heat_source",
    "WLW-10 MB AR": "outdoor_unit",
}
# outdoor_unit: null -> this product name.
CAPTURE_OUTDOOR_UNIT = "WLW-10 MB AR"
# primary.outdoor_power_kw: null -> this power.
CAPTURE_OUTDOOR_POWER_KW = 10
# The new entity: the outdoor unit software version, with the state of my own
# K40 and its attributes without a hardware type.
CAPTURE_NEW_ENTITY = "gateway-one:outdoor_unit_software_version"
# 0.9.3-beta.6: the zone climate fixture of the ConnectKey reports the heat
# demand as a number (30 %), not as a list of demands. Its sensor had the unit
# % and the device class enum, which Home Assistant refuses to add: the
# recorded file has its registry row only, with no state and no write. As a
# number it is a measurement now. Exactly this row, this state and these
# writes are expected (``_with_number_heat_demand``), nothing else.
NUMBER_HEAT_DEMAND_PLANTS: frozenset[str] = frozenset({"connectkey_zone_climate"})
NUMBER_HEAT_DEMAND = "sensor gateway-one:heatSources:actualHeatDemand:values"
# Its state; the friendly name is the device name "Heating" and the
# recorded entity name.
NUMBER_HEAT_DEMAND_STATE: dict[str, Any] = {
    "state": "30.0",
    "attributes": {"state_class": "measurement", "unit_of_measurement": "%"},
}


# ------------------------------------------------------------ named exceptions
# What a work item changes on a plant, named with its ID (see the module
# docstring). The only way a K40 plant may differ; also for fixture plants.
class _Unset(Enum):
    UNSET = "unset"


UNSET = _Unset.UNSET
# Rule kind -> the differences it may cover (``requests`` and ``new_device``
# match by path and identifier, see ``_allows``).
ALLOW_KINDS: dict[str, frozenset[str]] = {
    "new_entity": frozenset({"new_entity"}),
    "new_device": frozenset({"new_device"}),
    "new_attribute": frozenset({"new_attribute"}),
    "changed_attribute": frozenset({"attribute_changed"}),
    "changed_entity": frozenset({"entity_changed"}),
    "changed_state": frozenset({"state_changed"}),
    # RV1-R9: an attribute an entity no longer shows (while it has no value).
    "removed_attribute": frozenset({"attribute_gone"}),
    "removed_entity": frozenset({"entity_gone", "state_gone", "state_writes"}),
    # X41: the state writes of one entity in one phase (name), old and new
    # count; for an entity that now follows another reading as well.
    "changed_writes": frozenset({"state_writes"}),
    "requests": frozenset({"request_count", "request_new"}),
    "changed_device": frozenset({"device_changed"}),
}
# A work item (P09.2, P16e), an entry of a review fix round (K-E3, Z2-F5,
# Z2-F6, Z3-F1, Z3-F2, Z4-H1, RV1-R9), a backlog entry (X97, X112.B) or the
# fix of an issue (I187) or a card of the device class plan (L-29, S-38).
WORK_ITEM = (
    r"P\d\d[a-z]?(?:\.\d+)?|K-[A-Z]\d+|Z\d-[A-Z]\d+|RV\d-R\d+"
    r"|X\d+(?:\.[A-Za-z0-9]+)?|GA\d+(?:\.[A-Za-z0-9]+)?"
    r"|FX\d+(?:\.[A-Za-z0-9]+)?|I\d+"
    # Phase 9: the cards of the app comparison (F-06, L-38, R-27, B-06).
    r"|[A-Z]-\d\d"
)
# P08.9 (U-18 a): the one plant that may lose entities, and only these
# controls of its heating circuit (HMI800 HP Light).
REMOVABLE_PLANT = "icom_gateway_hmi800_hp_light"
REMOVABLE_ENTITIES: frozenset[str] = frozenset(
    {
        r"gateway-one:heatingCircuits:hc1:activeSwitchProgram:control",
        r"gateway-one:heatingCircuits:hc1:temperatureLevels:comfort2:control",
        r"gateway-one:heatingCircuits:hc1:temperatureLevels:eco:control",
    }
)
# GA96.R1: the other plants that may lose entities, each only these: the
# disabled generic sensor of the switch of the tariff optimization, which
# repeated its binary sensor (that one stays).
REMOVABLE_ELSEWHERE: dict[str, frozenset[str]] = {
    "icom_tbso": frozenset({r"gateway-one:application:tbso:enable"}),
}


@dataclass(frozen=True, slots=True)
class Allow:
    """One change a named exception allows.

    ``pattern`` (``re.fullmatch``): the unique ID of the entity, for
    ``new_device`` and ``changed_device`` one identifier joined with ``:``,
    for ``requests`` the request path. ``platform``: only entities of this
    platform. ``name``: the attribute (``new_attribute``,
    ``changed_attribute``) or registry field (``changed_entity``,
    ``changed_device``). ``before`` and ``after``: the old and the new value,
    each the value itself or a check (a callable returning true); required
    for the ``changed_*`` kinds, ``after`` optional for ``new_attribute``."""

    kind: str
    pattern: str
    name: str | None = None
    before: Any = UNSET
    after: Any = UNSET
    platform: str | None = None
    # A check of the old and the new value together (both given).
    pair: Any = None


@dataclass(frozen=True, slots=True)
class GoldenException:
    """The changes of one work item on some plants (golden file names)."""

    entry: str
    plants: frozenset[str]
    allows: tuple[Allow, ...]
    why: str


# P14.5: the settings of the energy view a room controller reads.
ENERGY_SETTINGS = (
    r"/energy(?:/(?:offset|currency"
    r"|electricity/(?:dayAverage|monthAverage|price|annualGoal)"
    r"|gas/(?:price|unit|type|annualGoal)|oil/annualGoal))?"
)
# P04.11: the module versions a room controller reads once.
MODULE_VERSIONS = (
    r"/gateway/(?:wifi/versionFirmware(?:Build)?|hmip/version(?:OS|Application))"
)
# P16e: the controls named with a colon before ("HC 1: Boost", "System: Away
# mode") and the signals of heating circuit 1 ("System - Supply setpoint HC1
# (signal)").
P16E_CONTROLS = (
    r"gateway-one:(?:(?:heatingCircuits:hc|dhwCircuits:dhw)\d+:.+"
    r"|system:(?:awayMode:enabled|seasonOptimizer:mode|silentMode:enabled)"
    r"|heatSources:additionalHeater:operationMode):control"
)
P16E_SIGNALS = (
    r"[^:]+:local_only:signals:(?:SC\.HC1\.(?:FlowTempSetp|HolidayMode"
    r"|MaxFlowTempSetp|RTSD\.CurrentRoomTempSetp)|SRC\.CUHP\.CH\.HC1Pump"
    r"(?:Relay|Speed)|SRC\.HC1\.FlowCtrl\.(?:PumpRequest|PumpVolumeFlow"
    r"|ReqFlowTemp))"
)
_DASH = " \N{EN DASH} "
# RV1-R9: the cooling counters of the K40 (never used, all parts 0).
_COOLING_COUNTERS = (
    r"gateway-one:heatSources:emon:coolingConsumption:(?:compressor|outputProduced)"
)
# X96: the type labels a new radio device was named with before, and the
# names of the list entries of the two fixtures (Base64 decoded) it is
# named with now, by list ID.
_X96_TYPE_LABELS = (
    "Radiator thermostat",
    "Room thermostat",
    "Radio repeater",
    "Heat generator link",
    "Underfloor heating actuator",
)
_X96_LIST_NAMES: dict[int, frozenset[str]] = {
    number: frozenset(
        {f"Geraet {number}", f"Ventil {number}"}
        | ({"Thermostat"} if number == 10 else set())
        | ({"Repeater"} if number == 11 else set())
    )
    for number in range(2, 13)
}


def _x96_slug(text: str) -> str:
    return text.lower().replace(" ", "_")


def _x96_renamed(before: Any, after: Any, *, slug: bool) -> bool:
    """X96: the new text is the old one with the type label and list ID of
    the radio device replaced by the name of its list entry, nothing else."""
    if not isinstance(before, str) or not isinstance(after, str):
        return False
    for label in _X96_TYPE_LABELS:
        form = _x96_slug(label) if slug else label
        separator = "_" if slug else " "
        match = re.search(rf"(?<![a-z]){re.escape(form)}{separator}(\d+)(?!\d)", before)
        if match is None:
            continue
        old = match.group(0)
        for name in _X96_LIST_NAMES.get(int(match.group(1)), ()):
            new = _x96_slug(name) if slug else name
            if after == before.replace(old, new, 1):
                return True
    return False


def _x96_type_name(value: Any) -> bool:
    return isinstance(value, str) and any(
        re.fullmatch(rf"{re.escape(label)} \d+", value) for label in _X96_TYPE_LABELS
    )


def _x96_list_name(value: Any) -> bool:
    return any(value in names for names in _X96_LIST_NAMES.values())


def _colon_name(name: Any) -> bool:
    """A control name of before: a group, a colon and the setting."""
    return isinstance(name, str) and ": " in name and _DASH not in name


def _dash_name(name: Any) -> bool:
    """A control name of now: the group written out, a dash, the setting."""
    return (
        isinstance(name, str)
        and _DASH in name
        and re.search(r"\b(?:HC|DHW) \d+: ", name) is None
    )


def _hc1_signal_name(name: Any) -> bool:
    """A signal name of before: in the group "System", circuit 1 inside."""
    return (
        isinstance(name, str)
        and f"System{_DASH}" in name
        and ("HC1" in name or "Heating circuit 1 pump" in name)
    )


def _circuit_signal_name(name: Any) -> bool:
    """A signal name of now: in the group of heating circuit 1."""
    return (
        isinstance(name, str)
        and f"Heating circuit 1{_DASH}" in name
        and "HC1" not in name
        and f"System{_DASH}" not in name
    )


def _renamed_control(before: Any, after: Any) -> bool:
    """The new name is exactly the old one: its short circuit group written
    out ("HC 1" -> "Heating circuit 1", "DHW 1" -> "Hot water 1") and its
    colon a dash; nothing else changes."""
    if not isinstance(before, str) or not isinstance(after, str):
        return False
    expected, count = re.subn(
        r"\bHC (\d+): ", rf"Heating circuit \1{_DASH}", before, count=1
    )
    if not count:
        expected, count = re.subn(
            r"\bDHW (\d+): ", rf"Hot water \1{_DASH}", before, count=1
        )
    if not count:
        expected = before.replace(": ", _DASH, 1)
    return after == expected


def _renamed_signal(before: Any, after: Any) -> bool:
    """The new name is exactly the old one moved from the group "System" to
    the group of heating circuit 1, without the circuit inside the label."""
    if not isinstance(before, str) or not isinstance(after, str):
        return False
    prefix, found, label = before.partition(f"System{_DASH}")
    if not found:
        return False
    if " HC1" in label:
        label = label.replace(" HC1", "", 1)
    else:
        label = label.replace("Heating circuit 1 pump request", "Pump request", 1)
    return after == f"{prefix}Heating circuit 1{_DASH}{label}"


P16E_CONTROL_NAME = Allow(
    "changed_entity",
    P16E_CONTROLS,
    "original_name",
    _colon_name,
    _dash_name,
    pair=_renamed_control,
)
P16E_CONTROL_FRIENDLY = Allow(
    "changed_attribute",
    P16E_CONTROLS,
    "friendly_name",
    _colon_name,
    _dash_name,
    pair=_renamed_control,
)
P16E_SIGNAL_NAME = Allow(
    "changed_entity",
    P16E_SIGNALS,
    "original_name",
    _hc1_signal_name,
    _circuit_signal_name,
    platform="sensor",
    pair=_renamed_signal,
)
P16E_SIGNAL_FRIENDLY = Allow(
    "changed_attribute",
    P16E_SIGNALS,
    "friendly_name",
    _hc1_signal_name,
    _circuit_signal_name,
    platform="sensor",
    pair=_renamed_signal,
)
# K-E3: the controls added since the golden files were recorded, whose
# readings are in the files already (P11.6: the variable tariff of a K30/K40;
# the boost and the setpoint optimisation of a room controller's circuit).
K_E3_NEW_CONTROLS = (
    r"gateway-one:system:variableTariff:.+",
    r"gateway-one:heatingCircuits:hc\d+:(?:boostMode|setpointOptimization)",
)
K_E3_SUFFIX = " (state)"


def _plain_name(name: Any) -> bool:
    return isinstance(name, str) and not name.endswith(K_E3_SUFFIX)


def _state_name(name: Any) -> bool:
    return isinstance(name, str) and name.endswith(K_E3_SUFFIX)


def _with_state(before: Any, after: Any) -> bool:
    """The new name is exactly the old one and "(state)"."""
    return isinstance(before, str) and after == before + K_E3_SUFFIX


def _k_e3_rows() -> Iterator[tuple[str, str, bool]]:
    """Per plant: the pattern of the readings with a control of their value
    (its unique ID is theirs with ":control", in the golden file or one of
    K_E3_NEW_CONTROLS) and whether one of them is enabled (a state)."""
    from custom_components.bosch_buderus_heating.state_twins import (
        control_unique_ids,
    )

    for plant in sorted(K_E3_PLANTS):
        golden = json.loads((GOLDEN / f"{plant}.json").read_text(encoding="utf-8"))
        ids = {row["unique_id"] for row in golden["entities"]}
        readings = sorted(
            row["unique_id"]
            for row in golden["entities"]
            if row["platform"] == "sensor"
            and (
                # Z2-S4: also a control that writes the value through another
                # path (the boost of an RRC 2.0 room controller).
                any(control in ids for control in control_unique_ids(row["unique_id"]))
                or any(re.fullmatch(p, row["unique_id"]) for p in K_E3_NEW_CONTROLS)
            )
        )
        shown = any(f"sensor {unique_id}" in golden["states"] for unique_id in readings)
        yield plant, "|".join(re.escape(item) for item in readings), shown


# Z2-F6: the zone controls named like their value ("Heating mode"), the old
# end of the name and the new one.
Z2_F6_CONTROLS = (
    r"gateway-one:zones:(?:zone\d+:(?:heating|cooling):"
    r"(?:manualRoomSetpoint|operationMode)"
    r"|zn\d+:(?:manualTemperatureHeating|userMode|clockProgram)):control"
)
Z2_F6_RENAMED = (
    ("Set manual temperature", "Manual setpoint"),
    ("Set operating mode", "Operation mode"),
    ("Set manual heating setpoint", "Manual heating setpoint"),
    ("Set heating mode", "Heating mode"),
    ("Select heating schedule", "Selected heating schedule"),
)


def _z2_f6_before(name: Any) -> bool:
    return isinstance(name, str) and name.endswith(
        tuple(old for old, _ in Z2_F6_RENAMED)
    )


def _z2_f6_after(name: Any) -> bool:
    return (
        isinstance(name, str)
        and name.endswith(tuple(new for _, new in Z2_F6_RENAMED))
        and not _z2_f6_before(name)
    )


def _z2_f6(before: Any, after: Any) -> bool:
    """Only the end of the name changes, from the old to the new one."""
    return isinstance(before, str) and any(
        before.endswith(old) and after == before.removesuffix(old) + new
        for old, new in Z2_F6_RENAMED
    )


# Z3-F2: the summer/winter threshold of a heating circuit named like its
# value, the old end of the name and the new one. Its control is renamed by
# P16e as well, its reading gets "(state)" (K-E3).
Z3_F2_CONTROL = r"gateway-one:heatingCircuits:hc\d+:suWiThreshold:control"
Z3_F2_READING = r"gateway-one:heatingCircuits:hc\d+:suWiThreshold"
Z3_F2_RENAMED = (
    "Stop heating at outdoor temperature",
    "Heating limit outdoor temperature",
)


def _z3_f2_before(name: Any) -> bool:
    return isinstance(name, str) and name.endswith(Z3_F2_RENAMED[0])


def _z3_f2_after(name: Any) -> bool:
    return isinstance(name, str) and (
        name.endswith((Z3_F2_RENAMED[1], Z3_F2_RENAMED[1] + K_E3_SUFFIX))
    )


def _z3_f2_control(before: Any, after: Any) -> bool:
    """The control: the name of P16e with the new end; nothing else."""
    old, new = Z3_F2_RENAMED
    return (
        _z3_f2_before(before)
        and isinstance(after, str)
        and after.endswith(new)
        and _renamed_control(before, after.removesuffix(new) + old)
    )


def _z3_f2_reading(before: Any, after: Any) -> bool:
    """The reading: the new end, with "(state)" where a control of the
    same value is beside it (K-E3); nothing else."""
    old, new = Z3_F2_RENAMED
    if not _z3_f2_before(before):
        return False
    renamed = before.removesuffix(old) + new
    return after in (renamed, renamed + K_E3_SUFFIX)


# P90: the heating curve, the room influence and the control type of a
# circuit; their readings get the state suffix of K-E3 next to the control.
P90_CURVE = r"gateway-one:heatingCircuits:hc[12]:(?:heatCurveM(?:in|ax)|roomInfluence)"
P90_CONTROL_TYPE = r"gateway-one:heatingCircuits:hc1:controlType"


def _p90_before(name: Any) -> bool:
    return isinstance(name, str) and not name.endswith(K_E3_SUFFIX)


def _p90_after(name: Any) -> bool:
    return isinstance(name, str) and name.endswith(K_E3_SUFFIX)


def _p90_state_twin(before: Any, after: Any) -> bool:
    """Only the state suffix is added; the name stays."""
    return isinstance(before, str) and after == before + K_E3_SUFFIX


K_E3_PLANTS = frozenset(
    {
        "connectkey_cooling_programs",
        "connectkey_programs_ab",
        "connectkey_variable_tariff",
        "connectkey_zone_climate",
        "connectkey_zone_controls",
        "holidays_legacy",
        "icom_gateway",
        "icom_gateway_circuit_code_16",
        "icom_gateway_hmi800_hp_light",
        "icom_season_circuit",
        "icom_temperature_levels",
        "k40_cloud",
        "k40_cloud_local",
        "k40_own_cloud",
        "rrc_absence",
        "rrc_circuit",
        "rrc_ct200",
        "rrc_device_settings",
        "rrc_dhw",
        "rrc_tc100",
        "rrc_zone_climate",
        "rrc_zones_programs",
    }
)


# Z4-H1: the readings of a holiday slot named with the number of their slot:
# field, old and new part of the entity ID, old and new name.
Z4_H1_FIELDS: tuple[tuple[str, str, str, str, str], ...] = (
    ("hcMode", "hc_mode", "heating", "Hc Mode", "Heating"),
    ("dhwMode", "dhw_mode", "hot_water", "Dhw Mode", "Hot water"),
    (
        "fixTemperature",
        "fix_temperature",
        "constant_temperature",
        "Fix Temperature",
        "Constant temperature",
    ),
)


# X75: the counters of the local plant view that start from their first local
# reading on a K40 set up with the local access only, and the values
# calculated from them.
X75_SUMS = r"000123:gateway:(?:heating|hot_water|total)_electricity"
X75_COUNTERS = (
    r"000123:(?:gateway:(?:environmental_energy|(?:heating|hot_water|total)"
    r"_(?:electricity|heat_produced))"
    r"|heatSources:emon:(?:ch|dhw|cooling|total)Consumption:"
    r"(?:compressor|eheater|outputProduced)"
    r"|heatSources:hs1:(?:numberOfStarts|workingTime):(?:ch|cooling|dhw|total)"
    r"|heatSources:hs1:calculated_run_time_per_start_heating)"
)
X75_FACTOR = (
    r"000123:heatSources:emon:totalConsumption:"
    r"calculated_performance_factor_since_commissioning"
)
X75_RUN_TIME = r"000123:heatSources:hs1:calculated_run_time_per_start_heating"


def _x75_number(value: Any) -> bool:
    """A count or a calculated value: a finite number, never below zero."""
    try:
        number = float(value)
    except TypeError, ValueError:
        return False
    return number == number and 0 <= number < float("inf")


def _x67_enabled(pattern: str, *, cycle: int = 1) -> tuple[Allow, ...]:
    """X67: a control enabled by default: registered without ``disabled_by``
    and, as it is added now, written once at setup and ``cycle`` times in the
    cycle (before: never)."""
    return (
        Allow("changed_entity", pattern, "disabled_by", "integration", None),
        Allow("changed_writes", pattern, name="setup", before=0, after=1),
        Allow("changed_writes", pattern, name="cycle", before=0, after=cycle),
    )


NAMED_EXCEPTIONS: tuple[GoldenException, ...] = (
    # P89: the primary circuit spread takes the condenser outlet TC3, over
    # which the heat pump controls its spread, wherever the plant has it
    # (the local view of the K40: 24.5 °C against TC1 24.7 °C; the
    # cloud-and-local K40, whose capture has no local TC3: the cloud's
    # 25.3 °C). The attribute supply_source names the supply.
    GoldenException(
        "P89.1",
        frozenset({"k40_local_view"}),
        (
            Allow(
                "changed_state",
                r"000123:heatSources:calculated_primary_spread",
                before="2.7",
                after="2.5",
            ),
            Allow(
                "changed_attribute",
                r"000123:heatSources:calculated_primary_spread",
                name="supply_temperature",
                before=24.7,
                after=24.5,
            ),
            Allow(
                "changed_attribute",
                r"000123:heatSources:calculated_primary_spread",
                name="derived_from",
                before=lambda value: (
                    value.get("/heatSources/additionalHeater/flowTemp") == "local"
                ),
                after=lambda value: (
                    value.get("/heatSources/hs1/supplyFlowCondenserTemp") == "local"
                    and "/heatSources/additionalHeater/flowTemp" not in value
                ),
            ),
            Allow(
                "new_attribute",
                r"000123:heatSources:calculated_primary_spread",
                name="supply_source",
                after="tc3",
            ),
        ),
        "The primary spread takes TC3 like the heat pump's own spread control.",
    ),
    GoldenException(
        "P89.2",
        frozenset({"k40_cloud_local"}),
        (
            Allow(
                "changed_state",
                r"gateway-one:heatSources:calculated_primary_spread",
                before="1.8",
                after="2.4",
            ),
            Allow(
                "changed_attribute",
                r"gateway-one:heatSources:calculated_primary_spread",
                name="supply_temperature",
                before=24.7,
                after=25.3,
            ),
            Allow(
                "changed_attribute",
                r"gateway-one:heatSources:calculated_primary_spread",
                name="derived_from",
                before=lambda value: (
                    value.get("/heatSources/additionalHeater/flowTemp") == "local"
                ),
                after=lambda value: (
                    value.get("/heatSources/hs1/supplyFlowCondenserTemp") == "cloud"
                    and "/heatSources/additionalHeater/flowTemp" not in value
                ),
            ),
            Allow(
                "new_attribute",
                r"gateway-one:heatSources:calculated_primary_spread",
                name="supply_source",
                after="tc3",
            ),
        ),
        "The primary spread takes TC3 from the cloud as well (user decision).",
    ),
    # P89: the cloud reads TC3 every minute, in the minute batch of TC1 and
    # TC0 (the X79 row frees TC3 itself). No batch more; the start counter of
    # the heat source and the control type of the circuit change places
    # between two batches of the cycle.
    GoldenException(
        "P89.3",
        frozenset({"k40_own_cloud", "k40_cloud", "k40_cloud_local"}),
        (
            Allow("requests", r"/heatSources/hs1/numberOfStarts"),
            Allow("requests", r"/heatingCircuits/hc1/controlType"),
        ),
        "TC3 is read every minute in the existing batch.",
    ),
    # X143: a gateway of the K30/K40 family is asked once after the start (and
    # then daily) for the controller signals it lists below /signals, in a
    # bulk request of its own; the fixtures answer it with 404, so nothing
    # else follows. Diagnostics only, no entity.
    GoldenException(
        "X143",
        frozenset(
            {
                "k40_own_cloud",
                "k40_cloud",
                "k40_cloud_local",
                "connectkey_variable_tariff",
            }
        ),
        (Allow("requests", r"/signals"),),
        "The controller signals are read for the diagnostics.",
    ),
    # P03.5 (F-06): an active power limitation is read every minute; on the
    # K40 it moves from a spread slow batch into the fast batch. The full fast
    # batch moves the manual room setpoint into the next one, and the spreading
    # fills the free place with the outdoor temperature source.
    GoldenException(
        "P03.5",
        frozenset({"k40_own_cloud", "k40_cloud", "k40_cloud_local"}),
        (
            Allow("requests", r"/system/powerLimitation/active"),
            Allow("requests", r"/system/sensors/temperatures/outdoorTemperatureSource"),
            Allow("requests", r"/heatingCircuits/hc1/manualRoomSetpoint"),
        ),
        "Live values in the fast batch.",
    ),
    # X79: a circuit name the gateway reports writable is read every five
    # minutes like the program names (before: at startup only), so the two
    # names of the K40 join the control reads of the cycle. They fill the
    # first batch, so the condenser temperature and the working time of the
    # heat source move to the next batch of the same cycle. Since P89 this
    # row also covers the condenser temperature in the minute batch.
    GoldenException(
        "X79",
        frozenset({"k40_own_cloud", "k40_cloud", "k40_cloud_local"}),
        (
            Allow("requests", r"/heatingCircuits/hc1/name"),
            Allow("requests", r"/dhwCircuits/dhw1/name"),
            Allow("requests", r"/heatSources/hs1/supplyFlowCondenserTemp"),
            Allow("requests", r"/heatSources/hs1/workingTime"),
        ),
        "A writable circuit name is read again like the program names.",
    ),
    # X44.1: the empty text the K40 lists among the heat demand values is no
    # option of the heat demand sensor; every other option stays in its place.
    GoldenException(
        "X44.1",
        frozenset({"k40_own_cloud", "k40_cloud", "k40_cloud_local", "k40_local_view"}),
        (
            Allow(
                "changed_attribute",
                r"(?:gateway-one|000123):heatSources:actualHeatDemand:values",
                name="options",
                before=lambda value: "" in value,
                after=lambda value: "" not in value,
                pair=lambda before, after: after == [o for o in before if o != ""],
            ),
        ),
        "An empty text is no option of the heat demand.",
    ),
    # X117: the maintenance request, the first maintenance request and the
    # locking fault of the appliance have curated names and are enabled by
    # default (this fixture is not recognised as a room controller here, so
    # they are the readings of a heating system). The locking fault gets the
    # entity ID of its new name on a new installation.
    GoldenException(
        "X117",
        frozenset({"rrc_system"}),
        (
            Allow(
                "changed_entity",
                r"gateway-one:system:appliance:(?:firstMaintenanceRequest"
                r"|lockingError|maintenanceRequest)",
                "disabled_by",
                "integration",
                None,
                platform="sensor",
            ),
            *(
                Allow(
                    "changed_entity",
                    re.escape(f"gateway-one:system:appliance:{leaf}"),
                    "original_name",
                    f"System{_DASH}{before}",
                    f"System{_DASH}{after}",
                    platform="sensor",
                )
                for leaf, before, after in (
                    (
                        "firstMaintenanceRequest",
                        "First Maintenance Request",
                        "First maintenance request",
                    ),
                    ("lockingError", "Locking Error", "Locking fault"),
                    (
                        "maintenanceRequest",
                        "Maintenance Request",
                        "Maintenance request",
                    ),
                )
            ),
            Allow(
                "changed_entity",
                r"gateway-one:system:appliance:lockingError",
                "entity_id",
                "sensor.heating_system_locking_error",
                "sensor.heating_system_locking_fault",
                platform="sensor",
            ),
        ),
        "The maintenance readings of the appliance are named and enabled.",
    ),
    # RV1-R9: a first count whose parts are all 0 sets no baseline; the
    # cooling counters of the K40, which never cooled, show no value after
    # the setup and one cycle (the cloud and local view also no source).
    *(
        GoldenException(
            "RV1-R9",
            plants,
            (
                Allow(
                    "changed_state",
                    _COOLING_COUNTERS,
                    before="0.0",
                    after="unavailable",
                    platform="sensor",
                ),
                *extra,
            ),
            "A first count of only zeros is no baseline of a counter.",
        )
        for plants, extra in (
            (frozenset({"k40_own_cloud", "k40_cloud"}), ()),
            (
                frozenset({"k40_cloud_local"}),
                (
                    Allow(
                        "removed_attribute",
                        _COOLING_COUNTERS,
                        name="source",
                        platform="sensor",
                    ),
                ),
            ),
        )
    ),
    # X91: the supply, return and flue gas temperatures of an iCom system are
    # live values read every minute (before: every 15 minutes). In the cycle
    # they join the minute batch; the hot water charge settings it held move
    # to the control batch, and the update status, the starts and the total
    # working time to the last batch of the same cycle.
    GoldenException(
        "X91",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
            }
        ),
        (
            Allow(
                "requests", r"/system/sensors/temperatures/(?:supply_t1|return|chimney)"
            ),
            Allow(
                "requests",
                r"/dhwCircuits/dhw1/(?:charge|chargeDuration|operationMode)"
                r"|/gateway/update/status"
                r"|/heatSources/(?:numberOfStarts|workingTime/totalSystem)",
            ),
        ),
        "Live measurements of an iCom system are read every minute.",
    ),
    # P01.2: the active notifications sensor counts its history entries.
    GoldenException(
        "P01.2",
        frozenset(
            {
                "k40_own_cloud",
                "k40_cloud",
                "k40_cloud_local",
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
            }
        ),
        (
            Allow(
                "new_attribute",
                r"gateway-one:active_notifications",
                name="history_count",
                after=0,
                platform="sensor",
            ),
        ),
        "The active notifications sensor lists history entries and counts them.",
    ),
    # P01.7: an air conditioner reads its notifications in its bulk request.
    GoldenException(
        "P01.7",
        frozenset({"pointt_air_conditioner"}),
        (Allow("requests", r"/notifications"),),
        "The notifications of an air conditioner are read along.",
    ),
    # I187: like the apps, an air conditioner reads its lists (functions,
    # schedule, solar) and takes the values from their references; this
    # fixture's lists carry none, so its members are read on their own in a
    # request of their own after the lists in the first cycle, then with them.
    GoldenException(
        "I187",
        frozenset({"pointt_air_conditioner"}),
        (Allow("requests", r"/(?:airConditioning|pv)/.+"),),
        "The air conditioner is read through its lists, as the apps read it.",
    ),
    # P04.2: the tank temperature of a solar circuit is read as an optional
    # child of the listed solar circuit (these fixtures do not have it).
    GoldenException(
        "P04.2",
        frozenset({"k40_cloud", "k40_own_cloud", "k40_cloud_local", "rrc_extras"}),
        (Allow("requests", r"/solarCircuits/sc1/dhwTankTemperature"),),
        "The solar tank temperature is read where a solar circuit is listed.",
    ),
    # P04.5: the water heater names the kind of hot water it stands for; no
    # plant here has a fresh water station or a combination boiler.
    GoldenException(
        "P04.5",
        frozenset(
            {
                "k40_cloud",
                "k40_own_cloud",
                "k40_cloud_local",
                "connectkey_programs_ab",
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
                "rrc_dhw",
            }
        ),
        (
            Allow(
                "new_attribute",
                r"gateway-one:dhwCircuits:dhw\d+:water_heater",
                name="hot_water_type",
                after="cylinder",
            ),
        ),
        "The water heater names the kind of hot water (cylinder here).",
    ),
    # P04.6: the heat generator sensor names the reported heat pump type.
    GoldenException(
        "P04.6",
        frozenset({"k40_cloud", "k40_own_cloud", "k40_cloud_local", "k40_local_view"}),
        (
            Allow(
                "new_attribute",
                r"[^:]+:heat_generator",
                name="heat_pump_type",
                after="air_water",
            ),
        ),
        "The K40 heat pump reports the type air_water.",
    ),
    GoldenException(
        "P04.6",
        frozenset({"icom_gateway"}),
        (
            Allow(
                "new_attribute",
                r"gateway-one:heat_generator",
                name="heat_pump_type",
                after=None,
            ),
        ),
        "A boiler reports no heat pump type.",
    ),
    # P04.11: a room controller reads the versions of its Wi-Fi and
    # HomematicIP modules once (optional reads). The CT200 and TC100
    # fixtures are recorded with them (and the HmIP application version
    # sensor of the CT200).
    GoldenException(
        "P04.11",
        frozenset(
            {
                "rrc_device_settings",
                "rrc_zones_programs",
                "rrc_zone_climate",
            }
        ),
        (Allow("requests", MODULE_VERSIONS),),
        "Room controllers read their module versions once.",
    ),
    # P10.3: an iCom circuit whose modes offer no "off" is switched off with
    # the setpoint 0 of its current mode; its climate offers the mode off.
    GoldenException(
        "P10.3",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
            }
        ),
        (
            Allow(
                "changed_attribute",
                r"gateway-one:heatingCircuits:hc1:climate",
                name="hvac_modes",
                before=["heat", "auto"],
                after=["off", "heat", "auto"],
            ),
            # Its supported features (TURN_OFF) are in the X94.1 row below,
            # together with TURN_ON.
        ),
        "The climate of an iCom circuit without the mode off can switch it off.",
    ),
    # P10.4: an iCom gateway also knows the summer state "idle".
    GoldenException(
        "P10.4",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
                "icom_season_circuit",
            }
        ),
        (
            Allow(
                "changed_attribute",
                r"gateway-one:heatingCircuits:hc1:currentSuWiMode",
                name="options",
                before=["off", "forced", "cooling"],
                after=["off", "forced", "cooling", "idle"],
            ),
        ),
        "The summer/winter mode of an iCom circuit has the state idle.",
    ),
    # P10.6: circuit 1 runs on single room control and its zones are listed:
    # its climate is only shown and offers its current mode only.
    GoldenException(
        "P10.6",
        frozenset({"connectkey_zone_climate"}),
        (
            Allow(
                "changed_attribute",
                r"gateway-one:heatingCircuits:hc1:climate",
                name="hvac_modes",
                before=["heat", "auto"],
                after=["auto"],
            ),
        ),
        "A circuit on single room control with listed zones is only shown.",
    ),
    # P06.7: an iCom gateway reads the active program of each hot water
    # circuit once, also where the circuit does not list it (these fixtures
    # answer 404: no new entity). K30/K40 gateways do not ask.
    GoldenException(
        "P06.7",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
                "icom_readings",
            }
        ),
        (Allow("requests", r"/dhwCircuits/dhw[12]/activeSwitchProgram"),),
        "iCom reads the active hot water program of each circuit once.",
    ),
    # P09.1: the hot water fixture of a room controller is no room controller
    # in this harness; there its circuit 1 (mode comfort, comfort level
    # writable from 10 to 60 °C) gets the temperature control of the water
    # heater. On a room controller the water heater keeps none.
    GoldenException(
        "P09.1",
        frozenset({"rrc_dhw"}),
        (
            Allow(
                "changed_attribute",
                r"gateway-one:dhwCircuits:dhw1:water_heater",
                name="supported_features",
                before=0,
                after=1,
            ),
            Allow(
                "new_attribute",
                r"gateway-one:dhwCircuits:dhw1:water_heater",
                name="min_temp",
                after=10,
            ),
            Allow(
                "new_attribute",
                r"gateway-one:dhwCircuits:dhw1:water_heater",
                name="max_temp",
                after=60,
            ),
            Allow(
                "new_attribute",
                r"gateway-one:dhwCircuits:dhw1:water_heater",
                name="target_temp_step",
                after=1.0,
            ),
        ),
        "The water heater changes the active comfort level.",
    ),
    # X94.1: a climate that can be switched off can be switched on again
    # (TURN_ON, 256): 129 -> 385 on circuit 2 of the zone fixture. On the
    # iCom circuit without the mode off the features go from 1 to 385:
    # TURN_OFF (128) from P10.3 and TURN_ON from X94.1. The K40 circuit is in
    # the X94.3 row: TURN_ON and the boost preset (PRESET_MODE, 16) together,
    # 129 -> 401 (one difference, one row).
    GoldenException(
        "X94.1",
        frozenset({"connectkey_zone_climate"}),
        (
            Allow(
                "changed_attribute",
                r"gateway-one:heatingCircuits:hc2:climate",
                name="supported_features",
                before=129,
                after=385,
            ),
        ),
        "The climate can be switched on again as well as off.",
    ),
    GoldenException(
        "X94.1",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
            }
        ),
        (
            Allow(
                "changed_attribute",
                r"gateway-one:heatingCircuits:hc1:climate",
                name="supported_features",
                before=1,
                after=385,
            ),
        ),
        "The iCom climate can be switched off with 0 (P10.3) and on again.",
    ),
    # X94.2: a water heater that offers off and another operation can be
    # switched off and on (ON_OFF, 8): 2 -> 10.
    GoldenException(
        "X94.2",
        frozenset(
            {
                "k40_cloud",
                "k40_own_cloud",
                "k40_cloud_local",
                "connectkey_programs_ab",
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
                "rrc_ct200",
                "rrc_dhw",
            }
        ),
        (
            Allow(
                "changed_attribute",
                r"gateway-one:dhwCircuits:dhw\d+:water_heater",
                name="supported_features",
                before=2,
                after=10,
            ),
        ),
        "The water heater can be switched off and on again.",
    ),
    # X71: the water heater shows the number its control writes: circuit 1
    # (the temperature control of P09.1 on the comfort level, no reported
    # current setpoint) shows its comfort level 44 °C instead of no target.
    GoldenException(
        "X71",
        frozenset({"rrc_dhw"}),
        (
            Allow(
                "changed_attribute",
                r"gateway-one:dhwCircuits:dhw1:water_heater",
                name="temperature",
                before=None,
                after=44,
            ),
        ),
        "The water heater shows the level its temperature control writes.",
    ),
    # P08.5: only an entry hmN of activeModes names an active holiday; the
    # synthetic text of this fixture is unknown, and its holiday list (no
    # holiday) decides.
    GoldenException(
        "P08.5",
        frozenset({"connectkey_zone_climate"}),
        (
            Allow(
                "changed_state",
                r"gateway-one:holiday_active",
                before="on",
                after="off",
            ),
        ),
        "An unknown active holiday entry is no longer taken as on.",
    ),
    # P08.6 (U-18 a): a holiday sensor for each heating and hot water circuit
    # a holiday can apply to (with the HMI800 HP Light heating circuits only).
    GoldenException(
        "P08.6",
        frozenset(
            {
                "k40_own_cloud",
                "k40_cloud",
                "k40_cloud_local",
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
            }
        ),
        (
            Allow(
                "new_entity",
                r"gateway-one:(?:heatingCircuits|dhwCircuits):[^:]+:holiday_active",
                platform="binary_sensor",
            ),
        ),
        "Each circuit shows whether a holiday applies to it.",
    ),
    # P08.9 (U-18 a, U-19): with the HMI800 HP Light the heating circuit
    # offers no program selection and no comfort/eco level controls (the
    # readings stay), and a holiday changes its dates only: a free slot
    # without circuits now takes a new holiday too.
    GoldenException(
        "P08.9",
        frozenset({REMOVABLE_PLANT}),
        (
            *(
                Allow("removed_entity", pattern)
                for pattern in sorted(REMOVABLE_ENTITIES)
            ),
            Allow(
                "changed_attribute",
                r"gateway-one:holiday_periods",
                name="supported_features",
                before=4,
                after=5,
            ),
        ),
        "The HMI800 HP Light keeps program, levels and holiday settings.",
    ),
    # P09.2 (U-22 a): the K40 (60 to 2880 minutes) sets the extra hot water
    # duration in full hours; only the step changes, its limits stay.
    GoldenException(
        "P09.2",
        frozenset({"k40_own_cloud", "k40_cloud", "k40_cloud_local"}),
        (
            Allow(
                "changed_attribute",
                r"gateway-one:dhwCircuits:dhw1:chargeDuration:control",
                name="step",
                before=15,
                after=60,
            ),
        ),
        "Extra hot water is set in full hours.",
    ),
    # P09.2 (F-20): with the HMI800 HP Light the duration (15 to 2880
    # minutes) is set in full hours from the first full hour on.
    GoldenException(
        "P09.2",
        frozenset({"icom_gateway_hmi800_hp_light"}),
        (
            Allow(
                "changed_attribute",
                r"gateway-one:dhwCircuits:dhw1:chargeDuration:control",
                name="step",
                before=15,
                after=60,
            ),
            Allow(
                "changed_attribute",
                r"gateway-one:dhwCircuits:dhw1:chargeDuration:control",
                name="min",
                before=15,
                after=60,
            ),
        ),
        "The HMI800 HP Light sets extra hot water in full hours.",
    ),
    # P12.1: the valves read their calibration trigger; a writable one gets a
    # disabled button, its reading a disabled diagnostic mirror.
    GoldenException(
        "P12.1",
        frozenset({"rrc_device_settings"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:devices:device[2-9]:etrv:valveCalibration:control",
                platform="button",
            ),
            Allow(
                "new_entity",
                r"gateway-one:devices:device[2-9]:etrv:valveCalibration",
                platform="sensor",
            ),
            Allow("requests", r"/devices/device[2-9]/etrv/valveCalibration"),
        ),
        "Radiator thermostats can calibrate their valve.",
    ),
    # P12.2: a plug-in repeater reads its repeater function; the fixture's is
    # not writable, so its reading is shown as an enabled diagnostic sensor.
    GoldenException(
        "P12.2",
        frozenset({"rrc_device_settings"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:devices:device11:repeater:toggle",
                platform="sensor",
            ),
            Allow("requests", r"/devices/device11/repeater/toggle"),
            # Moved to another bulk request by the added read.
            Allow(
                "requests",
                r"/devices/device(?:2/etrv/openWindowDetection/sensitivity"
                r"|7/etrv/valveState|9/etrv/offset)",
            ),
        ),
        "Plug-in repeaters show their repeater function.",
    ),
    # P17.4: a softener reads its regeneration log as an optional path (the
    # fixture has none: 404, no entity).
    GoldenException(
        "P17.4",
        frozenset({"water_softener_readings"}),
        (Allow("requests", r"/swCircuits/sw1/regeneration/log"),),
        "A softener reads its regeneration log.",
    ),
    # P11.4: the variable tariff of an iCom gateway is read every hour; the
    # cycle one hour after the setup reads both paths.
    GoldenException(
        "P11.4",
        frozenset({"icom_tbso"}),
        (Allow("requests", r"/application/tbso/(?:enable|electricity/tariffID)"),),
        "The variable tariff of an iCom gateway is read every hour.",
    ),
    # P69.1 (#157): below a refused ``/heatSources/workingTime`` the cloud is
    # asked for the operating times of heating and auxiliary heater first
    # (the fixtures have none: 403 or 404, no entity).
    GoldenException(
        "P69.1",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
            }
        ),
        (
            Allow(
                "requests",
                r"/heatSources/workingTime/(?:centralHeating|secondBurner)",
            ),
        ),
        "The cloud is asked first for the operating times an iCom gateway "
        "may answer only locally.",
    ),
    # P11.6: the settings of the variable tariff of a K30/K40 that the fixture
    # reports as writable become controls, all created disabled: the three
    # heating setpoints and the four switches (the tariff has no list).
    GoldenException(
        "P11.6",
        frozenset({"connectkey_variable_tariff"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:system:variableTariff:ch:"
                r"(?:mid|low|high)PriceSetpoint:control",
                platform="number",
            ),
            Allow(
                "new_entity",
                r"gateway-one:system:variableTariff:"
                r"(?:ch:optimization|dhw:(?:optimization|highPriceEnable|lowPriceEnable))"
                r":control",
                platform="switch",
            ),
        ),
        "The writable variable tariff settings become disabled controls.",
    ),
    # P14.5 (with the shared base U1 of P14): a room controller reads the
    # settings of its energy view once per discovery after every other path,
    # also when /energy does not name them; these fixtures have none of them
    # (each answers 500 once). The energy history below /energy is never
    # read. The batch of these probes carries one path read before (SYSTEM-12,
    # the first single value of the plant), which is read once more.
    *(
        GoldenException(
            "P14.5",
            plants,
            (Allow("requests", ENERGY_SETTINGS), Allow("requests", sentinel)),
            "The settings of the energy view are read on a room controller.",
        )
        for plants, sentinel in (
            (
                frozenset({"rrc_ct200", "rrc_device_settings", "rrc_zone_climate"}),
                r"/gateway/productType",
            ),
            (frozenset({"rrc_tc100"}), r"/zones/zn1/name"),
            (frozenset({"rrc_zones_programs"}), r"/zones/zn2/clockProgram"),
        )
    ),
    # P19.4: a wallbox asks the Wi-Fi and LAN state of its gateway once after
    # setup. These fixtures do not answer them, so no entity is created.
    GoldenException(
        "P19.4",
        frozenset({"wallbox_cp0", "wallbox_cp0_control"}),
        (Allow("requests", r"/gateway/(?:wifi|eth0)/state"),),
        "A wallbox reads the connection state of its gateway once.",
    ),
    # L-29: further fields of the wallbox objects become disabled entities.
    GoldenException(
        "L-29",
        frozenset({"wallbox_cp0", "wallbox_cp0_control"}),
        (Allow("new_entity", r"gateway-one:wallbox:cp0:(?:charge_permission|light)"),),
        "The further fields the wallbox sends become disabled entities.",
    ),
    # R-24: the serial number of the wallbox, a disabled diagnostic entity.
    GoldenException(
        "R-24",
        frozenset({"wallbox_cp0", "wallbox_cp0_control"}),
        (Allow("new_entity", r"gateway-one:wallbox:cp0:serial_number"),),
        "The serial number of the wallbox is a disabled diagnostic entity.",
    ),
    # L-31: the solar surplus derived from the charging state.
    GoldenException(
        "L-31",
        frozenset({"wallbox_cp0", "wallbox_cp0_control"}),
        (Allow("new_entity", r"gateway-one:wallbox:cp0:solar_surplus"),),
        "The solar surplus is derived from the charging state.",
    ),
    # S-38: a telemetry without a limiting source shows "none".
    GoldenException(
        "S-38",
        frozenset({"wallbox_cp0"}),
        (Allow("new_entity", r"gateway-one:wallbox:cp0:limiter"),),
        "A missing limiting source reads as none.",
    ),
    # L-30: the brand of the gateway is asked once like its connection state;
    # these fixtures do not answer it, so no entity is created.
    GoldenException(
        "L-30",
        frozenset({"wallbox_cp0", "wallbox_cp0_control"}),
        (Allow("requests", r"/gateway/brand"),),
        "A wallbox reads the brand of its gateway once.",
    ),
    # P21.5: a purifier that declares its filter reset flag writable gets the
    # filter reset button, created disabled.
    GoldenException(
        "P21.5",
        frozenset({"bacon_purifier_air_1001i", "bacon_purifier_air_6001i"}),
        (
            Allow(
                "new_entity",
                r"bacon:[0-9a-f]{64}:purifier_filter_reset",
                platform="button",
            ),
        ),
        "The filter reset of an air purifier is a disabled button.",
    ),
    # P21.4: an air conditioner of the additional cloud gets its live values
    # from the history service as disabled sensors.
    GoldenException(
        "P21.4",
        frozenset({"bacon_rac_ac_186i3", "bacon_rac_cl_7000i"}),
        (
            Allow(
                "new_entity",
                r"bacon:[0-9a-f]{64}:rac_live_"
                r"(?:power|outdoor_temperature|compressor_frequency)",
                platform="sensor",
            ),
        ),
        "The live values of an air conditioner are disabled sensors.",
    ),
    # P16e: the controls of heating circuits and hot water circuits (and the
    # other controls named with a colon) and the signals of heating circuit 1
    # are named like every other entity of their group: "Heating circuit 1 -
    # Boost duration" instead of "HC 1: Boost duration", "Heating circuit 1 -
    # Supply setpoint (signal)" instead of "System - Supply setpoint HC1
    # (signal)". Only the name and the friendly name change; the entity ID
    # follows the name since X114 (its own exceptions below).
    *(
        GoldenException("P16e", plants, allows, "Names like every other entity.")
        for plants, allows in (
            (
                frozenset({"connectkey_cooling_programs", "rrc_absence"}),
                (P16E_CONTROL_NAME,),
            ),
            (
                frozenset(
                    {
                        "connectkey_programs_ab",
                        "connectkey_zone_climate",
                        "icom_gateway",
                        "icom_gateway_circuit_code_16",
                        "icom_gateway_hmi800_hp_light",
                        "icom_season_circuit",
                        "icom_temperature_levels",
                        "k40_cloud",
                        "k40_own_cloud",
                        "rrc_ct200",
                        # rrc_circuit: its only renamed control, the
                        # summer/winter threshold, is named in Z3-F2.
                        "rrc_dhw",
                    }
                ),
                (P16E_CONTROL_NAME, P16E_CONTROL_FRIENDLY),
            ),
            (
                frozenset({"k40_local_view"}),
                (P16E_SIGNAL_NAME, P16E_SIGNAL_FRIENDLY),
            ),
            (
                frozenset({"k40_cloud_local"}),
                (
                    P16E_CONTROL_NAME,
                    P16E_CONTROL_FRIENDLY,
                    P16E_SIGNAL_NAME,
                    P16E_SIGNAL_FRIENDLY,
                ),
            ),
        )
    ),
    # K-S21: heating and hot water each report the tariff optimisation and
    # its status; their readings say which (only the name; the entity ID
    # stays), the optimisation as the state of its switch (K-E3).
    GoldenException(
        "K-S21",
        frozenset({"connectkey_variable_tariff"}),
        tuple(
            Allow(
                "changed_entity",
                re.escape(f"gateway-one:system:variableTariff:{circuit}:{leaf}"),
                "original_name",
                f"System{_DASH}{before}",
                f"System{_DASH}{after}",
                platform="sensor",
            )
            for circuit, leaf, before, after in (
                (
                    "ch",
                    "optimization",
                    "Tariff optimization",
                    "Tariff optimization heating (state)",
                ),
                (
                    "dhw",
                    "optimization",
                    "Tariff optimization",
                    "Tariff optimization hot water (state)",
                ),
                ("ch", "status", "Status", "Tariff status heating"),
                ("dhw", "status", "Status", "Tariff status hot water"),
            )
        ),
        "Heating and hot water tell their tariff readings apart.",
    ),
    # Z2-F8 (question 8): a new installation gives the hot water tariff
    # readings the entity IDs of their own names instead of the heating
    # reading's with "_2" (an update moves an "_2" Home Assistant gave).
    GoldenException(
        "Z2-F8",
        frozenset({"connectkey_variable_tariff"}),
        tuple(
            Allow(
                "changed_entity",
                re.escape(f"gateway-one:system:variableTariff:dhw:{leaf}"),
                "entity_id",
                f"sensor.heating_system_{before}_2",
                f"sensor.heating_system_{after}",
                platform="sensor",
            )
            for leaf, before, after in (
                (
                    "optimization",
                    "tariff_optimization",
                    "tariff_optimization_hot_water",
                ),
                ("status", "status", "tariff_status_hot_water"),
            )
        ),
        "The hot water tariff readings have entity IDs of their own.",
    ),
    # Z2-F5 (question 5): the reading of a child lock shows on or off instead
    # of the raw "true"/"false" (its translation key; the entity ID stays).
    GoldenException(
        "Z2-F5",
        frozenset({"rrc_ct200", "rrc_device_settings"}),
        (
            Allow(
                "changed_entity",
                r"gateway-one:devices:device\d+:(?:etrv|wth|thermostat)"
                r":childLock:enabled",
                "translation_key",
                None,
                "on_off_state",
                platform="sensor",
            ),
        ),
        "A child lock reads on or off.",
    ),
    # Z3-F1: the delete marker of each holiday slot shows on or off instead
    # of the raw "true"/"false" and is named with the number of its slot, so
    # each gets an entity ID of its own instead of the first one's with "_2"
    # (an update moves the entity IDs Home Assistant gave).
    GoldenException(
        "Z3-F1",
        frozenset({"holidays_legacy"}),
        tuple(
            Allow(
                "changed_entity",
                re.escape(f"gateway-one:system:holidayModes:hm{slot}:delete"),
                name,
                before,
                after,
                platform="sensor",
            )
            for slot, given in ((2, ""), (4, "_2"))
            for name, before, after in (
                (
                    "entity_id",
                    f"sensor.heating_system_delete{given}",
                    f"sensor.heating_system_holiday_{slot}_delete",
                ),
                (
                    "original_name",
                    f"System{_DASH}Delete",
                    f"System{_DASH}Holiday {slot}{_DASH}Delete",
                ),
                ("translation_key", None, "on_off_state"),
            )
        ),
        "Each holiday slot's delete marker reads on or off and has an entity "
        "ID of its own.",
    ),
    # Z4-H1: the other readings of each holiday slot (heating mode, hot water
    # mode, constant temperature) are named with the number of their slot, so
    # each gets an entity ID of its own instead of the first one's with "_2"
    # ... (an update moves the entity IDs Home Assistant gave).
    *(
        GoldenException(
            "Z4-H1",
            frozenset(plants),
            tuple(
                Allow(
                    "changed_entity",
                    re.escape(f"gateway-one:system:holidayModes:hm{slot}:{leaf}"),
                    name,
                    before,
                    after,
                    platform="sensor",
                )
                for slot, given in slots
                for leaf, old, new, old_name, new_name in fields
                for name, before, after in (
                    (
                        "entity_id",
                        f"sensor.{device}_system_{old}{given}",
                        f"sensor.{device}_system_holiday_{slot}_{new}",
                    ),
                    (
                        "original_name",
                        f"System{_DASH}{old_name}",
                        f"System{_DASH}Holiday {slot}{_DASH}{new_name}",
                    ),
                )
            ),
            "Each holiday slot's readings have entity IDs of their own.",
        )
        for plants, device, slots, fields in (
            (
                {"holidays_legacy"},
                "heating",
                ((2, ""), (4, "_2")),
                Z4_H1_FIELDS,
            ),
            (
                {
                    "icom_gateway",
                    "icom_gateway_circuit_code_16",
                    "icom_gateway_hmi800_hp_light",
                },
                "icom",
                ((1, ""), (2, "_2"), (3, "_3"), (4, "_4"), (5, "_5")),
                Z4_H1_FIELDS[:2],
            ),
        )
    ),
    # Z4-P2: an iCom slot whose delete resource the gateway answered with
    # HTTP 403 or 404 when it was discovered can be deleted all the same, so
    # the holiday calendar of these plants also offers deleting (5 -> 7). The
    # HMI800 HP Light keeps deleting bound to a delete resource.
    GoldenException(
        "Z4-P2",
        frozenset({"icom_gateway", "icom_gateway_circuit_code_16"}),
        (
            Allow(
                "changed_attribute",
                r"gateway-one:holiday_periods",
                name="supported_features",
                before=5,
                after=7,
                platform="calendar",
            ),
        ),
        "An iCom holiday without a delete resource can be deleted.",
    ),
    # K-E3: a reading next to a control of the same value on the same device
    # gets "(state)" after its name; only the name and the friendly name
    # change, the entity ID stays (state_twins).
    *(
        GoldenException(
            "K-E3",
            frozenset({plant}),
            (
                Allow(
                    "changed_entity",
                    pattern,
                    "original_name",
                    _plain_name,
                    _state_name,
                    platform="sensor",
                    pair=_with_state,
                ),
                *(
                    (
                        Allow(
                            "changed_attribute",
                            pattern,
                            "friendly_name",
                            _plain_name,
                            _state_name,
                            platform="sensor",
                            pair=_with_state,
                        ),
                    )
                    if friendly
                    else ()
                ),
            ),
            "A reading next to its control is named as its state.",
        )
        for plant, pattern, friendly in _k_e3_rows()
    ),
    # Z2-F6: a zone control that shows and changes a value is named like the
    # value, not "Set ..." or "Select ..."; only the name and the friendly
    # name change, the entity ID stays.
    GoldenException(
        "Z2-F6",
        frozenset(
            {
                "connectkey_zone_climate",
                "connectkey_zone_controls",
                "rrc_ct200",
                "rrc_tc100",
                "rrc_zone_climate",
                "rrc_zones_programs",
            }
        ),
        tuple(
            Allow(kind, Z2_F6_CONTROLS, name, _z2_f6_before, _z2_f6_after, pair=_z2_f6)
            for kind, name in (
                ("changed_entity", "original_name"),
                ("changed_attribute", "friendly_name"),
            )
        ),
        "A control of a value is named like the value.",
    ),
    # Z3-F2: the summer/winter threshold holds a value and is named like it
    # ("Heating limit outdoor temperature"), not as a command; only the name
    # and the friendly name change, the entity ID stays.
    GoldenException(
        "Z3-F2",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
                "icom_season_circuit",
                "rrc_circuit",
            }
        ),
        (
            *(
                Allow(
                    kind,
                    Z3_F2_CONTROL,
                    name,
                    _z3_f2_before,
                    _z3_f2_after,
                    platform="number",
                    pair=_z3_f2_control,
                )
                for kind, name in (
                    ("changed_entity", "original_name"),
                    ("changed_attribute", "friendly_name"),
                )
            ),
            Allow(
                "changed_entity",
                Z3_F2_READING,
                "original_name",
                _z3_f2_before,
                _z3_f2_after,
                platform="sensor",
                pair=_z3_f2_reading,
            ),
        ),
        "An outdoor temperature threshold is named like its value.",
    ),
    # X97: the total water use of a softener of the additional cloud has the
    # state class total, so it can be chosen as water in the Energy dashboard.
    GoldenException(
        "X97",
        frozenset({"bacon_softener_aq_4000i", "bacon_softener_we_800i"}),
        (
            Allow(
                "new_attribute",
                r"bacon:[0-9a-f]{64}:softener_total_water_consumption",
                name="state_class",
                after="total",
                platform="sensor",
            ),
        ),
        "The total water use of a softener has the state class total.",
    ),
    # X97.d: a device of the additional cloud names the appliance type it
    # reports as its model (it had none), never the user's title.
    GoldenException(
        "X97.d",
        frozenset(
            {
                "bacon_dhw_midea",
                "bacon_dhw_rwh",
                "bacon_dry_dry_4000i",
                "bacon_dry_dry_8000i",
                "bacon_purifier_air_1001i",
                "bacon_purifier_air_6001i",
                "bacon_rac_ac_186i3",
                "bacon_rac_cl_7000i",
                "bacon_softener_aq_4000i",
                "bacon_softener_we_800i",
            }
        ),
        (
            Allow(
                "changed_device",
                r"bosch_buderus_heating:bacon:[0-9a-f]{64}",
                name="model",
                before=None,
                after=lambda model: isinstance(model, str) and 0 < len(model) <= 80,
            ),
        ),
        "A device of the additional cloud names its appliance type as model.",
    ),
    # X20.2: one event per finished hot water charge of the heat pump, with
    # its heat, electricity and COP from the hot water counters (calculated).
    GoldenException(
        "X20.2",
        frozenset({"k40_own_cloud", "k40_cloud", "k40_cloud_local", "k40_local_view"}),
        (
            Allow(
                "new_entity",
                r"(?:gateway-one|000123):dhwCircuits:calculated_dhw_charge",
                platform="event",
            ),
        ),
        "A heat pump with hot water counters reports each hot water charge.",
    ),
    # X75 (decision A): the local plant view of a K40 set up with the local
    # access only has no cloud count; its counters start from the first local
    # reading instead of staying unavailable, and the values calculated from
    # them follow.
    GoldenException(
        "X75",
        frozenset({"k40_local_view"}),
        (
            Allow(
                "changed_state",
                X75_COUNTERS,
                before="unavailable",
                after=_x75_number,
                platform="sensor",
            ),
            Allow(
                "changed_state",
                X75_FACTOR,
                before="unknown",
                after=_x75_number,
                platform="sensor",
            ),
            Allow(
                "new_attribute",
                X75_COUNTERS,
                name="source",
                after="local",
                platform="sensor",
            ),
            *(
                Allow("new_attribute", X75_SUMS, name=name, platform="sensor")
                for name in ("calculation", "value_source")
            ),
            *(
                Allow("new_attribute", X75_FACTOR, name=name, platform="sensor")
                for name in (
                    "derived_from",
                    "electricity_kwh",
                    "electricity_source",
                    "heat_kwh",
                    "heat_source",
                )
            ),
            *(
                Allow("new_attribute", X75_RUN_TIME, name=name, platform="sensor")
                for name in ("derived_from", "operating_hours", "starts")
            ),
        ),
        "Counters of a system set up with the local access only start locally.",
    ),
    # X41: the compressor status of the cloud-and-local K40 follows the local
    # refrigerant circuit status like a paired reading: its optional "(cloud)"
    # and "(local)" entities, the source attribute, and one more state write in
    # the cycle, where the local reading changes (like the refrigerant circuit
    # status entity itself).
    GoldenException(
        "X41",
        frozenset({"k40_cloud_local"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:heatSources:compressor:status:source_(?:cloud|local)",
                platform="sensor",
            ),
            Allow(
                "new_attribute",
                r"gateway-one:heatSources:compressor:status",
                name="source",
                after=lambda source: source in ("cloud", "local"),
                platform="sensor",
            ),
            Allow(
                "changed_writes",
                r"gateway-one:heatSources:compressor:status",
                name="cycle",
                before=1,
                after=2,
                platform="sensor",
            ),
        ),
        "The compressor status falls back to the local refrigerant circuit status.",
    ),
    # X96: a new radio device of a room controller is named after the name of
    # its entry in the device list instead of its type and list ID; its
    # generated entity IDs and the names shown follow. An existing device
    # keeps its name, so nothing changes for an existing installation.
    GoldenException(
        "X96.f",
        frozenset({"rrc_ct200", "rrc_device_settings"}),
        (
            Allow(
                "changed_device",
                r"bosch_buderus_heating:gateway-one:devices:device\d+",
                name="name",
                before=_x96_type_name,
                after=_x96_list_name,
                pair=lambda before, after: _x96_renamed(before, after, slug=False),
            ),
            Allow(
                "changed_entity",
                r"gateway-one:devices:device\d+:.+",
                name="entity_id",
                before=lambda value: isinstance(value, str),
                after=lambda value: isinstance(value, str),
                pair=lambda before, after: _x96_renamed(before, after, slug=True),
            ),
            Allow(
                "changed_attribute",
                r"gateway-one:devices:device\d+:.+",
                name="friendly_name",
                before=lambda value: isinstance(value, str),
                after=lambda value: isinstance(value, str),
                pair=lambda before, after: _x96_renamed(before, after, slug=False),
            ),
        ),
        "A new radio device is named after its entry in the device list.",
    ),
    # X96: the CT200 fixture keeps the settings of its room thermostat and its
    # underfloor heating actuator below wth and bwth, the subfolders these
    # device types use (before: etrv, which the code never reads for them).
    # Their child lock and offset are now found and read in the cycle.
    GoldenException(
        "X96.g",
        frozenset({"rrc_ct200"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:devices:device(?:9:bwth|10:wth)"
                r":(?:offset|childLock:enabled)(?::control)?",
            ),
            # The four new reads join the slow batch of the device leaves, so
            # the valve leaves of the other devices move to the next batch.
            Allow(
                "requests",
                r"/devices/device(?:9/bwth|10/wth)/(?:offset|childLock/enabled)"
                r"|/devices/device[2-8]/etrv/[A-Za-z]+(?:/[A-Za-z]+)?",
            ),
        ),
        "The fixture's room thermostat and actuator use their own subfolders.",
    ),
    # X96: a zone with a low battery or a communication warning goes on
    # heating; its action comes from the setpoint against the room
    # temperature (zone 4: 21.0 above 20.5, zone 5: 20.0 below 20.5).
    GoldenException(
        "X96.i",
        frozenset({"rrc_zone_climate"}),
        (
            Allow(
                "new_attribute",
                r"gateway-one:zones:zn4:climate",
                name="hvac_action",
                after="heating",
                platform="climate",
            ),
            Allow(
                "new_attribute",
                r"gateway-one:zones:zn5:climate",
                name="hvac_action",
                after="idle",
                platform="climate",
            ),
        ),
        "A zone with a warning shows whether it heats.",
    ),
    # X94.3 (P04-F1, decision A): the boost of the K40 circuit as the preset
    # "boost" of its climate, written like the boost switch. The supported
    # features go from 129 to 401: TURN_ON (256, X94.1) and PRESET_MODE (16).
    GoldenException(
        "X94.3",
        frozenset({"k40_cloud", "k40_own_cloud", "k40_cloud_local"}),
        (
            Allow(
                "changed_attribute",
                r"gateway-one:heatingCircuits:hc1:climate",
                name="supported_features",
                before=129,
                after=401,
            ),
            Allow(
                "new_attribute",
                r"gateway-one:heatingCircuits:hc1:climate",
                name="preset_modes",
                after=["none", "boost"],
                platform="climate",
            ),
            Allow(
                "new_attribute",
                r"gateway-one:heatingCircuits:hc1:climate",
                name="preset_mode",
                after="none",
                platform="climate",
            ),
        ),
        "The climate switches the boost of the circuit as a preset.",
    ),
    # X67: the everyday controls are enabled by default. On the K40 these are
    # the boost switch and the boost duration of its heating circuit (the
    # boost temperature is offered only without a heat pump).
    GoldenException(
        "X67",
        frozenset({"k40_cloud", "k40_own_cloud"}),
        _x67_enabled(r"gateway-one:heatingCircuits:hc1:boost(?:Mode|Duration):control"),
        "The boost of the heating circuit is enabled by default.",
    ),
    GoldenException(
        "X67",
        frozenset({"k40_cloud_local"}),
        _x67_enabled(
            r"gateway-one:heatingCircuits:hc1:boost(?:Mode|Duration):control", cycle=2
        ),
        "The boost of the heating circuit is enabled by default.",
    ),
    GoldenException(
        "X67",
        frozenset({"connectkey_cooling_programs"}),
        _x67_enabled(
            r"gateway-one:heatingCircuits:hc1:cooling:temperatureLevels:on:control"
        ),
        "The cooling level of the circuit is enabled by default.",
    ),
    GoldenException(
        "X67",
        frozenset({"rrc_absence"}),
        _x67_enabled(
            r"gateway-one:heatingCircuits:hc1:boost(?:Duration|Temperature):control"
        ),
        "The boost settings of the heating circuit are enabled by default.",
    ),
    GoldenException(
        "X67",
        frozenset({"pointt_air_conditioner"}),
        _x67_enabled(
            r"gateway-one:airConditioning:(?:airPurificationMode|fullPowerMode"
            r"|setbackMode|sleepMode|quickAirFlows|timers:(?:on|off)"
            r"|switchPrograms:(?:enabled|activeProgram|temporarySetting:enabled))"
        ),
        "The functions, timers and schedule of the air conditioner are enabled.",
    ),
    GoldenException(
        "X67",
        frozenset({"rrc_ct200"}),
        _x67_enabled(
            r"gateway-one:(?:devices:device[1-8]:(?:thermostat|etrv):childLock"
            r":enabled|system:autoAway:enabled):control"
        ),
        "The child locks and the automatic absence are enabled by default.",
    ),
    GoldenException(
        "X67",
        frozenset({"rrc_device_settings"}),
        _x67_enabled(
            r"gateway-one:devices:device(?:[1-9]|10):(?:thermostat|etrv|wth)"
            r":childLock:enabled:control"
        ),
        "The child locks of the radio devices are enabled by default.",
    ),
    GoldenException(
        "X67",
        frozenset({"rrc_zone_climate"}),
        _x67_enabled(
            r"gateway-one:system:openWindowDetection:(?:enabled|duration):control"
        ),
        "The open window detection of the system is enabled by default.",
    ),
    GoldenException(
        "X67",
        frozenset({"wallbox_cp0"}),
        _x67_enabled(
            r"gateway-one:wallbox:cp0:(?:start_charging|pause_charging"
            r"|charging_current_limit)"
        ),
        "Starting, pausing and the charging current are enabled by default.",
    ),
    GoldenException(
        "X67",
        frozenset({"wallbox_cp0_control"}),
        _x67_enabled(
            r"gateway-one:wallbox:cp0:(?:start_charging|pause_charging"
            r"|charging_current_limit|boost)"
        ),
        "The charging controls of the wallbox are enabled by default.",
    ),
    # P19.1: the electric power of the auxiliary heater and the fallback
    # operation of a hybrid system, whose directories the cloud does not
    # list, are read once per discovery after every other path, in a batch
    # of their own (these fixtures answer 404, so nothing else changes).
    GoldenException(
        "P19.1",
        frozenset(
            {
                "connectkey_readings",
                "connectkey_zone_climate",
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
                "k40_cloud",
                "k40_cloud_local",
                "k40_own_cloud",
                "rrc_ct200",
                "rrc_system",
                "wddw2_readings",
            }
        ),
        (
            Allow(
                "requests",
                r"/heatSources/(?:eHeater/powerElecActual|fallbackOperation/status)",
            ),
        ),
        "Two readings in directories the cloud does not list are read directly.",
    ),
    # P19b.3 (P19-F3): the humidity sync of the cooling is a known child of a
    # heating circuit; the iCom fixtures refuse the cooling directory of
    # circuit 1, so it is read directly once in the discovery (404 there,
    # nothing else changes).
    GoldenException(
        "P19b.3",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
            }
        ),
        (Allow("requests", r"/heatingCircuits/hc1/cooling/humiditySync"),),
        "The humidity sync below a refused cooling directory is read directly.",
    ),
    # P90.1: the heating curve points and the room influence of a circuit
    # that the gateway reports writable with limits are numbers; their
    # readings stay and say "(state)", the entity IDs stay. The RRC circuit
    # fixture is not recognised as a room controller in this harness, so its
    # circuits get the generic numbers too.
    GoldenException(
        "P90.1",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
                "rrc_circuit",
            }
        ),
        (
            # Their readings say "(state)" behind the name GA96.Q7 gives them.
            Allow("new_entity", P90_CURVE + ":control", platform="number"),
        ),
        "The heating curve and the room influence of a circuit are settings.",
    ),
    # P90.5: the control type of a circuit the gateway reports writable with
    # a list is a selection, disabled by default; its reading says "(state)".
    GoldenException(
        "P90.5",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
                "icom_season_circuit",
                "icom_temperature_levels",
                "k40_cloud",
                "k40_cloud_local",
                "k40_own_cloud",
            }
        ),
        (
            Allow("new_entity", P90_CONTROL_TYPE + ":control", platform="select"),
            Allow(
                "changed_entity",
                P90_CONTROL_TYPE,
                "original_name",
                _p90_before,
                _p90_after,
                platform="sensor",
                pair=_p90_state_twin,
            ),
        ),
        "The control type of a circuit is a disabled selection.",
    ),
    # P9 (F-06, L-36): every water heater, air purifier, air conditioner and
    # water softener of the additional cloud gets the fault binary sensor.
    GoldenException(
        "F-06",
        frozenset(
            {
                "bacon_dhw_midea",
                "bacon_dhw_rwh",
                "bacon_purifier_air_1001i",
                "bacon_purifier_air_6001i",
                "bacon_rac_ac_186i3",
                "bacon_rac_cl_7000i",
                "bacon_softener_aq_4000i",
                "bacon_softener_we_800i",
            }
        ),
        (Allow("new_entity", r"bacon:[0-9a-f]{64}:fault", platform="binary_sensor"),),
        "A reported fault of an additional-cloud device is shown with its codes.",
    ),
    # P9 (R-26, R-27): the softeners of the additional cloud get their
    # controls where the field is writable, and regenerationEnabled is the
    # running regeneration; the raw sensor keeps its unique ID, stays disabled
    # and is renamed (a new installation gets the entity ID of the new name).
    GoldenException(
        "R-27",
        frozenset({"bacon_softener_aq_4000i", "bacon_softener_we_800i"}),
        (
            Allow(
                "new_entity",
                r"bacon:[0-9a-f]{64}:softener_regeneration_enabled",
                platform="binary_sensor",
            ),
            Allow(
                "new_entity",
                r"bacon:[0-9a-f]{64}:softener_forced_regeneration",
                platform="button",
            ),
            Allow(
                "new_entity",
                r"bacon:[0-9a-f]{64}:softener_(?:salt_alarm_threshold"
                r"|scheduled_regeneration)",
                platform="number",
            ),
            Allow(
                "new_entity",
                r"bacon:[0-9a-f]{64}:softener_holiday_mode",
                platform="switch",
            ),
            Allow(
                "changed_entity",
                r"bacon:[0-9a-f]{64}:softener_regeneration_enabled",
                "entity_id",
                lambda value: value.endswith("_regeneration_raw_value"),
                lambda value: value.endswith("_regeneration_active_raw_value"),
                platform="sensor",
            ),
            Allow(
                "changed_entity",
                r"bacon:[0-9a-f]{64}:softener_regeneration_enabled",
                "original_name",
                "Regeneration (raw value)",
                "Regeneration active (raw value)",
                platform="sensor",
            ),
        ),
        "The softener controls and whether a regeneration runs.",
    ),
    # P9 (R-26, K-E3): the reading of holiday mode and of the salt alert
    # threshold next to their new controls say "(state)"; unique IDs and
    # entity IDs stay.
    GoldenException(
        "R-26",
        frozenset({"bacon_softener_aq_4000i", "bacon_softener_we_800i"}),
        (
            Allow(
                "changed_entity",
                r"bacon:[0-9a-f]{64}:softener_holiday",
                "original_name",
                "Holiday mode",
                "Holiday mode (state)",
                platform="binary_sensor",
            ),
            Allow(
                "changed_entity",
                r"bacon:[0-9a-f]{64}:softener_salt_alarm_level",
                "original_name",
                "Salt alert threshold",
                "Salt alert threshold (state)",
                platform="sensor",
            ),
            Allow(
                "changed_attribute",
                r"bacon:[0-9a-f]{64}:softener_holiday",
                "friendly_name",
                lambda value: value.endswith(" Holiday mode"),
                lambda value: value.endswith(" Holiday mode (state)"),
                platform="binary_sensor",
            ),
            Allow(
                "changed_attribute",
                r"bacon:[0-9a-f]{64}:softener_salt_alarm_level",
                "friendly_name",
                lambda value: value.endswith(" Salt alert threshold"),
                lambda value: value.endswith(" Salt alert threshold (state)"),
                platform="sensor",
            ),
        ),
        "A softener reading next to its control says (state).",
    ),
    # P9 (L-38): a dehumidifier that declares its laundry end writable shows
    # it and sets it in minutes from now.
    GoldenException(
        "L-38",
        frozenset({"bacon_dry_dry_4000i", "bacon_dry_dry_8000i"}),
        (
            Allow(
                "new_entity",
                r"bacon:[0-9a-f]{64}:dry_laundry_end_in",
                platform="number",
            ),
            Allow(
                "new_entity", r"bacon:[0-9a-f]{64}:dry_laundry_end", platform="sensor"
            ),
        ),
        "The laundry end of a dehumidifier is shown and can be set.",
    ),
    # P9 (B-08): the part number the cloud keeps for the gateway, a disabled
    # diagnostic read once (not on the local plant view without the cloud).
    GoldenException(
        "B-08",
        frozenset(
            {
                "connectkey_cooling_programs",
                "connectkey_programs_ab",
                "connectkey_programs_absolute",
                "connectkey_readings",
                "connectkey_variable_tariff",
                "connectkey_ventilation_program",
                "connectkey_zone_climate",
                "connectkey_zone_controls",
                "connectkey_zone_programs",
                "holidays_legacy",
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
                "icom_readings",
                "icom_season_circuit",
                "icom_tbso",
                "icom_temperature_levels",
                "k40_cloud",
                "k40_cloud_local",
                "k40_own_cloud",
                "rrc_absence",
                "rrc_circuit",
                "rrc_ct200",
                "rrc_device_settings",
                "rrc_dhw",
                "rrc_dhw_week_program",
                "rrc_extras",
                "rrc_readings",
                "rrc_system",
                "rrc_tc100",
                "rrc_zone_climate",
                "rrc_zones_programs",
                "water_softener_readings",
                "wddw2_readings",
                "wddw2_switch_program",
            }
        ),
        (Allow("new_entity", r"gateway-one:gateway_part_number", platform="sensor"),),
        "The part number of the gateway is a disabled diagnostic.",
    ),
    # P9 (L-27): the registered and the most radio room devices of each entry
    # of the inclusion list (disabled diagnostics, named after the device kinds).
    GoldenException(
        "L-27",
        frozenset({"k40_cloud", "k40_cloud_local", "k40_own_cloud"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:devices:inclusionWhitelist"
                r":(?:iufh_240v_iufh_24v|smartplug_repeater)"
                r":(?:actualDevices|maxSupportedDevices)",
                platform="sensor",
            ),
        ),
        "The radio room devices of the zone controller are disabled diagnostics.",
    ),
)

# X114: since 0.9.3-beta.8 each entity ID is the one of the current name of
# its entity. Up to 0.9.3-beta.7 a renamed control or reading kept the
# entity ID of its earlier name, also on a new installation (KeptObjectId);
# an existing installation gets the new entity IDs once at its next start
# (``entity_id_names``). Only the entity IDs of the entities listed per plant
# in ``fixtures/x114-entity-ids.json`` change, from the recorded one to the
# listed one; the reason of each plant follows from what its entities are.
X114_ENTITY_IDS: dict[str, list[list[str]]] = json.loads(
    (Path(__file__).parent / "fixtures" / "x114-entity-ids.json").read_text(
        encoding="utf-8"
    )
)["plants"]
_X114_KINDS: tuple[tuple[str, str], ...] = (
    (r"[^:]+:zones:zone\d+:.+", "zone controls named like their value"),
    (r"[^:]+:zones:zn\d+:.+", "room controller zone controls named like their value"),
    (
        r"[^:]+:.*(?:suWiThreshold|outdoorThreshold).*",
        "outdoor temperature thresholds named like their value",
    ),
    (r"[^:]+:system:variableTariff:.+", "tariff readings that say heating"),
    (r"[^:]+:local_only:signals:.+", "signals of heating circuit 1 in its group"),
    (
        r"[^:]+:(?:heatingCircuits|dhwCircuits):.+",
        "circuit controls named like the other entities of their circuit",
    ),
)


def _x114_why(rows: list[list[str]]) -> str:
    """The reason of one plant: the kinds of its entities (each must be one)."""
    kinds = dict.fromkeys(
        next(text for pattern, text in _X114_KINDS if re.fullmatch(pattern, row[1]))
        for row in rows
    )
    return "Entity IDs of the current names: " + ", ".join(kinds) + "."


NAMED_EXCEPTIONS += tuple(
    GoldenException(
        "X114",
        frozenset({plant}),
        tuple(
            Allow(
                "changed_entity",
                re.escape(unique_id),
                "entity_id",
                before,
                after,
                platform=platform,
            )
            for platform, unique_id, before, after in rows
        ),
        _x114_why(rows),
    )
    for plant, rows in sorted(X114_ENTITY_IDS.items())
)

# P98 (#166): the supply temperature setpoint of an iCom heating circuit, an
# unnamed, disabled reading before, has its name and is enabled by default.
P98_SETPOINT = r"gateway-one:heatingCircuits:hc1:supplyTemperatureSetpoint"
NAMED_EXCEPTIONS += (
    GoldenException(
        "P98",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
                "rrc_circuit",
            }
        ),
        (
            Allow(
                "changed_entity",
                P98_SETPOINT,
                "original_name",
                f"Heating circuit 1{_DASH}Supply Temperature Setpoint",
                f"Heating circuit 1{_DASH}Supply temperature setpoint",
                platform="sensor",
            ),
            *_x67_enabled(P98_SETPOINT),
        ),
        "The supply temperature setpoint of a circuit is named and enabled.",
    ),
)


# GA96 (Q7): readings the cloud offered without a name have the names of the
# app now; a new installation gets the entity IDs of these names, an existing
# one keeps its entity IDs (N15, ``entity_id_names.NAMED_AFTER_094``). The
# heating curve and room influence readings say "(state)" next to their
# controls (P90.1), without it in the entity ID.
def _ga96_renamed(old: str, new: str) -> Any:
    """The end of the name or entity ID is the new one, the rest stays."""

    def check(before: Any, after: Any) -> bool:
        return (
            isinstance(before, str)
            and before.endswith(old)
            and after == before[: -len(old)] + new
        )

    return check


def _ga96_rows(
    pattern: str, names: tuple[str, str], slugs: tuple[str, str] | None, shown: bool
) -> tuple[Allow, ...]:
    """The changes of one renamed reading: its name, its entity ID (where the
    words change) and the name it shows (an enabled reading)."""
    rows = [
        Allow(
            "changed_entity",
            pattern,
            "original_name",
            _is_text,
            _is_text,
            platform="sensor",
            pair=_ga96_renamed(*names),
        )
    ]
    if slugs is not None:
        rows.append(
            Allow(
                "changed_entity",
                pattern,
                "entity_id",
                _is_text,
                _is_text,
                platform="sensor",
                pair=_ga96_renamed(*slugs),
            )
        )
    if shown:
        rows.append(
            Allow(
                "changed_attribute",
                pattern,
                "friendly_name",
                _is_text,
                _is_text,
                platform="sensor",
                pair=_ga96_renamed(*names),
            )
        )
    return tuple(rows)


def _is_text(value: Any) -> bool:
    return isinstance(value, str)


GA96_CIRCUIT = r"gateway-one:heatingCircuits:hc[12]:"
GA96_SYSTEM = r"gateway-one:system:sensors:temperatures:"
GA96_TBSO = r"gateway-one:application:tbso:"
NAMED_EXCEPTIONS += (
    GoldenException(
        "GA96.Q7",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
                "rrc_circuit",
            }
        ),
        (
            *_ga96_rows(
                GA96_CIRCUIT + "heatCurveMin",
                ("Heat Curve Min", "Heating curve base point" + K_E3_SUFFIX),
                ("heat_curve_min", "heating_curve_base_point"),
                False,
            ),
            *_ga96_rows(
                GA96_CIRCUIT + "heatCurveMax",
                ("Heat Curve Max", "Heating curve end point" + K_E3_SUFFIX),
                ("heat_curve_max", "heating_curve_end_point"),
                False,
            ),
            *_ga96_rows(
                GA96_CIRCUIT + "roomInfluence",
                ("Room Influence", "Room influence" + K_E3_SUFFIX),
                None,
                False,
            ),
        ),
        "The heating curve and room influence readings have the app's names.",
    ),
    GoldenException(
        "GA96.Q7s",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
            }
        ),
        tuple(
            row
            for leaf, names, slugs in (
                (
                    "chimney",
                    ("Chimney", "Flue gas temperature (system sensor)"),
                    ("chimney", "flue_gas_temperature_system_sensor"),
                ),
                (
                    "return",
                    ("Return", "Return temperature (system sensor)"),
                    ("return", "return_temperature_system_sensor"),
                ),
                (
                    "supply_t1",
                    ("Supply t1", "Supply temperature T1"),
                    ("supply_t1", "supply_temperature_t1"),
                ),
                (
                    "supply_t1_setpoint",
                    ("Supply t1 setpoint", "Supply setpoint T1"),
                    ("supply_t1_setpoint", "supply_setpoint_t1"),
                ),
            )
            for row in _ga96_rows(GA96_SYSTEM + leaf, names, slugs, True)
        ),
        "The temperatures of the system sensors have the app's names.",
    ),
    # GA96 (Q3, Q7): the tariff optimization and its tariff number are named
    # like in the app and enabled by default.
    GoldenException(
        "GA96.Q3",
        frozenset({"icom_tbso"}),
        (
            Allow(
                "changed_entity",
                GA96_TBSO + "enable",
                "original_name",
                "Variable tariff active",
                "Tariff optimization active",
                platform="binary_sensor",
            ),
            Allow(
                "changed_entity",
                GA96_TBSO + "enable",
                "entity_id",
                "binary_sensor.icom_variable_tariff_active",
                "binary_sensor.icom_tariff_optimization_active",
                platform="binary_sensor",
            ),
            Allow(
                "changed_entity",
                GA96_TBSO + "electricity:tariffID",
                "original_name",
                "Tariff ID",
                "Tariff number (tariff optimization)",
                platform="sensor",
            ),
            Allow(
                "changed_entity",
                GA96_TBSO + "electricity:tariffID",
                "entity_id",
                "sensor.icom_tariff_id",
                "sensor.icom_tariff_number_tariff_optimization",
                platform="sensor",
            ),
            *_x67_enabled(GA96_TBSO + "(?:enable|electricity:tariffID)"),
        ),
        "The tariff optimization and its tariff number are named and enabled.",
    ),
    # GA96.R1: the disabled generic sensor of the switch only repeated the
    # binary sensor "Tariff optimization active"; it is no longer created and
    # an existing one is removed. The binary sensor stays.
    GoldenException(
        "GA96.R1",
        frozenset({"icom_tbso"}),
        (Allow("removed_entity", GA96_TBSO + "enable", platform="sensor"),),
        "The generic sensor of the tariff switch repeated its binary sensor.",
    ),
    # G3 (GA095 question 7): the radio devices of a room controller read
    # their radio protocol once and a radiator valve its temperature gradient
    # again, after all other device leaves; both are disabled sensors. The
    # firmware build of the controller is read once (static).
    GoldenException(
        "GA95.Q7",
        frozenset({"rrc_device_settings"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:devices:device[0-9]+:(?:protocol|etrv:temperatureGradient)",
                platform="sensor",
            ),
            Allow(
                "requests",
                r"/devices/device[0-9]+/(?:protocol|etrv/temperatureGradient)",
            ),
        ),
        "Radio devices show their protocol and radiator valves their gradient.",
    ),
    # On the CT200 the reads of the valve gradients fall under X96.g (every
    # valve leaf of devices 2 to 8).
    GoldenException(
        "GA95.Q7",
        frozenset({"rrc_ct200"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:devices:device[0-9]+:(?:protocol|etrv:temperatureGradient)",
                platform="sensor",
            ),
            Allow("requests", r"/devices/device[0-9]+/protocol"),
        ),
        "Radio devices show their protocol and radiator valves their gradient.",
    ),
    GoldenException(
        "GA95.Q3",
        frozenset({"rrc_ct200"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:gateway:versionFirmwareBuild",
                platform="sensor",
            ),
            Allow("requests", r"/gateway/versionFirmwareBuild"),
        ),
        "The firmware build of the room controller is a text sensor read once.",
    ),
    # R-10: the room and the name of each radio device of a room controller,
    # read after all other device leaves: where the controller reports them
    # writable, a disabled selection of the room (its reading a disabled
    # diagnostic sensor) and a disabled text of the name.
    GoldenException(
        "R-10",
        frozenset({"rrc_ct200"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:devices:device[0-9]+:zone:control",
                platform="select",
            ),
            Allow(
                "new_entity",
                r"gateway-one:devices:device[0-9]+:zone",
                platform="sensor",
            ),
            Allow(
                "new_entity",
                r"gateway-one:devices:device[0-9]+:name:control",
                platform="text",
            ),
            Allow("requests", r"/devices/device[0-9]+/(?:name|zone)"),
        ),
        "Radio devices get a disabled room selection and a disabled name text.",
    ),
    GoldenException(
        "R-10",
        frozenset({"rrc_device_settings"}),
        (Allow("requests", r"/devices/device[0-9]+/(?:name|zone)"),),
        "The room and the name of each radio device are read.",
    ),
    # G3 (GA095 question 4): the start time of the thermal disinfection of a
    # room controller shows a time of day ("03:30", HH:MM) instead of a
    # duration in minutes, so its disabled sensor has no unit, device class
    # and statistics any more (CHANGELOG 0.9.5-beta.1). The rows keep the
    # statistics of 0.9.4 (RV095B TESTS T-B2).
    GoldenException(
        "GA95.Q4",
        frozenset({"rrc_dhw"}),
        (
            Allow(
                "changed_entity",
                r"gateway-one:dhwCircuits:dhw[134]:thermalDisinfect:time",
                name=STATISTICS,
                before={"device_class": "duration", "state_class": None, "unit": "min"},
                after={"device_class": None, "state_class": None, "unit": None},
                platform="sensor",
            ),
        ),
        "The start time is a time of day (HH:MM), not a duration in minutes.",
    ),
)


# FX6 (m15): the selection of the operation mode of the auxiliary heater is
# named like its reading ("Heat pump - Auxiliary heater operation mode"); a new
# installation gets the entity ID of this name, an existing one keeps its own
# (N15, ``entity_id_names._NAMED_SELECTS``).
FX6_AUXILIARY_HEATER = r"gateway-one:heatSources:additionalHeater:operationMode:control"
FX6_OPERATION_MODE = " operation mode"


def _fx6_renamed(before: Any, after: Any) -> bool:
    """The name of P16e with " operation mode" after it; nothing else."""
    return (
        isinstance(after, str)
        and after.endswith(FX6_OPERATION_MODE)
        and _renamed_control(before, after.removesuffix(FX6_OPERATION_MODE))
    )


NAMED_EXCEPTIONS += (
    GoldenException(
        "FX6.m15",
        frozenset({"k40_cloud", "k40_cloud_local", "k40_own_cloud"}),
        (
            Allow(
                "changed_entity",
                FX6_AUXILIARY_HEATER,
                "original_name",
                _is_text,
                _is_text,
                platform="select",
                pair=_fx6_renamed,
            ),
            Allow(
                "changed_attribute",
                FX6_AUXILIARY_HEATER,
                "friendly_name",
                _is_text,
                _is_text,
                platform="select",
                pair=_fx6_renamed,
            ),
            Allow(
                "changed_entity",
                FX6_AUXILIARY_HEATER,
                "entity_id",
                _is_text,
                _is_text,
                platform="select",
                pair=_ga96_renamed(
                    "_auxiliary_heater", "_auxiliary_heater_operation_mode"
                ),
            ),
        ),
        "The auxiliary heater selection says that it sets the operation mode.",
    ),
)

# R-13: the two EcoDesign export values of a room controller are read once per
# discovery after every other path, like the other leaves of its energy view
# (these fixtures do not have them: one probe each, no entity).
NAMED_EXCEPTIONS += (
    GoldenException(
        "R-13",
        frozenset(
            {
                "rrc_ct200",
                "rrc_device_settings",
                "rrc_tc100",
                "rrc_zone_climate",
                "rrc_zones_programs",
            }
        ),
        (Allow("requests", r"/energy/export(?:Status|Coefficient)"),),
        "The EcoDesign export values of the energy view are read.",
    ),
    # L-22: the modulation list below /heatSources, read once per discovery
    # like the other optional leaves there (the fixture answers 500; it
    # names its current modulation, which is read as before).
    GoldenException(
        "L-22",
        frozenset({"rrc_ct200"}),
        (Allow("requests", r"/heatSources/modulation"),),
        "The modulation list of the heat generator is read.",
    ),
    # B-06: the away status of the first user of the automatic absence (the
    # fixture has none: one probe, no entity); never a name or the list.
    GoldenException(
        "B-06",
        frozenset({"rrc_ct200"}),
        (Allow("requests", r"/system/autoAway/users/us1/awayStatus"),),
        "The away status of each user is read without a name.",
    ),
)


# S-45: the total solar gain of a solar circuit is asked for directly in
# the discovery, also where the circuit does not list it.
NAMED_EXCEPTIONS += (
    GoldenException(
        "S-45",
        frozenset({"k40_cloud", "k40_cloud_local", "k40_own_cloud"}),
        (Allow("requests", r"/solarCircuits/sc1/totalSolarGain"),),
        "The discovery asks the solar circuit for its total solar gain.",
    ),
    # L-26: the circuit lists are read once an hour, so a circuit fitted
    # while running plans one search of the system.
    GoldenException(
        "L-26",
        frozenset(
            {
                "connectkey_cooling_programs",
                "connectkey_programs_ab",
                "connectkey_programs_absolute",
                "connectkey_readings",
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
                "icom_readings",
                "icom_season_circuit",
                "icom_temperature_levels",
                "k40_cloud",
                "k40_cloud_local",
                "k40_own_cloud",
                "rrc_absence",
                "rrc_circuit",
                "rrc_ct200",
                "rrc_dhw",
                "rrc_dhw_week_program",
                "rrc_extras",
                "rrc_readings",
                "wddw2_readings",
                "wddw2_switch_program",
            }
        ),
        (Allow("requests", r"/(?:heatingCircuits|dhwCircuits|solarCircuits)"),),
        "The circuit lists are read once an hour.",
    ),
    # L-26: on this plant the added list moves the heat source info to the
    # next bulk request of the same cycle.
    GoldenException(
        "L-26",
        frozenset({"connectkey_zone_climate"}),
        (
            Allow(
                "requests",
                r"/(?:heatingCircuits|dhwCircuits|solarCircuits)|/heatSources/info",
            ),
        ),
        "The circuit lists are read once an hour.",
    ),
)


# P9 tariff: the switch of the SmartGrid tariff optimisation of an iCom
# gateway (R-29), the sign-off of the variable tariff and the price level of
# a K30/K40 (R-32, L-44); all new entities, the switch and the button
# disabled by default.
NAMED_EXCEPTIONS += (
    GoldenException(
        "P09.29",
        frozenset({"icom_tbso"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:application:tbso:enable:control",
                platform="switch",
            ),
        ),
        "The SmartGrid tariff optimisation can be switched (disabled).",
    ),
    GoldenException(
        "P09.32",
        frozenset({"connectkey_variable_tariff"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:system:variableTariff:tariffId:sign_off",
                platform="button",
            ),
            Allow(
                "new_entity",
                r"gateway-one:system:variableTariff:currentPriceCatagorization"
                r":price_level",
                platform="sensor",
            ),
        ),
        "The variable tariff can be signed off; the price level is shown.",
    ),
)


# Phase 9, package p9-hkww (cards L-01, L-06, L-13).
NAMED_EXCEPTIONS += (
    # L-13: a thermal disinfection mode the gateway declares writable is a
    # selection of its own (disabled by default); the sensor keeps its unique
    # ID and entity ID and is named as the reading of that selection.
    GoldenException(
        "L-13",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
            }
        ),
        (
            Allow(
                "new_entity",
                r"gateway-one:dhwCircuits:dhw1:tdMode:control",
                platform="select",
            ),
            Allow(
                "changed_entity",
                r"gateway-one:dhwCircuits:dhw1:tdMode",
                "original_name",
                f"Hot water 1{_DASH}Thermal disinfection",
                lambda value: str(value).startswith(
                    f"Hot water 1{_DASH}Thermal disinfection"
                ),
                platform="sensor",
            ),
            Allow(
                "changed_attribute",
                r"gateway-one:dhwCircuits:dhw1:tdMode",
                "friendly_name",
                f"icom Hot water 1{_DASH}Thermal disinfection",
                lambda value: str(value).startswith(
                    f"icom Hot water 1{_DASH}Thermal disinfection"
                ),
                platform="sensor",
            ),
        ),
        "A writable thermal disinfection mode can be switched.",
    ),
    # L-01: the calculated total power limitation (disabled by default)
    # wherever the plant reads a power limitation.
    GoldenException(
        "L-01",
        frozenset({"k40_cloud", "k40_cloud_local", "k40_local_view", "k40_own_cloud"}),
        (
            Allow(
                "new_entity",
                r"(?:gateway-one|000123):system:power_limitation_total",
                platform="binary_sensor",
            ),
        ),
        "Whether any power limitation is active, as one calculated value.",
    ),
    # L-06: the calculated hot water state of a heat pump (diagnostic,
    # disabled by default) where the compressor status and a hot water
    # circuit are read.
    GoldenException(
        "L-06",
        frozenset({"k40_cloud", "k40_cloud_local", "k40_own_cloud"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:heatSources:hot_water_state_calculated",
                platform="sensor",
            ),
        ),
        "The hot water state of a heat pump, as one calculated value.",
    ),
)


# P9 room controller writes (p9-rrcwrite).
def _offers_no_program(names: Any) -> bool:
    return isinstance(names, dict) and "0" not in names


def _offers_detach(names: Any) -> bool:
    return isinstance(names, dict) and "0" in names


NAMED_EXCEPTIONS += (
    # R-14: the whisper mode becomes a disabled switch; its reading beside
    # the switch shows "(state)" after its name.
    GoldenException(
        "R-14",
        frozenset({"rrc_ct200", "rrc_device_settings"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:devices:device\d+:etrv:whisperMode:enabled:control",
                platform="switch",
            ),
            Allow(
                "changed_entity",
                r"gateway-one:devices:device\d+:etrv:whisperMode:enabled",
                "original_name",
                "Whisper mode",
                "Whisper mode (state)",
                platform="sensor",
            ),
        ),
        "The whisper mode can be switched (disabled).",
    ),
    # R-16: the room name as a disabled text entity.
    GoldenException(
        "R-16",
        frozenset({"rrc_device_settings", "rrc_zone_climate"}),
        (
            Allow(
                "new_entity", r"gateway-one:zones:zn\d+:name:control", platform="text"
            ),
        ),
        "The room name can be changed (disabled).",
    ),
    # R-16: on this plant also the room icon, a disabled selection with its
    # disabled reading.
    GoldenException(
        "R-16",
        frozenset({"rrc_ct200"}),
        (
            Allow(
                "new_entity", r"gateway-one:zones:zn\d+:name:control", platform="text"
            ),
            Allow(
                "new_entity", r"gateway-one:zones:zn\d+:icon:control", platform="select"
            ),
            Allow("new_entity", r"gateway-one:zones:zn\d+:icon", platform="sensor"),
        ),
        "The room name can be changed and the room icon chosen (disabled).",
    ),
    # S-26: a writable program selection without a minimum offers 0 (no
    # program) like the app.
    GoldenException(
        "S-26",
        frozenset({"rrc_zones_programs"}),
        (
            Allow(
                "changed_attribute",
                r"gateway-one:zones:zn[25]:clockProgram:control",
                "options",
                ["3", "7"],
                ["3", "7", "0"],
            ),
            Allow(
                "changed_attribute",
                r"gateway-one:zones:zn[25]:clockProgram:control",
                "program_names",
                _offers_no_program,
                _offers_detach,
            ),
        ),
        "Without a reported minimum the selection offers no program.",
    ),
)


# P9 gateway: the time zone of a gateway that reports it writable is a
# select (R-34, disabled by default), its reading next to it is named as its
# state (K-E3); the Wi-Fi address a gateway reports is a disabled diagnostic
# sensor (R-39).
NAMED_EXCEPTIONS += (
    GoldenException(
        "R-34",
        frozenset({"k40_cloud", "k40_cloud_local", "k40_own_cloud"}),
        (
            Allow(
                "new_entity",
                r"gateway-one:gateway:tzInfo:timeZone:control",
                platform="select",
            ),
            Allow(
                "changed_entity",
                r"gateway-one:gateway:tzInfo:timeZone",
                "original_name",
                _plain_name,
                _state_name,
                platform="sensor",
                pair=_with_state,
            ),
        ),
        "The time zone of the gateway can be selected (disabled).",
    ),
    GoldenException(
        "R-39",
        frozenset(
            {
                "connectkey_zone_climate",
                "k40_cloud",
                "k40_cloud_local",
                "k40_own_cloud",
            }
        ),
        (
            Allow(
                "new_entity",
                r"gateway-one:gateway:wifi:ip:ipv4",
                platform="sensor",
            ),
        ),
        "The Wi-Fi address of the gateway is a disabled diagnostic sensor.",
    ),
)

# I201 (TB-1): two readings named as the apps (only the name; an existing
# installation keeps its entity IDs, these plants are new installations).
_TB1_TOTAL = r"[^:]+:heatSources:workingTime:totalSystem"
_TB1_SEASON = r"[^:]+:heatingCircuits:hc\d+:currentSuWiMode(?::source_[a-z]+)?"


def _tb1_renamed(old: str, new: str, *, slug: bool) -> Any:
    """The old and the new value differ only by the name (or its slug)."""
    if slug:
        old, new = slugify(old), slugify(new)
    return lambda before, after: (
        isinstance(before, str) and old in before and before.replace(old, new) == after
    )


def _tb1_rules(pattern: str, old: str, new: str, *, shown: bool) -> tuple[Allow, ...]:
    rules = (
        Allow(
            "changed_entity",
            pattern,
            "original_name",
            lambda value: isinstance(value, str),
            lambda value: isinstance(value, str),
            platform="sensor",
            pair=_tb1_renamed(old, new, slug=False),
        ),
        Allow(
            "changed_entity",
            pattern,
            "entity_id",
            lambda value: isinstance(value, str),
            lambda value: isinstance(value, str),
            platform="sensor",
            pair=_tb1_renamed(old, new, slug=True),
        ),
    )
    if not shown:
        return rules
    return (
        *rules,
        Allow(
            "changed_attribute",
            pattern,
            "friendly_name",
            lambda value: isinstance(value, str),
            lambda value: isinstance(value, str),
            platform="sensor",
            pair=_tb1_renamed(old, new, slug=False),
        ),
    )


_TB1_TOTAL_RULES = _tb1_rules(
    _TB1_TOTAL, "Total system runtime", "Heat source total operating time", shown=False
)
_TB1_SEASON_RULES = _tb1_rules(
    _TB1_SEASON, "Summer/winter mode", "Current heating/cooling status", shown=True
)
_TB1_WHY = "The readings are named as the apps name them (TB-1)."
NAMED_EXCEPTIONS += (
    GoldenException(
        "I201", frozenset({"connectkey_readings"}), _TB1_TOTAL_RULES, _TB1_WHY
    ),
    GoldenException(
        "I201",
        frozenset({"connectkey_zone_climate", "icom_season_circuit"}),
        _TB1_SEASON_RULES,
        _TB1_WHY,
    ),
    GoldenException(
        "I201",
        frozenset(
            {
                "icom_gateway",
                "icom_gateway_circuit_code_16",
                "icom_gateway_hmi800_hp_light",
                "k40_cloud",
                "k40_cloud_local",
                "k40_local_view",
                "k40_own_cloud",
            }
        ),
        (*_TB1_TOTAL_RULES, *_TB1_SEASON_RULES),
        _TB1_WHY,
    ),
)


def test_the_fx6_exception_allows_only_the_operation_mode_name() -> None:
    dash = _DASH
    assert _fx6_renamed(
        "Heat pump: Auxiliary heater",
        f"Heat pump{dash}Auxiliary heater operation mode",
    )
    assert not _fx6_renamed(
        "Heat pump: Auxiliary heater", f"Heat pump{dash}Auxiliary heater"
    )
    assert not _fx6_renamed(
        "Heat pump: Auxiliary heater", f"System{dash}Auxiliary heater operation mode"
    )


# ------------------------------------------------- Home Assistant versions
# The golden files are recorded on Home Assistant 2026.11. Older versions down
# to the minimum version (2026.5) differ in two things Home Assistant does
# itself, never the integration:
# - the state attribute ``temperature_unit`` of climate and water heater
#   entities (newer versions list TEMPERATURE_UNIT in ClimateEntityStateAttribute
#   and WaterHeaterStateAttribute and show the unit; older ones do not, also
#   2026.9, which has both enums already but without this member; from 2026.12
#   it is a capability attribute, still shown in the state, and the state
#   member is deprecated);
# - the area of an entity's device in front of a generated entity ID (newer
#   versions have EntityNamePart; older ones build the entity ID from the
#   device and entity name only).
# Each is detected by the feature, not by a version number. On a Home
# Assistant without the feature exactly that part is taken out of the golden
# state before comparing (``for_this_home_assistant``); with the feature
# nothing is taken out, so the comparison on 2026.11 stays complete.
HA_TEMPERATURE_UNIT: dict[str, bool] = {
    "climate": TEMPERATURE_UNIT_CAPABILITY["climate"]
    or hasattr(
        getattr(climate_const, "ClimateEntityStateAttribute", None), "TEMPERATURE_UNIT"
    ),
    "water_heater": TEMPERATURE_UNIT_CAPABILITY["water_heater"]
    or hasattr(
        getattr(water_heater_const, "WaterHeaterStateAttribute", None),
        "TEMPERATURE_UNIT",
    ),
}
HA_AREA_IN_ENTITY_ID: bool = hasattr(er, "EntityNamePart")
# Recording needs the Home Assistant the golden files describe.
HA_AS_RECORDED: bool = all(HA_TEMPERATURE_UNIT.values()) and HA_AREA_IN_ENTITY_ID

# Measured with the real clock of the test run, never the same twice.
VOLATILE_STATES: tuple[str, ...] = (
    r".*:request_metrics:pointt_api_response_time_last_hour",
)
VOLATILE: dict[str, frozenset[str]] = {}

_RANDOM_IDS = re.compile(r"\b(binding|connection|target|owner)_[0-9a-f]{32}\b")


# --------------------------------------------------------------------- plants
@dataclass(frozen=True, slots=True)
class Plant:
    """One plant of the golden master and how it is built."""

    name: str
    kind: str  # pointt, local_view, wallbox, bacon
    describe: str
    source: str
    build: Callable[[], Any] = field(repr=False)
    gateway: Gateway = DEFAULT_GATEWAY
    options: dict[str, Any] = field(default_factory=dict, repr=False)


def _cloud(tree: dict[str, Resource], **kwargs: Any) -> Callable[[], RrcCloud]:
    def build() -> RrcCloud:
        return RrcCloud(dict(tree), **kwargs)

    return build


def _fixture(relative: str) -> dict[str, Any]:
    return json.loads((FIXTURES / relative).read_text(encoding="utf-8"))


def _wire(items: list[dict[str, Any]]) -> dict[str, Resource]:
    return {item["id"]: parse_resource(item) for item in items}


def _cases(relative: str) -> dict[str, Resource]:
    """A plant from the payloads of a readings fixture (the first per path)."""
    payloads: dict[str, dict[str, Any]] = {}
    for case in _fixture(relative)["cases"]:
        payloads.setdefault(case["payload"]["id"], case["payload"])
    return with_containers(_wire(list(payloads.values())))


def k40_tree() -> dict[str, Resource]:
    return load_tree("captures/k40-cloud-2026-11-05.json")


def _k40_own_cloud_tree() -> dict[str, Resource]:
    """The capture with the module list of my own plant as
    ``tests/test_heat_generator.py`` states it (hardware types kept)."""
    from tests.test_heat_generator import OWN_CLOUD

    tree = k40_tree()
    tree["/system/info"] = replace(
        tree["/system/info"], values=copy.deepcopy(OWN_CLOUD), has_values=True
    )
    return tree


def _icom_tree(variant: str | None = None) -> tuple[dict[str, Resource], set[str]]:
    data = _fixture("icom/gateway-shapes.json")
    tree = _wire(data["resources"])
    if variant is not None:
        info = data["variants"][variant]["system_info"]
        tree[info["id"]] = parse_resource(info)
    return tree, set(data["unavailable"].get("403", ()))


def _icom_variants() -> tuple[str, ...]:
    return tuple(sorted(_fixture("icom/gateway-shapes.json")["variants"]))


def _aircon_tree() -> dict[str, Resource]:
    data = _fixture("pointt-rac/airconditioning.json")
    programs = _fixture("pointt-rac/switch-programs.json")
    tree = {
        path: parse_resource(payload, path=path)
        for path, payload in {**data["resources"], **programs["resources"]}.items()
    }
    for path, value in data["detection"]["midea"].items():
        tree[path] = parse_resource(
            {"id": path, "type": "stringValue", "value": value}, path=path
        )
    return with_containers(tree)


def _tc100_tree() -> dict[str, Resource]:
    from tests.test_rrc_tc100_setup import plant as tc100_plant

    return {
        **with_containers(load_tree("rrc/tc100-string-flags.json")),
        **tc100_plant(),
    }


def _plants() -> dict[str, Plant]:
    k40 = Gateway(GATEWAY_ID, device_type="k40")
    icom = Gateway(GATEWAY_ID, device_type="icom")
    k40_source = "captures/k40-cloud-2026-11-05.json"
    plants = [
        Plant(
            "k40_cloud",
            "pointt",
            "K40 heat pump of my own system (WLW176i-12 TP70), cloud capture",
            k40_source,
            _cloud(k40_tree(), forbidden=set(), missing_as_500=False),
            k40,
        ),
        Plant(
            "k40_own_cloud",
            "pointt",
            "K40 cloud capture with the module list of the heat generator tests",
            k40_source + " + tests/test_heat_generator.py OWN_CLOUD",
            _cloud(_k40_own_cloud_tree(), forbidden=set(), missing_as_500=False),
            k40,
        ),
        Plant(
            "k40_cloud_local",
            "pointt",
            "K40 cloud capture with the local capture as current local readings",
            k40_source + " + local_capture/k40rf-heat-pump-2026-11-08.jsonl",
            _cloud(k40_tree(), forbidden=set(), missing_as_500=False),
            k40,
            {"local": True},
        ),
        Plant(
            "k40_local_view",
            "local_view",
            "K40 local capture as the local plant view (cloud access off)",
            "local_capture/k40rf-heat-pump-2026-11-08.jsonl",
            lambda: None,
            Gateway("000123"),
        ),
        Plant(
            "rrc_ct200",
            "pointt",
            "RRC 2.0 controller with 11 zones and 12 radio devices",
            "rrc/ct200-shapes.json",
            _cloud(load_tree("rrc/ct200-shapes.json")),
        ),
        Plant(
            "rrc_tc100",
            "pointt",
            "TC100.2-shaped room controller (string flags, Base64 names)",
            "rrc/tc100-string-flags.json + tests/test_rrc_tc100_setup.py plant",
            _cloud(_tc100_tree(), forbidden=set(), missing_as_500=False),
            Gateway(GATEWAY_ID, model="MX400"),
            {"no_fault_probes": True},
        ),
        Plant(
            "pointt_air_conditioner",
            "pointt",
            "air conditioner on a PointT gateway (Midea detection) with programs",
            "pointt-rac/airconditioning.json + pointt-rac/switch-programs.json",
            _cloud(_aircon_tree(), forbidden=set(), missing_as_500=False),
            Gateway(GATEWAY_ID, device_type="rac"),
        ),
    ]
    for variant in (None, *_icom_variants()):
        tree, forbidden = _icom_tree(variant)
        plants.append(
            Plant(
                "icom_gateway" + (f"_{variant}" if variant else ""),
                "pointt",
                "iCom gateway with a boiler controller"
                + (f", /system/info variant {variant}" if variant else ""),
                "icom/gateway-shapes.json",
                _cloud(tree, forbidden=forbidden, missing_as_500=False),
                icom,
            )
        )
    for name, relative in (
        ("rrc_absence", "rrc/absence.json"),
        ("rrc_circuit", "rrc/circuit.json"),
        ("rrc_device_settings", "rrc/device_settings.json"),
        ("rrc_dhw", "rrc/dhw.json"),
        ("rrc_dhw_week_program", "rrc/dhw-week-program.json"),
        ("rrc_extras", "rrc/extras.json"),
        ("rrc_system", "rrc/system.json"),
        ("rrc_zone_climate", "rrc/zone_climate.json"),
        ("rrc_zones_programs", "rrc/zones-programs.json"),
        ("connectkey_cooling_programs", "connectkey/cooling-switch-programs.json"),
        ("connectkey_programs_ab", "connectkey/switch-programs-ab.json"),
        ("connectkey_programs_absolute", "connectkey/switch-programs-absolute.json"),
        (
            "connectkey_ventilation_program",
            "connectkey/ventilation-switch-program.json",
        ),
        ("connectkey_zone_climate", "connectkey/zone-climate.json"),
        ("connectkey_zone_controls", "connectkey/zone-controls.json"),
        ("connectkey_zone_programs", "connectkey/zone-switch-programs.json"),
        ("holidays_legacy", "holidays/legacy.json"),
        ("wddw2_switch_program", "wddw2/switch-program.json"),
    ):
        plants.append(
            Plant(
                name,
                "pointt",
                f"resources of {relative} below their containers",
                relative,
                _cloud(
                    with_containers(load_tree(relative)),
                    forbidden=set(),
                    missing_as_500=False,
                ),
            )
        )
    for name, relative, gateway in (
        ("connectkey_variable_tariff", "connectkey/variable-tariff-k40.json", k40),
        ("icom_season_circuit", "icom/season-circuit.json", icom),
        ("icom_tbso", "icom/tbso.json", icom),
        ("icom_temperature_levels", "icom/temperature-levels.json", icom),
    ):
        plants.append(
            Plant(
                name,
                "pointt",
                f"base resources of {relative} below their containers",
                relative,
                _cloud(
                    with_containers(_wire(_fixture(relative)["base"])),
                    forbidden=set(),
                    missing_as_500=False,
                ),
                gateway,
            )
        )
    for name, relative, gateway in (
        ("connectkey_readings", "connectkey/readings.json", Gateway(GATEWAY_ID)),
        ("icom_readings", "icom/readings.json", icom),
        ("rrc_readings", "rrc/readings.json", Gateway(GATEWAY_ID)),
        (
            "water_softener_readings",
            "water_softener/readings.json",
            Gateway(GATEWAY_ID, model="watersoftener"),
        ),
        ("wddw2_readings", "wddw2/readings.json", Gateway(GATEWAY_ID)),
    ):
        plants.append(
            Plant(
                name,
                "pointt",
                f"payloads of {relative} as one plant below their containers",
                relative,
                _cloud(_cases(relative), forbidden=set(), missing_as_500=False),
                gateway,
            )
        )
    for name, relative in (
        ("wallbox_cp0", "pointt-wallbox/cp0.json"),
        ("wallbox_cp0_control", "pointt-wallbox/cp0-control.json"),
    ):
        plants.append(
            Plant(
                name,
                "wallbox",
                f"wallbox on a PointT gateway ({relative})",
                relative,
                lambda relative=relative: _fixture(relative),
                Gateway(GATEWAY_ID, device_type="commodule"),
            )
        )
    for family, profile in (
        ("dhw", "midea"),
        ("dhw", "rwh"),
        ("dry", "dry_4000i"),
        ("dry", "dry_8000i"),
        ("purifier", "air_1001i"),
        ("purifier", "air_6001i"),
        ("rac", "ac_186i3"),
        ("rac", "cl_7000i"),
        # P18.2: synthetic water softeners of the additional cloud.
        ("softener", "aq_4000i"),
        ("softener", "we_800i"),
    ):
        plants.append(
            Plant(
                f"bacon_{family}_{profile}",
                "bacon",
                f"separately connected cloud device ({family}, {profile})",
                f"bacon-{family}/{profile}.json",
                lambda family=family, profile=profile: (family, profile),
            )
        )
    return {plant.name: plant for plant in plants}


PLANTS = _plants()


# ------------------------------------------------- plants of the Open Web API
# OA-11c (plan 8.10, AK-02): the same capture as k40_cloud and
# k40_cloud_local, served by the simulated Open Web API
# (tests/helpers/open_web_api_server.py) instead of the app cloud. They are
# kept apart from PLANTS: the plants of the app cloud and the local view are
# read by many other tests (chaos, entity IDs, statistics), which build them
# with the runners of their own kind.
#
# Phase 0 Q7: the reference plant has no summer/winter switch and no cooling
# element. The Open Web API answers 404 for these three of its ten PUT paths
# (7 of 10 settings present). The capture has none of them either, so the
# main plant k40_open_web_api is this case; its simulator lists them as
# missing (404) like the Phase 0 measurement.
OPEN_WEB_API_ABSENT: tuple[str, ...] = (
    "/heatingCircuits/hc1/cooling/operationMode",
    "/heatingCircuits/hc1/suWiSwitchMode",
    "/heatingCircuits/hc1/suWiThreshold",
)
# The module list of the Open Web API (DeviceFacts): /system/info of the
# capture under the path the Open Web API reads instead.
OPEN_WEB_API_BASIC_INFO = "/system/basicInfo"
# The setup of an Open Web API plant: set up, then the test clock moves on in
# steps of 5 s for 120 s (the settle time of tests/helpers/mode_harness.py).
OPEN_WEB_API_SETTLE = 120.0
OPEN_WEB_API_STEP = 5.0


def _web_document(resource: Resource) -> dict[str, Any]:
    """A resource of the capture as the Open Web API sends it (folders with
    the references of the measured shape)."""
    from tests.helpers.chaos_external import to_wire

    document = to_wire(resource)
    if resource.metadata.resource_type == "refEnum":
        document["references"] = [
            {"id": item.path, "uri": "{baseUrl}" + item.path}
            for item in resource.references
        ]
    return document


def web_gateway(kind: str) -> Any:
    """The simulated gateway of the Open Web API from the capture of
    k40_cloud: every resource of the capture (the simulator serves only the
    paths of its positive list), /system/info also as /system/basicInfo,
    the three paths of Phase 0 Q7 answered with 404, no recordings."""
    from tests.helpers.open_web_api_server import SimGateway

    tree = k40_tree()
    documents = {path: _web_document(item) for path, item in tree.items()}
    documents[OPEN_WEB_API_BASIC_INFO] = {
        **documents["/system/info"],
        "id": OPEN_WEB_API_BASIC_INFO,
        "gatewayId": GATEWAY_ID,
    }
    return SimGateway(GATEWAY_ID, kind, documents, set(OPEN_WEB_API_ABSENT))


def _open_web_api_plants() -> dict[str, Plant]:
    k40_source = "captures/k40-cloud-2026-11-05.json"
    served = " served by tests/helpers/open_web_api_server.py"
    plants = (
        Plant(
            "k40_open_web_api",
            "open_web_api",
            "K40 cloud capture of k40_cloud through the Open Web API alone (O)",
            k40_source + served + " (k40-web)",
            lambda: web_gateway("k40"),
            Gateway(GATEWAY_ID, device_type="k40"),
            {"profile": "k40-web"},
        ),
        Plant(
            "k40_open_web_api_local",
            "open_web_api",
            "K40 cloud capture through the Open Web API with the local capture"
            " of k40_cloud_local as current local readings (OL)",
            k40_source
            + served
            + " (k40-web) + local_capture/k40rf-heat-pump-2026-11-08.jsonl",
            lambda: web_gateway("k40"),
            Gateway(GATEWAY_ID, device_type="k40"),
            {"profile": "k40-web", "local": True},
        ),
        # No cloud fixture of a K30 exists: the K40 capture on a K30 gateway
        # (profile k30-web of the simulator).
        Plant(
            "k30_open_web_api",
            "open_web_api",
            "K40 cloud capture on a K30 gateway through the Open Web API alone (O)",
            k40_source + served + " (k30-web)",
            lambda: web_gateway("k30"),
            Gateway(GATEWAY_ID, device_type="k30"),
            {"profile": "k30-web"},
        ),
    )
    return {plant.name: plant for plant in plants}


OPEN_WEB_API_PLANTS = _open_web_api_plants()
# Every plant with a golden file.
GOLDEN_PLANTS: dict[str, Plant] = {**PLANTS, **OPEN_WEB_API_PLANTS}


# ------------------------------------------------------------------ recording
class Writes:
    """State writes per entity ID in the current phase."""

    def __init__(self) -> None:
        self.phases: dict[str, Counter[str]] = {}
        self.current: Counter[str] | None = None

    def phase(self, name: str | None) -> None:
        self.current = None if name is None else self.phases.setdefault(name, Counter())

    @contextmanager
    def counting(self) -> Iterator[None]:
        original = StateMachine.async_set_internal
        writes = self

        def counted(self: StateMachine, entity_id: str, *args: Any, **kwargs: Any):
            if writes.current is not None:
                writes.current[entity_id] += 1
            return original(self, entity_id, *args, **kwargs)

        with patch.object(StateMachine, "async_set_internal", counted):
            yield


def _cloud_requests(cloud: RrcCloud) -> dict[str, Any]:
    reads: Counter[str] = Counter(path for paths in cloud.requests for path in paths)
    reads.update(cloud.single)
    queries = Counter(
        path for (method, path) in cloud.calls.elements() if method == "GET?"
    )
    return {
        "reads": dict(sorted(reads.items())),
        "read_count": sum(reads.values()),
        "bulk_count": len(cloud.requests),
        "bulks": sorted(sorted(paths) for paths in cloud.requests),
        "single": dict(sorted(Counter(cloud.single).items())),
        "queries": dict(sorted(queries.items())),
        "recordings": dict(
            sorted(
                Counter(
                    f"{path} {interval}" for path, interval in cloud.recordings
                ).items()
            )
        ),
        "writes": len(cloud.writes),
    }


def _reset(cloud: RrcCloud) -> None:
    cloud.requests.clear()
    cloud.single.clear()
    cloud.calls.clear()
    cloud.recordings.clear()
    cloud.writes.clear()


def _plain(value: Any) -> Any:
    """JSON-ready, sorted where the order carries no meaning."""
    from homeassistant.helpers.json import json_encoder_default

    if isinstance(value, Enum):
        return _plain(value.value)
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_plain(item) for item in value]
    if isinstance(value, set | frozenset):
        return sorted((_plain(item) for item in value), key=repr)
    if value is None or isinstance(value, str | int | float | bool):
        return value
    return _plain(json_encoder_default(value))


def _normaliser(entry_id: str) -> Callable[[Any], Any]:
    def text(value: str) -> str:
        value = value.replace(entry_id, "<entry>")
        return _RANDOM_IDS.sub(lambda match: f"<{match.group(1)}>", value)

    def normal(value: Any) -> Any:
        if isinstance(value, str):
            return text(value)
        if isinstance(value, dict):
            return {text(key): normal(item) for key, item in value.items()}
        if isinstance(value, list):
            return [normal(item) for item in value]
        return value

    return normal


def _key(platform: str, unique_id: str) -> str:
    return f"{platform} {unique_id}"


def _snapshot(
    hass: HomeAssistant, entry: ConfigEntry, writes: Writes
) -> dict[str, Any]:
    normal = _normaliser(entry.entry_id)
    entities = er.async_get(hass)
    devices = dr.async_get(hass)

    def identifiers(device_id: str | None) -> list[list[str]] | None:
        device = devices.async_get(device_id) if device_id else None
        if device is None:
            return None
        return normal(sorted([list(item) for item in device.identifiers]))

    device_rows = sorted(
        (
            {
                "identifiers": identifiers(device.id),
                "via_device": identifiers(device.via_device_id),
                "name": device.name,
                "model": device.model,
                "model_id": device.model_id,
                "manufacturer": device.manufacturer,
                "sw_version": device.sw_version,
                "hw_version": device.hw_version,
                "entry_type": _plain(device.entry_type),
            }
            for device in dr.async_entries_for_config_entry(devices, entry.entry_id)
        ),
        key=lambda row: json.dumps(row["identifiers"]),
    )
    entity_rows = []
    states: dict[str, Any] = {}
    written: dict[str, dict[str, int]] = {}
    # Only on a Home Assistant without the area in generated entity IDs: the
    # area of each entity's device (see ``for_this_home_assistant``).
    areas: dict[str, str] = {}
    for item in er.async_entries_for_config_entry(entities, entry.entry_id):
        unique_id = normal(item.unique_id)
        key = _key(item.domain, unique_id)
        if not HA_AREA_IN_ENTITY_ID:
            device = devices.async_get(item.device_id) if item.device_id else None
            area = (
                ar.async_get(hass).async_get_area(device.area_id)
                if device is not None and device.area_id
                else None
            )
            if area is not None:
                areas[key] = slugify(area.name)
        row = {
            "platform": item.domain,
            "unique_id": unique_id,
            "entity_id": item.entity_id,
            "device": identifiers(item.device_id),
            "entity_category": _plain(item.entity_category),
            "disabled_by": _plain(item.disabled_by),
            "translation_key": item.translation_key,
            "original_name": item.original_name,
        }
        if item.disabled_by is not None:
            row[STATISTICS] = statistics_of(item)
        entity_rows.append(row)
        counts = {
            phase: counter[item.entity_id]
            for phase, counter in sorted(writes.phases.items())
            if counter[item.entity_id]
        }
        if counts:
            written[key] = counts
        state = hass.states.get(item.entity_id)
        if state is None:
            continue
        shown = {
            "state": state.state,
            "attributes": normal(_plain(dict(state.attributes))),
        }
        if any(re.fullmatch(pattern, unique_id) for pattern in VOLATILE_STATES):
            shown["state"] = "<volatile>"
        for pattern, keys in VOLATILE.items():
            if re.fullmatch(pattern, unique_id):
                for name in keys & shown["attributes"].keys():
                    shown["attributes"][name] = "<volatile>"
        states[key] = shown
    entity_rows.sort(key=lambda row: (row["platform"], row["unique_id"]))
    return {
        "entities": entity_rows,
        "devices": device_rows,
        "states": dict(sorted(states.items())),
        "writes": dict(sorted(written.items())),
        **({"areas": dict(sorted(areas.items()))} if areas else {}),
    }


# -------------------------------------------------------------------- runners
def managed_entry(hass: HomeAssistant, gateway: Gateway) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        version=3,
        data={
            "brand": "buderus",
            "gateway_ids": [gateway.gateway_id],
            **tokens_to_data(AuthTokens("synthetic-access", "synthetic-refresh", 4e9)),
        },
        options={"polling_profile": "standard"},
    )
    entry.add_to_hass(hass)
    return entry


def source_of(entry: ConfigEntry) -> Any:
    owner = entry.runtime_data
    (source,) = (
        owner.connections.source_data(key)
        for key in owner.connections.snapshot.bindings
    )
    return source


@contextmanager
def local_readings(extra: tuple[Any, ...] = ()) -> Iterator[None]:
    """The local capture (and ``extra`` readings) as current local readings of
    the K40 target."""
    from custom_components.bosch_buderus_heating.local_selection import (
        LocalSelection,
    )
    from custom_components.bosch_buderus_heating.managed_pointt import (
        ManagedPointTCoordinator,
    )
    from tests.test_local_capture import observations
    from tests.test_local_selection import FakeRuntime

    class _LocalRuntime(FakeRuntime):
        def subscribe(self, listener: Any, **_kwargs: Any) -> Callable[[], None]:
            return lambda: None

        def source_driver(self, _binding_id: str) -> None:
            # The readings come from the capture: no running source driver
            # (the recordings then read from the cloud, without a failure).
            return None

    original = ManagedPointTCoordinator.__init__

    def init(self: Any, source: Any, client: Any, gateway: Gateway) -> None:
        original(self, source, client, gateway)
        target = source.binding.target_id
        self.local_selection = LocalSelection(
            _LocalRuntime((*observations(), *extra), enabled=True, target=target),
            target,
        )

    with patch.object(ManagedPointTCoordinator, "__init__", init):
        yield


async def _run_pointt(
    hass: HomeAssistant, plant: Plant, writes: Writes
) -> dict[str, Any]:
    cloud = plant.build()
    clock = Clock()
    entry = managed_entry(hass, plant.gateway)
    with ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock, plant.gateway))
        if plant.options.get("no_fault_probes"):
            stack.enter_context(
                patch(
                    f"{PACKAGE}.coordinator.fault_resource_candidates", return_value=()
                )
            )
        if plant.options.get("local"):
            stack.enter_context(local_readings())
        writes.phase("setup")
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        setup = _cloud_requests(cloud)
        _reset(cloud)
        writes.phase("cycle")
        clock.now += 3600
        await source_of(entry).async_refresh()
        await hass.async_block_till_done()
        if plant.options.get("local"):
            # P71: the combined pass of local readings (at most 5 s later)
            # belongs to the cycle.
            async_fire_time_changed(
                hass, dt_util.utcnow() + timedelta(seconds=LOCAL_PASS_SPACING + 1)
            )
            await hass.async_block_till_done()
        cycle = _cloud_requests(cloud)
        writes.phase(None)
        snapshot = _snapshot(hass, entry, writes)
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    snapshot["requests"] = {"cloud": {"setup": setup, "cycle": cycle}, "local": None}
    return snapshot


async def _add_platforms(
    hass: HomeAssistant,
    entry: ConfigEntry,
    coordinator: Any,
    *,
    translations: bool = False,
) -> list[Any]:
    """The platform builders of the managed runtime for one coordinator;
    with the entity names of Home Assistant's translations only where
    ``translations`` says so (the golden files are made without them)."""
    import importlib
    import logging
    from datetime import timedelta

    from homeassistant.const import Platform
    from homeassistant.helpers.entity_platform import EntityPlatform

    from custom_components.bosch_buderus_heating.const import PLATFORMS
    from custom_components.bosch_buderus_heating.platform_scope import PlatformScope

    platforms = []
    for platform in PLATFORMS:
        module = importlib.import_module(f"{PACKAGE}.{platform.value}")
        entity_platform = EntityPlatform(
            hass=hass,
            logger=logging.getLogger(__name__),
            domain=platform.value,
            platform_name=DOMAIN,
            platform=None,
            scan_interval=timedelta(seconds=30),
            entity_namespace=None,
        )
        entity_platform.config_entry = entry
        entity_platform.async_prepare()
        if translations:
            await entity_platform.platform_data.async_load_translations()
        module._setup_entities(
            PlatformScope(
                entry_id=entry.entry_id if platform is Platform.SENSOR else "",
                async_on_unload=entry.async_on_unload,
                coordinators=(coordinator,),
            ),
            entity_platform._async_schedule_add_entities_for_entry,
        )
        platforms.append(entity_platform)
    await hass.async_block_till_done()
    return platforms


async def open_local_view(
    hass: HomeAssistant, readings: tuple[Any, ...]
) -> tuple[Any, Any, list[Any]]:
    """The local plant view of a K40 with these readings published, and its
    entities added through the platform builders."""
    from tests.test_managed_local_plant import Runtime
    from tests.test_managed_local_plant import plant as local_plant

    class _Runtime(Runtime):
        def subscribe(self, listener: Any, **_kwargs: Any) -> Callable[[], None]:
            return super().subscribe(listener)

    coordinator, runtime = await local_plant(hass, _Runtime())
    runtime.publish(readings)
    platforms = await _add_platforms(hass, coordinator.config_entry, coordinator)
    await hass.async_block_till_done()
    return coordinator, runtime, platforms


async def close_local_view(
    hass: HomeAssistant, coordinator: Any, platforms: list[Any]
) -> None:
    for platform in platforms:
        await platform.async_reset()
    await coordinator.async_release_retention()
    await coordinator.async_shutdown()
    await coordinator.config_entry._async_process_on_unload(hass)
    await hass.async_block_till_done()


async def _run_local_view(
    hass: HomeAssistant, plant: Plant, writes: Writes
) -> dict[str, Any]:
    from tests.test_local_capture import observations

    writes.phase("setup")
    coordinator, runtime, platforms = await open_local_view(hass, observations())
    writes.phase("cycle")
    # The same answers read again: one more local reading cycle.
    runtime.publish(observations())
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    writes.phase(None)
    snapshot = _snapshot(hass, coordinator.config_entry, writes)
    calls = len(coordinator.client_mock.mock_calls)
    await close_local_view(hass, coordinator, platforms)
    snapshot["requests"] = {"cloud": None, "local": None, "client_calls": calls}
    return snapshot


async def _run_wallbox(
    hass: HomeAssistant, plant: Plant, writes: Writes
) -> dict[str, Any]:
    from tests.helpers.managed_runtime import wallbox_coordinators

    data = plant.build()
    calls: list[str] = []

    async def section(gateway: str, name: str) -> Any:
        calls.append(name)
        return copy.deepcopy(data[name])

    async def leaf(gateway: str, path: str) -> Any:
        from custom_components.bosch_buderus_heating.pointt import ResourceNotFound

        calls.append(path)
        if path not in data.get("leaves", {}):
            raise ResourceNotFound(path, 404)
        return copy.deepcopy(data["leaves"][path])

    async def gateway_state(gateway: str, path: str) -> Any:
        from custom_components.bosch_buderus_heating.pointt import ResourceNotFound

        # P19.4: answered like the single values (none of the fixtures has them).
        calls.append(path)
        if path not in data.get("gateway", {}):
            raise ResourceNotFound(path, 404)
        return copy.deepcopy(data["gateway"][path])

    entry = managed_entry(hass, plant.gateway)
    client = f"{PACKAGE}.PointTClient"
    with ExitStack() as stack:
        for item in (
            patch(f"{client}.get_gateways", AsyncMock(return_value=(plant.gateway,))),
            patch(f"{client}.get_wallbox_section", side_effect=section),
            patch(f"{client}.get_wallbox_leaf", side_effect=leaf),
            patch(f"{client}.get_wallbox_gateway_state", side_effect=gateway_state),
            patch(f"{client}.post_wallbox_command", AsyncMock()),
            patch(f"{client}.put_wallbox_setting", AsyncMock()),
            patch(f"{PACKAGE}.async_setup_notifications", AsyncMock(return_value=())),
        ):
            stack.enter_context(item)
        writes.phase("setup")
        assert await hass.config_entries.async_setup(entry.entry_id)
        await wait_for_sources(hass, entry, 1)
        await hass.async_block_till_done()
        setup = dict(sorted(Counter(calls).items()))
        calls.clear()
        writes.phase("cycle")
        (coordinator,) = wallbox_coordinators(entry)
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        cycle = dict(sorted(Counter(calls).items()))
        writes.phase(None)
        snapshot = _snapshot(hass, entry, writes)
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    snapshot["requests"] = {
        "cloud": {"setup": {"reads": setup}, "cycle": {"reads": cycle}},
        "local": None,
    }
    return snapshot


async def _run_bacon(
    hass: HomeAssistant, plant: Plant, writes: Writes
) -> dict[str, Any]:
    import asyncio
    import importlib

    from custom_components.bosch_buderus_heating.config_flow import (
        BoschBuderusConfigFlow,
    )
    from tests.test_bacon_ha import entry as bacon_entry
    from tests.test_bacon_session import emit

    family, profile = plant.build()
    module = importlib.import_module(f"tests.test_bacon_{family}")
    account, _entity, data = module.configured(profile)
    entry = bacon_entry(hass)

    async def wait() -> None:
        await asyncio.Event().wait()

    with (
        patch.object(BoschBuderusConfigFlow, "VERSION", 3),
        patch(f"{PACKAGE}.BaconAccount", return_value=account),
        patch.object(account, "run", side_effect=wait),
    ):
        writes.phase("setup")
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        setup = len(account._mqtt.publish.mock_calls)
        writes.phase("cycle")
        # A push device: the same shadow reported again.
        emit(account, "shadows/state/get/accepted", data["shadow"])
        await hass.async_block_till_done()
        cycle = len(account._mqtt.publish.mock_calls) - setup
        writes.phase(None)
        snapshot = _snapshot(hass, entry, writes)
        assert await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    snapshot["requests"] = {
        "cloud": {"setup": {"publish": setup}, "cycle": {"publish": cycle}},
        "local": None,
    }
    return snapshot


def web_entry(hass: HomeAssistant) -> MockConfigEntry:
    """A new entry with the access of the Open Web API alone bound to the
    gateway, as the setup stores it (tests/models/configuration_model:
    add_other, the app account removed); the entry ID and the managed IDs
    are random as in managed_entry."""
    from custom_components.bosch_buderus_heating.configuration_migration import (
        convert_legacy_configuration,
    )
    from custom_components.bosch_buderus_heating.storage_compat import (
        project_entry,
    )
    from tests.models.configuration_model import add_other, drop_app
    from tests.test_configuration import OWNER, legacy

    snapshot = convert_legacy_configuration(
        OWNER, legacy([GATEWAY_ID]), {"polling_profile": "standard"}
    )
    data, options = snapshot.to_data(), snapshot.to_options()
    add_other(data, options)
    drop_app(data, options)
    data, options, minor = project_entry(None, data, options, snapshot.minor_version)
    entry = MockConfigEntry(
        domain=DOMAIN, version=4, minor_version=minor, data=data, options=options
    )
    entry.add_to_hass(hass)
    return entry


async def _run_open_web_api(
    hass: HomeAssistant, plant: Plant, writes: Writes
) -> dict[str, Any]:
    """The procedure of the PointT plants with the access of the Open Web
    API: its client routed to the simulator (as tests/helpers/mode_harness.py
    does in O and OL), its request gate and the coordinator on one test clock,
    the source switched on (source_offered). The app cloud of the capture is
    there and counts every request: none in O and OL (OA-I-01). The column
    ``open_web_api`` holds the requests of the simulator per phase
    (GoldenRequests, OA-P-11)."""
    from custom_components.bosch_buderus_heating import managed_open_web_api
    from tests.helpers.fake_clock import LoopBridge, SteadyClock
    from tests.helpers.mode_harness import GoldenRequests, SharedClock
    from tests.helpers.open_web_api_server import SimulatedOpenWebApi
    from tests.helpers.published_inventory import published_local_inventory
    from tests.models.configuration_model import KEY
    from tests.test_local_capture import observations

    start = dt_util.parse_datetime(FROZEN)
    assert start is not None
    steady = SteadyClock(start)
    simulator = SimulatedOpenWebApi(
        profile=plant.options["profile"],
        clock=steady,
        gateways=[plant.build()],
        keys={KEY: "valid"},
    )
    app = RrcCloud(k40_tree(), forbidden=set(), missing_as_500=False)
    client_class = managed_open_web_api.OpenWebApiClient
    gate_class = managed_open_web_api.RequestGate

    def client(session: Any, *args: Any, **kwargs: Any) -> Any:
        return client_class(
            simulator.counted_session(session),
            *args,
            **{**kwargs, "base_url": simulator.base_url},
        )

    def gate(*args: Any, **kwargs: Any) -> Any:
        return gate_class(*args, **{**kwargs, "clock": steady})

    shared = SharedClock(steady)
    bridge = LoopBridge(hass, steady, busy=(simulator.busy,))
    await simulator.start()
    try:
        entry = web_entry(hass)
        requests = GoldenRequests(simulator)
        with ExitStack() as stack:
            stack.enter_context(cloud_patches(app, shared, plant.gateway))
            stack.enter_context(
                patch.object(managed_open_web_api, "OpenWebApiClient", client)
            )
            stack.enter_context(patch.object(managed_open_web_api, "RequestGate", gate))
            stack.enter_context(
                patch.object(managed_open_web_api, "source_offered", lambda: True)
            )
            if plant.options.get("local"):
                stack.enter_context(local_readings())
                # The plant has a local access as k40_cloud_local has its
                # local readings: the read plan of OL (plan 3.9).
                stack.enter_context(
                    patch.object(
                        managed_open_web_api.OpenWebApiSource,
                        "has_local_access",
                        property(lambda _source: True),
                    )
                )
                if plant.options.get("local_inventory", True):
                    # PREMERGE-J1: its local source has published its
                    # inventory, as in operation shortly after the start: the
                    # settled OL plan without the paired readings it gives
                    # (B2 of OA-5a-N4). Without it the plan counts them all.
                    stack.enter_context(
                        published_local_inventory(
                            item.request.path for item in observations()
                        )
                    )
            # The state writes of the setup are not recorded: the source
            # publishes each bulk query of its discovery and of its new start
            # as it comes, and how many of them Home Assistant writes one by
            # one depends on the timing of the loop (16 to 19 per entity in
            # two runs). The cycle is recorded as for every plant.
            writes.phase(None)
            assert await hass.config_entries.async_setup(entry.entry_id)
            await wait_for_sources(hass, entry, 1)
            # The source starts anew once the discovery found the real
            # paths (a new read plan, OA-5a-S14): the setup lasts until that
            # new start has read (the settle time of the mode harness).
            await bridge.advance(OPEN_WEB_API_SETTLE, step=OPEN_WEB_API_STEP)
            setup = _cloud_requests(app)
            requests.phase("setup")
            _reset(app)
            writes.phase("cycle")
            shared.now += 3600
            await source_of(entry).async_refresh()
            await bridge.quiet()
            if plant.options.get("local"):
                async_fire_time_changed(
                    hass, dt_util.utcnow() + timedelta(seconds=LOCAL_PASS_SPACING + 1)
                )
                await hass.async_block_till_done()
                await bridge.quiet()
            cycle = _cloud_requests(app)
            requests.phase("cycle")
            writes.phase(None)
            snapshot = _snapshot(hass, entry, writes)
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()
    finally:
        await simulator.stop()
    snapshot["requests"] = {
        "cloud": {"setup": setup, "cycle": cycle},
        "local": None,
        **requests.column(),
    }
    return snapshot


RUNNERS: dict[
    str, Callable[[HomeAssistant, Plant, Writes], Awaitable[dict[str, Any]]]
] = {
    "pointt": _run_pointt,
    "local_view": _run_local_view,
    "wallbox": _run_wallbox,
    "bacon": _run_bacon,
    "open_web_api": _run_open_web_api,
}


async def build_snapshot(hass: HomeAssistant, plant: Plant) -> dict[str, Any]:
    """Run the defined procedure for one plant (wall clock frozen by the caller)."""
    writes = Writes()
    with writes.counting():
        return await RUNNERS[plant.kind](hass, plant, writes)


# ------------------------------------------------------------------ comparing
@dataclass(frozen=True, slots=True)
class Difference:
    """One difference between a golden file and a run.

    ``kind``: what differs (see ``_line``). ``key``: the entity
    (``"<platform> <unique ID>"``), the device (its identifiers as JSON) or
    the request block (``"<channel> <phase>"``, with the label for counted
    reads). ``name``: the attribute, registry field, write phase, request path
    or log label. ``before`` and ``after``: the two values where there are."""

    kind: str
    key: str
    name: str = ""
    before: Any = None
    after: Any = None


def _line(diff: Difference, names: str | None = None) -> str:
    """The readable line of a difference (``names``: several fields joined)."""
    key, name, before, after = diff.key, names or diff.name, diff.before, diff.after
    lines = {
        "entity_gone": f"entity gone: {key}",
        "entity_changed": f"entity changed: {key}: {name}",
        "new_entity": f"new entity: {key}",
        "device_gone": f"device gone: {key}",
        "device_changed": f"device changed: {key}: {name}",
        "new_device": f"new device: {key}",
        "state_gone": f"state gone: {key}",
        "state_changed": f"state changed: {key}: {before!r} -> {after!r}",
        "attribute_gone": f"attribute gone: {key}: {name}",
        "attribute_changed": f"attribute changed: {key}: {name}",
        "new_attribute": f"new attributes: {key}: {name}",
        "state_writes": f"state writes: {key}: {name}: {after} instead of {before}",
        "request_count": f"{key}: {name}: {after} instead of {before}",
        "request_new": f"{key}: new {name}",
        "bulk_count": f"{key} bulk requests: {after} instead of {before}",
        "bulk_paths": f"{key} bulk requests: other paths together",
        "request_log": f"{key} {name}: {after} instead of {before}",
        "channel_gone": f"{key} requests: channel appeared or vanished",
        "channel_changed": f"{key}: {after!r} instead of {before!r}",
    }
    return lines[diff.kind]


# Several fields of one entity, device or state show as one line.
_GROUPED: frozenset[str] = frozenset(
    {"entity_changed", "device_changed", "new_attribute"}
)


def _lines(found: list[Difference]) -> list[str]:
    lines: list[str] = []
    for (kind, _), group in groupby(found, key=lambda diff: (diff.kind, diff.key)):
        items = list(group)
        if kind in _GROUPED:
            lines.append(_line(items[0], ", ".join(diff.name for diff in items)))
        else:
            lines += [_line(diff) for diff in items]
    return lines


def _matches(value: str, patterns: tuple[str, ...] | frozenset[str]) -> bool:
    return any(re.fullmatch(pattern, value) for pattern in patterns)


def _unique_id(key: str) -> str:
    return key.split(" ", 1)[1]


def _fields(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """The fields of two rows that differ (a field only one row has, too)."""
    return sorted(
        name
        for name in before.keys() | after.keys()
        if name not in before or name not in after or after[name] != before[name]
    )


def statistics_of(item: er.RegistryEntry) -> dict[str, Any]:
    """What decides the long-term statistics of an entity, from its registry
    entry (a disabled entity has no state that shows it)."""
    return {
        "unit": item.unit_of_measurement,
        "state_class": (item.capabilities or {}).get("state_class"),
        "device_class": item.original_device_class,
    }


def _both_disabled(before: dict[str, Any], after: dict[str, Any]) -> bool:
    return (
        before.get("disabled_by") is not None and after.get("disabled_by") is not None
    )


def _entity_differences(
    expected: dict[str, Any], actual: dict[str, Any], new: tuple[str, ...]
) -> list[Difference]:
    found = []
    before = {_key(row["platform"], row["unique_id"]): row for row in expected}
    after = {_key(row["platform"], row["unique_id"]): row for row in actual}
    for key, row in before.items():
        if key not in after:
            found.append(Difference("entity_gone", key))
            continue
        found += [
            Difference("entity_changed", key, name, row.get(name), after[key].get(name))
            for name in _fields(row, after[key])
            # The statistics of an enabled entity are in its state.
            if name != STATISTICS or _both_disabled(row, after[key])
        ]
    found += [
        Difference("new_entity", key)
        for key in sorted(after.keys() - before.keys())
        if not _matches(_unique_id(key), new)
    ]
    return found


def _device_differences(
    expected: list[dict[str, Any]], actual: list[dict[str, Any]], new: tuple[str, ...]
) -> list[Difference]:
    found = []
    before = {json.dumps(row["identifiers"]): row for row in expected}
    after = {json.dumps(row["identifiers"]): row for row in actual}
    for key, row in before.items():
        if key not in after:
            found.append(Difference("device_gone", key))
            continue
        found += [
            Difference("device_changed", key, name, row.get(name), after[key].get(name))
            for name in _fields(row, after[key])
        ]
    for key in sorted(after.keys() - before.keys()):
        identifiers = after[key]["identifiers"]
        if not any(_matches(":".join(item), new) for item in identifiers):
            found.append(Difference("new_device", key, after=identifiers))
    return found


def _state_differences(
    expected: dict[str, Any],
    actual: dict[str, Any],
    changed: dict[str, frozenset[str]] | None = None,
) -> list[Difference]:
    found = []
    for key, before in expected.items():
        after = actual.get(key)
        if after is None:
            found.append(Difference("state_gone", key))
            continue
        if after["state"] != before["state"]:
            found.append(
                Difference("state_changed", key, "", before["state"], after["state"])
            )
        for name, value in before["attributes"].items():
            if name not in after["attributes"]:
                found.append(Difference("attribute_gone", key, name, value))
            elif after["attributes"][name] != value and not any(
                name in keys and re.fullmatch(pattern, _unique_id(key))
                for pattern, keys in (changed or {}).items()
            ):
                found.append(
                    Difference(
                        "attribute_changed", key, name, value, after["attributes"][name]
                    )
                )
        allowed = frozenset().union(
            *(
                keys
                for pattern, keys in NEW_ATTRIBUTES.items()
                if re.fullmatch(pattern, _unique_id(key))
            )
        )
        found += [
            Difference("new_attribute", key, name, after=after["attributes"][name])
            for name in sorted(
                after["attributes"].keys() - before["attributes"].keys() - allowed
            )
        ]
    return found


def _write_differences(
    name: str,
    expected: dict[str, Any],
    actual: dict[str, Any],
    entities: set[str],
) -> list[Difference]:
    found = []
    deltas = WRITE_DELTAS.get(name, {})
    for key in sorted((expected.keys() | actual.keys()) & entities):
        before = expected.get(key, {})
        after = actual.get(key, {})
        delta = sum(
            value
            for pattern, value in deltas.items()
            if re.fullmatch(pattern, _unique_id(key))
        )
        for phase in sorted(before.keys() | after.keys() | {"setup", "cycle"}):
            wanted = before.get(phase, 0) + delta
            if after.get(phase, 0) != wanted:
                found.append(
                    Difference("state_writes", key, phase, wanted, after.get(phase, 0))
                )
    return found


def _counted(
    label: str,
    expected: dict[str, int],
    actual: dict[str, int],
    new: tuple[str, ...],
) -> list[Difference]:
    found = [
        Difference("request_count", label, path, count, actual.get(path, 0))
        for path, count in expected.items()
        if actual.get(path, 0) != count
    ]
    found += [
        Difference("request_new", label, path, after=actual[path])
        for path in sorted(actual.keys() - expected.keys())
        if not _matches(path.split(" ", 1)[0], new)
    ]
    return found


def _request_differences(
    channel: str,
    expected: dict[str, Any] | None,
    actual: dict[str, Any] | None,
    new: tuple[str, ...],
    free: tuple[str, ...] = (),
) -> list[Difference]:
    """The requests of one channel. ``new``: new paths allowed for this plant
    (``EXPECTED_NEW``); ``free``: the request patterns of its named
    exceptions, left out of the bulk requests on both sides."""
    if expected is None or actual is None:
        return [] if expected == actual else [Difference("channel_gone", channel)]
    found = []
    for phase in sorted(expected.keys() | actual.keys()):
        before, after = expected.get(phase, {}), actual.get(phase, {})
        block = f"{channel} {phase}"
        for label in sorted(before.keys() | after.keys()):
            old, current = before.get(label), after.get(label)
            if isinstance(old, dict) or isinstance(current, dict):
                found += _counted(f"{block} {label}", old or {}, current or {}, new)
        if "bulks" in before:
            known = set(before.get("reads", {}))

            def kept(path: str, known: set[str] = known) -> bool:
                return (
                    path not in POSITION_FREE
                    and (path in known or not _matches(path, new))
                    and not _matches(path, free)
                )

            def extra(path: str, known: set[str] = known) -> bool:
                new_path = path not in known and _matches(path, new)
                return new_path or _matches(path, free)

            def stripped(bulks: list[list[str]]) -> list[list[str]]:
                rows = [[path for path in bulk if kept(path)] for bulk in bulks]
                return sorted(row for row in rows if row)

            extra_only = sum(
                1
                for bulk in after.get("bulks", [])
                if bulk and all(extra(path) for path in bulk)
            )
            freed_only = sum(
                1
                for bulk in before["bulks"]
                if bulk and all(_matches(path, free) for path in bulk)
            )
            if (
                after.get("bulk_count", 0) - extra_only
                != before["bulk_count"] - freed_only
            ):
                found.append(
                    Difference(
                        "bulk_count",
                        block,
                        before=before["bulk_count"],
                        after=after.get("bulk_count"),
                    )
                )
            if stripped(after.get("bulks", [])) != stripped(before["bulks"]):
                found.append(Difference("bulk_paths", block))
        for label in ("writes", "publish", "platform"):
            if before.get(label) != after.get(label):
                found.append(
                    Difference(
                        "request_log", block, label, before.get(label), after.get(label)
                    )
                )
    return found


def _all_request_differences(
    expected: dict[str, Any],
    actual: dict[str, Any],
    new: tuple[str, ...],
    free: tuple[str, ...],
) -> list[Difference]:
    found: list[Difference] = []
    for channel in sorted(expected.keys() | actual.keys()):
        before = expected.get(channel)
        after = actual.get(channel)
        if isinstance(before, dict) or isinstance(after, dict):
            found += _request_differences(channel, before, after, new, free)
        elif before != after:
            found.append(Difference("channel_changed", channel, "", before, after))
    return found


def _with_capture_roles(expected: dict[str, Any]) -> dict[str, Any]:
    """The golden state of a capture plant with exactly the changes E3 makes
    (see ``CAPTURE_ROLE_PLANTS``); the new entity as on my own K40."""
    changed = copy.deepcopy(expected)
    sensor = changed["states"][CAPTURE_ROLE_SENSOR]
    attributes = sensor["attributes"]
    for item in attributes["heat_generators"]:
        if item["role"] == "other" and item["product_name"] in CAPTURE_ROLES:
            item["role"] = CAPTURE_ROLES[item["product_name"]]
    if attributes["outdoor_unit"] is None:
        attributes["outdoor_unit"] = CAPTURE_OUTDOOR_UNIT
    if attributes["primary"]["outdoor_power_kw"] is None:
        attributes["primary"]["outdoor_power_kw"] = CAPTURE_OUTDOOR_POWER_KW
    own = json.loads(_path("k40_own_cloud").read_text(encoding="utf-8"))
    key = f"sensor {CAPTURE_NEW_ENTITY}"
    row = next(
        item
        for item in own["entities"]
        if (item["platform"], item["unique_id"]) == ("sensor", CAPTURE_NEW_ENTITY)
    )
    # Entity ID and name follow the device of this plant ("Heating").
    generator = next(
        item
        for item in changed["entities"]
        if item["unique_id"] == CAPTURE_ROLE_SENSOR.split(" ", 1)[1]
    )
    prefix = sensor["attributes"]["friendly_name"].removesuffix("Heat generator")
    changed["entities"].append(
        {
            **row,
            "entity_id": generator["entity_id"].removesuffix("heat_generator")
            + "outdoor_unit_software_version",
        }
    )
    state = copy.deepcopy(own["states"][key])
    state["attributes"]["friendly_name"] = prefix + row["original_name"]
    state["attributes"]["hardware_type"] = None
    changed["states"][key] = state
    changed["writes"][key] = dict(own["writes"][key])
    return changed


def _with_number_heat_demand(expected: dict[str, Any]) -> dict[str, Any]:
    """The golden state with the heat demand reported as a number shown as a
    measurement (see ``NUMBER_HEAT_DEMAND_PLANTS``)."""
    changed = copy.deepcopy(expected)
    row = next(
        item
        for item in changed["entities"]
        if _key(item["platform"], item["unique_id"]) == NUMBER_HEAT_DEMAND
    )
    assert row["translation_key"] == "heat_demand"
    assert NUMBER_HEAT_DEMAND not in changed["states"]
    assert NUMBER_HEAT_DEMAND not in changed["writes"]
    row["translation_key"] = None
    state = copy.deepcopy(NUMBER_HEAT_DEMAND_STATE)
    state["attributes"]["friendly_name"] = f"Heating {row['original_name']}"
    changed["states"][NUMBER_HEAT_DEMAND] = state
    changed["writes"][NUMBER_HEAT_DEMAND] = {"cycle": 1, "setup": 1}
    return changed


def for_this_home_assistant(
    expected: dict[str, Any], areas: dict[str, str]
) -> dict[str, Any]:
    """The golden state as the running Home Assistant shows it: without the
    parts an older Home Assistant does not make (see ``HA_TEMPERATURE_UNIT``
    and ``HA_AREA_IN_ENTITY_ID``); unchanged on the recorded version.
    ``areas``: the area of each entity's device in this run (slug)."""
    if HA_AS_RECORDED:
        return expected
    changed = copy.deepcopy(expected)
    for key, state in changed["states"].items():
        domain = key.split(" ", 1)[0]
        if not HA_TEMPERATURE_UNIT.get(domain, True):
            state["attributes"].pop("temperature_unit", None)
    if not HA_AREA_IN_ENTITY_ID:
        for row in changed["entities"]:
            area = areas.get(_key(row["platform"], row["unique_id"]))
            domain, _, object_id = row["entity_id"].partition(".")
            if area and object_id.startswith(f"{area}_"):
                row["entity_id"] = f"{domain}.{object_id.removeprefix(f'{area}_')}"
    return changed


def _fits(wanted: Any, value: Any) -> bool:
    """A value of a rule: anything when unset, a check, or the value itself."""
    if wanted is UNSET:
        return True
    if callable(wanted):
        return bool(wanted(value))
    return bool(value == wanted)


def _allows(rule: Allow, diff: Difference) -> bool:
    """Whether one rule of a named exception covers one difference."""
    if rule.kind == "requests":
        return diff.kind in ("request_count", "request_new") and bool(
            re.fullmatch(rule.pattern, diff.name.split(" ", 1)[0])
        )
    if rule.kind == "new_device":
        return diff.kind == "new_device" and any(
            re.fullmatch(rule.pattern, ":".join(item)) for item in diff.after
        )
    if rule.kind == "changed_device":
        return (
            diff.kind == "device_changed"
            and diff.name == rule.name
            and any(
                re.fullmatch(rule.pattern, ":".join(item))
                for item in json.loads(diff.key)
            )
            and _fits(rule.before, diff.before)
            and _fits(rule.after, diff.after)
        )
    if diff.kind not in ALLOW_KINDS[rule.kind]:
        return False
    platform, _, unique_id = diff.key.partition(" ")
    if rule.platform is not None and platform != rule.platform:
        return False
    if not re.fullmatch(rule.pattern, unique_id):
        return False
    if rule.kind == "removed_entity":
        # The entity, its state and its state writes (none any more).
        return diff.kind != "state_writes" or diff.after == 0
    if rule.name is not None and diff.name != rule.name:
        return False
    if rule.pair is not None and not rule.pair(diff.before, diff.after):
        return False
    return _fits(rule.before, diff.before) and _fits(rule.after, diff.after)


def _compare(
    name: str, expected: dict[str, Any], actual: dict[str, Any], free: tuple[str, ...]
) -> list[Difference]:
    """Everything that differs beyond the allowances (not the named
    exceptions; ``free``: their request patterns, see ``_request_differences``)."""
    expected = for_this_home_assistant(expected, actual.get("areas", {}))
    if name in CAPTURE_ROLE_PLANTS:
        expected = _with_capture_roles(expected)
    if name in NUMBER_HEAT_DEMAND_PLANTS:
        expected = _with_number_heat_demand(expected)
    new = EXPECTED_NEW.get(name, {})
    found = _entity_differences(
        expected["entities"], actual["entities"], new.get("entities", ())
    )
    found += _device_differences(
        expected["devices"], actual["devices"], new.get("devices", ())
    )
    found += _state_differences(
        expected["states"], actual["states"], CHANGED_ATTRIBUTES.get(name)
    )
    known = {_key(row["platform"], row["unique_id"]) for row in expected["entities"]}
    found += _write_differences(name, expected["writes"], actual["writes"], known)
    found += _all_request_differences(
        expected["requests"], actual["requests"], new.get("requests", ()), free
    )
    return found


def _bulk_differences(
    name: str, expected: dict[str, Any], actual: dict[str, Any], free: tuple[str, ...]
) -> int:
    new = EXPECTED_NEW.get(name, {}).get("requests", ())
    return sum(
        diff.kind in ("bulk_count", "bulk_paths")
        for diff in _all_request_differences(
            expected["requests"], actual["requests"], new, free
        )
    )


def differences(
    name: str, expected: dict[str, Any], actual: dict[str, Any]
) -> list[str]:
    """Everything that differs beyond the allowances and the named exceptions
    of this plant, as readable lines. A difference covered by more than one
    named exception, and a rule of a named exception that covers nothing on
    this plant, are differences too."""
    exceptions = [item for item in NAMED_EXCEPTIONS if name in item.plants]
    rules = [(item, rule) for item in exceptions for rule in item.allows]
    patterns = [rule.pattern if rule.kind == "requests" else None for _, rule in rules]
    free = tuple(pattern for pattern in patterns if pattern is not None)
    used: set[int] = set()
    kept: list[Difference] = []
    lines: list[str] = []
    for diff in _compare(name, expected, actual, free):
        owners = [index for index, (_, rule) in enumerate(rules) if _allows(rule, diff)]
        used.update(owners)
        entries = sorted({rules[index][0].entry for index in owners})
        if not owners:
            kept.append(diff)
        elif len({id(rules[index][0]) for index in owners}) > 1:
            lines.append(
                f"more than one named exception ({', '.join(entries)}): {_line(diff)}"
            )
    # A request pattern is used when it covers a read, or when the bulk
    # requests compare otherwise without it (it moved paths between them).
    bulks = _bulk_differences(name, expected, actual, free)
    for index, pattern in enumerate(patterns):
        if pattern is None or index in used:
            continue
        rest = tuple(
            other
            for position, other in enumerate(patterns)
            if other is not None and position != index
        )
        if _bulk_differences(name, expected, actual, rest) != bulks:
            used.add(index)
    for index, (item, rule) in enumerate(rules):
        if index not in used:
            lines.append(
                f"named exception {item.entry} covers nothing: {rule.kind} "
                f"{rule.pattern}" + (f" {rule.name}" if rule.name else "")
            )
    return _lines(kept) + lines


def _path(name: str) -> Path:
    return GOLDEN / f"{name}.json"


def _write(name: str, golden: dict[str, Any]) -> None:
    text = json.dumps(golden, indent=1, sort_keys=True, ensure_ascii=False)
    GOLDEN.mkdir(exist_ok=True)
    _path(name).write_bytes((text + "\n").encode("utf-8"))


def add_statistics(expected: dict[str, Any], actual: dict[str, Any]) -> int:
    """STATS nit 1: the statistics of each entity disabled in both whose
    golden row has none yet, from the actual row; nothing else changes.
    Returns how many rows got them."""
    after = {_key(row["platform"], row["unique_id"]): row for row in actual["entities"]}
    added = 0
    for row in expected["entities"]:
        current = after.get(_key(row["platform"], row["unique_id"]))
        if STATISTICS in row or current is None or not _both_disabled(row, current):
            continue
        row[STATISTICS] = current[STATISTICS]
        added += 1
    return added


# OA-11c: the plants of the Open Web API are recorded with their package.
_OPEN_WEB_API_PROVENANCE: dict[str, Any] = {
    "recorded_at": "OA-11c",
    "recorded_on": "2026-12-29",
    "procedure": "tests/test_x40_golden.py: setup with the first discovery and "
    "the new start of the source (test clock in steps of 5 s for 120 s, state "
    "writes not recorded), then one coordinator cycle one hour later; wall "
    "clock frozen at " + FROZEN,
}


def _provenance(plant: Plant) -> dict[str, Any]:
    source = plant.source.split(" ")[0]
    stated: dict[str, Any] = {}
    if source.endswith(".json") and (FIXTURES / source).exists():
        stated = _fixture(source).get("provenance", {})
    return {
        "kind": "test_snapshot",
        "physical_device_verified": False,
        "recorded_at": RECORDED_AT,
        "recorded_on": "2026-11-22",
        "plant": plant.describe,
        "source": plant.source,
        "device_class": f"{plant.kind}:"
        + (plant.gateway.device_type or plant.gateway.model or "unspecified"),
        "firmware": stated.get("firmware"),
        "procedure": "tests/test_x40_golden.py: setup with the first discovery, "
        "then one coordinator cycle one hour later; wall clock frozen at " + FROZEN,
        "normalisation": "entry ID and managed-entry IDs replaced; request metric "
        "response times marked <volatile>",
        **(_OPEN_WEB_API_PROVENANCE if plant.kind == "open_web_api" else {}),
    }


# ---------------------------------------------------------------------- tests
@pytest.mark.parametrize("name", sorted(GOLDEN_PLANTS))
@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_plant_matches_the_state_before_the_plant_model(
    hass: HomeAssistant,
    freezer: Any,
    caplog: pytest.LogCaptureFixture,
    request: pytest.FixtureRequest,
    name: str,
) -> None:
    freezer.move_to(FROZEN)
    plant = GOLDEN_PLANTS[name]
    if plant.kind == "open_web_api":
        # The simulated Open Web API answers on 127.0.0.1.
        request.getfixturevalue("socket_enabled")
    actual = await build_snapshot(hass, plant)
    # Home Assistant adds every entity of the plant: none is refused, for
    # example a sensor with a unit and the device class enum.
    refused = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("Error adding entity")
    ]
    assert not refused, f"{name}:\n" + "\n".join(refused)
    # The detected feature is what this Home Assistant shows: every climate
    # and water heater shows the temperature unit exactly when it is detected.
    for key, state in actual["states"].items():
        domain = key.split(" ", 1)[0]
        if domain in HA_TEMPERATURE_UNIT:
            shown = "temperature_unit" in state["attributes"]
            assert shown is HA_TEMPERATURE_UNIT[domain], f"{key}: temperature_unit"
    if UPDATE:
        assert HA_AS_RECORDED, "record only on the Home Assistant of the golden files"
        _write(name, {"provenance": _provenance(plant), **actual})
        pytest.fail(f"{name}: golden file written; run again without X40_GOLDEN_UPDATE")
    expected = json.loads(_path(name).read_text(encoding="utf-8"))
    if ADD_STATISTICS and (added := add_statistics(expected, actual)):
        assert HA_AS_RECORDED, "record only on the Home Assistant of the golden files"
        _write(name, expected)
        pytest.fail(
            f"{name}: statistics of {added} disabled entities added; run again"
            " without X40_GOLDEN_STATISTICS"
        )
    found = differences(name, expected, actual)
    assert not found, f"{name}:\n" + "\n".join(found)
    # Every heat generator sensor of every plant keeps to contract 1.
    for key, state in actual["states"].items():
        if key.endswith(":heat_generator"):
            check_contract(state["attributes"])


@pytest.mark.parametrize(
    ("inventory", "main", "control", "slow"), [(True, 25, 40, 90), (False, 35, 50, 240)]
)
@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_ol_capture_plans_by_the_published_local_inventory(
    hass: HomeAssistant,
    freezer: Any,
    request: pytest.FixtureRequest,
    inventory: bool,
    main: int,
    control: int,
    slow: int,
) -> None:
    """PREMERGE-J1: k40_open_web_api_local measures the settled OL plan, the
    one after the local source published its inventory (B2 of OA-5a-N4):
    without the paired readings it gives, but with the ones the cloud reads
    anyway (the cloud copies a control or a calculation reads, the adjustable
    ones), the main readings every 25 min, the controls every 40 min and the
    energy and slow readings every 90 min. Without the published inventory
    the same capture shows the careful plan that counts every paired reading
    (main readings every 35 min, controls every 50 min, energy and slow
    every 4 h)."""
    from custom_components.bosch_buderus_heating import managed_open_web_api
    from custom_components.bosch_buderus_heating.poll_group import PollGroup

    freezer.move_to(FROZEN)
    request.getfixturevalue("socket_enabled")
    plant = GOLDEN_PLANTS["k40_open_web_api_local"]
    plant = replace(plant, options={**plant.options, "local_inventory": inventory})
    source_class = managed_open_web_api.OpenWebApiSource
    original = source_class.read_plan
    plans: list[Any] = []

    def read_plan(self: Any, gateway: Gateway, counts: Any = None) -> Any:
        plan = original(self, gateway, counts)
        plans.append(plan)
        return plan

    with patch.object(source_class, "read_plan", read_plan):
        await build_snapshot(hass, plant)
    intervals = plans[-1].intervals
    assert intervals[PollGroup.FAST] == timedelta(minutes=main)
    assert intervals[PollGroup.CONTROL] == timedelta(minutes=control)
    assert intervals[PollGroup.ENERGY] == timedelta(minutes=slow)
    assert intervals[PollGroup.SLOW] == timedelta(minutes=slow)


def test_every_plant_has_its_golden_file_and_nothing_else() -> None:
    files = {path.stem for path in GOLDEN.glob("*.json")}
    assert files == set(GOLDEN_PLANTS)


def test_the_k40_plants_differ_only_through_named_exceptions() -> None:
    """No allowance by plant names a K40 plant, and the allowances for every
    plant stay what the plant model set (heat generator keys, ``/system/info``
    in any bulk request, the response time). Anything else a K40 plant may
    show is a named exception; the capture exception E3 stays as it is."""
    assert not [name for name in EXPECTED_NEW if name.startswith("k40")]
    assert not [name for name in CHANGED_ATTRIBUTES if name.startswith("k40")]
    assert not [name for name in NUMBER_HEAT_DEMAND_PLANTS if name.startswith("k40")]
    assert not [name for name in WRITE_DELTAS if name.startswith("k40")]
    assert set(NUMBER_HEAT_DEMAND_PLANTS) <= set(PLANTS)
    assert set(EXPECTED_NEW) <= set(PLANTS)
    assert set(WRITE_DELTAS) <= set(PLANTS)
    for allowance in EXPECTED_NEW.values():
        assert set(allowance) <= {"entities", "devices", "requests"}
    assert set(NEW_ATTRIBUTES) == {r".*:heat_generator"}
    assert frozenset({"/system/info"}) == POSITION_FREE
    assert VOLATILE_STATES == (
        r".*:request_metrics:pointt_api_response_time_last_hour",
    )
    assert not VOLATILE


def test_the_x67_and_x94_3_rows_touch_only_the_boost_on_the_k40() -> None:
    """X67, X94.3: on the K40 plants only the boost switch and the boost
    duration of circuit 1 and its climate change; the local view keeps its
    state, and circuit 1 of the K40 has no other row of X94.1 any more."""
    rows = [
        row
        for row in NAMED_EXCEPTIONS
        if row.entry in ("X67", "X94.3")
        and any(p.startswith("k40") for p in row.plants)
    ]
    assert {plant for row in rows for plant in row.plants} == {
        "k40_cloud",
        "k40_own_cloud",
        "k40_cloud_local",
    }
    assert {rule.pattern for row in rows for rule in row.allows} == {
        r"gateway-one:heatingCircuits:hc1:boost(?:Mode|Duration):control",
        r"gateway-one:heatingCircuits:hc1:climate",
    }
    assert not [
        row
        for row in NAMED_EXCEPTIONS
        if row.entry == "X94.1" and any(p.startswith("k40") for p in row.plants)
    ]


def test_the_named_exceptions_are_narrow_and_named() -> None:
    """Each row: a work item ID, existing plants, rules of a known kind with
    the fields the kind needs; ``removed_entity`` only for the HMI800 plant and
    its three controls; one row per work item and plant."""
    seen: set[tuple[str, str]] = set()
    for item in NAMED_EXCEPTIONS:
        _check_exception(item, seen)


def _check_exception(item: GoldenException, seen: set[tuple[str, str]]) -> None:
    assert re.fullmatch(WORK_ITEM, item.entry), item.entry
    assert item.why.strip(), item.entry
    assert item.plants, item.entry
    assert item.plants <= set(PLANTS), (item.entry, item.plants - set(PLANTS))
    for plant in item.plants:
        assert (item.entry, plant) not in seen, (item.entry, plant)
        seen.add((item.entry, plant))
    assert item.allows, item.entry
    for rule in item.allows:
        _check_rule(item, rule)


def _check_rule(item: GoldenException, rule: Allow) -> None:
    where = (item.entry, rule)
    assert rule.kind in ALLOW_KINDS, where
    re.compile(rule.pattern)
    named = rule.kind in (
        "new_attribute",
        "changed_attribute",
        "changed_entity",
        "changed_device",
        "changed_writes",
        "removed_attribute",
    )
    assert (rule.name is not None) is named, where
    if rule.kind.startswith("changed_"):
        assert rule.before is not UNSET, where
        assert rule.after is not UNSET, where
    elif rule.kind != "new_attribute":
        assert rule.before is UNSET, where
        assert rule.after is UNSET, where
    else:
        assert rule.before is UNSET, where
    if rule.kind in ("new_device", "requests", "changed_device"):
        assert rule.platform is None, where
    if rule.kind == "removed_entity":
        removable = {REMOVABLE_PLANT: REMOVABLE_ENTITIES, **REMOVABLE_ELSEWHERE}
        assert len(item.plants) == 1, where
        (plant,) = item.plants
        assert rule.pattern in removable.get(plant, frozenset()), where
        # Elsewhere one platform only: never an entity of another platform
        # with the same unique ID.
        assert plant == REMOVABLE_PLANT or rule.platform is not None, where


def test_the_removable_entities_are_controls_of_the_hmi800_plant() -> None:
    golden = json.loads(_path(REMOVABLE_PLANT).read_text(encoding="utf-8"))
    unique_ids = {row["unique_id"] for row in golden["entities"]}
    assert unique_ids >= REMOVABLE_ENTITIES


def test_the_capture_exception_covers_the_two_capture_plants_only() -> None:
    """E3: only the plants of the capture with blanked hardware types, and
    only towards what my own K40 with hardware types shows."""
    assert frozenset({"k40_cloud", "k40_cloud_local"}) == CAPTURE_ROLE_PLANTS
    assert "k40_own_cloud" not in CAPTURE_ROLE_PLANTS
    assert "k40_local_view" not in CAPTURE_ROLE_PLANTS
    own = json.loads(_path("k40_own_cloud").read_text(encoding="utf-8"))
    attributes = own["states"][CAPTURE_ROLE_SENSOR]["attributes"]
    assert {
        item["product_name"]: item["role"] for item in attributes["heat_generators"]
    } == CAPTURE_ROLES
    assert attributes["outdoor_unit"] == CAPTURE_OUTDOOR_UNIT
    assert attributes["primary"]["outdoor_power_kw"] == CAPTURE_OUTDOOR_POWER_KW
    for name in CAPTURE_ROLE_PLANTS:
        before = json.loads(_path(name).read_text(encoding="utf-8"))
        # The golden files themselves keep the state before E3.
        assert {
            item["role"]
            for item in before["states"][CAPTURE_ROLE_SENSOR]["attributes"][
                "heat_generators"
            ]
        } == {"other"}
        assert f"sensor {CAPTURE_NEW_ENTITY}" not in before["states"]


@pytest.mark.usefixtures("recorded_home_assistant", "without_named_exceptions")
def test_the_capture_exception_allows_nothing_else() -> None:
    """Another role, another value or the same change on another K40 plant
    is still a difference."""
    for name in ("k40_own_cloud", "k40_local_view"):
        golden = json.loads(_path(name).read_text(encoding="utf-8"))
        changed = copy.deepcopy(golden)
        (sensor,) = (key for key in golden["states"] if key.endswith(":heat_generator"))
        changed["states"][sensor]["attributes"]["known"] = "X"
        assert differences(name, golden, changed) == [
            f"attribute changed: {sensor}: known"
        ]
    golden = json.loads(_path("k40_cloud").read_text(encoding="utf-8"))
    allowed = _with_capture_roles(golden)
    assert differences("k40_cloud", golden, allowed) == []
    wrong = copy.deepcopy(allowed)
    wrong["states"][CAPTURE_ROLE_SENSOR]["attributes"]["heat_generators"][0]["role"] = (
        "boiler"
    )
    assert differences("k40_cloud", golden, wrong) == [
        f"attribute changed: {CAPTURE_ROLE_SENSOR}: heat_generators"
    ]
    wrong = copy.deepcopy(allowed)
    wrong["states"][f"sensor {CAPTURE_NEW_ENTITY}"]["state"] = "1.0"
    assert differences("k40_cloud", golden, wrong) == [
        f"state changed: sensor {CAPTURE_NEW_ENTITY}: "
        f"{allowed['states'][f'sensor {CAPTURE_NEW_ENTITY}']['state']!r} -> '1.0'"
    ]
    wrong = copy.deepcopy(allowed)
    wrong["states"][CAPTURE_ROLE_SENSOR]["attributes"]["primary"]["family"] = "x"
    assert differences("k40_cloud", golden, wrong) == [
        f"attribute changed: {CAPTURE_ROLE_SENSOR}: primary"
    ]


@pytest.fixture
def without_named_exceptions() -> Iterator[None]:
    """Tests of the other allowances: whatever the table names later."""
    with patch(f"{__name__}.NAMED_EXCEPTIONS", ()):
        yield


@pytest.fixture
def recorded_home_assistant() -> Iterator[None]:
    """Tests that compare golden files with each other: as recorded."""
    with _home_assistant(recorded=True):
        yield


@contextmanager
def _home_assistant(recorded: bool) -> Iterator[None]:
    """Compare as on the recorded Home Assistant, or as on an older one."""
    with (
        patch.dict(HA_TEMPERATURE_UNIT, dict.fromkeys(HA_TEMPERATURE_UNIT, recorded)),
        patch(f"{__name__}.HA_AREA_IN_ENTITY_ID", recorded),
        patch(f"{__name__}.HA_AS_RECORDED", recorded),
    ):
        yield


@pytest.mark.usefixtures("without_named_exceptions")
def test_an_older_home_assistant_differs_only_in_its_own_parts() -> None:
    """Without the two features exactly their parts are taken out; every
    other difference stays one, also on an older Home Assistant."""
    golden = json.loads(_path("rrc_ct200").read_text(encoding="utf-8"))
    units = [
        key
        for key, state in golden["states"].items()
        if key.split(" ", 1)[0] in ("climate", "water_heater")
        and "temperature_unit" in state["attributes"]
    ]
    assert units
    entity = next(row for row in golden["entities"] if row["entity_id"].count("_") >= 2)
    domain, _, object_id = entity["entity_id"].partition(".")
    area, _, rest = object_id.partition("_")
    key = _key(entity["platform"], entity["unique_id"])
    # The same plant as an older Home Assistant shows it.
    older = copy.deepcopy(golden)
    for unit in units:
        del older["states"][unit]["attributes"]["temperature_unit"]
    next(row for row in older["entities"] if row["unique_id"] == entity["unique_id"])[
        "entity_id"
    ] = f"{domain}.{rest}"
    older["areas"] = {key: area}
    with _home_assistant(recorded=True):
        assert differences("rrc_ct200", golden, golden) == []
        found = differences("rrc_ct200", golden, older)
        assert f"entity changed: {key}: entity_id" in found
        assert {f"attribute gone: {unit}: temperature_unit" for unit in units} <= set(
            found
        )
    with _home_assistant(recorded=False):
        assert differences("rrc_ct200", golden, older) == []
        # Another area, another attribute or another unit stays a difference.
        wrong = copy.deepcopy(older)
        wrong["areas"] = {key: "other"}
        assert differences("rrc_ct200", golden, wrong) == [
            f"entity changed: {key}: entity_id"
        ]
        wrong = copy.deepcopy(older)
        attributes = wrong["states"][units[0]]["attributes"]
        name = next(item for item in sorted(attributes) if item != "friendly_name")
        attributes[name] = "changed"
        assert differences("rrc_ct200", golden, wrong) == [
            f"attribute changed: {units[0]}: {name}"
        ]
        wrong = copy.deepcopy(older)
        wrong["states"][units[0]]["attributes"]["temperature_unit"] = "°F"
        assert differences("rrc_ct200", golden, wrong) == [
            f"new attributes: {units[0]}: temperature_unit"
        ]


def test_the_allowances_start_empty_or_name_planned_keys() -> None:
    """Only the keys the plant model adds to the heat generator sensor, and
    the keys of 0.9.1 to 0.9.3-beta.5 its contract 1 always shows."""
    planned = {
        "contract_version",
        "state_basis",
        "plant_kind",
        "plant_kind_evidence",
        "fuel",
        "cascade",
        "components",
        "components_source",
        "components_table_version",
        # Contract 1 always has every key: a sensor without a named module
        # showed only heat_source_type and known before.
        "heat_generators",
        "primary",
        "outdoor_unit",
        "source",
        "table_version",
        "known",
        "heat_source_type",
    }
    for pattern, keys in NEW_ATTRIBUTES.items():
        assert pattern == r".*:heat_generator", pattern
        assert keys <= planned


@pytest.mark.usefixtures("without_named_exceptions")
def test_the_comparison_finds_each_kind_of_difference() -> None:
    """The comparison itself, on a small constructed snapshot."""
    base: dict[str, Any] = {
        "entities": [
            {"platform": "sensor", "unique_id": "gw:a", "entity_id": "sensor.a"},
            {
                "platform": "sensor",
                "unique_id": "gw:heat_generator",
                "entity_id": "sensor.h",
            },
        ],
        "devices": [{"identifiers": [["d", "gw"]], "name": "Heating"}],
        "states": {
            "sensor gw:a": {"state": "1", "attributes": {"unit": "C"}},
            "sensor gw:heat_generator": {"state": "X", "attributes": {"known": True}},
        },
        "writes": {"sensor gw:a": {"setup": 1}},
        "requests": {
            "cloud": {
                "setup": {
                    "reads": {"/a": 1, "/system/info": 1},
                    "bulk_count": 2,
                    "bulks": [["/a"], ["/b", "/system/info"]],
                },
            },
            "local": None,
        },
    }
    base["requests"]["cloud"]["setup"]["reads"]["/b"] = 1
    assert differences("k40_own_cloud", base, copy.deepcopy(base)) == []
    changed = copy.deepcopy(base)
    changed["entities"].pop(0)
    changed["states"]["sensor gw:heat_generator"]["attributes"]["plant_kind"] = None
    changed["states"]["sensor gw:heat_generator"]["state"] = "Y"
    changed["writes"]["sensor gw:a"] = {"setup": 2}
    changed["requests"]["cloud"]["setup"]["reads"]["/c"] = 1
    changed["devices"][0]["name"] = "Other"
    # The comparison itself, without the allowances of the plant model.
    with patch.dict(NEW_ATTRIBUTES, {}, clear=True):
        found = differences("k40_own_cloud", base, changed)
    assert "entity gone: sensor gw:a" in found
    assert "new attributes: sensor gw:heat_generator: plant_kind" in found
    assert "state changed: sensor gw:heat_generator: 'X' -> 'Y'" in found
    assert "state writes: sensor gw:a: setup: 2 instead of 1" in found
    assert "cloud setup reads: new /c" in found
    assert any(line.startswith("device changed:") for line in found)
    # /system/info may move to another bulk request (I3), nothing else.
    moved = copy.deepcopy(base)
    moved["requests"]["cloud"]["setup"]["bulks"] = [["/a", "/system/info"], ["/b"]]
    assert differences("k40_own_cloud", base, moved) == []
    regrouped = copy.deepcopy(base)
    regrouped["requests"]["cloud"]["setup"]["bulks"] = [["/a", "/b", "/system/info"]]
    regrouped["requests"]["cloud"]["setup"]["bulk_count"] = 1
    assert differences("k40_own_cloud", base, regrouped) == [
        "cloud setup bulk requests: 1 instead of 2",
        "cloud setup bulk requests: other paths together",
    ]
    with patch.dict(NEW_ATTRIBUTES, {r".*:heat_generator": frozenset({"plant_kind"})}):
        allowed = copy.deepcopy(base)
        allowed["states"]["sensor gw:heat_generator"]["attributes"]["plant_kind"] = None
        assert differences("k40_own_cloud", base, allowed) == []
    with patch.dict(WRITE_DELTAS, {"k40_own_cloud": {"gw:a": 1}}):
        assert differences("k40_own_cloud", base, base) == [
            "state writes: sensor gw:a: cycle: 0 instead of 1",
            "state writes: sensor gw:a: setup: 1 instead of 2",
        ]
    with patch.dict(
        EXPECTED_NEW, {"rrc_ct200": {"entities": (r"gw:new",), "requests": (r"/c",)}}
    ):
        grown = copy.deepcopy(base)
        grown["entities"].append(
            {"platform": "sensor", "unique_id": "gw:new", "entity_id": "sensor.n"}
        )
        grown["requests"]["cloud"]["setup"]["reads"]["/c"] = 1
        grown["requests"]["cloud"]["setup"]["bulks"].append(["/c"])
        grown["requests"]["cloud"]["setup"]["bulk_count"] = 3
        assert differences("rrc_ct200", base, grown) == []
        assert differences("rrc_tc100", base, grown) == [
            "new entity: sensor gw:new",
            "cloud setup reads: new /c",
            "cloud setup bulk requests: 3 instead of 2",
            "cloud setup bulk requests: other paths together",
        ]


# ----------------------------------------------------------- named exceptions
_PROGRAM = "gateway-one:heatingCircuits:hc1:activeSwitchProgram:control"
_DURATION = "number gw:dhw1:chargeDuration:control"


def _small() -> dict[str, Any]:
    """A small constructed snapshot for the named exceptions."""
    return {
        "entities": [
            {
                "platform": "number",
                "unique_id": "gw:dhw1:chargeDuration:control",
                "entity_id": "number.d",
                "translation_key": None,
            },
            {
                "platform": "select",
                "unique_id": _PROGRAM,
                "entity_id": "select.p",
                "translation_key": None,
            },
        ],
        "devices": [{"identifiers": [["d", "gw"]], "name": "Heating"}],
        "states": {
            _DURATION: {"state": "60.0", "attributes": {"min": 60.0, "step": 15}},
            f"select {_PROGRAM}": {"state": "A", "attributes": {"options": ["A"]}},
        },
        "writes": {_DURATION: {"setup": 1}, f"select {_PROGRAM}": {"setup": 1}},
        "requests": {
            "cloud": {
                "setup": {
                    "reads": {"/a": 1, "/b": 1, "/live": 1},
                    "bulk_count": 2,
                    "bulks": [["/a", "/live"], ["/b"]],
                },
            },
            "local": None,
        },
    }


_TIME = "gw:dhw1:thermalDisinfect:time"
_MINUTES = {"unit": "min", "state_class": "measurement", "device_class": "duration"}
_CLOCK = {"unit": None, "state_class": None, "device_class": None}


def _with_disabled(statistics: dict[str, Any] | None) -> dict[str, Any]:
    """The small snapshot with a disabled sensor (no state)."""
    snapshot = _small()
    row = {
        "platform": "sensor",
        "unique_id": _TIME,
        "entity_id": "sensor.t",
        "translation_key": None,
        "disabled_by": "integration",
    }
    if statistics is not None:
        row[STATISTICS] = statistics
    snapshot["entities"].append(row)
    return snapshot


def _compare_statistics(base: dict[str, Any]) -> None:
    assert differences("rrc_dhw", base, copy.deepcopy(base)) == []
    changed = f"entity changed: sensor {_TIME}: statistics"
    assert differences("rrc_dhw", base, _with_disabled(_CLOCK)) == [changed]
    # Enabled now: its state shows them; the change is the enabled entity.
    enabled = _with_disabled(None)
    enabled["entities"][-1]["disabled_by"] = None
    assert differences("rrc_dhw", base, enabled) == [
        f"entity changed: sensor {_TIME}: disabled_by"
    ]
    assert differences("rrc_dhw", enabled, base) == [
        f"entity changed: sensor {_TIME}: disabled_by"
    ]
    # A disabled entity whose golden row has none yet is a difference.
    assert differences("rrc_dhw", _with_disabled(None), base) == [changed]


def test_the_statistics_of_a_disabled_entity_are_compared() -> None:
    """STATS nit 1: unit, state class and device class of a disabled entity
    (it has no state that would show them)."""
    base = _with_disabled(_MINUTES)
    with _named():
        _compare_statistics(base)
    # A change of them is a named exception.
    clock = GoldenException(
        "X1",
        frozenset({"rrc_dhw"}),
        (
            Allow(
                "changed_entity",
                _TIME,
                name=STATISTICS,
                before=_MINUTES,
                after=_CLOCK,
            ),
        ),
        "The start time is a time of day.",
    )
    with _named(clock):
        assert differences("rrc_dhw", base, _with_disabled(_CLOCK)) == []
        assert differences("rrc_dhw", base, _with_disabled({**_CLOCK, "unit": "h"}))
    # X40_GOLDEN_STATISTICS adds only what is missing.
    unrecorded = _with_disabled(None)
    assert add_statistics(unrecorded, base) == 1
    assert unrecorded == base
    assert add_statistics(unrecorded, _with_disabled(_CLOCK)) == 0
    assert unrecorded == base
    enabled = _with_disabled(None)
    enabled["entities"][-1]["disabled_by"] = None
    assert add_statistics(_with_disabled(None), enabled) == 0


def _step(value: int) -> dict[str, Any]:
    changed = _small()
    changed["states"][_DURATION]["attributes"]["step"] = value
    return changed


_STEP = GoldenException(
    "P09.2",
    frozenset({"k40_own_cloud", "k40_local_view"}),
    (
        Allow(
            "changed_attribute",
            r"gw:dhw1:chargeDuration:control",
            name="step",
            before=15,
            after=60,
        ),
    ),
    "Extra hot water in full hours.",
)


def _named(*rows: GoldenException) -> Any:
    return patch(f"{__name__}.NAMED_EXCEPTIONS", rows)


def test_a_named_exception_covers_its_change_on_its_plants_only() -> None:
    base = _small()
    with _named(_STEP):
        assert differences("k40_own_cloud", base, _step(60)) == []
        assert differences("k40_local_view", base, _step(60)) == []
        # Not on another plant, not with another value, not another attribute.
        assert differences("rrc_tc100", base, _step(60)) == [
            f"attribute changed: {_DURATION}: step"
        ]
        wrong = _step(60)
        wrong["states"][_DURATION]["attributes"]["min"] = 15.0
        assert differences("k40_own_cloud", base, wrong) == [
            f"attribute changed: {_DURATION}: min"
        ]
        dead = (
            "named exception P09.2 covers nothing: changed_attribute "
            "gw:dhw1:chargeDuration:control step"
        )
        assert differences("k40_own_cloud", base, _step(30)) == [
            f"attribute changed: {_DURATION}: step",
            dead,
        ]
        # The same old and new value in another attribute stays a difference.
        before = _small()
        before["states"][_DURATION]["attributes"]["min"] = 15
        after = copy.deepcopy(before)
        after["states"][_DURATION]["attributes"]["min"] = 60
        assert differences("k40_own_cloud", before, after) == [
            f"attribute changed: {_DURATION}: min",
            dead,
        ]
        # Another old value: a difference too.
        assert differences("k40_own_cloud", _step(30), _step(60)) == [
            f"attribute changed: {_DURATION}: step",
            dead,
        ]
        # A rule that covers nothing on one of its plants fails that plant.
        assert differences("k40_own_cloud", base, base) == [dead]
    # A check instead of a value.
    checked = replace(
        _STEP, allows=(replace(_STEP.allows[0], after=lambda value: value % 60 == 0),)
    )
    with _named(checked):
        assert differences("k40_own_cloud", base, _step(120)) == []
        assert differences("k40_own_cloud", base, _step(90))[0] == (
            f"attribute changed: {_DURATION}: step"
        )


def test_a_difference_two_named_exceptions_cover_fails() -> None:
    other = replace(_STEP, entry="P10.1", why="Another work item.")
    with _named(_STEP, other):
        assert differences("k40_own_cloud", _small(), _step(60)) == [
            "more than one named exception (P09.2, P10.1): "
            f"attribute changed: {_DURATION}: step"
        ]
    # Two rules of one row may cover the same difference.
    twice = replace(_STEP, allows=(_STEP.allows[0], replace(_STEP.allows[0], after=60)))
    with _named(twice):
        assert differences("k40_own_cloud", _small(), _step(60)) == []


def test_each_kind_of_named_exception() -> None:
    base = _small()
    holiday = {
        "platform": "binary_sensor",
        "unique_id": "gw:heatingCircuits:hc1:holiday_active",
        "entity_id": "binary_sensor.h",
    }
    grown = copy.deepcopy(base)
    grown["entities"].append(holiday)
    grown["devices"].append({"identifiers": [["d", "gw:hc1"]], "name": "Circuit"})
    grown["states"][_DURATION]["attributes"]["hot_water_type"] = "cylinder"
    grown["states"][_DURATION]["state"] = "120.0"
    grown["entities"][0]["translation_key"] = "extra_hot_water_duration"
    rows = (
        GoldenException(
            "P08.6",
            frozenset({"k40_own_cloud"}),
            (
                Allow(
                    "new_entity",
                    r"gw:(?:heatingCircuits|dhwCircuits):[^:]+:holiday_active",
                    platform="binary_sensor",
                ),
                Allow("new_device", r"d:gw:hc\d"),
            ),
            "Holiday per circuit.",
        ),
        GoldenException(
            "P04.5",
            frozenset({"k40_own_cloud"}),
            (
                Allow(
                    "new_attribute",
                    r"gw:dhw1:chargeDuration:control",
                    name="hot_water_type",
                    after="cylinder",
                ),
                Allow(
                    "changed_state",
                    r"gw:dhw1:chargeDuration:control",
                    before="60.0",
                    after="120.0",
                ),
                Allow(
                    "changed_entity",
                    r"gw:dhw1:chargeDuration:control",
                    name="translation_key",
                    before=None,
                    after="extra_hot_water_duration",
                ),
            ),
            "Values of the hot water circuit.",
        ),
    )
    with _named(*rows):
        assert differences("k40_own_cloud", base, grown) == []
        # The new entity on another platform, another value: still differences.
        wrong = copy.deepcopy(grown)
        wrong["entities"][-1] = {**holiday, "platform": "sensor"}
        wrong["states"][_DURATION]["attributes"]["hot_water_type"] = "combi"
        assert differences("k40_own_cloud", base, wrong) == [
            "new entity: sensor gw:heatingCircuits:hc1:holiday_active",
            f"new attributes: {_DURATION}: hot_water_type",
            "named exception P08.6 covers nothing: new_entity "
            "gw:(?:heatingCircuits|dhwCircuits):[^:]+:holiday_active",
            "named exception P04.5 covers nothing: new_attribute "
            "gw:dhw1:chargeDuration:control hot_water_type",
        ]
    with _named():
        assert differences("k40_own_cloud", base, grown) == [
            f"entity changed: {_DURATION}: translation_key",
            "new entity: binary_sensor gw:heatingCircuits:hc1:holiday_active",
            'new device: [["d", "gw:hc1"]]',
            f"state changed: {_DURATION}: '60.0' -> '120.0'",
            f"new attributes: {_DURATION}: hot_water_type",
        ]


@pytest.mark.usefixtures("recorded_home_assistant")
def test_the_example_of_the_docstring_on_the_k40_golden_files() -> None:
    """The example row on the real files: exactly the step, nothing else."""
    entity = "gateway-one:dhwCircuits:dhw1:chargeDuration:control"
    row = GoldenException(
        "P09.2",
        frozenset({"k40_own_cloud", "k40_cloud", "k40_cloud_local"}),
        (Allow("changed_attribute", entity, name="step", before=15, after=60),),
        "Extra hot water is set in full hours.",
    )
    for name in sorted(row.plants):
        golden = json.loads(_path(name).read_text(encoding="utf-8"))
        run = _with_capture_roles(golden) if name in CAPTURE_ROLE_PLANTS else golden
        changed = copy.deepcopy(run)
        attributes = changed["states"][f"number {entity}"]["attributes"]
        attributes["step"] = 60
        with _named(row):
            assert differences(name, golden, changed) == [], name
            attributes["max"] = 2820.0
            assert differences(name, golden, changed) == [
                f"attribute changed: number {entity}: max"
            ], name
        with _named():
            attributes["max"] = 2880.0
            assert differences(name, golden, changed) == [
                f"attribute changed: number {entity}: step"
            ], name


def test_the_full_hours_rows_cover_the_duration_step_only() -> None:
    """P09.2 (U-22 a): on the K40 only the step of the extra hot water
    duration, 15 -> 60, on the three cloud plants; on the HMI800 fixture the
    step and the minimum. Its limits on the K40 stay forbidden."""
    rows = [row for row in NAMED_EXCEPTIONS if row.entry == "P09.2"]
    assert len(rows) == 2
    k40, hmi800 = rows
    assert k40.plants == frozenset({"k40_own_cloud", "k40_cloud", "k40_cloud_local"})
    assert hmi800.plants == frozenset({REMOVABLE_PLANT})
    entity = r"gateway-one:dhwCircuits:dhw1:chargeDuration:control"
    assert k40.allows == (
        Allow("changed_attribute", entity, name="step", before=15, after=60),
    )
    assert {(allow.name, allow.before, allow.after) for allow in hmi800.allows} == {
        ("step", 15, 60),
        ("min", 15, 60),
    }
    base = _small()
    small = r"gw:dhw1:chargeDuration:control"
    k40_row = replace(k40, allows=(replace(k40.allows[0], pattern=small),))
    with _named(k40_row):
        assert differences("k40_own_cloud", base, _step(60)) == []
        wrong = _step(60)
        wrong["states"][_DURATION]["attributes"]["min"] = 15.0
        assert differences("k40_own_cloud", base, wrong) == [
            f"attribute changed: {_DURATION}: min"
        ]
        wrong = _step(60)
        wrong["states"][_DURATION]["attributes"]["max"] = 2820.0
        assert differences("k40_own_cloud", base, wrong) == [
            f"new attributes: {_DURATION}: max"
        ]
        assert differences("k40_local_view", base, _step(60)) == [
            f"attribute changed: {_DURATION}: step"
        ]


def _with_entity(unique_id: str, platform: str = "binary_sensor") -> dict[str, Any]:
    changed = _small()
    changed["entities"].append(
        {
            "platform": platform,
            "unique_id": unique_id,
            "entity_id": f"{platform}.h",
            "translation_key": "holiday_active",
        }
    )
    changed["states"][f"{platform} {unique_id}"] = {"state": "off", "attributes": {}}
    changed["writes"][f"{platform} {unique_id}"] = {"setup": 1}
    return changed


def test_the_circuit_holiday_row_covers_the_circuit_sensors_only() -> None:
    """P08.6 (U-18 a): the K40 plants gain the holiday sensor of each circuit
    and nothing else; the local view of the K40 stays unchanged."""
    rows = [row for row in NAMED_EXCEPTIONS if row.entry == "P08.6"]
    assert len(rows) == 1
    (row,) = rows
    assert {"k40_own_cloud", "k40_cloud", "k40_cloud_local"} <= row.plants
    assert "k40_local_view" not in row.plants
    assert row.allows == (
        Allow(
            "new_entity",
            r"gateway-one:(?:heatingCircuits|dhwCircuits):[^:]+:holiday_active",
            platform="binary_sensor",
        ),
    )
    pattern = row.allows[0].pattern.replace("gateway-one", "gw")
    small = replace(row, allows=(replace(row.allows[0], pattern=pattern),))
    base = _small()
    circuit = "gw:heatingCircuits:hc1:holiday_active"
    with _named(small):
        for plant in ("k40_own_cloud", "icom_gateway"):
            assert differences(plant, base, _with_entity(circuit)) == []
            assert (
                differences(
                    plant, base, _with_entity("gw:dhwCircuits:dhw1:holiday_active")
                )
                == []
            )
        # Any other new entity on a K40 stays a difference.
        for unique_id, platform in (
            ("gw:holiday_active", "binary_sensor"),
            ("gw:heatingCircuits:hc1:holiday_mode", "binary_sensor"),
            ("gw:ventilation:vent1:holiday_active", "binary_sensor"),
            (circuit, "sensor"),
        ):
            assert differences(
                "k40_own_cloud", base, _with_entity(unique_id, platform)
            )[0] == (f"new entity: {platform} {unique_id}")
        assert differences("k40_local_view", base, _with_entity(circuit)) == [
            f"new entity: binary_sensor {circuit}"
        ]


def test_the_hmi800_row_is_kept_to_its_plant_and_controls() -> None:
    """P08.9 (U-18 a): the controls go on the HMI800 fixture only; the rule
    kind is refused on any other plant, in particular the K40."""
    (row,) = [row for row in NAMED_EXCEPTIONS if row.entry == "P08.9"]
    assert row.plants == frozenset({REMOVABLE_PLANT})
    assert {
        allow.pattern for allow in row.allows if allow.kind == "removed_entity"
    } == REMOVABLE_ENTITIES
    assert {allow.kind for allow in row.allows} == {
        "removed_entity",
        "changed_attribute",
    }
    _check_exception(row, set())
    for plants in ({"k40_own_cloud"}, {REMOVABLE_PLANT, "k40_cloud"}, {"icom_gateway"}):
        with pytest.raises(AssertionError):
            _check_exception(replace(row, plants=frozenset(plants)), set())


def test_only_the_hmi800_plant_loses_its_three_controls() -> None:
    base = _small()
    gone = copy.deepcopy(base)
    gone["entities"] = [row for row in gone["entities"] if row["unique_id"] != _PROGRAM]
    del gone["states"][f"select {_PROGRAM}"]
    del gone["writes"][f"select {_PROGRAM}"]
    removed = GoldenException(
        "P08.9",
        frozenset({REMOVABLE_PLANT}),
        (Allow("removed_entity", _PROGRAM),),
        "HMI800 HP Light: no program selection.",
    )
    lines = [
        f"entity gone: select {_PROGRAM}",
        f"state gone: select {_PROGRAM}",
        f"state writes: select {_PROGRAM}: setup: 0 instead of 1",
    ]
    with _named(removed):
        assert differences(REMOVABLE_PLANT, base, gone) == []
        assert differences("k40_own_cloud", base, gone) == lines
        # A removed entity covers its going, never a change while it stays.
        changed = copy.deepcopy(base)
        changed["states"][f"select {_PROGRAM}"]["state"] = "B"
        changed["writes"][f"select {_PROGRAM}"]["cycle"] = 1
        assert differences(REMOVABLE_PLANT, base, changed)[:2] == [
            f"state changed: select {_PROGRAM}: 'A' -> 'B'",
            f"state writes: select {_PROGRAM}: cycle: 1 instead of 0",
        ]
    # The table keeps the kind to this plant and its three controls.
    _check_exception(removed, set())
    for wrong in (
        replace(removed, plants=frozenset({"k40_own_cloud"})),
        replace(removed, plants=frozenset({REMOVABLE_PLANT, "k40_own_cloud"})),
        replace(removed, allows=(Allow("removed_entity", r"gateway-one:.*"),)),
    ):
        with pytest.raises(AssertionError):
            _check_exception(wrong, set())


def test_only_the_generic_tariff_sensor_goes_on_the_tariff_plant() -> None:
    """GA96.R1: the generic sensor of the tariff switch may go on the tariff
    plant only, never its binary sensor with the same unique ID."""
    (row,) = [row for row in NAMED_EXCEPTIONS if row.entry == "GA96.R1"]
    tariff = "gateway-one:application:tbso:enable"
    golden = json.loads(_path("icom_tbso").read_text(encoding="utf-8"))
    assert {
        item["platform"] for item in golden["entities"] if item["unique_id"] == tariff
    } == {"sensor", "binary_sensor"}
    with _named(row):
        assert differences("icom_tbso", _with_entity(tariff, "sensor"), _small()) == []
        assert f"entity gone: binary_sensor {tariff}" in differences(
            "icom_tbso", _with_entity(tariff), _small()
        )
        assert differences("icom_gateway", _with_entity(tariff, "sensor"), _small())
    _check_exception(row, set())
    removed = row.allows[0]
    for wrong in (
        replace(row, plants=frozenset({"icom_gateway"})),
        replace(row, plants=frozenset({"icom_tbso", "icom_gateway"})),
        replace(row, allows=(replace(removed, platform=None),)),
        replace(row, allows=(replace(removed, pattern=r"gateway-one:application:.*"),)),
    ):
        with pytest.raises(AssertionError):
            _check_exception(wrong, set())


@pytest.mark.parametrize(
    "wrong",
    [
        replace(_STEP, entry="P9.2"),
        replace(_STEP, entry="P09.2a"),
        replace(_STEP, entry="E3"),
        replace(_STEP, why=" "),
        replace(_STEP, plants=frozenset()),
        replace(_STEP, plants=frozenset({"k40_unknown"})),
        replace(_STEP, allows=()),
        replace(_STEP, allows=(replace(_STEP.allows[0], before=UNSET),)),
        replace(_STEP, allows=(replace(_STEP.allows[0], after=UNSET),)),
        replace(_STEP, allows=(replace(_STEP.allows[0], name=None),)),
        replace(_STEP, allows=(replace(_STEP.allows[0], kind="changed_everything"),)),
        replace(_STEP, allows=(Allow("new_entity", r"gw:x", name="step"),)),
        replace(_STEP, allows=(Allow("requests", r"/x", after=1),)),
    ],
)
def test_a_named_exception_without_its_fields_is_refused(
    wrong: GoldenException,
) -> None:
    with pytest.raises(AssertionError):
        _check_exception(wrong, set())


def test_one_row_per_work_item_and_plant() -> None:
    seen: set[tuple[str, str]] = set()
    _check_exception(_STEP, seen)
    with pytest.raises(AssertionError):
        _check_exception(replace(_STEP, plants=frozenset({"k40_own_cloud"})), seen)


def test_a_named_request_pattern_covers_its_paths_only() -> None:
    base = _small()
    moved = copy.deepcopy(base)
    setup = moved["requests"]["cloud"]["setup"]
    setup["bulks"] = [["/a"], ["/b", "/live"]]
    live = GoldenException(
        "P03.5",
        frozenset({"k40_own_cloud"}),
        (Allow("requests", r"/live"),),
        "Live values in the fast bulk request.",
    )
    with _named():
        assert differences("k40_own_cloud", base, moved) == [
            "cloud setup bulk requests: other paths together"
        ]
    with _named(live):
        assert differences("k40_own_cloud", base, moved) == []
        # Nothing moved: the pattern covers nothing.
        assert differences("k40_own_cloud", base, base) == [
            "named exception P03.5 covers nothing: requests /live"
        ]
        # Another path moving with it stays a difference.
        wrong = copy.deepcopy(base)
        wrong["requests"]["cloud"]["setup"]["bulks"] = [["/live"], ["/a", "/b"]]
        assert differences("k40_own_cloud", base, wrong) == [
            "cloud setup bulk requests: 2 instead of 2",
            "cloud setup bulk requests: other paths together",
        ]
        # Read more often: covered; another path read more often: not.
        more = copy.deepcopy(moved)
        more["requests"]["cloud"]["setup"]["reads"]["/live"] = 2
        assert differences("k40_own_cloud", base, more) == []
        more["requests"]["cloud"]["setup"]["reads"]["/b"] = 2
        assert differences("k40_own_cloud", base, more) == [
            "cloud setup reads: /b: 2 instead of 1"
        ]
    # A new path in a bulk request of its own.
    grown = copy.deepcopy(base)
    setup = grown["requests"]["cloud"]["setup"]
    setup["reads"]["/new"] = 1
    setup["bulks"].append(["/new"])
    setup["bulk_count"] = 3
    fresh = replace(live, allows=(Allow("requests", r"/new"),))
    with _named(fresh):
        assert differences("k40_own_cloud", base, grown) == []
        assert differences("k40_local_view", base, grown) == [
            "cloud setup reads: new /new",
            "cloud setup bulk requests: 3 instead of 2",
            "cloud setup bulk requests: other paths together",
        ]


def test_the_p16e_exception_allows_only_the_name_made_from_the_old_one():
    dash = _DASH
    assert _renamed_control("MX400 HC 2: Boost", f"MX400 Heating circuit 2{dash}Boost")
    assert _renamed_control("DHW 1: Charge", f"Hot water 1{dash}Charge")
    assert _renamed_control("System: Away mode", f"System{dash}Away mode")
    assert not _renamed_control("HC 2: Boost", f"Heating circuit 1{dash}Boost")
    assert not _renamed_control("HC 1: Boost", f"Heating circuit 1{dash}Boost time")
    assert not _renamed_control("DHW 1: Charge", f"Heating circuit 1{dash}Charge")
    assert _renamed_signal(
        f"MX400 System{dash}Flow rate HC1 (PC1)",
        f"MX400 Heating circuit 1{dash}Flow rate (PC1)",
    )
    assert _renamed_signal(
        f"System{dash}Heating circuit 1 pump request (PC1)",
        f"Heating circuit 1{dash}Pump request (PC1)",
    )
    assert not _renamed_signal(
        f"System{dash}Flow rate HC1 (PC1)", f"Heating circuit 1{dash}Flow rate"
    )
    assert not _renamed_signal(
        f"Heating{dash}Flow rate HC1 (PC1)", f"Heating circuit 1{dash}Flow rate (PC1)"
    )
    # The rule itself checks the pair, not only the form of each name.
    key = "number gateway-one:heatingCircuits:hc1:boostDuration:control"

    def change(after):
        return Difference("entity_changed", key, "original_name", "HC 1: Boost", after)

    assert _allows(P16E_CONTROL_NAME, change(f"Heating circuit 1{dash}Boost"))
    assert not _allows(P16E_CONTROL_NAME, change(f"Heating circuit 2{dash}Boost"))


def test_the_z2_f6_exception_allows_only_the_value_name_of_a_zone_control():
    """Z2-F6: only "Set ..." or "Select ..." at the end of the name of a zone
    control becomes the name of its value; never on a K40 plant, never for a
    reading, another control or the entity ID."""
    (row,) = [item for item in NAMED_EXCEPTIONS if item.entry == "Z2-F6"]
    assert not any(plant.startswith("k40_") for plant in row.plants)
    name, friendly = row.allows
    dash = " \N{EN DASH} "
    control = "gateway-one:zones:zn1:userMode:control"

    def change(unique_id, before, after, field="original_name", platform="select"):
        return Difference(
            "entity_changed", f"{platform} {unique_id}", field, before, after
        )

    old, new = f"Raum 1{dash}Set heating mode", f"Raum 1{dash}Heating mode"
    assert _allows(name, change(control, old, new))
    assert not _allows(name, change(control, old, f"Raum 2{dash}Heating mode"))
    assert not _allows(name, change(control, old, f"Raum 1{dash}Manual setpoint"))
    assert not _allows(name, change(control, new, new + " (state)"))
    assert not _allows(
        name, change(control.removesuffix(":control"), old, new, platform="sensor")
    )
    assert not _allows(
        name,
        change(
            "gateway-one:heatingCircuits:hc1:operationMode:control",
            "HC 1: Set operating mode",
            "HC 1: Operation mode",
        ),
    )
    assert not _allows(
        name,
        change(control, "select.raum_1_set_heating_mode", "x", field="entity_id"),
    )
    zone = "gateway-one:zones:zone2:cooling:manualRoomSetpoint:control"
    shown = Difference(
        "attribute_changed",
        f"number {zone}",
        "friendly_name",
        f"Zone 2{dash}Cooling: Set manual temperature",
        f"Zone 2{dash}Cooling: Manual setpoint",
    )
    assert _allows(friendly, shown) and not _allows(name, shown)
    assert _allows(
        name,
        change(
            "gateway-one:zones:zn4:clockProgram:control",
            f"Flur{dash}Select heating schedule",
            f"Flur{dash}Selected heating schedule",
        ),
    )


def test_the_z3_f1_exception_allows_only_the_delete_markers_of_the_slots():
    """Z3-F1: only the delete markers of the slots 2 and 4 of the plant with
    the older holiday format, each from its old entity ID, name and key to
    its own new ones; never on a K40 plant, another slot, another field of a
    slot, another platform or another change."""
    (row,) = [item for item in NAMED_EXCEPTIONS if item.entry == "Z3-F1"]
    assert row.plants == frozenset({"holidays_legacy"})
    dash = _DASH

    def change(slot, field, before, after, platform="sensor", leaf="delete"):
        key = f"{platform} gateway-one:system:holidayModes:hm{slot}:{leaf}"
        return Difference("entity_changed", key, field, before, after)

    def allowed(diff):
        return any(_allows(rule, diff) for rule in row.allows)

    two, four = (f"sensor.heating_system_holiday_{slot}_delete" for slot in (2, 4))
    old, new = f"System{dash}Delete", f"System{dash}Holiday 4{dash}Delete"
    assert allowed(change(2, "entity_id", "sensor.heating_system_delete", two))
    assert allowed(change(4, "entity_id", "sensor.heating_system_delete_2", four))
    assert allowed(change(4, "original_name", old, new))
    assert allowed(change(2, "translation_key", None, "on_off_state"))
    # Each pair stays with its slot.
    assert not allowed(change(2, "entity_id", "sensor.heating_system_delete", four))
    assert not allowed(change(4, "entity_id", "sensor.heating_system_delete", four))
    assert not allowed(change(2, "original_name", old, new))
    # Another slot, field, platform or change.
    assert not allowed(change(1, "translation_key", None, "on_off_state"))
    assert not allowed(change(2, "translation_key", None, "on_off_state", leaf="x"))
    assert not allowed(
        change(2, "translation_key", None, "on_off_state", platform="switch")
    )
    assert not allowed(change(2, "disabled_by", "integration", None))
    assert not allowed(change(2, "translation_key", None, "rrc_whisper_mode"))


def test_the_z4_p2_exception_allows_only_deleting_in_the_icom_calendars():
    """Z4-P2: only the holiday calendar of the two iCom plants, from creating
    and changing (5) to creating, changing and deleting (7); never on a K40
    plant or the HMI800 plant, another entity, platform, attribute or value."""
    (row,) = [item for item in NAMED_EXCEPTIONS if item.entry == "Z4-P2"]
    assert row.plants == frozenset({"icom_gateway", "icom_gateway_circuit_code_16"})
    _check_exception(row, set())

    def change(before, after, key="calendar gateway-one:holiday_periods", **kw):
        name = kw.get("name", "supported_features")
        return Difference("attribute_changed", key, name, before, after)

    def allowed(diff):
        return any(_allows(rule, diff) for rule in row.allows)

    assert allowed(change(5, 7))
    for before, after in ((4, 7), (5, 5), (5, 6), (7, 5), (1, 3)):
        assert not allowed(change(before, after))
    assert not allowed(change(5, 7, name="friendly_name"))
    assert not allowed(change(5, 7, key="calendar gateway-one:holiday_active"))
    assert not allowed(change(5, 7, key="sensor gateway-one:holiday_periods"))


def test_the_z4_h1_exception_allows_only_the_readings_of_the_holiday_slots():
    """Z4-H1: only the heating mode, hot water mode and constant temperature
    readings of the slots of the plants with the older holiday format, each
    from its own old entity ID and name to its own new ones; never on a K40
    plant, another slot, the delete marker, another platform or another
    change."""
    rows = [item for item in NAMED_EXCEPTIONS if item.entry == "Z4-H1"]
    assert {plant for row in rows for plant in row.plants} == {
        "holidays_legacy",
        "icom_gateway",
        "icom_gateway_circuit_code_16",
        "icom_gateway_hmi800_hp_light",
    }
    assert not any(plant.startswith("k40") for row in rows for plant in row.plants)
    legacy, icom = sorted(rows, key=lambda row: "icom_gateway" in row.plants)
    dash = _DASH

    def change(slot, field, before, after, leaf="hcMode", platform="sensor"):
        key = f"{platform} gateway-one:system:holidayModes:hm{slot}:{leaf}"
        return Difference("entity_changed", key, field, before, after)

    def allowed(row, diff):
        return any(_allows(rule, diff) for rule in row.allows)

    new2 = "sensor.heating_system_holiday_2_heating"
    new4 = "sensor.heating_system_holiday_4_heating"
    assert allowed(
        legacy, change(2, "entity_id", "sensor.heating_system_hc_mode", new2)
    )
    assert allowed(
        legacy, change(4, "entity_id", "sensor.heating_system_hc_mode_2", new4)
    )
    assert allowed(
        legacy,
        change(
            4,
            "entity_id",
            "sensor.heating_system_fix_temperature_2",
            "sensor.heating_system_holiday_4_constant_temperature",
            leaf="fixTemperature",
        ),
    )
    assert allowed(
        legacy,
        change(
            2,
            "original_name",
            f"System{dash}Dhw Mode",
            f"System{dash}Holiday 2{dash}Hot water",
            leaf="dhwMode",
        ),
    )
    assert allowed(
        icom,
        change(
            5,
            "entity_id",
            "sensor.icom_system_dhw_mode_5",
            "sensor.icom_system_holiday_5_hot_water",
            leaf="dhwMode",
        ),
    )
    # Each pair stays with its slot and field.
    assert not allowed(
        legacy, change(2, "entity_id", "sensor.heating_system_hc_mode_2", new2)
    )
    assert not allowed(
        legacy, change(4, "entity_id", "sensor.heating_system_hc_mode", new4)
    )
    assert not allowed(
        legacy, change(2, "entity_id", "sensor.heating_system_hc_mode", new4)
    )
    assert not allowed(
        legacy,
        change(
            2,
            "original_name",
            f"System{dash}Hc Mode",
            f"System{dash}Holiday 2{dash}Hot water",
        ),
    )
    # The legacy plant has no slot 1 or 3; the iCom plants no fixed
    # temperature and no other device name.
    assert not allowed(
        legacy,
        change(
            1,
            "entity_id",
            "sensor.heating_system_hc_mode",
            "sensor.heating_system_holiday_1_heating",
        ),
    )
    assert not allowed(
        icom,
        change(
            1,
            "entity_id",
            "sensor.icom_system_fix_temperature",
            "sensor.icom_system_holiday_1_constant_temperature",
            leaf="fixTemperature",
        ),
    )
    assert not allowed(
        icom,
        change(
            1,
            "entity_id",
            "sensor.heating_system_hc_mode",
            "sensor.heating_system_holiday_1_heating",
        ),
    )
    # Another field, platform or change.
    assert not allowed(
        legacy,
        change(
            2,
            "entity_id",
            "sensor.heating_system_delete",
            "sensor.heating_system_holiday_2_delete",
            leaf="delete",
        ),
    )
    assert not allowed(
        legacy,
        change(
            2, "entity_id", "sensor.heating_system_hc_mode", new2, platform="select"
        ),
    )
    assert not allowed(legacy, change(2, "disabled_by", "integration", None))
    assert not allowed(legacy, change(2, "translation_key", None, "on_off_state"))


def test_the_z3_f2_exception_allows_only_the_value_name_of_the_threshold():
    """Z3-F2: only "Stop heating at outdoor temperature" at the end of the
    name of the summer/winter threshold becomes "Heating limit outdoor
    temperature" (its control renamed by P16e, its reading with "(state)");
    never on a K40 plant, never another entity, field or circuit."""
    (row,) = [item for item in NAMED_EXCEPTIONS if item.entry == "Z3-F2"]
    assert not any(plant.startswith("k40_") for plant in row.plants)
    name, friendly, reading = row.allows
    dash = " \N{EN DASH} "
    control = "gateway-one:heatingCircuits:hc1:suWiThreshold:control"
    old, new = (
        "HC 1: Stop heating at outdoor temperature",
        (f"Heating circuit 1{dash}Heating limit outdoor temperature"),
    )

    def change(unique_id, before, after, field="original_name", platform="number"):
        return Difference(
            "entity_changed", f"{platform} {unique_id}", field, before, after
        )

    assert _allows(name, change(control, old, new))
    assert _allows(name, change(control, "icom " + old, "icom " + new))
    assert not _allows(
        name,
        change(
            control, old, f"Heating circuit 2{dash}Heating limit outdoor temperature"
        ),
    )
    assert not _allows(name, change(control, old, f"Heating circuit 1{dash}Heating"))
    assert not _allows(name, change(control, old, new + " (state)"))
    assert not _allows(
        name,
        change(
            "gateway-one:heatingCircuits:hc1:cooling:outdoorThreshold:control",
            "HC 1: Start cooling at outdoor temperature",
            f"Heating circuit 1{dash}Cooling start outdoor temperature",
        ),
    )
    assert not _allows(
        name,
        change(
            control,
            "number.icom_hc_1_stop_heating_at_outdoor_temperature",
            "x",
            field="entity_id",
        ),
    )
    assert not _allows(name, change(control, old, new, platform="sensor"))
    shown = Difference(
        "attribute_changed",
        f"number {control}",
        "friendly_name",
        "icom " + old,
        "icom " + new,
    )
    assert _allows(friendly, shown) and not _allows(name, shown)
    sensor = control.removesuffix(":control")
    before = f"Heating circuit 1{dash}Stop heating at outdoor temperature"
    after = f"Heating circuit 1{dash}Heating limit outdoor temperature (state)"
    assert _allows(reading, change(sensor, before, after, platform="sensor"))
    # Without a control beside it (circuit 2 of rrc_circuit): no "(state)".
    assert _allows(
        reading,
        change(sensor, before, after.removesuffix(" (state)"), platform="sensor"),
    )
    assert not _allows(
        reading, change(sensor, before, after + " (state)", platform="sensor")
    )
    doubled = after.replace(" (state)", " Heating limit outdoor temperature")
    assert not _allows(reading, change(sensor, before, doubled, platform="sensor"))
    assert not _allows(
        reading,
        change(
            sensor, before, after.replace("circuit 1", "circuit 2"), platform="sensor"
        ),
    )
    assert not _allows(reading, change(sensor, before, after))
    assert not _allows(reading, change(sensor + ":x", before, after, platform="sensor"))


def test_the_k_e3_exception_allows_only_the_state_of_a_reading_with_a_control():
    """K-E3: only "(state)" added to the old name, only for a reading whose
    control is in the golden file (or added since, K_E3_NEW_CONTROLS), on
    the plants of its rows; never a control or another reading."""
    assert _with_state(
        "System \N{EN DASH} Away mode", "System \N{EN DASH} Away mode (state)"
    )
    assert not _with_state(
        "System \N{EN DASH} Away mode", "System \N{EN DASH} Away (state)"
    )
    assert not _with_state("A", "A (state) (state)")
    rows = {
        item.plants: item.allows for item in NAMED_EXCEPTIONS if item.entry == "K-E3"
    }
    assert {plant for plants in rows for plant in plants} == K_E3_PLANTS
    (allows,) = (rules for plants, rules in rows.items() if "k40_cloud_local" in plants)
    name = allows[0]

    def change(unique_id, before, after, platform="sensor"):
        return Difference(
            "entity_changed", f"{platform} {unique_id}", "original_name", before, after
        )

    silent = "gateway-one:local_only:system:powerConstraints:silentMode:status"
    boost = "gateway-one:heatingCircuits:hc1:boostMode"
    assert _allows(
        name,
        change(
            silent,
            "System \N{EN DASH} Silent mode",
            "System \N{EN DASH} Silent mode (state)",
        ),
    )
    assert _allows(name, change(boost, "B", "B (state)"))
    # Another reading of the plant without a control, a control, another change.
    other = "gateway-one:system:sensors:temperatures:outdoor_t1"
    assert not _allows(name, change(other, "Outdoor", "Outdoor (state)"))
    assert not _allows(name, change(boost + ":control", "B", "B (state)", "switch"))
    assert not _allows(name, change(boost, "B", "C (state)"))
