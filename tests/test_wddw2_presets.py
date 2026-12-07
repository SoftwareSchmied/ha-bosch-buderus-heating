"""P92: the uses of a WDDW2 with a Tronic control panel.

A WDDW2 with a Tronic control panel lists the uses hand wash, shower, bath and
dish wash next to "manual" in the values of its mode; each use has a fixed
temperature. The uses are offered where the device lists them, sent once and
read back; "manual" on such a device goes as the last manual temperature
seen, because the device ignores a written "manual". The temperatures of the
uses are disabled sensors. Other devices keep their behaviour. Every value
is synthetic; the shapes follow what such a device is reported to answer.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.coordinator import ResourceSnapshot
from custom_components.bosch_buderus_heating.entry_sources import pointt_coordinators
from custom_components.bosch_buderus_heating.number import build_number_descriptions
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.pointt_water_heater import (
    PointTWaterHeater,
)
from custom_components.bosch_buderus_heating.resource_catalog import (
    entity_enabled_by_default,
    resource_name,
)
from custom_components.bosch_buderus_heating.select import (
    BoschBuderusSelect,
    build_select_descriptions,
)
from custom_components.bosch_buderus_heating.sensor import build_sensor_descriptions
from custom_components.bosch_buderus_heating.wddw2_controls import (
    WDDW2_OPERATION_MODE_POLICY,
)
from custom_components.bosch_buderus_heating.wddw2_presets import (
    MANUAL_UNKNOWN,
    last_manual,
    remember,
    restore,
)
from custom_components.bosch_buderus_heating.write_policies import ControlContext
from custom_components.bosch_buderus_heating.writes import (
    DHW_OPERATION_MODE_POLICY,
    assess_control,
)
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches, with_containers
from tests.helpers.write_contract import (
    DEVIATING,
    TIMEOUT,
    ContractGateway,
    contract_coordinator,
)
from tests.test_entry import _entry

ROOT = "/dhwCircuits/dhw1"
MODE = ROOT + "/operationMode"
SETPOINT = ROOT + "/manualsetpoint"
SAFETY = ROOT + "/safetyTemperature"
USES = ("manual", "handWash", "shower", "bath")
WITH_DISH = (*USES, "dishWash")
LEVELS = {"handWash": 35.0, "shower": 38.0, "bath": 42.0, "dishWash": 48.0}
WDDW2 = ControlContext(family="wddw2")


def level(use: str) -> str:
    return f"{ROOT}/temperatureLevels/{use}"


def mode(value: str = "bath", options: tuple[str, ...] = USES, *, writable=True):
    return Resource(
        MODE,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="stringValue", writable=writable, allowed_values=options
        ),
    )


def number(path: str, value: float, *, minimum=20.0, maximum=42.0, writable=True):
    return Resource(
        path,
        value=value,
        has_value=True,
        metadata=ResourceMetadata(
            resource_type="floatValue",
            unit="C",
            minimum=minimum if writable else None,
            maximum=maximum if writable else None,
            writable=writable,
        ),
    )


def tronic(**changes: Resource | None) -> dict[str, Resource]:
    """A WDDW2 with a Tronic panel, safety temperature on, in "bath"."""
    items: dict[str, Resource | None] = {
        MODE: mode(),
        SETPOINT: number(SETPOINT, 42.0),
        SAFETY: Resource(
            SAFETY,
            value="on",
            has_value=True,
            metadata=ResourceMetadata(
                resource_type="stringValue",
                writable=True,
                allowed_values=("off", "on"),
            ),
        ),
        **{
            level(use): number(level(use), value, writable=False)
            for use, value in LEVELS.items()
            if use != "dishWash"
        },
    }
    items.update(changes)
    return {path: item for path, item in items.items() if item is not None}


def by_path(descriptions):
    return {item.resource_path: item for item in descriptions}


def setup(hass, device_type="wddw2", **changes):
    gateway = ContractGateway(*tronic(**changes).values())
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    return coordinator, gateway


def heater(hass, coordinator):
    entity = PointTWaterHeater(coordinator, ROOT)
    entity.hass = hass
    return entity


def select(hass, coordinator):
    (description,) = (
        item
        for item in build_select_descriptions(
            coordinator.resources, ControlContext(family="wddw2")
        )
        if item.resource_path == MODE
    )
    entity = BoschBuderusSelect(coordinator, description)
    entity.hass = hass
    return entity


def show(coordinator, gateway, *resources: Resource) -> None:
    """New readings, as after a regular update."""
    for resource in resources:
        gateway.state[resource.path] = resource
        coordinator.resources[resource.path] = resource
        coordinator.data[resource.path] = ResourceSnapshot(
            resource, True, coordinator.data[MODE].last_success
        )


def sent(gateway) -> list[tuple[str, Any]]:
    return [(item.path, item.value) for item in gateway.sent]


# --- offered and named ----------------------------------------------------------


@pytest.mark.parametrize(
    ("listed", "options", "operations"),
    [
        (
            USES,
            ["manual", "hand_wash", "shower", "bath"],
            ["wddw2_manual", "wddw2_hand_wash", "wddw2_shower", "wddw2_bath"],
        ),
        (
            WITH_DISH,
            ["manual", "hand_wash", "shower", "bath", "dish_wash"],
            [
                "wddw2_manual",
                "wddw2_hand_wash",
                "wddw2_shower",
                "wddw2_bath",
                "wddw2_dish_wash",
            ],
        ),
    ],
    ids=["safety_on", "safety_off"],
)
async def test_the_uses_are_offered_where_the_device_lists_them(
    hass, listed, options, operations
):
    coordinator, _ = setup(hass, **{MODE: mode("bath", listed)})
    selects = by_path(build_select_descriptions(coordinator.resources, WDDW2))
    assert selects[MODE].write_policy is WDDW2_OPERATION_MODE_POLICY
    assert selects[MODE].options == options
    assert heater(hass, coordinator).operation_list == operations


@pytest.mark.parametrize(
    ("code", "option", "operation"),
    [
        ("handWash", "hand_wash", "wddw2_hand_wash"),
        ("shower", "shower", "wddw2_shower"),
        ("bath", "bath", "wddw2_bath"),
        ("dishWash", "dish_wash", "wddw2_dish_wash"),
        ("manual", "manual", "wddw2_manual"),
    ],
)
async def test_each_use_is_shown_by_its_name(hass, code, option, operation):
    coordinator, _ = setup(hass, **{MODE: mode(code, WITH_DISH)})
    assert select(hass, coordinator).current_option == option
    assert heater(hass, coordinator).current_operation == operation


async def test_a_mode_not_known_is_shown_but_never_offered(hass):
    listed = ("manual", "handWash", "sauna")
    coordinator, gateway = setup(hass, **{MODE: mode("handWash", listed)})
    entity = heater(hass, coordinator)
    assert entity.operation_list == ["wddw2_manual", "wddw2_hand_wash"]
    assert select(hass, coordinator).options == ["manual", "hand_wash"]
    # Reported now: shown (no operation of its own), no change offered,
    # nothing sent; the water heater stays available.
    coordinator, gateway = setup(hass, **{MODE: mode("sauna", listed)})
    entity = heater(hass, coordinator)
    assert entity.available
    assert entity.current_operation is None
    assert entity.operation_list == []
    for change in ("sauna", "wddw2_hand_wash"):
        with pytest.raises(ServiceValidationError):
            await entity.async_set_operation_mode(change)
    assert gateway.write_count() == 0


async def test_a_read_only_mode_offers_no_use(hass):
    # As with a Tronic TR4001 panel: the mode is reported, not writable.
    shown = Resource(
        MODE,
        value="bath",
        has_value=True,
        metadata=ResourceMetadata(resource_type="stringValue", writable=False),
    )
    coordinator, gateway = setup(hass, **{MODE: shown})
    assert MODE not in by_path(build_select_descriptions(coordinator.resources, WDDW2))
    entity = heater(hass, coordinator)
    assert entity.current_operation == "wddw2_bath"
    assert entity.operation_list == []
    with pytest.raises(ServiceValidationError):
        await entity.async_set_operation_mode("wddw2_shower")
    assert gateway.write_count() == 0


@pytest.mark.parametrize(
    "context", [None, ControlContext(), ControlContext(family="icom", icom=True)]
)
def test_other_gateways_are_unchanged(context):
    resources = tronic(**{MODE: mode("eco", ("Off", "eco", "high"))})
    assert assess_control(resources[MODE], context).policy is DHW_OPERATION_MODE_POLICY
    listed = tronic()
    assert assess_control(listed[MODE], context).policy is not (
        WDDW2_OPERATION_MODE_POLICY
    )


async def test_the_unique_ids_stay_the_same(hass):
    coordinator, _ = setup(hass)
    assert select(hass, coordinator).unique_id == (
        f"{coordinator.gateway.gateway_id}:dhwCircuits:dhw1:operationMode:control"
    )
    assert heater(hass, coordinator).unique_id == (
        f"{coordinator.gateway.gateway_id}:dhwCircuits:dhw1:water_heater"
    )


# --- a use is sent once and read back --------------------------------------------


async def test_a_use_is_sent_once_and_read_back(hass):
    coordinator, gateway = setup(hass)
    await heater(hass, coordinator).async_set_operation_mode("wddw2_shower")
    assert sent(gateway) == [(MODE, "shower")]
    assert gateway.read_back_count(MODE) >= 1
    coordinator, gateway = setup(hass)
    await select(hass, coordinator).async_select_option("hand_wash")
    assert sent(gateway) == [(MODE, "handWash")]


@pytest.mark.parametrize("failure", [409, 403, 429], ids=str)
async def test_a_refused_use_is_not_sent_again(hass, failure):
    coordinator, gateway = setup(hass)
    gateway.fail_next_write(failure)
    with pytest.raises(HomeAssistantError):
        await heater(hass, coordinator).async_set_operation_mode("wddw2_shower")
    assert gateway.write_count() == 1
    assert gateway.read_back_count() == 0


async def test_a_use_without_an_answer_is_read_back_once_sent(hass):
    coordinator, gateway = setup(hass)
    gateway.fail_next_write(TIMEOUT, applied=False)
    with pytest.raises(HomeAssistantError):
        await select(hass, coordinator).async_select_option("shower")
    assert gateway.write_count() == 1
    assert gateway.read_back_count(MODE) >= 1


async def test_a_use_read_back_otherwise_is_not_confirmed(hass):
    coordinator, gateway = setup(hass)
    gateway.read_back(DEVIATING)
    with pytest.raises(HomeAssistantError) as raised:
        await heater(hass, coordinator).async_set_operation_mode("wddw2_shower")
    assert raised.value.translation_key == "write_not_confirmed"
    assert gateway.write_count() == 1


async def test_nothing_is_sent_while_the_cloud_is_held(hass):
    coordinator, gateway = in_manual(hass)
    coordinator.cloud_holding = lambda: True
    coordinator.last_update_success = False
    keys = []
    for change in (
        heater(hass, coordinator).async_set_operation_mode("wddw2_shower"),
        heater(hass, coordinator).async_set_operation_mode("wddw2_manual"),
        select(hass, coordinator).async_select_option("manual"),
    ):
        with pytest.raises(HomeAssistantError) as raised:
            await change
        keys.append(raised.value.translation_key)
    # "manual" says what every other change says: the cloud is not there.
    assert keys[1:] == [keys[0], keys[0]]
    assert MANUAL_UNKNOWN not in keys
    assert gateway.write_count() == 0
    # Also without a known manual temperature: the hold is named first.
    coordinator, gateway = setup(hass)
    coordinator.cloud_holding = lambda: True
    coordinator.last_update_success = False
    with pytest.raises(HomeAssistantError) as raised:
        await heater(hass, coordinator).async_set_operation_mode("wddw2_manual")
    assert raised.value.translation_key == keys[0]
    assert gateway.write_count() == 0


# --- "manual" goes as the last manual temperature ---------------------------------


def in_manual(hass, value=40.0, **changes):
    """Seen in the manual mode with ``value``, then switched to bath."""
    coordinator, gateway = setup(
        hass, **{MODE: mode("manual"), SETPOINT: number(SETPOINT, value), **changes}
    )
    remember(coordinator)
    show(coordinator, gateway, mode("bath"), number(SETPOINT, 42.0))
    return coordinator, gateway


async def test_manual_sends_the_last_manual_temperature_once(hass):
    coordinator, gateway = in_manual(hass)
    assert last_manual(coordinator, ROOT) == 40.0
    await heater(hass, coordinator).async_set_operation_mode("wddw2_manual")
    assert sent(gateway) == [(SETPOINT, 40.0)]
    assert gateway.read_back_count(SETPOINT) >= 1
    assert gateway.write_count(path=MODE) == 0
    coordinator, gateway = in_manual(hass, 39.0)
    await select(hass, coordinator).async_select_option("manual")
    assert sent(gateway) == [(SETPOINT, 39.0)]


async def test_manual_without_a_known_temperature_sends_nothing(hass):
    coordinator, gateway = setup(hass)
    with pytest.raises(ServiceValidationError) as raised:
        await heater(hass, coordinator).async_set_operation_mode("wddw2_manual")
    assert raised.value.translation_key == MANUAL_UNKNOWN
    with pytest.raises(ServiceValidationError) as raised:
        await select(hass, coordinator).async_select_option("manual")
    assert raised.value.translation_key == MANUAL_UNKNOWN
    assert gateway.write_count() == 0


async def test_a_temperature_of_a_use_is_no_manual_temperature(hass):
    # The setpoint of a change under way: equal to the shower temperature.
    coordinator, _ = setup(
        hass, **{MODE: mode("manual"), SETPOINT: number(SETPOINT, 38.0)}
    )
    remember(coordinator)
    assert last_manual(coordinator, ROOT) is None


async def test_a_manual_temperature_outside_the_limits_now_is_not_sent(hass):
    # Seen with the safety temperature off (up to 60 °C), now on (up to 42 °C).
    coordinator, gateway = in_manual(
        hass, 55.0, **{SETPOINT: number(SETPOINT, 55.0, maximum=60.0)}
    )
    with pytest.raises(ServiceValidationError) as raised:
        await heater(hass, coordinator).async_set_operation_mode("wddw2_manual")
    assert raised.value.translation_key == "write_validation_failed"
    assert gateway.write_count() == 0


@pytest.mark.parametrize("failure", [409, 429], ids=str)
async def test_a_refused_manual_temperature_is_not_sent_again(hass, failure):
    coordinator, gateway = in_manual(hass)
    gateway.fail_next_write(failure)
    with pytest.raises(HomeAssistantError):
        await heater(hass, coordinator).async_set_operation_mode("wddw2_manual")
    assert sent(gateway) == [(SETPOINT, 40.0)]
    assert gateway.read_back_count() == 0


async def test_a_manual_temperature_read_back_otherwise_is_not_confirmed(hass):
    coordinator, gateway = in_manual(hass)
    gateway.read_back(DEVIATING)
    with pytest.raises(HomeAssistantError) as raised:
        await select(hass, coordinator).async_select_option("manual")
    assert raised.value.translation_key == "write_not_confirmed"
    assert gateway.write_count() == 1


async def test_a_manual_temperature_without_an_answer_is_read_back(hass):
    coordinator, gateway = in_manual(hass)
    gateway.fail_next_write(TIMEOUT, applied=True)
    await heater(hass, coordinator).async_set_operation_mode("wddw2_manual")
    assert sent(gateway) == [(SETPOINT, 40.0)]


async def test_manual_while_manual_sends_nothing(hass):
    coordinator, gateway = setup(
        hass, **{MODE: mode("manual"), SETPOINT: number(SETPOINT, 40.0)}
    )
    await heater(hass, coordinator).async_set_operation_mode("wddw2_manual")
    assert gateway.write_count() == 0


@pytest.mark.parametrize(
    "listed",
    [("eco", "manual", "smart", "scheduling"), ("eco", "manual", "bath")],
    ids=["no_uses", "bath_alone"],
)
async def test_manual_without_uses_is_written_as_a_mode(hass, listed):
    # Bath alone is no Tronic panel: "manual" stays a mode there.
    coordinator, gateway = setup(
        hass, **{MODE: mode("manual"), SETPOINT: number(SETPOINT, 40.0)}
    )
    remember(coordinator)
    show(coordinator, gateway, mode(listed[-1], listed))
    await heater(hass, coordinator).async_set_operation_mode("wddw2_manual")
    assert sent(gateway) == [(MODE, "manual")]


async def test_manual_without_a_current_setpoint_sends_nothing(hass):
    coordinator, gateway = in_manual(hass)
    del coordinator.data[SETPOINT]
    with pytest.raises(ServiceValidationError) as raised:
        await heater(hass, coordinator).async_set_operation_mode("wddw2_manual")
    assert raised.value.translation_key == "write_validation_failed"
    assert gateway.write_count() == 0


async def test_manual_from_a_mode_not_current_never_sends_manual(hass):
    coordinator, gateway = in_manual(hass)
    entity = select(hass, coordinator)
    coordinator.last_update_success = False
    with pytest.raises(HomeAssistantError):
        await entity.async_select_option("manual")
    assert gateway.write_count() == 0


async def test_another_gateway_keeps_no_manual_temperature(hass):
    coordinator, _ = setup(
        hass,
        device_type="K40",
        **{MODE: mode("manual"), SETPOINT: number(SETPOINT, 40.0)},
    )
    remember(coordinator)
    assert last_manual(coordinator, ROOT) is None


async def test_the_manual_temperature_is_kept_over_a_restart(hass):
    coordinator, _ = in_manual(hass)
    stored = heater(hass, coordinator).extra_restore_state_data
    assert stored is not None
    assert stored.as_dict()["last_manual_setpoint"] == 40.0
    fresh, gateway = setup(hass)
    restore(fresh, ROOT, stored.as_dict()["last_manual_setpoint"])
    restore(fresh, ROOT, 41.0)  # a newer one stays
    assert last_manual(fresh, ROOT) == 40.0
    for odd in (True, float("nan"), "40", None):
        other, _ = setup(hass)
        restore(other, ROOT, odd)
        assert last_manual(other, ROOT) is None
    await heater(hass, fresh).async_set_operation_mode("wddw2_manual")
    assert sent(gateway) == [(SETPOINT, 40.0)]


# --- the temperatures of the uses ------------------------------------------------


@pytest.mark.parametrize(
    ("use", "english", "german"),
    [
        # Named as before, so their entity IDs stay (also while the entity ID
        # round of 0.9.3 runs).
        ("handWash", "Hand Wash", "Hand Wash"),
        ("shower", "Shower", "Shower"),
        ("dishWash", "Dish Wash", "Dish Wash"),
        ("bath", "Bath", "Bath"),
    ],
)
def test_the_temperatures_of_the_uses_are_disabled_sensors(use, english, german):
    path = level(use)
    reading = number(path, LEVELS[use], writable=False)
    (description,) = build_sensor_descriptions({path: reading})
    assert description.entity_registry_enabled_default is False
    assert not entity_enabled_by_default(path)
    assert resource_name(path, language="en") == english
    assert resource_name(path, language="de") == german
    writable = number(path, LEVELS[use])
    for context in (WDDW2, None):
        assert not by_path(build_number_descriptions({path: writable}, context))


# --- a real setup: entities, services and the dialog --------------------------------


GATEWAY = Gateway("gateway-one", device_type="wddw2")


def _wire(**changes: Any) -> dict[str, Resource]:
    """The Tronic panel as the cloud answers it, safety temperature off."""
    items = [
        {
            "id": MODE,
            "type": "stringValue",
            "writeable": 1,
            "value": "manual",
            "allowedValues": list(WITH_DISH),
        },
        {
            "id": SETPOINT,
            "type": "floatValue",
            "writeable": 1,
            "value": 41,
            "unitOfMeasure": "C",
            "minValue": 20,
            "maxValue": 60,
        },
        {
            "id": SAFETY,
            "type": "stringValue",
            "writeable": 1,
            "value": "off",
            "allowedValues": ["off", "on"],
        },
        *(
            {
                "id": level(use),
                "type": "floatValue",
                "writeable": 0,
                "value": value,
                "unitOfMeasure": "C",
            }
            for use, value in LEVELS.items()
        ),
    ]
    tree = {item["id"]: parse_resource(item) for item in items}
    for path, value in changes.items():
        tree[path] = replace(tree[path], value=value)
    return with_containers(tree)


async def _setup(hass: HomeAssistant, cloud: RrcCloud):
    entry = _entry(hass)
    stack = cloud_patches(cloud, Clock(), GATEWAY)
    try:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        (coordinator,) = pointt_coordinators(entry) or ()
    except BaseException:
        stack.close()
        raise

    async def sleep(_delay: float) -> None:
        return None

    coordinator._write_service._sleep = sleep
    return entry, coordinator, stack


async def _teardown(hass: HomeAssistant, entry, stack) -> None:
    await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    stack.close()


def _uid(path: str, role: str) -> str:
    return "gateway-one:" + path.strip("/").replace("/", ":") + f":{role}"


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_a_real_setup_offers_the_uses_and_sets_manual(hass: HomeAssistant):
    cloud = RrcCloud(_wire(), forbidden=set(), missing_as_500=False)
    entry, coordinator, stack = await _setup(hass, cloud)
    try:
        registry = er.async_get(hass)
        mode_id = registry.async_get_entity_id("select", DOMAIN, _uid(MODE, "control"))
        heater_id = registry.async_get_entity_id(
            "water_heater", DOMAIN, "gateway-one:dhwCircuits:dhw1:water_heater"
        )
        assert mode_id is not None and heater_id is not None
        state = hass.states.get(mode_id)
        assert state.attributes["options"] == [
            "manual",
            "hand_wash",
            "shower",
            "bath",
            "dish_wash",
        ]
        assert state.state == "manual"
        for use in LEVELS:
            unique_id = "gateway-one:" + level(use).strip("/").replace("/", ":")
            item = registry.async_get(
                registry.async_get_entity_id("sensor", DOMAIN, unique_id)
            )
            assert item is not None and item.disabled_by is not None, use
        # A use, then manual again: its temperature of before, once each.
        await hass.services.async_call(
            "water_heater",
            "set_operation_mode",
            {"entity_id": heater_id, "operation_mode": "wddw2_dish_wash"},
            blocking=True,
        )
        cloud.tree[SETPOINT] = replace(cloud.tree[SETPOINT], value=48)
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert hass.states.get(heater_id).state == "wddw2_dish_wash"
        await hass.services.async_call(
            "select",
            "select_option",
            {"entity_id": mode_id, "option": "manual"},
            blocking=True,
        )
        assert cloud.written("PUT") == [
            ("PUT", MODE, "dishWash"),
            ("PUT", SETPOINT, 41),
        ]
    finally:
        await _teardown(hass, entry, stack)


async def _dialog(hass: HomeAssistant, entry):
    from custom_components.bosch_buderus_heating.config_flow import (
        BoschBuderusOptionsFlow,
    )

    flow = BoschBuderusOptionsFlow(entry)
    flow.hass = hass
    opened = await flow.async_step_controls()
    assert opened["step_id"] == "operate"
    return flow


def _rows(result) -> dict[str, dict[str, Any]]:
    schema = result["data_schema"].schema
    selector = next(iter(schema.values()))
    config = selector.serialize()["selector"]["bosch-buderus-controls"]
    return {row["key"]: row for row in config["rows"]}


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_dialog_names_the_uses_and_sets_manual(hass: HomeAssistant):
    cloud = RrcCloud(_wire(**{MODE: "manual"}), forbidden=set(), missing_as_500=False)
    entry, _coordinator, stack = await _setup(hass, cloud)
    try:
        # Seen in manual with 41 °C, then the device is put into bath.
        heater_id = er.async_get(hass).async_get_entity_id(
            "water_heater", DOMAIN, "gateway-one:dhwCircuits:dhw1:water_heater"
        )
        await hass.services.async_call(
            "water_heater",
            "set_operation_mode",
            {"entity_id": heater_id, "operation_mode": "wddw2_bath"},
            blocking=True,
        )
        cloud.tree[SETPOINT] = replace(cloud.tree[SETPOINT], value=42)
        flow = await _dialog(hass, entry)
        result = await flow.async_step_operate({"controls": {"action": "refresh"}})
        row = _rows(result)[MODE]
        labels = {option["value"]: option["label"] for option in row["options"]}
        assert labels["handWash"]["en"] == "Hand wash"
        assert labels["dishWash"]["de"] == "Geschirrspülen"
        assert labels["manual"]["en"] == "Manual"
        saved = await flow.async_step_operate(
            {"controls": {"changes": {MODE: "manual"}}}
        )
        assert not saved["errors"]
        assert cloud.written("PUT") == [("PUT", MODE, "bath"), ("PUT", SETPOINT, 41)]
        # With a manual temperature in the same change, only that is sent.
        flow = await _dialog(hass, entry)
        saved = await flow.async_step_operate(
            {"controls": {"changes": {MODE: "manual", SETPOINT: 45}}}
        )
        assert not saved["errors"]
        assert cloud.written("PUT")[2:] == [("PUT", SETPOINT, 45)]
        # The manual temperature unchanged in the draft: manual as before.
        flow = await _dialog(hass, entry)
        saved = await flow.async_step_operate(
            {"controls": {"changes": {MODE: "manual", SETPOINT: 45}}}
        )
        assert not saved["errors"]
        assert cloud.written("PUT")[3:] == [("PUT", SETPOINT, 41)]
    finally:
        await _teardown(hass, entry, stack)


@pytest.mark.usefixtures("enable_custom_integrations")
async def test_the_dialog_says_when_no_manual_temperature_is_known(
    hass: HomeAssistant,
):
    cloud = RrcCloud(
        _wire(**{MODE: "bath", SETPOINT: 42}), forbidden=set(), missing_as_500=False
    )
    entry, _coordinator, stack = await _setup(hass, cloud)
    try:
        flow = await _dialog(hass, entry)
        refused = await flow.async_step_operate(
            {"controls": {"changes": {MODE: "manual"}}}
        )
        assert refused["errors"] == {"base": "controls_wddw2_manual_unknown"}
        assert cloud.written() == []
    finally:
        await _teardown(hass, entry, stack)
