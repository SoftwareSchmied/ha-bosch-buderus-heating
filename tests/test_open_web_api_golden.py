"""OA-11c (plan 8.10, AK-02; catalog OA-I-01, OA-I-02, OA-P-11): the golden
files of the Open Web API against those of the app cloud.

``k40_open_web_api``, ``k40_open_web_api_local`` and ``k30_open_web_api`` come
from the same capture as ``k40_cloud`` and ``k40_cloud_local``
(tests/test_x40_golden.py: the simulated Open Web API seeded from the capture
tree). A plant of the Open Web API may differ from its plant of the app cloud
only through four rule classes (plan 8.10), and a plant with local readings
(OL against AL) also through a fifth, each its own small comparison here (no
named exception of the golden files):

- not offered: the paths an entity, an attribute or a state is made from
  are not offered by the Open Web API of the plant (outside the positive
  list of its specification, or answered with 404);
- locked: a control of a path the Open Web API reads but does not write
  (``blocked_by_access``): a new plant gets no such control (plan 3.10,
  managed_open_web_api.access_resources), its reading stays;
- device data origin (``DeviceFacts``): the device fields model, model ID,
  firmware, hardware version and serial number;
- access-own entities: the request statistics of an access (new ones
  disabled by default) and the availability of cloud control, which
  follows the access;
- paired reading source (only OL against AL, ``paired_reads =
  skip_while_local``, AENDERUNGEN 0f no. 22): with a local access the Open
  Web API leaves the paired paths to it, the app reads them from the cloud
  too. The attribute ``source`` turns from cloud to local (``derived_from``
  of a computed entity likewise, on paired paths), and the cycle writes once
  where the app writes twice (its cloud answers of the paired paths start a
  local pass, which every entity of that pass follows). Values, units and the
  set of entities stay differences of no class.

Every other difference fails. The app plants run as the golden procedure
runs them (their golden files show the state before the plant model); the
plants of the Open Web API are their golden files, which the golden test
keeps equal to a run. The state writes of the cycle are compared, those of
the setup are not recorded for the Open Web API (tests/test_x40_golden.py).
"""

from __future__ import annotations

import copy
import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import replace
from decimal import Decimal
from typing import Any, Final

import aiohttp
import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.local_api.models import (
    NamedValues,
    ScalarValue,
    ValueArray,
)
from custom_components.bosch_buderus_heating.observations import pair_for_path
from custom_components.bosch_buderus_heating.open_web_api._spec_catalog import (
    K30_WEB,
    K40_WEB,
    WebCatalog,
    load_web_catalog,
)
from custom_components.bosch_buderus_heating.pointt import Resource
from tests.helpers.fake_clock import SteadyClock
from tests.helpers.mode_harness import surplus_requests
from tests.helpers.open_web_api_server import SimGateway, SimulatedOpenWebApi
from tests.helpers.rrc_cloud import RrcCloud
from tests.models.configuration_model import KEY
from tests.test_local_capture import observations
from tests.test_x40_golden import (
    FROZEN,
    GOLDEN_PLANTS,
    OPEN_WEB_API_ABSENT,
    OPEN_WEB_API_PLANTS,
    Plant,
    _key,
    _path,
    build_snapshot,
    for_this_home_assistant,
    web_gateway,
)

