"""OA-4a: the driver of the Open Web API in Home Assistant
(managed_open_web_api.py), the reserve hook of the reauthentication
(managed_entry.py) and the reauthentication of a kind without a brand
(config_flow.py). Nothing is sent: the connection builds its client and
provider without asking the network."""

from __future__ import annotations

import json
import logging
from datetime import date, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import aiohttp
import pytest

from custom_components.bosch_buderus_heating import (
    access_types,
    config_flow,
    connection_flow,
    managed_open_web_api,
)
from custom_components.bosch_buderus_heating.config_flow import BoschBuderusConfigFlow
from custom_components.bosch_buderus_heating.configuration import CLOUD_KIND
from custom_components.bosch_buderus_heating.connection_runtime import (
    ConnectionPhase,
    SourceFailure,
)
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.diagnostics import (
    async_get_config_entry_diagnostics,
)
from custom_components.bosch_buderus_heating.managed_entry import ManagedEntry
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    GATE,
    GATE_BINDING,
    OPEN_WEB_API_KIND,
    OpenWebApiConnection,
    OpenWebApiDriverFactory,
    access_scope,
    async_open_web_api_gate,
)
from custom_components.bosch_buderus_heating.open_web_api.phases import Phase
from custom_components.bosch_buderus_heating.plant_access import RESERVE_ROLE
from custom_components.bosch_buderus_heating.request_gate_store import gate_store
from custom_components.bosch_buderus_heating.storage_compat import KNOWN_MAX_MINOR
from tests.ha_test_helpers import MockConfigEntry
from tests.helpers.background import hold_until_waited, released, until
from tests.helpers.cloud_kind import open_web_api_row
from tests.models.configuration_model import KEY as MODEL_KEY
from tests.models.configuration_model import stored_entry

KEY = "owa-test-key-7f3a9c"
KIND = "open_web_api"


class _Binding:
    def __init__(self, connection_id: str, value: str) -> None:
        self.connection_id, self._value = connection_id, value

    def to_data(self) -> dict[str, Any]:
        return {"locator": {"value": self._value}}


def _record(key: str | None = KEY, epoch: int = 3) -> SimpleNamespace:
    credentials = {} if key is None else {"api_key": key}
    return SimpleNamespace(
        to_data=lambda: {"kind": KIND, "credentials": credentials}, auth_epoch=epoch
    )


def _runtime(expiry: str | None = None) -> SimpleNamespace:
    bindings = {
        "plant-1": _Binding("owa", "100000001"),
        "plant-2": _Binding("owa", "100000002"),
        "other": _Binding("cloud", "100000001"),
    }
    connection: dict[str, Any] = {"enabled": True}
    if expiry is not None:
        connection["key_expiry"] = expiry
    options = {"connections": {"owa": connection}, "bindings": {}}
    return SimpleNamespace(
        snapshot=SimpleNamespace(bindings=bindings, to_options=lambda: options),
        note_binding_state=Mock(),
        view_changed=Mock(),
    )


def _connection(runtime: SimpleNamespace, hass: Any = None) -> OpenWebApiConnection:
    entry = SimpleNamespace(entry_id="entry-1")
    return OpenWebApiConnection(
        hass or Mock(),
        entry,
        runtime,
        "owa",
        _record(),  # type: ignore[arg-type]
    )


def test_oa_u23_a_new_permission_updates_the_view_without_writing_the_entry() -> None:
    """OA-U-23: when the permission of the key changes, the listeners of the
    runtime look again at once (capabilities and reasons), without
    async_update_entry; binding states go to the bindings of this access only."""
    runtime = _runtime()
    hass = Mock()
    connection = _connection(runtime, hass)
    states = {"100000001": "ok", "100000002": "gateway_offline"}
    provider = SimpleNamespace(
        permission="unknown",
        binding_state=states.__getitem__,
        confirmation_in=lambda: None,
        phase=Phase.READY,
        facts=lambda: (None, {}),
        epoch=3,
    )
    connection.provider = provider  # type: ignore[assignment]
    connection._provider_changed()
    assert runtime.view_changed.call_count == 0
    assert sorted(call.args for call in runtime.note_binding_state.call_args_list) == [
        ("plant-1", "ok"),
        ("plant-2", "gateway_offline"),
    ]
    provider.permission = "read_only"
    connection._provider_changed()
    connection._provider_changed()
    assert runtime.view_changed.call_count == 1
    assert connection.permission == "read_only"
    provider.permission = "unknown"
    connection._provider_changed()
    assert runtime.view_changed.call_count == 2
    hass.config_entries.async_update_entry.assert_not_called()


