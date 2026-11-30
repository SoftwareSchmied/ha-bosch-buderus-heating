"""P17.4: the regeneration log of a water softener (disabled sensor).

The form of the log is known from demonstration data only (ten local times
without a zone); the parser is defensive. Expected, untested on a real
softener. Every value is synthetic.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import water_softener_history as module
from custom_components.bosch_buderus_heating.coordinator import (
    Freshness,
    ResourceSnapshot,
)
from custom_components.bosch_buderus_heating.diagnostics import (
    _capability_diagnostics,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.resource_catalog import (
    PollGroup,
    poll_group,
    supports_entity,
)
from custom_components.bosch_buderus_heating.softener_log import (
    FORM_DATE,
    FORM_LOCAL_TIME,
    FORM_MIXED,
    FORM_NONE,
    FORM_UNSUPPORTED,
    FORM_ZONED_TIME,
    MAX_ENTRIES,
    is_softener_log_path,
    log_diagnostics,
    parse_log,
)
from custom_components.bosch_buderus_heating.water_softener_history import (
    SoftenerRegenerationLogSensor,
    log_paths,
    track_softener_history_sensors,
)

PATH = "/swCircuits/sw1/regeneration/log"
NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
BERLIN = ZoneInfo("Europe/Berlin")
DEMO = tuple(f"2026-11-{day:02d}T02:00:00" for day in range(10, 20))


def log(*values: object) -> Resource:
    return Resource(
        PATH,
        values=tuple(values),
        has_values=True,
        metadata=ResourceMetadata(resource_type="arrayData"),
    )


def test_the_path():
    assert is_softener_log_path(PATH)
    assert is_softener_log_path("/swCircuits/sw2/regeneration/log")
    assert not is_softener_log_path("/swCircuits/list/regeneration/log")
    assert not is_softener_log_path("/swCircuits/sw1/regeneration/enabled")
    assert not is_softener_log_path("/dhwCircuits/dhw1/regeneration/log")


def test_the_demonstration_form_gives_the_newest_entry():
    result = parse_log(log(*DEMO), BERLIN, NOW)
    assert result.last == datetime(2026, 11, 19, 2, 0, tzinfo=BERLIN)
    assert len(result.entries) == 10
    assert result.entries == tuple(sorted(result.entries, reverse=True))
    assert (result.read, result.discarded, result.form) == (10, 0, FORM_LOCAL_TIME)


def test_a_time_without_a_zone_is_read_in_the_given_zone():
    berlin = parse_log(log("2026-07-01T02:00"), BERLIN, NOW).last
    utc = parse_log(log("2026-07-01T02:00"), UTC, NOW).last
    assert berlin is not None and utc is not None
    assert utc - berlin == timedelta(hours=2)  # summer time in Berlin


@pytest.mark.parametrize(
    ("value", "expected", "form"),
    [
        ("2026-11-18", datetime(2026, 11, 18, tzinfo=BERLIN), FORM_DATE),
        (
            "2026-11-18T02:30",
            datetime(2026, 11, 18, 2, 30, tzinfo=BERLIN),
            FORM_LOCAL_TIME,
        ),
        (
            "2026-11-18T02:30:15.250",
            datetime(2026, 11, 18, 2, 30, 15, tzinfo=BERLIN),
            FORM_LOCAL_TIME,
        ),
        (
            "2026-11-18T02:30:00Z",
            datetime(2026, 11, 18, 2, 30, tzinfo=UTC),
            FORM_ZONED_TIME,
        ),
        (
            "2026-11-18T02:30:00+01:00",
            datetime(2026, 11, 18, 2, 30, tzinfo=timezone(timedelta(hours=1))),
            FORM_ZONED_TIME,
        ),
        (
            " 2026-11-18T02:30:00-0300 ",
            datetime(2026, 11, 18, 2, 30, tzinfo=timezone(timedelta(hours=-3))),
            FORM_ZONED_TIME,
        ),
    ],
)
def test_the_accepted_forms(value, expected, form):
    result = parse_log(log(value), BERLIN, NOW)
    assert result.last == expected
    assert result.form == form


@pytest.mark.parametrize(
    "values",
    [
        (),
        ("",),
        ("yesterday",),
        ("18.11.2026",),
        ("2026-13-01",),
        ("2026-11-31T02:00",),
        ("2026-11-18T25:00",),
        ("2026-11-18Z",),
        (20261118,),
        (None,),
        ({"time": "2026-11-18"},),
        # More than a day in the future.
        ("2026-11-22T00:00:00Z",),
    ],
)
def test_nothing_usable_leaves_no_time(values):
    result = parse_log(log(*values), BERLIN, NOW)
    assert result.last is None and result.entries == ()
    assert result.discarded == len(values)
    assert result.form == FORM_NONE


def test_a_value_instead_of_a_list_is_unsupported():
    for resource in (
        Resource(PATH, value="2026-11-18", has_value=True),
        Resource(PATH, value=3, has_value=True),
        Resource(PATH, value={"a": 1}, has_value=True),
    ):
        result = parse_log(resource, BERLIN, NOW)
        assert result.last is None
        assert result.form == FORM_UNSUPPORTED
    assert parse_log(None, BERLIN, NOW).form == FORM_NONE


def test_a_day_ahead_is_still_accepted_and_bad_entries_are_counted():
    result = parse_log(
        log("2026-11-21T06:00:00Z", "broken", "2026-11-18", 5, "2026-11-18"),
        UTC,
        NOW,
    )
    assert result.last == datetime(2026, 11, 21, 6, 0, tzinfo=UTC)
    assert len(result.entries) == 2  # the same date twice counts once
    assert result.discarded == 2
    assert result.form == FORM_MIXED


def test_the_list_is_bounded():
    values = [
        (NOW - timedelta(days=day)).strftime("%Y-%m-%dT%H:%M:%SZ") for day in range(60)
    ]
    result = parse_log(log(*values), UTC, NOW)
    assert len(result.entries) == MAX_ENTRIES
    assert result.last == NOW


def test_the_diagnostics_show_the_form_only():
    report = log_diagnostics(log(*DEMO, "broken"))
    assert report == {
        "entries_read": 11,
        "entries_usable": 10,
        "entries_discarded": 1,
        "form": FORM_LOCAL_TIME,
        "physical_device_verified": False,
    }
    assert "2026" not in repr(report)
    assert "softener_log" in _capability_diagnostics(log(*DEMO), None, {}, 0)
    other = Resource("/swCircuits/sw1/regeneration/enabled", value="on", has_value=True)
    assert "softener_log" not in _capability_diagnostics(other, None, {}, 0)


def test_the_log_is_read_slowly_and_gets_no_generic_sensor():
    assert poll_group(log(*DEMO)) is PollGroup.SLOW
    assert not supports_entity(log(*DEMO))


# --- the sensor ---------------------------------------------------------------


def coordinator(hass: HomeAssistant, resource: Resource | None, **extra: Any):
    data = {}
    if resource is not None:
        data[PATH] = ResourceSnapshot(resource, True, NOW)
    return SimpleNamespace(
        hass=hass,
        gateway=SimpleNamespace(gateway_id="gw1"),
        data=data,
        resources={PATH: resource} if resource is not None else {},
        holiday_timezones={},
        last_update_success=True,
        async_add_listener=lambda *args: lambda: None,
        **extra,
    )


@pytest.fixture(autouse=True)
def plain_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(module, "grouped_entity_name", lambda c, p, name: name)
    monkeypatch.setattr(module.dt_util, "utcnow", lambda: NOW)


def test_identity_and_defaults(hass: HomeAssistant) -> None:
    entity = SoftenerRegenerationLogSensor(coordinator(hass, log(*DEMO)), PATH)  # type: ignore[arg-type]
    assert entity.unique_id == "gw1:swCircuits:sw1:regeneration:log"
    assert entity.translation_key == "softener_log_last_regeneration"
    assert entity.device_class is SensorDeviceClass.TIMESTAMP
    assert entity.entity_registry_enabled_default is False
    assert "regenerations" in entity._unrecorded_attributes
    assert entity.state_class is None


async def test_the_state_and_the_attribute(hass: HomeAssistant) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    entity = SoftenerRegenerationLogSensor(coordinator(hass, log(*DEMO)), PATH)  # type: ignore[arg-type]
    assert entity.available
    assert entity.native_value == datetime(2026, 11, 19, 2, 0, tzinfo=BERLIN)
    attributes = entity.extra_state_attributes
    assert attributes is not None
    assert attributes["regenerations"][0] == "2026-11-19T02:00:00+01:00"
    assert len(attributes["regenerations"]) == 10


async def test_the_gateway_time_zone_comes_first(hass: HomeAssistant) -> None:
    await hass.config.async_set_time_zone("Europe/Berlin")
    owner = coordinator(hass, log("2026-11-19T02:00:00"))
    owner.resources["/gateway/tzInfo/timeZone"] = Resource(
        "/gateway/tzInfo/timeZone", value="America/New_York", has_value=True
    )
    owner.holiday_timezones = {"America/New_York": ZoneInfo("America/New_York")}
    entity = SoftenerRegenerationLogSensor(owner, PATH)  # type: ignore[arg-type]
    assert entity.native_value == datetime(
        2026, 11, 19, 2, 0, tzinfo=ZoneInfo("America/New_York")
    )
    # An unknown zone name falls back to the one of Home Assistant.
    owner.holiday_timezones = {}
    assert entity.native_value == datetime(2026, 11, 19, 2, 0, tzinfo=BERLIN)


def test_nothing_usable_is_unknown(hass: HomeAssistant) -> None:
    entity = SoftenerRegenerationLogSensor(coordinator(hass, log("x")), PATH)  # type: ignore[arg-type]
    assert entity.available
    assert entity.native_value is None
    assert entity.extra_state_attributes is None


def test_a_failed_reading_is_unavailable(hass: HomeAssistant) -> None:
    owner = coordinator(hass, log(*DEMO))
    owner.data[PATH] = ResourceSnapshot(log(*DEMO), False, NOW)
    entity = SoftenerRegenerationLogSensor(owner, PATH)  # type: ignore[arg-type]
    assert not entity.available
    assert entity.native_value is None
    owner.data[PATH] = ResourceSnapshot(
        log(*DEMO), True, NOW, freshness=Freshness.STALE
    )
    assert not entity.available


def test_the_sensor_appears_only_with_a_log(hass: HomeAssistant) -> None:
    assert log_paths({PATH: 1, "/swCircuits/sw1/regeneration/enabled": 1}) == [PATH]
    assert log_paths(None) == []
    added: list[Any] = []
    entry = SimpleNamespace(async_on_unload=lambda *args: None)
    # A 404 leaves the path out of the resources: no sensor.
    track_softener_history_sensors(entry, coordinator(hass, None), added.extend)  # type: ignore[arg-type]
    assert added == []
    track_softener_history_sensors(entry, coordinator(hass, log(*DEMO)), added.extend)  # type: ignore[arg-type]
    assert [type(item) for item in added] == [SoftenerRegenerationLogSensor]
