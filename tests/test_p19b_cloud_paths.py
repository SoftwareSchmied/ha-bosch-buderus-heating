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

import json
import logging
from collections.abc import Callable
from contextlib import ExitStack, contextmanager
from datetime import datetime
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating.const import DOMAIN, PollingProfile
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.diagnostics import _gateway_diagnostics
from custom_components.bosch_buderus_heating.discovery import (
    DiscoveryDiagnostics,
    async_discover_resources,
)
from custom_components.bosch_buderus_heating.discovery_inventory import (
    resource_from_data,
    resource_to_data,
    stored_resource,
)
from custom_components.bosch_buderus_heating.i18n import LANGUAGES, localize
from custom_components.bosch_buderus_heating.local_api.catalog import CATALOG
from custom_components.bosch_buderus_heating.local_only import (
    definition_for,
    native_value,
)
from custom_components.bosch_buderus_heating.local_only_pair import (
    _cloud,
    reviewed_definition,
)
from custom_components.bosch_buderus_heating.pointt import (
    BatchItemResult,
    Gateway,
    RequestMetrics,
    Resource,
    ResourceMetadata,
    ResourceReference,
)
from custom_components.bosch_buderus_heating.pointt.exceptions import (
    RequestTimeout,
    ResourceNotFound,
)
from custom_components.bosch_buderus_heating.pointt.parsers import (
    parse_resource,
    resource_error,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    CapabilityMaturity,
    PollGroup,
    capability_maturity,
    entity_enabled_by_default,
    poll_group,
    resource_name,
    supports_entity,
)
from custom_components.bosch_buderus_heating.sensor import (
    BoschBuderusSensor,
    build_sensor_descriptions,
)
from custom_components.bosch_buderus_heating.state_twins import control_unique_id
from custom_components.bosch_buderus_heating.system_update import (
    MAX_MODULES,
    REPORT_PATH,
    STATUS_PATH,
    report_attributes,
    report_state,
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


def test_the_silent_mode_state_says_state_next_to_its_switch() -> None:
    """The cloud reading of the silent mode is the state of the setting the
    silent mode switch writes, like the local reading (K-E3)."""
    for unique_id in (
        f"gw:{SILENT.strip('/').replace('/', ':')}",
        f"gw:local_only:{SILENT.strip('/').replace('/', ':')}",
    ):
        assert control_unique_id(unique_id) == "gw:system:silentMode:enabled:control"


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
        # With a local access the local entity shows the cloud reading as its
        # second source by the same rules: the same state.
        local = definition_for(UTILITY_BLOCK)
        assert local is not None
        paired = _cloud(coordinator, coordinator.data[UTILITY_BLOCK])
        assert native_value(local, paired) == "off"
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


# ------------------------------------------------------------------ P19-F3

HC_NEW = (
    "/targetSupplyTemp",
    "/heatingFlowSetpoint",
    "/actualSupplyTemp",
    "/cooling/humiditySync",
)
NIGHT = tuple(
    f"/system/energyTariff/night/electricity/{leaf}"
    for leaf in ("enable", "price", "startTime", "endTime")
)


class TreeCloud:
    """Directories answer with their listed children; ``refused`` answer
    403, ``answers`` as given, everything else 404."""

    def __init__(
        self,
        tree: dict[str, tuple[str, ...]],
        refused: set[str],
        answers: dict[str, Answer] | None = None,
    ) -> None:
        self.tree = tree
        self.refused = refused
        self.answers = dict(answers or {})
        self.batches: list[tuple[str, ...]] = []
        self.gets: list[str] = []

    def answer(self, gateway: str, path: str) -> BatchItemResult:
        if (scripted := self.answers.get(path)) is not None:
            if isinstance(scripted, Resource):
                return BatchItemResult(gateway, path, 200, resource=scripted)
            return scripted(gateway, path)
        if path in self.refused:
            return BatchItemResult(gateway, path, 403, error=resource_error(path, 403))
        if path in self.tree:
            return BatchItemResult(
                gateway,
                path,
                200,
                resource=Resource(
                    path,
                    references=tuple(
                        ResourceReference(child) for child in self.tree[path]
                    ),
                    metadata=ResourceMetadata(resource_type="refEnum"),
                ),
            )
        return BatchItemResult(gateway, path, 404, error=resource_error(path, 404))

    async def bulk(self, gateway: str, paths) -> tuple[BatchItemResult, ...]:
        self.batches.append(tuple(paths))
        return tuple(self.answer(gateway, path) for path in paths)

    async def get(self, gateway: str, path: str, **_kwargs: Any) -> Resource:
        self.gets.append(path)
        raise ResourceNotFound(path, 404)

    def requested(self) -> list[str]:
        return [path for batch in self.batches for path in batch]

    def client(self) -> AsyncMock:
        client = AsyncMock()
        client.get_resources_bulk.side_effect = self.bulk
        client.get_resource.side_effect = self.get
        return client


async def test_a_refused_heating_circuit_has_the_new_readings_read() -> None:
    """No readable sibling lists them: the known children of the kind are
    read directly, the four readings of the gap list among them, once."""
    cloud = TreeCloud(
        {"/heatingCircuits": ("/heatingCircuits/hc1",)}, {"/heatingCircuits/hc1"}
    )
    report = DiscoveryDiagnostics()
    await async_discover_resources(
        cloud.client(), "gateway", roots=("/heatingCircuits",), diagnostics=report
    )
    reads = cloud.requested()
    for suffix in HC_NEW:
        assert reads.count(f"/heatingCircuits/hc1{suffix}") == 1, suffix
    assert set(report.direct_probes["/heatingCircuits/hc1"].paths) >= {
        f"/heatingCircuits/hc1{suffix}" for suffix in HC_NEW
    }
    # Within the bound of one circuit; 404 everywhere gives no single read.
    assert len(report.direct_probes["/heatingCircuits/hc1"].paths) <= 64
    assert not cloud.gets


async def test_a_refused_cooling_directory_has_its_humidity_sync_read() -> None:
    cloud = TreeCloud(
        {
            "/heatingCircuits": ("/heatingCircuits/hc1",),
            "/heatingCircuits/hc1": ("/heatingCircuits/hc1/cooling",),
        },
        {"/heatingCircuits/hc1/cooling"},
    )
    await async_discover_resources(
        cloud.client(), "gateway", roots=("/heatingCircuits",)
    )
    assert "/heatingCircuits/hc1/cooling/humiditySync" in cloud.requested()


async def test_a_readable_sibling_keeps_the_reads_as_before() -> None:
    """hc1 answers and does not list the new readings: a refused hc2 reads
    its known children (the new ones among them), hc1 none of them."""
    cloud = TreeCloud(
        {
            "/heatingCircuits": ("/heatingCircuits/hc1", "/heatingCircuits/hc2"),
            "/heatingCircuits/hc1": ("/heatingCircuits/hc1/operationMode",),
        },
        {"/heatingCircuits/hc2"},
    )
    await async_discover_resources(
        cloud.client(), "gateway", roots=("/heatingCircuits",)
    )
    reads = cloud.requested()
    assert "/heatingCircuits/hc2/targetSupplyTemp" in reads
    assert "/heatingCircuits/hc1/targetSupplyTemp" not in reads


def _number(path: str, value: float = 35.5, unit: str = "C") -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit=unit),
    )


