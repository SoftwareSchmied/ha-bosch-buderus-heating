"""P84: the comparison of P81 (#169) through real local setup dialogs.

A simulated cloud answers the identity reads; each attempt runs the real
dialog, the real production identity policy and the real history.
"""

from __future__ import annotations

import asyncio
import random

import pytest

from custom_components.bosch_buderus_heating.local_setup_history import (
    IDENTITY_REASONS,
    local_setup_history,
)
from tests.helpers.local_runtime import running_local_owner as running_local_owner
from tests.test_local_flow import imported, submit
from tests.test_local_flow import journal as journal
from tests.test_local_flow import supported as supported
from tests.test_local_identity import cloud_system
from tests.test_managed_pointt import eventually

pytestmark = pytest.mark.usefixtures("socket_enabled", "enable_custom_integrations")


async def attempts(hass, entry):
    return [
        (a["step"], a["result"], a.get("error"), a.get("detail"))
        for a in await local_setup_history(hass, entry.entry_id).async_attempts()
    ]


async def test_retries_in_one_dialog_keep_each_reason_and_join_at_last(
    hass, running_local_owner
):
    entry, management, target, backend, clients, _ = running_local_owner
    manager = hass.config_entries.options
    before = management.current()
    result = await imported(hass, entry, target)
    seen = []
    for change, error in (
        # bool is an int in Python: True is no serial number "1".
        (lambda s: s["values"][0].update(ModuleSerialNumber=True), "incomparable"),
        (lambda s: s.clear(), "incomparable"),  # an empty object
        (lambda s: s["values"][0].update(Tok=None, Id=None), "incomparable"),
        (lambda s: s.update(gatewayId="000124"), "conflict"),
        (lambda s: s["values"][0].update(ModuleHwIdentStr="other"), "conflict"),
        (lambda s: s.update(values=[]), "incomparable"),
    ):
        backend.system = cloud_system()
        change(backend.system)
        action = {"confirm": True} if not seen else {"action": "continue"}
        result = await submit(hass, manager, result, action)
        assert result["step_id"] == "local_pending", result
        assert result["errors"]["base"] == f"local_identity_{error}"
        seen.append(error)
        assert management.current() == before and not clients
    # A cloud error after a refused comparison carries no reason of it.
    backend.system = cloud_system()
    backend.status["identity"] = 404
    result = await submit(hass, manager, result, {"action": "continue"})
    assert result["errors"]["base"] == "local_cloud_unavailable"
    del backend.status["identity"]
    result = await submit(hass, manager, result, {"action": "continue"})
    assert result["step_id"] == "local_result", result
    result = await submit(hass, manager, result, {"confirm": True})
    assert result["reason"] == "local_setup_complete"
    history = await attempts(hass, entry)
    details = [item[3] for item in history if item[1] == "failed"]
    assert details[-7:] == [
        "no_comparable_module",
        "cloud_info_invalid",
        "no_comparable_module",
        "gateway_id_differs",
        "gateway_hardware_differs" if False else "module_hardware_differs",
        "cloud_modules_missing",
        None,
    ]
    assert history[-1][1] == "succeeded" and history[-1][3] is None


async def test_closing_the_dialog_during_the_cloud_read_changes_nothing(
    hass, running_local_owner
):
    entry, management, target, backend, clients, _ = running_local_owner
    manager = hass.config_entries.options
    before = management.current()
    result = await imported(hass, entry, target)
    backend.gates["identity"] = asyncio.Event()
    task = hass.async_create_task(
        manager.async_configure(result["flow_id"], {"confirm": True})
    )
    await eventually(lambda: "identity" in backend.entered)
    manager.async_abort(result["flow_id"])
    backend.gates["identity"].set()
    closed = await asyncio.wait_for(task, 10)
    assert closed["type"] == "abort", closed
    await hass.async_block_till_done()
    assert not manager.async_progress_by_handler(entry.entry_id)
    assert management.current() == before and not clients
    # A later dialog finds the attempt and completes it.
    del backend.gates["identity"]
    backend.entered.clear()
    result = await manager.async_init(entry.entry_id)
    result = await submit(hass, manager, result, {"next_step_id": "connections"})
    result = await submit(hass, manager, result, {"next_step_id": "local_setup"})
    result = await submit(hass, manager, result, {"target": target})
    assert result["step_id"] == "local_pending", result
    result = await submit(hass, manager, result, {"action": "continue"})
    # The certificate is confirmed anew, then compared again.
    assert result["step_id"] == "local_certificate_data", result
    calls = backend.metadata_calls
    result = await submit(hass, manager, result, {"confirm": True})
    assert result["step_id"] == "local_result", result
    result = await submit(hass, manager, result, {"confirm": True})
    assert result["reason"] == "local_setup_complete"
    assert backend.metadata_calls == calls + 2


async def test_a_cloud_pause_blocks_the_comparison_until_it_ends(
    hass, running_local_owner
):
    entry, management, target, backend, _clients, _ = running_local_owner
    manager = hass.config_entries.options
    cloud = next(
        b.connection_id
        for b in management.current().bindings.values()
        if b.adapter == "pointt"
    )
    driver = entry.runtime_data.connections.connection_driver(cloud)
    # Simulated time for the cloud pause of this access.
    now = [1000.0]
    driver.client._transport.backoff._clock = lambda: now[0]
    result = await imported(hass, entry, target)
    backend.status["identity"] = 429
    result = await submit(hass, manager, result, {"confirm": True})
    assert result["errors"]["base"] == "local_cloud_rate_limited"
    calls = backend.metadata_calls
    del backend.status["identity"]
    # During the pause (Retry-After 900) no request is sent.
    now[0] += 300
    result = await submit(hass, manager, result, {"action": "continue"})
    assert result["errors"]["base"] == "local_cloud_rate_limited"
    assert backend.metadata_calls == calls
    now[0] += 601
    result = await submit(hass, manager, result, {"action": "continue"})
    assert result["step_id"] == "local_result", result
    assert backend.metadata_calls == calls + 1


