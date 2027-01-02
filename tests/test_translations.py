"""Every language has the same texts, placeholders and links as English."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Iterator
from pathlib import Path

import pytest

from custom_components.bosch_buderus_heating import (
    cloud_auth_flow,
    connection_status,
    control_presentation,
    fault_texts,
    faults,
    heat_source_lists,
    i18n,
    local_only,
    name_translations,
    notifications,
    resource_catalog,
    rrc,
    rrc_contracts,
    rrc_device_entities,
    rrc_devices,
    sensor,
    water_softener,
)

PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
TRANSLATIONS = PACKAGE / "translations"
# What a work package added in German and English only; the other languages
# follow in one translation step at the end, which deletes these files.
PENDING = Path(__file__).parent / "translation_pending"
# W<n> and P<nn>: a work package (P<nn><letter>: its follow-up package, for
# example P16b); B8-P<nn>: a work package of 0.9.3-beta.8; M: the
# integration of the packages; OA-<name>: a package of the Open Web API plan
# (for example OA-R9, OA-2a).
PENDING_FILE = r"(?:W[0-9]|P[0-9]{2}[a-z]?|B8-P[0-9]{2}|M|OA-[0-9A-Z]+[a-z]?)\.json"
DIALOGS = ("controls", "holiday")
# A text of a dialog (`i18n/*.json`) still missing in the other languages is
# listed as `dialogs.<dialog>.<key>` among the pending keys.
_DIALOG_KEY = re.compile(r"dialogs\.(\w+)\.(\w+)")
_PLACEHOLDER = re.compile(r"\{[^{}]*\}")
_LINK = re.compile(r"\]\(([^)]*)\)")
_HTML = re.compile(r"</?[a-zA-Z][^>]*>")


def _flat(data: dict[str, object], prefix: str = "") -> Iterator[tuple[str, str]]:
    for key, value in data.items():
        if isinstance(value, dict):
            yield from _flat(value, f"{prefix}{key}.")
        else:
            assert isinstance(value, str), prefix + key
            yield prefix + key, value


# The German dialog texts link the German pages of the documentation
# (cloud_auth_flow.DOCS_LINKS); they count as the English links here,
# tests/test_sign_in_sketches.py checks them.
_GERMAN_LINKS = {
    cloud_auth_flow.docs_link(german): cloud_auth_flow.docs_link(english)
    for english, german in cloud_auth_flow.DOCS_LINKS.values()
}


def _as_english_links(text: str) -> str:
    for german, english in _GERMAN_LINKS.items():
        text = text.replace(german, english)
    return text


def _markup(text: str) -> tuple[list[str], list[str], list[str]]:
    return (
        sorted(_PLACEHOLDER.findall(text)),
        sorted(_LINK.findall(text)),
        sorted(_HTML.findall(text)),
    )


def _literal_pairs() -> Iterator[tuple[str, str]]:
    """German and English literals of every ``localize`` call in the package."""
    for path in PACKAGE.rglob("*.py"):
        if "i18n" in path.parts:
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
            if name != "localize" or len(node.args) != 3:
                continue
            german, english = node.args[1], node.args[2]
            if isinstance(german, ast.Constant) and isinstance(english, ast.Constant):
                yield german.value, english.value


def _local_only_definitions() -> Iterator[local_only.LocalOnlyDefinition]:
    seen: set[int] = set()
    pending: list[object] = list(vars(local_only).values())
    while pending:
        item = pending.pop()
        if isinstance(item, local_only.LocalOnlyDefinition):
            if id(item) not in seen:
                seen.add(id(item))
                yield item
                pending.append(item.alternate)
        elif isinstance(item, tuple | list):
            pending.extend(item)
        elif isinstance(item, dict):
            pending.extend(item.values())


def pending_translations() -> tuple[frozenset[str], frozenset[str]]:
    """The strings.json keys and built English texts still to translate."""
    keys: set[str] = set()
    texts: set[str] = set()
    for path in sorted(PENDING.glob("*.json")):
        data = json.loads(path.read_text("utf-8"))
        assert set(data) <= {"package", "keys", "texts"}, path.name
        keys.update(data.get("keys", ()))
        texts.update(data.get("texts", ()))
    return frozenset(keys), frozenset(texts)


def code_texts() -> dict[str, str]:
    """English source texts the integration builds itself, with their German."""
    pairs: list[tuple[str, str]] = list(_literal_pairs())
    catalog = resource_catalog
    for german, english in (
        (catalog._GERMAN_NAMES, catalog._ENGLISH_NAMES),
        (catalog._GERMAN_PATH_NAMES, catalog._ENGLISH_PATH_NAMES),
        (catalog._SUBKEY_NAMES, catalog._ENGLISH_SUBKEY_NAMES),
        (notifications._TEXT["de"], notifications._TEXT["en"]),
        (connection_status._TEXTS["de"], connection_status._TEXTS["en"]),
        (sensor._SOURCE_SUFFIX["de"], sensor._SOURCE_SUFFIX["en"]),
    ):
        assert set(german) == set(english)
        pairs.extend((german[key], english[key]) for key in english)
    pairs.extend(catalog._APP_PATH_NAMES.values())
    # P69: the readings an iCom gateway answers locally.
    pairs.extend(reading.names for reading in catalog.ICOM_LOCAL_READINGS)
    # G1: the named readings of a K30/K40 cloud.
    pairs.extend(reading.names for reading in catalog.CLOUD_NAMED_READINGS)
    pairs.extend(catalog._HEAT_PUMP_PATH_NAMES.values())
    pairs.extend(control_presentation._LABELS.values())
    pairs.extend(rrc_devices.TYPE_LABELS.values())
    pairs.extend(rrc_contracts.texts())
    pairs.append(rrc_devices.UNKNOWN_TYPE_LABEL)
    # GA96 (Q4): the counts of the lists of a heat source.
    pairs.extend((heat_source_lists.INFO_NAMES, heat_source_lists.DELAY_TIMER_NAMES))
    pairs.extend(
        entity.names
        for entity in (
            rrc_device_entities.RadioBatteryLowBinarySensor,
            rrc_device_entities.RadioSignalSensor,
        )
    )
    pairs.extend(
        (texts["de"], texts["en"])
        for table in (faults._KNOWN_SUMMARIES, faults._SEVERITY_LABELS)
        for texts in table.values()
    )
    pairs.extend(fault_texts.texts())
    pairs.extend(
        (item.name_de, item.name_en) for item in water_softener.SOFTENER_CAPABILITIES
    )
    pairs.extend(
        definition.names
        for definition in _local_only_definitions()
        if definition.key != "spec"
    )
    return {english: german for german, english in pairs}


def test_translation_files_have_the_source_keys_and_markup() -> None:
    source = dict(_flat(json.loads((PACKAGE / "strings.json").read_text("utf-8"))))
    files = {path.stem: path for path in TRANSLATIONS.glob("*.json")}
    # Every language with built texts also has Home Assistant translations;
    # a language may have only the latter and then builds English texts.
    assert {"en", "de"} <= set(i18n.LANGUAGES) <= set(files)
    english = json.loads(files["en"].read_text("utf-8"))
    assert english == json.loads((PACKAGE / "strings.json").read_text("utf-8"))
    pending, _ = pending_translations()
    for language, path in files.items():
        texts = dict(_flat(json.loads(path.read_text("utf-8"))))
        if language in i18n.SOURCE_LANGUAGES:
            assert list(texts) == list(source), language
        else:
            # A pending key may be missing; the order of the others holds.
            assert set(texts) <= set(source), language
            assert [key for key in texts if key not in pending] == [
                key for key in source if key not in pending
            ], language
        for key, text in texts.items():
            assert text.strip(), (language, key)
            if language == "de":
                text = _as_english_links(text)
            assert _markup(text) == _markup(source[key]), (language, key)


def _data_files() -> dict[str, dict[str, object]]:
    return {
        path.stem: json.loads(path.read_text("utf-8"))
        for path in sorted((PACKAGE / "i18n").glob("*.json"))
    }


def test_data_files_translate_every_built_text() -> None:
    source = code_texts()
    assert len(source) > 400
    data = _data_files()
    assert set(data) == set(i18n.LANGUAGES)
    assert set(i18n.CATALOGS) == set(data) - set(i18n.SOURCE_LANGUAGES)
    for language, content in data.items():
        if language in i18n.SOURCE_LANGUAGES:
            # Built German and English texts stay next to the code.
            assert set(content) == {"dialogs"}, language
            continue
        assert set(content) == {"dialogs", "texts"}, language
        catalog = content["texts"]
        assert isinstance(catalog, dict)
        _, pending = pending_translations()
        assert set(source) - pending <= set(catalog) <= set(source), language
        for english, text in catalog.items():
            assert text.strip(), (language, english)
            assert _markup(text) == _markup(english), (language, english)
    # German is kept next to the code; it must use the same placeholders.
    for english, german in source.items():
        assert _markup(german) == _markup(english), english


def _is_dialog_text(key: str) -> bool:
    """A pending dialog text that exists in English."""
    match = _DIALOG_KEY.fullmatch(key)
    if match is None:
        return False
    texts = i18n.dialog_config(match[1])["texts"]
    assert isinstance(texts, dict)
    return match[2] in texts.get("en", {})


def test_pending_translations_name_existing_texts() -> None:
    """W0: a pending entry names a real key or built text of its package's
    file, once."""
    source = dict(_flat(json.loads((PACKAGE / "strings.json").read_text("utf-8"))))
    built = code_texts()
    seen: set[str] = set()
    for path in sorted(PENDING.glob("*.json")):
        assert re.fullmatch(PENDING_FILE, path.name), path.name
        data = json.loads(path.read_text("utf-8"))
        assert data["package"] == path.stem
        for key in data.get("keys", ()):
            assert key in source or _is_dialog_text(key), (path.name, key)
            assert key not in seen, key
            seen.add(key)
        for text in data.get("texts", ()):
            assert text in built, (path.name, text)
            assert f"text:{text}" not in seen, text
            seen.add(f"text:{text}")


@pytest.mark.parametrize(
    ("name", "allowed"),
    [
        ("P01.json", True),
        ("P19.json", True),
        ("P16b.json", True),
        ("B8-P01.json", True),
        ("B8-P1.json", False),
        ("P16bb.json", False),
        ("P16B.json", False),
        ("W3.json", True),
        ("M.json", True),
        ("P1.json", False),
        ("P100.json", False),
        ("p01.json", False),
        ("P01.yaml", False),
        ("X01.json", False),
        ("OA-R9.json", True),
        ("OA-2a.json", True),
        ("OA-RESb.json", True),
        ("OA-.json", False),
        ("OA-r9.json", False),
        ("OA-R9ab.json", False),
        ("oa-R9.json", False),
    ],
)
def test_pending_files_are_named_after_their_package(name: str, allowed: bool) -> None:
    assert bool(re.fullmatch(PENDING_FILE, name)) is allowed


def test_pending_translations_are_missing_only_where_allowed() -> None:
    """The order check skips exactly the pending keys."""
    pending, _ = pending_translations()
    source = list(_flat(json.loads((PACKAGE / "strings.json").read_text("utf-8"))))
    assert {key for key in pending if not _DIALOG_KEY.fullmatch(key)} <= {
        key for key, _ in source
    }
    for path in TRANSLATIONS.glob("*.json"):
        if path.stem in i18n.SOURCE_LANGUAGES:
            continue
        texts = dict(_flat(json.loads(path.read_text("utf-8"))))
        missing = {key for key, _ in source} - set(texts)
        assert missing <= pending, (path.stem, sorted(missing - pending))


@pytest.mark.parametrize("name", DIALOGS)
def test_dialog_texts_have_the_same_keys_in_every_language(name: str) -> None:
    texts = i18n.dialog_config(name)["texts"]
    assert isinstance(texts, dict)
    assert list(texts) == sorted(i18n.LANGUAGES)
    pending, _ = pending_translations()
    for language, entries in texts.items():
        # A pending text may be missing; the order of the others holds.
        assert list(entries) == [
            key
            for key in texts["en"]
            if key in entries or f"dialogs.{name}.{key}" not in pending
        ], language
        for key, text in entries.items():
            assert text.strip(), (language, key)
            assert _markup(text) == _markup(texts["en"][key]), (language, key)
    # Every key the dialog script uses has a text.
    script = (PACKAGE / "www" / f"{name}-dialog.js").read_text("utf-8")
    used = set(re.findall(r'(?:_text|holidayText)\([^"]*"(\w+)"', script))
    assert used == set(texts["en"])


def test_code_has_no_branch_for_a_single_language() -> None:
    """A new language needs data files only, no code change."""
    others = {code.casefold() for code in i18n.LANGUAGES} - {"en", "de"}
    assert others
    for path in PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        # Codes are lower case; "Fr" is the abbreviation of Friday.
        literals = {
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        }
        if path == PACKAGE / "i18n" / "__init__.py":
            literals -= {"no", "nn", "nb"}  # the documented aliases
        assert not literals & others, path
    for name in DIALOGS:
        script = (PACKAGE / "www" / f"{name}-dialog.js").read_text("utf-8")
        assert not {code for code in others if f'"{code}"' in script}, name


def test_a_new_language_needs_only_its_data_file(tmp_path: Path) -> None:
    existing = sorted(
        path.stem
        for path in (PACKAGE / "i18n").glob("*.json")
        if path.stem not in i18n.SOURCE_LANGUAGES
    )
    for path in (PACKAGE / "i18n").glob("*.json"):
        (tmp_path / path.name).write_text(path.read_text("utf-8"), "utf-8")
    # A code no data file uses yet; "zz" is not assigned to any language.
    new = "zz"
    assert new not in i18n.LANGUAGES
    (tmp_path / f"{new}.json").write_text(
        json.dumps(
            {
                "dialogs": {"holiday": {"date": "Datum"}},
                "texts": {"Heat pump": "Warmtepomp"},
            }
        ),
        "utf-8",
    )
    catalogs = i18n.load_catalogs(tmp_path)
    assert catalogs.languages == (*i18n.SOURCE_LANGUAGES, *sorted({*existing, new}))
    assert set(catalogs.languages) == {*i18n.LANGUAGES, new}
    assert catalogs.texts[new]["Heat pump"] == "Warmtepomp"
    assert catalogs.dialogs[new]["holiday"]["date"] == "Datum"
    assert i18n.resolve_language(f"{new}-BE", catalogs.languages) == new
    # The installed languages are untouched by the new file.
    for code in existing:
        assert catalogs.texts[code] == i18n.CATALOGS[code], code


@pytest.mark.parametrize(
    ("tag", "languages", "code"),
    [
        ("pt-BR", ("en", "de", "pt-BR"), "pt-BR"),
        ("pt_br", ("en", "de", "pt-BR"), "pt-BR"),
        ("pt-BR", ("en", "de", "pt"), "pt"),
        ("pt-PT", ("en", "de", "pt-BR"), "en"),
        ("zh-hans", ("en", "de", "zh-Hans"), "zh-Hans"),
    ],
)
def test_regional_tags_find_the_closest_language(
    tag: str, languages: tuple[str, ...], code: str
) -> None:
    assert i18n.resolve_language(tag, languages) == code


@pytest.mark.parametrize(
    ("tag", "code"),
    [
        ("de", "de"),
        ("de-CH", "de"),
        ("DE", "de"),
        ("en-GB", "en"),
        ("sv", "sv"),
        ("sv_FI", "sv"),
        ("nb", "nb"),
        ("no", "nb"),
        ("nb-NO", "nb"),
        ("nn", "nb"),
        ("fi", "fi"),
        ("da", "da"),
        ("pt-BR", "pt"),
        ("pt-PT", "pt"),
        ("eo", "en"),
        ("", "en"),
        (None, "en"),
    ],
)
def test_language_code(tag: str | None, code: str) -> None:
    assert i18n.language_code(tag) == code


def test_localize_falls_back_to_english() -> None:
    assert i18n.localize("de-AT", "Wärmepumpe", "Heat pump") == "Wärmepumpe"
    assert i18n.localize("en", "Wärmepumpe", "Heat pump") == "Heat pump"
    assert i18n.localize("eo", "Wärmepumpe", "Heat pump") == "Heat pump"
    assert i18n.localize("sv", "Wärmepumpe", "Heat pump") == "Värmepump"
    assert i18n.localize("no", "Wärmepumpe", "Heat pump") == "Varmepumpe"
    assert i18n.localize("fi", "Wärmepumpe", "Heat pump") == "Lämpöpumppu"
    assert i18n.localize("da", "Wärmepumpe", "Heat pump") == "Varmepumpe"
    # A text without a translation yet stays English.
    assert i18n.localize("sv", "Neu", "Not in any catalog") == "Not in any catalog"
    assert i18n.localize_all("de", {"a": "ein"}, {"a": "on", "b": "off"}) == {
        "a": "ein",
        "b": "off",
    }
    assert i18n.localize_all("da", {"a": "ein"}, {"a": "on", "b": "off"}) == {
        "a": i18n.CATALOGS["da"]["on"],
        "b": i18n.CATALOGS["da"]["off"],
    }


# ------------------------------------------------ texts in a new language


@pytest.mark.parametrize(
    ("language", "path", "expected"),
    [
        (
            "sv",
            "/heatingCircuits/hc1/actualSupplyTemperature",
            "Framledningstemperatur",
        ),
        ("fi", "/heatingCircuits/hc1/actualSupplyTemperature", "Menolämpötila"),
        (
            "sv",
            "/zones/zone1/heating/temporaryRoomSetpoint",
            "Värme: Tillfälligt börvärde",
        ),
        ("eo", "/heatingCircuits/hc1/actualSupplyTemperature", "Supply temperature"),
    ],
)
def test_resource_names_follow_the_system_language(
    language: str, path: str, expected: str
) -> None:
    assert resource_catalog.resource_name(path, language=language) == expected


def test_group_and_control_names_in_a_new_language(hass) -> None:
    from custom_components.bosch_buderus_heating.control_presentation import (
        control_name,
    )
    from custom_components.bosch_buderus_heating.device import grouped_entity_name
    from custom_components.bosch_buderus_heating.pointt import Resource
    from tests.test_device import _coordinator

    mode = "/heatingCircuits/hc1/operationMode"
    hass.config.language = "sv-SE"
    coordinator = _coordinator(
        hass,
        resources=(
            Resource(mode, "auto", True),
            Resource("/heatSources/hs1/heatPumpType", "air_water", True),
            Resource("/heatSources/hs1/actualModulation", 40, True),
        ),
    )
    assert grouped_entity_name(coordinator, mode, "X") == "Värmekrets 1 \N{EN DASH} X"
    assert (
        grouped_entity_name(coordinator, "/system/brand", "X")
        == "Anläggning \N{EN DASH} X"
    )
    assert (
        grouped_entity_name(coordinator, "/heatSources/hs1/actualModulation", "X")
        == "Värmepump \N{EN DASH} X"
    )
    # P16e: the group is written out, as for every other entity.
    assert control_name(coordinator, mode, "X") == "Värmekrets 1 \N{EN DASH} Driftläge"
    hass.config.language = "fi"
    assert (
        control_name(coordinator, mode, "X") == "Lämmityspiiri 1 \N{EN DASH} Käyttötila"
    )
    hass.config.language = "de"
    assert control_name(coordinator, mode, "X") == "Heizkreis 1 \N{EN DASH} Betriebsart"


@pytest.mark.parametrize(
    "language,expected",
    [
        (
            "cs",
            (
                "Topný okruh 1 \N{EN DASH} Provozní režim",
                "Topný okruh 1 \N{EN DASH} Limit výstupní teploty",
                "Teplá voda 1 \N{EN DASH} Provozní režim",
                "Tepelné čerpadlo \N{EN DASH} Provozní režim přídavného topení",
            ),
        ),
        (
            "sk",
            (
                "Vykurovací okruh 1 \N{EN DASH} Prevádzkový režim",
                "Vykurovací okruh 1 \N{EN DASH} Limit výstupnej teploty",
                "Teplá voda 1 \N{EN DASH} Prevádzkový režim",
                "Tepelné čerpadlo \N{EN DASH} Prevádzkový režim prídavného ohrevu",
            ),
        ),
    ],
)
def test_reviewed_languages_write_the_group_out(hass, language, expected) -> None:
    from custom_components.bosch_buderus_heating.control_presentation import (
        control_name,
    )
    from custom_components.bosch_buderus_heating.pointt import Resource
    from tests.test_device import _coordinator

    paths = (
        "/heatingCircuits/hc1/operationMode",
        "/heatingCircuits/hc1/maxFlowTemp",
        "/dhwCircuits/dhw1/operationMode",
        "/heatSources/additionalHeater/operationMode",
    )
    hass.config.language = language
    coordinator = _coordinator(
        hass,
        resources=(
            *(Resource(path, "auto", True) for path in paths),
            Resource("/heatSources/hs1/heatPumpType", "air_water", True),
        ),
    )
    assert tuple(control_name(coordinator, path, "X") for path in paths) == expected


# The German and English names as they were before the data files existed.
_RRC_NAMES = {
    "temperatureActual": ("Raumtemperatur", "Room temperature"),
    "temperatureHeatingSetpoint": ("Aktiver Heizsollwert", "Active heating setpoint"),
    "manualTemperatureHeating": ("Manueller Heizsollwert", "Manual heating setpoint"),
    "clockOverride/temperatureHeating": (
        "Vorübergehender Heizsollwert",
        "Temporary heating setpoint",
    ),
    "userMode": ("Heizungsbetriebsart", "Heating mode"),
    "clockProgram": ("Gewähltes Zeitprogramm", "Selected heating schedule"),
}


@pytest.mark.parametrize("field", sorted(_RRC_NAMES))
def test_rrc_zone_names_in_every_language(field: str) -> None:
    """A zone control is named like its reading (also its entity ID)."""
    path = f"/zones/zn2/{field}"
    german, english = _RRC_NAMES[field]
    names = {
        language: rrc.name(path, language)
        for language in ("de", "DE-ch", "en", "en-GB", "eo", *i18n.CATALOGS)
    }
    assert names["de"] == names["DE-ch"] == german
    assert names["en"] == names["en-GB"] == names["eo"] == english
    # 0.9.2: whole texts from the translation files.
    parts = name_translations.NAMES
    key = next(key for key, text in parts["en"].items() if text == english)
    assert parts["de"][key] == german
    for language in i18n.CATALOGS:
        assert names[language] == parts[language][key]
        assert names[language] not in {german, english}, language
    assert rrc.name("/zones/znx/userMode", "sv") is None


def test_local_only_names_in_a_new_language() -> None:
    path = "/heatSources/externalInputs/input2/state"
    definition = local_only.definition_for(path)
    assert definition is not None
    assert local_only.entity_name(definition, path, "de") == "Externer Eingang 2"
    assert local_only.entity_name(definition, path, "fi") == "Ulkoinen tulo 2"
    assert local_only.entity_name(definition, path, "eo") == "External input 2"


def test_documented_local_readings_are_named_by_the_shared_catalog() -> None:
    path = "/zones/zone1/heating/temporaryRoomSetpoint"
    definition = local_only.LocalOnlyDefinition(
        re.compile(re.escape(path)), "spec", local_only.GENERIC, False, ("", "")
    )
    # A composed name is translated part by part, not looked up as a whole.
    assert local_only.entity_name(definition, path, "sv") == (
        "Värme: Tillfälligt börvärde"
    )


def test_fault_texts_in_a_new_language() -> None:
    fault = faults.ActiveFault.__new__(faults.ActiveFault)
    object.__setattr__(fault, "code", "4711")
    object.__setattr__(fault, "subcode", None)
    object.__setattr__(fault, "severity", faults.FaultSeverity.UNKNOWN)
    object.__setattr__(fault, "class_unknown", False)
    object.__setattr__(fault, "family", None)
    unknown = i18n.CATALOGS["da"]["Unknown fault (code {code})"]
    assert faults.fault_summary(fault, "da") == unknown.format(code="4711")
    object.__setattr__(fault, "severity", faults.FaultSeverity.MAINTENANCE)
    maintenance = i18n.CATALOGS["da"]["Maintenance message (code {code})"]
    assert faults.fault_summary(fault, "da") == maintenance.format(code="4711")
    assert (
        faults.fault_severity_label(faults.FaultSeverity.WARNING, "nb")
        == (i18n.CATALOGS["nb"]["Warning"])
    )
    assert (
        faults.no_active_faults_label("sv") == i18n.CATALOGS["sv"]["No active faults"]
    )


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("de", "03.10.2026"),
        ("fi", "03.10.2026"),
        ("sv", "2026-10-03"),
        ("en", "2026-10-03"),
    ],
)
async def test_notification_dates_follow_the_language(
    hass, language: str, expected: str
) -> None:
    from datetime import UTC, datetime

    await hass.config.async_set_time_zone("UTC")
    when = datetime(2026, 10, 3, 12, tzinfo=UTC)
    text = notifications.FaultNotifications._time(None, when, language)  # type: ignore[arg-type]
    assert text.startswith(expected + " 12:00:00")


def test_the_flow_title_formats_for_every_flow_in_every_language() -> None:
    """A renewed sign-in gets ``name`` from Home Assistant (the entry title),
    a discovered gateway gets ``name`` from the integration; no flow title
    may need any other placeholder (a missing one breaks its formatting)."""
    import json as _json
    import string
    from pathlib import Path as _Path

    component = (
        _Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
    )
    files = [component / "strings.json", *sorted(component.glob("translations/*.json"))]
    assert len(files) == 20
    for path in files:
        title = _json.loads(path.read_text(encoding="utf-8"))["config"]["flow_title"]
        fields = {field for _, field, _, _ in string.Formatter().parse(title) if field}
        assert fields <= {"name"}, path.name
        for placeholders in ({"name": "Buderus Home Comfort"}, {"name": "192.0.2.1"}):
            title.format(**placeholders)


# The actions whose writes are expected but untested on a real installation.
UNTESTED_ACTIONS = (
    "set_gateway_clock",
    "set_can_bus_holiday",
    "start_room_boost",
    "create_room_zone",
    "delete_room_zone",
    "remove_room_device",
)


def test_untested_actions_say_so_in_every_language() -> None:
    """Each of them ends with the same sentence in one language (the one of
    the gateway clock), also in the action editor."""
    for path in [PACKAGE / "strings.json", *sorted(TRANSLATIONS.glob("*.json"))]:
        services = json.loads(path.read_text("utf-8"))["services"]
        clock = services["set_gateway_clock"]["description"]
        sentence = clock[clock.rstrip(".").rfind(". ") + 2 :]
        assert len(sentence) > 20, path.name
        for action in UNTESTED_ACTIONS:
            assert services[action]["description"].endswith(sentence), (
                path.name,
                action,
            )


def test_the_changed_certificate_shows_its_menu_path_in_bold() -> None:
    """The repair names the menu to open in bold in every language."""
    for path in [PACKAGE / "strings.json", *sorted(TRANSLATIONS.glob("*.json"))]:
        issues = json.loads(path.read_text("utf-8"))["issues"]
        text = issues["local_certificate_changed"]["description"]
        assert re.search(r"\*\*[^*]+ → [^*]+\*\*", text), path.name