NOT_OFFERED: Final = "not offered"
LOCKED: Final = "locked"
DEVICE_FACTS: Final = "device data origin"
ACCESS_OWN: Final = "access-own entity"
PAIRED_SOURCE: Final = "paired reading source"
# The entities of k40_cloud_local written twice in the cycle, once in OL (S21).
PAIRED_REWRITES: Final = 94
CLASSES: Final = (NOT_OFFERED, LOCKED, DEVICE_FACTS, ACCESS_OWN, PAIRED_SOURCE)
STATE: Final = "<state>"
CATALOGS: Final[Mapping[str, WebCatalog]] = {
    "k40-web": load_web_catalog(K40_WEB),
    "k30-web": load_web_catalog(K30_WEB),
}
CONTROL_PLATFORMS: Final = frozenset({"number", "select", "switch", "time", "text"})
DEVICE_FIELDS: Final = (
    "model",
    "model_id",
    "sw_version",
    "hw_version",
    "serial_number",
)
# Entities computed from readings: the paths each needs.
DERIVED_FROM: Final[Mapping[str, tuple[str, ...]]] = {
    r"gateway-one:(?:dhwCircuits:dhw\d+:|heatingCircuits:hc\d+:)?holiday_active": (
        "/holidayMode/list",
    ),
    r"gateway-one:holiday_periods": ("/holidayMode/list",),
    r"gateway-one:next_holiday": ("/holidayMode/list",),
    r"gateway-one:gateway:DateTime:clock_deviation": ("/gateway/dateTime",),
    r"gateway-one:system_pressure_status": ("/heatSources/systemPressureRange",),
    r"gateway-one:outdoor_unit_software_version": ("/system/info",),
    r"gateway-one:heatSources:hot_water_state_calculated": (
        "/heatSources/compressor/status",
    ),
    r"gateway-one:dhwCircuits:calculated_dhw_charge": (
        "/heatSources/compressor/status",
    ),
    r"gateway-one:system:power_limitation_total": ("/system/powerLimitation/active",),
}
# Parts (attributes, the state) of entities both plants show, made from paths
# the Open Web API of the plant does not offer.
NOT_OFFERED_PARTS: Final[Mapping[str, tuple[frozenset[str], tuple[str, ...]]]] = {
    # "Off" needs the central season switching (B-044, off_blocked), the
    # boost preset the boost mode of the circuit.
    r"gateway-one:heatingCircuits:hc1:climate": (
        frozenset({"hvac_modes", "supported_features", "preset_mode", "preset_modes"}),
        ("/system/seasonOptimizer/mode", "/heatingCircuits/hc1/boostMode"),
    ),
    r"gateway-one:gateway:system_pressure": (
        frozenset(
            {
                "absolute_maximum_bar",
                "normal_maximum_bar",
                "normal_minimum_bar",
                "shutdown_pressure_bar",
                "technical_minimum_bar",
                "upper_pressure_limit_bar",
            }
        ),
        ("/heatSources/systemPressureRange",),
    ),
    r"gateway-one:heatSources:calculated_defrost_active": (
        frozenset({STATE, "derived_from", "detected_by"}),
        ("/heatSources/compressor/status",),
    ),
    # The module list: /system/info (the Open Web API has /system/basicInfo).
    r"gateway-one:heat_generator": (
        frozenset(
            {
                STATE,
                "components",
                "components_source",
                "heat_generators",
                "known",
                "outdoor_unit",
                "plant_kind_evidence",
                "primary",
                "source",
                "state_basis",
            }
        ),
        ("/system/info",),
    ),
    # The history of the performance factors: the plant offers no
    # recordings (GET /recordings answers 404), so its history is complete
    # at once; the app cloud reads its recordings later ("history_loading").
    r"gateway-one:heatSources:emon:totalConsumption:"
    r"calculated_performance_factor_[a-z_]+": (frozenset({"reason"}), ("/recordings",)),
}
# The request statistics of an access and the availability of cloud control.
ACCESS_OWN_ENTITIES: Final = (
    r"<entry>:request_metrics:[a-z_]+",
    r"gateway-one:cloud_control",
)
# Phase 0 Q7: the ten PUT paths of the Open Web API on one circuit and one
# hot water circuit, the three of them the reference plant lacks.
TEN_SETTINGS: Final = (
    "/heatingCircuits/hc1/manualRoomSetpoint",
    "/heatingCircuits/hc1/operationMode",
    "/dhwCircuits/dhw1/operationMode",
    "/dhwCircuits/dhw1/charge",
    "/dhwCircuits/dhw1/chargeDuration",
    "/heatSources/additionalHeater/operationMode",
    "/system/awayMode/enabled",
    *OPEN_WEB_API_ABSENT,
)


# ------------------------------------------------------------ the comparison
class Offer:
    """What the Open Web API of a plant offers: the positive list of its
    specification and the documents its simulated gateway answers."""

    def __init__(self, profile: str, gateway: SimGateway) -> None:
        self.catalog = CATALOGS[profile]
        self.gateway = gateway
        self.tree = set(gateway.documents)

    def reads(self, path: str) -> bool:
        return (
            self.catalog.allows("GET", path)
            and path in self.gateway.documents
            and path not in self.gateway.missing
        )

    def writes(self, path: str) -> bool:
        return self.reads(path) and path in self.catalog.put_paths

    def path_of(self, unique_id: str) -> str | None:
        """The path of the capture an entity's unique ID names (the longest
        one), None for an entity made from several readings."""
        parts = unique_id.split(":")[1:]
        if parts[:1] == ["local_only"]:
            parts = parts[1:]
        found = None
        for end in range(1, len(parts) + 1):
            path = "/" + "/".join(parts[:end])
            if path in self.tree:
                found = path
        return found


