"""Tests for config-entry setup and token persistence."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import (
    _consolidate_logical_devices,
    _enable_new_default_entities,
    _remove_retired_entities,
    _remove_unselected_gateway_entries,
    async_migrate_entry,
    async_setup_entry,
    async_unload_entry,
    enable_promoted_defaults,
)
from custom_components.bosch_buderus_heating.const import (
    CONF_ACCESS_TOKEN,
    CONF_BRAND,
    CONF_GATEWAY_IDS,
    DOMAIN,
)
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.data import (
    tokens_from_data,
    tokens_to_data,
)
from custom_components.bosch_buderus_heating.ha_compat import device_by_identifier
from custom_components.bosch_buderus_heating.pointt import (
    AuthTokens,
    Brand,
    Gateway,
    RefreshTokenRejected,
    Resource,
    ResourceMetadata,
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.startup_data import StartupSession
from tests.ha_test_helpers import MockConfigEntry


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={
            CONF_BRAND: Brand.BUDERUS.value,
            CONF_GATEWAY_IDS: ["gateway-one"],
            **tokens_to_data(AuthTokens("access", "refresh", expires_at=4000.0)),
        },
    )
    entry.add_to_hass(hass)
    return entry


@pytest.mark.parametrize(
    "reset",
    [
        "automatic_retry",
        "reload",
        "options",
        pytest.param("credentials", id="access_data"),
        "explicit_retry_reload",
        "runtime_removed",
    ],
)
async def test_startup_session_lifetime_and_account_brake(hass, reset):
    from homeassistant.config_entries import ConfigEntryState

    from custom_components.bosch_buderus_heating.pointt import BatchItemResult

    entry = _entry(hass)
    entry._async_set_state(hass, ConfigEntryState.SETUP_IN_PROGRESS, None)
    product = "/devices/synthetic/productName"
    metadata = Resource(
        product,
        value="MX400",
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue"),
    )
    fast = Resource("/heatSources/actualModulation", value=1, has_value=True)

    async def discover(client, gateway_id, *, startup_data, **kwargs):
        startup_data.begin_discovery()
        startup_data.schedule(product, 2, advertised=True)
        return {fast.path: fast}

    with (
        patch(
            "custom_components.bosch_buderus_heating.PointTClient.get_gateways",
            AsyncMock(return_value=(Gateway("gateway-one"),)),
        ),
        patch(
            "custom_components.bosch_buderus_heating.coordinator.async_discover_resources",
            side_effect=discover,
        ),
        patch(
            "custom_components.bosch_buderus_heating.coordinator.fault_resource_candidates",
            return_value=(),
        ),
        patch(
            "custom_components.bosch_buderus_heating.PointTClient.get_resources_bulk",
            AsyncMock(
                return_value=(
                    BatchItemResult("gateway-one", product, 200, resource=metadata),
                )
            ),
        ) as bulk,
        patch(
            "custom_components.bosch_buderus_heating.async_setup_notifications",
            AsyncMock(return_value=()),
        ),
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            AsyncMock(side_effect=[ConfigEntryNotReady("retry"), None, None]),
        ),
    ):
        with pytest.raises(ConfigEntryNotReady):
            await async_setup_entry(hass, entry)
        original = entry.runtime_data.startup
        original_manager = entry.runtime_data.token_manager
        assert isinstance(original, StartupSession)
        assert not original.setup_complete
        timestamp = original.gateway("gateway-one").reads[product].last_success
        brake = entry.runtime_data.client.backoff
        if reset == "reload":
            original.mark_setup_complete()
        elif reset == "runtime_removed":
            original.detach()
            del entry.runtime_data
        elif reset == "options":
            hass.config_entries.async_update_entry(entry, options={"test_change": True})
        elif reset == "credentials":
            hass.config_entries.async_update_entry(
                entry,
                data={
                    **entry.data,
                    **tokens_to_data(
                        AuthTokens("different", "different-refresh", expires_at=4000.0)
                    ),
                },
            )
        elif reset == "explicit_retry_reload":
            entry._async_set_state(hass, ConfigEntryState.SETUP_RETRY, None)
            assert not original.closed
            entry._async_set_state(hass, ConfigEntryState.NOT_LOADED, None)
            assert original.closed
        entry._async_set_state(hass, ConfigEntryState.SETUP_IN_PROGRESS, None)
        assert await async_setup_entry(hass, entry)
        assert entry.runtime_data.client.backoff is brake
        current = entry.runtime_data.startup
        assert (entry.runtime_data.token_manager is original_manager) is (
            reset != "credentials"
        )
        assert (current is original) is (reset == "automatic_retry")
        if reset == "automatic_retry":
            assert bulk.await_count == 1
            snapshot = entry.runtime_data.coordinators[0].data[product]
            assert snapshot.last_success == timestamp
            assert snapshot.resource == metadata
        else:
            assert bulk.await_count == 2
        current.detach()


async def test_entry_setup_selects_gateways_and_persists_rotated_keys(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    refreshed = AuthTokens("new-access", "new-refresh", expires_at=9000.0)
    with (
        patch(
            "custom_components.bosch_buderus_heating.PointTClient.get_gateways",
            AsyncMock(return_value=(Gateway("gateway-one"), Gateway("not-selected"))),
        ),
        patch(
            "custom_components.bosch_buderus_heating.OAuthClient.refresh",
            AsyncMock(return_value=refreshed),
        ),
        patch(
            "custom_components.bosch_buderus_heating.coordinator."
            "BoschBuderusDataUpdateCoordinator.async_config_entry_first_refresh",
            AsyncMock(),
        ),
        patch.object(
            hass.config_entries,
            "async_forward_entry_setups",
            AsyncMock(),
        ),
    ):
        assert await async_setup_entry(hass, entry)
        assert [item.gateway_id for item in entry.runtime_data.gateways] == [
            "gateway-one"
        ]
        assert (
            await entry.runtime_data.token_manager.get_access_token(force_refresh=True)
            == "new-access"
        )

    assert entry.data[CONF_ACCESS_TOKEN] == "new-access"
    with patch.object(
        hass.config_entries,
        "async_unload_platforms",
        AsyncMock(return_value=True),
    ):
        assert await async_unload_entry(hass, entry)


async def test_setup_retries_retain_account_rate_limit(hass: HomeAssistant) -> None:
    entry = _entry(hass)
    response = AsyncMock()
    response.status = 429
    response.headers = {"Retry-After": "3600"}
    response.__aenter__.return_value = response
    session = Mock()
    session._middlewares = ()
    session.request.return_value = response
    with (
        patch(
            "custom_components.bosch_buderus_heating.async_get_clientsession",
            return_value=session,
        ),
        patch(
            "custom_components.bosch_buderus_heating.OAuthClient.refresh",
            AsyncMock(
                return_value=AuthTokens("access", "refresh", expires_at=4_000_000_000)
            ),
        ),
    ):
        with pytest.raises(ConfigEntryNotReady):
            await async_setup_entry(hass, entry)
        backoff = entry.runtime_data.client.backoff
        with pytest.raises(ConfigEntryNotReady):
            await async_setup_entry(hass, entry)
        assert entry.runtime_data.client.backoff is backoff
    session.request.assert_called_once()


async def test_entry_setup_maps_authentication_failure(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    with (
        patch(
            "custom_components.bosch_buderus_heating.PointTClient.get_gateways",
            AsyncMock(side_effect=RefreshTokenRejected("rejected")),
        ),
        pytest.raises(ConfigEntryAuthFailed),
    ):
        await async_setup_entry(hass, entry)


async def test_entry_setup_rejects_invalid_saved_data(hass: HomeAssistant) -> None:
    entry = MockConfigEntry(domain=DOMAIN, data={CONF_GATEWAY_IDS: []})
    entry.add_to_hass(hass)
    with pytest.raises(ConfigEntryAuthFailed):
        await async_setup_entry(hass, entry)


async def test_entry_setup_retries_missing_or_unavailable_gateway(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    with (
        patch(
            "custom_components.bosch_buderus_heating.PointTClient.get_gateways",
            AsyncMock(return_value=()),
        ),
        pytest.raises(ConfigEntryNotReady),
    ):
        await async_setup_entry(hass, entry)

    with (
        patch(
            "custom_components.bosch_buderus_heating.PointTClient.get_gateways",
            AsyncMock(side_effect=ServiceUnavailable()),
        ),
        pytest.raises(ConfigEntryNotReady),
    ):
        await async_setup_entry(hass, entry)


async def test_entry_publishes_runtime_before_first_refresh_failure(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    with (
        patch(
            "custom_components.bosch_buderus_heating.PointTClient.get_gateways",
            AsyncMock(return_value=(Gateway("gateway-one"),)),
        ),
        patch(
            "custom_components.bosch_buderus_heating.coordinator."
            "BoschBuderusDataUpdateCoordinator.async_config_entry_first_refresh",
            AsyncMock(side_effect=ConfigEntryNotReady("discovery failed")),
        ),
        pytest.raises(ConfigEntryNotReady),
    ):
        await async_setup_entry(hass, entry)

    assert entry.runtime_data.gateways == (Gateway("gateway-one"),)
    assert len(entry.runtime_data.coordinators) == 1


@pytest.mark.parametrize(
    "bad_data",
    [
        {},
        {CONF_ACCESS_TOKEN: "access", "expires_at": True},
        {
            CONF_ACCESS_TOKEN: "access",
            "expires_at": 1.0,
            "refresh_token": 3,
        },
        {
            CONF_ACCESS_TOKEN: "access",
            "expires_at": 1.0,
            "scope": ["openid", 3],
        },
        {
            CONF_ACCESS_TOKEN: "access",
            "expires_at": 1.0,
            "token_type": 3,
        },
    ],
)
def test_key_data_validation(bad_data: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        tokens_from_data(bad_data)


async def test_entry_migration_merges_preview_logical_devices(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    legacy = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "gateway-one", "heating_circuit", "hc1")},
        name="Heizkreis 1 alt",
    )
    replacement = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "gateway-one:heating_circuit:hc1")},
        name="Heizkreis 1",
    )
    entity = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:heatingCircuits:hc1:status",
        config_entry=entry,
        device_id=legacy.id,
    )

    assert await async_migrate_entry(hass, entry)

    assert entry.version == 4
    assert entity_registry.async_get(entity.entity_id).device_id == replacement.id
    assert device_registry.async_get(legacy.id) is None


async def test_entry_migration_updates_legacy_device_in_place(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    device_registry = dr.async_get(hass)
    legacy = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "gateway-one", "hot_water_circuit", "dhw1")},
        name="Warmwasser",
    )

    assert await async_migrate_entry(hass, entry)

    migrated = device_registry.async_get(legacy.id)
    assert migrated is not None
    assert migrated.identifiers == {(DOMAIN, "gateway-one:hot_water_circuit:dhw1")}


async def test_entry_migration_rejects_unknown_future_version(
    hass: HomeAssistant,
) -> None:
    entry = MockConfigEntry(domain=DOMAIN, version=5)
    entry.add_to_hass(hass)

    assert not await async_migrate_entry(hass, entry)


def test_logical_devices_are_consolidated_without_changing_entities(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    logical = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "gateway-one:heating_circuit:hc1")},
        name="Heizkreis 1",
    )
    entity = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:heatingCircuits:hc1:operationMode",
        config_entry=entry,
        device_id=logical.id,
    )
    coordinator = BoschBuderusDataUpdateCoordinator(
        hass,
        AsyncMock(),
        Gateway("gateway-one", device_type="k40"),
        entry,
    )

    _consolidate_logical_devices(hass, entry, (coordinator,))

    gateway = device_by_identifier(
        device_registry, (DOMAIN, "gateway-one"), entry.entry_id
    )
    assert gateway is not None
    assert entity_registry.async_get(entity.entity_id).device_id == gateway.id
    assert device_registry.async_get(logical.id) is None


def test_deselected_gateway_registry_entries_are_removed(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    device_registry = dr.async_get(hass)
    entity_registry = er.async_get(hass)
    selected = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "gateway-one")},
        name="Selected",
    )
    removed = device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "gateway-two")},
        name="Removed",
    )
    selected_entity = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:status",
        config_entry=entry,
        device_id=selected.id,
    )
    removed_entity = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-two:status",
        config_entry=entry,
        device_id=removed.id,
    )
    metrics = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{entry.entry_id}:request_metrics:total",
        config_entry=entry,
    )
    metrics = entity_registry.async_update_entity(
        metrics.entity_id,
        name="My request counter",
        icon="mdi:counter",
        disabled_by=None,
    )

    _remove_unselected_gateway_entries(hass, entry, frozenset({"gateway-one"}))

    assert entity_registry.async_get(selected_entity.entity_id) is not None
    assert entity_registry.async_get(removed_entity.entity_id) is None
    assert entity_registry.async_get(metrics.entity_id) == metrics
    assert device_registry.async_get(selected.id) is not None
    assert device_registry.async_get(removed.id) is None


def test_observed_vendor_entities_are_retired_from_registry(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    entity_registry = er.async_get(hass)
    observed = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:heatSources:vendorExtension:detail",
        config_entry=entry,
    )
    verified = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:heatSources:actualModulation",
        config_entry=entry,
    )
    coordinator = SimpleNamespace(
        gateway=Gateway("gateway-one"),
        resources={
            "/heatSources/vendorExtension": Resource(
                path="/heatSources/vendorExtension", value={"detail": 1}
            ),
            "/heatSources/actualModulation": Resource(
                path="/heatSources/actualModulation", value=20, has_value=True
            ),
        },
    )

    _remove_retired_entities(hass, entry, (coordinator,))

    assert entity_registry.async_get(observed.entity_id) is None
    assert entity_registry.async_get(verified.entity_id) is not None


def test_retirement_keeps_known_programs_and_removes_obsolete_entities(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    entity_registry = er.async_get(hass)
    duplicate = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:heatSources:numberOfStarts",
        config_entry=entry,
    )
    empty_program = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:heatingCircuits:hc1:switchPrograms:A",
        config_entry=entry,
    )
    empty_name = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:heatingCircuits:hc1:name",
        config_entry=entry,
    )
    direct_electricity = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:heatSources:emon:totalConsumption:electricity",
        config_entry=entry,
    )
    retained = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:gateway:system_pressure",
        config_entry=entry,
    )
    program_resource = Resource(
        path="/heatingCircuits/hc1/switchPrograms/A",
        metadata=ResourceMetadata(resource_type="switchProgram", writable=True),
    )
    name_resource = Resource(path="/heatingCircuits/hc1/name", has_value=True)
    coordinator = SimpleNamespace(
        gateway=Gateway("gateway-one"),
        resources={
            program_resource.path: program_resource,
            name_resource.path: name_resource,
        },
    )

    _remove_retired_entities(hass, entry, (coordinator,))

    assert entity_registry.async_get(duplicate.entity_id) is not None
    assert entity_registry.async_get(empty_program.entity_id) is not None
    assert entity_registry.async_get(empty_name.entity_id) is None
    assert entity_registry.async_get(direct_electricity.entity_id) is None
    assert entity_registry.async_get(retained.entity_id) is not None


def test_new_defaults_enable_only_integration_disabled_entities(
    hass: HomeAssistant,
) -> None:
    entry = _entry(hass)
    entity_registry = er.async_get(hass)
    promoted = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:heatSources:hs1:workingTime:total",
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    user_disabled = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:heatSources:hs1:numberOfStarts:total",
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.USER,
    )
    resources = {
        "/heatSources/hs1/workingTime": Resource(
            path="/heatSources/hs1/workingTime",
            values=({"total": 3600},),
        ),
        "/heatSources/hs1/numberOfStarts": Resource(
            path="/heatSources/hs1/numberOfStarts",
            values=({"total": 12},),
        ),
    }
    coordinator = SimpleNamespace(
        gateway=Gateway("gateway-one"),
        resources=resources,
    )

    _enable_new_default_entities(hass, entry, (coordinator,))

    assert entity_registry.async_get(promoted.entity_id).disabled_by is None
    assert (
        entity_registry.async_get(user_disabled.entity_id).disabled_by
        is er.RegistryEntryDisabler.USER
    )


def test_new_defaults_stay_disabled_without_enabling_new_entities(
    hass: HomeAssistant,
) -> None:
    """With "enable new entities" switched off nothing is enabled."""
    entry = _entry(hass)
    hass.config_entries.async_update_entry(entry, pref_disable_new_entities=True)
    entity_registry = er.async_get(hass)
    promoted = entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:heatSources:hs1:workingTime:total",
        config_entry=entry,
        disabled_by=er.RegistryEntryDisabler.INTEGRATION,
    )
    coordinator = SimpleNamespace(
        gateway=Gateway("gateway-one"),
        resources={
            "/heatSources/hs1/workingTime": Resource(
                path="/heatSources/hs1/workingTime",
                values=({"total": 3600},),
            )
        },
    )

    _enable_new_default_entities(hass, entry, (coordinator,))

    assert (
        entity_registry.async_get(promoted.entity_id).disabled_by
        is er.RegistryEntryDisabler.INTEGRATION
    )


def test_a_failing_promotion_logs_only_the_error_class(hass, caplog) -> None:
    """ERR-9: the error text stays out of the log; the view still starts."""
    entry = _entry(hass)
    coordinator = SimpleNamespace(config_entry=entry, hass=hass)
    with patch(
        "custom_components.bosch_buderus_heating._enable_promoted_local_only",
        side_effect=RuntimeError("account@example.invalid"),
    ):
        enable_promoted_defaults(coordinator)
    errors = [record for record in caplog.records if record.levelname == "ERROR"]
    assert [record.getMessage() for record in errors] == [
        "Newly enabled default entities could not be enabled (RuntimeError)"
    ]
    assert errors[0].exc_info is None
    # The traceback follows at debug level only.
    details = [record for record in caplog.records if record.exc_info]
    assert [record.levelname for record in details] == ["DEBUG"]


async def test_device_migration_never_merges_into_another_config_entry(hass):
    entry = _entry(hass)
    other_entry = MockConfigEntry(domain=DOMAIN)
    other_entry.add_to_hass(hass)
    registry = dr.async_get(hass)
    identifier = (DOMAIN, "gateway-one:heating_circuit:hc1")
    foreign = registry.async_get_or_create(
        config_entry_id=other_entry.entry_id, identifiers={identifier}
    )
    legacy = registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, "gateway-one", "heating_circuit", "hc1")},
    )
    assert await async_migrate_entry(hass, entry)
    if hasattr(registry, "async_get_device_by_identifier"):
        migrated = registry.async_get_device_by_identifier(identifier, entry.entry_id)
        assert migrated is not None and migrated.id == legacy.id
    else:
        # Older releases keep identifiers globally unique: the legacy device
        # keeps its identifier instead of colliding with the other entry.
        assert registry.async_get(legacy.id).identifiers == legacy.identifiers
    owner = registry.async_get(foreign.id)
    if hasattr(owner, "config_entry_id"):
        assert owner.config_entry_id == other_entry.entry_id
    else:
        assert owner.config_entries == {other_entry.entry_id}


@pytest.mark.parametrize("per_source", [False, True])
def test_global_start_counter_registry_is_independent(
    hass: HomeAssistant, per_source: bool
) -> None:
    """Keep the global counter regardless of another source's presence."""
    entry = _entry(hass)
    registry = er.async_get(hass)
    global_counter = registry.async_get_or_create(
        "sensor",
        DOMAIN,
        "gateway-one:heatSources:numberOfStarts",
        config_entry=entry,
    )
    path = "/heatSources/numberOfStarts"
    resources = {
        path: Resource(
            path=path,
            value=1234,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue", unit="other"),
        )
    }
    if per_source:
        source_path = "/heatSources/hs1/numberOfStarts"
        resources[source_path] = Resource(
            path=source_path,
            value=1234,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue", unit="other"),
        )
    coordinator = SimpleNamespace(gateway=Gateway("gateway-one"), resources=resources)

    _remove_retired_entities(hass, entry, (coordinator,))

    assert registry.async_get(global_counter.entity_id) is not None


