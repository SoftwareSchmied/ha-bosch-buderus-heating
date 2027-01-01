"""P21: state of each access in the dialog and the explicit connection test."""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import connection_status as status
from custom_components.bosch_buderus_heating.connection_runtime import ConnectionPhase
from custom_components.bosch_buderus_heating.local_state import LocalCondition
from custom_components.bosch_buderus_heating.managed_entry import ManagedEntry
from custom_components.bosch_buderus_heating.pointt import (
    AccessTokenRejected,
    RateLimited,
    RequestTimeout,
    Resource,
    ResourceMetadata,
)
from tests.helpers.cloud_kind import open_web_api_row
from tests.test_validity import _coordinator


@pytest.fixture(autouse=True, params=(False, True), ids=("one_cloud", "choice"))
def offered(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> bool:
    """The status texts of one kind of cloud (the Open Web API switched dark)
    and, as shipped, with a choice of clouds (the Open Web API offered):
    OA-UX-21 then adds the mode of each system, also for a plant of the app
    account without a key (RV-ON-3 K5)."""
    open_web_api_row(monkeypatch, offered=request.param)
    return bool(request.param)


CLOUD, LAN = "cloud", "lan"
# The gateway of the plant of the doubles (synthetic; "…0123" in the texts).
GATEWAY = "000123"
LOCATOR = {"namespace": "pointt_gateway", "value": GATEWAY}
TRANSLATIONS = (
    Path(__file__).parents[1] / "custom_components/bosch_buderus_heating/translations"
)


async def outcome_text(hass: HomeAssistant, entry, key: str) -> str:
    """The text of the page the test outcome opens, as the frontend fills it."""
    code, values = await status.test_connection(hass, entry, key)
    assert code in status.TEST_CODES
    data = json.loads(
        (TRANSLATIONS / f"{hass.config.language}.json").read_text("utf-8")
    )
    return data["options"]["step"][f"connection_test_{code}"]["description"].format(
        **values
    )


class Runtime:
    def __init__(
        self, hass, *, cloud_phase=ConnectionPhase.READY, local=None, paused=0.0
    ):
        self.snapshot = SimpleNamespace(
            connections={
                CLOUD: SimpleNamespace(
                    kind="singlekey_cloud",
                    icom=False,
                    to_data=lambda: {"brand": "bosch"},
                ),
                LAN: SimpleNamespace(
                    kind="k40_local",
                    icom=False,
                    unknown_access=None,
                    to_data=lambda: {"endpoint": {"host": "192.0.2.10"}},
                ),
            },
            bindings={
                "b-cloud": SimpleNamespace(
                    connection_id=CLOUD,
                    target_id="t",
                    adapter="pointt",
                    to_data=lambda: {"locator": LOCATOR},
                ),
                "b-lan": SimpleNamespace(
                    connection_id=LAN,
                    target_id="t",
                    adapter="k40_local",
                    to_data=lambda: {"locator": LOCATOR},
                ),
            },
            targets={
                "t": SimpleNamespace(
                    kind="pointt_object", to_data=lambda: {"identities": [LOCATOR]}
                )
            },
            # The stored options (entry_with gives those of its entry).
            to_options=dict,
        )
        self.phases = {CLOUD: cloud_phase, LAN: ConnectionPhase.READY}
        self.source_phases = {}
        self.client = SimpleNamespace(get_gateways=AsyncMock(return_value=("a", "b")))
        self.cloud_driver = SimpleNamespace(
            backoff=SimpleNamespace(remaining=paused), client=self.client
        )
        self.coordinator = _coordinator(
            hass,
            Resource(
                "/heatSources/returnTemperature",
                value=30.0,
                has_value=True,
                metadata=ResourceMetadata(resource_type="floatValue", unit="C"),
            ),
        )
        self.local = local
        self.local_driver = SimpleNamespace(
            test_connection=AsyncMock(return_value=("ok", 12))
        )

    def connection_phase(self, key):
        return self.phases[key]

    def source_phase(self, key):
        return self.source_phases.get(key, ConnectionPhase.READY)

    def connection_driver(self, key):
        return self.cloud_driver if key == CLOUD else None

    def source_data(self, key):
        return self.coordinator if key == "b-cloud" else None

    def local_state(self, key):
        return self.local if key == "b-lan" else None

    def source_driver(self, key):
        return self.local_driver if key == "b-lan" else None


def entry_with(runtime, *, local_values=True, cloud_enabled=True):
    owner = ManagedEntry.__new__(ManagedEntry)
    owner.connections = runtime
    entry = SimpleNamespace(
        runtime_data=owner,
        options={
            "connections": {
                CLOUD: {"enabled": cloud_enabled, "polling_profile": "cloud_friendly"},
                LAN: {"enabled": True, "local_interval": 60},
            },
            "targets": {"t": {"local_values": local_values}},
        },
    )
    # The stored configuration the plant view reads (plant_access, the mode
    # of OA-UX-21): the options of the entry with both bindings switched on.
    runtime.snapshot.to_options = lambda: {
        **entry.options,
        "bindings": {"b-cloud": {"enabled": True}, "b-lan": {"enabled": True}},
    }
    return entry


def ready_local():
    return SimpleNamespace(
        condition=LocalCondition.READY,
        current_observations=[SimpleNamespace(observed_at=datetime.now(UTC))],
        resources=[SimpleNamespace(available=True), SimpleNamespace(available=False)],
    )


def label(hass, entry, key, number):
    return status.connection_label(
        hass,
        entry,
        key,
        entry.runtime_data.connections.snapshot.connections[key],
        number,
    )


# ------------------------------------------------------- 1A: state shown


async def test_labels_name_kind_and_state_but_no_brand(hass: HomeAssistant) -> None:
    hass.config.language = "de"
    runtime = Runtime(hass, local=ready_local())
    entry = entry_with(runtime)
    assert label(hass, entry, CLOUD, 1) == "Cloud-Zugang (1): verbunden"
    assert label(hass, entry, LAN, 2) == "LAN · 192.0.2.10 (2): verbunden"
    assert "bosch" not in label(hass, entry, CLOUD, 1).casefold()
    hass.config.language = "en"
    assert label(hass, entry, CLOUD, 1) == "Cloud access (1): connected"
    runtime.client.get_gateways.assert_not_awaited()  # opening never requests


@pytest.mark.parametrize(
    ("phase", "paused", "enabled", "expected"),
    [
        (ConnectionPhase.AUTH_REQUIRED, 0.0, True, "Anmeldung nötig"),
        (ConnectionPhase.READY, 600.0, True, "pausiert bis "),
        (ConnectionPhase.UNAVAILABLE, 0.0, True, "nicht erreichbar"),
        (ConnectionPhase.CONNECTING, 0.0, True, "startet"),
        (ConnectionPhase.READY, 0.0, False, "deaktiviert"),
    ],
)
async def test_cloud_states(
    hass: HomeAssistant, phase, paused, enabled, expected
) -> None:
    hass.config.language = "de"
    entry = entry_with(
        Runtime(hass, cloud_phase=phase, paused=paused), cloud_enabled=enabled
    )
    assert expected in label(hass, entry, CLOUD, 1)


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        (LocalCondition.PAUSED, "pausiert"),
        (LocalCondition.AUTH_REQUIRED, "Anmeldung nötig"),
        (LocalCondition.CERTIFICATE_CHANGED, "Zertifikat geändert"),
        (LocalCondition.UNAVAILABLE, "nicht erreichbar"),
    ],
)
async def test_local_states(hass: HomeAssistant, condition, expected) -> None:
    hass.config.language = "de"
    local = ready_local()
    local.condition = condition
    entry = entry_with(Runtime(hass, local=local))
    assert expected in label(hass, entry, LAN, 2)


