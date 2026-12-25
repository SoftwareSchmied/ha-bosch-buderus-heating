"""K30/K40 readings of the app parity (L-17, R-18, L-27, B-08).

L-17: the state "na" of the fresh water station's primary pump and flow, the
solar pump and the mean humidity of a zone is no value, in the cloud and
locally. R-18: on a K30/K40 gateway a recording slot without a count that
names a sum is a value. L-27: the radio room devices of each entry of the
inclusion list as disabled diagnostics. B-08: the part number of the gateway,
read once. Every value is synthetic.
"""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
from zoneinfo import ZoneInfo

import pytest
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import gateway_part_number
from custom_components.bosch_buderus_heating.entry_sources import pointt_coordinators
from custom_components.bosch_buderus_heating.gateway_part_number import (
    GatewayPartNumberSensor,
    part_number_text,
    track_part_number_sensor,
)
from custom_components.bosch_buderus_heating.held_readings import cloud_usable
from custom_components.bosch_buderus_heating.observations import (
    _local_error_marker,
    missing_sensor_marker,
)
from custom_components.bosch_buderus_heating.pointt import ServiceUnavailable
from custom_components.bosch_buderus_heating.pointt.parsers import (
    not_available_path,
    parse_resource,
)
from custom_components.bosch_buderus_heating.recordings.gating import (
    gap_value_gateway,
)
from custom_components.bosch_buderus_heating.recordings.ledger import CLOUD, Ledger
from custom_components.bosch_buderus_heating.recordings.parse import (
    Rate,
    gap_count,
    parse_cloud,
    parse_local,
)
from custom_components.bosch_buderus_heating.recordings.series import BY_KEY
from custom_components.bosch_buderus_heating.zone_inclusion import (
    PATH as INCLUSION,
)
from custom_components.bosch_buderus_heating.zone_inclusion import (
    circuit_key,
    device_kinds,
    entries,
    entry_key,
    track_zone_inclusion,
)
from tests.ha_test_helpers import mock_restore_cache_with_extra_data
from tests.helpers.rrc_cloud import Clock, cloud_patches
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.test_entry import _entry
from tests.test_icom_heat_pump_recordings import NOW, plant, recordings
from tests.test_local_selection import local
from tests.test_p9_hkww_derived import (
    _answers_again,
    _cloud_down,
    _cycling,
    _real_cycle,
    _until_expired,
)
from tests.test_recordings_core import days, hours, months, recording
from tests.test_recordings_core import local as local_time
from tests.test_recordings_manager import Clock as RecordingClock
from tests.test_rrc_w0_baseline import PACKAGE, PLANTS

Z = ZoneInfo("Europe/Berlin")
HEAT = BY_KEY["total_heat"]
STARTS = BY_KEY["total_starts"]
OUTDOOR = BY_KEY["outdoor_temperature"]
DAY = "2026-11-13"
READ_AT = datetime(2026, 11, 14, 12, tzinfo=Z)


# --------------------------------------------------------------- L-17: "na"
NOT_AVAILABLE = (
    "/dhwCircuits/dhw1/friwaPrimaryPumpModulation",
    "/dhwCircuits/dhw2/volumeFlow",
    "/solarCircuits/sc1/pumpModulation",
    "/zones/zone3/averageActualHumidity",
    "/heatSources/systemPressure",
)
OTHERS = (
    "/dhwCircuits/dhw1/actualTemp",
    "/solarCircuits/sc1/collectorTemperature",
    "/zones/zone3/actualHumidity",
    "/dhwCircuits/dhw1/friwaPrimaryPumpModulation/extra",
    "/heatSources/returnTemperature",
)


@pytest.mark.parametrize("path", NOT_AVAILABLE)
def test_na_marks_these_readings_as_no_value(path: str) -> None:
    assert not_available_path(path)
    resource = parse_resource(
        {"id": path, "type": "floatValue", "value": 255.0, "state": [{"na": 255}]}
    )
    assert resource.metadata.numeric_error_values == (255,)
    data = local(path, 255, state=[{"na": 255}]).data
    assert _local_error_marker(data, path)
    assert missing_sensor_marker(data, path)


