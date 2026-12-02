"""P19: readings the cloud answers below a directory it refuses or never lists.

The cloud refuses some directories below ``/heatSources`` and ``/system`` that
are no circuit (HTTP 403, for example ``/heatSources/compressor``), while it
answers their readings one by one. Discovery reads their known readings
directly: those the local API list names below such a section and a few more
(``section_children``). Two readings whose directory the cloud never lists
are read once per discovery after every other path. A 403, 404 or a failed
answer leaves nothing, raises no notice and is read again only with the next
discovery.

The cycles run through the coordinator's own refresh on the anonymized cloud
inventory of my heat pump (K40RF gateway, MX400 controller) with a simulated
clock; its refused directories answer 403 as on the plant.
"""

from __future__ import annotations

import logging
from contextlib import ExitStack, contextmanager
from datetime import datetime
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir

from custom_components.bosch_buderus_heating import discovery as discovery_module
from custom_components.bosch_buderus_heating.const import DOMAIN, PollingProfile
from custom_components.bosch_buderus_heating.coordinator import (
    BoschBuderusDataUpdateCoordinator,
)
from custom_components.bosch_buderus_heating.discovery import (
    LATE_CONTAINER_CHILDREN,
    OPAQUE_CONTAINER_CHILDREN,
    DiscoveryDiagnostics,
    async_discover_resources,
)
from custom_components.bosch_buderus_heating.discovery_containers import (
    SECTION_ROOTS,
    is_section,
    section_children,
)
from custom_components.bosch_buderus_heating.i18n import localize
from custom_components.bosch_buderus_heating.local_api.catalog import CATALOG
from custom_components.bosch_buderus_heating.local_only import definition_for
from custom_components.bosch_buderus_heating.local_selection import eligible_path
from custom_components.bosch_buderus_heating.observations import pair_for_path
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
    ServiceUnavailable,
)
from custom_components.bosch_buderus_heating.pointt.parsers import resource_error
from custom_components.bosch_buderus_heating.resource_catalog import (
    REFUSED_CONTAINER_LEAVES,
    CapabilityMaturity,
    PollGroup,
    capability_maturity,
    entity_enabled_by_default,
    is_never_read,
    is_private_resource,
    poll_group,
    resource_name,
    supports_entity,
)
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from tests.ha_test_helpers import MockConfigEntry
from tests.test_cloud_polling_plan import Clock, _capture, _patched

COMPRESSOR_POWER = "/heatSources/compressor/powerElecActual"
HEATER_POWER = "/heatSources/eHeater/powerElecActual"
FALLBACK = "/heatSources/fallbackOperation/status"
COMPRESSOR = "/heatSources/compressor"
FAULTS_MODULE = "custom_components.bosch_buderus_heating.faults"
INTERVAL = 60.5
# The sections my plant refuses (HTTP 403); its capture lists all of them.
REFUSED = (
    COMPRESSOR,
    "/heatSources/additionalHeater",
    "/heatSources/eHeater",
    "/system/powerConstraints",
)
# Priority readings of the gap analysis: read although their section refuses.
PRIORITY = (
    COMPRESSOR_POWER,
    HEATER_POWER,
    "/heatSources/additionalHeater/flowTemp",
    "/system/powerConstraints/affectedDomain/additionalHeaterCh",
    "/system/powerConstraints/affectedDomain/additionalHeaterDhwTank",
    "/system/powerConstraints/affectedDomain/additionalHeaterPrimaryCircuit",
    "/system/powerConstraints/affectedDomain/refrigerantCircuit",
)
# Readings of the gap list named later (X123, ``test_p47_gap_readings``).
NAMELESS = (
    "/heatSources/additionalHeater/powerElecActualModulation",
    FALLBACK,
    "/heatSources/hybrid/controlType",
    "/heatSources/hybrid/llhTemperature",
    "/heatSources/hybrid/oduSystemPressure",
)


def _power(path: str, value: float = 472.0, unit: str = "W") -> Resource:
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(resource_type="floatValue", unit=unit),
    )


# ------------------------------------------------------------ the catalog