def test_the_new_circuit_readings_follow_the_existing_rules() -> None:
    """The supply targets are named temperature sensors (X123,
    ``test_p47_gap_readings``); the humidity sync outside a room controller
    stays a generic sensor; the short name of the supply temperature is the
    circuit's supply temperature."""
    circuit = "/heatingCircuits/hc1"
    resources = {
        f"{circuit}/targetSupplyTemp": _number(f"{circuit}/targetSupplyTemp"),
        f"{circuit}/heatingFlowSetpoint": _number(f"{circuit}/heatingFlowSetpoint"),
        f"{circuit}/cooling/humiditySync": _text(
            f"{circuit}/cooling/humiditySync", "true"
        ),
        f"{circuit}/actualSupplyTemp": _number(f"{circuit}/actualSupplyTemp"),
    }
    found = {item.resource_path: item for item in build_sensor_descriptions(resources)}
    for path in (f"{circuit}/targetSupplyTemp", f"{circuit}/heatingFlowSetpoint"):
        assert found[path].value_kind == "value"
        assert found[path].device_class == "temperature"
        assert found[path].entity_registry_enabled_default
    assert found[f"{circuit}/cooling/humiditySync"].value_kind == "unknown_flag"
    supply = found[f"{circuit}/actualSupplyTemp"]
    assert supply.entity_registry_enabled_default
    assert supply.unique_key == "heatingCircuits:hc1:actualSupplyTemperature"