def _setup_stores(started, done, *, budget_error=None, pause_error=None):
    """Stand-ins for the stores async_setup loads; all must start together."""
    together = asyncio.Event()
    settled: list[str] = []

    def load(name, error=None):
        async def run(*_args):
            started.append(name)
            if len(started) == 3:
                together.set()
            try:
                await asyncio.wait_for(together.wait(), 5)
                if error is not None:
                    raise error
                done.append(name)
            finally:
                settled.append(name)

        return run

    budget = SimpleNamespace(initialize=load("budget", budget_error))

    async def journal_step(*_args):
        # The journal reads pauses from the budget: after it, also failed.
        assert "budget" in settled
        done.append("journal")

    journal = SimpleNamespace(records=journal_step, initialize=journal_step)
    package = "custom_components.bosch_buderus_heating"
    return (
        patch(
            f"{package}.cloud_pause_store",
            return_value=SimpleNamespace(async_initialize=load("pauses", pause_error)),
        ),
        patch(
            f"{package}.counter_source_store",
            return_value=SimpleNamespace(async_initialize=load("counters")),
        ),
        patch(f"{package}.local_budget_manager", return_value=budget),
        patch(f"{package}.enrollment_journal", return_value=journal),
        patch(f"{package}.async_setup_holiday_ui", AsyncMock()),
        patch(f"{package}.async_setup_controls_ui", AsyncMock()),
        patch(f"{package}.local_identity.install_local_support"),
        patch(f"{package}.update_load.install_update_load"),
    )