@pytest.mark.parametrize("path", OTHERS)
def test_na_stays_a_state_of_every_other_reading(path: str) -> None:
    assert not not_available_path(path)
    resource = parse_resource(
        {"id": path, "type": "floatValue", "value": 255.0, "state": [{"na": 255}]}
    )
    assert resource.metadata.numeric_error_values == ()


def test_na_stays_a_state_of_another_local_reading() -> None:
    path = "/heatSources/returnTemperature"
    data = local(path, 255, state=[{"na": 255}]).data
    assert not _local_error_marker(data, path)
    assert not missing_sensor_marker(data, path)


def test_a_valid_value_of_such_a_reading_stays_a_value() -> None:
    path = NOT_AVAILABLE[0]
    data = local(path, 40, state=[{"na": 255}]).data
    assert not _local_error_marker(data, path)


# ------------------------------------------------- R-18: c = 0 with a value
def _cloud(rows: list[dict[str, float]], unit: str = "kWh") -> dict[str, Any]:
    return {"type": "yRecording", "unitOfMeasure": unit, "recording": rows}


@pytest.mark.parametrize(
    ("y", "counted"), [(5.0, True), (1.5, True), (1.0, False), (0.0, False)]
)
def test_a_k40_slot_without_a_count_and_with_a_sum_is_a_value(
    y: float, counted: bool
) -> None:
    rows = [{"y": 1.5, "c": 1}] * 23 + [{"y": y, "c": 0}]
    parsed = parse_cloud(_cloud(rows), HEAT, DAY, Z, READ_AT, gap_values=True)
    assert parsed is not None
    assert parsed.samples[-1].c == (1 if counted else 0)
    # Still named in the diagnostics.
    assert parsed.issues["gap_with_value"] == (1 if y > 1 else 0)
    ledger = Ledger(HEAT)
    ledger.merge(parsed, CLOUD, read_at=READ_AT, zone=Z)
    cell = ledger.day(date(2026, 11, 13))
    assert cell is not None
    assert cell[0] == pytest.approx(23 * 1.5 + (y if counted else 0))


def test_other_gateways_and_icom_keep_the_gap() -> None:
    rows = [{"y": 1.5, "c": 1}] * 23 + [{"y": 5.0, "c": 0}]
    for parsed in (
        parse_cloud(_cloud(rows), HEAT, DAY, Z, READ_AT),
        parse_cloud(_cloud(rows), HEAT, DAY, Z, READ_AT, icom=True, gap_values=True),
    ):
        assert parsed is not None and parsed.samples[-1].c == 0


def test_a_temperature_and_a_slot_to_come_keep_their_gap() -> None:
    rows = [{"y": 5.0, "c": 4}] * 23 + [{"y": 7.0, "c": 0}]
    parsed = parse_cloud(_cloud(rows, "C"), OUTDOOR, DAY, Z, READ_AT, gap_values=True)
    assert parsed is not None and parsed.samples[-1].c == 0
    # Read at 10:20: the hours from 11:00 on are still to come.
    early = datetime(2026, 11, 13, 10, 20, tzinfo=Z)
    rows = [{"y": 1.5, "c": 1}] * 10 + [{"y": 7.0, "c": 0}] * 14
    parsed = parse_cloud(_cloud(rows), HEAT, DAY, Z, early, gap_values=True)
    assert parsed is not None
    assert [sample.c for sample in parsed.samples[10:]] == [1.0] + [0] * 13