@pytest.mark.parametrize("evidence", [("zones",), ()])
async def test_the_night_tariff_is_asked_below_a_refused_tariff_directory(
    evidence,
) -> None:
    """On a room controller the night tariff leaves are read when
    /system/energyTariff is refused, also when the controller is recognised
    only after the refusal (by its zone, without evidence beforehand)."""
    # Without evidence beforehand, the zone comes one level later than the
    # refused directory.
    zones: dict[str, tuple[str, ...]] = {
        "/zones": ("/zones/group",),
        "/zones/group": ("/zones/zn1",),
        "/zones/zn1": (),
    }
    cloud = TreeCloud(
        {"/system": ("/system/energyTariff",), **({} if evidence else zones)},
        {"/system/energyTariff"},
    )
    await async_discover_resources(
        cloud.client(),
        "gateway",
        roots=("/system",) if evidence else ("/system", "/zones"),
        rrc_evidence=evidence,
    )
    if not evidence:
        position = {
            path: index for index, batch in enumerate(cloud.batches) for path in batch
        }
        assert position["/zones/zn1"] > position["/system/energyTariff"]
    reads = cloud.requested()
    for path in NIGHT:
        assert reads.count(path) == 1, path
    position = {
        path: index for index, batch in enumerate(cloud.batches) for path in batch
    }
    assert all(position[path] > position["/system/energyTariff"] for path in NIGHT)


async def test_no_night_tariff_without_a_room_controller() -> None:
    cloud = TreeCloud({"/system": ("/system/energyTariff",)}, {"/system/energyTariff"})
    await async_discover_resources(cloud.client(), "gateway", roots=("/system",))
    assert not set(NIGHT) & set(cloud.requested())


@pytest.mark.parametrize("status", [403, 500, 404])
async def test_a_missing_night_tariff_leaf_leaves_nothing(status) -> None:
    """A controller without the leaf: nothing, no single read."""
    cloud = TreeCloud(
        {"/system": ("/system/energyTariff",)},
        {"/system/energyTariff"},
        {
            path: (
                lambda gateway, item: BatchItemResult(
                    gateway, item, status, error=resource_error(item, status)
                )
            )
            for path in NIGHT
        },
    )
    found = await async_discover_resources(
        cloud.client(), "gateway", roots=("/system",), rrc_evidence=("zones",)
    )
    assert not set(NIGHT) & set(found)
    assert not cloud.gets


async def test_a_refused_circuit_on_my_plant_through_real_cycles(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture
) -> None:
    """My plant with its heating circuit refused: the new readings are read
    once in the discovery, never while running, no notice, no warning."""
    caplog.set_level(logging.WARNING)
    circuit = "/heatingCircuits/hc1"

    def factory(clock: Clock) -> PlantCloud:
        return PlantCloud(clock, refused=(*REFUSED, circuit))

    with _plant(hass, factory) as (coordinator, cloud, clock):
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        for suffix in HC_NEW:
            assert cloud.reads(f"{circuit}{suffix}") == 1, suffix
        start = clock.now
        await _cycles(coordinator, clock, 30)
        assert not {f"{circuit}{suffix}" for suffix in HC_NEW} & cloud.requested(start)
        assert not [
            issue
            for (domain, _), issue in ir.async_get(hass).issues.items()
            if domain == DOMAIN
        ]
        words = ("targetsupplytemp", "heatingflowsetpoint", "humiditysync")
        assert not [
            record
            for record in caplog.records
            if any(word in record.getMessage().casefold() for word in words)
        ]
        await coordinator.async_shutdown()


# ------------------------------------------------------------------ P19-F4

GATEWAY_SECRET = "4711002233"
LOG_SECRET = "pre-inst running unit-zeta"
DISTRIBUTION_SECRET = "dist-8822991"
RECIPE_SECRET = "Rx8Qz31VwPp2"


def _status(value: str = "success") -> Resource:
    return parse_resource(
        {
            "id": STATUS_PATH,
            "type": "updateStatus",
            "writeable": 0,
            "value": {
                "recipeId": RECIPE_SECRET,
                "updateId": "45625",
                "status": {"value": value, "allowedValues": ["idle", value]},
                "progress": {"nsteps": 2, "cur_step": 1, "percent": 90},
            },
        }
    )