def test_oa_s_a_held_401_is_confirmed_by_a_timer_once_it_is_due() -> None:
    """OA-4a-S06: a held 401 schedules its confirmation once it is due; a
    closed connection schedules nothing."""
    hass = Mock()
    connection = _connection(_runtime(), hass)
    connection.provider = SimpleNamespace(  # type: ignore[assignment]
        permission="unknown",
        binding_state=lambda gateway: "ok",
        confirmation_in=lambda: 120.0,
        phase=Phase.READY,
        facts=lambda: (None, {}),
        epoch=3,
    )
    connection._provider_changed()
    delay = hass.loop.call_later.call_args.args[0]
    assert delay == pytest.approx(120.1)
    hass.loop.call_later.reset_mock()
    connection._closed = True
    connection._provider_changed()
    hass.loop.call_later.assert_not_called()


def test_oa_s_an_access_without_a_key_does_not_start() -> None:
    """OA-4a-S07: a stored access without a key is unsupported (never a
    sign-in); the key is kept only as a SecretValue."""
    with pytest.raises(SourceFailure) as caught:
        OpenWebApiConnection(
            Mock(),
            Mock(),
            _runtime(),
            "owa",
            _record(None),  # type: ignore[arg-type]
        )
    assert caught.value.phase is ConnectionPhase.UNSUPPORTED
    connection = _connection(_runtime())
    assert KEY not in repr(connection) and KEY not in repr(connection._key)
    assert connection._epoch == 3


def test_oa_s_the_category_expired_comes_from_the_stored_expiry_date() -> None:
    """OA-F-02: the key counts as expired only once its stored expiry date
    (option key_expiry) has passed; without a date it never does."""
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    tomorrow = (date.today() + timedelta(days=1)).isoformat()
    assert _connection(_runtime(yesterday)).key_expired()
    assert not _connection(_runtime(tomorrow)).key_expired()
    assert not _connection(_runtime()).key_expired()
    assert not _connection(_runtime("not a date")).key_expired()


