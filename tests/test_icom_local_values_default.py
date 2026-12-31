"""iCom: local values are on unless a choice was saved (0.9.3-beta.7).

A system with an iCom access reads and writes through its local access first,
like a system after its first K40 local access. A choice saved in the options
dialog stays, on or off. Without a ready local access the cloud stays first
(P16c rules unchanged); every other system keeps the cloud values as before.
The write runs the real transaction of the coordinator against the simulated
gateway (real HTTP and encryption) and a cloud that counts every request.
"""

import json
from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating import connection_status as status
from custom_components.bosch_buderus_heating.configuration import (
    load_configuration,
    local_values_enabled,
)
from custom_components.bosch_buderus_heating.configuration_migration import (
    convert_legacy_configuration,
)
from custom_components.bosch_buderus_heating.icom_write import (
    FIRST_CLOUD_PREFERRED,
    FIRST_LOCAL_NOT_READY,
    FIRST_LOCAL_PREFERRED,
    write_route,
)
from custom_components.bosch_buderus_heating.local_selection import (
    LocalSelection,
    paired_cloud_interval,
)
from tests.helpers.cloud_kind import open_web_api_row
from tests.test_configuration import OWNER, add_local, legacy
from tests.test_connection_status import LAN, entry_with, ready_local
from tests.test_connection_status import Runtime as StatusRuntime
from tests.test_icom_local_write import (
    LEVEL,
    plant,
    posts,
    ready,
    set_local_values,
)
from tests.test_icom_source import fast, gateway, source, state, until
from tests.test_icom_write_failover import (
    _MADE,
    paused,
    release,
    shut_down,
    stats,
    write_level,
)
from tests.test_local_flow import supported as supported
from tests.test_local_selection import cloud as cloud_snapshot
from tests.test_source_selection import RETURN


@pytest.fixture(autouse=True)
def _one_kind_of_cloud(monkeypatch: pytest.MonkeyPatch) -> None:
    """The status text of one kind of cloud: the Open Web API switched dark
    (OA-UX-21 adds the modes of the systems with a choice of clouds;
    test_oa_ux2_flows)."""
    open_web_api_row(monkeypatch, offered=False)


__all__ = ("fast", "gateway", "ready", "shut_down", "supported")
OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
pytestmark = pytest.mark.usefixtures("enable_custom_integrations", "socket_enabled")


def saved(p):
    """The stored choice of the target, or None without one."""
    return p.runtime.snapshot.to_options()["targets"][p.target].get("local_values")


def with_choice(p, value):
    """The entry's snapshot with a stored choice (None: the key removed)."""
    options = json.loads(json.dumps(dict(p.entry.options)))
    target = options["targets"][p.target]
    if value is None:
        target.pop("local_values", None)
    else:
        target["local_values"] = value
    return load_configuration(
        p.entry.entry_id,
        dict(p.entry.data),
        options,
        minor_version=p.entry.minor_version,
    )


async def coordinator_of(hass, p, gateway):
    await until(hass, lambda: source(p).write_ready() is not None)
    coordinator, cloud = plant(hass, p, gateway)
    coordinator.write_route = lambda: write_route(
        p.runtime, p.target, cloud_down=coordinator.cloud_unavailable()
    )
    _MADE.append(coordinator)
    return coordinator, cloud


# ------------------------------------------------------- the stored option


@pytest.mark.parametrize(
    ("choice", "expected"), [(None, True), (True, True), (False, False)]
)
async def test_an_icom_access_uses_local_values_unless_off_was_saved(
    hass, gateway, ready, choice, expected
):
    snapshot = with_choice(ready, choice)
    assert local_values_enabled(snapshot, ready.target) is expected


async def test_other_systems_of_the_entry_keep_the_cloud(hass, gateway, ready):
    snapshot = with_choice(ready, None)
    others = [key for key in snapshot.targets if key != ready.target]
    assert others
    assert not any(local_values_enabled(snapshot, key) for key in others)
    # Unknown targets: off.
    assert local_values_enabled(snapshot, "not-a-target") is False


def test_a_k40_access_without_a_saved_choice_stays_off():
    # Older K40 entries without the option keep the cloud values, as before.
    snapshot = convert_legacy_configuration(OWNER, legacy(["000123"], []), {})
    data, options = snapshot.to_data(), snapshot.to_options()
    target = add_local(data, options)
    k40 = load_configuration(OWNER, data, options)
    assert k40.connections["local"].icom is False
    assert local_values_enabled(k40, target) is False
    options["targets"][target]["local_values"] = True
    assert local_values_enabled(load_configuration(OWNER, data, options), target)


def test_options_already_read_are_used_as_given():
    snapshot = SimpleNamespace(
        connections={"c": SimpleNamespace(icom=True)},
        bindings={
            "b": SimpleNamespace(connection_id="c", target_id="t", adapter="k40_local")
        },
    )
    assert local_values_enabled(snapshot, "t", {"targets": {"t": {}}}) is True
    assert (
        local_values_enabled(snapshot, "t", {"targets": {"t": {"local_values": False}}})
        is False
    )
    # Only a local binding of an iCom connection counts.
    snapshot.bindings["b"].adapter = "pointt"
    assert local_values_enabled(snapshot, "t", {"targets": {"t": {}}}) is False


