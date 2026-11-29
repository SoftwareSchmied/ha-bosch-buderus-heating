"""P19b: cloud paths found by the gap analysis, read and shown.

- P19-F1: the power constraint states the cloud answers below a refused
  ``/system/powerConstraints`` take the reviewed local definitions (X117):
  names in every language, states, default enablement.
- P19-F3: the heating circuit readings of the gap list are known children of
  a refused circuit; on a room controller the night tariff is asked also when
  ``/system/energyTariff`` is refused.
- P19-F4: the software update status and report of the system, without the
  gateway ID or the update logs in a state, the diagnostics or the log.

The cycles run through the coordinator's own refresh on the anonymized cloud
inventory of my heat pump (K40RF gateway, MX400 controller) with a simulated
clock; its refused directories answer 403 as on the plant.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating.const import DOMAIN, PollingProfile
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.i18n import LANGUAGES, localize
from custom_components.bosch_buderus_heating.local_api.catalog import CATALOG
from custom_components.bosch_buderus_heating.local_only import definition_for
from custom_components.bosch_buderus_heating.local_only_pair import (
    reviewed_definition,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    RequestMetrics,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    RequestTimeout,
)
from custom_components.bosch_buderus_heating.pointt.parsers import (
    resource_error,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    CapabilityMaturity,
    capability_maturity,
    entity_enabled_by_default,
    resource_name,
    supports_entity,
)
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    build_sensor_descriptions,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_cloud_polling_plan import Clock, _capture, _patched

FAULTS_MODULE = "custom_components.bosch_buderus_heating.faults"
INTERVAL = 60.5
CONSTRAINTS = "/system/powerConstraints"
REFRIGERANT = f"{CONSTRAINTS}/affectedDomain/refrigerantCircuit"
SILENT = f"{CONSTRAINTS}/silentMode/status"
UTILITY_BLOCK = f"{CONSTRAINTS}/externalInputs/appliancePowerBlock/status"
# The sections my plant refuses (HTTP 403); its capture lists all of them.
REFUSED = (
    "/heatSources/compressor",
    "/heatSources/additionalHeater",
    "/heatSources/eHeater",
    CONSTRAINTS,
)


def _text(path: str, value: str, allowed: tuple[str, ...] = ()) -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue", allowed_values=allowed),
    )


def _constraint_paths() -> tuple[str, ...]:
    """Every power constraint state of the local API list."""
    return tuple(
        sorted(
            item.template
            for item in CATALOG
            if item.template.startswith(f"{CONSTRAINTS}/") and "{" not in item.template
        )
    )


type Answer = Resource | Callable[[str, str], BatchItemResult]


class PlantCloud:
    """My plant's capture; refused directories answer 403, scripted paths as
    set (a resource or a function of gateway and path); ``outage`` makes
    every request fail."""

    def __init__(
        self,
        clock: Clock,
        answers: dict[str, Answer] | None = None,
        refused: tuple[str, ...] = REFUSED,
    ) -> None:
        self.resources = _capture()
        self.clock = clock
        self.answers: dict[str, Answer] = dict(answers or {})
        self.refused = set(refused)
        self.outage = False
        self.batches: list[tuple[float, tuple[str, ...]]] = []
        self.gets: list[str] = []

    def answer(self, gateway: str, path: str) -> BatchItemResult:
        if (scripted := self.answers.get(path)) is not None:
            if isinstance(scripted, Resource):
                return BatchItemResult(gateway, path, 200, resource=scripted)
            return scripted(gateway, path)
        if path in self.refused:
            return BatchItemResult(gateway, path, 403, error=resource_error(path, 403))
        if path in self.resources:
            return BatchItemResult(gateway, path, 200, resource=self.resources[path])
        return BatchItemResult(gateway, path, 404, error=resource_error(path, 404))

    async def bulk(self, gateway: str, paths) -> tuple[BatchItemResult, ...]:
        self.batches.append((self.clock.now, tuple(paths)))
        self.clock.now += 0.5
        if self.outage:
            raise RequestTimeout()
        return tuple(self.answer(gateway, path) for path in paths)

    async def get(self, gateway: str, path: str, **_kwargs: Any) -> Resource:
        self.gets.append(path)
        if self.outage:
            raise RequestTimeout()
        result = self.answer(gateway, path)
        if result.resource is None:
            assert result.error is not None
            raise result.error
        return result.resource

    def reads(self, path: str, since: float = 0.0) -> int:
        return sum(path in batch for at, batch in self.batches if at >= since)

    def requested(self, since: float = 0.0) -> set[str]:
        return {path for at, batch in self.batches if at >= since for path in batch}


@contextmanager
def _plant(hass: HomeAssistant, cloud_factory: Callable[[Clock], PlantCloud]):
    clock = Clock()
    cloud = cloud_factory(clock)
    client = AsyncMock()
    client.metrics = RequestMetrics()
    client.get_resources_bulk.side_effect = cloud.bulk
    client.get_resource.side_effect = cloud.get
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)

    class FakeDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.utc()

    with ExitStack() as stack:
        for item in _patched(clock):
            stack.enter_context(item)
        stack.enter_context(patch(f"{FAULTS_MODULE}.datetime", FakeDatetime))
        coordinator = BoschBuderusDataUpdateCoordinator(
            hass,
            client,
            Gateway("gateway-1", device_type="k40"),
            entry,
            PollingProfile.STANDARD,
        )
        coordinator.update_interval = None
        yield coordinator, cloud, clock


async def _cycles(coordinator, clock: Clock, count: int, *, ok: bool = True) -> None:
    for _ in range(count):
        clock.now += INTERVAL
        await coordinator.async_refresh()
        if ok:
            assert coordinator.last_update_success


def _sensor(coordinator, path: str, value_key: str | None = None) -> BoschBuderusSensor:
    (description,) = [
        item
        for item in build_sensor_descriptions(coordinator.resources)
        if item.resource_path == path and item.value_key == value_key
    ]
    return BoschBuderusSensor(coordinator, description)


# ------------------------------------------------------------------ P19-F1


def test_every_power_constraint_state_has_its_local_definition() -> None:
    """Guard: each state of the local list has a reviewed local definition
    the cloud reading takes (the X117 definitions cover all of them)."""
    paths = _constraint_paths()
    assert len(paths) == 26
    for path in paths:
        local = definition_for(path)
        assert local is not None and local.kind == "state", path
        # The local entity of a plant with a local access stays its entity.
        assert reviewed_definition(path) is local


@pytest.mark.parametrize("path", _constraint_paths())
def test_a_cloud_state_is_named_and_enabled_like_its_local_reading(path) -> None:
    local = definition_for(path)
    assert local is not None
    assert resource_name(path, language="de") == local.names[0]
    assert resource_name(path, language="en") == local.names[1]
    for language in LANGUAGES:
        assert resource_name(path, language=language) == localize(
            language, *local.names
        )
    assert entity_enabled_by_default(path) is local.enabled
    assert capability_maturity(path) is CapabilityMaturity.UNDERSTOOD
    assert supports_entity(_text(path, "inactive"))
    (description,) = build_sensor_descriptions({path: _text(path, "inactive")})
    assert description.value_kind == "local_state"
    assert description.translation_key == local.translation_key
    assert description.device_class == "enum"
    assert description.options == list(local.options)
    assert description.entity_registry_enabled_default is local.enabled
    assert description.entity_category is None
    # The same unique ID as the generic sensor of before.
    assert description.unique_key == path.strip("/").replace("/", ":")


def test_the_translated_names_are_those_of_the_local_readings() -> None:
    # Translated, not the English fallback.
    assert resource_name(REFRIGERANT, language="cs") != resource_name(
        REFRIGERANT, language="en"
    )
    assert resource_name(UTILITY_BLOCK, language="de") == "EVU-Sperre"
    assert entity_enabled_by_default(UTILITY_BLOCK)
    assert entity_enabled_by_default(SILENT)
    assert not entity_enabled_by_default(REFRIGERANT)


@pytest.mark.parametrize(
    "resource",
    [
        Resource(
            REFRIGERANT,
            value=1.0,
            has_value=True,
            metadata=ResourceMetadata(resource_type="floatValue"),
        ),
        Resource(
            REFRIGERANT,
            value=True,
            has_value=True,
            metadata=ResourceMetadata(resource_type="booleanValue"),
        ),
    ],
)
def test_a_state_in_another_shape_gives_no_entity(resource) -> None:
    """A number is no state of these readings (the local reading is a text)."""
    assert not supports_entity(resource)
    assert build_sensor_descriptions({resource.path: resource}) == ()


def _scripted(values: dict[str, Resource]) -> Callable[[Clock], PlantCloud]:
    return lambda clock: PlantCloud(clock, dict(values))


async def test_the_states_follow_the_cloud_answers_through_real_cycles(
    hass: HomeAssistant,
) -> None:
    """The refused directory's states answer one by one: each sensor shows
    the state the local reading would show, as the answers change."""
    answers: dict[str, Resource] = {
        REFRIGERANT: _text(REFRIGERANT, "powerElecLimitation"),
        SILENT: _text(SILENT, "inactive"),
        UTILITY_BLOCK: _text(UTILITY_BLOCK, "off", ("on", "off")),
    }
    with _plant(hass, _scripted(answers)) as (coordinator, cloud, clock):
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert {REFRIGERANT, SILENT, UTILITY_BLOCK} <= set(coordinator.resources)
        domain = _sensor(coordinator, REFRIGERANT)
        silent = _sensor(coordinator, SILENT)
        block = _sensor(coordinator, UTILITY_BLOCK)
        assert domain.native_value == "power_elec_limitation"
        assert domain.options is not None and "power_elec_limitation" in domain.options
        assert silent.native_value == "inactive"
        # A declared state of the answer is a state, as for the local reading.
        assert block.native_value == "off"
        assert block.options == ["active", "inactive", "on", "off"]
        assert domain.name is not None
        # The answers change; the sensors follow with the next reads.
        cloud.answers[REFRIGERANT] = _text(REFRIGERANT, "powerGuard")
        cloud.answers[SILENT] = _text(SILENT, "active")
        await _cycles(coordinator, clock, 30)
        assert domain.native_value == "power_guard"
        assert silent.native_value == "active"
        # A state not known yet is shown as reported, like the local reading.
        cloud.answers[REFRIGERANT] = _text(REFRIGERANT, "peakShavingNew")
        await _cycles(coordinator, clock, 30)
        assert domain.native_value == "peak_shaving_new"
        assert "peak_shaving_new" in (domain.options or ())
        # A state outside the reviewed ones of an active/inactive reading:
        # unknown, never a wrong state.
        cloud.answers[SILENT] = _text(SILENT, "maybe")
        await _cycles(coordinator, clock, 30)
        assert silent.native_value is None
        await coordinator.async_shutdown()


def reference_path() -> str:
    return "/heatSources/compressor/status"


async def test_an_outage_keeps_the_states_like_every_other_reading(
    hass: HomeAssistant,
) -> None:
    """A cloud outage: the power constraint state stays and goes like any
    other cloud reading of the plant (no rule of its own)."""
    answers = {SILENT: _text(SILENT, "active")}
    with _plant(hass, _scripted(answers)) as (coordinator, cloud, clock):
        await coordinator.async_refresh()
        silent = _sensor(coordinator, SILENT)
        # Another state of the plant read in the same group.
        reference = _sensor(coordinator, reference_path())
        assert coordinator.polling_group(
            coordinator.resources[SILENT]
        ) is coordinator.polling_group(coordinator.resources[reference_path()])
        assert silent.available and silent.native_value == "active"
        cloud.outage = True
        seen: list[tuple[bool, bool]] = []
        for _ in range(40):
            await _cycles(coordinator, clock, 1, ok=False)
            seen.append((silent.available, reference.available))
            if silent.available:
                assert silent.native_value == "active"
        assert all(own == other for own, other in seen)
        assert not seen[-1][0]
        cloud.outage = False
        for _ in range(60):
            await _cycles(coordinator, clock, 1, ok=False)
            if coordinator.last_update_success and silent.available:
                break
        assert silent.available and silent.native_value == "active"
        assert reference.available
        await coordinator.async_shutdown()