@pytest.mark.parametrize(
    ("problem", "expected"),
    [("resource_forbidden", "Zugriff verweigert"), ("timeout", "nicht erreichbar")],
)
async def test_a_refused_local_access_is_shown_as_denied(
    hass: HomeAssistant, problem, expected
) -> None:
    """P39: the gateway answers, but refuses access."""
    hass.config.language = "de"
    local = ready_local()
    local.condition = LocalCondition.UNAVAILABLE
    local.problem = problem
    entry = entry_with(Runtime(hass, local=local))
    assert expected in label(hass, entry, LAN, 2)


async def test_not_loaded_without_a_running_owner(hass: HomeAssistant) -> None:
    hass.config.language = "en"
    entry = SimpleNamespace(runtime_data=None, options={})
    connection = SimpleNamespace(kind="singlekey_cloud", to_data=dict)
    assert status.connection_label(hass, entry, CLOUD, connection, 1) == (
        "Cloud access (1): not loaded"
    )


async def test_menu_description_from_existing_state(hass: HomeAssistant) -> None:
    hass.config.language = "de"
    runtime = Runtime(hass, local=ready_local())
    entry = entry_with(runtime)
    cloud = status.connection_description(hass, entry, CLOUD)
    assert cloud.startswith("Zustand: verbunden.")
    assert "Letzte erfolgreiche Cloud-Abfrage:" in cloud and "noch keine" not in cloud
    assert "Abfrageprofil: Cloud-schonend." in cloud
    lan = status.connection_description(hass, entry, LAN)
    assert "Lokal verfügbare Werte: 1 von 2." in lan
    assert "Zielintervall für Livewerte: 60 s." in lan
    assert "Lokale Werte für vorhandene Entitäten: ein." in lan
    runtime.client.get_gateways.assert_not_awaited()