def _report(*statuses: str, logs: int = 2) -> Resource:
    return parse_resource(
        {
            "id": REPORT_PATH,
            "type": "updateReport",
            "writeable": 0,
            "timeStamp": "1708683200",
            "recipeId": RECIPE_SECRET,
            "status": "SUCCESS",
            "gatewayId": GATEWAY_SECRET,
            "logs": [{"msg": LOG_SECRET, "timeStampMs": "1712741772170"}],
            "values": [
                {
                    "moduleId": GATEWAY_SECRET,
                    "distributionSetId": DISTRIBUTION_SECRET,
                    "status": status,
                    "previousSwVersion": "4.0.0-charlie",
                    "statusCode": 0,
                    "timeStamp": "1721825354",
                    "logs": [
                        {"msg": LOG_SECRET, "timeStampMs": "1721825354359"}
                        for _ in range(logs)
                    ],
                }
                for status in statuses
            ],
        }
    )


@pytest.mark.parametrize(
    ("statuses", "state"),
    [
        (("SUCCESS",), "success"),
        (("SUCCESS", "success"), "success"),
        (("SUCCESS", "ERROR"), "failed"),
        (("CANCELLED", "SUCCESS"), "cancelled"),
        (("CANCELLED", "ERROR"), "failed"),
        (("SUCCESS", "PENDING"), None),
        (("SUCCESS", "FAILED"), "failed"),
        (("canceled",), "cancelled"),
        ((), None),
    ],
)
def test_the_result_of_the_last_update(statuses, state) -> None:
    assert report_state(_report(*statuses)) == state


def test_the_report_summary_has_no_id_and_no_log_text() -> None:
    attributes = report_attributes(_report("SUCCESS", "ERROR"))
    assert attributes == {
        "module_count": 2,
        "modules": [
            {
                "result": result,
                "previous_version": "4.0.0-charlie",
                "status_code": 0,
                "time": "2024-07-24T12:49:14+00:00",
                "log_entries": 2,
            }
            for result in ("success", "failed")
        ],
    }
    text = repr(attributes)
    for secret in (GATEWAY_SECRET, LOG_SECRET, DISTRIBUTION_SECRET, RECIPE_SECRET):
        assert secret not in text


def test_the_report_summary_is_bounded() -> None:
    many = report_attributes(_report(*("SUCCESS",) * 50, logs=500))
    assert many["module_count"] == 50
    assert len(many["modules"]) == MAX_MODULES
    assert len(repr(many)) < 2000
    odd = _report("SUCCESS")
    module = dict(odd.values[0])
    module.update(
        previousSwVersion="x" * 40,
        statusCode=True,
        timeStamp="1721825354359",
        logs="text",
    )
    (summary,) = report_attributes(
        Resource(REPORT_PATH, values=(module,), has_values=True)
    )["modules"]
    # Milliseconds are read as such; an overlong version, a flag as a code
    # and logs of another shape are left out.
    assert summary == {
        "result": "success",
        "previous_version": None,
        "status_code": None,
        "time": "2024-07-24T12:49:14+00:00",
        "log_entries": 0,
    }


def test_the_update_readings_are_disabled_diagnostics() -> None:
    found = {
        (item.resource_path, item.value_key): item
        for item in build_sensor_descriptions(
            {STATUS_PATH: _status(), REPORT_PATH: _report("SUCCESS")}
        )
    }
    report = found[(REPORT_PATH, None)]
    assert report.value_kind == "update_report"
    assert report.options == ["success", "failed", "cancelled"]
    assert report.translation_key == "update_status"
    status = found[(STATUS_PATH, "status.value")]
    assert status.translation_key == "update_status"
    for item in found.values():
        assert not item.entity_registry_enabled_default
        assert item.entity_category == "diagnostic"
        assert item.resource_path in (STATUS_PATH, REPORT_PATH)
    # The identifiers of the status and every part of the report other than
    # its result never become an entity.
    assert {key for path, key in found if path == STATUS_PATH} == {
        "status.value",
        "progress.nsteps",
        "progress.cur_step",
        "progress.percent",
    }
    assert [key for path, key in found if path == REPORT_PATH] == [None]
    assert resource_name(REPORT_PATH, language="de") == "Softwareupdate-Bericht"
    assert resource_name(STATUS_PATH, language="en") == "Software update"
    assert poll_group(_report("SUCCESS")) is PollGroup.HOURLY
    assert poll_group(_status()) is PollGroup.SLOW