# ----------------------------------------------------------- the way of a change


async def test_without_a_saved_choice_a_change_takes_the_local_way(
    hass, gateway, ready
):
    assert saved(ready) is None
    coordinator, cloud = await coordinator_of(hass, ready, gateway)
    await write_level(coordinator, gateway)
    assert posts(gateway) == [("POST", LEVEL, 62)]
    assert cloud.write_count() == 0 and cloud.reads == []
    assert coordinator.last_write_route == "local"
    assert stats(ready)["first_reasons"] == {FIRST_LOCAL_PREFERRED: 1}
    # Nothing was written to the entry by the default.
    assert saved(ready) is None


async def test_a_saved_off_keeps_the_cloud_first(hass, gateway, ready):
    set_local_values(hass, ready, False)
    await until(hass, lambda: saved(ready) is False)
    coordinator, cloud = await coordinator_of(hass, ready, gateway)
    await write_level(coordinator, gateway)
    assert cloud.write_count("PUT", LEVEL) == 1 and posts(gateway) == []
    assert stats(ready)["first_reasons"] == {FIRST_CLOUD_PREFERRED: 1}


async def test_without_a_ready_local_access_the_cloud_stays_first(hass, gateway, ready):
    assert saved(ready) is None
    coordinator, cloud = await coordinator_of(hass, ready, gateway)
    await paused(hass, ready, gateway)
    handled = len(gateway.handled)
    await write_level(coordinator, gateway)
    assert cloud.write_count("PUT", LEVEL) == 1
    assert posts(gateway) == [] and len(gateway.handled) == handled
    assert stats(ready)["first_reasons"] == {FIRST_LOCAL_NOT_READY: 1}
    release(gateway)


# ------------------------------------------------------------- the readings


async def test_without_a_saved_choice_the_readings_use_the_local_values(
    hass, gateway, ready
):
    # The running iCom access has read the outdoor temperature (4.5 °C); the
    # cloud's last value differs. An existing entity shows what select gives.
    assert saved(ready) is None
    await until(
        hass,
        lambda: any(
            item.request.path == OUTDOOR for item in state(ready).current_observations
        ),
    )
    cloud = cloud_snapshot(OUTDOOR, 3.0)
    selection = LocalSelection(ready.runtime, ready.target)
    assert selection.enabled is True
    assert selection.select(OUTDOOR, cloud).resource.value == 4.5
    # A paired reading is polled at least as often as by the cloud (the cap
    # applies to every local access whose target uses local values).
    snapshot = ready.runtime.snapshot
    assert paired_cloud_interval(snapshot, ready.target, RETURN) is not None
    set_local_values(hass, ready, False)
    await until(hass, lambda: saved(ready) is False)
    selection = LocalSelection(ready.runtime, ready.target)
    assert selection.enabled is False
    assert selection.select(OUTDOOR, cloud) is cloud
    snapshot = ready.runtime.snapshot
    assert paired_cloud_interval(snapshot, ready.target, RETURN) is None


@pytest.mark.parametrize(("icom", "shown"), [(True, "ein"), (False, "aus")])
async def test_the_access_status_shows_the_default(hass, icom, shown):
    hass.config.language = "de"
    runtime = StatusRuntime(hass, local=ready_local())
    runtime.snapshot.connections[LAN].icom = icom
    entry = entry_with(runtime)
    del entry.options["targets"]["t"]["local_values"]
    text = status.connection_description(hass, entry, LAN)
    assert f"Lokale Werte für vorhandene Entitäten: {shown}." in text


# ------------------------------------------------------------ the dialog


async def test_the_dialog_shows_the_option_on_and_saves_a_choice(hass, supported):
    from tests.test_icom_setup import commit_icom_setup, proof, registered

    entry, management, _cloud, target = registered(hass)
    commit_icom_setup(management, proof(target))
    assert "local_values" not in management.current().to_options()["targets"][target]
    assert local_values_enabled(management.current(), target) is True
    keys = list(management.current().connections)
    icom = next(
        key
        for key in keys
        if "icom_access" in management.current().connections[key].to_data()
    )
    number = 1 + keys.index(icom)
    manager = hass.config_entries.options

    async def opened():
        result = await manager.async_init(entry.entry_id)
        result = await manager.async_configure(
            result["flow_id"], {"next_step_id": "connections"}
        )
        result = await manager.async_configure(
            result["flow_id"], {"next_step_id": f"connection_open_{number}"}
        )
        return await manager.async_configure(
            result["flow_id"], {"next_step_id": "local_values"}
        )

    result = await opened()
    assert result["step_id"] == "local_values"
    assert result["data_schema"]({})["enabled"] is True
    await manager.async_configure(result["flow_id"], {"enabled": False})
    assert management.current().to_options()["targets"][target]["local_values"] is False
    assert local_values_enabled(management.current(), target) is False
    result = await opened()
    assert result["data_schema"]({})["enabled"] is False
    manager.async_abort(result["flow_id"])