async def test_on_3_k5_the_status_line_names_the_mode_of_an_app_plant(
    hass: HomeAssistant, offered: bool
) -> None:
    """ON-3-K K5 (RV-ON-3, OA-UX-21, AK-62): as shipped, with the Open Web API
    offered, the status line of each access names the mode of its system
    also for a plant of the app account without a key: app account and
    local (AL) on both accesses, the app account alone (A) once the local
    access is switched off. With the Open Web API dark it names none."""
    runtime = Runtime(hass, local=ready_local())
    entry = entry_with(runtime)
    texts = [status.connection_description(hass, entry, key) for key in (CLOUD, LAN)]
    if not offered:
        assert not [text for text in texts if "Operating mode" in text], texts
        return
    line = "Operating mode: …0123: app account and local."
    assert all(text.endswith(line) for text in texts), texts
    entry.options["connections"][LAN]["enabled"] = False
    cloud = status.connection_description(hass, entry, CLOUD)
    assert cloud.endswith("Operating mode: …0123: app account."), cloud
    hass.config.language = "de"
    german = status.connection_description(hass, entry, CLOUD)
    assert german.endswith("Betriebsart: …0123: App-Konto."), german


# --------------------------------------------------- 2A: explicit test


async def test_cloud_test_reads_once_and_reports(hass: HomeAssistant) -> None:
    hass.config.language = "de"
    runtime = Runtime(hass)
    result = await outcome_text(hass, entry_with(runtime), CLOUD)
    assert result.startswith("In Ordnung") and "2 Gateway(s)" in result
    runtime.client.get_gateways.assert_awaited_once()


async def test_cloud_test_sends_nothing_during_a_pause(hass: HomeAssistant) -> None:
    hass.config.language = "de"
    runtime = Runtime(hass, paused=900.0)
    result = await outcome_text(hass, entry_with(runtime), CLOUD)
    assert result.startswith("Nicht getestet: Abfragen sind pausiert bis")
    runtime.client.get_gateways.assert_not_awaited()


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (AccessTokenRejected("x"), "Anmeldung nötig"),
        (RateLimited(120), "pausiert"),
        (RequestTimeout("x"), "Nicht erreichbar"),
    ],
)
async def test_cloud_test_failures(hass: HomeAssistant, error, expected) -> None:
    hass.config.language = "de"
    runtime = Runtime(hass)
    runtime.client.get_gateways.side_effect = error
    assert expected in await outcome_text(hass, entry_with(runtime), CLOUD)