def test_the_known_readings_of_a_refused_section() -> None:
    assert section_children(COMPRESSOR) == (COMPRESSOR_POWER,)
    assert set(PRIORITY[3:]) <= set(section_children("/system/powerConstraints"))
    assert "/heatSources/additionalHeater/flowTemp" in section_children(
        "/heatSources/additionalHeater"
    )
    assert set(NAMELESS) - {FALLBACK} <= {
        *section_children("/heatSources/additionalHeater"),
        *section_children("/heatSources/hybrid"),
    }
    assert FALLBACK in LATE_CONTAINER_CHILDREN["/heatSources"]
    assert HEATER_POWER in LATE_CONTAINER_CHILDREN["/heatSources"]
    # Circuits keep their own direct reads (``ContainerProbes``); the roots
    # and other roots are no sections.
    for path in ("/heatSources/hs1", "/heatSources/hs1/refrigerant", "/heatSources"):
        assert not is_section(path) and section_children(path) == ()
    assert not is_section("/gateway/wifi")
    assert section_children("/heatingCircuits/hc1") == ()


@pytest.mark.parametrize("leaf", REFUSED_CONTAINER_LEAVES, ids=lambda leaf: leaf.path)
def test_a_reviewed_reading_is_named_like_its_local_reading(leaf) -> None:
    """The compressor and auxiliary heater power of a plant with only the
    cloud: the names, unit and default of the same local reading."""
    local = definition_for(leaf.path)
    assert local is not None and local.names == leaf.names
    assert resource_name(leaf.path, language="de") == leaf.names[0]
    assert resource_name(leaf.path, language="en") == leaf.names[1]
    # The other languages follow the English name, as for the local reading.
    assert resource_name(leaf.path, language="cs") == localize("cs", *leaf.names)
    assert resource_name(COMPRESSOR_POWER, language="cs") == (
        "Elektrický příkon kompresoru"
    )
    assert entity_enabled_by_default(leaf.path) is local.enabled is True
    assert capability_maturity(leaf.path) is CapabilityMaturity.UNDERSTOOD
    assert poll_group(_power(leaf.path)) is PollGroup.FAST
    # A paired reading: the local reading stands in like for every pair.
    assert pair_for_path(leaf.path) is not None and eligible_path(leaf.path)


@pytest.mark.parametrize("unit", ["W", "kW", "Watt", "w"])
def test_the_power_becomes_an_enabled_power_sensor(unit) -> None:
    (description,) = build_sensor_descriptions(
        {COMPRESSOR_POWER: _power(COMPRESSOR_POWER, unit=unit)}
    )
    assert description.entity_registry_enabled_default
    assert description.device_class == "power"
    assert description.state_class == "measurement"
    assert not description.value_kind.startswith("unknown_")


@pytest.mark.parametrize(
    "resource",
    [
        Resource(
            COMPRESSOR_POWER,
            value="on",
            has_value=True,
            metadata=ResourceMetadata(resource_type="stringValue"),
        ),
        _power(COMPRESSOR_POWER, unit="°C"),
        _power(COMPRESSOR_POWER, unit=None),
    ],
)
def test_a_power_in_another_shape_gives_no_entity(resource) -> None:
    """A text or a reading without a power unit could show a wrong value."""
    assert not supports_entity(resource)


# --------------------------------------------- discovery of the readings


def _local_list_leaves() -> dict[str, str]:
    """Each reading of the local API list below a section, by its first-level
    section (no placeholder, no required query, not private, read at all)."""
    found: dict[str, str] = {}
    for definition in CATALOG:
        path = definition.template
        parts = path.split("/")
        if (
            "{" in path
            or any(parameter.required for parameter in definition.parameters)
            or f"/{parts[1]}" not in SECTION_ROOTS
            or len(parts) < 4
            or is_private_resource(path)
            or is_never_read(path)
        ):
            continue
        section = "/".join(parts[:3])
        if is_section(section):
            found[path] = section
    return found


