"""OA-D-10: the constellation matrix and the access vocabulary of
access_matrix.py as data, without Home Assistant.

The expected matrix is written out by hand from the constellation matrix of
the plan (4.1), not derived from the module.
"""

from __future__ import annotations

import ast
import dataclasses
from pathlib import Path

import pytest

from custom_components.bosch_buderus_heating import access_matrix
from custom_components.bosch_buderus_heating.access_matrix import (
    ACCESS_MATRIX,
    ACCESS_MODES,
    GATEWAY_MODELS,
    GLOSSARY,
    MODES,
    offered_modes,
)

MODULE = Path(access_matrix.__file__)

# "+" offered with its note, "-" not offered with its reason.
EXPECTED = {
    "k40": {
        "L": ("+", "local_read_only"),
        "AL": ("+", None),
        "OL": ("+", "open_web_api_settings"),
        "A": ("+", None),
        "O": ("+", "daily_requests"),
    },
    "k30": {
        "L": ("-", "no_local_access"),
        "AL": ("-", "no_local_access"),
        "OL": ("-", "no_local_access"),
        "A": ("+", None),
        "O": ("+", "daily_requests"),
    },
    "k21": {
        "L": ("-", "no_local_access"),
        "AL": ("-", "no_local_access"),
        "OL": ("-", "no_local_access"),
        "A": ("+", None),
        "O": ("-", "not_offered"),
    },
    "icom": {
        "L": ("+", None),
        "AL": ("+", None),
        "OL": ("-", "rejected_by_open_web_api"),
        "A": ("+", None),
        "O": ("-", "rejected_by_open_web_api"),
    },
    "other": {
        "L": ("-", "no_local_access"),
        "AL": ("-", "no_local_access"),
        "OL": ("-", "no_local_access"),
        "A": ("+", None),
        "O": ("-", "not_offered"),
    },
}


def test_the_module_imports_nothing_but_the_standard_library() -> None:
    """OA-D-10: access_matrix.py is free of Home Assistant and of the rest of
    the integration, so documentation tools can read it on their own."""
    tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    modules = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {alias.name.split(".")[0] for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "no relative import"
            modules.add((node.module or "").split(".")[0])
    assert modules == {"__future__", "collections", "dataclasses", "types", "typing"}


def test_the_matrix_is_the_constellation_matrix() -> None:
    """OA-D-10: one row per class of gateway and one cell per operating mode,
    as in the constellation matrix (plan 4.1)."""
    assert MODES == ("L", "AL", "OL", "A", "O")
    actual = {
        gateway: {
            mode: ("+", cell.note) if cell.offered else ("-", cell.reason)
            for mode, cell in row.items()
        }
        for gateway, row in ACCESS_MATRIX.items()
    }
    assert actual == EXPECTED
    for row in ACCESS_MATRIX.values():
        for cell in row.values():
            # A note only on an offered mode, a reason only on another one.
            assert (cell.reason if cell.offered else cell.note) is None
    assert set(GATEWAY_MODELS) == set(EXPECTED)
    assert "MX300" in GATEWAY_MODELS["k30"]
    assert "MX400" in GATEWAY_MODELS["k40"]


def test_the_modes_name_their_accesses() -> None:
    """OA-D-10: each mode names the kind of its cloud access and whether it has
    the local access."""
    assert {mode: (item.cloud, item.local) for mode, item in ACCESS_MODES.items()} == {
        "L": (None, True),
        "AL": ("singlekey_cloud", True),
        "OL": ("open_web_api", True),
        "A": ("singlekey_cloud", False),
        "O": ("open_web_api", False),
    }


@pytest.mark.parametrize(
    ("gateway", "modes"),
    [
        ("k40", ("L", "AL", "OL", "A", "O")),
        ("k30", ("A", "O")),
        ("k21", ("A",)),
        ("icom", ("L", "AL", "A")),
        ("other", ("A",)),
        ("unknown", ()),
    ],
)
def test_offered_modes_follow_the_matrix(gateway: str, modes: tuple[str, ...]) -> None:
    """OA-D-10: the offered modes of a class, in the order of the dialogs; a
    class the matrix does not know gets none."""
    assert offered_modes(gateway) == modes


def test_the_tables_cannot_be_changed() -> None:
    """OA-D-10: the tables are read-only at run time."""
    with pytest.raises(TypeError):
        ACCESS_MATRIX["k30"] = ACCESS_MATRIX["k40"]  # type: ignore[index]
    with pytest.raises(TypeError):
        ACCESS_MATRIX["k30"]["L"] = ACCESS_MATRIX["k40"]["L"]  # type: ignore[index]
    with pytest.raises(dataclasses.FrozenInstanceError):
        GLOSSARY[0].de = "Schnittstelle"  # type: ignore[misc]
    assert isinstance(GLOSSARY, tuple)
