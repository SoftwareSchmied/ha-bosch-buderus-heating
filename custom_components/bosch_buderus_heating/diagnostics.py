"""Privacy-preserving diagnostics for Bosch/Buderus Home Comfort."""

from __future__ import annotations

import logging
import math
import re
from collections import Counter
from collections.abc import Collection, Mapping
from time import monotonic, time
from typing import TYPE_CHECKING, Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from . import (
    BoschBuderusConfigEntry,
    cooling_gateway_update,
    family_controls,
    hc_controls_extra,
    hybrid_controls,
    recordings,
    rrc,
    rrc_boost,
    rrc_confirmations,
    rrc_contracts,
    rrc_devices,
    rrc_energy_statistics,
    system_controls_extra,
)
from .access_precondition import access_diagnostics
from .access_types import access_type, adapter_type
from .aircon import AirconCoordinator
from .auth_diagnostics import loaded_auth_history
from .auth_lifecycle import connection_token_manager
from .brine_entity_ids import brine_entity_id_diagnostics
from .circuit_control_writes import circuit_control_diagnostics
from .cloud_pauses import (
    AUTH_SERVICE,
    BACON_SERVICE,
    cloud_pause_store,
    service_key,
)
from .configuration import CLOUD_KIND
from .configuration_access import EntryConfiguration
from .configuration_management import section
from .configuration_migration import legacy_cloud_connection_id
from .connection_status import access_facets
from .const import CONF_BRAND, CONF_GATEWAY_IDS
from .coordinator import (
    BoschBuderusDataUpdateCoordinator,
    Freshness,
    ResourceSnapshot,
)
from .derived_activity import activity_inputs_missing
from .derived_defrost import calculated_diagnostics
from .device_family import BUS_CAN, FAMILY_ICOM, K21_CLASSES
from .dhw_safety import assess_dhw_safety, is_dhw_safety_path
from .discovery import DiscoveryPathSource
from .energy_contracts import energy_diagnostics, is_energy_collection
from .entity_gaps import entities_without_value
from .entry_reloads import diagnostics as entry_setup_diagnostics
from .entry_runtime import runtime_of
from .firmware_updates import existing_tracker
from .heat_generator_sensor import heat_generator_diagnostics
from .heat_source_lists import resource_structure
from .holidays import (
    parse_holiday_state,
    parse_holiday_write_configuration,
)
from .humidity_reading import humidity_state
from .icom_diagnostics import icom_diagnostics
from .icom_profile import is_icom_gateway
from .icom_supplements import display_with_code
from .legacy_bus_controls import can_diagnostics, reported_levels
from .local_only import hybrid_detected_from, hybrid_evidence, volume_flow_path
from .local_only_cleanup import diagnostics as local_only_cleanup_diagnostics
from .local_only_heal import diagnostics as local_only_heal_diagnostics
from .local_probe import GatewayBrand
from .local_setup_history import cloud_sign_in_history, local_setup_history
from .observations import (
    Observation,
    from_cloud_snapshot,
    from_local_observation,
    pair_for_path,
    pair_observations,
    pair_summary,
)
from .open_web_api_key_entry import MODULE_NOTES, bound_gateways
from .performance_history import performance_diagnostics
from .plant_inputs import (
    current_plant,
    gateway_class,
    plant_diagnostics,
    plant_has_values,
)
from .pointt import Gateway, Resource
from .pointt.redaction import diagnostic_resource_path, resource_path_template
from .program_names import (
    config_issue,
    is_circuit_name_path,
    is_name_path,
    is_zone_name_path,
    k30_k40_gateway,
)
from .read_contracts import assess_runtime, is_monitor_collection, is_runtime_path
from .request_gate import Purpose
from .resource_catalog import (
    PollGroup,
    capability_maturity,
    entity_enabled_by_default,
    poll_group,
    resource_name,
    supports_entity,
)
from .rrc_programs import (
    DAY,
    WEEK,
    parse_schedule,
    point_shapes,
    program_names,
    schedule_issues,
    selection_issue,
)
from .rrc_write import CORE_CONTRACT
from .runtime import BoschBuderusRuntimeData
from .softener_log import is_softener_log_path, log_diagnostics
from .start_counters import (
    assess_start_counter,
    is_start_counter_path,
    structure_summary,
)
from .startup_data import LICENSE_PATH, STARTUP_BUDGET_SECONDS, safe_technical_value
from .switch_program_edit import edit_issue, points_per_day, program_shapes
from .switch_programs import is_switch_program_path
from .system_update import REPORT_PATH as SYSTEM_UPDATE_REPORT_PATH
from .system_update import log_diagnostics as system_update_log_diagnostics
from .time_zone_names import async_load_zone_names
from .update_load import update_load_diagnostics
from .wallbox import WallboxCoordinator
from .water_softener import (
    is_water_softener,
    softener_capability,
    softener_schema_issue,
    softener_unit,
    softener_value,
)
from .write_policies import rrc_kwargs
from .writes import (
    ControlContext,
    EnumWritePolicy,
    NumberWritePolicy,
    assess_control,
    context_of,
)
from .zone_climate import zone_climate_diagnostics

DIAGNOSTICS_SCHEMA_VERSION = 57
# X147: the first field of a device's diagnostics (English, like the rest).
DEVICE_DIAGNOSTICS_NOTE = (
    "This file covers one device only. The paths, the answers of the gateway "
    "(such as 403 or 404) and the local access are only in the diagnostics of "
    "the entry: Settings → Devices & services → Bosch/Buderus Home Comfort → "
    '⋮ next to the entry (under "Hubs") → Download diagnostics. That file '
    "name starts with config_entry-."
)
_LOGGER = logging.getLogger(__name__)

if TYPE_CHECKING:
    from homeassistant.helpers.device_registry import DeviceEntry

    from .managed_entry import ManagedEntry


async def _local_setup_attempts(
    hass: HomeAssistant, entry_id: str, *, cloud: bool = False
) -> list[dict[str, str | None]]:
    try:
        history = (cloud_sign_in_history if cloud else local_setup_history)(
            hass, entry_id
        )
        return await history.async_attempts()
    except Exception:  # the rest of the report stays available
        return []


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: BoschBuderusConfigEntry
) -> dict[str, Any]:
    """Return schema, aggregates and reviewed metadata without private values."""
    from .managed_entry import ManagedEntry

    # The known time zone names of the selections (L-21), read once.
    await async_load_zone_names(hass)
    runtime = runtime_of(entry)
    try:
        cloud_data = EntryConfiguration(entry).cloud_data()
    except ValueError:
        # Diagnostics must remain available after a downgrade or broken setup.
        cloud_data = {}
    selected = cloud_data.get(CONF_GATEWAY_IDS, [])
    base: dict[str, Any] = {
        "diagnostics_schema": DIAGNOSTICS_SCHEMA_VERSION,
        "privacy": {
            "contains_raw_resource_values": False,
            "contains_credentials": False,
            "contains_stable_identifiers": False,
            "contains_user_defined_names": False,
        },
        "config": {
            "entry_version": entry.version,
            "entry_minor_version": entry.minor_version,
            "brand": _safe_token(cloud_data.get(CONF_BRAND)),
            "configured_gateway_count": len(selected)
            if isinstance(selected, list)
            else 0,
        },
        "update_load": update_load_diagnostics(hass),
        # #146 (the schema number stays 48): per gateway, the refusals of the
        # cloud data with HTTP 428 and their pause, the failed bulk items
        # (counts per status, the last ten with redacted error fields) and
        # whether the gateway list reports its password fields as set (flags,
        # never values).
        "cloud_data_access": access_diagnostics(hass, entry.entry_id, monotonic()),
        # Schema 47: the last local setup and cloud sign-in attempts, codes
        # and times only.
        "local_setup_attempts": await _local_setup_attempts(hass, entry.entry_id),
        "cloud_sign_in_attempts": await _local_setup_attempts(
            hass, entry.entry_id, cloud=True
        ),
        # Schema 54 (GA96, Q9): the setups of the entry since Home Assistant
        # started, each with its time and a fixed reason.
        "entry_setups": entry_setup_diagnostics(hass, entry.entry_id),
    }
    if isinstance(runtime, ManagedEntry):
        return _managed_diagnostics(base, runtime)
    base["authentication"] = [
        {"connection": number, **_access_authentication(hass, entry.entry_id, key)}
        for number, key in enumerate(_history_connections(hass, entry), 1)
    ]
    if not isinstance(runtime, BoschBuderusRuntimeData):
        return {
            **base,
            "setup": {"runtime_available": False},
            "request_metrics": {},
            "gateways": [],
        }
    gateway_reports = [
        _guarded_gateway_diagnostics(index, coordinator)
        for index, coordinator in enumerate(runtime.coordinators, start=1)
    ]
    if _contains_technical_values(gateway_reports):
        base["privacy"]["contains_raw_resource_values"] = True
        base["privacy"]["raw_resource_values_scope"] = "allowlisted_technical_metadata"
    return {
        **base,
        "setup": {"runtime_available": True},
        "request_metrics": runtime.client.metrics.snapshot(),
        "gateways": gateway_reports,
        "wallboxes": [coordinator.diagnostics() for coordinator in runtime.wallboxes],
        "pointt_air_conditioners": [
            coordinator.diagnostics() for coordinator in runtime.aircons
        ],
        "bacon": runtime.bacon.diagnostics()
        if runtime.bacon
        else {"configured": False},
    }