async def test_local_test_uses_the_running_source(hass: HomeAssistant) -> None:
    hass.config.language = "de"
    runtime = Runtime(hass, local=ready_local())
    entry = entry_with(runtime)
    assert (await outcome_text(hass, entry, LAN)).startswith(
        "In Ordnung, Antwort nach 12 ms."
    )
    runtime.local_driver.test_connection.return_value = ("other_gateway", 30)
    assert "anderes Gateway" in await outcome_text(hass, entry, LAN)
    # Not reachable: with the tip on a fixed address, unlike the cloud.
    runtime.local_driver.test_connection.return_value = ("unreachable", 40)
    text = await outcome_text(hass, entry, LAN)
    assert text.startswith("Nicht erreichbar: Keine Antwort (40 ms).")
    assert "DHCP-Reservierung" in text
    runtime.local_driver.test_connection.return_value = ("odd code!", 5)
    assert await status.test_connection(hass, entry, LAN) == (
        "error",
        {"kind": "unknown"},
    )


async def test_no_test_for_a_disabled_access(hass: HomeAssistant) -> None:
    hass.config.language = "en"
    runtime = Runtime(hass)
    result = await outcome_text(hass, entry_with(runtime, cloud_enabled=False), CLOUD)
    assert result.startswith("Not tested: the access is not running")
    runtime.client.get_gateways.assert_not_awaited()


@pytest.mark.parametrize(
    ("problem", "expected"),
    [
        (None, "ok"),
        ("local_identity_conflict", "other_gateway"),
        ("auth_required", "auth_required"),
        ("certificate_changed", "certificate_changed"),
        ("paused", "paused"),
        ("request_timeout", "unreachable"),
        ("busy", "busy"),
    ],
)
async def test_local_source_maps_read_results(problem, expected) -> None:
    from custom_components.bosch_buderus_heating.local_read import ReadResult, ReadState
    from custom_components.bosch_buderus_heating.managed_local import LocalSource

    binding = SimpleNamespace(
        to_data=lambda: {"locator": {"namespace": "k40_local", "value": "gw"}}
    )
    source = LocalSource(SimpleNamespace(closed=False), "b", binding)
    assert await source.test_connection() == ("not_running", 0)
    source.context = SimpleNamespace(configuration_current=True)

    async def read(request, **_options):
        state = ReadState.SUCCESS if problem is None else ReadState.ACCESS_ERROR
        return ReadResult(request, state, problem=problem)

    source.client = SimpleNamespace(read=read)
    result, millis = await source.test_connection()
    assert result == expected and millis >= 0


# -------------------------------------------------- 4A: debug logging


async def test_source_change_is_logged_at_debug_level(caplog) -> None:
    from custom_components.bosch_buderus_heating.local_selection import LocalSelection
    from tests.test_local_selection import RETURN, TARGET, FakeRuntime, cloud, local

    runtime = FakeRuntime([local(RETURN, 31.5)])
    selection = LocalSelection(runtime, TARGET)
    snapshot = cloud(RETURN, 30.0)
    caplog.set_level(
        logging.DEBUG, "custom_components.bosch_buderus_heating.local_selection"
    )
    selection.select(RETURN, snapshot)
    runtime.observations = []
    selection.select(RETURN, snapshot)
    messages = [record.getMessage() for record in caplog.records]
    assert messages == [
        "Paired reading return_temperature is now shown from the cloud access"
    ]
    assert all(record.levelno == logging.DEBUG for record in caplog.records)
    assert "30" not in messages[0] and "31" not in messages[0]


def test_times_show_the_date_when_not_today(freezer) -> None:
    # D48: a fixed time, so the first minute after midnight never fails.
    # 11:00 UTC stays on one local date for every offset from -12 to +14 h.
    freezer.move_to("2026-11-10T11:00:00+00:00")
    assert len(status._clock(datetime.now(UTC) - timedelta(minutes=1))) == 5
    assert len(status._clock(datetime.now(UTC) - timedelta(days=2))) == 16


