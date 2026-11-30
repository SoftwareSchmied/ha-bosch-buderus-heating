"""P04b: names that a gateway or the cloud reports are compared word by word.

The helper splits a name at every character that is not a letter or a digit;
case and word order do not matter, but every word must be there, each as
often. The model table, the module lists and the device type checks use it.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import heat_generator
from custom_components.bosch_buderus_heating.aircon import (
    MIDEA_GATEWAY_CONNECTOR_MODEL,
    is_aircon_gateway,
    system_type,
)
from custom_components.bosch_buderus_heating.config_flow import _gateway_label
from custom_components.bosch_buderus_heating.faults import FaultFamily, fault_family
from custom_components.bosch_buderus_heating.heat_generator import (
    ModuleRow,
    diagnostics,
    interpret,
    interpret_row,
    parse_table,
    rows_from_cloud,
    with_places,
)
from custom_components.bosch_buderus_heating.icom_profile import is_icom_device_type
from custom_components.bosch_buderus_heating.name_match import (
    keyed,
    lookup,
    module_key,
    name_key,
    same_as_any,
    same_name,
    tokens,
)
from custom_components.bosch_buderus_heating.outdoor_unit_software import from_cloud
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.program_names import k30_k40_gateway
from custom_components.bosch_buderus_heating.rrc import (
    is_product_type,
    profile_evidence,
)
from custom_components.bosch_buderus_heating.wallbox import is_wallbox
from custom_components.bosch_buderus_heating.water_softener import is_water_softener
from tests.test_cov_core_outdoor_unit import _added
from tests.test_heat_generator import NOW, coordinator_for, set_cloud, shown

# ------------------------------------------------------------------ helper


def test_a_name_is_split_at_every_character_that_is_no_letter_or_digit() -> None:
    assert tokens("Logatherm WLW MB-5 AR") == ("logatherm", "wlw", "mb", "5", "ar")
    assert tokens("XCU_SRH") == ("xcu", "srh")
    assert tokens(" CS8800i AW 13 O-T (B) ") == ("cs8800i", "aw", "13", "o", "t", "b")
    assert tokens("WLW176i-12.TP70") == ("wlw176i", "12", "tp70")
    # Letters outside A-Z separate words as well.
    assert tokens("W\xe4rme Pumpe") == ("w", "rme", "pumpe")
    for nothing in (None, 5, "", " - . _ ", "\xe4\xf6\xfc"):
        assert tokens(nothing) == ()


@pytest.mark.parametrize(
    "spelling",
    [
        "WLW-5 MB AR",
        "WLW 5 MB AR",
        "WLW.5.MB.AR",
        "WLW_5_MB_AR",
        "wlw-5 mb ar",
        "WLW MB-5 AR",
        "AR MB 5 WLW",
        "  WLW--5   MB  AR  ",
    ],
)
def test_spellings_of_the_same_name_are_the_same(spelling: str) -> None:
    assert same_name(spelling, "WLW-5 MB AR")
    assert same_name("WLW-5 MB AR", spelling)


@pytest.mark.parametrize(
    ("reported", "known"),
    [
        # Another number is another product.
        ("WLW MB-7 AR", "WLW-5 MB AR"),
        ("WLW-50 MB AR", "WLW-5 MB AR"),
        # Part of a name is not enough, and nothing may be left over.
        ("WLW MB AR", "WLW-5 MB AR"),
        ("WLW-5 MB AR extra", "WLW-5 MB AR"),
        ("WLW-5", "WLW-5 MB AR"),
        # Every word as often as in the known name.
        ("AW 5 5 OR", "AW 5 OR"),
        ("AW 5 OR", "AW 5 5 OR"),
        # Words are not glued together or cut apart.
        ("CS5800iAW 12 E", "CS5800i AW 12 E"),
        ("XCU SRH2", "XCU_SRH"),
        # A name without any letter or digit never matches.
        ("---", "///"),
        ("", ""),
        (None, None),
        (None, "WLW-5 MB AR"),
        (5, "5"),
    ],
)
def test_different_names_are_not_the_same(reported: object, known: object) -> None:
    assert not same_name(reported, known)


def test_an_optional_prefix_may_stand_in_front_or_be_left_out() -> None:
    known = "WLW-5 MB AR"
    assert same_name("Logatherm WLW MB-5 AR", known, optional_prefix="Logatherm")
    assert same_name("LOGATHERM wlw-5-mb-ar", known, optional_prefix="Logatherm")
    assert same_name("WLW-5 MB AR", known, optional_prefix="Logatherm")
    # Only where the table names it, and only that word.
    assert not same_name("Logatherm WLW-5 MB AR", known)
    assert not same_name("Compress WLW-5 MB AR", known, optional_prefix="Logatherm")
    assert not same_name(
        "Logatherm Logatherm WLW-5 MB AR", known, optional_prefix="Logatherm"
    )
    assert not same_name("Logatherm", known, optional_prefix="Logatherm")


def test_a_name_table_is_looked_up_in_any_spelling() -> None:
    table = keyed({"k40rf": "k40", "mx300": "k30"})
    assert lookup(table, "K40RF") == "k40"
    assert lookup(table, " mx300 ") == "k30"
    assert lookup(table, "K40") is None
    assert lookup(table, None) is None
    assert lookup(table, "--") is None
    with pytest.raises(ValueError, match="invalid_name_table"):
        keyed({"K40RF": 1, "k40rf": 2})
    with pytest.raises(ValueError, match="invalid_name_table"):
        keyed({"--": 1})
    assert same_as_any("ComModule2", ("commodule", "commodule2"))
    assert not same_as_any("commodule3", ("commodule", "commodule2"))


def test_a_module_key_keeps_names_without_letters_apart() -> None:
    assert module_key("WLW-10 MB AR") == module_key("wlw 10 mb ar")
    alpha, beta = "\N{GREEK SMALL LETTER ALPHA}", "\N{GREEK SMALL LETTER BETA}"
    assert module_key(alpha) != module_key(beta)
    assert module_key(None) is None
    assert name_key("b a") == ("a", "b")


# ---------------------------------------------------------- the model table


def _table(*entries: dict[str, object]) -> heat_generator.ModelTable:
    return parse_table(
        {
            "schema": 1,
            "table_version": 1,
            "constructions": ["monobloc"],
            "brand_families": ["bosch_group"],
            "documented_sources": ["example.com"],
            "entries": [
                {"evidence": {"kind": "observed", "note": "test"}, **item}
                for item in entries
            ],
        }
    )


def test_a_table_entry_names_one_or_several_products_and_an_optional_prefix() -> None:
    table = _table(
        {
            "match": {
                "product_name": ["Unit 4 S", "Unit 6 S"],
                "optional_prefix": "Line",
            },
            "family": "unit",
            "examples": [{"product_name": "Line Unit 4 S"}],
        },
        {
            "match": {"hardware_type": "OUT_DOOR"},
            "role": "outdoor_unit",
            "examples": [{"product_name": "X", "hardware_type": "out-door"}],
        },
    )
    assert interpret_row(ModuleRow("unit-6-s", None), table).family == "unit"
    assert interpret_row(ModuleRow("LINE UNIT 4.S", None), table).known is True
    assert interpret_row(ModuleRow("Unit 5 S", None), table).known is False
    assert interpret_row(ModuleRow("X", "Out Door"), table).role == "outdoor_unit"
    assert interpret_row(ModuleRow("X", "OUT_DOOR_2"), table).role == "other"


@pytest.mark.parametrize(
    "match",
    [
        {"optional_prefix": "Line"},
        {"hardware_type": "HW", "optional_prefix": "Line"},
        {"product_name": "Unit", "optional_prefix": ""},
        {"product_name": "Unit", "optional_prefix": "--"},
        {"product_name": "Unit", "optional_prefix": 5},
        {"product_name": []},
        {"product_name": ["Unit", 5]},
        {"product_name": ["Unit", " padded "]},
        {"product_name": "--"},
        {"hardware_type": "__"},
    ],
)
def test_a_faulty_match_rejects_the_table(match: dict[str, object]) -> None:
    with pytest.raises(ValueError, match="invalid_match"):
        _table(
            {
                "match": match,
                "family": "unit",
                "examples": [{"product_name": "Unit", "hardware_type": "HW"}],
            }
        )


def test_the_shipped_table_holds_names_not_patterns() -> None:
    for entry in heat_generator.TABLE.entries:
        for name in entry.product_names or ():
            assert not set(name) & set("?|[]{}*+^$"), name


def test_the_own_installation_keeps_its_meaning() -> None:
    indoor = interpret_row(ModuleRow("Logatherm WLW176i-12 TP70", "XCU_THH"))
    outdoor = interpret_row(ModuleRow("WLW-10 MB AR", "XCU_SRH"))
    assert (indoor.role, indoor.family, indoor.construction, indoor.power_kw) == (
        "heat_source",
        "wlw176i",
        "monobloc",
        None,
    )
    assert (outdoor.role, outdoor.family, outdoor.power_kw, outdoor.known) == (
        "outdoor_unit",
        "wlw_mb_ar",
        10,
        True,
    )


# -------------------------------------- an outdoor unit without hardware type

# A hybrid system on a K30 gateway (anonymised: no serial numbers or other
# identifiers): the outdoor unit reports its product name in another
# spelling and no hardware type, at the place of the hybrid manager.
HYBRID_K30 = (
    {"Id": "195", "Tok": "8", "Ver": "05.06", "ModuleHwIdentStr": "ACU-MH"},
    {"Id": "4", "Tok": "16", "Ver": "49.04", "ModuleHwIdentStr": "HMI800.3"},
    {"Id": "252", "Tok": "72", "Ver": "16.00.01", "ModuleHwIdentStr": "MX300"},
    {"Id": "248", "Tok": "83", "Ver": "06.06", "ModuleHwIdentStr": "HM200.2"},
    {
        "Id": "65281",
        "Tok": "83",
        "Ver": "9.15.0-0662c9b8",
        "ProductName": "Logatherm WLW MB-5 AR",
        "SwIdenStr": "com.example:outdoor",
    },
)


def test_the_outdoor_unit_is_recognised_by_its_product_name() -> None:
    generators = interpret(rows_from_cloud(HYBRID_K30), "cloud")
    assert generators is not None
    (unit,) = generators.generators
    assert unit.attribute() == {
        "role": "outdoor_unit",
        "product_name": "Logatherm WLW MB-5 AR",
        "hardware_type": None,
        "family": "wlw_mb_ar",
        "construction": "monobloc",
        "power_kw": 5,
    }
    assert generators.outdoor_unit == "Logatherm WLW MB-5 AR"
    report = diagnostics(generators, None)
    assert report["known"] is True
    assert report["unmapped_modules"] == []


def test_the_outdoor_unit_reports_its_software_version() -> None:
    units = from_cloud(HYBRID_K30)
    assert units is not None
    assert units.state == "9.15.0-0662c9b8"
    assert units.attributes() == {
        "product_name": "Logatherm WLW MB-5 AR",
        "hardware_type": None,
        "source": "cloud",
    }


async def test_the_outdoor_unit_software_sensor_is_created_and_follows_it(
    hass: HomeAssistant,
) -> None:
    coordinator = coordinator_for(hass, HYBRID_K30, device_type="MX300")
    entity = await _added(hass, coordinator)
    assert shown(hass, entity).state == "9.15.0-0662c9b8"
    newer = [*HYBRID_K30[:4], {**HYBRID_K30[4], "Ver": "9.16.0-1a2b3c4d"}]
    set_cloud(coordinator, newer, NOW + timedelta(hours=1))
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert shown(hass, entity).state == "9.16.0-1a2b3c4d"
    await coordinator.async_shutdown()


def test_a_name_with_another_power_class_stays_unmapped() -> None:
    rows = rows_from_cloud([{**HYBRID_K30[4], "ProductName": "Logatherm WLW MB-6 AR"}])
    generators = interpret(rows, "cloud")
    assert generators is not None
    assert generators.primary.role == "other"
    assert diagnostics(generators, None)["unmapped_modules"] == [
        {
            "role": "other",
            "product_name": "Logatherm WLW MB-6 AR",
            "hardware_type": None,
        }
    ]
    assert from_cloud([{**HYBRID_K30[4], "ProductName": "WLW MB AR"}]) is None


# ------------------------------------------------------ the module lists


def test_two_sources_with_other_spellings_name_the_same_modules() -> None:
    cloud = interpret(
        (ModuleRow("WLW-10 MB AR", "XCU_SRH"), ModuleRow("Boiler 2", None)),
        "cloud",
        observed_at=NOW,
    )
    local = interpret(
        (ModuleRow("boiler-2", None), ModuleRow("wlw 10 mb ar", "xcu-srh")),
        "local",
        observed_at=NOW + timedelta(seconds=1),
    )
    other = interpret((ModuleRow("WLW-12 MB AR", "XCU_SRH"),), "local")
    assert cloud is not None and local is not None and other is not None
    assert cloud.same_modules(local)
    assert not cloud.same_modules(other)
    assert heat_generator.choose(cloud, local, None) == (local, False)


class _Component:
    def __init__(self, type_id: int, tok: int, product_name: str) -> None:
        self.type_id = type_id
        self.tok = tok
        self.product_name = product_name
        self.hardware_type = None


def test_a_kept_module_finds_its_place_in_another_spelling() -> None:
    shown_list = interpret((ModuleRow("Logatherm WLW MB-5 AR", None),), "cloud")
    placed = with_places(shown_list, [_Component(65281, 83, "logatherm wlw-mb-5-ar")])
    assert placed is not None
    assert (placed.rows[0].type_id, placed.rows[0].tok) == (65281, 83)
    other = _Component(1, 8, "WLW MB AR")
    assert with_places(shown_list, [other]) == shown_list


# ------------------------------------------------------------ device types


def test_device_types_are_recognised_in_any_spelling() -> None:
    assert is_icom_device_type(" ICOM ")
    assert not is_icom_device_type("icom2")
    assert profile_evidence("RRC2", {}) == ("device_type",)
    assert profile_evidence("rrc", {}) == ()
    assert is_product_type("rrc_2.0")
    assert is_product_type("RRC 2 0")
    assert not is_product_type("RRC 2.1")
    assert fault_family(Gateway("g", device_type="RAC")) is FaultFamily.AIR_CONDITIONER
    assert fault_family(Gateway("g", device_type="WDDW2")) is FaultFamily.WATER_HEATER
    assert fault_family(Gateway("g", device_type="Rrc2")) is FaultFamily.ROOM_CONTROLLER
    assert fault_family(Gateway("g", device_type="iCom")) is FaultFamily.ICOM
    assert fault_family(Gateway("g", device_type=None)) is FaultFamily.HOMECOM
    assert fault_family(None) is FaultFamily.HOMECOM
    assert is_aircon_gateway(Gateway("g", device_type="Rac"))
    assert not is_aircon_gateway(Gateway("g", device_type="rac2"))
    assert is_wallbox(Gateway("g", device_type="ComModule2"))
    assert not is_wallbox(Gateway("g", device_type=None))
    assert is_water_softener(Gateway("g", device_type="WaterSoftener"), {})
    assert not is_water_softener(Gateway("g", device_type="Water_Softener"), {})
    assert k30_k40_gateway("K40RF")
    assert k30_k40_gateway(" mx300 ")
    assert not k30_k40_gateway("K50")
    assert not k30_k40_gateway(None)
    assert _gateway_label(Gateway("gw-0001", device_type="RRC2")) == (
        "Room controller (\N{HORIZONTAL ELLIPSIS}0001)"
    )


def test_the_air_conditioner_connector_model_in_another_spelling() -> None:
    assert MIDEA_GATEWAY_CONNECTOR_MODEL == "rac-midea-gatewayconnector"
    assert system_type("Midea", "RAC_Midea_GatewayConnector") == (
        "midea_gateway_connector"
    )
    assert system_type("Midea", "rac-midea") == "midea"
    assert system_type("Midea", None) == "midea"
