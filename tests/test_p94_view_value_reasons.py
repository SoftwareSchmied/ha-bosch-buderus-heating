"""P94 (#146, #166): why an entity of a system without a cloud shows no value.

The diagnostics name, per entity of a system shown without a running cloud
that is unavailable or unknown, the masked path template of its reading, its
key and a fixed reason; for an iCom gateway read in full through its local
access, the display code of the sensor rules with the name of the error entry
of the state list (``open``, ``short``). Never a value, an entity ID, a name or
an identifier. The gateway is simulated (a KM200 with the cloud access off).
"""

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating import entity_gaps
from custom_components.bosch_buderus_heating.coordinator import (
    Freshness,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.discovery_inventory import (
    resource_from_data,
    resource_to_data,
)
from custom_components.bosch_buderus_heating.icom_supplements import (
    DISPLAY_CODES,
    LIVE,
    SupplementReadings,
    device_code,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from tests.test_icom_local_plant import (
    GATEWAY_ID,
    cycles_until,
    registered,
    started,
)
from tests.test_icom_source import fast, gateway

__all__ = ("fast", "gateway")

RETURN = "/system/sensors/temperatures/return"
OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
CHIMNEY = "/system/sensors/temperatures/chimney"
TD_MODE = "/dhwCircuits/dhw1/tdMode"
PRESSURE = "/heatSources/systemPressure"
LEGACY_RETURN = "/heatSources/returnTemperature"
CIRCUIT = "/heatingCircuits/hc1"
OPEN = -3276.8
SHORT = 3276.7
NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


def _sensor(path, value, unit="C", **extra):
    document = {"id": path, "type": "floatValue", "value": value, "writeable": 0}
    if unit is not None:
        document["unitOfMeasure"] = unit
    document.update(extra)
    return parse_resource(document, path=path)


# ------------------------------------------------- names of the error entries


def test_the_parser_keeps_the_names_of_the_error_entries() -> None:
    resource = _sensor(RETURN, OPEN, state=[{"open": OPEN}, {"short": SHORT}])
    assert resource.metadata.error_state_names == ((OPEN, "open"), (SHORT, "short"))
    assert device_code(resource) == "open"
    assert device_code(_sensor(RETURN, SHORT, state=[{"short": SHORT}])) == "short"
    # A value that is no marker, or no number, has no code.
    assert device_code(_sensor(RETURN, 40.5, state=[{"open": OPEN}])) is None
    assert device_code(_sensor(RETURN, None, state=[{"open": OPEN}])) is None


def test_only_known_entries_name_a_code() -> None:
    # "na" counts only for the system pressure, as for the markers.
    pressure = _sensor(PRESSURE, 0, "bar", state=[{"na": 0}])
    assert pressure.metadata.error_state_names == ((0, "na"),)
    assert device_code(pressure) == "na"
    assert _sensor(RETURN, 0, state=[{"na": 0}]).metadata.error_state_names == ()
    # A flow below the range of its sensor, whatever the spelling.
    flow = _sensor("/heatSources/flow", 65535, "l/min", state=[{"LOW_FLOW": 65535}])
    assert device_code(flow) == "low_flow"
    # Another entry, a text without a number or a state that is no list.
    odd = _sensor(RETURN, 5, state=[{"secret": 5}, {"open": "x"}, "open"])
    assert odd.metadata.error_state_names == ()
    assert _sensor(RETURN, 5, state={"open": 5}).metadata.error_state_names == ()


def test_the_stored_inventory_keeps_the_names() -> None:
    resource = _sensor(RETURN, OPEN, state=[{"open": OPEN}])
    data = resource_to_data(resource)
    assert data["metadata"]["error_state_names"] == [[OPEN, "open"]]
    assert resource_from_data(json.loads(json.dumps(data))) == resource
    # Stored before 0.9.4 without them.
    del data["metadata"]["error_state_names"]
    assert resource_from_data(data).metadata.error_state_names == ()
    for broken in ([[OPEN, "secret"]], [[True, "open"]], [OPEN], "open"):
        data["metadata"]["error_state_names"] = broken
        with pytest.raises(ValueError):
            resource_from_data(data)


def test_the_list_beside_the_cloud_names_the_code_too() -> None:
    readings = SupplementReadings()
    readings.plan({RETURN: LIVE, OUTDOOR: LIVE}, 0.0)
    readings.answered(RETURN, _sensor(RETURN, OPEN, state=[{"open": OPEN}]), 0.0, NOW)
    readings.answered(OUTDOOR, _sensor(OUTDOOR, 7.3125), 0.0, NOW)
    shown = {item["path"]: item for item in readings.diagnostics(1.0)}
    assert shown[RETURN]["display"] == "error_marker"
    assert shown[RETURN]["device_code"] == "open"
    assert shown[OUTDOOR]["display"] == "shown"
    assert shown[OUTDOOR]["device_code"] is None
    assert "3276" not in repr(shown) and "7.3125" not in repr(shown)


# ----------------------------------------------------- the reasons, in short


@pytest.mark.parametrize(
    ("category", "reason"),
    [
        ("http_403", "forbidden"),
        ("forbidden", "forbidden"),
        ("http_404", "not_found"),
        ("no_answer_http_404", "not_found"),
        ("requesttimeout", "timeout"),
        ("request_timeout", "timeout"),
        ("no_answer_requesttimeout", "timeout"),
        ("expired", "expired"),
        ("malformed", "malformed"),
        ("http_500", "failed"),
        ("anything else", "failed"),
        (None, "failed"),
    ],
)
def test_a_failure_category_gives_a_fixed_reason(category, reason) -> None:
    assert entity_gaps.failure_reason(category) == reason


def _snapshot(resource, *, available=True, fresh=True, category=None):
    return ResourceSnapshot(
        resource=resource,
        available=available,
        last_success=NOW,
        freshness=Freshness.FRESH if fresh else Freshness.STALE,
        last_error_category=category,
    )


def _entry(rest, domain="sensor", *, key=None, disabled=False):
    return SimpleNamespace(
        unique_id=f"gw-777:{rest}",
        entity_id=f"{domain}.secret_{rest.replace(':', '_').lower()}",
        domain=domain,
        translation_key=key,
        disabled_by="user" if disabled else None,
    )


def _view(data, resources=None, refused=None):
    return SimpleNamespace(
        gateway=SimpleNamespace(gateway_id="gw-777"),
        resources=resources
        if resources is not None
        else {path: item.resource for path, item in data.items()},
        data=data,
        discovery_diagnostics=SimpleNamespace(
            paths={
                path: SimpleNamespace(bulk_result=result, fallback_result=None)
                for path, result in (refused or {}).items()
            }
        ),
    )


def test_each_entity_without_a_value_gets_its_reason() -> None:
    hidden = "/heatingCircuits/hc1/controlType"
    stale = "/heatSources/hs1/actualPower"
    unread = "/dhwCircuits/dhw1/actualTemp"
    supply = "/system/sensors/temperatures/supply_t1"
    data = {
        RETURN: _snapshot(_sensor(RETURN, OPEN, state=[{"open": OPEN}])),
        LEGACY_RETURN: _snapshot(
            _sensor(LEGACY_RETURN, SHORT, state=[{"short": SHORT}])
        ),
        OUTDOOR: _snapshot(_sensor(OUTDOOR, 7.3125)),
        supply: _snapshot(_sensor(supply, 51.5)),
        CHIMNEY: _snapshot(
            _sensor(CHIMNEY, 95.5), available=False, category="http_404"
        ),
        stale: _snapshot(_sensor(stale, 12.5, "kW"), fresh=False),
    }
    resources = {**{path: item.resource for path, item in data.items()}}
    resources[unread] = _sensor(unread, 48.0)
    resources[CIRCUIT] = parse_resource(
        {"id": CIRCUIT, "type": "refEnum", "references": []}, path=CIRCUIT
    )
    view = _view(data, resources, refused={hidden: "http_403"})
    entries = [
        _entry("system:sensors:temperatures:return"),
        _entry("system:sensors:temperatures:outdoor_t1"),
        _entry("system:sensors:temperatures:chimney"),
        _entry("heatSources:hs1:actualPower"),
        _entry("dhwCircuits:dhw1:actualTemp"),
        _entry("heatingCircuits:hc1:controlType:control", "select", key="control_type"),
        _entry("heat_generator", key="heat_generator"),
        # A legacy unique ID, a reading the rules would show, an entity
        # named after a directory.
        _entry("gateway:return_temperature"),
        _entry("system:sensors:temperatures:supply_t1"),
        _entry("heatingCircuits:hc1:climate", "climate"),
        _entry("system:sensors:temperatures:return", "number", disabled=True),
        _entry("system_notifications", "event", key="system_notifications"),
        SimpleNamespace(
            unique_id="other-gw:system:sensors:temperatures:return",
            entity_id="sensor.other",
            domain="sensor",
            translation_key=None,
            disabled_by=None,
        ),
    ]
    states = {
        "sensor.secret_system_sensors_temperatures_return": "unknown",
        "sensor.secret_system_sensors_temperatures_outdoor_t1": "7.3125",
        "sensor.secret_system_sensors_temperatures_chimney": "unavailable",
        "sensor.secret_heatsources_hs1_actualpower": "unavailable",
        "sensor.secret_dhwcircuits_dhw1_actualtemp": "unknown",
        "select.secret_heatingcircuits_hc1_controltype_control": "unavailable",
        "sensor.secret_heat_generator": "unknown",
        "sensor.secret_gateway_return_temperature": "unknown",
        "sensor.secret_system_sensors_temperatures_supply_t1": "unavailable",
        "climate.secret_heatingcircuits_hc1_climate": "unavailable",
        "event.secret_system_notifications": "unknown",
        "sensor.other": "unknown",
    }

    def state_of(entity_id):
        value = states.get(entity_id)
        return None if value is None else SimpleNamespace(state=value)

    report = entity_gaps.entities_without_value(view, entries, state_of, icom=True)
    found = {item["key"]: item for item in report["entries"]}
    assert report["count"] == len(found) == 9
    assert report["listed_at_most"] == entity_gaps.MAX_ENTRIES
    assert found["system:sensors:temperatures:return"] == {
        "platform": "sensor",
        "translation_key": None,
        "key": "system:sensors:temperatures:return",
        "path_template": RETURN,
        "state": "unknown",
        "reason": "error_marker",
        "device_code": "open",
    }
    assert found["system:sensors:temperatures:chimney"]["reason"] == "not_found"
    assert found["heatSources:{hs}:actualPower"]["reason"] == "stale"
    assert found["heatSources:{hs}:actualPower"]["path_template"] == (
        "/heatSources/{hs}/actualPower"
    )
    assert found["dhwCircuits:{dhw}:actualTemp"]["reason"] == "not_read"
    control = found["heatingCircuits:{hc}:controlType:control"]
    assert control["reason"] == "forbidden"
    assert control["translation_key"] == "control_type"
    assert control["path_template"] == "/heatingCircuits/{hc}/controlType"
    legacy = found["gateway:return_temperature"]
    assert legacy["path_template"] == LEGACY_RETURN
    assert (legacy["reason"], legacy["device_code"]) == ("error_marker", "short")
    assert found["system:sensors:temperatures:supply_t1"]["reason"] == "not_shown"
    climate = found["heatingCircuits:{hc}:climate"]
    assert (climate["reason"], climate["path_template"]) == ("no_reading", None)
    assert found["heat_generator"]["reason"] == "no_reading"
    assert found["heat_generator"]["path_template"] is None
    # Sorted, and every reason a fixed code.
    assert [item["key"] for item in report["entries"]] == sorted(
        (item["key"] for item in report["entries"]),
        key=lambda key: (
            found[key]["path_template"] is None,
            found[key]["path_template"] or "",
            key,
        ),
    )
    assert {item["reason"] for item in report["entries"]} <= (
        entity_gaps.REASONS | DISPLAY_CODES
    )
    text = json.dumps(report)
    for private in ("gw-777", "secret", "sensor.", "7.3125", "3276", "95.5", "51.5"):
        assert private not in text
    # Without the iCom rules a current answer gives no display code.
    plain = entity_gaps.entities_without_value(view, entries, state_of, icom=False)
    reasons = {item["key"]: item for item in plain["entries"]}
    assert reasons["system:sensors:temperatures:return"]["reason"] == "not_shown"
    assert reasons["system:sensors:temperatures:return"]["device_code"] is None


def test_the_survey_and_the_search_tell_why_a_reading_is_missing() -> None:
    refused = "/dhwCircuits/dhw1/tdMode"
    missing = "/heatSources/hs1/flameStatus"
    known = "/heatingCircuits/hc1/roomInfluence"
    searched = "/system/sensors/temperatures/switch"
    view = _view({}, {})
    view.discovery_diagnostics.paths[searched] = SimpleNamespace(
        bulk_result="timeout", fallback_result="http_404"
    )
    view.discovery_diagnostics.paths[refused] = SimpleNamespace(
        bulk_result="http_404", fallback_result=None
    )
    survey = {refused: "http_403", missing: "request_timeout", known: "ok"}
    view.client = SimpleNamespace(
        source=lambda: SimpleNamespace(
            inventory=SimpleNamespace(results=lambda: survey)
        )
    )
    entries = [
        _entry("dhwCircuits:dhw1:tdMode"),
        _entry("heatSources:hs1:flameStatus"),
        _entry("heatingCircuits:hc1:roomInfluence"),
        _entry("system:sensors:temperatures:switch"),
    ]
    unavailable = SimpleNamespace(state="unavailable")
    report = entity_gaps.entities_without_value(
        view, entries, lambda _entity_id: unavailable, icom=True
    )
    reasons = {item["key"]: item["reason"] for item in report["entries"]}
    assert reasons == {
        # The survey wins over the search.
        "dhwCircuits:{dhw}:tdMode": "forbidden",
        "heatSources:{hs}:flameStatus": "timeout",
        "heatingCircuits:{hc}:roomInfluence": "not_read",
        # The fallback of the search wins over its bulk read.
        "system:sensors:temperatures:switch": "not_found",
    }
    # Without the iCom rules the survey is not asked.
    plain = entity_gaps.entities_without_value(
        view, entries, lambda _entity_id: unavailable, icom=False
    )
    assert {item["key"]: item["reason"] for item in plain["entries"]} == {
        "dhwCircuits:{dhw}:tdMode": "not_found",
        # No known reading at all.
        "heatSources:{hs}:flameStatus": "no_reading",
        "heatingCircuits:{hc}:roomInfluence": "no_reading",
        "system:sensors:temperatures:switch": "not_found",
    }


def test_an_error_leaves_the_rest_of_the_view(monkeypatch) -> None:
    from custom_components.bosch_buderus_heating import diagnostics

    def broken(*_args, **_kwargs):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(diagnostics, "entities_without_value", broken)
    runtime = SimpleNamespace(hass=SimpleNamespace(states=SimpleNamespace(get=None)))
    assert diagnostics._entities_without_value(runtime, _view({}), []) == {
        "error": "unavailable"
    }


def test_the_list_is_bounded_and_counts_every_entity() -> None:
    data = {
        f"/system/sensors/temperatures/t{index:03d}": _snapshot(
            _sensor(f"/system/sensors/temperatures/t{index:03d}", 1.0),
            available=False,
            category="http_403",
        )
        for index in range(130)
    }
    entries = [
        _entry(f"system:sensors:temperatures:t{index:03d}") for index in range(130)
    ]
    report = entity_gaps.entities_without_value(
        _view(data),
        reversed(entries),
        lambda _entity_id: SimpleNamespace(state="unavailable"),
        icom=True,
    )
    assert report["count"] == 130
    assert len(report["entries"]) == entity_gaps.MAX_ENTRIES == 100
    assert report["entries"][0]["key"] == "system:sensors:temperatures:t000"
    assert report["entries"][-1]["key"] == "system:sensors:temperatures:t099"


def test_a_masked_key_keeps_no_identifier() -> None:
    entries = [_entry("system:holidayModes:4f3a9c21d0e8b7a6:dhwMode")]
    report = entity_gaps.entities_without_value(
        _view({}), entries, lambda _entity_id: None, icom=True
    )
    (item,) = report["entries"]
    assert "4f3a9c21d0e8b7a6" not in json.dumps(report)
    assert item["state"] == "not_loaded"
    assert item["reason"] == "no_reading"


# ------------------------------------- a KM200 without a cloud, real cycles


@pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled", "fast")
async def test_the_diagnostics_tell_why_a_value_is_missing(hass, gateway) -> None:
    from custom_components.bosch_buderus_heating.diagnostics import (
        async_get_config_entry_diagnostics,
    )

    # A return sensor that is not connected (its state list says "open").
    gateway.documents[RETURN] = {
        **gateway.documents[RETURN],
        "value": OPEN,
        "state": [{"open": OPEN}, {"short": SHORT}],
    }
    gateway.documents[LEGACY_RETURN] = {
        **gateway.documents[LEGACY_RETURN],
        "value": OPEN,
        "state": [{"open": OPEN}],
    }
    gateway.value(OUTDOOR, 7.3125)
    entry, view = await started(hass, gateway)
    entities = {
        item.unique_id.removeprefix(f"{GATEWAY_ID}:"): item
        for item in registered(hass, entry).values()
    }
    td_mode = entities["dhwCircuits:dhw1:tdMode"]
    chimney = entities["system:sensors:temperatures:chimney"]
    assert td_mode.disabled_by is None and chimney.disabled_by is None
    # The gateway refuses one reading and no longer offers another one.
    gateway.path_status[TD_MODE] = 403
    gateway.drop(CHIMNEY)
    await cycles_until(
        hass,
        view,
        lambda: not view.data[TD_MODE].available and not view.data[CHIMNEY].available,
    )
    await hass.async_block_till_done()
    assert hass.states.get(td_mode.entity_id).state == "unavailable"
    assert hass.states.get(chimney.entity_id).state == "unavailable"
    return_sensor = entities["system:sensors:temperatures:return"]
    assert hass.states.get(return_sensor.entity_id).state == "unknown"

    report = await async_get_config_entry_diagnostics(hass, entry)
    (shown,) = report["views_without_cloud"]
    gaps = shown["entities_without_value"]
    found = {
        (item["path_template"], item["platform"]): item for item in gaps["entries"]
    }
    assert gaps["count"] == len(gaps["entries"])
    assert found[(RETURN, "sensor")]["reason"] == "error_marker"
    assert found[(RETURN, "sensor")]["device_code"] == "open"
    assert found[(RETURN, "sensor")]["state"] == "unknown"
    # The sensor with a legacy unique ID (``gateway:return_temperature``).
    legacy = found[(LEGACY_RETURN, "sensor")]
    assert legacy["key"] == "gateway:return_temperature"
    assert (legacy["reason"], legacy["device_code"]) == ("error_marker", "open")
    assert found[("/dhwCircuits/{dhw}/tdMode", td_mode.domain)]["reason"] == "forbidden"
    assert found[(CHIMNEY, "sensor")]["reason"] == "not_found"
    assert found[(CHIMNEY, "sensor")]["state"] == "unavailable"
    # A reading with a value is not listed.
    assert not any(template == OUTDOOR for template, _ in found)

    # Every capability of the gateway read through the access has its code.
    (gateway_report,) = report["gateways"]
    capabilities = {item["path"]: item for item in gateway_report["capabilities"]}
    assert capabilities[RETURN]["display"] == "error_marker"
    assert capabilities[RETURN]["device_code"] == "open"
    assert capabilities[OUTDOOR]["display"] == "shown"
    assert capabilities[OUTDOOR]["device_code"] is None
    assert capabilities[CHIMNEY]["display"] is None  # no current answer

    text = json.dumps(report)
    for private in (GATEWAY_ID, "7.3125", "3276.8", "3276.7", "127.0.0.1"):
        assert private not in text
    listed = json.dumps(gaps)
    for entity in registered(hass, entry).values():
        assert entity.entity_id not in listed
    await hass.config_entries.async_unload(entry.entry_id)


def test_a_cloud_view_keeps_its_capabilities_without_a_code() -> None:
    """Only a gateway read in full through the iCom access gets the codes."""
    from custom_components.bosch_buderus_heating.diagnostics import (
        _capability_diagnostics,
    )

    resource = _sensor(RETURN, OPEN, state=[{"open": OPEN}])
    plain = _capability_diagnostics(resource, _snapshot(resource), {}, 0)
    assert "display" not in plain and "device_code" not in plain
    coded = _capability_diagnostics(
        resource, _snapshot(resource), {}, 0, icom_tree=True
    )
    assert coded["display"] == "error_marker" and coded["device_code"] == "open"
    # Without a current answer (not available, or not confirmed): no code.
    for snapshot in (
        _snapshot(resource, fresh=False),
        _snapshot(resource, available=False, category="http_404"),
        None,
    ):
        empty = _capability_diagnostics(resource, snapshot, {}, 0, icom_tree=True)
        assert (empty["display"], empty["device_code"]) == (None, None)


# --------------------------------------------- ST094 review: reasons and order


@pytest.mark.parametrize(
    ("category", "reason"),
    [
        # Known from the stored inventory, not read in this run.
        ("startup_inventory", "not_read"),
        # Not confirmed by the last cycle, without a failed request.
        ("poll_deferred", "stale"),
        ("local_not_current", "stale"),
        ("source_stopped", "stale"),
        # A write the next read did not confirm.
        ("holiday_write_unconfirmed", "stale"),
        ("write_not_confirmed", "stale"),
        ("rrc_write_unconfirmed", "stale"),
        # A failed request stays a failure.
        ("http_429", "failed"),
        ("precondition_required", "failed"),
    ],
)
def test_a_reading_without_a_failed_read_is_not_called_failed(category, reason) -> None:
    assert entity_gaps.failure_reason(category) == reason
    data = {
        CHIMNEY: _snapshot(_sensor(CHIMNEY, 95.5), available=False, category=category)
    }
    report = entity_gaps.entities_without_value(
        _view(data),
        [_entry("system:sensors:temperatures:chimney")],
        lambda _entity_id: SimpleNamespace(state="unavailable"),
        icom=True,
    )
    assert report["entries"][0]["reason"] == reason


def test_entities_with_a_reading_are_listed_before_those_without() -> None:
    data = {
        f"/system/sensors/temperatures/t{index}": _snapshot(
            _sensor(f"/system/sensors/temperatures/t{index}", 1.0),
            available=False,
            category="http_403",
        )
        for index in range(5)
    }
    entries = [_entry(f"aaa_calculated_{index:03d}") for index in range(120)]
    entries += [_entry(f"system:sensors:temperatures:t{index}") for index in range(5)]
    report = entity_gaps.entities_without_value(
        _view(data),
        entries,
        lambda _entity_id: SimpleNamespace(state="unknown"),
        icom=True,
    )
    assert report["count"] == 125
    listed = report["entries"]
    assert len(listed) == entity_gaps.MAX_ENTRIES
    # The five refused readings are not cut off by calculated values.
    assert [item["reason"] for item in listed[:5]] == ["forbidden"] * 5
    assert all(item["path_template"] is None for item in listed[5:])


@pytest.mark.parametrize("name", [["open"], {"open": 1}, 7, None])
def test_a_damaged_name_of_an_error_entry_is_an_invalid_row(name) -> None:
    data = resource_to_data(_sensor(RETURN, OPEN, state=[{"open": OPEN}]))
    data["metadata"]["error_state_names"] = [[OPEN, name]]
    with pytest.raises(ValueError):
        resource_from_data(data)


def test_a_reading_past_its_validity_limit_is_called_expired() -> None:
    """The entity shows the displayed copy: a stored reading that is still
    fresh, shown as expired, is listed as expired, not as not shown."""
    data = {CHIMNEY: _snapshot(_sensor(CHIMNEY, 95.5))}
    view = _view(data)
    view.displayed_cloud_snapshot = lambda path: _snapshot(
        data[path].resource, available=False, fresh=False, category="expired"
    )
    report = entity_gaps.entities_without_value(
        view,
        [_entry("system:sensors:temperatures:chimney")],
        lambda _entity_id: SimpleNamespace(state="unavailable"),
        icom=True,
    )
    assert report["entries"][0]["reason"] == "expired"
    # A displayed copy with the value keeps the rules' own code.
    view.displayed_cloud_snapshot = lambda path: data[path]
    report = entity_gaps.entities_without_value(
        view,
        [_entry("system:sensors:temperatures:chimney")],
        lambda _entity_id: SimpleNamespace(state="unknown"),
        icom=True,
    )
    assert report["entries"][0]["reason"] == "not_shown"
