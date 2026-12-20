"""The installer access, the installer write access and the logging consent
of an iCom gateway (``/gateway/instAccess``, ``/gateway/instWriteAccess``,
``/gateway/logging/userAcceptance``) show on or off as translated states;
any other text stays as the gateway reports it, like in the apps.

Every value here is made up.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.sensor import (
    ON_OFF_TEXT_KEY,
    build_sensor_descriptions,
)
from tests.test_p72_icom_supplement_chain import _document, _shown

GATEWAY_ACCESS = (
    "/gateway/instAccess",
    "/gateway/instWriteAccess",
    "/gateway/logging/userAcceptance",
)
COMPONENT = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"


@pytest.mark.parametrize("path", GATEWAY_ACCESS)
@pytest.mark.parametrize(
    ("value", "state"),
    [
        ("on", "on"),
        ("off", "off"),
        ("ON", "on"),
        ("Off", "off"),
        (" on ", "on"),
        ("true", "on"),
        ("FALSE", "off"),
    ],
)
async def test_on_and_off_are_translated_states(hass, path, value, state) -> None:
    descriptions, available, shown, _, code = _shown(hass, _document(path, value))
    (description,) = descriptions
    assert description.translation_key == ON_OFF_TEXT_KEY
    # No list of options: a value outside it would show unknown.
    assert description.options is None
    assert description.device_class is None
    assert available is True and code == "shown"
    assert shown == state


@pytest.mark.parametrize("path", GATEWAY_ACCESS)
@pytest.mark.parametrize(
    "value", ["installer", "temporary", "1", "stop", "start", "active", "inactive"]
)
async def test_another_value_is_shown_as_reported(hass, path, value) -> None:
    _, available, shown, _, code = _shown(hass, _document(path, value))
    assert available is True and code == "shown"
    assert shown == value


@pytest.mark.parametrize("path", GATEWAY_ACCESS)
async def test_no_value_stays_unknown(hass, path) -> None:
    _, available, shown, _, code = _shown(hass, _document(path, None))
    assert available is True and shown is None and code == "null"


def test_other_texts_keep_their_raw_value() -> None:
    """Only these three readings: another text of the gateway keeps no
    state texts."""
    path = "/heatingCircuits/hc1/status"
    resource = parse_resource(
        {
            "id": path,
            "type": "stringValue",
            "writeable": 0,
            "recordable": 0,
            "value": "on",
        },
        path=path,
    )
    (description,) = build_sensor_descriptions({path: resource}, icom=True)
    assert description.translation_key is None


@pytest.mark.parametrize(
    "language_file",
    [COMPONENT / "strings.json", *sorted((COMPONENT / "translations").glob("*.json"))],
    ids=lambda item: item.name,
)
def test_every_language_names_on_and_off(language_file: Path) -> None:
    states = json.loads(language_file.read_text(encoding="utf-8"))["entity"]["sensor"][
        ON_OFF_TEXT_KEY
    ]["state"]
    # Only on and off: every other text shows as reported (RV095B F2).
    assert set(states) == {"on", "off"}
    assert states["on"].strip() and states["off"].strip()
    assert states["on"] != states["off"]