async def test_oa_s_the_connection_wires_client_and_gate_without_sending(
    hass, enable_custom_integrations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-4a-S03 (RV-OA-1 K6, MERKER): the connection builds its client with
    the ticket guard and the header listener of the one gate of this Home
    Assistant; the gate is bound to the store of the request gate (OA-2b);
    the platform scope is ``<entry_id>:<connection_id>``; the diagnostics
    hold no key and send nothing; with the row switched dark (B-101) its
    binding starts no source."""
    runtime = _runtime()
    factory = OpenWebApiDriverFactory(
        hass,
        SimpleNamespace(entry_id="entry-1"),
        lambda: runtime,  # type: ignore[arg-type]
    )
    store = gate_store(hass)
    await store.async_initialize()
    store.set_permission("entry-1", "owa", 3, "read_only")
    connection = factory("owa", _record())  # type: ignore[arg-type]
    assert connection.key_diagnostics() == {"phase": "connecting"}
    assert connection.permission is None and connection.quota_level is None
    await connection.connect()
    gate = hass.data[GATE]
    assert await async_open_web_api_gate(hass) is gate
    provider = connection.provider
    assert provider is not None
    client = provider._client
    assert client._request_guard == gate.require_ticket
    assert client._transport._request_guard == client._guard
    assert client._header_listener == gate.observe
    assert client.epoch == 3
    assert provider._access == access_scope("entry-1", "owa") == "entry-1:owa"
    report = connection.key_diagnostics()
    assert report["phase"] == "connecting" and KEY not in json.dumps(report)
    # The store of the request gate: the gate is bound, the access has its
    # row of the access pause, the permission comes back for this epoch and
    # a new one is kept at once.
    binding = hass.data[GATE_BINDING]
    assert binding.gate is gate and ("entry-1", "owa") in binding.accesses
    assert connection.permission == "read_only"
    provider._set_permission("read_write")
    assert store.permission("entry-1", "owa", 3) == "read_write"
    assert store.permission("entry-1", "owa", 4) == "unknown"
    assert not connection.auth_required
    open_web_api_row(monkeypatch, offered=False)
    with pytest.raises(SourceFailure):
        connection.source("plant-1", Mock())
    await connection.close()


async def test_oa_s_the_gate_gets_back_the_gateways_of_the_stored_accesses(
    hass, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-4a-S10 (OA-2b store): the gate is bound with the gateways and the
    accesses of every stored Open Web API access (entries of format 4 only),
    so the store gives their budgets and the access pause back."""
    MockConfigEntry(domain=DOMAIN, version=4, entry_id="entry-1").add_to_hass(hass)
    MockConfigEntry(domain=DOMAIN, version=3, entry_id="entry-2").add_to_hass(hass)
    snapshot = SimpleNamespace(
        connections={
            "owa": SimpleNamespace(kind=OPEN_WEB_API_KIND),
            "cloud": SimpleNamespace(kind=CLOUD_KIND),
        },
        bindings={
            "plant-1": _Binding("owa", "100000001"),
            "plant-2": _Binding("cloud", "100000009"),
        },
    )
    monkeypatch.setattr(
        managed_open_web_api, "load_configuration", lambda *a, **k: snapshot
    )
    assert managed_open_web_api._stored_accesses(hass) == (
        ["100000001"],
        [("entry-1", "owa")],
    )


async def test_oa_s_a_removed_access_leaves_nothing_in_the_request_gate(
    hass, enable_custom_integrations, monkeypatch: pytest.MonkeyPatch
) -> None:
    """OA-4a-S19 (OA-M-18, RV-OA-4a, M-OA-4a-32, M-OA-4a-33): removing an
    Open Web API access in the options flow takes its section out of the
    store of the request gate (permission), its place in the gate binding
    and its row of the access pause; removing an access of another kind
    leaves the store as it is."""
    runtime = _runtime()
    factory = OpenWebApiDriverFactory(
        hass,
        SimpleNamespace(entry_id="entry-1"),
        lambda: runtime,  # type: ignore[arg-type]
    )
    connection = factory("owa", _record())  # type: ignore[arg-type]
    await connection.connect()
    await connection.close()
    store, binding = gate_store(hass), hass.data[GATE_BINDING]
    store.set_permission("entry-1", "owa", 3, "read_write")
    store.set_permission("entry-1", "cloud", 3, "read_only")
    assert ("entry-1", "owa") in binding.accesses

    async def remove(connection_id: str, kind: str) -> str:
        flow = connection_flow.ConnectionOptionsFlow.__new__(
            connection_flow.ConnectionOptionsFlow
        )
        flow.hass = hass
        flow._entry = SimpleNamespace(entry_id="entry-1")  # type: ignore[assignment]
        edit = SimpleNamespace(connection_id=connection_id)
        management = Mock()
        management.edit.return_value = edit
        management.current.return_value.connections = {
            connection_id: SimpleNamespace(kind=kind)
        }
        monkeypatch.setattr(flow, "_management", lambda: management)

        async def back(step: str, reason: str) -> str:
            return reason

        monkeypatch.setattr(flow, "async_return_to_menu", back)
        result = await flow._remove_access(edit, "connection_removed")  # type: ignore[arg-type]
        management.remove.assert_called_once_with(edit)
        return result

    assert await remove("cloud", CLOUD_KIND) == "connection_removed"
    assert store.permission("entry-1", "cloud", 3) == "read_only"
    assert store.permission("entry-1", "owa", 3) == "read_write"
    assert ("entry-1", "owa") in binding.accesses
    assert await remove("owa", OPEN_WEB_API_KIND) == "connection_removed"
    assert store.permission("entry-1", "owa", 3) == "unknown"
    assert ("entry-1", "owa") not in binding.accesses


@pytest.mark.parametrize("catalogs", ["loaded", "held"])
async def test_oa_s_no_key_in_the_logs_or_the_diagnostics_of_a_loaded_entry(
    hass,
    enable_custom_integrations,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
    catalogs: str,
) -> None:
    """OA-4a-S20 (RV-OA-4a W-2, OA-I-30): an entry with an Open Web API
    access is set up and its diagnostics are made: the key appears neither
    in them nor in any log line (every logger at DEBUG), no gateway ID is in
    them, the access reports its kind and its own diagnostics, and nothing
    is sent (the row switched dark, B-101: the source would read the plant).
    Variant "held": the catalogs load only once the test waits for
    the provider, as with a slow import executor; diagnostics made right
    after the setup then fail every time (RV-FIX-TH round 6 W1)."""
    caplog.set_level(logging.DEBUG)
    open_web_api_row(monkeypatch, offered=False)
    held = hold_until_waited(
        monkeypatch, managed_open_web_api, "async_web_catalogs", hold=catalogs == "held"
    )
    calls: list[Any] = []

    async def spy(self: Any, *args: Any, **kwargs: Any) -> Any:
        calls.append(args)
        raise AssertionError("a request was sent")

    data, options = stored_entry("O")
    bindings: dict[str, Any] = data["bindings"]  # type: ignore[assignment]
    gateways = [binding["locator"]["value"] for binding in bindings.values()]
    assert gateways and all(gateways)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Heating",
        version=4,
        minor_version=KNOWN_MAX_MINOR,
        data=data,
        options=options,
    )
    entry.add_to_hass(hass)
    with patch.object(aiohttp.ClientSession, "_request", spy):
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        # The access builds its provider in the background, once its catalogs
        # are loaded in the import executor (FIX-TH R2-W4).
        runtime = entry.runtime_data.connections
        owa = next(
            key
            for key, item in runtime.snapshot.connections.items()
            if item.kind == OPEN_WEB_API_KIND
        )
        await until(
            hass,
            lambda: (
                released(held)
                and getattr(runtime.connection_driver(owa), "provider", None)
            ),
            "the access of the Open Web API built no provider",
        )
        report = await async_get_config_entry_diagnostics(hass, entry)
        text = json.dumps(report, default=str)
        await hass.config_entries.async_unload(entry.entry_id)
        await hass.async_block_till_done()
    found = report["connections"]
    accesses = [item for item in found if item.get("kind") == OPEN_WEB_API_KIND]
    assert len(accesses) == 1 and "access" in accesses[0], report["connections"]
    # The provider's own report (built while connecting, nothing asked yet).
    access = accesses[0]["access"]
    assert (access.get("phase"), access.get("permission")) == ("connecting", "unknown")
    assert MODEL_KEY not in text and MODEL_KEY not in caplog.text
    assert not any(gateway in text for gateway in gateways)
    assert calls == []


