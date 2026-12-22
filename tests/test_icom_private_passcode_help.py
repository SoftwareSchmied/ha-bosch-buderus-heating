"""The help text of the private password of an iCom gateway says in every
language that it is not the password of the app account (SingleKey ID,
MyBuderus account)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

COMPONENT = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
STEPS = (
    ("config", "p16_icom_local"),
    ("options", "icom_access"),
    ("options", "icom_access_local_only"),
)


@pytest.mark.parametrize(
    "language_file",
    [COMPONENT / "strings.json", *sorted((COMPONENT / "translations").glob("*.json"))],
    ids=lambda item: item.name,
)
def test_the_help_names_the_app_account(language_file: Path) -> None:
    texts = json.loads(language_file.read_text(encoding="utf-8"))
    for flow, step in STEPS:
        help_text = texts[flow]["step"][step]["data_description"]["private_password"]
        assert "SingleKey ID" in help_text, (flow, step)
        assert "MyBuderus" in help_text.split(")", 1)[1], (flow, step)
