"""Names of P9 (PHASE9 §5.2): tap water readings and the RFID lock reading.

The temperature and the flow of the water drawn at the taps of a hot water
circuit (a fresh water station) are named for it; the same last path parts
elsewhere, such as the flow of a brine circuit, keep their general names.
Entity IDs stay, also while the round of entity IDs of 0.9.3 still waits.
The RFID lock reading of a wallbox is named apart from its switch.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import i18n
from custom_components.bosch_buderus_heating.entity_id_names import (
    RENAMED_ISSUE,
    STORAGE_PREFIX,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.resource_catalog import resource_name
from tests.test_entity_id_names import (
    _added,
    _device,
    _entity_id,
    _entry,
    _issue,
    _register,
    _round_of_0_9_3_waits,
    _start,
)
from tests.test_sensor import _sensor

PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
NAMES = {
    "outTemp": ("Zapftemperatur", "Tap water temperature"),
    "volumeFlow": ("Zapfmenge", "Tap water flow"),
}
BEFORE = {
    "outTemp": ("Ausgangstemperatur", "Output temperature"),
    "volumeFlow": ("Volumenstrom", "Volume flow"),
}


@pytest.mark.parametrize("circuit", ["dhw1", "dhw2"])
@pytest.mark.parametrize("leaf", sorted(NAMES))
def test_the_tap_water_readings_of_a_hot_water_circuit(circuit, leaf) -> None:
    path = f"/dhwCircuits/{circuit}/{leaf}"
    german, english = NAMES[leaf]
    assert resource_name(path, language="de") == german
    assert resource_name(path, language="en") == english
    for language in i18n.LANGUAGES:
        name = resource_name(path, language=language)
        # Every language with its own names translates it.
        assert name not in {*BEFORE[leaf], ""}, language
        if language not in i18n.SOURCE_LANGUAGES:
            assert name == i18n.CATALOGS[language][english], language
            assert name != english, language
        assert "frischwasser" not in name.casefold(), language
        assert "fresh water" not in name.casefold(), language


@pytest.mark.parametrize(
    "path",
    [
        "/heatSources/hs1/brineCircuit/volumeFlow",
        "/heatSources/brineCircuit/volumeFlow",
        "/heatingCircuits/hc1/outTemp",
        "/system/outTemp",
    ],
)
def test_the_same_parts_elsewhere_keep_their_names(path) -> None:
    for language in ("de", "en", "sv"):
        assert resource_name(path, language=language) not in {
            *NAMES["outTemp"],
            *NAMES["volumeFlow"],
            i18n.CATALOGS["sv"]["Tap water flow"],
            i18n.CATALOGS["sv"]["Tap water temperature"],
        }
    leaf = path.rsplit("/", 1)[1]
    if path == "/system/outTemp":
        # No other name of its own: the general name of the path part.
        assert resource_name(path, language="en") == BEFORE[leaf][1]
        assert resource_name(path, language="de") == BEFORE[leaf][0]


@pytest.mark.parametrize("language", ["en", "de"])
def test_the_sensors_carry_the_new_names(hass: HomeAssistant, language) -> None:
    hass.config.language = language
    index = 0 if language == "de" else 1
    for leaf, unit in (("outTemp", "C"), ("volumeFlow", "L/min")):
        sensor = _sensor(
            hass,
            Resource(
                path=f"/dhwCircuits/dhw1/{leaf}",
                value=41.5,
                has_value=True,
                metadata=ResourceMetadata(resource_type="floatValue", unit=unit),
            ),
        )
        assert isinstance(sensor.name, str)
        assert sensor.name.endswith(NAMES[leaf][index]), sensor.name


@pytest.mark.parametrize("round_of", ["this_version", "0_9_3"])
async def test_the_tap_water_readings_keep_their_entity_ids(
    hass: HomeAssistant, hass_storage: dict[str, Any], round_of: str
) -> None:
    """Also on an update from a version before 0.9.3, while the round of
    entity IDs waits for them: the old entity IDs stay, with the local and
    cloud sensors of a paired reading. Another renamed entity still moves."""
    entry = _entry(hass)
    device = _device(hass, entry)
    dash = " \N{EN DASH} "
    readings = {
        "gw:dhwCircuits:dhw1:outTemp": (
            f"Hot water 1{dash}Output temperature",
            f"Hot water 1{dash}Tap water temperature",
        ),
        "gw:dhwCircuits:dhw1:volumeFlow": (
            f"Hot water 1{dash}Volume flow",
            f"Hot water 1{dash}Tap water flow",
        ),
        "gw:dhwCircuits:dhw1:outTemp:source_local": (
            f"Hot water 1{dash}Output temperature (local)",
            f"Hot water 1{dash}Tap water temperature (local)",
        ),
    }
    for unique_id, (old, _new) in readings.items():
        _register(hass, entry, device, unique_id, old)
    _register(hass, entry, device, "gw:boost", "HC 1: Boost")
    before = {unique_id: _entity_id(hass, unique_id) for unique_id in readings}
    assert before["gw:dhwCircuits:dhw1:outTemp"] == (
        "sensor.heat_pump_hot_water_1_output_temperature"
    )
    if round_of == "0_9_3":
        _round_of_0_9_3_waits(hass, hass_storage, entry)
    await _start(hass, entry)
    stored = hass_storage[STORAGE_PREFIX + entry.entry_id]["data"]
    assert [item["entity_id"] for item in stored["pending"]] == [
        "sensor.heat_pump_hc_1_boost"
    ]
    for unique_id, (_old, new) in readings.items():
        _register(hass, entry, device, unique_id, new)
    _register(hass, entry, device, "gw:boost", "Heating circuit 1 \N{EN DASH} Boost")
    for unique_id in (*readings, "gw:boost"):
        _added(hass, unique_id)
    await hass.async_block_till_done()
    assert {unique_id: _entity_id(hass, unique_id) for unique_id in readings} == before
    assert _entity_id(hass, "gw:boost") == "sensor.heat_pump_heating_circuit_1_boost"
    assert _issue(hass, RENAMED_ISSUE, entry).translation_placeholders["count"] == "1"
    # The names change, the entity IDs do not.
    registry = er.async_get(hass)
    entity = registry.async_get(before["gw:dhwCircuits:dhw1:volumeFlow"])
    assert entity is not None
    assert entity.original_name == f"Hot water 1{dash}Tap water flow"
    await entry._async_process_on_unload(hass)


def _entity_names(path: Path) -> tuple[str, str]:
    entity = json.loads(path.read_text("utf-8"))["entity"]
    return (
        entity["switch"]["wallbox_rfid_lock"]["name"],
        entity["binary_sensor"]["wallbox_rfid_lock_active"]["name"],
    )


@pytest.mark.parametrize(
    "path",
    [PACKAGE / "strings.json", *sorted((PACKAGE / "translations").glob("*.json"))],
    ids=lambda path: path.name,
)
def test_the_rfid_lock_reading_is_named_apart_from_its_switch(path: Path) -> None:
    switch, reading = _entity_names(path)
    assert reading != switch
    # The reading says the lock is active; the switch keeps its name.
    assert reading.startswith(switch), (switch, reading)
    expected = {
        "strings": ("RFID lock", "RFID lock active"),
        "en": ("RFID lock", "RFID lock active"),
        "de": ("RFID-Sperre", "RFID-Sperre aktiv"),
    }
    if path.stem in expected:
        assert (switch, reading) == expected[path.stem]


def test_the_rfid_lock_reading_uses_its_translation_key() -> None:
    from custom_components.bosch_buderus_heating import wallbox_entities

    # The entity takes the translation key "wallbox_<key>" of its spec.
    (spec,) = [
        spec for spec in wallbox_entities.SPECS if spec.key == "rfid_lock_active"
    ]
    assert spec.platform == "binary_sensor"
    strings = json.loads((PACKAGE / "strings.json").read_text("utf-8"))
    assert f"wallbox_{spec.key}" in strings["entity"]["binary_sensor"]