class TreeCloud:
    """Roots that list the given sections; each section answers 403."""

    def __init__(self, sections: set[str], answers=None) -> None:
        self.sections = sections
        self.answers = answers or {}
        self.batches: list[tuple[str, ...]] = []
        self.gets: list[str] = []

    def _root(self, path: str) -> Resource:
        return Resource(
            path,
            references=tuple(
                ResourceReference(section)
                for section in sorted(self.sections)
                if section.startswith(f"{path}/")
            ),
            metadata=ResourceMetadata(resource_type="refEnum"),
        )

    async def bulk(self, gateway: str, paths) -> tuple[BatchItemResult, ...]:
        self.batches.append(tuple(paths))
        results = []
        for path in paths:
            if (answer := self.answers.get(path)) is not None:
                results.append(answer(gateway, path))
            elif path in SECTION_ROOTS:
                results.append(BatchItemResult(gateway, path, 200, self._root(path)))
            elif path in self.sections:
                results.append(
                    BatchItemResult(gateway, path, 403, error=resource_error(path, 403))
                )
            else:
                results.append(
                    BatchItemResult(gateway, path, 404, error=resource_error(path, 404))
                )
        return tuple(results)

    async def get(self, gateway: str, path: str, **_kwargs) -> Resource:
        self.gets.append(path)
        raise ResourceNotFound(path, 404)

    def requested(self) -> set[str]:
        return {path for batch in self.batches for path in batch}


def _client(cloud: TreeCloud) -> AsyncMock:
    client = AsyncMock()
    client.get_resources_bulk.side_effect = cloud.bulk
    client.get_resource.side_effect = cloud.get
    return client


async def test_every_local_reading_below_a_refused_section_is_requested() -> None:
    """Guard: a reading of the local API list below a section the cloud
    refuses is asked of the cloud, whatever section it is in."""
    leaves = _local_list_leaves()
    assert set(PRIORITY) - {HEATER_POWER} <= set(leaves)
    cloud = TreeCloud(set(leaves.values()))
    report = DiscoveryDiagnostics()
    await async_discover_resources(
        _client(cloud), "gateway", roots=SECTION_ROOTS, diagnostics=report
    )
    missing = sorted(set(leaves) - cloud.requested())
    assert not missing
    assert (
        set(PRIORITY)
        | set(NAMELESS)
        - {
            "/heatSources/hybrid/controlType",
            "/heatSources/hybrid/llhTemperature",
            "/heatSources/hybrid/oduSystemPressure",
        }
        <= cloud.requested()
    )
    # 404 everywhere: nothing read twice, no single read.
    reads = [path for batch in cloud.batches for path in batch]
    assert len(reads) == len(set(reads)) and not cloud.gets
    # Each section's direct reads are in the report, by the section's answer.
    assert report.direct_probes[COMPRESSOR].reason == "http_403"
    assert report.direct_probes[COMPRESSOR].paths == [COMPRESSOR_POWER]


async def test_the_cloud_only_readings_of_a_refused_section_are_requested() -> None:
    cloud = TreeCloud({"/heatSources/hybrid", "/heatSources/additionalHeater"})
    await async_discover_resources(_client(cloud), "gateway", roots=("/heatSources",))
    assert set(NAMELESS) <= cloud.requested()


@pytest.mark.parametrize("status", [404, 500])
async def test_a_section_that_is_missing_gets_no_direct_reads(status) -> None:
    """Only a refused section (403, 406) hides readings; a missing one (404)
    or one without an answer does not have them read."""
    cloud = TreeCloud(set())
    cloud.answers[COMPRESSOR] = lambda gateway, path: BatchItemResult(
        gateway, path, status, error=resource_error(path, status)
    )
    tree = Resource(
        "/heatSources",
        references=(ResourceReference(COMPRESSOR),),
        metadata=ResourceMetadata(resource_type="refEnum"),
    )
    cloud.answers["/heatSources"] = lambda gateway, path: BatchItemResult(
        gateway, path, 200, tree
    )
    await async_discover_resources(_client(cloud), "gateway", roots=("/heatSources",))
    assert COMPRESSOR in cloud.requested()
    assert COMPRESSOR_POWER not in cloud.requested()