# ------------------------------------------------------ review follow-ups


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ("source_unavailable", "nicht erreichbar"),
        ("coordinator_failed", "nicht erreichbar"),
        ("all_disabled", "keiner Anlage zugeordnet"),
        ("idle", "keiner Anlage zugeordnet"),
        ("no_coordinator", "startet"),
    ],
)
async def test_cloud_state_follows_its_appliances(
    hass: HomeAssistant, change, expected
) -> None:
    hass.config.language = "de"
    runtime = Runtime(hass)
    if change == "source_unavailable":
        runtime.source_phases["b-cloud"] = ConnectionPhase.UNAVAILABLE
    elif change == "coordinator_failed":
        runtime.coordinator.last_update_success = False
    elif change == "all_disabled":
        runtime.source_phases["b-cloud"] = ConnectionPhase.DISABLED
    elif change == "idle":
        runtime.phases[CLOUD] = ConnectionPhase.IDLE
    else:
        runtime.coordinator = None
    assert expected in label(hass, entry_with(runtime), CLOUD, 1)


async def test_cloud_last_success_survives_a_failing_read(hass: HomeAssistant) -> None:
    from dataclasses import replace

    hass.config.language = "de"
    runtime = Runtime(hass)
    for path, item in tuple(runtime.coordinator.data.items()):
        runtime.coordinator.data[path] = replace(item, available=False)
    text = status.connection_description(hass, entry_with(runtime), CLOUD)
    assert "noch keine" not in text


async def test_cloud_test_names_known_causes_without_a_request(
    hass: HomeAssistant,
) -> None:
    from custom_components.bosch_buderus_heating.pointt.exceptions import SourceStopped

    hass.config.language = "de"
    runtime = Runtime(hass, cloud_phase=ConnectionPhase.AUTH_REQUIRED)
    result = await outcome_text(hass, entry_with(runtime), CLOUD)
    assert "Erneut anmelden" in result
    runtime.client.get_gateways.assert_not_awaited()
    runtime = Runtime(hass)
    runtime.client.get_gateways.side_effect = SourceStopped()
    assert (await outcome_text(hass, entry_with(runtime), CLOUD)).startswith(
        "Nicht getestet: Der Zugang läuft gerade nicht"
    )


async def test_rate_limit_without_retry_after_uses_the_pause(
    hass: HomeAssistant,
) -> None:
    hass.config.language = "de"
    runtime = Runtime(hass)

    async def limited():
        runtime.cloud_driver.backoff.remaining = 600.0
        raise RateLimited(None)

    runtime.client.get_gateways.side_effect = limited
    result = await outcome_text(hass, entry_with(runtime), CLOUD)
    assert result.startswith("Nicht getestet: Abfragen sind pausiert bis")


@pytest.mark.parametrize(
    ("condition", "expected"),
    [
        (LocalCondition.AUTH_REQUIRED, "Lokalen Zugang ändern"),
        (LocalCondition.CERTIFICATE_CHANGED, "Zertifikat des Geräts"),
        (LocalCondition.PAUSED, "pausiert bis"),
    ],
)
async def test_local_test_names_known_causes_without_a_request(
    hass: HomeAssistant, condition, expected
) -> None:
    hass.config.language = "de"
    local = ready_local()
    local.condition = condition
    runtime = Runtime(hass, local=local)
    runtime.local_driver.service = SimpleNamespace(
        snapshot=lambda: SimpleNamespace(gateway_pause_seconds=300.0)
    )
    result = await outcome_text(hass, entry_with(runtime), LAN)
    assert expected in result
    runtime.local_driver.test_connection.assert_not_awaited()


async def test_local_state_before_the_first_publication(hass: HomeAssistant) -> None:
    hass.config.language = "de"
    runtime = Runtime(hass, local=None)
    assert "startet" in label(hass, entry_with(runtime), LAN, 2)
    runtime.source_phases["b-lan"] = ConnectionPhase.UNAVAILABLE
    assert "nicht erreichbar" in label(hass, entry_with(runtime), LAN, 2)


async def test_local_last_answer_also_while_paused(hass: HomeAssistant) -> None:
    hass.config.language = "de"
    local = ready_local()
    local.condition = LocalCondition.PAUSED
    local.last_observations = local.current_observations
    local.current_observations = []
    text = status.connection_description(
        hass, entry_with(Runtime(hass, local=local)), LAN
    )
    assert "noch keine" not in text


