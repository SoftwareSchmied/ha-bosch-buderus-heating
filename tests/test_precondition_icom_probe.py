"""An iCom gateway whose cloud data the cloud refuses with 428 (#146, X111).

(1) The repair notice follows what the gateway list reports about the
personal password of the pairing (a flag only, never a value). (2) When the
cloud refuses every root of the discovery with 428, single readings of the
iCom gateway are read once in one bulk request; those that answer are used.
The cycles are real: a coordinator refreshes against a client whose bulk
answers go through the real parser, with a clock the tests move.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating.access_precondition import (
    refusal_translation_key,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.pointt.metrics import RequestMetrics
from custom_components.bosch_buderus_heating.pointt.parsers import (
    parse_batch_response,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_precondition_428 import clock

GENERAL = "gateway_precondition"
PERSONAL = "gateway_precondition_personal_password"


def _cloud(
    *,
    answering: frozenset[str] = frozenset(),
    status: int = 428,
) -> AsyncMock:
    """A cloud that refuses every path with ``status`` except
    ``answering``, which answer with a temperature, through the real parser."""
    client = AsyncMock()
    client.metrics = RequestMetrics()

    def answer(gateway: str, paths: tuple[str, ...]):
        items = []
        for path in paths:
            if path in answering:
                items.append(
                    {
                        "resourcePath": path,
                        "serverStatus": 200,
                        "gatewayResponse": {
                            "status": 200,
                            "payload": {
                                "id": path,
                                "type": "floatValue",
                                "value": 21.5,
                                "unitOfMeasure": "C",
                            },
                        },
                    }
                )
            else:
                items.append({"resourcePath": path, "serverStatus": status})
        return parse_batch_response(
            [{"gatewayId": gateway, "resourcePaths": items}],
            gateway_id=gateway,
            requested_paths=paths,
        )

    client.get_resources_bulk.side_effect = answer
    return client


def _coordinator(
    hass: HomeAssistant,
    client: AsyncMock,
    *,
    device_type: str = "icom",
    user_password_set: bool | None = None,
) -> BoschBuderusDataUpdateCoordinator:
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    return BoschBuderusDataUpdateCoordinator(
        hass,
        client,
        Gateway(
            "gateway-one",
            device_type=device_type,
            user_password_set=user_password_set,
        ),
        entry,
    )


def _issue(hass: HomeAssistant, coordinator: BoschBuderusDataUpdateCoordinator):
    return ir.async_get(hass).async_get_issue(
        DOMAIN, coordinator._precondition_issue_id()
    )


# ---- (1) the notice follows the password flag ---------------------------


@pytest.mark.parametrize(
    ("status", "icom", "flag", "key"),
    [
        (428, True, False, PERSONAL),
        (428, True, None, PERSONAL),
        (428, True, True, GENERAL),
        (428, False, False, GENERAL),
        (428, False, None, GENERAL),
        (423, True, False, "gateway_password_changed"),
    ],
)
def test_the_notice_of_a_refusal(status, icom, flag, key) -> None:
    assert refusal_translation_key(status, icom=icom, user_password_set=flag) == key


@pytest.mark.parametrize(
    ("device_type", "flag", "key"),
    [
        ("icom", False, PERSONAL),
        ("icom", None, PERSONAL),
        ("icom", True, GENERAL),
        ("MX300", False, GENERAL),
    ],
)
async def test_a_refused_discovery_raises_the_notice_of_its_flag(
    hass: HomeAssistant, device_type, flag, key
) -> None:
    client = _cloud()
    coordinator = _coordinator(
        hass, client, device_type=device_type, user_password_set=flag
    )
    with clock():
        await coordinator.async_refresh()
    assert not coordinator.last_update_success
    issue = _issue(hass, coordinator)
    assert issue is not None
    assert issue.translation_key == key
    assert issue.translation_placeholders == {"app": "HomeCom Easy / MyBuderus"}


def test_both_notices_have_texts_with_the_same_placeholder() -> None:
    import json
    from pathlib import Path

    root = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
    for name in ("strings.json", "translations/en.json", "translations/de.json"):
        issues = json.loads((root / name).read_text("utf-8"))["issues"]
        text = issues[PERSONAL]["description"]
        assert "{app}" in text
        assert "428" in text
        assert set(issues[PERSONAL]) == {"title", "description"}