async def test_a_reload_after_a_refused_comparison_keeps_the_dialog_sound(
    hass, running_local_owner
):
    entry, _management, target, backend, _clients, _ = running_local_owner
    manager = hass.config_entries.options
    result = await imported(hass, entry, target)
    backend.system["status"] = "in_progress"
    result = await submit(hass, manager, result, {"confirm": True})
    assert result["errors"]["base"] == "local_identity_incomparable"
    # Home Assistant reloads the entry (as after a restart) meanwhile.
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    backend.system = cloud_system()
    result = await submit(hass, manager, result, {"action": "continue"})
    if result["type"] == "form" and result.get("step_id") == "local_certificate_data":
        result = await submit(hass, manager, result, {"confirm": True})
    # Either the same dialog completes, or it ends with a clear reason.
    if result["type"] == "abort":
        assert result["reason"] in ("local_session_changed", "local_setup_unavailable")
    else:
        assert result.get("step_id") in ("local_result", "local_pending"), result
        assert result.get("errors", {}).get("base") != "local_unexpected", result
    history = await attempts(hass, entry)
    assert all(not (item[2] or "").startswith("unexpected") for item in history)


async def test_a_reload_during_the_cloud_read_is_no_unexpected_error(
    hass, running_local_owner
):
    entry, management, target, backend, _clients, _ = running_local_owner
    manager = hass.config_entries.options
    before = management.current()
    result = await imported(hass, entry, target)
    backend.gates["identity"] = asyncio.Event()
    task = hass.async_create_task(
        manager.async_configure(result["flow_id"], {"confirm": True})
    )
    await eventually(lambda: "identity" in backend.entered)
    reload = hass.async_create_task(hass.config_entries.async_reload(entry.entry_id))
    await asyncio.sleep(0.2)
    backend.gates["identity"].set()
    result = await asyncio.wait_for(task, 30)
    await asyncio.wait_for(reload, 30)
    await hass.async_block_till_done()
    if result["type"] == "form":
        assert result.get("errors", {}).get("base") != "local_unexpected", result
    assert management.current().connections.keys() == before.connections.keys()
    history = await attempts(hass, entry)
    assert all(not (item[2] or "").startswith("unexpected") for item in history)


CHANGES = {
    "same": lambda s: None,
    "flag": lambda s: s["values"][0].update(ModuleSerialNumber=True),
    "rounded": lambda s: s["values"][0].update(ModuleSerialNumber=5.7e21),
    "nan": lambda s: s["values"][0].update(ModuleSerialNumber=None),
    "status": lambda s: s.update(status=" Completed "),
    "incomplete": lambda s: s.update(status="in_progress"),
    "gateway": lambda s: s.update(gatewayId="000124"),
    "list": lambda s: s.update(values=[["not", "a", "row"]]),
    "rows": lambda s: s.update(values=[*s["values"], *s["values"]]),
    "type": lambda s: s.update(type=None),
}
STATUSES = [None, None, None, 404, 429, 500, 503]


@pytest.mark.parametrize("seed", [1, 2, 3, 4, 5])
async def test_random_cloud_answers_through_one_dialog(hass, running_local_owner, seed):
    """Each attempt a random cloud answer, with simulated time for pauses:
    never an unexpected error, nothing saved before success, and a reason
    in the diagnostics exactly for a refused comparison."""
    entry, management, target, backend, clients, _ = running_local_owner
    manager = hass.config_entries.options
    cloud = next(
        b.connection_id
        for b in management.current().bindings.values()
        if b.adapter == "pointt"
    )
    now = [1000.0]
    driver = entry.runtime_data.connections.connection_driver(cloud)
    driver.client._transport.backoff._clock = lambda: now[0]
    rng = random.Random(seed)
    before = management.current()
    result = await imported(hass, entry, target)
    first = True
    for _ in range(10):
        backend.system = cloud_system()
        CHANGES[rng.choice(sorted(CHANGES))](backend.system)
        status = rng.choice(STATUSES)
        backend.status.pop("identity", None)
        if status:
            backend.status["identity"] = status
        now[0] += 901  # every pause of an attempt before is over
        result = await submit(
            hass,
            manager,
            result,
            {"confirm": True} if first else {"action": "continue"},
        )
        first = False
        if result.get("step_id") == "local_certificate_data":
            result = await submit(hass, manager, result, {"confirm": True})
        if result.get("step_id") == "local_result":
            break
        assert result.get("step_id") == "local_pending", result
        error = result["errors"]["base"]
        assert error != "local_unexpected"
        assert management.current() == before and not clients
        (*_, last) = await attempts(hass, entry)
        if error in ("local_identity_conflict", "local_identity_incomparable"):
            assert last[3] in IDENTITY_REASONS
        else:
            assert last[3] is None, last
    for item in await attempts(hass, entry):
        assert item[3] is None or item[3] in IDENTITY_REASONS