def _sources(offer: Offer, unique_id: str) -> tuple[str, ...]:
    for pattern, paths in DERIVED_FROM.items():
        if re.fullmatch(pattern, unique_id):
            return paths
    path = offer.path_of(unique_id)
    return () if path is None else (path,)


def _not_offered(offer: Offer, paths: Iterable[str]) -> bool:
    paths = tuple(paths)
    return bool(paths) and any(not offer.reads(path) for path in paths)


def _access_own(unique_id: str) -> bool:
    return any(re.fullmatch(pattern, unique_id) for pattern in ACCESS_OWN_ENTITIES)


def _part_rule(offer: Offer, unique_id: str, part: str) -> bool:
    for pattern, (parts, paths) in NOT_OFFERED_PARTS.items():
        if re.fullmatch(pattern, unique_id) and part in parts:
            return _not_offered(offer, paths)
    return False


def compare(
    app: Mapping[str, Any],
    web: Mapping[str, Any],
    offer: Offer,
    *,
    paired_local: bool = False,
) -> tuple[dict[str, list[str]], list[str]]:
    """The differences of a plant of the Open Web API (``web``) from its
    plant of the app cloud, per rule class, and those of no class;
    ``paired_local``: OL against AL, the only comparison with the class of
    the paired reading source."""
    found: dict[str, list[str]] = {name: [] for name in CLASSES}
    other: list[str] = []
    before = {_key(row["platform"], row["unique_id"]): row for row in app["entities"]}
    after = {_key(row["platform"], row["unique_id"]): row for row in web["entities"]}
    # Entities the app plant shows and the plant of the Open Web API does not.
    removed: dict[str, str] = {}
    for key in sorted(before.keys() - after.keys()):
        platform, unique_id = key.split(" ", 1)
        path = offer.path_of(unique_id)
        if _access_own(unique_id):
            removed[key] = ACCESS_OWN
        elif (
            platform in CONTROL_PLATFORMS
            and unique_id.endswith(":control")
            and path is not None
            and offer.reads(path)
            and not offer.writes(path)
            and any(item == path for item in map(offer.path_of, map(_uid, after)))
        ):
            removed[key] = LOCKED
        elif _not_offered(offer, _sources(offer, unique_id)):
            removed[key] = NOT_OFFERED
        else:
            other.append(f"entity gone: {key}")
            continue
        found[removed[key]].append(f"entity gone: {key}")
    controls = {
        _uid(key): (before[key]["original_name"], rule)
        for key, rule in removed.items()
        if key.split(" ", 1)[0] in CONTROL_PLATFORMS
    }

    def twin(key: str, old: Any, new: Any) -> str | None:
        """A reading named " (state)" beside its control loses the suffix
        when the control is gone: the class the control went by (the control
        of its own path, or the one of its name)."""
        if not (
            isinstance(old, str) and isinstance(new, str) and old == new + " (state)"
        ):
            return None
        if (own := controls.get(_uid(key) + ":control")) is not None:
            return own[1]
        return next(
            (rule for name, rule in controls.values() if new.endswith(name)), None
        )

    for key in sorted(after.keys() - before.keys()):
        row = after[key]
        if _access_own(_uid(key)) and row["disabled_by"] == "integration":
            found[ACCESS_OWN].append(f"new entity: {key}")
        else:
            other.append(f"new entity: {key}")
    for key in sorted(before.keys() & after.keys()):
        unique_id = _uid(key)
        for name in sorted(before[key].keys() | after[key].keys()):
            old, new = before[key].get(name), after[key].get(name)
            if old == new:
                continue
            line = f"entity changed: {key}: {name}: {old!r} -> {new!r}"
            if _access_own(unique_id):
                found[ACCESS_OWN].append(line)
            elif name == "original_name" and (rule := twin(key, old, new)):
                found[rule].append(line)
            else:
                other.append(line)
        _state_parts(
            key,
            app["states"].get(key),
            web["states"].get(key),
            offer,
            found,
            other,
            twin,
            paired_local,
        )
        old_writes = app["writes"].get(key, {}).get("cycle", 0)
        new_writes = web["writes"].get(key, {}).get("cycle", 0)
        if old_writes != new_writes:
            line = f"state writes in the cycle: {key}: {old_writes} -> {new_writes}"
            if _access_own(unique_id):
                found[ACCESS_OWN].append(line)
            elif _part_rule(offer, unique_id, STATE):
                found[NOT_OFFERED].append(line)
            elif paired_local and (old_writes, new_writes) == (2, 1):
                found[PAIRED_SOURCE].append(line)
            else:
                other.append(line)
    _devices(app["devices"], web["devices"], found, other)
    return found, other