async def test_local_test_survives_a_closed_source() -> None:
    import asyncio

    from custom_components.bosch_buderus_heating.managed_local import LocalSource

    binding = SimpleNamespace(
        to_data=lambda: {"locator": {"namespace": "k40_local", "value": "gw"}}
    )
    source = LocalSource(SimpleNamespace(closed=False), "b", binding)
    source.context = SimpleNamespace(configuration_current=True)

    async def read(request, **_options):
        raise asyncio.CancelledError

    source.client = SimpleNamespace(read=read)
    assert await source.test_connection() == ("not_running", 0)


async def test_switching_the_option_off_is_logged(caplog) -> None:
    from custom_components.bosch_buderus_heating.local_selection import LocalSelection
    from tests.test_local_selection import RETURN, TARGET, FakeRuntime, cloud, local

    runtime = FakeRuntime([local(RETURN, 31.5)])
    selection = LocalSelection(runtime, TARGET)
    snapshot = cloud(RETURN, 30.0)
    caplog.set_level(
        logging.DEBUG, "custom_components.bosch_buderus_heating.local_selection"
    )
    selection.select(RETURN, snapshot)
    runtime.snapshot.enabled = False
    selection.select(RETURN, snapshot)
    assert [record.getMessage() for record in caplog.records] == [
        "Paired reading return_temperature is now shown from the cloud access"
    ]


async def test_options_dialog_shows_state_and_offers_the_test(
    hass, enable_custom_integrations
) -> None:
    from tests.test_connection_runtime import entry_for
    from tests.test_managed_connections import choose_connection

    hass.config.language = "en"
    entry, cloud, _ = entry_for(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "connections"}
    )
    # The accesses are a menu with their labels and a way back; each entry
    # has a translation that shows its label (a placeholder).
    options = result["menu_options"]
    labels = [
        result["description_placeholders"][step]
        for step in options
        if step.startswith("connection_open_")
    ]
    assert options[-1] == "back"
    assert any(item.startswith("Cloud access (") for item in labels)
    assert not any("bosch" in item.casefold() for item in labels)
    hass.config_entries.options.async_abort(result["flow_id"])

    result = await choose_connection(hass, entry, cloud)
    assert result["menu_options"][0] == "connection_test"
    assert result["description_placeholders"]["status"].startswith("State: ")
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"next_step_id": "connection_test"}
    )
    # The outcome is a page with a fixed text in the profile language.
    assert result["step_id"] == "connection_test_not_running"
    assert result["description_placeholders"] == {}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["step_id"] == "connection"


async def test_sign_in_wins_over_a_pause_and_an_appliance_can_report_it(
    hass: HomeAssistant,
) -> None:
    hass.config.language = "de"
    runtime = Runtime(hass, paused=600.0)
    runtime.source_phases["b-cloud"] = ConnectionPhase.AUTH_REQUIRED
    assert "Anmeldung nötig" in label(hass, entry_with(runtime), CLOUD, 1)


async def test_no_test_for_an_access_without_appliances(hass: HomeAssistant) -> None:
    hass.config.language = "en"
    runtime = Runtime(hass)
    runtime.source_phases["b-cloud"] = ConnectionPhase.DISABLED
    result = await outcome_text(hass, entry_with(runtime), CLOUD)
    assert result.startswith("Not tested: the access is not running")
    runtime.client.get_gateways.assert_not_awaited()


# ---------------------------------- accounts with a wallbox or air conditioner only


def _managed(kind, *, ok=True):
    from custom_components.bosch_buderus_heating.managed_aircon import (
        ManagedAirconCoordinator,
    )
    from custom_components.bosch_buderus_heating.managed_wallbox import (
        ManagedWallboxCoordinator,
    )

    coordinator = (
        ManagedWallboxCoordinator if kind == "wallbox" else ManagedAirconCoordinator
    ).__new__(
        ManagedWallboxCoordinator if kind == "wallbox" else ManagedAirconCoordinator
    )
    coordinator.last_update_success = ok
    coordinator.data = None
    return coordinator