def _owner(bindings: dict[str, Any], roles: dict[str, str]) -> ManagedEntry:
    owner = ManagedEntry.__new__(ManagedEntry)
    owner.hass = Mock()
    owner._closed = False
    owner.entry = Mock()
    owner.entry.async_get_active_flows.return_value = iter(())
    options = {
        "bindings": {
            key: {"enabled": True} | ({"role": roles[key]} if key in roles else {})
            for key in bindings
        }
    }
    owner.connections = SimpleNamespace(
        pending_reauthentication=("owa",),
        snapshot=SimpleNamespace(
            connections={"owa": SimpleNamespace(kind=CLOUD_KIND)},
            bindings=bindings,
            to_options=lambda: options,
        ),
    )
    return owner


@pytest.mark.parametrize(
    ("roles", "starts"),
    [
        ({"plant-1": RESERVE_ROLE, "plant-2": RESERVE_ROLE}, False),
        ({"plant-1": RESERVE_ROLE, "plant-2": "primary"}, True),
        ({}, True),
    ],
)
def test_oa_s_an_access_with_only_reserve_bindings_starts_no_reauth(
    roles: dict[str, str], starts: bool
) -> None:
    """OA-4a-S08 (OA-RES hook): an access whose bindings all have the reserve
    role starts no reauthentication of Home Assistant; one primary binding
    (or no role, the default) does."""
    bindings = {"plant-1": _Binding("owa", "1"), "plant-2": _Binding("owa", "2")}
    owner = _owner(bindings, roles)
    owner.schedule_reauthentication()
    assert owner.entry.async_start_reauth.called is starts


async def test_oa_s_the_reauthentication_of_a_kind_without_a_brand(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-4a-S09 (RV-OA-4a K-7): the reauthentication of an access of the
    registry row of the Open Web API (a key, no brand) opens its step without
    reading a brand from the entry; while the row is switched dark (B-101)
    its step is not offered and the flow ends without reading a brand
    either."""
    row = access_types.ACCESS_TYPES[OPEN_WEB_API_KIND]
    assert (row.brands, row.driver_factory, row.reauth_step) == (
        (),
        "web_api",
        "open_web_api_reauth",
    )
    management = Mock()
    management.current.return_value.connections = {"owa": SimpleNamespace(kind=KIND)}
    monkeypatch.setattr(config_flow, "ConfigurationManagement", lambda *a: management)
    configuration = Mock()
    configuration.cloud_data.side_effect = KeyError("brand")
    monkeypatch.setattr(config_flow, "EntryConfiguration", lambda *a: configuration)
    flow = BoschBuderusConfigFlow()
    flow.hass = Mock()
    flow.context = {"source": "reauth", "connection_id": "owa"}  # type: ignore[typeddict-item]
    monkeypatch.setattr(flow, "_get_reauth_entry", lambda: SimpleNamespace(version=4))

    async def key_step() -> str:
        return "key step"

    open_web_api_row(monkeypatch, offered=False)
    dark = await flow.async_step_reauth({})
    assert dark["type"] == "abort", dark
    monkeypatch.setattr(flow, "access_step", lambda kind, purpose: key_step)
    assert await flow.async_step_reauth({}) == "key step"
    configuration.cloud_data.assert_not_called()