def test_a_day_and_a_month_count_their_hours() -> None:
    # The day the summer time ends has 25 hours.
    assert (
        gap_count(HEAT, Rate.DAY, 9.0, 0, date(2026, 10, 25), Z, gap_values=True) == 25
    )
    assert (
        gap_count(HEAT, Rate.DAY, 9.0, 0, date(2026, 11, 2), Z, gap_values=True) == 24
    )
    assert gap_count(
        HEAT, Rate.MONTH, 9.0, 0, date(2026, 11, 1), Z, gap_values=True
    ) == (30 * 24)
    assert (
        gap_count(HEAT, Rate.HOUR, 9.0, 0, date(2026, 11, 1), Z, gap_values=True) == 1
    )
    # A slot with a count keeps it; without the switch nothing changes.
    assert gap_count(HEAT, Rate.DAY, 9.0, 5, date(2026, 11, 2), Z, gap_values=True) == 5
    assert gap_count(HEAT, Rate.DAY, 9.0, 0, date(2026, 11, 2), Z) == 0
    assert (
        gap_count(STARTS, Rate.HOUR, 3.0, 0, date(2026, 11, 2), Z, gap_values=True) == 1
    )
    month = [{"y": 30.0, "c": 24}] * 29 + [{"y": 9.0, "c": 0}]
    parsed = parse_cloud(
        _cloud(month),
        HEAT,
        "2026-11",
        Z,
        datetime(2026, 12, 2, tzinfo=Z),
        gap_values=True,
    )
    assert parsed is not None and parsed.samples[-1].c == 24


def test_local_recordings_take_the_value_the_same_way() -> None:
    now = datetime(2026, 11, 14, 12, tzinfo=Z)
    group = hours(local_time(2026, 11, 13), [(1.0, 1)] * 23 + [(5.0, 0)])
    parsed = parse_local(recording(group), HEAT, Z, now, gap_values=True)
    assert parsed is not None and parsed.samples[-1].c == 1
    parsed = parse_local(recording(group), HEAT, Z, now)
    assert parsed is not None and parsed.samples[-1].c == 0
    group = days(date(2026, 11, 1), [(20.0, 24)] * 5 + [(4.0, 0)])
    parsed = parse_local(recording(group), HEAT, Z, now, gap_values=True)
    assert parsed is not None and parsed.samples[-1].c == 24
    group = months(date(2026, 1, 1), [(500.0, 700)] * 9 + [(3.0, 0)])
    parsed = parse_local(recording(group), HEAT, Z, now, gap_values=True)
    # October has 745 hours (the summer time ends).
    assert parsed is not None and parsed.samples[-1].c == 31 * 24 + 1


@pytest.mark.parametrize(
    ("device_type", "expected"),
    [("k40", True), ("K30", True), ("icom", False), ("rrc2", False), (None, False)],
)
def test_only_k30_and_k40_gateways_take_values_in_gaps(device_type, expected) -> None:
    coordinator = SimpleNamespace(gateway=SimpleNamespace(device_type=device_type))
    assert gap_value_gateway(coordinator) is expected
    assert gap_value_gateway(None) is False


async def test_a_k40_run_takes_the_value_into_the_day(hass: HomeAssistant) -> None:
    coordinator = await plant(hass, "k40_own")

    def heat(interval: str) -> dict[str, Any]:
        if len(interval) == 10:
            rows = [{"y": 4.0, "c": 0}] + [{"y": 1.0, "c": 1}] * 23
        elif len(interval) == 7:
            rows = [{"y": 24.0, "c": 24}] * 30
        else:
            rows = [{"y": 700.0, "c": 1}] * 12
        return _cloud(rows)

    manager, _calls = await recordings(
        hass, coordinator, RecordingClock(NOW), {HEAT.path: heat}
    )
    await manager.async_run("start")
    ledger = manager.ledgers["total_heat"]
    cell = ledger.day(date(2026, 11, 21))
    assert cell is not None and cell[0] == pytest.approx(27.0)
    events = manager.diagnostics()["series"]["total_heat"]["events"]  # type: ignore[index]
    assert events["answer_gap_with_value"] >= 1
    await coordinator.async_shutdown()


# --------------------------------------------------- L-27: inclusion list
def _inclusion(value: object, path: str = INCLUSION) -> Any:
    return parse_resource({"id": path, "type": "arrayData", "value": value})


