"""GA96 (Q1, Q2, Q3, Q7): iCom readings the cloud offers without a name.

* The holiday state each circuit reports (``…/holidayMode/activated``) is a
  binary sensor of its own, "Holiday active (device report)", disabled by
  default, never a generic reading; the generic sensor of earlier versions
  is removed.
* The installer access, the installer write access and the logging consent
  of the gateway are named diagnostic readings, enabled, read every 15
  minutes and never written.
* The tariff number of the tariff optimization is no identifier (only this
  path); it and the switch of the optimization are enabled and named like in
  the app.
* The system sensors and the heating curve readings have the app's names;
  an existing installation keeps their entity IDs (N15).

Every value here is made up.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.const import EntityCategory

from custom_components.bosch_buderus_heating import (
    _retired_holiday_reading,
    default_promotion,
    entity_id_names,
)
from custom_components.bosch_buderus_heating.binary_sensor import (
    ReportedHolidayBinarySensor,
    _track_reported_holidays,
)
from custom_components.bosch_buderus_heating.coordinator import (
    Freshness,
    ResourceSnapshot,
    SnapshotSource,
)
from custom_components.bosch_buderus_heating.icom_supplements import (
    OTHER,
    RARE,
    SHOWN,
    cadence,
    display,
    expand,
    listed,
)
from custom_components.bosch_buderus_heating.legacy_holidays import (
    reported_holiday,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.resource_catalog import (
    CapabilityMaturity,
    capability_maturity,
    entity_enabled_by_default,
    icom_local_reading,
    poll_group,
    resource_name,
    supports_entity,
)
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from custom_components.bosch_buderus_heating.variable_tariff_entities import (
    TariffIdSensor,
    VariableTariffActiveBinarySensor,
)
from tests.circuit_control_helpers import coordinator_for, variant
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.test_icom_supplement_activity import _Selection

NOW = datetime.now(UTC)
HC_HOLIDAY = "/heatingCircuits/hc1/holidayMode/activated"
DHW_HOLIDAY = "/dhwCircuits/dhw1/holidayMode/activated"
GATEWAY: dict[str, tuple[str, str]] = {
    "/gateway/instAccess": ("Fachmannzugang", "Installer access"),
    "/gateway/instWriteAccess": ("Fachmann-Schreibzugriff", "Installer write access"),
    "/gateway/logging/userAcceptance": (
        "Protokollierung freigegeben",
        "Logging accepted",
    ),
}
TARIFF_ID = "/application/tbso/electricity/tariffID"
# path: the German and the English name the app gives the reading.
NAMED: dict[str, tuple[str, str]] = {
    "/system/sensors/temperatures/chimney": (
        "Abgastemperatur (Systemfühler)",
        "Flue gas temperature (system sensor)",
    ),
    "/system/sensors/temperatures/return": (
        "Rücklauftemperatur (Systemfühler)",
        "Return temperature (system sensor)",
    ),
    "/system/sensors/temperatures/supply_t1": (
        "Vorlauftemperatur T1",
        "Supply temperature T1",
    ),
    "/system/sensors/temperatures/supply_t1_setpoint": (
        "Vorlauf-Sollwert T1",
        "Supply setpoint T1",
    ),
    "/application/tbso/enable": (
        "Tarifoptimierung aktiv",
        "Tariff optimization active",
    ),
    "/heatingCircuits/hc2/heatCurveMin": (
        "Heizkurve Fußpunkt",
        "Heating curve base point",
    ),
    "/heatingCircuits/hc2/heatCurveMax": (
        "Heizkurve Endpunkt",
        "Heating curve end point",
    ),
    "/heatingCircuits/hc2/roomInfluence": ("Raumeinfluss", "Room influence"),
}


def _text(path: str, value: Any, **extra: Any):
    document = {
        "id": path,
        "type": "stringValue",
        "writeable": 0,
        "recordable": 0,
        "value": value,
        **extra,
    }
    return parse_resource(document, path=path)


def _snapshot(resource, *, fresh: bool = True) -> ResourceSnapshot:
    return ResourceSnapshot(
        resource,
        True,
        NOW,
        NOW,
        source=SnapshotSource.LOCAL,
        freshness=Freshness.FRESH if fresh else Freshness.STALE,
    )


# ------------------------------------------------------------ Q1 holiday


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("hm1", True),
        ("HM12", True),
        (" hm3 ", True),
        ("on", True),
        ("On", True),
        ("", False),
        ("off", False),
        ("OFF", False),
        ("hm0", None),
        ("hm1000", None),
        ("1", None),
        ("true", None),
        ("holiday", None),
    ],
)
def test_the_reported_holiday_state(value: str, expected: bool | None) -> None:
    assert reported_holiday(_text(HC_HOLIDAY, value)) is expected


def test_the_reported_holiday_state_of_no_text() -> None:
    assert reported_holiday(None) is None
    assert reported_holiday(_text(HC_HOLIDAY, None)) is None
    number = parse_resource(
        {"id": HC_HOLIDAY, "type": "floatValue", "value": 1}, path=HC_HOLIDAY
    )
    assert reported_holiday(number) is None


def test_the_holiday_state_is_read_locally_every_15_minutes() -> None:
    paths = expand({"hc": ("hc1", "hc2"), "dhw": ("dhw1",)})
    for path in (HC_HOLIDAY, DHW_HOLIDAY, "/heatingCircuits/hc2/holidayMode/activated"):
        assert listed(path), path
        assert paths[path] == RARE, path
    for path in (
        "/heatingCircuits/hc1/holidayMode/startStop",
        "/heatingCircuits/hc0/holidayMode/activated",
        "/heatingCircuits/hc1/holidayMode/activated/x",
        "/zones/zn1/holidayMode/activated",
    ):
        assert not listed(path), path


def test_the_holiday_state_is_shown_only_when_it_is_known() -> None:
    assert display(_text(HC_HOLIDAY, "hm2")) == SHOWN
    assert display(_text(DHW_HOLIDAY, "")) == SHOWN
    assert display(_text(HC_HOLIDAY, "unknown")) == OTHER


@pytest.mark.parametrize("path", [HC_HOLIDAY, DHW_HOLIDAY])
def test_no_generic_entity_for_the_holiday_state(path: str) -> None:
    """Understood (never removed as retired), but no generic sensor."""
    resource = _text(path, "hm1")
    assert capability_maturity(path) is CapabilityMaturity.UNDERSTOOD
    assert not supports_entity(resource)
    assert not build_sensor_descriptions({path: resource}, icom=True)


async def test_the_holiday_binary_sensor(hass) -> None:
    coordinator = contract_coordinator(hass, ContractGateway(), device_type="icom")
    coordinator.local_selection = _Selection(
        {HC_HOLIDAY: _snapshot(_text(HC_HOLIDAY, "hm1"))}
    )
    entity = ReportedHolidayBinarySensor(coordinator, HC_HOLIDAY)
    gateway_id = coordinator.gateway.gateway_id
    assert entity.unique_id == f"{gateway_id}:heatingCircuits:hc1:holidayMode:activated"
    assert entity.entity_category is EntityCategory.DIAGNOSTIC
    assert entity.entity_registry_enabled_default is False
    assert entity.resource_path == HC_HOLIDAY
    assert entity.name.endswith("Holiday active (device report)")
    assert entity.available and entity.is_on is True
    for value, expected in (("", False), ("off", False), ("on", True), ("?", None)):
        coordinator.local_selection = _Selection(
            {HC_HOLIDAY: _snapshot(_text(HC_HOLIDAY, value))}
        )
        assert entity.available and entity.is_on is expected, value
    # An old answer or none: unavailable.
    coordinator.local_selection = _Selection(
        {HC_HOLIDAY: _snapshot(_text(HC_HOLIDAY, "hm1"), fresh=False)}
    )
    assert not entity.available and entity.is_on is None
    coordinator.local_selection = _Selection({})
    assert not entity.available and entity.is_on is None


async def test_the_holiday_binary_sensor_is_named_in_german(hass) -> None:
    hass.config.language = "de"
    coordinator = contract_coordinator(hass, ContractGateway(), device_type="icom")
    entity = ReportedHolidayBinarySensor(coordinator, DHW_HOLIDAY)
    assert entity.name.endswith("Urlaub aktiv (laut Gerät)")


async def test_the_holiday_binary_sensors_are_added_once_known(hass) -> None:
    """From the local reads beside a cloud and from the readings of the
    coordinator, each once, without a reload."""
    coordinator = contract_coordinator(hass, ContractGateway(), device_type="icom")
    coordinator.local_selection = _Selection({})
    added: list[ReportedHolidayBinarySensor] = []
    unloads: list = []
    lifecycle = SimpleNamespace(async_on_unload=unloads.append)
    _track_reported_holidays(lifecycle, coordinator, added.extend)
    assert added == [] and len(unloads) == 1
    coordinator.local_selection = _Selection(
        {HC_HOLIDAY: _snapshot(_text(HC_HOLIDAY, "hm1"))}
    )
    coordinator.async_update_listeners()
    assert [entity.resource_path for entity in added] == [HC_HOLIDAY]
    coordinator.data[DHW_HOLIDAY] = ResourceSnapshot(_text(DHW_HOLIDAY, ""), True, NOW)
    coordinator.async_update_listeners()
    coordinator.async_update_listeners()
    assert [entity.resource_path for entity in added] == [HC_HOLIDAY, DHW_HOLIDAY]
    for unload in unloads:
        unload()


@pytest.mark.parametrize(
    ("domain", "unique_id", "expected"),
    [
        ("sensor", "gw:heatingCircuits:hc1:holidayMode:activated", True),
        ("sensor", "gw:dhwCircuits:dhw2:holidayMode:activated", True),
        ("sensor", "gw:heatingCircuits:hc1:holidayMode:activated:source_local", True),
        ("binary_sensor", "gw:heatingCircuits:hc1:holidayMode:activated", False),
        ("sensor", "other:heatingCircuits:hc1:holidayMode:activated", False),
        ("sensor", "gw:heatingCircuits:hc1:holidayMode:startStop", False),
        ("sensor", "gw:heatingCircuits:hc0:holidayMode:activated", False),
    ],
)
def test_the_generic_holiday_reading_is_retired(
    domain: str, unique_id: str, expected: bool
) -> None:
    entity = SimpleNamespace(domain=domain, unique_id=unique_id)
    assert _retired_holiday_reading(entity, {"gw"}) is expected


# ---------------------------------------------------- Q2 gateway access


@pytest.mark.parametrize("path", list(GATEWAY))
def test_the_gateway_access_readings(path: str) -> None:
    german, english = GATEWAY[path]
    assert resource_name(path) == german
    assert resource_name(path, language="en") == english
    reading = icom_local_reading(path)
    assert reading is not None and reading.enabled
    assert cadence(reading) == RARE
    assert entity_enabled_by_default(path)
    resource = _text(path, "off", writeable=1)
    (description,) = build_sensor_descriptions({path: resource}, icom=True)
    assert description.entity_category is EntityCategory.DIAGNOSTIC
    assert description.entity_registry_enabled_default is True


@pytest.mark.parametrize("path", list(GATEWAY))
@pytest.mark.parametrize("writeable", [0, 1])
@pytest.mark.parametrize("icom", [False, True])
def test_the_gateway_access_readings_are_read_every_15_minutes(
    path: str, writeable: int, icom: bool
) -> None:
    """Also read with the tree (an iCom gateway without a cloud) and where
    the gateway reports them writable: shown only, never a control."""
    resource = _text(path, "off", writeable=writeable)
    assert poll_group(resource, icom=icom) is PollGroup.SLOW


# --------------------------------------------------------- Q3 tariff ID


def test_only_the_tariff_number_is_no_identifier() -> None:
    from custom_components.bosch_buderus_heating.resource_catalog import (
        _identifier_path,
    )

    assert not _identifier_path(TARIFF_ID)
    for path in (
        "/system/tariffID",
        "/application/other/electricity/tariffID",
        "/application/tbso/electricity/contractID",
        "/gateway/uuid",
    ):
        assert _identifier_path(path), path


async def test_the_tariff_entities_are_enabled_and_named(hass) -> None:
    coordinator = coordinator_for(hass, variant("icom/tbso.json", "tariff_5"))
    binary = VariableTariffActiveBinarySensor(coordinator)
    sensor = TariffIdSensor(coordinator)
    assert binary.entity_registry_enabled_default
    assert sensor.entity_registry_enabled_default
    assert sensor.native_value == 5


# ------------------------------------------------------------ Q7 names


@pytest.mark.parametrize("path", list(NAMED))
def test_the_readings_have_the_names_of_the_app(path: str) -> None:
    german, english = NAMED[path]
    assert resource_name(path) == german
    assert resource_name(path, language="en") == english


@pytest.mark.parametrize("path", [*NAMED, *GATEWAY, TARIFF_ID])
def test_a_named_reading_keeps_its_entity_id(path: str) -> None:
    """N15: an existing installation keeps the entity IDs of the readings
    named here."""
    unique_id = "gw:" + path.strip("/").replace("/", ":")
    assert entity_id_names._NAMED_READINGS.fullmatch(unique_id)
    assert entity_id_names._named_reading(
        SimpleNamespace(domain="sensor", unique_id=unique_id)
    )


def test_the_tariff_switch_keeps_its_entity_id() -> None:
    unique_id = "gw:application:tbso:enable"
    assert entity_id_names._named_reading(
        SimpleNamespace(domain="binary_sensor", unique_id=unique_id)
    )
    assert not entity_id_names._named_reading(
        SimpleNamespace(domain="binary_sensor", unique_id="gw:system:appliance:enabled")
    )
    assert not entity_id_names._named_reading(None)


def test_an_existing_installation_enables_the_readings_once() -> None:
    round_ = default_promotion.ICOM_ACCESS_ROUND
    assert round_ in default_promotion.ROUNDS
    for path in (*GATEWAY, TARIFF_ID):
        unique_id = "gw:" + path.strip("/").replace("/", ":")
        assert default_promotion.promoted("sensor", unique_id, round_), path
    assert default_promotion.promoted(
        "binary_sensor", "gw:application:tbso:enable", round_
    )
    # The generic reading of the switch stays disabled, so do the others.
    assert not default_promotion.promoted(
        "sensor", "gw:application:tbso:enable", round_
    )
    assert not default_promotion.promoted(
        "binary_sensor", "gw:heatingCircuits:hc1:holidayMode:activated", round_
    )
    assert not default_promotion.promoted("sensor", "gw:gateway:uuid", round_)
    assert not default_promotion.promoted("sensor", "gw:gateway:instAccess")


def test_holiday_paths_wait_no_longer_than_their_period() -> None:
    assert timedelta(seconds=RARE) == timedelta(minutes=15)