async def test_the_unlisted_readings_come_after_every_other_path() -> None:
    """They never take the place of another read: a batch after the rest."""
    cloud = TreeCloud({COMPRESSOR})
    await async_discover_resources(_client(cloud), "gateway", roots=("/heatSources",))
    late = set(LATE_CONTAINER_CHILDREN["/heatSources"])
    (position,) = {
        index for index, batch in enumerate(cloud.batches) if late & set(batch)
    }
    assert late <= set(cloud.batches[position])
    earlier = {path for batch in cloud.batches[:position] for path in batch}
    # Every other path was requested before (here the section and its leaf
    # come late as well; the optional children of /heatSources come first).
    assert "/heatSources/compressor/status" in earlier


async def test_a_failing_reading_of_a_section_is_missing_without_a_single_read() -> (
    None
):
    """A gateway timeout (504) for the leaf: no individual read, the
    discovery goes on and counts it neither towards an outage."""
    cloud = TreeCloud({COMPRESSOR, "/system/powerConstraints"})
    failing = set(section_children("/system/powerConstraints")) | {COMPRESSOR_POWER}

    def timeout(gateway: str, path: str) -> BatchItemResult:
        return BatchItemResult(
            gateway,
            path,
            504,
            error=resource_error(path, 504),
            server_status=200,
            gateway_status=504,
        )

    cloud.answers.update(dict.fromkeys(failing, timeout))
    report = DiscoveryDiagnostics()
    found = await async_discover_resources(
        _client(cloud), "gateway", roots=SECTION_ROOTS, diagnostics=report
    )
    assert failing <= cloud.requested()
    assert not set(cloud.gets) & failing
    assert not failing & set(found)
    assert report.stop_reason == "complete"
    assert report.snapshot()["paths_not_read"].get("optional_5xx_assumed_missing") == (
        len(failing)
    )


@pytest.mark.parametrize("error", [RequestTimeout(), ServiceUnavailable(503)])
async def test_a_failed_last_request_keeps_the_discovery(error) -> None:
    """The batch of these late reads gets no answer at all: only they stop;
    everything found before stays and the discovery counts as complete."""
    cloud = TreeCloud({COMPRESSOR})
    late = set(LATE_CONTAINER_CHILDREN["/heatSources"])
    original = cloud.bulk

    async def bulk(gateway: str, paths):
        if late & set(paths):
            cloud.batches.append(tuple(paths))
            raise error
        return await original(gateway, paths)

    client = _client(cloud)
    client.get_resources_bulk.side_effect = bulk
    report = DiscoveryDiagnostics()
    found = await async_discover_resources(
        client, "gateway", roots=("/heatSources",), diagnostics=report
    )
    assert "/heatSources" in found
    assert late <= cloud.requested()
    assert report.completed and report.stop_reason == "complete"


async def test_a_failing_unlisted_reading_is_missing_without_a_single_read() -> None:
    """The two unlisted readings follow the rules of the sections' reads."""
    cloud = TreeCloud(set())

    def failing(status: int):
        def answer(gateway: str, path: str) -> BatchItemResult:
            return BatchItemResult(
                gateway,
                path,
                status,
                error=resource_error(path, status),
                server_status=200,
                gateway_status=status,
            )

        return answer

    cloud.answers[FALLBACK] = failing(504)
    cloud.answers[HEATER_POWER] = failing(500)
    report = DiscoveryDiagnostics()
    await async_discover_resources(
        _client(cloud), "gateway", roots=("/heatSources",), diagnostics=report
    )
    assert {FALLBACK, HEATER_POWER} <= cloud.requested()
    assert not cloud.gets
    assert report.stop_reason == "complete"


async def test_a_refused_direct_read_leaves_the_tree_complete() -> None:
    """403 for a reading of a refused section or an unlisted directory is an
    answer: the tree counts as fully answered (FAULT-2) and the refusals do
    not point to the account's rights."""
    from custom_components.bosch_buderus_heating.faults import (
        discovery_fully_answered,
    )

    cloud = TreeCloud(set())
    for path in (FALLBACK, HEATER_POWER):
        cloud.answers[path] = lambda gateway, path: BatchItemResult(
            gateway, path, 403, error=resource_error(path, 403)
        )
    report = DiscoveryDiagnostics()
    await async_discover_resources(
        _client(cloud), "gateway", roots=("/heatSources",), diagnostics=report
    )
    assert {FALLBACK, HEATER_POWER} <= cloud.requested()
    assert discovery_fully_answered(report)
    assert report.snapshot()["access_reason"] is None


