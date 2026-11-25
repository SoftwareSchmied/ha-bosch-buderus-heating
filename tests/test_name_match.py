"""P04b: names that a gateway or the cloud reports are compared word by word.

The helper splits a name at every character that is not a letter or a digit;
case and word order do not matter, but every word must be there, each as
often. The model table, the module lists and the device type checks use it.
"""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating.name_match import (
    keyed,
    lookup,
    module_key,
    name_key,
    same_as_any,
    same_name,
    tokens,
)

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