async def async_get_device_diagnostics(
    hass: HomeAssistant, entry: BoschBuderusConfigEntry, device: DeviceEntry
) -> dict[str, Any]:
    """Return the entity kinds and states of one device, without readings."""
    from .device_diagnostics import device_report

    report = device_report(hass, entry, device)
    privacy: dict[str, Any] = {
        "contains_raw_resource_values": False,
        "contains_credentials": False,
        "contains_stable_identifiers": False,
        "contains_user_defined_names": False,
    }
    component = report.get("component")
    if isinstance(component, dict) and component.get("version") is not None:
        # A component device shows the software version of its component.
        privacy["contains_raw_resource_values"] = True
        privacy["raw_resource_values_scope"] = "allowlisted_technical_metadata"
    return {
        "diagnostics_schema": DIAGNOSTICS_SCHEMA_VERSION,
        # X147: users sent this report where the entry's was needed.
        "note": DEVICE_DIAGNOSTICS_NOTE,
        "privacy": privacy,
        **report,
    }


def _history_connections(
    hass: HomeAssistant, entry: BoschBuderusConfigEntry
) -> list[str]:
    """Order loaded histories with the original cloud access first."""
    legacy = legacy_cloud_connection_id(entry.entry_id)
    keys = {legacy}
    connections = entry.data.get("connections")
    if isinstance(connections, dict):
        keys.update(
            key
            for key, value in connections.items()
            if isinstance(value, dict) and value.get("kind") == CLOUD_KIND
        )
    return sorted(
        (key for key in keys if loaded_auth_history(hass, entry.entry_id, key)),
        key=lambda key: (key != legacy, key),
    ) or [legacy]


def _access_authentication(
    hass: HomeAssistant, owner_id: str, connection_id: str
) -> dict[str, Any]:
    """Describe one access's token history without credentials or fingerprints."""
    manager = connection_token_manager(hass, owner_id, connection_id)
    recorder = loaded_auth_history(hass, owner_id, connection_id)
    if recorder is not None:
        return recorder.diagnostics(manager)
    report: dict[str, Any] = {"history_available": False}
    if manager is not None:
        report["current"] = {
            "access_token_remaining_s": round(manager.tokens.expires_at - time()),
            "has_refresh_token": bool(manager.tokens.refresh_token),
            "refresh_rejected": manager.refresh_rejected,
        }
    return report


def _key_access_extras(
    runtime: ManagedEntry,
    connection_id: str,
    driver: object,
    bindings: Mapping[str, int],
) -> dict[str, Any]:
    """OA-I-09: the request gate of the accesses with a key (pause of every
    access after a 429, its step, requests held back per purpose and reason,
    the last decisions), the note of the module check and the writes of 24
    hours (F-36) per binding as the running number of the export. No key,
    no gateway ID, no request ID."""
    extras: dict[str, Any] = {}
    gate_report = getattr(getattr(driver, "gate", None), "diagnostics", None)
    if callable(gate_report):
        found = gate_report()
        if isinstance(found, Mapping):
            extras["request_gate"] = {
                name: found.get(name)
                for name in ("access_paused", "backoff_step", "deferred", "decisions")
            }
    own = {
        binding: gateway
        for binding, gateway in sorted(
            bound_gateways(runtime.connections.snapshot, connection_id).items()
        )
        if binding in bindings
    }
    notes = runtime.hass.data.get(MODULE_NOTES)
    if isinstance(notes, Mapping):
        extras["module_notes"] = [
            {"binding": bindings[binding], "note": notes[gateway]}
            for binding, gateway in own.items()
            if isinstance(notes.get(gateway), str)
        ]
    writes = _automation_writes(getattr(driver, "gate", None), own, bindings)
    if writes:
        extras["writes"] = writes
    return extras


def _automation_writes(
    gate: object, own: Mapping[str, str], bindings: Mapping[str, int]
) -> list[dict[str, Any]]:
    """F-36 (OA-P-14): "many changes by automations": per binding the writes
    of the last 24 hours in the book of the gate and whether they passed the
    write target (0.15 q; then a change is read back only once). Only read
    from the gate: a gateway it never saw is left out."""
    view = getattr(gate, "view", None)
    exceeded = getattr(gate, "write_target_exceeded", None)
    if not callable(view) or not callable(exceeded):
        return []
    found = []
    for binding, gateway in own.items():
        current = view(gateway)
        if current is None:
            continue
        found.append(
            {
                "binding": bindings[binding],
                "writes_24h": round(
                    float(current.book.get(Purpose.WRITE.value, 0.0)), 1
                ),
                "above_write_target": bool(exceeded(gateway)),
            }
        )
    return found


def _managed_diagnostics(base: dict[str, Any], runtime: ManagedEntry) -> dict[str, Any]:
    """Use export-local numbers for relationships; never serialize configuration."""
    from .icom_source import IcomConnection
    from .managed_cloud import CloudConnection
    from .managed_local import LocalConnection

    state = runtime.connections
    snapshot = state.snapshot
    options = snapshot.to_options()
    connections = {key: number for number, key in enumerate(snapshot.connections, 1)}
    targets = {key: number for number, key in enumerate(snapshot.targets, 1)}
    bindings = {key: number for number, key in enumerate(snapshot.bindings, 1)}
    connection_reports = []
    binding_states: dict[str, str] = {}
    for key, number in connections.items():
        record = snapshot.connections[key]
        driver = state.connection_driver(key)
        facets = access_facets(state, key)
        if facets is not None:
            binding_states.update(facets.binding_states)
        report: dict[str, Any] = {
            "connection": number,
            "kind": record.kind
            if access_type(record.kind) is not None
            else "unsupported",
            "enabled": section(options, "connections")[key]["enabled"],
            "phase": state.connection_phase(key).value,
            # Schema 44 (B08): failed connection attempts, without messages.
            "failures": state.connection_failures(key),
            # Schema 46: the recent starts of the access and why.
            "starts": state.connection_starts(key),
            "request_metrics": {},
        }
        if (unknown := getattr(record, "unknown_access", None)) is not None:
            # X119: the marker of a kind of local access of a later version,
            # kept unused; a fixed key name, never a value of it.
            report["unknown_access"] = unknown
        # R9: the level of the request budget and what the key may do, only
        # for an access that keeps them (the Open Web API).
        if facets is not None and facets.level is not None:
            report["level"] = facets.level
        if facets is not None and facets.permission is not None:
            report["permission"] = facets.permission
        if record.kind == CLOUD_KIND:
            report["cloud_pause"] = cloud_pause_store(runtime.hass).diagnostics(
                (runtime.entry.entry_id, key)
            )
            # X108: the pause of the additional cloud of the same access.
            report["bacon_pause"] = cloud_pause_store(runtime.hass).diagnostics(
                service_key((runtime.entry.entry_id, key), BACON_SERVICE)
            )
            # P03-F2: the pause of the sign-in service of the same access.
            report["auth_pause"] = cloud_pause_store(runtime.hass).diagnostics(
                service_key((runtime.entry.entry_id, key), AUTH_SERVICE)
            )
            report["authentication"] = _access_authentication(
                runtime.hass, runtime.entry.entry_id, key
            )
        if isinstance(driver, CloudConnection):
            report["request_metrics"] = driver.resources.metrics.snapshot()
            account = driver.additional.account
            report["bacon"] = (
                account.diagnostics() if account is not None else {"configured": False}
            )
        elif isinstance(driver, LocalConnection | IcomConnection):
            report["local"] = [
                source.diagnostics() for source in driver.sources.values()
            ]
        elif callable(access := getattr(driver, "key_diagnostics", None)):
            # OA-4a: a key access reports its phase, holds, the state and
            # budget of each gateway as a running number; no key, no gateway
            # ID, no request ID, and it sends nothing. (No access of such a
            # kind can be set up yet; the schema number follows with it.)
            report["access"] = access()
            # OA-I-09 (Plan 6.7): the state of the shared request gate after a
            # 429 and why requests were held back, and the module check of a
            # gateway (OA-UX2 part B) per binding; never a key or an ID.
            report.update(_key_access_extras(runtime, key, driver, bindings))
        connection_reports.append(report)
    sources = []
    gateways: list[dict[str, Any]] = []
    wallboxes = []
    aircons = []
    for key, number in bindings.items():
        binding = snapshot.bindings[key]
        relationship = {
            "binding": number,
            "connection": connections[binding.connection_id],
            "target": targets[binding.target_id],
        }
        sources.append(
            {
                **relationship,
                "adapter": binding.adapter
                if adapter_type(binding.adapter) is not None
                else "unsupported",
                "enabled": section(options, "bindings")[key]["enabled"],
                "phase": state.source_phase(key).value,
                # Schema 44 (B08): failed source attempts, without messages.
                "failures": state.source_failures(key),
                # Schema 46: the recent starts of the source and why.
                "starts": state.source_starts(key),
            }
        )
        # R9 (plan 4.2): the state of a binding at gateway errors, when not "ok".
        if (binding_state := binding_states.get(key, "ok")) != "ok":
            sources[-1]["binding_state"] = binding_state
        value = state.source_data(key)
        if isinstance(value, BoschBuderusDataUpdateCoordinator):
            gateways.append(
                {
                    **_guarded_gateway_diagnostics(len(gateways) + 1, value),
                    **relationship,
                }
            )
        elif isinstance(value, WallboxCoordinator):
            wallboxes.append({**value.diagnostics(), **relationship})
        elif isinstance(value, AirconCoordinator):
            aircons.append({**value.diagnostics(), **relationship})
    # P16b.1: an iCom system without a cloud runs the same coordinator on
    # its gateway's tree; reported like a gateway of a binding.
    for target_id, view in state.target_views().items():
        if getattr(view, "reads_gateway_tree", False) is True and isinstance(
            view, BoschBuderusDataUpdateCoordinator
        ):
            gateways.append(
                {
                    **_guarded_gateway_diagnostics(len(gateways) + 1, view),
                    "target": targets.get(target_id),
                    "local_tree": True,
                    "local_control": getattr(view, "local_control", False) is True,
                }
            )
    base["config"].pop("brand", None)
    base["config"]["configured_gateway_count"] = sum(
        target.kind == "pointt_object" for target in snapshot.targets.values()
    )
    views = _views_without_cloud(runtime, targets)
    if _contains_technical_values(gateways) or any(
        (view.get("heat_generator") or {}).get("modules")
        or plant_has_values(view.get("plant"))
        for view in views
    ):
        base["privacy"]["contains_raw_resource_values"] = True
        base["privacy"]["raw_resource_values_scope"] = "allowlisted_technical_metadata"
    return {
        **base,
        "setup": {"runtime_available": True},
        "request_metrics": {},
        "connections": connection_reports,
        "targets": [
            {
                "target": number,
                "kind": snapshot.targets[key].kind
                if snapshot.targets[key].kind
                in ("pointt_object", "standalone_device", "local_installation")
                else "unsupported",
                "binding_count": sum(
                    item.target_id == key for item in snapshot.bindings.values()
                ),
                # The brand the gateway reported at the local setup, or that
                # it reported none the integration knows.
                **(
                    {"gateway_brand": _local_brand(snapshot.targets[key])}
                    if snapshot.targets[key].kind == "local_installation"
                    else {}
                ),
            }
            for key, number in targets.items()
        ],
        "sources": sources,
        "observation_pairs": _observation_pairs(runtime, targets),
        "local_plant_view": _local_plant_views(runtime, targets),
        # P49b: systems shown from their local readings alone (count only).
        "local_plant_targets": len(runtime.connections.target_views()),
        "views_without_cloud": views,
        # Schema 47: a detected hybrid system; its volume flows stay unverified.
        "hybrid_volume_flow": _hybrid_volume_flow(runtime, targets),
        "inventory": {
            "healthy": runtime.inventory.healthy,
            "retained_entity_count": len(runtime.inventory.entities),
        },
        "gateways": gateways,
        "wallboxes": wallboxes,
        "pointt_air_conditioners": aircons,
    }