def test_the_system_update_is_read_this_way_since_p19_f4() -> None:
    """P19-F4: the status and report of the system's software update; the
    report shows only a bounded summary (``test_p19b_cloud_paths``)."""
    assert section_children("/system/update") == (
        "/system/update/report",
        "/system/update/status",
    )


def test_the_local_reading_stands_in_like_for_every_pair() -> None:
    """With a local access the local-only entity stays; the two readings are
    a pair: with local values on (or without a current cloud reading) the
    local one is shown, with the option off the current cloud one."""
    from datetime import timedelta

    from custom_components.bosch_buderus_heating.coordinator import (
        ResourceSnapshot,
        SnapshotSource,
    )
    from custom_components.bosch_buderus_heating.local_selection import (
        LocalSelection,
    )
    from tests.test_local_selection import NOW, TARGET, FakeRuntime, local

    cloud = ResourceSnapshot(_power(COMPRESSOR_POWER), True, NOW - timedelta(minutes=1))
    reading = local(
        COMPRESSOR_POWER, 810.0, monotonic=10.0, type="floatValue", unitOfMeasure="W"
    )
    shown = LocalSelection(FakeRuntime([reading]), TARGET).select(
        COMPRESSOR_POWER, cloud
    )
    assert shown.source is SnapshotSource.LOCAL and shown.resource.value == 810.0
    off = LocalSelection(FakeRuntime([reading], enabled=False), TARGET)
    assert off.select(COMPRESSOR_POWER, cloud) is cloud


async def test_the_direct_reads_of_sections_are_bounded(monkeypatch) -> None:
    monkeypatch.setattr(discovery_module, "MAX_SECTION_PROBES", 3)
    cloud = TreeCloud({"/system/powerConstraints"})
    await async_discover_resources(_client(cloud), "gateway", roots=("/system",))
    read = cloud.requested() & set(section_children("/system/powerConstraints"))
    assert len(read) == 3


# --------------------------------------------- real cycles on my plant


class PlantCloud:
    """My plant's capture; the refused sections answer 403, the compressor
    power as scripted."""

    def __init__(self, clock: Clock, leaf: str) -> None:
        self.resources = _capture()
        self.clock = clock
        self.leaf = leaf
        self.batches: list[tuple[float, tuple[str, ...]]] = []
        self.gets: list[str] = []

    def answer(self, gateway: str, path: str) -> BatchItemResult:
        if path in REFUSED or (path == COMPRESSOR_POWER and self.leaf == "403"):
            return BatchItemResult(gateway, path, 403, error=resource_error(path, 403))
        if path == COMPRESSOR_POWER and self.leaf == "200":
            return BatchItemResult(gateway, path, 200, resource=_power(path))
        if path == COMPRESSOR_POWER and self.leaf == "timeout":
            return BatchItemResult(
                gateway,
                path,
                504,
                error=resource_error(path, 504),
                server_status=200,
                gateway_status=504,
            )
        if path in self.resources:
            return BatchItemResult(gateway, path, 200, resource=self.resources[path])
        return BatchItemResult(gateway, path, 404, error=resource_error(path, 404))

    async def bulk(self, gateway: str, paths) -> tuple[BatchItemResult, ...]:
        self.batches.append((self.clock.now, tuple(paths)))
        self.clock.now += 0.5
        return tuple(self.answer(gateway, path) for path in paths)

    async def get(self, gateway: str, path: str, **_kwargs) -> Resource:
        self.gets.append(path)
        if path == COMPRESSOR_POWER and self.leaf == "timeout":
            raise RequestTimeout()
        result = self.answer(gateway, path)
        if result.resource is None:
            raise result.error
        return result.resource

    def reads(self, path: str, since: float = 0.0) -> int:
        return sum(path in batch for at, batch in self.batches if at >= since)


@contextmanager
def _plant(hass: HomeAssistant, leaf: str):
    clock = Clock()
    cloud = PlantCloud(clock, leaf)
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


async def _cycles(coordinator, clock: Clock, count: int) -> None:
    for _ in range(count):
        clock.now += INTERVAL
        await coordinator.async_refresh()
        assert coordinator.last_update_success


