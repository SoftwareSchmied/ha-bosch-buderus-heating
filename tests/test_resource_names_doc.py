"""Every resource path with a name of its own is in the table of
``docs/resource-names-and-languages.md``, with its German and English name.

A named resource path is a key of the path tables of
``resource_catalog``, which give one path (and nothing else) its name:
``_APP_PATH_NAMES`` (names that depend on the parent resource),
``_GERMAN_PATH_NAMES``/``_ENGLISH_PATH_NAMES`` (whole paths),
``_HEAT_PUMP_PATH_NAMES`` (the name in a plant with a heat pump, next to
the other name of the path), ``_FURTHER_PROGRAM_NAMES`` (weekly programs)
and ``_HOLIDAY_SLOT_NAMES`` (the fields of a holiday slot of the older
format). The names by the last word of a path (``_GERMAN_NAMES``,
``_ENGLISH_NAMES``) and of the parts of a value (``_SUBKEY_NAMES``) name
words, not paths, and are not in the table.

The table writes the paths like the tables: ``*`` for exactly one circuit,
zone or ventilation ID, and ``hm*`` for one holiday slot, whose number is
``N`` in the name.
"""

from __future__ import annotations

import re
from pathlib import Path

from custom_components.bosch_buderus_heating import resource_catalog as catalog
from custom_components.bosch_buderus_heating.name_translations import name_part

DOC = Path(__file__).parents[1] / "docs" / "resource-names-and-languages.md"
_ROW = re.compile(r"^\| `(/[^`]+)` \| (.+?) \| (.+?) \|$")
HOLIDAY_SLOT = "/system/holidayModes/hm*/"


def named_paths() -> dict[str, tuple[list[str], list[str]]]:
    """Each named resource path with its German and English names."""
    names: dict[str, tuple[list[str], list[str]]] = {}

    def add(path: str, german: str, english: str) -> None:
        germans, englishes = names.setdefault(path, ([], []))
        germans.append(german)
        englishes.append(english)

    for path, (german, english) in catalog._APP_PATH_NAMES.items():
        add(path, german, english)
    assert set(catalog._GERMAN_PATH_NAMES) == set(catalog._ENGLISH_PATH_NAMES)
    for path, english in catalog._ENGLISH_PATH_NAMES.items():
        add(path, catalog._GERMAN_PATH_NAMES[path], english)
    for path, (german, english) in catalog._HEAT_PUMP_PATH_NAMES.items():
        add(path, german, english)
    # P69: the readings an iCom gateway answers locally ("hs*" for one heat
    # source).
    for reading in catalog.ICOM_LOCAL_READINGS:
        add(reading.template, *reading.names)
    # G1: the named readings of a K30/K40 cloud.
    for reading in catalog.CLOUD_NAMED_READINGS:
        add(reading.template, *reading.names)
    for path, key in catalog._FURTHER_PROGRAM_NAMES.items():
        add(path, name_part("de", key), name_part("en", key))
    for field, key in catalog._HOLIDAY_SLOT_NAMES.items():
        add(
            HOLIDAY_SLOT + field,
            name_part("de", key, number="N"),
            name_part("en", key, number="N"),
        )
    return names


def documented() -> dict[str, tuple[str, str]]:
    """The rows of the table: path -> German and English cell."""
    rows: dict[str, tuple[str, str]] = {}
    for line in DOC.read_text(encoding="utf-8").splitlines():
        if (match := _ROW.match(line)) is None:
            continue
        path, german, english = match.groups()
        assert path not in rows, f"{path} twice"
        rows[path] = (german, english)
    return rows


def test_every_named_path_is_in_the_table() -> None:
    missing = sorted(set(named_paths()) - set(documented()))
    assert missing == []


def test_the_table_has_no_path_without_a_name() -> None:
    assert sorted(set(documented()) - set(named_paths())) == []


def test_the_table_has_the_names_of_the_code() -> None:
    """One name: the cell is that name. A path with a second name in a plant
    with a heat pump: the cell holds both."""
    rows = documented()
    wrong = []
    for path, (germans, englishes) in named_paths().items():
        if path not in rows:
            continue
        for cell, expected in zip(rows[path], (germans, englishes), strict=True):
            if len(expected) == 1:
                ok = cell == expected[0]
            else:
                ok = all(name in cell for name in expected)
            if not ok:
                wrong.append((path, cell, expected))
    assert wrong == []


def test_the_table_reads_the_rows_of_the_document() -> None:
    """The rows are found at all (a changed table layout would leave the
    tests above with nothing to check)."""
    rows = documented()
    assert len(rows) >= len(catalog._APP_PATH_NAMES)
    assert rows["/system/energyTariff/gas"] == ("Gaspreis", "Gas price")