def _contains_technical_values(reports: list[dict[str, Any]]) -> bool:
    """Reviewed technical values, the product names of the heat generator
    modules (schema 47), the components and type values of the plant
    (schema 49) or reduced log lines of a software update (X126) are part of
    the report."""
    return any(
        report.get("technical_metadata")
        or (report.get("heat_generator") or {}).get("modules")
        or plant_has_values(report.get("plant"))
        or (report.get("system_update_logs") or {}).get("log_lines")
        for report in reports
    )


def _add_counters(
    total: dict[str, dict[str, Any]], summary: dict[str, dict[str, Any]]
) -> None:
    """Add counter figures of several sources of the same target."""
    for name, item in summary.items():
        entry = total.setdefault(name, {"shown": {}, "switches": 0, "blocked": 0})
        for source, count in item["shown"].items():
            entry["shown"][source] = entry["shown"].get(source, 0) + count
        entry["switches"] += item["switches"]
        entry["blocked"] += item["blocked"]


def _merged_names(selections: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Catalog measurement names per cloud reason; no values, paths or IDs."""
    merged: dict[str, set[str]] = {}
    for item in selections:
        for reason, names in item.get("cloud_reason_measurements", {}).items():
            merged.setdefault(reason, set()).update(names)
    return {reason: sorted(names) for reason, names in sorted(merged.items())}


def _merged_write_checks(
    selections: list[dict[str, Any]],
) -> dict[str, dict[str, int]]:
    """Local read-backs after confirmed cloud writes, per catalog measurement."""
    merged: dict[str, Counter[str]] = {}
    for item in selections:
        for name, counts in item.get("write_checks", {}).items():
            merged.setdefault(name, Counter()).update(counts)
    return {
        name: dict(sorted(counts.items())) for name, counts in sorted(merged.items())
    }


def _observation_pairs(
    runtime: ManagedEntry, targets: dict[str, int]
) -> list[dict[str, Any]]:
    """Compare catalog pairs per target without values, paths or identifiers."""
    state = runtime.connections
    snapshot = state.snapshot
    reports = []
    for target_key, number in targets.items():
        cloud: list[Observation] = []
        local: list[Observation] = []
        selections: list[dict[str, Any]] = []
        counters: dict[str, dict[str, Any]] = {}
        for binding_key, binding in snapshot.bindings.items():
            if binding.target_id != target_key:
                continue
            value = state.source_data(binding_key)
            if isinstance(value, BoschBuderusDataUpdateCoordinator):
                if value.local_selection is not None:
                    selections.append(value.local_selection.summary(value.data or {}))
                if value.counter_guard is not None:
                    _add_counters(counters, value.counter_guard.summary())
                cloud.extend(
                    from_cloud_snapshot(
                        item, connection_id=binding.connection_id, target_id=target_key
                    )
                    for path, item in (value.data or {}).items()
                    if pair_for_path(path) is not None
                )
            elif binding.adapter == "k40_local":
                local_state = state.local_state(binding_key)
                if local_state is None:
                    continue
                local.extend(
                    from_local_observation(
                        item,
                        connection_id=binding.connection_id,
                        target_id=target_key,
                        current=True,
                    )
                    for item in local_state.current_observations
                    if pair_for_path(item.request.path) is not None
                )
        if cloud or local or selections:
            reports.append(
                {
                    "target": number,
                    "cloud_observations": len(cloud),
                    "local_observations": len(local),
                    **pair_summary(pair_observations(cloud, local)),
                    "local_values": {
                        "enabled": any(item["enabled"] for item in selections),
                        "eligible": sum(
                            item["eligible_entities_sources"] for item in selections
                        ),
                        "using_local": sum(item["using_local"] for item in selections),
                        "using_cloud": sum(item["using_cloud"] for item in selections),
                        "cloud_reasons": dict(
                            sorted(
                                sum(
                                    (
                                        Counter(item["cloud_reasons"])
                                        for item in selections
                                    ),
                                    Counter(),
                                ).items()
                            )
                        ),
                        "cloud_reason_measurements": _merged_names(selections),
                        "write_checks": _merged_write_checks(selections),
                    },
                    "counters": counters,
                }
            )
    return reports


def _hybrid_volume_flow(
    runtime: ManagedEntry, targets: dict[str, int]
) -> list[dict[str, Any]]:
    """Schema 47: whether a system is a hybrid system, per target.

    Its volume flows are shown as reported, never rescaled; on a hybrid
    system they are marked as unverified until a comparison with the
    device's own display confirms them. Fixed codes and counts only: no
    values, paths or identifiers.
    """
    state = runtime.connections
    snapshot = state.snapshot
    reports = []
    for target_key, number in targets.items():
        readings: list[tuple[str, object]] = []
        plant_evidence: list[str] = []
        for binding_key, binding in snapshot.bindings.items():
            if binding.target_id != target_key:
                continue
            value = state.source_data(binding_key)
            if isinstance(value, BoschBuderusDataUpdateCoordinator):
                try:
                    plant = current_plant(value)
                except Exception:  # the plant model never stops a report
                    plant = None
                if plant is not None:
                    plant_evidence.extend(plant.evidence)
                data = value.data or {}
                for path, resource in value.resources.items():
                    current = data[path].resource if path in data else resource
                    readings.append(
                        (path, current.value if current.has_value else None)
                    )
            elif binding.adapter == "k40_local":
                local_state = state.local_state(binding_key)
                if local_state is not None:
                    readings.extend(
                        (item.request.path, getattr(item.data, "value", None))
                        for item in local_state.current_observations
                    )
        if not readings:
            continue
        evidence = hybrid_evidence(readings, plant_evidence)
        detected = hybrid_detected_from(readings, plant_evidence)
        reports.append(
            {
                "target": number,
                "hybrid_detected": detected,
                "evidence": list(evidence),
                "volume_flow_readings": len(
                    {path for path, _ in readings if volume_flow_path(path)}
                ),
                "volume_flow": "unverified" if detected else "as_reported",
            }
        )
    return reports


def _views_without_cloud(
    runtime: ManagedEntry, targets: dict[str, int]
) -> list[dict[str, Any]]:
    """A5: plants shown without a running cloud, per target.

    The kind of view, whether its local error list is current, how many of
    its entities are shown and available, and its active fault count; P94:
    the entities without a value with masked paths and fixed reasons. No
    identifiers or values.
    """
    state = runtime.connections
    snapshot = state.snapshot
    views: list[tuple[str, str, Any]] = [
        (target_id, "target_view", view)
        for target_id, view in state.target_views().items()
    ]
    for binding_key, binding in snapshot.bindings.items():
        view = state.retained_data(binding_key)
        if view is not None and state.source_data(binding_key) is None:
            views.append((binding.target_id, _view_kind(view), view))
    registry = er.async_get(runtime.hass)
    entries = er.async_entries_for_config_entry(registry, runtime.entry.entry_id)
    reports = []
    for target_id, kind, view in views:
        try:
            gateway = view.gateway.gateway_id
            shown = [
                entry
                for entry in entries
                if entry.disabled_by is None
                and entry.unique_id.startswith(f"{gateway}:")
            ]
            available = sum(
                (item := runtime.hass.states.get(entry.entity_id)) is not None
                and item.state != "unavailable"
                for entry in shown
            )
            faults = view.faults
            reports.append(
                {
                    "target": targets.get(target_id),
                    "kind": kind,
                    "local_list_decides": faults.local_authority is True,
                    "local_list_current": faults.local_list_current,
                    "entities": len(shown),
                    "entities_available": available,
                    # P94 (#146, #166): which of them show no value and why.
                    "entities_without_value": _entities_without_value(
                        runtime, view, shown
                    ),
                    "active_faults": len(faults.active_faults),
                    # Schema 47: as in the gateway report.
                    **(
                        {"heat_generator": generators}
                        if (generators := heat_generator_diagnostics(view)) is not None
                        else {}
                    ),
                    # Schema 49: as in the gateway report.
                    **(
                        {"plant": _with_component_devices(plant, view)}
                        if (plant := plant_diagnostics(view)) is not None
                        else {}
                    ),
                }
            )
        except Exception:  # the report must stay available
            _LOGGER.debug("View without a cloud not reportable", exc_info=True)
            reports.append({"target": targets.get(target_id), "error": "unavailable"})
    return sorted(reports, key=lambda item: (item["target"] or 0, item.get("kind", "")))


def _entities_without_value(
    runtime: ManagedEntry, view: Any, entries: list[er.RegistryEntry]
) -> dict[str, object]:
    """P94: the entities of a view without a value, each with a fixed reason
    (``entity_gaps``); for an iCom gateway read in full through its local
    access with the display code of its answer. Guarded: an error gives a
    fixed note, the rest of the view stays."""
    try:
        return entities_without_value(
            view,
            entries,
            runtime.hass.states.get,
            icom=getattr(view, "reads_gateway_tree", False) is True,
        )
    except Exception:  # the report must stay available
        _LOGGER.debug("Entities without a value not reportable", exc_info=True)
        return {"error": "unavailable"}


def _with_component_devices(plant: dict[str, Any], view: Any) -> dict[str, Any]:
    """The block ``plant`` with ``component_devices`` (whether the option is
    on and how many component devices the gateway has)."""
    from .component_devices import diagnostics as component_devices

    if "error" in plant or (devices := component_devices(view)) is None:
        return plant
    return {**plant, "component_devices": devices}


def _view_kind(view: Any) -> str:
    """The kind of a view kept without a running cloud source."""
    if getattr(view, "read_only_view", False) is True:
        return "local_plant"
    if view.faults.local_authority is not True:
        # Kept for a cloud expected back (sign-in required, outage): the
        # cloud still decides the faults (P42).
        return "kept_for_cloud"
    return "dormant" if getattr(view, "inventory_view", False) else "held"


def _local_plant_views(
    runtime: ManagedEntry, targets: dict[str, int]
) -> list[dict[str, Any]]:
    """Shadow comparison (P49b): the entities the local readings alone would
    give, against the running cloud and the registry. Builds no entities and
    sends no request; unique IDs after the gateway only, never values."""
    state = runtime.connections
    snapshot = state.snapshot
    entries = er.async_entries_for_config_entry(
        er.async_get(runtime.hass), runtime.entry.entry_id
    )
    reports = []
    for target_key, number in targets.items():
        coordinators: list[BoschBuderusDataUpdateCoordinator] = []
        observations: list[Any] = []
        local_access = False
        for binding_key, binding in snapshot.bindings.items():
            if binding.target_id != target_key:
                continue
            value = state.source_data(binding_key)
            if isinstance(value, BoschBuderusDataUpdateCoordinator):
                coordinators.append(value)
            elif binding.adapter == "k40_local":
                local_state = state.local_state(binding_key)
                if local_state is not None:
                    local_access = True
                    observations.extend(local_state.current_observations)
        if not local_access or not coordinators:
            continue
        for coordinator in coordinators:
            try:
                report = _local_plant_view(coordinator, observations, entries)
            except Exception:  # the report must stay available
                _LOGGER.debug("Local plant view not available", exc_info=True)
                report = {"error": "unavailable"}
            reports.append({"target": number, **report})
    return reports


def _local_plant_view(
    coordinator: BoschBuderusDataUpdateCoordinator,
    observations: list[Any],
    entries: list[er.RegistryEntry],
) -> dict[str, Any]:
    from .local_plant_view import (
        build_local_plant_view,
        compatible_templates,
        description_shapes,
        registry_shapes,
        shadow_comparison,
    )

    cloud_paths = frozenset(coordinator.resources)
    # Built from the local readings and the cloud's path list alone, as from
    # the saved inventory without the cloud: no cloud metadata as templates.
    view = build_local_plant_view(observations, cloud_paths=cloud_paths)
    templates = {
        path: item.resource
        for path, item in (coordinator.data or {}).items()
        if item.available and item.freshness is Freshness.FRESH
    }
    registry, per_source = registry_shapes(entries, coordinator.gateway.gateway_id)
    return shadow_comparison(
        view,
        cloud=description_shapes(coordinator.resources),
        registry=registry,
        cloud_paths=cloud_paths,
        templates_compatible=compatible_templates(view, templates),
        per_source_entities=per_source,
        icom_supplements=context_of(coordinator).icom,
    )


def _guarded_gateway_diagnostics(
    number: int, coordinator: BoschBuderusDataUpdateCoordinator
) -> dict[str, object]:
    """X82: the report of one gateway. An unexpected shape in any of its
    parts gives a fixed note for this gateway; the rest of the download
    stays available."""
    try:
        return _gateway_diagnostics(number, coordinator)
    except Exception:  # the report must stay available
        _LOGGER.debug("Gateway report not available", exc_info=True)
        return {"label": f"gateway_{number}", "error": "unavailable"}


def _gateway_diagnostics(
    number: int, coordinator: BoschBuderusDataUpdateCoordinator
) -> dict[str, object]:
    resources = tuple(coordinator.resources.values())
    context = context_of(coordinator)
    # I194: the reported heating circuit levels, the entity builder's basis.
    levels = reported_levels(coordinator.resources)
    resource_types = Counter(
        _safe_token(item.metadata.resource_type) for item in resources
    )
    # The group each path is actually polled in (O51 included).
    polling_groups = Counter(
        coordinator.polling_group(item).value for item in resources
    )
    maturity_levels = Counter(
        capability_maturity(item.path).value for item in resources
    )
    snapshots = coordinator.data or {}
    errors = Counter(
        _safe_token(snapshot.last_error_category)
        for snapshot in snapshots.values()
        if snapshot.last_error_category is not None
    )
    fault_state = coordinator.faults.diagnostics()
    supported_fault_resources_value = fault_state.pop("supported_resources")
    supported_fault_resources = (
        supported_fault_resources_value
        if isinstance(supported_fault_resources_value, tuple | list)
        else ()
    )
    fault_resource_results_value = fault_state.pop("resource_results")
    fault_resource_results = (
        fault_resource_results_value
        if isinstance(fault_resource_results_value, dict)
        else {}
    )
    holiday_state = parse_holiday_state(
        coordinator.resources,
        fallback_timezone=dt_util.get_default_time_zone(),
        timezones=coordinator.holiday_timezones,
    )
    current_holiday_resources = {
        path: snapshot.resource
        for path, snapshot in snapshots.items()
        if snapshot.available and snapshot.freshness is Freshness.FRESH
    }
    supported_without_value_count = sum(
        _supported_without_value(resource, snapshots.get(resource.path))
        for resource in resources
    )
    return {
        "label": f"gateway_{number}",
        "device_class": _gateway_class(coordinator.gateway),
        # P17.1: a K21 gateway is recognised; its support is expected, untested.
        **_k21_support(coordinator.gateway),
        "device_profile": "water_softener"
        if is_water_softener(coordinator.gateway, coordinator.resources)
        else "rrc2"
        if rrc.profile_evidence(coordinator.gateway.device_type, coordinator.resources)
        else "generic",
        "rrc_profile": _rrc_profile_diagnostics(coordinator),
        # The plant's recordings: reads, series and import, without values.
        "recordings": _recordings_diagnostics(coordinator),
        "softener_entities": _softener_entity_registration(coordinator),
        "runtime": {
            **coordinator.diagnostics_summary(),
            # O41/O45/O51: counts and a fixed interval only.
            **coordinator.cloud_rate_summary(),
        },
        "discovery": _discovery_diagnostics(coordinator),
        # Per heating circuit the inputs of the calculated activity the plant
        # does not offer (no pump value: no activity sensor).
        "activity_inputs_missing": (
            {} if context.rrc_plant else activity_inputs_missing(coordinator)
        ),
        "discovery_recovery": {
            **coordinator.discovery_recovery.diagnostics(monotonic()),
            # X149: the controls the repair notice names (a count only).
            "controls_in_notice": getattr(coordinator, "missing_controls_named", 0),
        },
        # P93: the reads of a heating circuit's temporary setpoint after a
        # change to auto (counts only); not for a room controller.
        **(
            {"circuit_temporary_lookup": lookups.diagnostics()}
            if not context.rrc_plant
            and (lookups := coordinator.circuit_temporary_lookup) is not None
            else {}
        ),
        # Only for a zone controller; other gateways keep their report.
        **(
            {
                "zone_climates": zones,
                # Counts of the reads that look for the setpoint of a new mode.
                "zone_setpoint_recovery": coordinator.zone_recovery.diagnostics(),
            }
            if (zones := zone_climate_diagnostics(coordinator))
            else {}
        ),
        "rrc_programs": _rrc_program_diagnostics(coordinator),
        # S12/E04: only for an RRC controller; other gateways keep their report.
        **(
            {"rrc_features": _rrc_feature_diagnostics(coordinator)}
            if context.rrc_plant
            else {}
        ),
        # I1/I2: only for an iCom gateway; other gateways keep their report.
        **(
            {
                "icom": icom_diagnostics(
                    snapshots,
                    icom,
                    coordinator.write_read_back_delays(),
                    can_parts=_can_parts(coordinator),
                    holiday_writes=coordinator.icom_holiday_write_diagnostics(),
                )
            }
            if (icom := coordinator.icom_profile_diagnostics()) is not None
            else {}
        ),
        # Schema 47: the heat generator modules by role (product names and
        # hardware types only); iCom gateways follow the same rule, room
        # controllers get none. Guarded: an error gives a fixed note.
        **(
            {"heat_generator": generators}
            if (generators := heat_generator_diagnostics(coordinator)) is not None
            else {}
        ),
        # Schema 49: the plant model (components with their type numbers,
        # places and versions, the reported type values, the plant kind with
        # its evidence); never serial numbers. Water softeners get none.
        # Guarded: an error gives a fixed note.
        **(
            {"plant": _with_component_devices(plant, coordinator)}
            if (plant := plant_diagnostics(coordinator)) is not None
            else {}
        ),
        # The calculated defrost: states and counts only, no readings.
        "calculated_values": calculated_diagnostics(coordinator),
        # Local-only entities taken back from the cloud at setup: counts only.
        "local_only_healed": local_only_heal_diagnostics(coordinator),
        # E16: checks of local entities without a possible source: counts only.
        "local_only_cleanup": local_only_cleanup_diagnostics(coordinator),
        # Heating circuit settings and the iCom tariff: counts and types only.
        "circuit_controls": circuit_control_diagnostics(coordinator),
        # Silent mode window, low-noise operation, pool: counts only.
        "system_controls": system_controls_extra.diagnostics(coordinator.resources),
        # L-10: whether the cooling needs a gateway update, and for which
        # heating circuits (hc1 …); no values.
        "cooling_gateway_update": cooling_gateway_update.diagnostics(
            coordinator.discovery_diagnostics.paths
        ),
        # The performance factors' history: counts and states, no values.
        "performance": performance_diagnostics(coordinator),
        # I201: the swap of the brine temperatures' entity IDs, per pair.
        "brine_entity_ids": brine_entity_id_diagnostics(coordinator),
        "startup_inventory": coordinator.startup_inventory_diagnostics(monotonic()),
        "firmware_changes": coordinator.firmware.diagnostics(monotonic()),
        # X143: the controller signals the cloud lists: names, types and units,
        # values of a few setpoints and states only; K30/K40 family only. With
        # a refused list, `direct_probe` shows the direct reads of a few known
        # signals (paths and answers, values of the same short list only).
        **(
            {"cloud_signals": signals.diagnostics(monotonic())}
            if (signals := getattr(coordinator, "cloud_signals", None)) is not None
            and coordinator.cloud_signals_apply()
            else {}
        ),
        # F1: the firmware update list (read-only); no gateway ID, no links.
        "firmware_updates": _firmware_update_diagnostics(coordinator),
        # X126: the last log lines of the system's software update report,
        # reduced by an allowlist; only with a report.
        **(
            {"system_update_logs": logs}
            if (logs := _system_update_logs(coordinator)) is not None
            else {}
        ),
        "startup_data": _startup_diagnostics(coordinator),
        # Z2: counters and point counts only, no times or levels.
        "switch_program_writes": switch_program_write_diagnostics(coordinator),
        # Schema 53 (X115): the last write transactions with their requests,
        # answers and read-backs; masked paths and fixed codes, no values.
        "write_traces": coordinator.write_traces.as_dict(),
        # I194: the changes awaiting confirmation and how their waits ended.
        "write_confirmations": coordinator.write_confirmations.diagnostics(),
        "start_counter_recovery": coordinator.start_counter_recovery_diagnostics(),
        "technical_metadata": [
            {"path": diagnostic_resource_path(resource.path), "value": value}
            for resource in resources
            if (value := safe_technical_value(resource)) is not None
        ],
        "faults": {
            **fault_state,
            # O94: masked like every other path (hs1 stays, IDs are hidden).
            "supported_resources": tuple(
                sorted(
                    diagnostic_resource_path(path)
                    for path in supported_fault_resources
                    if isinstance(path, str)
                )
            ),
            "resource_results": _masked_results(fault_resource_results),
        },
        "holidays": {
            "supported_resources": holiday_state.supported_paths,
            "valid_period_count": len(holiday_state.periods),
            "invalid_period_count": holiday_state.invalid_period_count,
            "active_status_available": holiday_state.active is not None,
            "timezone_source": holiday_state.timezone_source,
            "calendar_writes_available": _calendar_writes_available(
                coordinator, current_holiday_resources
            ),
            # T8: a room controller's absence (calendar, away mode, boost)
            # is reported in its own block, not here.
            **(
                {"room_controller_absence": "rrc_features.contracts.absence"}
                if context.rrc_plant
                else {}
            ),
            "formats": {
                "modern": any(
                    path.startswith("/holidayMode/")
                    for path in current_holiday_resources
                ),
                "icom": any(
                    path.startswith("/system/holidayModes/")
                    for path in current_holiday_resources
                ),
                "wddw2": "/system/holidayMode" in current_holiday_resources,
            },
        },
        "inventory": {
            "resource_count": len(resources),
            "writable_count": sum(item.metadata.writable for item in resources),
            "entity_supported_count": sum(supports_entity(item) for item in resources),
            "resource_types": dict(sorted(resource_types.items())),
            "polling_groups": dict(sorted(polling_groups.items())),
            "maturity_levels": dict(sorted(maturity_levels.items())),
            "current_error_categories": dict(sorted(errors.items())),
            "supported_without_value_count": supported_without_value_count,
        },
        "capabilities": [
            _capability_diagnostics(
                resource,
                snapshots.get(resource.path),
                coordinator.capability_metrics(resource.path),
                coordinator.unknown_enum_value_count(resource.path),
                coordinator.resource_pause_remaining_seconds(resource.path),
                group=coordinator.polling_group(resource),
                context=context,
                icom_tree=getattr(coordinator, "reads_gateway_tree", False) is True,
                paths=levels,
            )
            for resource in sorted(
                resources, key=lambda item: _path_template(item.path)
            )
        ],
    }


def _system_update_logs(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, object] | None:
    """X126: the reduced log lines of the last software update report read."""
    snapshot = (coordinator.data or {}).get(SYSTEM_UPDATE_REPORT_PATH)
    resource = (
        snapshot.resource
        if snapshot is not None
        else coordinator.resources.get(SYSTEM_UPDATE_REPORT_PATH)
    )
    return system_update_log_diagnostics(resource)


def _masked_results(results: Mapping[Any, Any]) -> dict[str, object]:
    """The last result of each fault source by masked path. X101: several
    sources under one masked path (the error lists of several devices) give
    the number of each result instead of only the last one."""
    grouped: dict[str, list[str]] = {}
    for path, result in results.items():
        if isinstance(path, str):
            grouped.setdefault(diagnostic_resource_path(path), []).append(
                _safe_token(result)
            )
    return {
        path: items[0] if len(items) == 1 else dict(sorted(Counter(items).items()))
        for path, items in sorted(grouped.items())
    }


def _rrc_program_diagnostics(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, object]:
    """#113 (RRC-02): why each RRC zone offers a program selection or not.

    Counts and stable reason tokens only; no program names or values.
    """
    snapshots = coordinator.data or {}

    def current(path: str) -> Resource | None:
        snapshot = snapshots.get(path)
        if snapshot is not None and snapshot.available:
            return snapshot.resource
        return coordinator.resources.get(path)

    programs = current(rrc.PROGRAM_LIST)
    snapshot = snapshots.get(rrc.PROGRAM_LIST)
    state = (
        "missing"
        if rrc.PROGRAM_LIST not in coordinator.resources
        else "current"
        if snapshot is not None
        and snapshot.available
        and snapshot.freshness is Freshness.FRESH
        else "not_current"
    )
    identifiers = rrc.listed_ids(programs) if programs is not None else None
    zones = [
        {
            "path": diagnostic_resource_path(path),
            "selection": reason
            if (reason := selection_issue(resource, programs)) is not None
            else "offered",
            "used": resource.metadata.used,
        }
        for path in sorted(coordinator.resources)
        if rrc.scalar_field(path) == "clockProgram"
        and (resource := current(path)) is not None
    ]
    return {
        "program_selections": len(zones),
        "program_selections_offered": sum(
            zone["selection"] == "offered" for zone in zones
        ),
        "program_list": state,
        "program_list_issue": rrc.list_issue(programs)
        if programs is not None
        else None,
        "program_count": len(identifiers) if identifiers is not None else 0,
        "program_names_readable": len(program_names(programs)),
        # P07.6: why programs are not created, renamed, copied or deleted
        # (a token, never a name).
        "program_management_issue": coordinator.rrc_program_admin_issue(),
        "zones": zones,
        # R4 (T4): the week and day programs, with their reasons.
        "schedules": _rrc_schedule_summary(coordinator),
    }


_MAX_SUMMARY_SHAPES = 8


def _rrc_schedule_summary(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, object]:
    """R4 (T4): per kind (week, day) how many programs are read and editable,
    and how often each reason occurs; no values or names.

    ``point_shapes`` counts the programs per switch point form: the key
    names and value types of a point, never a value.
    """
    snapshots = coordinator.data or {}
    summary: dict[str, object] = {}
    for kind, pattern in (("week", WEEK), ("day", DAY)):
        programs = [
            snapshot.resource
            if (snapshot := snapshots.get(path)) is not None and snapshot.available
            else resource
            for path, resource in sorted(coordinator.resources.items())
            if pattern.fullmatch(path)
        ]
        schedules = [parse_schedule(resource) for resource in programs]
        issues: Counter[str] = Counter()
        shapes: Counter[str] = Counter()
        for resource in programs:
            issues.update(schedule_issues(resource))
            shapes.update(point_shapes(resource))
        summary[kind] = {
            "count": len(programs),
            "readable": sum(item is not None for item in schedules),
            "editable": sum(item is not None and item.editable for item in schedules),
            "issues": dict(sorted(issues.items())),
            "point_shapes": dict(sorted(shapes.items())[:_MAX_SUMMARY_SHAPES]),
        }
    return summary


def _firmware_update_diagnostics(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, object]:
    """F1: the reads of the firmware update list, once the update platform
    started them; versions and result classes only."""
    tracker = existing_tracker(coordinator)
    if tracker is None:
        return {"active": False, "result": None}
    return tracker.diagnostics()


def _rrc_feature_diagnostics(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, object]:
    """S12/E04: each RRC contract's value-free report and write counters.

    ``core`` counts the RRC writes outside the contracts (zone mode, manual
    temperature, program). E17: ``confirmation`` is ``partly_confirmed``
    only for a contract with functions confirmed on a real controller
    (``rrc_confirmations``), otherwise ``unconfirmed``.
    """
    snapshots = coordinator.data or {}
    resources = dict(coordinator.resources)
    resources.update(
        (path, snapshot.resource)
        for path, snapshot in snapshots.items()
        if snapshot.available
    )
    reports = rrc_contracts.diagnostics(resources)
    stats = coordinator.rrc_write_stats
    contracts: dict[str, object] = {}
    watch = rrc_boost.limit_watch(coordinator)
    for name in (*reports, CORE_CONTRACT):
        report = reports.get(name)
        contracts[name] = {
            **(report if isinstance(report, dict) else rrc_confirmations.report(name)),
            # The last reason the boost settings had no limits, with its
            # age in seconds, also after it went away.
            **(
                watch.diagnostics(monotonic())
                if name == "absence" and watch is not None and isinstance(report, dict)
                else {}
            ),
            "writes": stats.snapshot(name),
        }
    return {
        "confirmation": rrc_confirmations.overall(),
        "read_back_delays": list(coordinator.write_read_back_delays()),
        "awaiting_late_confirmation": stats.awaiting(),
        # W5: the energy history import, without values or dates.
        "energy_history": rrc_energy_statistics.diagnostics(coordinator),
        "contracts": contracts,
    }


def _rrc_profile_diagnostics(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, object]:
    """C8 (CT-A02 to CT-A04, E02, E04): an RRC 2.0 room controller.

    Counts, stable tokens and the firmware version only; no names, no device
    identifiers and no radio keys. ``confirmation`` is the one of the room
    controller functions as a whole (``rrc_confirmations.overall``), with the
    controller they were confirmed on; ``physical_device_verified`` stays
    ``false``, since the diagnostics cannot tell which controller this is.
    """
    snapshots = coordinator.data or {}
    resources = dict(coordinator.resources)
    resources.update(
        (path, snapshot.resource)
        for path, snapshot in snapshots.items()
        if snapshot.available
    )
    evidence = rrc.profile_evidence(coordinator.gateway.device_type, resources)
    discovery = coordinator.discovery_diagnostics.snapshot()
    access = {
        "forbidden_paths": discovery["forbidden_paths"],
        "access_reason": discovery["access_reason"],
    }
    if not evidence:
        return {"profile": None, **access}
    zones = {match.group(1) for path in resources if (match := rrc.ZONE.match(path))}
    if (zone_list := resources.get(rrc.ZONE_LIST)) is not None:
        zones.update(str(item) for item in rrc.listed_ids(zone_list) or ())
    programs = resources.get(rrc.PROGRAM_LIST)
    device_list = resources.get(rrc.DEVICE_LIST)
    devices = rrc_devices.parse_devices(device_list) or ()
    snapshot = snapshots.get(rrc.DEVICE_LIST)
    product = resources.get(rrc.PRODUCT_TYPE_PATH)
    firmware = resources.get("/gateway/versionFirmware")
    return {
        "profile": "rrc2",
        "evidence": list(evidence),
        "confirmation": (confirmation := rrc_confirmations.overall()),
        "confirmed_on": rrc_confirmations.CONFIRMED_ON
        if confirmation != rrc_confirmations.UNCONFIRMED
        else None,
        "physical_device_verified": False,
        "local_access": "not_available",
        "product_type": None
        if product is None
        else rrc.PRODUCT_TYPE
        if rrc.is_product_type(product.value)
        else "other",
        "firmware": _safe_token(firmware.value)
        if firmware is not None and isinstance(firmware.value, str)
        else None,
        "zone_count": len(zones),
        "program_count": len(rrc.listed_ids(programs) or ()) if programs else 0,
        "device_list": "missing"
        if rrc.DEVICE_LIST not in coordinator.resources
        else "current"
        if snapshot is not None
        and snapshot.available
        and snapshot.freshness is Freshness.FRESH
        else "not_current",
        "device_list_issue": rrc.list_issue(device_list) if device_list else None,
        "device_count": len(devices),
        "device_types": dict(
            sorted(Counter(_safe_token(item.kind) for item in devices).items())
        ),
        "devices_with_low_battery": sum(item.battery == "low" for item in devices),
        "device_fields_missing": rrc_devices.field_issues(devices),
        "device_firmware_read": sum(
            rrc.RADIO_FIRMWARE.fullmatch(path) is not None for path in resources
        ),
        **access,
    }


def _softener_entity_registration(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> list[dict[str, object]]:
    """Distinguish capability eligibility from local HA registration and state."""
    registry = er.async_get(coordinator.hass)
    entities = er.async_entries_for_config_entry(
        registry, coordinator._config_entry.entry_id
    )
    result: list[dict[str, object]] = []
    for path in sorted(coordinator.resources):
        if softener_capability(path) is None:
            continue
        stem = f"{coordinator.gateway.gateway_id}:{path.strip('/').replace('/', ':')}"
        registrations: list[dict[str, object]] = []
        for entity in entities:
            if entity.unique_id != stem and not entity.unique_id.startswith(stem + ":"):
                continue
            state = coordinator.hass.states.get(entity.entity_id)
            registrations.append(
                {
                    "platform": entity.domain,
                    "disabled": entity.disabled_by is not None,
                    "state": "not_loaded"
                    if state is None
                    else "unavailable"
                    if state.state == "unavailable"
                    else "unknown"
                    if state.state == "unknown"
                    else "available",
                }
            )
        result.append(
            {
                "path": diagnostic_resource_path(path),
                "registered": bool(registrations),
                "entities": registrations,
            }
        )
    return result


def _capability_diagnostics(
    resource: Resource,
    snapshot: ResourceSnapshot | None,
    metrics: dict[str, object],
    unknown_enum_values_detected: int,
    polling_pause_remaining_seconds: int = 0,
    *,
    group: PollGroup | None = None,
    context: ControlContext | None = None,
    icom_tree: bool = False,
    paths: Collection[str] | None = None,
) -> dict[str, object]:
    """``group`` is the group the path is actually polled in, if known;
    ``context`` the gateway's write context (S11); ``icom_tree`` whether the
    gateway is an iCom gateway read in full through its local access (P94:
    then with the display code of the current answer); ``paths`` the
    reported heating circuit levels (``legacy_bus_controls.reported_levels``,
    for the default of a control that depends on them)."""
    rrc_plant = context is not None and context.rrc_plant
    available: bool | None = None
    freshness: str | None = None
    source: str | None = None
    error_category: str | None = None
    consecutive_failures = 0
    if snapshot is not None:
        available = snapshot.available
        freshness = snapshot.freshness.value
        source = snapshot.source.value
        error_category = _optional_safe_token(snapshot.last_error_category)
        consecutive_failures = max(0, snapshot.consecutive_failures)
    return {
        "path": diagnostic_resource_path(resource.path),
        "path_template": _path_template(resource.path),
        "name": resource_name(
            diagnostic_resource_path(resource.path), **rrc_kwargs(rrc_plant)
        ),
        "resource_type": _safe_token(resource.metadata.resource_type),
        "unit": _safe_unit(resource.metadata.unit),
        "poll_group": (group or poll_group(resource)).value,
        "polling_paused": polling_pause_remaining_seconds > 0,
        "polling_pause_remaining_seconds": polling_pause_remaining_seconds,
        "entity_supported": supports_entity(resource, **rrc_kwargs(rrc_plant)),
        "maturity": capability_maturity(resource.path, **rrc_kwargs(rrc_plant)).value,
        "entity_enabled_by_default": entity_enabled_by_default(
            resource.path, **rrc_kwargs(rrc_plant)
        ),
        "writable": resource.metadata.writable,
        "has_value": resource.has_value,
        "supported_without_value": _supported_without_value(resource, snapshot),
        "value_shape": _value_shape(resource),
        **(
            {"humidity_reading": state}
            if (state := humidity_state(resource)) is not None
            else {}
        ),
        "values_count": len(resource.values),
        # GA96 (Q4): of the lists of a heat source the field names and the
        # number of entries per kind, never a value.
        **(
            {"entry_structure": shape}
            if (shape := resource_structure(resource)) is not None
            else {}
        ),
        "references_count": len(resource.references),
        "allowed_values_count": len(resource.metadata.allowed_values),
        "has_minimum": resource.metadata.minimum is not None,
        "has_maximum": resource.metadata.maximum is not None,
        # Metadata fields of the wrong type, read as not reported.
        **(
            {"metadata_not_reported": list(resource.metadata.metadata_issues)}
            if resource.metadata.metadata_issues
            else {}
        ),
        "control": _control_diagnostics(resource, context, paths),
        **(
            {
                "rrc_contract": {
                    "physical_device_verified": False,
                    "used": resource.metadata.used,
                    "available": resource.metadata.available,
                    "availability_flags_valid": (
                        resource.metadata.availability_flags_valid
                    ),
                    # ZONE-14: a zone detail is valid by its own rules.
                    "reading_valid": (
                        rrc.detail_value(resource) is not None
                        if rrc.detail_field(resource.path)
                        else rrc.scalar_value(resource) is not None
                    )
                    if rrc.scalar_field(resource.path)
                    else None,
                    "schedule_shape_supported": (schedule := parse_schedule(resource))
                    is not None,
                    "existing_points_editable": schedule.editable
                    if schedule is not None
                    else False,
                    "new_points_supported": False,
                    # R4 (T4): why a program is not read or not editable.
                    **(
                        {
                            "schedule_issues": schedule_issues(resource),
                        }
                        if WEEK.fullmatch(resource.path) or DAY.fullmatch(resource.path)
                        else {}
                    ),
                }
            }
            if rrc.scalar_field(resource.path)
            or WEEK.fullmatch(resource.path)
            or DAY.fullmatch(resource.path)
            else {}
        ),
        **(
            {"energy_contract": energy_diagnostics(resource)}
            if is_energy_collection(resource)
            else {}
        ),
        **(
            {
                "duration_contract": {
                    "schema_supported": (
                        duration := assess_runtime(resource)
                    ).supported,
                    "rejection_reason": duration.reason,
                    "source_unit": duration.source_unit,
                    "unit_source": duration.unit_source,
                    "output_unit": "h",
                    "scale": duration.scale,
                    "parts": {
                        key or "scalar": {
                            "value_valid": reading.value is not None,
                            "rejection_reason": reading.reason,
                        }
                        for key, reading in duration.readings
                    },
                }
            }
            if is_runtime_path(resource.path)
            else {}
        ),
        **(
            {
                "collection_contract": {
                    "kind": "embedded_resource_collection",
                    "scalar_rejection_reason": "collection_not_scalar",
                    "child_read_policy": "advertised_reference_reads",
                }
            }
            if is_monitor_collection(resource.path)
            else {}
        ),
        **(
            {
                "water_softener": {
                    "evidence": "app_model",
                    "physical_device_verified": False,
                    "schema_rejection_reason": softener_schema_issue(resource),
                    "unit": softener_unit(resource),
                    "value_valid": softener_value(resource) is not None,
                    "write_release": "pending_device_verification",
                }
            }
            if softener_capability(resource.path) is not None
            else {}
        ),
        # P17.4: the form of a softener's regeneration log, without times.
        **(
            {"softener_log": log_diagnostics(resource)}
            if is_softener_log_path(resource.path)
            else {}
        ),
        **(
            {"start_counter": _start_counter_diagnostics(resource, available)}
            if is_start_counter_path(resource.path)
            else {}
        ),
        **(
            {
                "dhw_safety": {
                    "schema_supported": (
                        safety_assessment := assess_dhw_safety(resource)
                    ).supported,
                    "rejection_reason": safety_assessment.reason,
                    "value_valid": safety_assessment.value is not None,
                    "evidence": "app_model",
                    "physical_device_verified": False,
                }
            }
            if is_dhw_safety_path(resource.path)
            else {}
        ),
        **(_display_diagnostics(snapshot) if icom_tree else {}),
        "available": available,
        "freshness": freshness,
        "source": source,
        "last_error_category": error_category,
        "consecutive_failures": consecutive_failures,
        "unknown_enum_values_detected": unknown_enum_values_detected,
        "calls": metrics,
    }


def _display_diagnostics(snapshot: ResourceSnapshot | None) -> dict[str, object]:
    """P94 (#146): why the entity of a reading of an iCom gateway read in full
    through its local access shows no value (``icom_supplements.display``),
    with the name of the error entry of an ``error_marker``; None without a
    current answer. Never the value."""
    if (
        snapshot is None
        or not snapshot.available
        or snapshot.freshness is not Freshness.FRESH
    ):
        return {"display": None, "device_code": None}
    code, name = display_with_code(snapshot.resource)
    return {"display": code, "device_code": name}


def _start_counter_diagnostics(
    resource: Resource, available: bool | None
) -> dict[str, object]:
    """Report the sensor's decisions, never counts or vendor state content."""
    assessment = assess_start_counter(resource)
    return {
        "schema_supported": assessment.supported,
        "schema_rejection_reason": assessment.reason,
        "error_metadata_valid": resource.metadata.numeric_error_states_valid,
        "error_marker_count": len(resource.metadata.numeric_error_values),
        "readings": {
            key or "value": (
                "not_read"
                if available is None
                else "unavailable"
                if not available
                else reading.reason or "valid"
            )
            for key, reading in assessment.readings
        },
        # T3: the value-free form behind ``invalid_structure``.
        **(
            {"structure": structure}
            if (structure := structure_summary(resource)) is not None
            else {}
        ),
    }


def _control_diagnostics(
    resource: Resource,
    context: ControlContext | None = None,
    paths: Collection[str] | None = None,
) -> dict[str, object]:
    """Explain scalar control eligibility using the entity builders' checks.

    ``paths``: the reported heating circuit levels
    (``legacy_bus_controls.reported_levels``); with them the default follows
    the entity builder also where it depends on other paths (I194)."""
    assessment = assess_control(resource, context)
    policy = assessment.policy
    result: dict[str, object] = {
        "platform": assessment.platform,
        "eligible": assessment.eligible,
        "rejection_reason": assessment.rejection_reason,
        "enabled_by_default": assessment.enabled_by_default
        if policy is None or paths is None
        else family_controls.enabled_by_default(policy, resource.path, paths),
    }
    metadata = resource.metadata
    if policy is not None:
        result.update(
            writable=assessment.writable,
            current_value_issue=assessment.current_value_issue,
        )
    if isinstance(policy, EnumWritePolicy):
        result.update(
            advertised_known_options=sorted(
                policy.known.intersection(metadata.allowed_values)
            ),
            unrecognized_option_count=sum(
                value not in policy.known for value in metadata.allowed_values
            ),
            requires_all_options=policy.options_rule == "exact",
            offered_option_count=len(assessment.options),
            switch_supported=assessment.supports_switch,
            select_supported=assessment.supports_select,
        )
    elif isinstance(policy, NumberWritePolicy):
        result.update(
            minimum=_finite_bound(metadata.minimum),
            maximum=_finite_bound(metadata.maximum),
            ui_step=assessment.ui_step,
            write_step=None,
            unit=assessment.unit
            if assessment.unit in {"C", "F", "K", "°C", "°F", "mins", "min", "s", "h"}
            else None,
        )
    if resource.path in hybrid_controls.CONTROL_PATHS:
        # The reported limits, step, unit class and strategies; no values.
        hybrid = dict(hybrid_controls.diagnostics(resource))
        if context is not None:
            # P11.9: null while the gateway firmware is not known.
            hybrid["gateway_update_required"] = context.hybrid_update_required
        result["hybrid"] = hybrid
    if (switch := hc_controls_extra.switch_diagnostics(resource, policy)) is not None:
        # The advertised values a switch does not know; never the current one.
        result["switch"] = switch
    return result


def _finite_bound(value: float | None) -> float | None:
    return value if value is not None and math.isfinite(value) else None


def _calendar_writes_available(
    coordinator: BoschBuderusDataUpdateCoordinator,
    resources: Mapping[str, Resource],
) -> bool:
    """X95: whether the holiday calendar offers a change, checked as the
    calendar checks it, on the current readings: a new holiday also in a slot
    whose holiday has ended (the gateway's date), or a change of a holiday it
    shows."""
    if (
        parse_holiday_write_configuration(resources, today=coordinator.holiday_today())
        is not None
    ):
        return True
    state = parse_holiday_state(
        resources,
        fallback_timezone=dt_util.get_default_time_zone(),
        timezones=coordinator.holiday_timezones,
    )
    return any(
        parse_holiday_write_configuration(resources, source_path=period.source_path)
        is not None
        for period in state.periods
    )


def _supported_without_value(
    resource: Resource, snapshot: ResourceSnapshot | None
) -> bool:
    """Return whether a supported scalar capability currently has no value."""
    if snapshot is None or not snapshot.available:
        return False
    current = snapshot.resource
    return (
        supports_entity(current)
        and current.metadata.resource_type
        in {"booleanValue", "floatValue", "stringValue"}
        and not current.values
        and (not current.has_value or current.value is None)
    )


def _path_template(path: str) -> str:
    """Remove installation-specific logical IDs from a PointT path."""
    return resource_path_template(diagnostic_resource_path(path))


def _discovery_diagnostics(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, object]:
    """Return discovery decisions with useful but selectively redacted paths."""
    report = coordinator.discovery_diagnostics
    groups: dict[str, Counter[str]] = {}
    for path, item in report.paths.items():
        counters = groups.setdefault(_discovery_group(path), Counter())
        counters["paths_scheduled"] += 1
        counters["paths_requested"] += item.bulk_result != "not_attempted"
        counters["resources_discovered"] += item.discovered
        counters["paths_failed"] += item.failed
        catalog = item.source is DiscoveryPathSource.CATALOG
        counters["catalog_paths"] += catalog
        counters["catalog_paths_discovered"] += catalog and item.discovered
        counters["fallback_attempts"] += item.fallback_reason is not None
        counters["fallback_successes"] += item.fallback_result == "success"
        counters["fallback_failures"] += item.fallback_result not in (None, "success")
    snapshot = report.snapshot()
    snapshot["module_probes"] = _module_probes(coordinator, report.module_probes)
    return {
        **snapshot,
        "groups": {
            path: dict(sorted(counters.items()))
            for path, counters in sorted(groups.items())
        },
        "paths": [
            {
                "path": diagnostic_resource_path(path),
                "source": item.source.value,
                "read_policy": item.read_policy,
                "bulk_result": item.bulk_result,
                "fallback_reason": item.fallback_reason,
                "fallback_result": item.fallback_result,
                "discovered": item.discovered,
            }
            for path, item in sorted(
                report.paths.items(),
                key=lambda entry: diagnostic_resource_path(entry[0]),
            )
        ],
    }


def _module_probes(
    coordinator: BoschBuderusDataUpdateCoordinator, current: dict[str, object] | None
) -> dict[str, object] | None:
    """The targeted reads of this start's discovery; before one ran (a start
    from the inventory), the results of the last run kept in the plant
    model's stored row (``restored: true``)."""
    if current is not None:
        return current
    from .plant_inputs import existing_tracker

    tracker = existing_tracker(coordinator)
    if tracker is None or not tracker.loaded or not tracker.probes:
        return None
    now = int(time())
    results: list[dict[str, object]] = []
    for item in tracker.probes:
        entry = {key: item[key] for key in ("path", "rule", "result") if key in item}
        at = item.get("at")
        if isinstance(at, int) and not isinstance(at, bool):
            entry["seconds_ago"] = max(0, now - at)
        results.append(entry)
    return {"restored": True, "results": results}


def _startup_diagnostics(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, object]:
    """Describe pending reads locally without performing a diagnostic request."""
    state = coordinator.startup_data
    now = monotonic()
    masked = Counter(diagnostic_resource_path(path) for path in state.reads)
    indexes: dict[str, int] = {}
    seen: Counter[str] = Counter()
    for path in sorted(state.reads):
        if masked[shown := diagnostic_resource_path(path)] > 1:
            seen[shown] += 1
            indexes[path] = seen[shown]
    return {
        "scope": "current_entry_session",
        "successful_reads_repeat": False,
        "initial_entry_budget_seconds": STARTUP_BUDGET_SECONDS,
        "recovery_max_batch_paths": 30,
        "budget_exhaustions": state.budget_exhaustions,
        "logical_attempts": sum(read.attempts for read in state.reads.values()),
        "http_attempts_location": "request_metrics.requests_by_type.startup_metadata",
        "omitted": [
            {
                "path": LICENSE_PATH,
                "reason": "unused_license_document",
                "requested": False,
            }
        ]
        if state.omitted_license
        else [],
        "paths": [
            {
                "path": diagnostic_resource_path(path),
                # O94: the same masked path more than once (for example the
                # product name of two devices) is told apart by its number.
                **(
                    {"index": index} if (index := indexes.get(path)) is not None else {}
                ),
                "advertised": read.advertised,
                "registered_before_setup": read.registered,
                "active": read.active,
                "result": read.result,
                "pending": read.pending,
                "attempts": read.attempts,
                "consecutive_failures": read.failures,
                "last_attempt": read.last_attempt.isoformat()
                if read.last_attempt
                else None,
                "last_success": read.last_success.isoformat()
                if read.last_success
                else None,
                "next_attempt_in_seconds": max(0, math.ceil(read.next_attempt - now))
                if read.pending
                else None,
            }
            for path, read in sorted(state.reads.items())
        ],
    }


def _discovery_group(path: str) -> str:
    """Group discovery work by safe root or concrete logical circuit."""
    safe_path = diagnostic_resource_path(path)
    parts = safe_path.strip("/").split("/")
    if len(parts) >= 2 and re.fullmatch(
        r"(?:hc|dhw|hs|sc|sw|zone)\d+", parts[1], re.IGNORECASE
    ):
        return f"/{parts[0]}/{parts[1]}"
    return f"/{parts[0]}" if parts and parts[0] else "/"


def _gateway_class(gateway: Gateway) -> str:
    # P17.1: one rule for the diagnostics and the plant model.
    return gateway_class(gateway)


def _can_parts(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, dict[str, int]] | None:
    """P17b (P17.2 l): the counts per part of an iCom system on a CAN bus
    (paths read, answered, missing, registered entities); None elsewhere."""
    context = context_of(coordinator)
    if context.family != FAMILY_ICOM or context.bus != BUS_CAN:
        return None
    prefix = f"{coordinator.gateway.gateway_id}:"
    config_entry = getattr(coordinator, "config_entry", None)
    registered = (
        [
            entry.unique_id.removeprefix(prefix)
            for entry in er.async_entries_for_config_entry(
                er.async_get(coordinator.hass), config_entry.entry_id
            )
            if entry.unique_id.startswith(prefix)
        ]
        if config_entry is not None
        else []
    )
    return can_diagnostics(coordinator.resources, registered)


def _k21_support(gateway: Gateway) -> dict[str, str]:
    """P17.1: the support status of a K21 or K21RF gateway (it uses the
    general heating discovery); nothing for any other gateway."""
    if _gateway_class(gateway) in K21_CLASSES:
        return {"support_status": "expected_untested"}
    return {}


def _value_shape(resource: Resource) -> str:
    value = resource.value
    if not resource.has_value:
        return "values" if resource.values else "none"
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def _recordings_diagnostics(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, object]:
    try:
        return recordings.diagnostics(coordinator.hass, coordinator.gateway.gateway_id)
    except Exception:  # the rest of the report stays available
        _LOGGER.debug("Recordings not reportable", exc_info=True)
        return {"error": "unavailable"}


def _local_brand(target: Any) -> str:
    """A known brand token or ``not_reported``; never the reported text."""
    try:
        details = target.to_data().get("local_details")
    except Exception:  # the rest of the report stays available
        details = None
    brand = details.get("brand") if isinstance(details, dict) else None
    if isinstance(brand, str) and brand in tuple(GatewayBrand):
        return brand
    return "not_reported"


def _safe_token(value: object) -> str:
    if value is None:
        return "none"
    candidate = str(value)
    if re.fullmatch(r"[A-Za-z0-9_.-]{1,48}", candidate):
        return candidate
    return "other"


def _optional_safe_token(value: object | None) -> str | None:
    return None if value is None else _safe_token(value)


def _safe_unit(value: str | None) -> str:
    if value is None:
        return "none"
    return value if re.fullmatch(r"[A-Za-z0-9%./°_-]{1,16}", value) else "other"


def switch_program_write_diagnostics(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, object]:
    """Z2: the weekly program writes without times, levels or names.

    The counters of each kind (heating circuit, hot water), the read-back
    schedule and the duration of the last confirmed read-back; per program
    whether it can be changed, why not (a token) and the number of switch
    points of each weekday.
    """
    stats = coordinator.switch_program_write_stats
    readings = coordinator.switch_program_readings()
    programs: dict[str, object] = {}
    for path, snapshot in sorted((coordinator.data or {}).items()):
        if not is_switch_program_path(path):
            continue
        issue = (
            edit_issue(
                snapshot.resource,
                readings,
                program_mode=coordinator.switch_program_mode(path),
            )
            if snapshot.available and snapshot.freshness is Freshness.FRESH
            else "no_current_reading"
        )
        programs[path] = {
            "editable": issue is None,
            "edit_issue": issue,
            "points_per_day": points_per_day(snapshot.resource),
            # Block G: the form of the program, without values.
            **program_shapes(snapshot.resource),
        }
    return {
        "read_back_delays": list(coordinator.write_read_back_delays()),
        "last_read_back_seconds": (
            coordinator._switch_program_service.last_read_back_seconds
        ),
        "heating": stats.snapshot("heating"),
        "dhw": stats.snapshot("dhw"),
        **{
            kind: stats.snapshot(kind)
            for kind in ("cooling", "zone", "ventilation", "wddw2")
        },
        "programs": programs,
        "program_names": _program_name_diagnostics(coordinator),
    }


def _program_name_diagnostics(
    coordinator: BoschBuderusDataUpdateCoordinator,
) -> dict[str, object]:
    """TP-05: per program name whether it can be changed, or why not; no
    name, no coding values. P06.8: the circuit names as well (a control only
    on a K30/K40 gateway); L-20: so do the zone names."""
    names: dict[str, object] = {}
    icom = is_icom_gateway(coordinator.gateway)
    circuits = k30_k40_gateway(coordinator.gateway.device_type)
    for path, snapshot in sorted((coordinator.data or {}).items()):
        circuit = is_circuit_name_path(path)
        zone = is_zone_name_path(path)
        if not is_name_path(path) and not circuit and not zone:
            continue
        issue = (
            "name_write_unproven_icom"
            if icom
            else "circuit_name_not_offered"
            if circuit and not circuits
            else "zone_name_not_offered"
            if zone and not circuits
            else config_issue(snapshot.resource)
            if snapshot.resource.metadata.writable
            else "not_writable"
        )
        names[path] = {"editable": issue is None, "issue": issue}
    return names