def _discovery_reads(cloud: PlantCloud) -> set[str]:
    return {path for _, batch in cloud.batches for path in batch}


async def test_an_answered_power_is_read_every_minute_in_the_regular_batch(
    hass: HomeAssistant,
) -> None:
    with _plant(hass, "200") as (coordinator, cloud, clock):
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert coordinator.data[COMPRESSOR_POWER].resource.value == 472.0
        (description,) = [
            item
            for item in build_sensor_descriptions(coordinator.resources)
            if item.resource_path == COMPRESSOR_POWER
        ]
        assert description.entity_registry_enabled_default
        assert COMPRESSOR_POWER in coordinator._paths_by_group[PollGroup.FAST]
        start = clock.now
        batches_before = len(cloud.batches)
        await _cycles(coordinator, clock, 30)
        # Every minute, inside the minute batch: no batch of its own.
        assert cloud.reads(COMPRESSOR_POWER, start) == 30
        assert all(
            len(batch) > 1
            for _, batch in cloud.batches[batches_before:]
            if COMPRESSOR_POWER in batch
        )
        assert not cloud.gets
        await coordinator.async_shutdown()


@pytest.mark.parametrize("leaf", ["403", "404", "timeout"])
async def test_a_missing_power_raises_no_notice_and_no_load(
    hass: HomeAssistant, caplog: pytest.LogCaptureFixture, leaf: str
) -> None:
    caplog.set_level(logging.WARNING)
    with _plant(hass, leaf) as (coordinator, cloud, clock):
        await coordinator.async_refresh()
        assert coordinator.last_update_success
        assert COMPRESSOR_POWER not in coordinator.data
        assert cloud.reads(COMPRESSOR_POWER) == 1
        # A failed answer gets no individual read either.
        assert COMPRESSOR_POWER not in cloud.gets
        start = clock.now
        await _cycles(coordinator, clock, 60)
        # Not read again while running ...
        assert cloud.reads(COMPRESSOR_POWER, start) == 0
        assert not [
            issue
            for (domain, _), issue in ir.async_get(hass).issues.items()
            if domain == DOMAIN
        ]
        words = ("compressor", "eheater", "additionalheater", "powerconstraints")
        assert not [
            record
            for record in caplog.records
            if any(word in record.getMessage().casefold() for word in words)
            or "fallbackoperation" in record.getMessage().casefold()
        ]
        # ... only with the next discovery, once.
        assert coordinator.request_rescan() == "planned"
        start = clock.now
        await _cycles(coordinator, clock, 1)
        assert cloud.reads(COMPRESSOR_POWER, start) == 1
        await coordinator.async_shutdown()


async def test_the_cloud_load_of_a_discovery_on_my_plant(hass: HomeAssistant) -> None:
    """The extra reads of one discovery on my plant (the four refused
    sections): the compressor power, the fallback operation and the
    auxiliary heater power, the readings below the auxiliary heater and the
    power constraints; nothing while running."""
    with _plant(hass, "404") as (coordinator, cloud, _clock):
        await coordinator.async_refresh()
        known = {
            path for children in OPAQUE_CONTAINER_CHILDREN.values() for path in children
        }
        extra = {
            *LATE_CONTAINER_CHILDREN["/heatSources"],
            *(child for section in REFUSED for child in section_children(section)),
        } - known
        read = _discovery_reads(cloud) & extra
        assert read == extra
        # 1 compressor, 2 auxiliary heater, 2 heater power (the late one is
        # also a known reading of its section), 26 power constraints and the
        # fallback operation.
        assert len(read) == 32
        # In batches after every other read: at most two more bulk requests.
        late = [batch for _, batch in cloud.batches if set(batch) <= extra]
        assert 1 <= len(late) <= 2
        # The readings of the sections wait for the end like the unlisted ones.
        unlisted = set(LATE_CONTAINER_CHILDREN["/heatSources"])
        first = min(
            index
            for index, (_, batch) in enumerate(cloud.batches)
            if unlisted & set(batch)
        )
        assert all(
            index >= first
            for index, (_, batch) in enumerate(cloud.batches)
            if (extra - unlisted) & set(batch)
        )
        await coordinator.async_shutdown()