ENTRIES = [
    {
        "maxSupportedDevices": 16,
        "actualDevices": 0,
        "assignedHC": "unassigned",
        "sgtinPattern": [{"type": "SMARTPLUG_REPEATER", "pattern": "x1"}] * 3,
    },
    {
        "maxSupportedDevices": "16",
        "actualDevices": 3,
        "assignedHC": "hc1",
        "sgtinPattern": [
            {"type": "IUFH_24V", "pattern": "x2"},
            {"type": "IUFH_240V", "pattern": "x3"},
        ],
    },
]


def test_each_entry_is_keyed_by_its_device_kinds() -> None:
    found = entries(_inclusion(ENTRIES))
    assert set(found) == {"smartplug_repeater", "iufh_240v_iufh_24v"}
    first = found["smartplug_repeater"]
    assert dict(first.numbers) == {"actualDevices": 0, "maxSupportedDevices": 16}
    assert first.kinds == ("SMARTPLUG_REPEATER",) and first.circuit is None
    second = found["iufh_240v_iufh_24v"]
    # A whole number sent as text is read.
    assert dict(second.numbers) == {"actualDevices": 3, "maxSupportedDevices": 16}
    assert second.circuit == "hc1"
    # The patterns themselves are never kept.
    assert "x1" not in repr(found) and "x2" not in repr(found)


@pytest.mark.parametrize(
    ("value", "expected"),
    [(-1, None), (2.5, None), (True, None), ("abc", None), (None, None), (1001, None)],
)
def test_an_invalid_number_is_no_reading(value: object, expected: object) -> None:
    row = {**ENTRIES[0], "actualDevices": value}
    (entry,) = entries(_inclusion([row])).values()
    assert entry.numbers["actualDevices"] is expected
    assert entry.numbers["maxSupportedDevices"] == 16


def test_entries_without_kinds_take_their_circuit_and_twins_are_left_out() -> None:
    rows = [
        {"assignedHC": "2", "actualDevices": 1, "maxSupportedDevices": 8},
        {"assignedHC": "unassigned", "actualDevices": 1, "maxSupportedDevices": 8},
        {"assignedHC": "hc3", "sgtinPattern": [{"pattern": "only"}]},
        ENTRIES[0],
        ENTRIES[0],
        "junk",
    ]
    assert set(entries(_inclusion(rows))) == {"hc2", "hc3"}
    assert circuit_key("HC4") == "hc4" and circuit_key("unassigned") is None
    assert circuit_key(4) is None
    assert entry_key({"assignedHC": None}) is None
    assert device_kinds({"sgtinPattern": "IUFH"}) == ()
    assert device_kinds({"sgtinPattern": [{"type": "bad kind"}, {"type": 5}]}) == ()
    for value in (None, "text", {"a": 1}):
        assert entries(_inclusion(value)) == {}
    assert entries(None) == {}


def _track(hass: HomeAssistant, coordinator: Any) -> list[Any]:
    added: list[Any] = []
    track_zone_inclusion(
        SimpleNamespace(async_on_unload=lambda _remove: None),
        coordinator,
        added.extend,
    )
    for entity in added:
        entity.hass = hass
    return added


async def test_two_disabled_diagnostics_per_entry(hass: HomeAssistant) -> None:
    gateway = ContractGateway(_inclusion(ENTRIES))
    coordinator = contract_coordinator(hass, gateway, device_type="k40")
    added = _track(hass, coordinator)
    by_id = {entity.unique_id: entity for entity in added}
    key = "synthetic-gateway:devices:inclusionWhitelist"
    assert set(by_id) == {
        f"{key}:smartplug_repeater:actualDevices",
        f"{key}:smartplug_repeater:maxSupportedDevices",
        f"{key}:iufh_240v_iufh_24v:actualDevices",
        f"{key}:iufh_240v_iufh_24v:maxSupportedDevices",
    }
    entity = by_id[f"{key}:iufh_240v_iufh_24v:actualDevices"]
    assert entity.name == "Single-room devices registered (IUFH_240V, IUFH_24V, HC1)"
    assert entity.entity_registry_enabled_default is False
    assert entity.native_value == 3 and entity.available
    assert by_id[f"{key}:smartplug_repeater:maxSupportedDevices"].native_value == 16
    # Each entry is added once, also on later updates.
    coordinator.async_update_listeners()
    assert len(added) == 4
    # An entry the list no longer holds is no reading.
    coordinator.data[INCLUSION] = type(coordinator.data[INCLUSION])(
        _inclusion(ENTRIES[:1]), True, coordinator.data[INCLUSION].updated_at
    )
    assert entity.native_value is None and not entity.available


