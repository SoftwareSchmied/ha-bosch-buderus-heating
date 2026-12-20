"""The tariff optimization of an iCom gateway (``/application/tbso/enable``)
shows as the binary sensor "Tariff optimization active". The disabled generic
sensor of the same reading ("System - Enable", later "Tariff optimization
active" as a sensor) repeated it: it is no longer created, and the one an
installation registered is removed. The binary sensor stays.

Every value here is made up.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import (
    _remove_retired_entities,
    _retired_tariff_reading,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from tests.ha_test_helpers import MockConfigEntry

ENABLE = "/application/tbso/enable"
TARIFF_ID = "/application/tbso/electricity/tariffID"


def _enable(**extra) -> object:
    document = {
        "id": ENABLE,
        "type": "stringValue",
        "writeable": 1,
        "recordable": 0,
        "value": "off",
        **extra,
    }
    return parse_resource(document, path=ENABLE)


@pytest.mark.parametrize("extra", [{"allowedValues": ["off", "on"]}, {}])
@pytest.mark.parametrize("icom", [True, False])
def test_no_generic_sensor_for_the_tariff_switch(extra, icom) -> None:
    resource = _enable(**extra)
    assert not build_sensor_descriptions({ENABLE: resource}, icom=icom)


def test_another_unknown_reading_of_the_tariff_keeps_its_sensor() -> None:
    """Only this path: another unknown state of the tariff optimization
    still becomes a disabled generic sensor (create-all)."""
    path = "/application/tbso/mode"
    resource = parse_resource(
        {
            "id": path,
            "type": "stringValue",
            "writeable": 0,
            "recordable": 0,
            "value": "auto",
            "allowedValues": ["auto", "manual"],
        },
        path=path,
    )
    (description,) = build_sensor_descriptions({path: resource}, icom=True)
    assert description.entity_registry_enabled_default is False


@pytest.mark.parametrize(
    ("domain", "unique_id", "expected"),
    [
        ("sensor", "gw:application:tbso:enable", True),
        ("sensor", "gw:application:tbso:enable:source_local", True),
        ("sensor", "gw:application:tbso:enable:source_cloud", True),
        ("binary_sensor", "gw:application:tbso:enable", False),
        ("sensor", "other:application:tbso:enable", False),
        ("sensor", "gw:application:tbso:electricity:tariffID", False),
        ("sensor", "gw:application:tbso:enabled", False),
        ("sensor", "gw:x:application:tbso:enable", False),
    ],
)
def test_the_generic_tariff_reading_is_retired(
    domain: str, unique_id: str, expected: bool
) -> None:
    entity = SimpleNamespace(domain=domain, unique_id=unique_id)
    assert _retired_tariff_reading(entity, {"gw"}) is expected


@pytest.mark.parametrize("present", [True, False])
@pytest.mark.parametrize(
    "disabled_by",
    [er.RegistryEntryDisabler.INTEGRATION, er.RegistryEntryDisabler.USER, None],
)
def test_an_installation_loses_only_the_generic_sensor(
    hass: HomeAssistant, present: bool, disabled_by
) -> None:
    """The registered generic sensor goes (also one the user enabled), the
    binary sensor and the tariff number stay; another gateway keeps its own;
    with the reading in the current data or without it."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    registry = er.async_get(hass)

    def register(domain: str, unique_id: str, **extra) -> er.RegistryEntry:
        return registry.async_get_or_create(
            domain, DOMAIN, unique_id, config_entry=entry, **extra
        )

    generic = register("sensor", "gw:application:tbso:enable", disabled_by=disabled_by)
    binary = register("binary_sensor", "gw:application:tbso:enable")
    tariff = register("sensor", "gw:application:tbso:electricity:tariffID")
    foreign = register("sensor", "other:application:tbso:enable")
    resources = {ENABLE: _enable(allowedValues=["off", "on"])} if present else {}
    coordinator = SimpleNamespace(gateway=Gateway("gw"), resources=resources)

    _remove_retired_entities(hass, entry, (coordinator,))

    assert registry.async_get(generic.entity_id) is None
    assert registry.async_get(binary.entity_id) == binary
    assert registry.async_get(tariff.entity_id) == tariff
    assert registry.async_get(foreign.entity_id) == foreign
