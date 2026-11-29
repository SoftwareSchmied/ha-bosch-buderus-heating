"""D53: the controls dialog confirms only what it actually wrote."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from tests.test_heating_controls import TARGET, flow, selector

PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"


@pytest.mark.parametrize("changes", [{}, {TARGET: 19.0}])
async def test_apply_without_a_change_writes_nothing_and_says_so(
    hass, enable_custom_integrations, changes
):
    options, coordinator, _entity, _ = await flow(hass)
    current = coordinator.data[TARGET].resource.value
    changes = {TARGET: current} if changes else {}
    result = await options.async_step_operate({"controls": {"changes": changes}})
    assert result["step_id"] == "operate" and not result["errors"]
    assert selector(result).status == "unchanged"
    coordinator._write_service.async_write_number.assert_not_awaited()


async def test_a_written_change_is_still_confirmed(hass, enable_custom_integrations):
    options, coordinator, _entity, _ = await flow(hass)
    result = await options.async_step_operate({"controls": {"changes": {TARGET: 20}}})
    assert selector(result).status == "saved"
    coordinator._write_service.async_write_number.assert_awaited_once()


async def test_a_cycle_that_failed_while_the_dialog_was_open_stops_the_write(
    hass, enable_custom_integrations
):
    """X72: the dialog checks the controls again before writing, as every
    entity does; after a failed cycle nothing is sent and it says why."""
    from custom_components.bosch_buderus_heating.pointt import ServiceUnavailable

    options, coordinator, _entity, _ = await flow(hass)
    client = coordinator.client
    client.get_resources_bulk.side_effect = ServiceUnavailable(503)
    client.get_resource.side_effect = ServiceUnavailable(503)
    coordinator._rebuild_poll_groups()
    for group in coordinator._poll_intervals:
        coordinator._next_update[group] = 0
    await coordinator.async_refresh()
    assert not coordinator.last_update_success

    result = await options.async_step_operate({"controls": {"changes": {TARGET: 20}}})

    assert result["step_id"] == "operate"
    assert result["errors"] == {"base": "controls_cloud_unreachable"}
    coordinator._write_service.async_write_number.assert_not_awaited()


async def test_a_pause_that_began_between_two_writes_stops_the_second(
    hass, enable_custom_integrations
):
    """X72: the status is checked before each write of the draft: a cloud
    pause that began after the first write sends nothing more and names
    until when."""
    from time import monotonic

    from custom_components.bosch_buderus_heating.writes import WriteResult
    from tests.test_heating_controls import MODE

    options, coordinator, _entity, _ = await flow(hass)
    service = coordinator._write_service
    calls: list[str] = []

    async def first_then_pause(_gateway, resource, value, _policy, **_kwargs):
        from dataclasses import replace

        calls.append(resource.path)
        coordinator._cloud_backoff_until = monotonic() + 600
        return WriteResult(None, replace(resource, value=value))

    service.async_write_number.side_effect = first_then_pause
    service.async_write_enum.side_effect = first_then_pause

    result = await options.async_step_operate(
        {"controls": {"changes": {TARGET: 20, MODE: "off"}}}
    )

    assert result["errors"] == {"base": "controls_rate_limited"}
    assert result["description_placeholders"]["until"]
    assert len(calls) == 1


def test_the_dialog_texts_have_a_singular_and_an_unchanged_status() -> None:
    for path in sorted((PACKAGE / "i18n").glob("*.json")):
        dialogs = json.loads(path.read_text("utf-8"))["dialogs"]
        controls = dialogs["controls"]
        assert "{count}" in controls["unsavedOne"], path.stem
        assert controls["unchanged"].strip(), path.stem
        assert dialogs["holiday"]["reopen"] == controls["reopen"], path.stem
    english = json.loads((PACKAGE / "i18n" / "en.json").read_text("utf-8"))
    assert english["dialogs"]["controls"]["unsavedOne"] == "{count} unsaved change"
    german = json.loads((PACKAGE / "i18n" / "de.json").read_text("utf-8"))
    assert german["dialogs"]["controls"]["unsavedOne"] == (
        "{count} ungespeicherte Änderung"
    )


def test_the_scripts_pick_the_singular_and_name_a_lost_flow() -> None:
    controls = (PACKAGE / "www" / "controls-dialog.js").read_text("utf-8")
    assert "Intl.PluralRules" in controls
    assert re.search(r'status === "unchanged"', controls)
    assert re.search(r'flowGone\(err\)\s*\?\s*this\._text\("reopen"\)', controls)
    holiday = (PACKAGE / "www" / "holiday-dialog.js").read_text("utf-8")
    assert re.search(r'status_code === 404[^;]*"reopen"', holiday, re.S)