ETRV_ON_TWO_CIRCUITS = [
    {
        "maxSupportedDevices": 8,
        "actualDevices": circuit,
        "assignedHC": f"hc{circuit}",
        "sgtinPattern": [{"type": "ETRV", "pattern": f"p{circuit}"}],
    }
    for circuit in (1, 2)
]


async def test_two_entries_of_the_same_kinds_on_two_circuits_keep_four_sensors(
    hass: HomeAssistant,
) -> None:
    assert set(entries(_inclusion(ETRV_ON_TWO_CIRCUITS))) == {"etrv_hc1", "etrv_hc2"}
    gateway = ContractGateway(_inclusion(ETRV_ON_TWO_CIRCUITS))
    coordinator = contract_coordinator(hass, gateway, device_type="k40")
    by_id = {entity.unique_id: entity for entity in _track(hass, coordinator)}
    key = "synthetic-gateway:devices:inclusionWhitelist"
    assert set(by_id) == {
        f"{key}:etrv_{circuit}:{field}"
        for circuit in ("hc1", "hc2")
        for field in ("actualDevices", "maxSupportedDevices")
    }
    assert by_id[f"{key}:etrv_hc1:actualDevices"].native_value == 1
    assert by_id[f"{key}:etrv_hc2:actualDevices"].native_value == 2
    assert by_id[f"{key}:etrv_hc2:actualDevices"].name == (
        "Single-room devices registered (ETRV, HC2)"
    )
    # The same kinds and the same circuit twice: no guess, no sensor.
    twins = [ETRV_ON_TWO_CIRCUITS[0], {**ETRV_ON_TWO_CIRCUITS[1], "assignedHC": "1"}]
    assert entries(_inclusion(twins)) == {}


async def test_an_entry_without_a_twin_keeps_its_sensors_on_a_circuit(
    hass: HomeAssistant, freezer
) -> None:
    unassigned = {**ENTRIES[1], "assignedHC": "unassigned"}
    assert entry_key(ENTRIES[1]) == entry_key(unassigned) == "iufh_240v_iufh_24v"
    assert entry_key(ENTRIES[1], twin=True) == "iufh_240v_iufh_24v_hc1"
    gateway, coordinator = _cycling(hass, _inclusion([ENTRIES[0], unassigned]))
    added = _track(hass, coordinator)
    key = "synthetic-gateway:devices:inclusionWhitelist"
    ids = {entity.unique_id for entity in added}
    entity = next(
        item
        for item in added
        if item.unique_id == f"{key}:iufh_240v_iufh_24v:actualDevices"
    )
    await _real_cycle(coordinator, freezer)
    assert entity.available and entity.native_value == 3
    # L-27: the entry is assigned to hc1 later: the same sensors go on.
    gateway.state[INCLUSION] = _inclusion(ENTRIES)
    await _real_cycle(coordinator, freezer)
    assert {item.unique_id for item in added} == ids and len(added) == 4
    assert entity.available and entity.native_value == 3
    # A twin of the same kinds on hc2: each is told apart by its circuit.
    twin = {**ENTRIES[1], "assignedHC": "hc2", "actualDevices": 1}
    gateway.state[INCLUSION] = _inclusion([*ENTRIES, twin])
    await _real_cycle(coordinator, freezer)
    by_id = {item.unique_id: item for item in added}
    assert by_id[f"{key}:iufh_240v_iufh_24v_hc1:actualDevices"].native_value == 3
    assert by_id[f"{key}:iufh_240v_iufh_24v_hc2:actualDevices"].native_value == 1
    await coordinator.async_shutdown()


def _inclusion_with(**flags: object) -> Any:
    return parse_resource(
        {"id": INCLUSION, "type": "arrayData", "value": ENTRIES, **flags}
    )