async def test_the_update_of_my_plant_through_real_cycles(
    hass: HomeAssistant, assert_not_logged
) -> None:
    """/system/update refused as on many plants: status and report are read
    once in the discovery, then with the slow group. Neither the gateway ID
    nor a log text of the report shows in a state, an attribute, the
    diagnostics (apart from the reduced log lines, X126) or the log (debug
    included)."""
    answers: dict[str, Answer] = {
        STATUS_PATH: _status(),
        REPORT_PATH: _report("SUCCESS"),
    }

    def factory(clock: Clock) -> PlantCloud:
        return PlantCloud(clock, answers, refused=(*REFUSED, "/system/update"))

    with _plant(hass, factory) as (coordinator, cloud, clock):
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert cloud.reads(STATUS_PATH) == cloud.reads(REPORT_PATH) == 1
        report = _sensor(coordinator, REPORT_PATH)
        status = _sensor(coordinator, STATUS_PATH, "status.value")
        assert report.native_value == "success"
        assert status.native_value == "success"
        start = clock.now
        cloud.answers[REPORT_PATH] = _report("SUCCESS", "ERROR")
        cloud.answers[STATUS_PATH] = _status("idle")
        await _cycles(coordinator, clock, 61)
        # The report once an hour, the status every 15 minutes, in the
        # batches sent anyway.
        assert cloud.reads(REPORT_PATH, start) == 1
        assert cloud.reads(STATUS_PATH, start) >= 3
        assert report.native_value == "failed"
        assert status.native_value == "idle"
        assert report.extra_state_attributes is not None
        assert report.extra_state_attributes["module_count"] == 2
        shown = [
            (sensor.native_value, sensor.extra_state_attributes)
            for item in build_sensor_descriptions(coordinator.resources)
            for sensor in (BoschBuderusSensor(coordinator, item),)
        ]
        diagnostics = _gateway_diagnostics(1, coordinator)
        # What the stored inventory keeps (and a backup carries).
        stored = {
            path: resource_to_data(stored_resource(coordinator.resources[path]))
            for path in (STATUS_PATH, REPORT_PATH)
        }
        secrets = (GATEWAY_SECRET, LOG_SECRET, DISTRIBUTION_SECRET, RECIPE_SECRET)
        # X126: the diagnostics show the log lines of the report, reduced
        # (tests/test_x126_update_log_lines.py); this log text has only plain
        # words and stays readable there, nowhere else.
        elsewhere = {
            key: value
            for key, value in diagnostics.items()
            if key != "system_update_logs"
        }
        for secret in secrets:
            assert secret not in repr(shown), secret
            assert secret not in json.dumps(elsewhere, default=str), secret
            assert secret not in json.dumps(stored, default=str), secret
            if secret != LOG_SECRET:
                assert secret not in json.dumps(diagnostics, default=str), secret
        # The stored report rebuilds the same state and summary.
        restored = resource_from_data(stored[REPORT_PATH])
        assert report_state(restored) == "failed"
        assert report_attributes(restored) == report_attributes(
            coordinator.resources[REPORT_PATH]
        )
        assert_not_logged(*secrets)
        await coordinator.async_shutdown()


@pytest.mark.parametrize("status", [403, 404, 406, 504])
async def test_a_missing_update_report_raises_no_notice(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, status: int
) -> None:
    """A refused /system/update whose readings are refused, missing or fail:
    one read each in the discovery, none while running, no notice, no
    warning."""
    caplog.set_level(logging.WARNING)

    def failing(gateway: str, path: str) -> BatchItemResult:
        return BatchItemResult(
            gateway,
            path,
            status,
            error=resource_error(path, status),
            server_status=200,
            gateway_status=status,
        )

    def factory(clock: Clock) -> PlantCloud:
        return PlantCloud(
            clock,
            {STATUS_PATH: failing, REPORT_PATH: failing},
            refused=(*REFUSED, "/system/update"),
        )

    with _plant(hass, factory) as (coordinator, cloud, clock):
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert cloud.reads(STATUS_PATH) == cloud.reads(REPORT_PATH) == 1
        assert not {STATUS_PATH, REPORT_PATH} & set(cloud.gets)
        start = clock.now
        await _cycles(coordinator, clock, 30)
        assert not {STATUS_PATH, REPORT_PATH} & cloud.requested(start)
        assert not [
            issue
            for (domain, _), issue in ir.async_get(hass).issues.items()
            if domain == DOMAIN
        ]
        assert not [
            record
            for record in caplog.records
            if "/system/update" in record.getMessage()
        ]
        await coordinator.async_shutdown()