async def test_integration_setup_loads_independent_stores_side_by_side(
    hass: HomeAssistant,
) -> None:
    """O64: pauses, counters and local access storage load in parallel."""
    from contextlib import ExitStack

    from custom_components.bosch_buderus_heating import async_setup

    started: list[str] = []
    done: list[str] = []
    with ExitStack() as stack:
        for item in _setup_stores(started, done):
            stack.enter_context(item)
        assert await async_setup(hass, {})
    assert sorted(started) == ["budget", "counters", "pauses"]
    assert sorted(done) == ["budget", "counters", "journal", "journal", "pauses"]


async def test_integration_setup_keeps_error_handling_per_store(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    from contextlib import ExitStack

    from custom_components.bosch_buderus_heating import async_setup
    from custom_components.bosch_buderus_heating.local_budget import LocalBudgetError

    # Unreadable local pauses: a warning, the other stores and the journal
    # still load.
    started: list[str] = []
    done: list[str] = []
    with ExitStack() as stack:
        for item in _setup_stores(started, done, budget_error=LocalBudgetError("x")):
            stack.enter_context(item)
        assert await async_setup(hass, {})
    assert sorted(done) == ["counters", "journal", "journal", "pauses"]
    assert "The pauses of the local access could not be read" in caplog.text
    assert "could not be reconciled" not in caplog.text
    # An unexpected error still fails the set-up, after the others loaded.
    started.clear()
    done.clear()
    with ExitStack() as stack:
        for item in _setup_stores(started, done, pause_error=RuntimeError("boom")):
            stack.enter_context(item)
        with pytest.raises(RuntimeError, match="boom"):
            await async_setup(hass, {})
    assert sorted(done) == ["budget", "counters", "journal", "journal"]