async def test_the_inclusion_sensors_follow_real_cycles_and_the_outage(
    hass: HomeAssistant, freezer
) -> None:
    gateway, coordinator = _cycling(hass, _inclusion(ENTRIES))
    by_id = {entity.unique_id: entity for entity in _track(hass, coordinator)}
    entity = by_id[
        "synthetic-gateway:devices:inclusionWhitelist:smartplug_repeater"
        ":maxSupportedDevices"
    ]
    await _real_cycle(coordinator, freezer)
    assert entity.available and entity.native_value == 16
    # The cloud stops answering: the last list stays shown within its
    # validity, then the sensors are unavailable.
    await _cloud_down(coordinator, gateway, freezer)
    assert not coordinator.last_update_success
    await _until_expired(coordinator, freezer, INCLUSION)
    assert not entity.available and entity.native_value is None
    # The cloud answers again.
    await _answers_again(coordinator, gateway, freezer)
    assert coordinator.last_update_success
    assert entity.available and entity.native_value == 16
    # A list the gateway marks as not used or not available is no reading.
    for flags in ({"used": "false"}, {"available": "false"}, {"used": 3}):
        gateway.state[INCLUSION] = _inclusion_with(**flags)
        await _real_cycle(coordinator, freezer)
        assert coordinator.last_update_success
        assert not entity.available and entity.native_value is None
    gateway.state[INCLUSION] = _inclusion_with(used="true", available="true")
    await _real_cycle(coordinator, freezer)
    assert entity.available and entity.native_value == 16
    await coordinator.async_shutdown()


async def test_the_names_follow_the_language(hass: HomeAssistant) -> None:
    hass.config.language = "de"
    gateway = ContractGateway(_inclusion(ENTRIES[:1]))
    coordinator = contract_coordinator(hass, gateway, device_type="k40")
    names = sorted(entity.name for entity in _track(hass, coordinator))
    assert names == [
        "Einzelraumgeräte angemeldet (SMARTPLUG_REPEATER)",
        "Einzelraumgeräte maximal (SMARTPLUG_REPEATER)",
    ]


async def test_a_room_controller_gets_no_inclusion_sensors(hass: HomeAssistant) -> None:
    gateway = ContractGateway(_inclusion(ENTRIES))
    coordinator = contract_coordinator(hass, gateway, device_type="rrc2")
    with patch(
        "custom_components.bosch_buderus_heating.zone_inclusion.context_of",
        return_value=SimpleNamespace(rrc_plant=True),
    ):
        assert _track(hass, coordinator) == []


# ------------------------------------------------------ B-08: part number
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("8738208680", "8738208680"),
        ("  7736602000 ", "7736602000"),
        ("", None),
        ("a\nb", None),
        ("x" * 65, None),
        (8738208680, None),
        (None, None),
    ],
)
def test_the_part_number_text(value: object, expected: object) -> None:
    assert part_number_text(value) == expected


def test_no_part_number_sensor_without_a_cloud() -> None:
    added: list[Any] = []
    entry = SimpleNamespace()
    for coordinator in (
        SimpleNamespace(without_cloud=True),
        SimpleNamespace(read_only_view=True),
    ):
        track_part_number_sensor(entry, coordinator, added.extend)  # type: ignore[arg-type]
    assert added == []


PART_ID = "gateway-one:gateway_part_number"


async def _started(hass: HomeAssistant, cloud: Any):
    entry = _entry(hass)
    with patch(f"{PACKAGE}.async_migrate_entry", return_value=True):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", "bosch_buderus_heating", PART_ID
    )
    assert entity_id is not None
    return entry, entity_id


@pytest.fixture
def enabled_part_number():
    with patch.object(
        GatewayPartNumberSensor, "_attr_entity_registry_enabled_default", True
    ):
        yield