@pytest.mark.parametrize("kind", ["wallbox", "aircon"])
@pytest.mark.parametrize(
    ("ok", "expected"), [(True, "verbunden"), (False, "nicht erreichbar")]
)
async def test_cloud_account_without_heat_pump_is_not_starting(
    hass: HomeAssistant, kind, ok, expected
) -> None:
    hass.config.language = "de"
    runtime = Runtime(hass)
    runtime.coordinator = _managed(kind, ok=ok)
    assert expected in label(hass, entry_with(runtime), CLOUD, 1)
    assert "startet" not in label(hass, entry_with(runtime), CLOUD, 1)


def _bacon_access(error=None):
    from custom_components.bosch_buderus_heating.managed_bacon import (
        BaconDeviceAccess,
    )

    access = BaconDeviceAccess.__new__(BaconDeviceAccess)
    access.account = SimpleNamespace(error=error)
    return access


class WithSecondCloud(Runtime):
    """One account with a heat pump (optional) and two second-cloud devices."""

    def __init__(self, hass, *, heat_pump, error=None):
        super().__init__(hass)
        bindings = {
            "b-bacon-1": SimpleNamespace(connection_id=CLOUD, target_id="t1"),
            "b-bacon-2": SimpleNamespace(connection_id=CLOUD, target_id="t2"),
        }
        if heat_pump:
            bindings["b-cloud"] = SimpleNamespace(connection_id=CLOUD, target_id="t")
        self.snapshot.bindings = bindings
        self.access = {"b-bacon-1": _bacon_access(error), "b-bacon-2": _bacon_access()}

    def source_data(self, key):
        return self.access.get(key, self.coordinator if key == "b-cloud" else None)


@pytest.mark.parametrize("heat_pump", [False, True])
async def test_second_cloud_devices_do_not_keep_the_account_starting(
    hass: HomeAssistant, heat_pump
) -> None:
    entry = entry_with(WithSecondCloud(hass, heat_pump=heat_pump))
    assert status.access_status(entry, CLOUD).state == "connected"


async def test_a_failed_second_cloud_account_is_not_reachable(
    hass: HomeAssistant,
) -> None:
    runtime = WithSecondCloud(hass, heat_pump=False, error="connection")
    assert status.access_status(entry_with(runtime), CLOUD).state == "unreachable"


def icom_runtime(hass, local=None):
    runtime = Runtime(hass, local=local)
    runtime.snapshot.connections[LAN].to_data = lambda: {
        "endpoint": {"host": "192.0.2.10"},
        "icom_access": {"version": 1},
    }
    return runtime


@pytest.mark.parametrize(
    ("result", "code", "words"),
    [
        ("auth_required", "auth_icom", "Change iCom access data"),
        ("other_gateway", "other_gateway_icom", "Change iCom access data"),
    ],
)
async def test_an_icom_access_names_its_own_dialog_entry(
    hass: HomeAssistant, result, code, words
) -> None:
    hass.config.language = "en"
    runtime = icom_runtime(hass, ready_local())
    runtime.local_driver.test_connection.return_value = (result, 30)
    entry = entry_with(runtime)
    assert (await status.test_connection(hass, entry, LAN))[0] == code
    assert words in await outcome_text(hass, entry, LAN)
    assert "Change local access" not in await outcome_text(hass, entry, LAN)
    # Another local access keeps its pages.
    other = Runtime(hass, local=ready_local())
    other.local_driver.test_connection.return_value = (result, 30)
    assert (await status.test_connection(hass, entry_with(other), LAN))[0] in (
        "auth_local",
        "other_gateway",
    )


# ------------------------------------------- #166: a LAN access read in full


class TreeRuntime(Runtime):
    """The LAN access reads the whole system for the system's view (an iCom
    system without a cloud, or with its cloud access switched off)."""

    def __init__(self, hass, *, view=None, handover=None, tree=True):
        super().__init__(hass, local=ready_local())
        self.view = view
        self.handover = handover
        self.local_driver.tree_mode = lambda: tree

    def target_views(self):
        return {} if self.view is None else {"t": self.view}

    def tree_handover(self, target_id):
        return self.handover if target_id == "t" else None


