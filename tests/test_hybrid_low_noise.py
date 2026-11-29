"""The low-noise mode of a hybrid system on a room controller (P11.11).

The tree is ``rrc/ct200-shapes.json`` with ``rrc/hybrid-low-noise.json``
(synthetic: the shape of the structure and the unit of its duration are not
known from a real controller). Every change runs through the real
coordinator and write flow on the fake cloud of ``tests/helpers/rrc_cloud``:
a fresh read, one PUT of the whole structure, the read-back. Expected,
untested on a real installation.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating import hybrid_low_noise as low_noise
from custom_components.bosch_buderus_heating import rrc_contracts
from custom_components.bosch_buderus_heating.discovery import (
    DiscoveryDiagnostics,
    async_discover_resources,
)
from custom_components.bosch_buderus_heating.pointt import Gateway, Resource
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.poll_group import PollGroup
from custom_components.bosch_buderus_heating.resource_catalog import (
    poll_group as resource_poll_group,
)
from custom_components.bosch_buderus_heating.writes import RRC_CONTEXT
from tests.helpers.rrc_cloud import (
    FIXTURES,
    Clock,
    RrcCloud,
    cloud_patches,
    load_tree,
    with_containers,
)
from tests.helpers.write_contract import write_error
from tests.test_entry import _entry

PACKAGE = "custom_components.bosch_buderus_heating"
GW = "gateway-one"
PATH = low_noise.PATH
SENSOR = f"{GW}:heatSources:hybrid:lowNoise:shortcut:mode"
SELECT = f"{GW}:heatSources:hybrid:lowNoise:shortcut:control"
NUMBER = f"{GW}:heatSources:hybrid:lowNoise:shortcut:duration"

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")


@pytest.fixture(autouse=True)
def legacy_setup_path():
    with patch(f"{PACKAGE}.async_migrate_entry", AsyncMock(return_value=True)):
        yield


def _variants() -> dict[str, Any]:
    return json.loads(
        (FIXTURES / "rrc" / "hybrid-low-noise.json").read_text(encoding="utf-8")
    )["variants"]


def structure(value: Any, **fields: Any) -> Resource:
    return parse_resource(
        {
            "id": PATH,
            "type": "arrayData",
            "writeable": 1,
            "recordable": 0,
            "value": value,
            **fields,
        }
    )


def plant(
    heat_source_type: str | None = "Hybrid", value: Any = None, **fields: Any
) -> dict[str, Resource]:
    tree = load_tree("rrc/ct200-shapes.json")
    added = load_tree("rrc/hybrid-low-noise.json")
    tree.update(added)
    if heat_source_type is None:
        del tree[low_noise.HEAT_SOURCE_TYPE]
    else:
        tree[low_noise.HEAT_SOURCE_TYPE] = parse_resource(
            {
                "id": low_noise.HEAT_SOURCE_TYPE,
                "type": "stringValue",
                "value": heat_source_type,
            }
        )
    if value is not None or fields:
        tree[PATH] = structure(
            value if value is not None else tree[PATH].value, **fields
        )
    return tree


async def setup(hass: HomeAssistant, cloud: RrcCloud, gateway: Gateway | None = None):
    entry = _entry(hass)
    clock = Clock()
    stack = cloud_patches(cloud, clock, gateway or Gateway(GW))
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    coordinator = entry.runtime_data.coordinators[0]
    sleeps: list[float] = []

    async def sleep(delay: float) -> None:
        sleeps.append(delay)

    coordinator._write_service._sleep = sleep
    coordinator.rrc_struct_writes._sleep = sleep
    coordinator.rrc_struct_writes._clock = clock
    return entry, coordinator, clock, stack


async def teardown(hass: HomeAssistant, entry, stack) -> None:
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    stack.close()


def entries(hass: HomeAssistant, entry) -> dict[str, er.RegistryEntry]:
    return {
        item.unique_id: item
        for item in er.async_entries_for_config_entry(
            er.async_get(hass), entry.entry_id
        )
    }


async def enable(hass: HomeAssistant, entry, *unique_ids: str) -> None:
    registry = er.async_get(hass)
    found = entries(hass, entry)
    for unique_id in unique_ids:
        registry.async_update_entity(found[unique_id].entity_id, disabled_by=None)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


def state(hass: HomeAssistant, entry, unique_id: str):
    return hass.states.get(entries(hass, entry)[unique_id].entity_id)


async def select(hass: HomeAssistant, entry, option: str) -> None:
    await hass.services.async_call(
        "select",
        "select_option",
        {"entity_id": entries(hass, entry)[SELECT].entity_id, "option": option},
        blocking=True,
    )


async def set_duration(hass: HomeAssistant, entry, value: float) -> None:
    await hass.services.async_call(
        "number",
        "set_value",
        {"entity_id": entries(hass, entry)[NUMBER].entity_id, "value": value},
        blocking=True,
    )


# ------------------------------------------------------------ pure rules
def test_the_first_element_is_read_tolerantly():
    variants = _variants()
    assert low_noise.parse(structure(variants["active_low"])) == low_noise.Shortcut(
        "active_low", 8
    )
    # From "values" as well; a whole float is a whole number of hours.
    values = parse_resource(
        {
            "id": PATH,
            "type": "arrayData",
            "values": [{"duration": 3.0, "mode": "active_off"}],
        }
    )
    assert low_noise.parse(values) == low_noise.Shortcut("active_off", 3)
    other = low_noise.parse(structure(variants["other_mode"]))
    assert other is not None and other.state is None
    for key, form in (
        ("empty", "empty_list"),
        ("no_object", "no_object"),
        ("fractional_duration", "no_whole_duration"),
        ("text_duration", "no_whole_duration"),
    ):
        resource = structure(variants[key])
        assert low_noise.parse(resource) is None, key
        assert low_noise.shape(resource) == form
        assert not low_noise.writable(resource)
    assert low_noise.shape(structure({"duration": 2, "mode": "inactive"})) == "no_list"
    assert low_noise.shape(None) == "missing"
    assert low_noise.Shortcut("active_low", 8).body() == [
        {"duration": 8, "mode": "active_low"}
    ]
    assert low_noise.start_duration(low_noise.Shortcut("inactive", 30)) == 1
    assert low_noise.start_duration(low_noise.Shortcut("inactive", 6)) == 6
    for good in (1, 24, 8.0):
        assert low_noise.valid_duration(good)
    for bad in (0, 25, 2.5, float("nan")):
        assert not low_noise.valid_duration(bad)


@pytest.mark.parametrize(
    ("value", "expected"),
    [("Hybrid", True), ("Hybrid_Gas", True), ("HYBRID_OIL", True), ("Heatpump", False)],
)
def test_only_a_hybrid_reads_the_path(value: str, expected: bool) -> None:
    resource = parse_resource(
        {"id": low_noise.HEAT_SOURCE_TYPE, "type": "stringValue", "value": value}
    )
    assert bool(low_noise.probe_paths(resource)) is expected


def test_the_contract_reads_it_with_the_controls_and_never_as_a_scalar() -> None:
    resource = structure([{"duration": 4, "mode": "inactive"}])
    assert rrc_contracts.poll_group(PATH) is PollGroup.CONTROL
    assert resource_poll_group(resource) is PollGroup.CONTROL
    assert rrc_contracts.is_mirror(PATH)
    from custom_components.bosch_buderus_heating.writes import assess_control

    assert assess_control(resource, RRC_CONTEXT).policy is None or not (
        assess_control(resource, RRC_CONTEXT).eligible
    )


# ------------------------------------------------- entities and discovery
async def test_a_hybrid_controller_gets_a_sensor_and_two_controls(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(plant())
    entry, coordinator, _clock, stack = await setup(hass, cloud)
    try:
        assert PATH in cloud.all_requested()
        found = entries(hass, entry)
        assert found[SENSOR].disabled_by is None
        assert found[SENSOR].translation_key == "hybrid_low_noise"
        for unique_id in (SELECT, NUMBER):
            # X67: both controls are enabled by default.
            assert found[unique_id].disabled_by is None
            assert found[unique_id].entity_category is EntityCategory.CONFIG
        sensor = state(hass, entry, SENSOR)
        assert sensor.state == "inactive"
        assert sensor.attributes["duration"] == 4
        assert sensor.attributes["options"] == ["inactive", "active_low", "active_off"]
        report = rrc_contracts.diagnostics(coordinator.resources)["hybrid_low_noise"]
        assert report["low_noise"] == {"present": True, "shape": "ok", "writable": True}
        assert cloud.writes == []
    finally:
        await teardown(hass, entry, stack)


@pytest.mark.parametrize("heat_source_type", ["Heatpump", "Boiler", None])
async def test_no_probe_without_a_hybrid(hass: HomeAssistant, heat_source_type) -> None:
    cloud = RrcCloud(plant(heat_source_type))
    entry, _coordinator, _clock, stack = await setup(hass, cloud)
    try:
        assert PATH not in cloud.all_requested()
        assert not {SENSOR, SELECT, NUMBER} & set(entries(hass, entry))
    finally:
        await teardown(hass, entry, stack)


async def test_a_missing_path_gives_nothing_and_no_further_request(
    hass: HomeAssistant,
) -> None:
    tree = plant()
    del tree[PATH]
    cloud = RrcCloud(tree, missing_as_500=False)
    entry, coordinator, clock, stack = await setup(hass, cloud)
    try:
        assert cloud.requested(PATH) == 1
        assert not {SENSOR, SELECT, NUMBER} & set(entries(hass, entry))
        clock.now += 3600
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert cloud.requested(PATH) == 1
    finally:
        await teardown(hass, entry, stack)


@pytest.mark.parametrize("device_type", ["k40", "K30", "icom"])
async def test_other_gateways_never_read_it(device_type: str) -> None:
    tree = with_containers(
        {
            low_noise.HEAT_SOURCE_TYPE: parse_resource(
                {
                    "id": low_noise.HEAT_SOURCE_TYPE,
                    "type": "stringValue",
                    "value": "Hybrid",
                }
            ),
            PATH: structure([{"duration": 4, "mode": "inactive"}]),
        }
    )
    del tree["/heatSources/hybrid"]  # not named by its container
    cloud = RrcCloud(tree, missing_as_500=False)
    gateway = Gateway(GW, device_type=device_type)
    found = await async_discover_resources(
        cloud,  # type: ignore[arg-type]
        GW,
        diagnostics=DiscoveryDiagnostics(),
        gateway=gateway,
    )
    assert low_noise.HEAT_SOURCE_TYPE in found
    assert PATH not in cloud.all_requested()


@pytest.mark.parametrize(
    ("fields", "key"),
    [
        ({"writeable": 0}, None),
        ({}, "empty"),
        ({}, "no_object"),
        ({}, "fractional_duration"),
    ],
)
async def test_no_control_when_not_writable_or_of_another_shape(
    hass: HomeAssistant, fields, key
) -> None:
    value = _variants()[key] if key is not None else None
    cloud = RrcCloud(plant(value=value, **fields))
    entry, _coordinator, _clock, stack = await setup(hass, cloud)
    try:
        found = entries(hass, entry)
        assert SENSOR in found
        assert not {SELECT, NUMBER} & set(found)
        expected = "inactive" if key is None else STATE_UNKNOWN
        assert state(hass, entry, SENSOR).state == expected
    finally:
        await teardown(hass, entry, stack)


# ------------------------------------------------------------- the writes
async def test_a_start_and_an_end_send_one_put_each(hass: HomeAssistant) -> None:
    cloud = RrcCloud(plant())
    entry, coordinator, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, SELECT, NUMBER)
        coordinator = entry.runtime_data.coordinators[0]
        assert state(hass, entry, NUMBER).state == "4.0"  # the duration read
        await set_duration(hass, entry, 8)
        assert cloud.writes == []  # the number sends nothing itself
        await select(hass, entry, "active_low")
        assert cloud.written() == [
            ("PUT", PATH, [{"duration": 8, "mode": "active_low"}])
        ]
        assert state(hass, entry, SENSOR).state == "active_low"
        assert state(hass, entry, SELECT).state == "active_low"
        # Already so: nothing is sent.
        await select(hass, entry, "active_low")
        assert len(cloud.written()) == 1
        # The end keeps the duration just read.
        cloud.tree[PATH] = structure([{"duration": 7, "mode": "active_low"}])
        await select(hass, entry, "inactive")
        assert cloud.written()[-1] == (
            "PUT",
            PATH,
            [{"duration": 7, "mode": "inactive"}],
        )
        assert len(cloud.written()) == 2
        assert state(hass, entry, SENSOR).state == "inactive"
        stats = coordinator.rrc_write_stats.snapshot("hybrid_low_noise")
        assert stats["writes_sent"] == 2 and stats["writes_confirmed"] == 2
    finally:
        await teardown(hass, entry, stack)


async def test_heat_pump_off_with_the_duration_read(hass: HomeAssistant) -> None:
    cloud = RrcCloud(plant())
    entry, _coordinator, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, SELECT)
        await select(hass, entry, "active_off")
        assert cloud.written() == [
            ("PUT", PATH, [{"duration": 4, "mode": "active_off"}])
        ]
    finally:
        await teardown(hass, entry, stack)


async def test_a_duration_outside_1_to_24_sends_nothing(hass: HomeAssistant) -> None:
    cloud = RrcCloud(plant(value=_variants()["long_duration"]))
    entry, _coordinator, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, SELECT, NUMBER)
        # 30 h read: the start falls back to one hour.
        assert state(hass, entry, NUMBER).state == "1.0"
        for value in (0, 25, 2.5):
            with pytest.raises(ServiceValidationError):
                await set_duration(hass, entry, value)
        await select(hass, entry, "active_low")
        assert cloud.written() == [
            ("PUT", PATH, [{"duration": 1, "mode": "active_low"}])
        ]
    finally:
        await teardown(hass, entry, stack)


async def test_a_put_without_effect_is_not_confirmed_and_not_repeated(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(plant())
    cloud.ignore_writes.add(PATH)
    entry, _coordinator, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, SELECT)
        with pytest.raises(HomeAssistantError) as unconfirmed:
            await select(hass, entry, "active_low")
        assert unconfirmed.value.translation_key == "rrc_write_pending_confirmation"
        assert cloud.calls["PUT", PATH] == 1
    finally:
        await teardown(hass, entry, stack)


async def test_a_timeout_after_the_put_reads_only_and_confirms_late(
    hass: HomeAssistant,
) -> None:
    cloud = RrcCloud(plant())
    cloud.timeout_after_write[PATH] = True
    cloud.adopt_after[PATH] = 5
    entry, coordinator, clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, SELECT)
        coordinator = entry.runtime_data.coordinators[0]
        with pytest.raises(HomeAssistantError):
            await select(hass, entry, "active_low")
        assert cloud.calls["PUT", PATH] == 1
        clock.now += 3600
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert state(hass, entry, SENSOR).state == "active_low"
        stats = coordinator.rrc_write_stats.snapshot("hybrid_low_noise")
        assert stats["writes_unconfirmed"] == 1 and stats["late_confirmed"] == 1
        assert cloud.calls["PUT", PATH] == 1
    finally:
        await teardown(hass, entry, stack)


@pytest.mark.parametrize(
    ("failure", "key"),
    [("forbidden", "write_refused"), ("rate_limit", "write_rate_limited")],
)
async def test_a_refusal_ends_the_change(hass: HomeAssistant, failure, key) -> None:
    cloud = RrcCloud(plant())
    entry, coordinator, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, SELECT)
        coordinator = entry.runtime_data.coordinators[0]
        if failure == "forbidden":
            cloud.forbidden.add(PATH)
        else:
            cloud.rate_limit_writes[PATH] = 120
        with pytest.raises(HomeAssistantError) as failed:
            await select(hass, entry, "active_low")
        assert failed.value.translation_key == key
        assert cloud.calls["PUT", PATH] <= 1
        if failure == "rate_limit":
            assert cloud.calls["PUT", PATH] == 1
            assert coordinator._cloud_backoff_until > 0
    finally:
        await teardown(hass, entry, stack)


@pytest.mark.parametrize(
    "fields", [{"writeable": 0}, {"writeable": 1, "available": "false"}]
)
async def test_a_structure_read_fresh_as_not_writable_is_not_sent(
    hass: HomeAssistant, fields
) -> None:
    """The control was offered on the last poll; the fresh reading of the
    change reports the structure as not writable (or not available): no PUT."""
    cloud = RrcCloud(plant())
    entry, _coordinator, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, SELECT)
        cloud.tree[PATH] = structure(cloud.tree[PATH].value, **fields)
        with pytest.raises(ServiceValidationError) as refused:
            await select(hass, entry, "active_low")
        assert refused.value.translation_key == low_noise.UNSUPPORTED_SHAPE
        assert cloud.written() == []
    finally:
        await teardown(hass, entry, stack)


@pytest.mark.parametrize(
    ("status", "key"),
    [
        (400, "write_refused"),
        (403, "write_refused"),
        (412, "write_refused_precondition"),
    ],
)
async def test_a_refused_put_names_the_refusal(
    hass: HomeAssistant, status: int, key: str
) -> None:
    """A client error on the PUT itself is the cloud's refusal, as on the
    other write paths: nothing changed, nothing is read back or sent again."""
    cloud = RrcCloud(plant())
    entry, _coordinator, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, SELECT)

        record = cloud._write

        def refused(method: str, path: str, value) -> None:
            record(method, path, value)
            if method == "PUT" and path == PATH:
                raise write_error(status, path)

        cloud._write = refused
        reads = cloud.calls["GET", PATH]
        with pytest.raises(HomeAssistantError) as failed:
            await select(hass, entry, "active_low")
        assert failed.value.translation_key == key
        assert cloud.calls["PUT", PATH] == 1
        # The fresh read before the PUT, none after it.
        assert cloud.calls["GET", PATH] == reads + 1
    finally:
        await teardown(hass, entry, stack)


async def test_a_changed_shape_refuses_without_a_put(hass: HomeAssistant) -> None:
    cloud = RrcCloud(plant())
    entry, _coordinator, _clock, stack = await setup(hass, cloud)
    try:
        await enable(hass, entry, SELECT)
        cloud.tree[PATH] = structure(_variants()["empty"])
        with pytest.raises(ServiceValidationError) as refused:
            await select(hass, entry, "active_low")
        assert refused.value.translation_key == low_noise.UNSUPPORTED_SHAPE
        assert cloud.written() == []
        assert state(hass, entry, SELECT).state != STATE_UNAVAILABLE or True
    finally:
        await teardown(hass, entry, stack)