@pytest.mark.usefixtures("enable_custom_integrations", "enabled_part_number")
async def test_the_part_number_is_read_once_per_start(hass: HomeAssistant) -> None:
    build, gateway = PLANTS["k40"]
    cloud = build()
    cloud.part_number = "8738208680"
    with cloud_patches(cloud, Clock(), gateway):
        entry, entity_id = await _started(hass, cloud)
        assert hass.states.get(entity_id).state == "8738208680"
        assert cloud.part_number_requests == 1
        coordinator = pointt_coordinators(entry)[0]
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        coordinator.async_update_listeners()
        await hass.async_block_till_done()
        assert cloud.part_number_requests == 1
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.usefixtures("enable_custom_integrations", "enabled_part_number")
async def test_a_failed_read_is_not_repeated(hass: HomeAssistant) -> None:
    build, gateway = PLANTS["k40"]
    cloud = build()  # answers 404
    with cloud_patches(cloud, Clock(), gateway):
        entry, entity_id = await _started(hass, cloud)
        assert hass.states.get(entity_id).state == "unavailable"
        coordinator = pointt_coordinators(entry)[0]
        for _ in range(2):
            await coordinator.async_refresh()
            coordinator.async_update_listeners()
            await hass.async_block_till_done()
        assert cloud.part_number_requests == 1
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


@pytest.mark.usefixtures("enable_custom_integrations", "enabled_part_number")
async def test_the_last_part_number_stays_over_a_restart(hass: HomeAssistant) -> None:
    build, gateway = PLANTS["k40"]
    cloud = build()  # the read fails this time
    registry = er.async_get(hass)
    registry.async_get_or_create(
        "sensor",
        "bosch_buderus_heating",
        PART_ID,
        suggested_object_id="heating_gateway_part_number",
    )
    mock_restore_cache_with_extra_data(
        hass,
        (
            (
                State("sensor.heating_gateway_part_number", "7736602000"),
                {"native_value": "7736602000", "native_unit_of_measurement": None},
            ),
        ),
    )
    with cloud_patches(cloud, Clock(), gateway):
        entry, entity_id = await _started(hass, cloud)
        assert entity_id == "sensor.heating_gateway_part_number"
        assert hass.states.get(entity_id).state == "7736602000"
        assert cloud.part_number_requests == 1
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()


async def test_the_part_number_is_read_only_after_the_cloud_is_back(
    hass: HomeAssistant, freezer
) -> None:
    gateway, coordinator = _cycling(hass, _inclusion(ENTRIES))
    gateway.client.get_part_number = AsyncMock(return_value="8738208680")
    await _real_cycle(coordinator, freezer)
    # The first cycle without an answer: its values are still held, but the
    # cloud cannot be used for a request.
    gateway.client.get_resources_bulk.side_effect = ServiceUnavailable(503)
    gateway.client.get_resource.side_effect = ServiceUnavailable(503)
    await _real_cycle(coordinator, freezer)
    assert cloud_usable(coordinator) and coordinator.cloud_unavailable()
    entity = GatewayPartNumberSensor(coordinator)
    entity.hass = hass
    entity.entity_id = "sensor.heating_gateway_part_number"
    entity.async_write_ha_state = MagicMock()  # type: ignore[method-assign]
    await entity.async_added_to_hass()
    await hass.async_block_till_done()
    assert gateway.client.get_part_number.await_count == 0
    # The outage goes on: nothing is asked.
    await _cloud_down(coordinator, gateway, freezer)
    await hass.async_block_till_done()
    assert not cloud_usable(coordinator)
    assert gateway.client.get_part_number.await_count == 0
    assert not entity.available
    # The cloud is back: read once, and never again.
    await _answers_again(coordinator, gateway, freezer)
    await hass.async_block_till_done()
    assert gateway.client.get_part_number.await_count == 1
    assert entity.available and entity.native_value == "8738208680"
    await _cloud_down(coordinator, gateway, freezer)
    await _answers_again(coordinator, gateway, freezer)
    await hass.async_block_till_done()
    assert gateway.client.get_part_number.await_count == 1
    await coordinator.async_shutdown()


def test_the_module_names_its_translation_key() -> None:
    assert gateway_part_number.TRANSLATION_KEY == "gateway_part_number"
