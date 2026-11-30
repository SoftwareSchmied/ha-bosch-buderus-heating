"""Outdoor temperature thresholds are named like their value.

The summer/winter threshold of a heating circuit, the central heating
threshold of the season switching and the summer/winter threshold of a room
controller's circuit hold the outdoor temperature up to which the circuit
heats: the "Heating limit outdoor temperature". The cooling threshold of a
circuit and the central one hold the outdoor temperature from which it cools:
the "Cooling start outdoor temperature". The cooling threshold of a circuit's
cooling settings (``cooling/outdoorThreshold``) is named like the other
cooling settings, "Cooling: outdoor temperature limit", so that it has a
name apart from the cooling threshold next to the heating limit
(``suWiCoolingThreshold``) on a circuit that reports both. Up to
0.9.3-beta.6 they were named as a command ("Stop heating at outdoor
temperature", "Start cooling at outdoor temperature"). Since 0.9.3-beta.8
the entity ID follows the name (X114): a new entity gets the entity ID of
the name now, in the language of Home Assistant, and an existing entity
whose entity ID Home Assistant gave to the earlier name gets it once at its
next start; an entity ID set in Home Assistant stays. The real setups run
through Home Assistant like tests/test_rrc_circuit.py (setup with the first
data read).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util import slugify

from custom_components.bosch_buderus_heating import (
    hc_controls_extra,
    i18n,
    number,
    rrc_contracts,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.control_presentation import (
    control_label,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.resource_catalog import resource_name
from custom_components.bosch_buderus_heating.state_twins import state_suffix
from tests.circuit_control_helpers import variant
from tests.helpers.rrc_cloud import RrcCloud, with_containers
from tests.test_entry import _entry
from tests.test_rrc_circuit import CircuitCloud, _setup, _teardown, plant

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def legacy_setup_path():
    """The entry of tests/test_rrc_circuit.py: set up without migration."""
    with patch(
        "custom_components.bosch_buderus_heating.async_migrate_entry",
        AsyncMock(return_value=True),
    ):
        yield


COMPONENT = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
HEATING = "heating"
COOLING = "cooling"
# The cooling threshold of the cooling settings of a circuit.
COOLING_SETTING = "cooling setting"
# Path -> which threshold it holds.
THRESHOLDS = {
    "/heatingCircuits/hc1/suWiThreshold": HEATING,
    "/heatingCircuits/hc1/cooling/outdoorThreshold": COOLING_SETTING,
    "/heatingCircuits/hc1/suWiCoolingThreshold": COOLING,
    "/system/seasonOptimizer/heatingThreshold": HEATING,
    "/system/seasonOptimizer/coolingThreshold": COOLING,
}
# Translation key of the number -> which threshold it holds.
KEYS = {
    "summer_winter_threshold": HEATING,
    "cooling_outdoor_threshold": COOLING_SETTING,
    "circuit_cooling_threshold": COOLING,
    "season_heating_threshold": HEATING,
    "season_cooling_threshold": COOLING,
    "rrc_summer_winter_threshold": HEATING,
}
# Per language: the name now, then the name of 0.9.3-beta.6 (an entity ID
# Home Assistant gave to it follows the name now, X114).
NAMES: dict[str, dict[str, tuple[str, str]]] = {
    "en": {
        HEATING: (
            "Heating limit outdoor temperature",
            "Stop heating at outdoor temperature",
        ),
        COOLING: (
            "Cooling start outdoor temperature",
            "Start cooling at outdoor temperature",
        ),
    },
    "de": {
        HEATING: ("Heizgrenze Außentemperatur", "Heizbetrieb bis Außentemperatur"),
        COOLING: ("Kühlbeginn Außentemperatur", "Kühlbetrieb ab Außentemperatur"),
    },
    "bg": {
        HEATING: (
            "Граница на отопление по външна температура",
            "Спиране на отоплението при външна температура",
        ),
        COOLING: (
            "Начало на охлаждането по външна температура",
            "Старт на охлаждането при външна температура",
        ),
    },
    "cs": {
        HEATING: (
            "Mez topení podle venkovní teploty",
            "Ukončit topení při venkovní teplotě",
        ),
        COOLING: (
            "Začátek chlazení podle venkovní teploty",
            "Zahájit chlazení při venkovní teplotě",
        ),
    },
    "da": {
        HEATING: (
            "Opvarmningsgrænse efter udetemperatur",
            "Stop opvarmning ved udetemperatur",
        ),
        COOLING: ("Kølestart efter udetemperatur", "Start køling ved udetemperatur"),
    },
    "el": {
        HEATING: (
            "Όριο θέρμανσης βάσει εξωτερικής θερμοκρασίας",
            "Διακοπή θέρμανσης σε εξωτερική θερμοκρασία",
        ),
        COOLING: (
            "Έναρξη ψύξης βάσει εξωτερικής θερμοκρασίας",
            "Έναρξη ψύξης σε εξωτερική θερμοκρασία",
        ),
    },
    "es": {
        HEATING: (
            "Límite de calefacción por temperatura exterior",
            "Detener calefacción a temperatura exterior",
        ),
        COOLING: (
            "Inicio de refrigeración por temperatura exterior",
            "Iniciar refrigeración a temperatura exterior",
        ),
    },
    "fi": {
        HEATING: (
            "Lämmitysraja ulkolämpötilan mukaan",
            "Lopeta lämmitys ulkolämpötilassa",
        ),
        COOLING: (
            "Jäähdytyksen aloitus ulkolämpötilan mukaan",
            "Aloita jäähdytys ulkolämpötilassa",
        ),
    },
    "fr": {
        HEATING: (
            "Limite de chauffage selon la température extérieure",
            "Arrêter le chauffage à la température extérieure",
        ),
        COOLING: (
            "Début du rafraîchissement selon la température extérieure",
            "Démarrer le rafraîchissement à la température extérieure",
        ),
    },
    "ga": {
        HEATING: (
            "Teorainn téimh de réir teochta lasmuigh",
            "Deireadh an téimh ag teocht lasmuigh",
        ),
        COOLING: (
            "Tús an fhuaraithe de réir teochta lasmuigh",
            "Tosú an fhuaraithe ag teocht lasmuigh",
        ),
    },
    "hr": {
        HEATING: (
            "Granica grijanja prema vanjskoj temperaturi",
            "Zaustavljanje grijanja pri vanjskoj temperaturi",
        ),
        COOLING: (
            "Početak hlađenja prema vanjskoj temperaturi",
            "Početak hlađenja pri vanjskoj temperaturi",
        ),
    },
    "it": {
        HEATING: (
            "Limite di riscaldamento in base alla temperatura esterna",
            "Interrompi il riscaldamento alla temperatura esterna",
        ),
        COOLING: (
            "Inizio raffrescamento in base alla temperatura esterna",
            "Avvia il raffrescamento alla temperatura esterna",
        ),
    },
    "nb": {
        HEATING: (
            "Oppvarmingsgrense etter utetemperatur",
            "Stopp oppvarming ved utetemperatur",
        ),
        COOLING: ("Kjølestart etter utetemperatur", "Start kjøling ved utetemperatur"),
    },
    "nl": {
        HEATING: (
            "Verwarmingsgrens op basis van buitentemperatuur",
            "Verwarmen stoppen bij buitentemperatuur",
        ),
        COOLING: (
            "Koelstart op basis van buitentemperatuur",
            "Koelen starten bij buitentemperatuur",
        ),
    },
    "pl": {
        HEATING: (
            "Granica grzania według temperatury zewnętrznej",
            "Zatrzymanie grzania przy temperaturze zewnętrznej",
        ),
        COOLING: (
            "Początek chłodzenia według temperatury zewnętrznej",
            "Start chłodzenia przy temperaturze zewnętrznej",
        ),
    },
    "pt": {
        HEATING: (
            "Limite de aquecimento conforme a temperatura exterior",
            "Parar aquecimento à temperatura exterior",
        ),
        COOLING: (
            "Início do arrefecimento conforme a temperatura exterior",
            "Iniciar arrefecimento à temperatura exterior",
        ),
    },
    "sk": {
        HEATING: (
            "Limit vykurovania podľa vonkajšej teploty",
            "Zastaviť vykurovanie pri vonkajšej teplote",
        ),
        COOLING: (
            "Začiatok chladenia podľa vonkajšej teploty",
            "Spustiť chladenie pri vonkajšej teplote",
        ),
    },
    "sl": {
        HEATING: (
            "Mejna vrednost ogrevanja glede na zunanjo temperaturo",
            "Konec ogrevanja pri zunanji temperaturi",
        ),
        COOLING: (
            "Začetek hlajenja glede na zunanjo temperaturo",
            "Začetek hlajenja pri zunanji temperaturi",
        ),
    },
    "sv": {
        HEATING: (
            "Värmegräns efter utomhustemperatur",
            "Stoppa värme vid utomhustemperatur",
        ),
        COOLING: (
            "Kylstart efter utomhustemperatur",
            "Starta kyla vid utomhustemperatur",
        ),
    },
}
# Per language: the name of the cooling threshold of a circuit's cooling
# settings, in the form of the other cooling settings ("Cooling: room
# setpoint"); its earlier name is the one of the other cooling thresholds.
COOLING_SETTING_NAMES: dict[str, str] = {
    "en": "Cooling: outdoor temperature limit",
    "de": "Kühlen: Außentemperaturgrenze",
    "bg": "Охлаждане: граница по външна температура",
    "cs": "Chlazení: mez venkovní teploty",
    "da": "Køling: udetemperaturgrænse",
    "el": "Ψύξη: όριο εξωτερικής θερμοκρασίας",
    "es": "Refrigeración: límite de temperatura exterior",
    "fi": "Jäähdytys: ulkolämpötilaraja",
    "fr": "Rafraîchissement : limite de température extérieure",
    "ga": "Fuarú: teorainn teochta lasmuigh",
    "hr": "Hlađenje: granica vanjske temperature",
    "it": "Raffrescamento: limite di temperatura esterna",
    "nb": "Kjøling: utetemperaturgrense",
    "nl": "Koelen: buitentemperatuurgrens",
    "pl": "Chłodzenie: granica temperatury zewnętrznej",
    "pt": "Arrefecimento: limite de temperatura exterior",
    "sk": "Chladenie: limit vonkajšej teploty",
    "sl": "Hlajenje: mejna zunanja temperatura",
    "sv": "Kyla: utomhustemperaturgräns",
}
for _language, _names in NAMES.items():
    _names[COOLING_SETTING] = (
        COOLING_SETTING_NAMES[_language],
        _names[COOLING][1],
    )
# The command words of the earlier names, where a language used a verb.
COMMANDS = {
    "en": r"^(?:Start|Stop)\b",
    "cs": r"^(?:Zahájit|Ukončit)\b",
    "da": r"^(?:Start|Stop)\b",
    "es": r"^(?:Iniciar|Detener)\b",
    "fi": r"^(?:Aloita|Lopeta)\b",
    "fr": r"^(?:Démarrer|Arrêter)\b",
    "it": r"^(?:Avvia|Interrompi)\b",
    "nb": r"^(?:Start|Stopp)\b",
    "nl": r"\b(?:starten|stoppen)\b",
    "pt": r"^(?:Iniciar|Parar)\b",
    "sk": r"^(?:Spustiť|Zastaviť)\b",
    "sv": r"^(?:Starta|Stoppa)\b",
}
_DASH = " \N{EN DASH} "


def test_every_language_is_listed() -> None:
    assert set(NAMES) == set(i18n.LANGUAGES) == set(COOLING_SETTING_NAMES)


@pytest.mark.parametrize("language", sorted(NAMES))
def test_the_thresholds_of_one_circuit_have_names_apart(language: str) -> None:
    """The heating limit and both cooling thresholds of one circuit, as
    readings and as controls, have three names (also as entity IDs of a
    new name)."""
    readings = {
        resource_name(path, language=language)
        for path in THRESHOLDS
        if path.startswith("/heatingCircuits/")
    }
    controls = {
        control_label(path, resource_name(path, language=language), language)
        for path in THRESHOLDS
        if path.startswith("/heatingCircuits/")
    }
    assert len(readings) == len(controls) == 3
    assert len({slugify(name) for name in readings}) == 3


@pytest.mark.parametrize("language", sorted(NAMES))
def test_a_threshold_is_named_like_its_value_in_every_language(language: str) -> None:
    """The names Home Assistant shows (built next to the code and in the data
    files), the names of the translation files, and a name of their own
    instead of the earlier command."""
    names = NAMES[language]
    for path, kind in THRESHOLDS.items():
        now, _earlier = names[kind]
        assert resource_name(path, language=language) == now, path
        assert control_label(path, "fallback", language) in {now, "fallback"}, path
    assert (
        control_label("/heatingCircuits/hc1/cooling/outdoorThreshold", "x", language)
        == (names[COOLING_SETTING][0])
    )
    assert (
        rrc_contracts.name("/heatingCircuits/hc2/suWiThreshold", language)
        == (names[HEATING][0])
    )
    files = [COMPONENT / "translations" / f"{language}.json"]
    if language == "en":
        files.append(COMPONENT / "strings.json")
    for file in files:
        numbers = json.loads(file.read_text(encoding="utf-8"))["entity"]["number"]
        for key, kind in KEYS.items():
            assert numbers[key]["name"] == names[kind][0], (file.name, key)
    for now, earlier in names.values():
        assert slugify(now) != slugify(earlier)
        if language in COMMANDS:
            assert re.search(COMMANDS[language], now, re.IGNORECASE) is None, now
            assert re.search(COMMANDS[language], earlier, re.IGNORECASE), earlier


def test_the_german_names_of_the_number_descriptions() -> None:
    """The German name each number description carries is the value name."""
    for path, kind in THRESHOLDS.items():
        identity = hc_controls_extra.number_identity(path)
        if identity is None:
            identity = number._number_identity(path)
        assert identity[1] == NAMES["de"][kind][0], path


def _float(path: str, value: float, low: float, high: float) -> dict[str, Any]:
    return {
        "id": path,
        "type": "floatValue",
        "value": value,
        "writeable": 1,
        "unitOfMeasure": "C",
        "minValue": low,
        "maxValue": high,
    }


CIRCUIT_COOLING = "/heatingCircuits/hc1/cooling/outdoorThreshold"
SUWI_COOLING = "/heatingCircuits/hc1/suWiCoolingThreshold"


BOTH_COOLING = "both"


def _circuit_plant(cooling: str = CIRCUIT_COOLING) -> dict[str, Any]:
    """A heat pump circuit with cooling (season-circuit V2) and the central
    thresholds of the season switching. Its cooling threshold is the one of
    the cooling settings (``cooling`` is ``CIRCUIT_COOLING``), the one next
    to the summer/winter threshold (``SUWI_COOLING``) or both
    (``BOTH_COOLING``)."""
    tree = dict(variant("icom/season-circuit.json", "V2"))
    items = [
        _float("/system/seasonOptimizer/heatingThreshold", 16.0, 10.0, 30.0),
        _float("/system/seasonOptimizer/coolingThreshold", 25.0, 15.0, 35.0),
    ]
    if cooling == SUWI_COOLING:
        del tree[CIRCUIT_COOLING]
    if cooling in {SUWI_COOLING, BOTH_COOLING}:
        items.append(_float(SUWI_COOLING, 24.0, 15.0, 35.0))
    for item in items:
        tree[item["id"]] = parse_resource(item)
    return with_containers(tree)


def _unique_id(path: str) -> str:
    return "gateway-one:" + path.strip("/").replace("/", ":")


def _value(name: str) -> str:
    return name.rsplit(_DASH, 1)[-1]


ICOM = Gateway("gateway-one", device_type="icom")


@pytest.mark.parametrize("cooling", [CIRCUIT_COOLING, SUWI_COOLING])
@pytest.mark.parametrize("language", ["en", "de", "cs", "hr", "fr"])
async def test_a_new_installation_gets_the_entity_ids_of_the_names_now(
    hass: HomeAssistant, language: str, cooling: str
) -> None:
    hass.config.language = language
    registry = er.async_get(hass)
    cloud = RrcCloud(_circuit_plant(cooling), forbidden=set(), missing_as_500=False)
    entry, _coordinator, _sleeps, stack, _clock = await _setup(
        hass, cloud, gateway=ICOM
    )
    other = SUWI_COOLING if cooling == CIRCUIT_COOLING else CIRCUIT_COOLING
    thresholds = {path: kind for path, kind in THRESHOLDS.items() if path != other}
    try:
        suffix = f" ({state_suffix(language)})"
        controls = readings = 0
        for path, kind in thresholds.items():
            now, earlier = NAMES[language][kind]
            control_id = registry.async_get_entity_id(
                "number", DOMAIN, _unique_id(path) + ":control"
            )
            assert control_id is not None, path
            control = registry.async_get(control_id)
            assert control is not None
            assert _value(control.original_name) == now, control.original_name
            assert control_id.endswith("_" + slugify(now)), control_id
            assert slugify(earlier) not in control_id
            controls += 1
            reading_id = registry.async_get_entity_id(
                "sensor", DOMAIN, _unique_id(path)
            )
            if reading_id is None:
                continue
            readings += 1
            reading = registry.async_get(reading_id)
            assert reading is not None
            assert reading.original_name == control.original_name + suffix
            assert reading_id.endswith("_" + slugify(now)), reading_id
        assert controls == len(thresholds) == 4
        assert readings
    finally:
        await _teardown(hass, entry, stack)


@pytest.mark.parametrize("language", ["en", "de", "fr", "sk"])
async def test_a_circuit_with_both_cooling_thresholds_names_them_apart(
    hass: HomeAssistant, language: str
) -> None:
    """A circuit that reports the cooling threshold of its cooling settings
    and the one next to its heating limit: two names, for the controls and
    for the readings, and two entity IDs of these names."""
    hass.config.language = language
    registry = er.async_get(hass)
    cloud = RrcCloud(
        _circuit_plant(BOTH_COOLING), forbidden=set(), missing_as_500=False
    )
    entry, _coordinator, _sleeps, stack, _clock = await _setup(
        hass, cloud, gateway=ICOM
    )
    try:
        shown: dict[str, list[str]] = {"number": [], "sensor": []}
        for path, kind in ((CIRCUIT_COOLING, COOLING_SETTING), (SUWI_COOLING, COOLING)):
            for domain, suffix in (("number", ":control"), ("sensor", "")):
                entity_id = registry.async_get_entity_id(
                    domain, DOMAIN, _unique_id(path) + suffix
                )
                assert entity_id is not None, (domain, path)
                item = registry.async_get(entity_id)
                assert item is not None
                name = item.original_name or ""
                if domain == "sensor":
                    name = name.removesuffix(f" ({state_suffix(language)})")
                assert _value(name) == NAMES[language][kind][0], name
                shown[domain].append(name)
                # The entity ID of its own name, without a number.
                assert entity_id.endswith("_" + slugify(NAMES[language][kind][0])), (
                    entity_id
                )
        for names in shown.values():
            assert len(names) == len(set(names)) == 2, names
    finally:
        await _teardown(hass, entry, stack)


ROOM_CONTROLLER_THRESHOLD = "/heatingCircuits/hc1/suWiThreshold"


@pytest.mark.parametrize("language", ["en", "de", "hr"])
async def test_the_threshold_of_a_room_controller_gets_the_entity_id_of_its_name(
    hass: HomeAssistant, language: str
) -> None:
    hass.config.language = language
    now, earlier = NAMES[language][HEATING]
    registry = er.async_get(hass)
    unique_id = _unique_id(ROOM_CONTROLLER_THRESHOLD)
    entry, _coordinator, _sleeps, stack, _clock = await _setup(
        hass, CircuitCloud(plant())
    )
    try:
        control_id = registry.async_get_entity_id(
            "number", DOMAIN, unique_id + ":control"
        )
        reading_id = registry.async_get_entity_id("sensor", DOMAIN, unique_id)
        assert control_id is not None and reading_id is not None
        control = registry.async_get(control_id)
        reading = registry.async_get(reading_id)
        assert control is not None and reading is not None
        assert control.translation_key == "rrc_summer_winter_threshold"
        assert _value(control.original_name) == now
        assert control_id.endswith("_" + slugify(now)), control_id
        assert reading_id.endswith("_" + slugify(now)), reading_id
        assert slugify(earlier) not in control_id + reading_id
        assert reading.original_name == (
            f"{control.original_name} ({state_suffix(language)})"
        )
    finally:
        await _teardown(hass, entry, stack)


async def test_an_existing_entity_gets_the_entity_id_of_the_name_now(
    hass: HomeAssistant,
) -> None:
    """An update (X114): an entity ID Home Assistant gave to the earlier name
    moves to the one of the name now, once at the start; an entity ID set in
    Home Assistant stays. Both show the new name."""
    from homeassistant.helpers import device_registry as dr

    hass.config.language = "en"
    registry = er.async_get(hass)
    entry = _entry(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, ICOM.gateway_id)},
        name="iCom",
    )
    path = "/heatingCircuits/hc1/cooling/outdoorThreshold"
    before = {
        ("number", _unique_id(path) + ":control"): (
            "HC 1: Start cooling at outdoor temperature",
            None,
        ),
        ("number", _unique_id(ROOM_CONTROLLER_THRESHOLD) + ":control"): (
            "HC 1: Stop heating at outdoor temperature",
            "number.my_heating_limit",
        ),
    }
    for (domain, unique_id), (name, own) in before.items():
        item = registry.async_get_or_create(
            domain,
            DOMAIN,
            unique_id,
            config_entry=entry,
            device_id=device.id,
            has_entity_name=True,
            object_id_base=name,
            original_name=name,
        )
        if own is not None:
            registry.async_update_entity(item.entity_id, new_entity_id=own)
    assert registry.async_get_entity_id(
        "number", DOMAIN, _unique_id(path) + ":control"
    ) == ("number.icom_hc_1_start_cooling_at_outdoor_temperature")
    with patch("tests.test_rrc_circuit._entry", return_value=entry):
        entry, _coordinator, _sleeps, stack, _clock = await _setup(
            hass,
            RrcCloud(_circuit_plant(), forbidden=set(), missing_as_500=False),
            gateway=ICOM,
        )
    await hass.async_block_till_done()
    try:
        prefix = slugify(dr.async_get(hass).async_get(device.id).name or "")
        for (domain, unique_id), (name, own) in before.items():
            entity_id = registry.async_get_entity_id(domain, DOMAIN, unique_id)
            shown = registry.async_get(entity_id or "")
            assert shown is not None
            kind = HEATING if "suWiThreshold" in unique_id else COOLING_SETTING
            assert _value(shown.original_name) == NAMES["en"][kind][0]
            assert shown.original_name != name
            assert entity_id == (
                own
                or f"number.{prefix}_heating_circuit_1_{slugify(NAMES['en'][kind][0])}"
            )
            # The entity runs under its entity ID of now.
            assert hass.states.get(entity_id) is not None
    finally:
        await _teardown(hass, entry, stack)
