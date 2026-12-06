"""X41: the compressor status stays available from the local access.

The cloud reports the compressor status of the system
(``/heatSources/compressor/status``); the local access has no such path but
reports the refrigerant circuit status of the heat pump with the same states.
That reading stands in for the cloud's like a paired reading: the regular
entity (same unique ID and history) shows it with local values on, and while
the cloud cannot be used; the optional "(cloud)" and "(local)" entities show
each source alone. A plant with a second refrigerant circuit keeps the cloud.
"""

from __future__ import annotations

import itertools
from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating.connection_runtime import ConnectionPhase
from custom_components.bosch_buderus_heating.coordinator import SnapshotSource
from custom_components.bosch_buderus_heating.gateway_identity import GatewayNamespace
from custom_components.bosch_buderus_heating.local_selection import (
    LOCAL_STAND_INS,
    LocalSelection,
    eligible_path,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.sensor import source_entity_eligible
from tests.test_connection_runtime import settle
from tests.test_local_selection import NOW, TARGET, FakeRuntime, local
from tests.test_managed_platforms import native
from tests.test_managed_pointt import Backend, eventually, running, source_for
from tests.test_source_isolation import paired_target

STATUS = "/heatSources/compressor/status"
CIRCUIT = "/heatSources/hs1/refrigerant/status"
SECOND = "/heatSources/hs2/refrigerant/status"
STATES = ["off", "heating", "cooling", "dhw", "pool", "pool_heat", "defrost", "alarm"]
GATEWAY = "000123"
SENSOR = GATEWAY + ":heatSources:compressor:status"


def _state(path, value, *, monotonic=10.0):
    return local(
        path, value, monotonic=monotonic, type="stringValue", allowedValues=STATES
    )


def _cloud(value="heating", **changes):
    from datetime import timedelta

    from custom_components.bosch_buderus_heating.coordinator import (
        Freshness,
        ResourceSnapshot,
    )

    return ResourceSnapshot(
        Resource(
            STATUS,
            value=value,
            has_value=True,
            metadata=ResourceMetadata(
                resource_type="stringValue", unit=None, allowed_values=tuple(STATES)
            ),
        ),
        changes.pop("available", True),
        NOW - timedelta(minutes=2),
        freshness=changes.pop("freshness", Freshness.FRESH),
    )


# ------------------------------------------------------------- the selection


def test_the_refrigerant_circuit_status_stands_in_for_the_compressor_status() -> None:
    assert LOCAL_STAND_INS[STATUS] == CIRCUIT
    assert eligible_path(STATUS)
    selection = LocalSelection(FakeRuntime([_state(CIRCUIT, "dhw")]), TARGET)
    shown = selection.select(STATUS, _cloud("heating"))
    assert shown.resource.value == "dhw"
    assert shown.source is SnapshotSource.LOCAL and shown.available
    # Shown in the cloud entity's shape (its declared states stay).
    assert shown.resource.path == STATUS
    assert shown.resource.metadata.allowed_values == tuple(STATES)
    # The optional "(local)" entity shows the local reading alone.
    assert selection.local_only(STATUS, _cloud("heating")).resource.value == "dhw"


def test_a_second_refrigerant_circuit_keeps_the_cloud() -> None:
    selection = LocalSelection(
        FakeRuntime([_state(CIRCUIT, "dhw"), _state(SECOND, "off")]), TARGET
    )
    snapshot = _cloud("heating")
    assert selection.select(STATUS, snapshot) is snapshot
    assert selection.local_only(STATUS, snapshot) is None


def test_a_state_the_cloud_does_not_declare_keeps_the_cloud() -> None:
    selection = LocalSelection(FakeRuntime([_state(CIRCUIT, "standby")]), TARGET)
    snapshot = _cloud("heating")
    assert selection.select(STATUS, snapshot) is snapshot


class _LastRuntime(FakeRuntime):
    """Also the last readings of the local access (expired or failed ones)."""

    def __init__(self, observations=(), last=(), **kwargs):
        super().__init__(observations, **kwargs)
        self.last = list(last)

    def local_state(self, binding_id):
        state = super().local_state(binding_id)
        if state is not None:
            state.last_observations = tuple(self.last)
        return state


def test_a_second_circuit_whose_reading_expired_still_keeps_the_cloud() -> None:
    runtime = _LastRuntime([_state(CIRCUIT, "dhw")], last=[_state(SECOND, "off")])
    selection = LocalSelection(runtime, TARGET)
    snapshot = _cloud("heating")
    assert selection.select(STATUS, snapshot) is snapshot


def test_a_second_circuit_once_seen_keeps_the_cloud_for_good() -> None:
    runtime = FakeRuntime([_state(CIRCUIT, "dhw"), _state(SECOND, "off")])
    selection = LocalSelection(runtime, TARGET)
    snapshot = _cloud("heating")
    assert selection.select(STATUS, snapshot) is snapshot
    # The second circuit's reading is gone (a failed read, not searched yet).
    runtime.observations = [_state(CIRCUIT, "dhw", monotonic=12.0)]
    with selection.update_pass():
        assert selection.select(STATUS, snapshot) is snapshot


def test_with_the_option_off_the_cloud_comes_first_while_it_answers() -> None:
    selection = LocalSelection(
        FakeRuntime([_state(CIRCUIT, "defrost")], enabled=False), TARGET
    )
    snapshot = _cloud("heating")
    assert selection.select(STATUS, snapshot, without_cloud=lambda: False) is snapshot
    shown = selection.select(STATUS, snapshot, without_cloud=lambda: True)
    assert shown.resource.value == "defrost"


def test_a_changed_circuit_status_updates_the_compressor_status() -> None:
    runtime = FakeRuntime([_state(CIRCUIT, "heating", monotonic=10.0)])
    selection = LocalSelection(runtime, TARGET)
    selection.changed()
    runtime.observations = [_state(CIRCUIT, "dhw", monotonic=11.0)]
    assert selection.changed()
    assert STATUS in selection.changed_paths
    assert CIRCUIT in selection.changed_paths


def test_the_compressor_status_gets_its_optional_source_entities() -> None:
    description = SimpleNamespace(resource_path=STATUS, value_kind="value")
    assert source_entity_eligible(description)


# ------------------------------------------------- real cycles of an entry


# P82: passes of local readings at once; the pacing has tests of its own.
pytestmark = pytest.mark.usefixtures(
    "socket_enabled", "enable_custom_integrations", "local_passes_at_once"
)


@pytest.fixture(autouse=True)
def loaded_integration(hass):
    from custom_components.bosch_buderus_heating.const import DOMAIN

    hass.config.components.add(DOMAIN)


class StatusBackend(Backend):
    """The cloud reports the compressor status of the system."""

    def __init__(self):
        super().__init__()
        self.compressor = "heating"

    def resource(self, gateway, path):
        if path == "/heatSources":
            return {"references": [{"id": "/heatSources/compressor"}]}
        if path == "/heatSources/compressor":
            return {"references": [{"id": STATUS}]}
        if path == STATUS:
            return {
                "id": STATUS,
                "type": "stringValue",
                "value": self.compressor,
                "allowedValues": STATES,
                "writeable": False,
            }
        return super().resource(gateway, path)


def _configure(local_values: bool):
    def configure(data, options):
        target, _ = paired_target(data, options)
        options["targets"][target]["local_values"] = local_values

    return configure


_TIMES = itertools.count(10.0)


def _publish(owner, value):
    runtime = owner.connections
    context = runtime._contexts["local"]
    runtime._local_states["local"] = SimpleNamespace(
        context=context.identity_context(GatewayNamespace.K40_LOCAL),
        current_observations=(_state(CIRCUIT, value, monotonic=next(_TIMES)),),
    )
    runtime._notify()


def _shown(hass, owner):
    entity = native(owner, "sensor", SENSOR)
    state = hass.states.get(entity.entity_id) if entity else None
    return (state.state, state.attributes.get("source")) if state else (None, None)


async def test_a_lost_sign_in_keeps_the_compressor_status_from_the_local_access(
    hass,
) -> None:
    backend = StatusBackend()
    async with running(hass, backend, configure=_configure(True)) as (
        _,
        cloud,
        owner,
        _,
    ):
        await owner.start_platforms()
        await eventually(lambda: native(owner, "sensor", SENSOR))
        sensor = native(owner, "sensor", SENSOR)
        _publish(owner, "dhw")
        await eventually(lambda: _shown(hass, owner) == ("dhw", "local"))
        coordinator = source_for(owner, GATEWAY)
        coordinator._request_reauthentication()
        await eventually(
            lambda: (
                owner.connections.connection_phase(cloud)
                is ConnectionPhase.AUTH_REQUIRED
            )
        )
        await settle(hass)
        # The same entity, available, following the local access.
        assert native(owner, "sensor", SENSOR) is sensor
        _publish(owner, "defrost")
        await eventually(lambda: _shown(hass, owner) == ("defrost", "local"))


async def test_with_the_option_off_it_follows_the_cloud_until_the_cloud_fails(
    hass,
) -> None:
    backend = StatusBackend()
    async with running(hass, backend, configure=_configure(False)) as (
        _,
        _,
        owner,
        _,
    ):
        await owner.start_platforms()
        await eventually(lambda: native(owner, "sensor", SENSOR))
        _publish(owner, "dhw")
        await eventually(lambda: _shown(hass, owner) == ("heating", "cloud"))
        coordinator = source_for(owner, GATEWAY)
        # A real cycle the cloud answers with a server error.
        backend.status[GATEWAY] = 503
        coordinator._next_update = dict.fromkeys(coordinator._poll_intervals, 0)
        await coordinator.async_refresh()
        await eventually(lambda: coordinator.cloud_unavailable())
        coordinator.async_update_listeners()
        await eventually(lambda: _shown(hass, owner) == ("dhw", "local"))
        # The cloud answers again: it is followed again.
        backend.status.pop(GATEWAY)
        backend.compressor = "cooling"
        coordinator._circuit_open_until = coordinator._cloud_backoff_until = 0.0
        coordinator._next_update = dict.fromkeys(coordinator._poll_intervals, 0)
        await coordinator.async_refresh()
        await eventually(lambda: _shown(hass, owner) == ("cooling", "cloud"))