def tree_view(*readings):
    return SimpleNamespace(
        reads_gateway_tree=True,
        data={
            f"/path{number}": SimpleNamespace(available=available, last_success=when)
            for number, (available, when) in enumerate(readings)
        },
    )


EARLY = datetime(2026, 12, 6, 20, 0, tzinfo=UTC)
LATE = datetime(2026, 12, 6, 21, 0, tzinfo=UTC)


@pytest.mark.parametrize("held", [False, True])
def test_a_lan_access_read_in_full_counts_the_readings_of_the_view(hass, held):
    view = tree_view((True, EARLY), (True, LATE), (False, EARLY))
    runtime = TreeRuntime(hass, **({"handover": view} if held else {"view": view}))
    runtime.local.current_observations = []
    entry = entry_with(runtime)
    current = status.access_status(entry, LAN)
    assert (current.state, current.known, current.available) == ("connected", 3, 2)
    assert current.last_success == LATE
    assert current.reads_tree is True
    assert status.tree_readings(runtime, LAN) == status.TreeReadings(3, 2, LATE)
    text = status.connection_description(hass, entry, LAN)
    assert "Values available locally: 2 of 3." in text
    assert "This access reads the whole system at fixed intervals." in text
    assert "Target interval" not in text


@pytest.mark.parametrize("other", [False, True])
def test_a_lan_access_read_in_full_before_its_view_counts_nothing(hass, other):
    # No view yet, or only one that does not read the whole system.
    runtime = TreeRuntime(hass, view=tree_view((True, LATE)) if other else None)
    if other:
        runtime.view.reads_gateway_tree = False
    entry = entry_with(runtime)
    current = status.access_status(entry, LAN)
    # Not the counts of its own readings: it reads only the gateway's ID.
    assert (current.known, current.available, current.reads_tree) == (0, 0, True)
    assert current.last_success is not None  # its own answer
    assert status.tree_readings(runtime, LAN) == status.TreeReadings(0, 0, None)
    text = status.connection_description(hass, entry, LAN)
    assert "Values available locally" not in text
    assert "This access reads the whole system at fixed intervals." in text


def test_a_lan_access_read_in_full_counts_the_view_before_its_own_state(hass):
    """Nothing published by the access yet: the menu already says, like its
    dialog, that the access reads the whole system."""
    runtime = TreeRuntime(hass, view=tree_view((True, LATE), (False, EARLY)))
    runtime.local = None
    entry = entry_with(runtime)
    current = status.access_status(entry, LAN)
    assert current == status.AccessStatus(
        "starting", last_success=LATE, available=1, known=2, reads_tree=True
    )
    text = status.connection_description(hass, entry, LAN)
    assert "This access reads the whole system at fixed intervals." in text
    assert "Target interval" not in text


@pytest.mark.parametrize("driver", ["own_readings", "no_tree_mode"])
def test_a_lan_access_with_its_own_readings_counts_them(hass, driver):
    view = tree_view((True, LATE))
    runtime = TreeRuntime(hass, view=view, tree=False)
    if driver == "no_tree_mode":
        # A K30/K40 access: never reads for a view of the whole system.
        del runtime.local_driver.tree_mode
    entry = entry_with(runtime)
    current = status.access_status(entry, LAN)
    assert (current.known, current.available, current.reads_tree) == (2, 1, False)
    assert status.tree_readings(runtime, LAN) is None
    text = status.connection_description(hass, entry, LAN)
    assert "Values available locally: 1 of 2." in text
    assert "Target interval for live values: 60 s." in text
    assert "fixed intervals" not in text


def test_a_runtime_without_views_keeps_the_own_readings(hass):
    runtime = Runtime(hass, local=ready_local())
    runtime.local_driver.tree_mode = lambda: True
    current = status.access_status(entry_with(runtime), LAN)
    assert (current.known, current.available) == (2, 1)
    assert status.tree_readings(runtime, LAN) is None
    assert status.tree_readings(None, LAN) is None