def _uid(key: str) -> str:
    return key.split(" ", 1)[1]


def _state_parts(
    key: str,
    old: Mapping[str, Any] | None,
    new: Mapping[str, Any] | None,
    offer: Offer,
    found: dict[str, list[str]],
    other: list[str],
    twin: Any,
    paired_local: bool,
) -> None:
    unique_id = _uid(key)
    if old is None or new is None:
        if old is not new:
            line = f"state shown: {key}: {old is not None} -> {new is not None}"
            (found[ACCESS_OWN] if _access_own(unique_id) else other).append(line)
        return
    parts: list[tuple[str, Any, Any]] = []
    if old["state"] != new["state"]:
        parts.append((STATE, old["state"], new["state"]))
    for name in sorted(old["attributes"].keys() | new["attributes"].keys()):
        if old["attributes"].get(name) != new["attributes"].get(name):
            parts.append(
                (name, old["attributes"].get(name), new["attributes"].get(name))
            )
    for name, before, after in parts:
        line = f"state of {key}: {name}: {before!r} -> {after!r}"
        if _access_own(unique_id):
            found[ACCESS_OWN].append(line)
        elif _part_rule(offer, unique_id, name):
            found[NOT_OFFERED].append(line)
        elif name == "friendly_name" and (rule := twin(key, before, after)):
            found[rule].append(line)
        elif paired_local and _paired_source(name, before, after):
            found[PAIRED_SOURCE].append(line)
        else:
            other.append(line)


def _paired_source(name: str, before: Any, after: Any) -> bool:
    """The reading source of a paired value: ``source`` from cloud to
    local, or a ``derived_from`` with the same paths where each origin stays
    or a paired path turns from cloud to local."""
    if name == "source":
        return (before, after) == ("cloud", "local")
    if name != "derived_from" or not (
        isinstance(before, dict) and isinstance(after, dict)
    ):
        return False
    return before.keys() == after.keys() and all(
        before[path] == after[path]
        or (
            (before[path], after[path]) == ("cloud", "local")
            and pair_for_path(path) is not None
        )
        for path in before
    )


def _devices(
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
    found: dict[str, list[str]],
    other: list[str],
) -> None:
    old = {json.dumps(row["identifiers"]): row for row in before}
    new = {json.dumps(row["identifiers"]): row for row in after}
    other.extend(f"device gone: {key}" for key in sorted(old.keys() - new.keys()))
    other.extend(f"new device: {key}" for key in sorted(new.keys() - old.keys()))
    for key in sorted(old.keys() & new.keys()):
        for name in sorted(old[key].keys() | new[key].keys()):
            if old[key].get(name) != new[key].get(name):
                was, now = old[key].get(name), new[key].get(name)
                line = f"device {key}: {name}: {was!r} -> {now!r}"
                (found[DEVICE_FACTS] if name in DEVICE_FIELDS else other).append(line)


# ---------------------------------------------------------------- helpers
def golden(name: str) -> dict[str, Any]:
    return json.loads(_path(name).read_text(encoding="utf-8"))


def offer_of(name: str) -> Offer:
    plant = OPEN_WEB_API_PLANTS[name]
    return Offer(plant.options["profile"], web_gateway(plant.gateway.device_type))


