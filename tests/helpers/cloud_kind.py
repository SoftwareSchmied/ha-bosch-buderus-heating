"""OA-ON: while the Open Web API is offered, the dialogs ask first how Home
Assistant signs in to the manufacturer's cloud (the menu ``cloud_kind`` of
the setup, ``connection_add_cloud_kind`` of "Add cloud access"). Tests of
the app account's sign-in choose the app account there and go on to its
brand form as before; with the Open Web API switched dark (``offered``) the
menu does not come and the result passes through unchanged."""

from __future__ import annotations

from dataclasses import replace
from types import MappingProxyType
from typing import Any, Final

import pytest
from homeassistant.data_entry_flow import FlowResultType

from custom_components.bosch_buderus_heating import access_types
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    OPEN_WEB_API_KIND,
)
from custom_components.bosch_buderus_heating.open_web_api_flow import (
    open_web_api_offered,
)

# The menu of the kinds of cloud and its entry of the app account.
APP_ACCOUNT: Final = {
    "cloud_kind": "cloud_app",
    "connection_add_cloud_kind": "connection_add_cloud_app",
}


def open_web_api_row(monkeypatch: pytest.MonkeyPatch, *, offered: bool) -> None:
    """The registry row of the Open Web API switched on or dark for one test
    (``offered``: the dialogs, the choice of clouds and its source, which
    reads the row through access_type, RV-ON-3 K4), as B-101 asks: switching
    it dark must go."""
    rows = dict(access_types.ACCESS_TYPES)
    rows[OPEN_WEB_API_KIND] = replace(rows[OPEN_WEB_API_KIND], offered=offered)
    monkeypatch.setattr(access_types, "ACCESS_TYPES", MappingProxyType(rows))


async def app_account(manager: Any, result: Any) -> Any:
    """Choose the app account on the menu of the kinds of cloud (it must be
    shown while the Open Web API is offered); the brand form follows."""
    if not open_web_api_offered():
        return result
    assert result["type"] is FlowResultType.MENU, result
    assert result["step_id"] in APP_ACCOUNT, result
    return await manager.async_configure(
        result["flow_id"], {"next_step_id": APP_ACCOUNT[result["step_id"]]}
    )