async def _app_and_web(
    hass: HomeAssistant, freezer: Any, app_name: str, web_name: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """The app plant as it runs now and the golden file of the plant of the
    Open Web API as this Home Assistant shows it."""
    freezer.move_to(FROZEN)
    app = await build_snapshot(hass, GOLDEN_PLANTS[app_name])
    web = for_this_home_assistant(golden(web_name), app.get("areas", {}))
    return app, web


def _report(found: Mapping[str, list[str]]) -> dict[str, int]:
    return {name: len(lines) for name, lines in found.items()}


# ------------------------------------------------------------------ tests
@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_open_web_api_plant_differs_from_the_app_plant_in_four_classes(
    hass: HomeAssistant, freezer: Any
) -> None:
    """OA-11c-S20 (OA-I-02, AK-02): k40_open_web_api differs from k40_cloud
    only through the four rule classes of plan 8.10; every other difference
    fails. The paths of the capture the Open Web API does not offer remove
    their entities and parts, the controls of the paths it reads and does not
    write are not created (their readings stay), the request statistics of
    the app account go."""
    app, web = await _app_and_web(hass, freezer, "k40_cloud", "k40_open_web_api")
    found, other = compare(app, web, offer_of("k40_open_web_api"))
    assert not other, "\n".join(other)
    counts = _report(found)
    assert counts[NOT_OFFERED] and counts[LOCKED] and counts[ACCESS_OWN], counts
    locked = sorted(line for line in found[LOCKED] if line.startswith("entity gone"))
    assert locked == [
        "entity gone: number gateway-one:heatingCircuits:hc1:maxFlowTemp:control",
        "entity gone: select gateway-one:gateway:tzInfo:timeZone:control",
    ]


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_open_web_api_plant_with_local_readings_differs_in_five_classes(
    hass: HomeAssistant, freezer: Any
) -> None:
    """OA-11c-S21 (OA-I-02, AK-02): k40_open_web_api_local differs from
    k40_cloud_local only through the four rule classes of plan 8.10 and the
    paired reading source (OL against AL). The app plant answers the values
    of the local capture on its paired paths from the cloud too (one plant at
    one moment; the two captures are from different days), so every value,
    unit and entity is compared."""
    freezer.move_to(FROZEN)
    app = await build_snapshot(hass, _paired_as_local(GOLDEN_PLANTS["k40_cloud_local"]))
    web = for_this_home_assistant(
        golden("k40_open_web_api_local"), app.get("areas", {})
    )
    found, other = compare(
        app, web, offer_of("k40_open_web_api_local"), paired_local=True
    )
    # The local pass the cloud answers of the paired paths start in AL writes
    # every entity it reaches twice: 94 lines "2 -> 1" (measured on 2026.12
    # and 2026.5), so the class cannot grow or shrink unnoticed.
    rewritten = [
        line for line in found[PAIRED_SOURCE] if line.startswith("state writes ")
    ]
    assert len(rewritten) == PAIRED_REWRITES, len(rewritten)
    assert not other, "\n".join(other)
    counts = _report(found)
    assert counts[NOT_OFFERED] and counts[LOCKED] and counts[ACCESS_OWN], counts
    moved = {
        line.removeprefix("state of ").split(": ", 1)[0]
        for line in found[PAIRED_SOURCE]
        if line.endswith(": source: 'cloud' -> 'local'")
    }
    assert {
        "sensor gateway-one:gateway:outdoor_temperature",
        "sensor gateway-one:gateway:return_temperature",
        "sensor gateway-one:heatSources:hs1:numberOfStarts:total",
    } <= moved, sorted(moved)


def _local_like(cloud: Any, local: Any) -> Any:
    if isinstance(local, Decimal):
        return int(local) if type(cloud) is int else float(local)
    return local


def _with_local_value(resource: Resource, data: Any) -> Resource:
    if isinstance(data, ScalarValue):
        return replace(resource, value=_local_like(resource.value, data.value))
    if isinstance(data, NamedValues):
        cloud = {
            name: value
            for part in resource.values
            if isinstance(part, dict)
            for name, value in part.items()
        }
        return replace(
            resource,
            values=tuple(
                {item.name: _local_like(cloud.get(item.name), item.value)}
                for item in data.values
            ),
        )
    if isinstance(data, ValueArray):
        return replace(resource, values=tuple(data.values))
    return resource


def _paired_as_local(plant: Plant) -> Plant:
    """``plant`` whose cloud answers the values of the local capture on the
    paired paths it has (paths only the local access reads stay absent)."""
    build = plant.build

    def paired() -> RrcCloud:
        cloud = build()
        for item in observations():
            path = item.request.path
            resource = cloud.tree.get(path)
            if resource is not None and pair_for_path(path) is not None:
                cloud.tree[path] = _with_local_value(resource, item.data)
        return cloud

    return replace(plant, build=paired)


def test_the_paired_reading_source_holds_only_its_source_and_writes() -> None:
    """OA-11c-S25 (OA-I-02, AENDERUNGEN 0f no. 22): the class of the paired
    reading source holds only the attribute ``source`` from cloud to local,
    a ``derived_from`` whose paired paths turn from cloud to local and two
    state writes of the cycle turned to one, and only OL against AL. A value,
    a unit, another attribute, another write count or a path without a pair
    stays a difference of no class; between other plants the class is
    empty."""
    outdoor = "sensor gateway-one:gateway:outdoor_temperature"
    run_time = (
        "sensor gateway-one:heatSources:hs1:calculated_run_time_per_start_heating"
    )
    activity = "sensor gateway-one:heatingCircuits:hc1:calculated_activity"
    web = golden("k40_open_web_api_local")
    offer = offer_of("k40_open_web_api_local")
    app = copy.deepcopy(web)
    states, writes = app["states"], app["writes"]
    assert web["states"][outdoor]["attributes"]["source"] == "local"
    assert web["writes"][outdoor] == {"cycle": 1}
    states[outdoor]["attributes"]["source"] = "cloud"
    writes[outdoor] = {"cycle": 2}
    origins = web["states"][run_time]["attributes"]["derived_from"]
    cloud_origins = {path: "cloud" for path in origins}
    states[run_time]["attributes"]["derived_from"] = cloud_origins
    found, other = compare(app, web, offer, paired_local=True)
    assert not other, other
    assert sorted(found[PAIRED_SOURCE]) == sorted(
        [
            f"state of {run_time}: derived_from: {cloud_origins!r} -> {origins!r}",
            f"state of {outdoor}: source: 'cloud' -> 'local'",
            f"state writes in the cycle: {outdoor}: 2 -> 1",
        ]
    )
    assert not any(found[name] for name in CLASSES if name != PAIRED_SOURCE)
    # Between other plants (A against O, O against O) the class holds nothing.
    found, other = compare(app, web, offer)
    assert not found[PAIRED_SOURCE] and len(other) == 3, other
    name = web["states"][outdoor]["attributes"]["friendly_name"]
    states[outdoor]["state"] = "9.1"
    states[outdoor]["attributes"]["unit_of_measurement"] = "K"
    states[outdoor]["attributes"]["friendly_name"] = f"{name} (cloud)"
    writes[outdoor] = {"cycle": 3}
    unpaired = web["states"][activity]["attributes"]["derived_from"]
    assert unpaired["/heatingCircuits/hc1/pumpStatus"] == "local"
    turned = {**unpaired, "/heatingCircuits/hc1/pumpStatus": "cloud"}
    states[activity]["attributes"]["derived_from"] = turned
    found, other = compare(app, web, offer, paired_local=True)
    assert sorted(found[PAIRED_SOURCE]) == sorted(
        [
            f"state of {run_time}: derived_from: {cloud_origins!r} -> {origins!r}",
            f"state of {outdoor}: source: 'cloud' -> 'local'",
        ]
    )
    assert sorted(other) == sorted(
        [
            f"state of {outdoor}: {STATE}: '9.1' -> '6.4'",
            f"state of {outdoor}: unit_of_measurement: 'K' -> '°C'",
            f"state of {outdoor}: friendly_name: {name + ' (cloud)'!r} -> {name!r}",
            f"state writes in the cycle: {outdoor}: 3 -> 1",
            f"state of {activity}: derived_from: {turned!r} -> {unpaired!r}",
        ]
    ), other


def test_the_k30_plant_differs_from_the_k40_plant_only_in_paths_not_offered() -> None:
    """OA-11c-S22 (OA-I-02): the same capture on a K30 gateway differs from
    k40_open_web_api only by the paths the specification of the K30 does
    not offer (rule class "not offered")."""
    k40, k30 = golden("k40_open_web_api"), golden("k30_open_web_api")
    found, other = compare(k40, k30, offer_of("k30_open_web_api"))
    assert not other, "\n".join(other)
    assert found[NOT_OFFERED] and not (
        found[LOCKED] or found[DEVICE_FACTS] or found[ACCESS_OWN]
    )
    offer = offer_of("k30_open_web_api")
    gone = {
        path
        for line in found[NOT_OFFERED]
        for path in _sources(offer, _uid(line.split(": ", 1)[1]))
    }
    assert gone == {"/gateway/update/status", "/system/powerLimitation/active"}


def test_the_open_web_api_plants_ask_the_app_cloud_nothing() -> None:
    """OA-11c-S23 (OA-I-01, OA-P-11): in O and OL the app cloud gets no
    request (its column counts nothing in setup and cycle); the column of
    the Open Web API is fixed per phase, holds only paths of the positive
    list, the three paths of Phase 0 Q7 only once in the discovery of the
    setup, at most 10 paths per bulk query and /system/basicInfo only alone;
    a request more than the fixed column is a finding of surplus_requests."""
    for name, plant in OPEN_WEB_API_PLANTS.items():
        requests = golden(name)["requests"]
        for phase in ("setup", "cycle"):
            app = requests["cloud"][phase]
            assert app["read_count"] == app["bulk_count"] == app["writes"] == 0, name
            assert not (app["reads"] or app["single"] or app["recordings"]), name
        column = {"open_web_api": requests["open_web_api"]}
        assert set(column["open_web_api"]) == {"setup", "cycle"}, name
        catalog = CATALOGS[plant.options["profile"]]
        for phase, block in column["open_web_api"].items():
            assert block["read_count"] > 0, (name, phase)
            assert all(catalog.allows("GET", path) for path in block["reads"]), name
            absent = {path: block["reads"].get(path, 0) for path in OPEN_WEB_API_ABSENT}
            wanted = 1 if phase == "setup" else 0
            assert absent == dict.fromkeys(OPEN_WEB_API_ABSENT, wanted), (name, phase)
            assert all(0 < len(bulk) <= 10 for bulk in block["bulks"]), name
            assert all("/system/basicInfo" not in bulk for bulk in block["bulks"])
            assert block["writes"] == 0, name
        assert surplus_requests(column, column) == []
        more = json.loads(json.dumps(column))
        more["open_web_api"]["cycle"]["reads"]["/heatSources/systemPressure"] += 1
        more["open_web_api"]["cycle"]["bulk_count"] += 1
        assert surplus_requests(column, more) == [
            "cycle /heatSources/systemPressure: 2 reads, fixed 1",
            f"cycle bulk_count: {column['open_web_api']['cycle']['bulk_count'] + 1},"
            f" fixed {column['open_web_api']['cycle']['bulk_count']}",
        ], name


@pytest.mark.usefixtures("socket_enabled")
async def test_the_main_plant_is_the_plant_without_summer_winter_and_cooling() -> None:
    """OA-11c-S24 (Phase 0 Q7, OA-I-02): k40_open_web_api is the case "O
    without summer/winter and cooling element": its Open Web API answers 404
    for the cooling and the two summer/winter paths, so 7 of the 10 settings
    are there. The plant has a control for each of the 7 and for nothing
    else; the discovery of the setup asks each of the 3 once (answered 404
    in the bulk query), the cycle never, and none of them has an entity."""
    data = golden("k40_open_web_api")
    controls = {
        row["unique_id"]
        for row in data["entities"]
        if row["platform"] in CONTROL_PLATFORMS
        and row["unique_id"].endswith(":control")
    }
    present = [path for path in TEN_SETTINGS if path not in OPEN_WEB_API_ABSENT]
    assert len(present) == 7
    assert controls == {
        "gateway-one" + path.replace("/", ":") + ":control" for path in present
    }
    for path in OPEN_WEB_API_ABSENT:
        prefix = "gateway-one" + path.replace("/", ":")
        assert not [
            row for row in data["entities"] if row["unique_id"].startswith(prefix)
        ]
    asked = {
        phase: Counter(
            {path: block["reads"].get(path, 0) for path in OPEN_WEB_API_ABSENT}
        )
        for phase, block in data["requests"]["open_web_api"].items()
    }
    assert asked == {
        "setup": Counter(dict.fromkeys(OPEN_WEB_API_ABSENT, 1)),
        "cycle": Counter(dict.fromkeys(OPEN_WEB_API_ABSENT, 0)),
    }
    # The simulated Open Web API of the plant answers them with 404 (Phase 0).
    simulator = SimulatedOpenWebApi(
        clock=SteadyClock(), gateways=[web_gateway("k40")], keys={KEY: "valid"}
    )
    await simulator.start()
    try:
        async with aiohttp.ClientSession() as session:
            for path in TEN_SETTINGS:
                url = simulator.gateway_url() + path
                headers = {CATALOGS["k40-web"].api_key_header: KEY}
                async with session.get(url, headers=headers) as answer:
                    wanted = 404 if path in OPEN_WEB_API_ABSENT else 200
                    assert answer.status == wanted, path
    finally:
        await simulator.stop()
