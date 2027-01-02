"""K30/K40 zones and radio devices of the app parity (L-19, L-20, R-10, N-19,
R-19).

The name and the symbol of a zone, the zone of a radio device and the three
actions of the single-room control (create a zone, delete a zone, remove a
radio device). Every write runs through the real coordinator, its write
transaction and the read-back on the fake gateway of the write contract
(``tests/helpers/write_contract``): read fresh, sent once, read back; a
refusal sends nothing more and is not read back, an open outcome is decided
by reading only. Every value is synthetic; the writes are expected and
untested on a real installation.
"""

from __future__ import annotations

import base64
from dataclasses import replace
from typing import Any
from unittest.mock import MagicMock

import pytest
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import device_registry as dr

from custom_components.bosch_buderus_heating import isrc_zone_admin, zone_settings
from custom_components.bosch_buderus_heating import text as text_platform
from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.diagnostics import (
    switch_program_write_diagnostics,
)
from custom_components.bosch_buderus_heating.pointt import (
    Gateway,
    RequestTimeout,
    Resource,
)
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource
from custom_components.bosch_buderus_heating.program_names import (
    ZONE_NAME_FALLBACK,
    decoded_name,
    is_writable_name_path,
    is_zone_name_path,
    name_config,
)
from custom_components.bosch_buderus_heating.rrc_write import PENDING_EXPIRY_SECONDS
from custom_components.bosch_buderus_heating.runtime import BoschBuderusRuntimeData
from custom_components.bosch_buderus_heating.select import (
    BoschBuderusSelect,
    build_select_descriptions,
)
from custom_components.bosch_buderus_heating.text import ProgramNameText
from custom_components.bosch_buderus_heating.write_policies import ControlContext
from custom_components.bosch_buderus_heating.zone_device_assignment import (
    ZoneAssignmentSelect,
)
from custom_components.bosch_buderus_heating.zone_device_assignment import (
    descriptions as assignment_descriptions,
)
from tests.helpers.write_contract import (
    DEVIATING,
    MISSING,
    TIMEOUT,
    UNREADABLE,
    ContractGateway,
    SentWrite,
    applied_value,
    contract_coordinator,
)
from tests.test_p9_hkww_derived import (
    _answers_again,
    _cloud_down,
    _cycling,
    _real_cycle,
)

pytestmark = pytest.mark.usefixtures("enable_custom_integrations")

ZONE_LIST = "/zones/list"
NAME1 = "/zones/zone1/name"
NAME2 = "/zones/zone2/name"
ICON1 = "/zones/zone1/icon"
TEMP2 = "/zones/zone2/temperatureActual"
DEVICES = "/devices"
ZONE_ID = "/devices/device1/zoneId"
ASSIGNED = "/devices/device1/assignedHC"
ICONS = ["icon1", "icon2", "icon3"]
BELL = chr(7)


def coded(text: str, codec: str = "utf-16-be") -> str:
    return base64.b64encode(text.encode(codec)).decode("ascii")


def res(
    path: str, value: Any = None, *, kind: str = "stringValue", **extra
) -> Resource:
    item: dict[str, Any] = {"id": path, "type": kind, "writeable": 1, **extra}
    if value is not None:
        item["value"] = value
    return parse_resource(item)


def zone_list(*numbers: int) -> Resource:
    return parse_resource(
        {"id": ZONE_LIST, "type": "zoneArray", "values": list(numbers), "writeable": 0}
    )


def zone_name(path: str = NAME1, text: str = "Living", **extra) -> Resource:
    return res(path, coded(text), **extra)


def coded_name(path: str = NAME1, text: str = "Living") -> Resource:
    config = {"charset": "UTF-8", "codingType": "base64", "maxLength": 20}
    return res(path, coded(text, "utf-8"), valueConfig=config)


def zone_icon(value: str = "icon1", **extra) -> Resource:
    return res(ICON1, value, allowedValues=ICONS, **extra)


def device_list(*devices: str) -> Resource:
    return parse_resource(
        {
            "id": DEVICES,
            "type": "refEnum",
            "references": [{"id": f"{DEVICES}/{device}"} for device in devices],
        }
    )


def zone_id(value: float = 1, **extra) -> Resource:
    return res(ZONE_ID, value, kind="floatValue", **extra)


FAILURES = [
    # (failure, applied, read-back, error key or None for success)
    (403, False, None, "write_refused"),
    (404, False, None, "write_refused"),
    (412, False, None, "write_refused_precondition"),
    (429, False, None, "write_rate_limited"),
    (500, False, None, "write_not_confirmed"),
    (500, True, None, None),
    (TIMEOUT, True, None, None),
    (TIMEOUT, False, None, "write_not_confirmed"),
    (None, False, DEVIATING, "write_not_confirmed"),
    (None, False, MISSING, "write_not_confirmed"),
]
FAILURE_IDS = [
    "403",
    "404",
    "412",
    "429",
    "500",
    "500_applied",
    "timeout_applied",
    "timeout",
    "deviating",
    "read_back_fails",
]
REFUSED = (403, 404, 412, 429)


def _plan(gateway: ContractGateway, failure, applied, read_back) -> None:
    if failure is not None:
        gateway.fail_next_write(failure, applied=applied)
    if read_back is not None:
        gateway.read_back(read_back)


def _sent_once(gateway: ContractGateway, failure) -> None:
    assert gateway.write_count() == 1
    if failure in REFUSED:
        assert gateway.read_backs == []  # refused: nothing read back


# ------------------------------------------------------ N-19, L-20: names


def test_a_zone_name_without_its_coding_is_read_as_the_apps_code_it() -> None:
    reading = zone_name(text="Küche")
    assert is_zone_name_path(NAME1) and is_writable_name_path(NAME1)
    assert not is_zone_name_path("/zones/zone100/name")
    assert name_config(reading) == ZONE_NAME_FALLBACK
    assert ZONE_NAME_FALLBACK.max_length == 49
    assert decoded_name(reading) == "Küche"
    # Its own coding wins.
    assert name_config(coded_name()).charset == "UTF8"
    assert decoded_name(coded_name(text="Bad")) == "Bad"


@pytest.mark.parametrize(
    "reading",
    [
        res(NAME1, "Living"),  # plain text: no evident coding
        res(NAME1, coded("Living", "utf-8")),  # Base64, but no UTF-16
        res(NAME1, coded("Living"), valueConfig=None),  # a coding key of its own
        res("/heatingCircuits/hc1/name", coded("Living")),  # no zone name
        res(NAME1, 5, kind="floatValue"),
    ],
    ids=["plain", "utf8", "config_key", "circuit", "number"],
)
def test_no_fallback_coding_without_evidence(reading: Resource) -> None:
    assert name_config(reading) is None


def test_a_zone_name_control_on_k30_k40_only_disabled_by_default() -> None:
    resources = {
        NAME1: zone_name(),
        NAME2: coded_name(NAME2),
        "/zones/zone3/name": res("/zones/zone3/name", "Plain"),
        "/zones/zone4/name": zone_name("/zones/zone4/name", writeable=0),
    }
    found = {
        item.resource_path: item
        for item in text_platform.descriptions(resources, circuit_names=True)
    }
    assert set(found) == {NAME1, NAME2}
    assert found[NAME1].translation_key == "zone_name"
    assert found[NAME1].entity_registry_enabled_default is False
    assert found[NAME1].entity_category is EntityCategory.CONFIG
    assert found[NAME1].native_max == 49 and found[NAME2].native_max == 20
    assert text_platform.descriptions(resources) == ()
    assert (
        text_platform.descriptions(
            resources, ControlContext(rrc_plant=True), circuit_names=True
        )
        == ()
    )


def _name_text(hass: HomeAssistant, coordinator, path: str = NAME1) -> ProgramNameText:
    (description,) = [
        item
        for item in text_platform.descriptions(
            coordinator.resources, circuit_names=True
        )
        if item.resource_path == path
    ]
    entity = ProgramNameText(coordinator, description)
    entity.hass = hass
    return entity


async def test_a_zone_name_is_written_in_the_apps_coding_and_read_back(
    hass: HomeAssistant,
) -> None:
    gateway = ContractGateway(zone_list(1), zone_name())
    coordinator = contract_coordinator(hass, gateway, device_type="k40")
    entity = _name_text(hass, coordinator)
    assert entity.native_value == "Living"
    await entity.async_set_value("Bad")
    assert gateway.sent == [SentWrite("PUT", NAME1, coded("Bad"))]
    assert gateway.read_back_count(NAME1) >= 1
    with pytest.raises(ServiceValidationError) as caught:
        await entity.async_set_value("x" * 50)
    assert caught.value.translation_key == "program_name_too_long"
    assert caught.value.translation_placeholders["max"] == "49"
    assert gateway.write_count() == 1


@pytest.mark.parametrize(
    ("failure", "applied", "read_back", "key"),
    [
        (403, False, None, "write_failed"),
        (500, True, None, None),
        (TIMEOUT, True, None, None),
        (None, False, DEVIATING, "program_name_not_confirmed"),
        (None, False, MISSING, "program_name_not_confirmed"),
    ],
    ids=["403", "500_applied", "timeout_applied", "deviating", "read_back_fails"],
)
async def test_the_zone_name_failure_paths(
    hass: HomeAssistant, failure, applied, read_back, key
) -> None:
    gateway = ContractGateway(zone_list(1), zone_name())
    coordinator = contract_coordinator(hass, gateway, device_type="k40")
    _plan(gateway, failure, applied, read_back)
    entity = _name_text(hass, coordinator)
    if key is None:
        await entity.async_set_value("Bad")
    else:
        with pytest.raises(HomeAssistantError):
            await entity.async_set_value("Bad")
    _sent_once(gateway, failure)


@pytest.mark.parametrize(
    ("device_type", "coded_issue", "plain_issue"),
    [
        pytest.param("k40", None, "name_no_value_config", id="k40"),
        pytest.param("K30", None, "name_no_value_config", id="k30"),
        pytest.param(None, "zone_name_not_offered", "zone_name_not_offered", id="none"),
        pytest.param(
            "commodule", "zone_name_not_offered", "zone_name_not_offered", id="other"
        ),
    ],
)
def test_the_diagnostics_name_why_a_zone_name_has_no_control(
    hass: HomeAssistant, device_type, coded_issue, plain_issue
) -> None:
    gateway = ContractGateway(
        zone_name(text="Living"),
        res(NAME2, "Kitchen"),
        res("/zones/zone3/name", coded("Bath"), writeable=0),
    )
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    names = switch_program_write_diagnostics(coordinator)["program_names"]
    assert names[NAME1] == {"editable": coded_issue is None, "issue": coded_issue}
    # A plain text without a coding gets no control, and the reason is named.
    assert names[NAME2] == {"editable": False, "issue": plain_issue}
    assert names["/zones/zone3/name"]["editable"] is False
    # Never a name itself.
    text = repr(names)
    assert "Living" not in text and "Kitchen" not in text
    assert coded("Living") not in text


# ------------------------------------------------------------ L-20: symbol


def test_a_writable_zone_symbol_is_a_disabled_selection_of_the_advertised_values():
    found = {
        item.resource_path: item
        for item in build_select_descriptions({ICON1: zone_icon()})
    }
    item = found[ICON1]
    assert item.write_policy is zone_settings.ZONE_ICON_POLICY
    assert item.translation_key == "zone_icon"
    assert item.entity_registry_enabled_default is False
    assert item.options == ICONS
    for other in (
        zone_icon(writeable=0),
        res(ICON1, "icon1"),
        res("/zones/zone1/iconX", "icon1", allowedValues=ICONS),
    ):
        paths = {
            d.resource_path for d in build_select_descriptions({other.path: other})
        }
        assert ICON1 not in paths
    # L-20: only on a K30/K40, like the zone name and the zone assignment.
    assert not build_select_descriptions({ICON1: zone_icon()}, k30_k40=False)


async def test_the_zone_symbol_is_written_once_and_read_back(hass: HomeAssistant):
    gateway = ContractGateway(zone_icon())
    coordinator = contract_coordinator(hass, gateway, device_type="k40")
    (description,) = build_select_descriptions(coordinator.resources)
    entity = BoschBuderusSelect(coordinator, description)
    entity.hass = hass
    assert entity.current_option == "icon1"
    await entity.async_select_option("icon3")
    assert gateway.sent == [SentWrite("PUT", ICON1, "icon3")]
    assert gateway.read_back_count(ICON1) >= 1
    gateway.fail_next_write(403)
    with pytest.raises(HomeAssistantError):
        await entity.async_select_option("icon2")
    assert gateway.write_count() == 2


# ------------------------------------------------- L-19, R-10: device zone


def assignment_plant(**meta) -> tuple[Resource, ...]:
    return (
        zone_list(1, 2),
        zone_name(text="Living"),
        zone_id(1, **meta),
        res(ASSIGNED, "hc1", writeable=0),
    )


def test_zone_options_name_the_listed_zones() -> None:
    resources = {item.path: item for item in assignment_plant()}
    assert zone_settings.zone_options(resources) == {"1: Living": 1, "2": 2}
    assert zone_settings.zone_options({}) == {}
    assert zone_settings.zone_options({ZONE_LIST: zone_list()}) == {}
    assert zone_settings.zone_options({ZONE_LIST: zone_list(*range(1, 66))}) == {}


def test_the_zone_of_a_writable_device_is_a_disabled_selection() -> None:
    resources = {item.path: item for item in assignment_plant()}
    (item,) = assignment_descriptions(resources)
    assert item.key == "devices:device1:zoneId:control"
    assert item.translation_key == "zone_assignment"
    assert item.entity_registry_enabled_default is False
    assert item.entity_category is EntityCategory.CONFIG
    assert assignment_descriptions(resources, k30_k40=False) == ()
    assert assignment_descriptions(resources, ControlContext(rrc_plant=True)) == ()
    assert assignment_descriptions({**resources, ZONE_LIST: zone_list()}) == ()
    for reading in (
        zone_id(1, writeable=0),
        res(ZONE_ID, "1"),
        res(ZONE_ID, True, kind="floatValue"),
        res(ZONE_ID, kind="floatValue"),
    ):
        assert assignment_descriptions({**resources, ZONE_ID: reading}) == ()


def _assignment(hass: HomeAssistant, coordinator) -> ZoneAssignmentSelect:
    (description,) = assignment_descriptions(coordinator.resources)
    entity = ZoneAssignmentSelect(coordinator, description)
    entity.hass = hass
    return entity


async def test_the_zone_of_a_device_is_written_once_and_its_circuit_read_again(
    hass: HomeAssistant,
) -> None:
    gateway = ContractGateway(*assignment_plant())
    coordinator = contract_coordinator(hass, gateway, device_type="k40")
    entity = _assignment(hass, coordinator)
    assert entity.available
    assert entity.options == ["1: Living", "2"]
    assert entity.current_option == "1: Living"
    await entity.async_select_option("2")
    assert gateway.sent == [SentWrite("PUT", ZONE_ID, 2)]
    assert ASSIGNED in gateway.read_backs
    with pytest.raises(ServiceValidationError) as caught:
        await entity.async_select_option("7")
    assert caught.value.translation_key == "select_option_unavailable"
    assert gateway.write_count() == 1


async def test_a_zone_outside_the_reported_limits_is_refused(hass: HomeAssistant):
    gateway = ContractGateway(*assignment_plant(minValue=1, maxValue=1))
    coordinator = contract_coordinator(hass, gateway, device_type="k40")
    with pytest.raises(ServiceValidationError) as caught:
        await _assignment(hass, coordinator).async_select_option("2")
    assert caught.value.translation_key == "zone_assignment_outside_limits"
    assert gateway.sent == []


async def test_a_zone_changed_on_the_gateway_is_not_overwritten(hass: HomeAssistant):
    gateway = ContractGateway(*assignment_plant())
    coordinator = contract_coordinator(hass, gateway, device_type="k40")
    gateway.state[ZONE_ID] = zone_id(2)  # changed in the app meanwhile
    with pytest.raises(ServiceValidationError) as caught:
        await _assignment(hass, coordinator).async_select_option("2")
    assert caught.value.translation_key == "write_validation_failed"
    assert gateway.sent == []


@pytest.mark.parametrize(
    ("failure", "applied", "read_back", "key"), FAILURES, ids=FAILURE_IDS
)
async def test_the_device_zone_failure_paths(
    hass: HomeAssistant, failure, applied, read_back, key
) -> None:
    gateway = ContractGateway(*assignment_plant())
    coordinator = contract_coordinator(hass, gateway, device_type="k40")
    _plan(gateway, failure, applied, read_back)
    entity = _assignment(hass, coordinator)
    if key is None:
        await entity.async_select_option("2")
    else:
        with pytest.raises(HomeAssistantError) as caught:
            await entity.async_select_option("2")
        assert caught.value.translation_key == key
    _sent_once(gateway, failure)


async def test_the_zone_of_a_device_follows_real_cycles_and_the_outage(
    hass: HomeAssistant, freezer
) -> None:
    gateway, coordinator = _cycling(hass, *assignment_plant())
    entity = _assignment(hass, coordinator)
    await _real_cycle(coordinator, freezer)
    assert entity.available and entity.current_option == "1: Living"
    # The cloud stops answering: unavailable, and nothing is sent.
    await _cloud_down(coordinator, gateway, freezer)
    assert not coordinator.last_update_success
    assert not entity.available
    with pytest.raises(HomeAssistantError):
        await entity.async_select_option("2")
    assert gateway.sent == []
    # The cloud answers again: available, and a change is sent once.
    await _answers_again(coordinator, gateway, freezer)
    assert entity.available and entity.current_option == "1: Living"
    await entity.async_select_option("2")
    assert gateway.sent == [SentWrite("PUT", ZONE_ID, 2)]
    await coordinator.async_shutdown()


# ------------------------------------------------------- R-19: the actions


def _free(numbers: frozenset[int]) -> int:
    return next(number for number in range(1, 100) if number not in numbers)


def isrc_plant(
    hass: HomeAssistant, *extra: Resource, device_type: str = "k40", apply: bool = True
):
    """A zone controller with zones 1 and 2 and radio devices 1 and 5, its
    coordinator and its device. With ``apply`` the gateway takes a change."""
    gateway = ContractGateway(
        zone_list(1, 2),
        zone_name(text="Living"),
        zone_icon(),
        # Zone 2 has a reading of its own: a known zone, not a new one.
        res(TEMP2, 20.5, kind="floatValue", writeable=0),
        device_list("device1", "device5"),
        *extra,
    )
    coordinator = contract_coordinator(hass, gateway, device_type=device_type)
    entry = coordinator.config_entry
    entry.runtime_data = BoschBuderusRuntimeData(
        client=gateway.client,
        token_manager=MagicMock(),
        gateways=(Gateway(gateway.gateway_id, device_type=device_type),),
        coordinators=(coordinator,),
    )
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, coordinator.plant_model.gateway_device.identifier)},
    )

    def take(method: str, path: str, value: Any) -> None:
        if not apply:
            return
        listed = gateway.state[ZONE_LIST]
        numbers = frozenset(listed.values)
        if method == "POST" and path == "/zones":
            new = tuple(sorted({*numbers, _free(numbers)}))
            gateway.state[ZONE_LIST] = applied_value(listed, list(new))
        elif method == "DELETE" and path.startswith("/zones/zone"):
            gone = int(path.removeprefix("/zones/zone"))
            kept = [number for number in sorted(numbers) if number != gone]
            gateway.state[ZONE_LIST] = applied_value(listed, kept)
        elif method == "DELETE" and path.startswith(f"{DEVICES}/"):
            devices = gateway.state[DEVICES]
            gateway.state[DEVICES] = replace(
                devices,
                references=tuple(r for r in devices.references if r.path != path),
            )

    gateway.apply = take
    isrc_zone_admin.async_setup_actions(hass)
    return gateway, coordinator, device.id


async def call(hass: HomeAssistant, action: str, device_id: Any, **data):
    return await hass.services.async_call(
        DOMAIN,
        action,
        {"device_id": device_id, **data},
        blocking=True,
        return_response=True,
    )


async def refused(hass: HomeAssistant, action: str, device_id: Any, key: str, **data):
    with pytest.raises(ServiceValidationError) as raised:
        await call(hass, action, device_id, **data)
    assert raised.value.translation_key == key
    return raised.value


CREATE = isrc_zone_admin.SERVICE_CREATE_ZONE
DELETE = isrc_zone_admin.SERVICE_DELETE_ZONE
REMOVE = isrc_zone_admin.SERVICE_REMOVE_DEVICE
REQUESTS = {
    CREATE: ({"name": "Küche"}, "POST", "/zones"),
    DELETE: ({"zone": 2}, "DELETE", "/zones/zone2"),
    REMOVE: ({"radio_device": "device5"}, "DELETE", "/devices/device5"),
}


async def test_a_zone_is_created_once_with_its_coded_name(hass: HomeAssistant):
    gateway, _coordinator, device_id = isrc_plant(hass)
    answer = await call(
        hass, CREATE, device_id, name=" Küche ", icon="icon3", confirm=True
    )
    assert gateway.sent == [
        SentWrite("POST", "/zones", {"name": coded("Küche"), "icon": "icon3"})
    ]
    # The list was read fresh before the request and read back after it.
    assert ZONE_LIST in gateway.reads[: len(gateway.reads) - len(gateway.read_backs)]
    assert ZONE_LIST in gateway.read_backs
    assert answer["result"] == "created" and answer["zones"] == [3]
    assert isinstance(answer["rescan"], str)


async def test_a_new_zone_takes_the_coding_its_zones_report(hass: HomeAssistant):
    gateway, _coordinator, device_id = isrc_plant(
        hass, coded_name("/zones/zone2/name", "Bad")
    )
    await call(hass, CREATE, device_id, name="Flur", confirm=True)
    assert gateway.sent == [
        SentWrite("POST", "/zones", {"name": coded("Flur", "utf-8")})
    ]


async def test_a_listed_zone_is_deleted_once(hass: HomeAssistant):
    gateway, _coordinator, device_id = isrc_plant(hass)
    answer = await call(hass, DELETE, device_id, zone=2, confirm=True)
    assert gateway.sent == [SentWrite("DELETE", "/zones/zone2", None)]
    assert answer["result"] == "deleted" and answer["zone"] == 2


@pytest.mark.parametrize("zone", [2.7, 1.5, "2.7", True, "two"])
async def test_a_zone_number_with_a_fraction_is_refused_not_cut(
    hass: HomeAssistant, zone: object
) -> None:
    gateway, _coordinator, device_id = isrc_plant(hass)
    reads = len(gateway.reads)
    with pytest.raises(Exception):  # noqa: B017 - the schema refuses it
        await call(hass, DELETE, device_id, zone=zone, confirm=True)
    assert gateway.sent == [] and len(gateway.reads) == reads


@pytest.mark.parametrize(
    ("zone", "expected"), [(2, 2), (2.0, 2), (" 2 ", 2), ("12", 12)]
)
def test_a_whole_zone_number_is_taken(zone: object, expected: int) -> None:
    assert isrc_zone_admin.whole_number(zone) == expected
    assert (
        isrc_zone_admin.DELETE_SCHEMA({"zone": zone, "device_id": "x"})["zone"]
        == expected
    )


@pytest.mark.parametrize("radio_device", ["device5", "5", " Device5 "])
async def test_a_listed_radio_device_is_removed_once(
    hass: HomeAssistant, radio_device: str
) -> None:
    gateway, _coordinator, device_id = isrc_plant(hass)
    answer = await call(
        hass, REMOVE, device_id, radio_device=radio_device, confirm=True
    )
    assert gateway.sent == [SentWrite("DELETE", "/devices/device5", None)]
    assert answer["result"] == "removed" and answer["radio_device"] == "device5"


@pytest.mark.parametrize("action", [CREATE, DELETE, REMOVE])
@pytest.mark.parametrize("confirm", [None, False])
async def test_nothing_is_read_or_sent_without_the_confirmation(
    hass: HomeAssistant, action: str, confirm: bool | None
) -> None:
    gateway, _coordinator, device_id = isrc_plant(hass)
    data = dict(REQUESTS[action][0])
    if confirm is not None:
        data["confirm"] = confirm
    reads = len(gateway.reads)
    await refused(hass, action, device_id, "isrc_confirm_required", **data)
    assert gateway.sent == [] and len(gateway.reads) == reads


async def test_an_unlisted_zone_or_device_is_refused(hass: HomeAssistant):
    gateway, _coordinator, device_id = isrc_plant(hass)
    await refused(hass, DELETE, device_id, "isrc_zone_not_listed", zone=7, confirm=True)
    await refused(
        hass,
        REMOVE,
        device_id,
        "isrc_device_not_listed",
        radio_device="9",
        confirm=True,
    )
    await refused(
        hass, REMOVE, device_id, "isrc_device_unknown", radio_device="hc1", confirm=True
    )
    assert gateway.sent == []
    for zone in (0, 100):
        with pytest.raises(Exception):  # noqa: B017 - the schema refuses it
            await call(hass, DELETE, device_id, zone=zone, confirm=True)
    assert gateway.sent == []


async def test_a_name_or_symbol_the_gateway_cannot_take_is_refused(hass: HomeAssistant):
    gateway, _coordinator, device_id = isrc_plant(hass)
    error = await refused(
        hass, CREATE, device_id, "program_name_too_long", name="x" * 50, confirm=True
    )
    assert error.translation_placeholders == {"max": "49", "charset": "UTF16"}
    await refused(
        hass, CREATE, device_id, "program_name_empty", name="  ", confirm=True
    )
    await refused(
        hass, CREATE, device_id, "program_name_charset", name="Bad" + BELL, confirm=True
    )
    await refused(
        hass,
        CREATE,
        device_id,
        "isrc_icon_unknown",
        name="Bad",
        icon="sun",
        confirm=True,
    )
    assert gateway.sent == []


async def test_no_symbol_is_taken_without_advertised_ones(
    hass: HomeAssistant,
) -> None:
    gateway, coordinator, device_id = isrc_plant(hass)
    gateway.state.pop(ICON1)
    coordinator.resources.pop(ICON1)
    coordinator.data.pop(ICON1)
    reads = len(gateway.reads)
    for icon in ("sofa", "icon1", "a b"):
        await refused(
            hass,
            CREATE,
            device_id,
            "isrc_icon_unknown",
            name="Bad",
            icon=icon,
            confirm=True,
        )
    assert gateway.sent == [] and len(gateway.reads) == reads
    # Without a symbol the zone is created.
    await call(hass, CREATE, device_id, name="Bad", icon=" ", confirm=True)
    assert gateway.sent == [SentWrite("POST", "/zones", {"name": coded("Bad")})]


@pytest.mark.parametrize(
    "config",
    [
        pytest.param(
            {"charset": "EBCDIC", "codingType": "base64", "maxLength": 20},
            id="charset",
        ),
        pytest.param(
            {"charset": "UTF-8", "codingType": "hex", "maxLength": 20}, id="coding"
        ),
        pytest.param({"charset": "UTF-8", "codingType": "base64"}, id="no_length"),
        pytest.param("UTF-8", id="no_object"),
    ],
)
async def test_a_reported_unknown_name_coding_refuses_a_new_zone(
    hass: HomeAssistant, config: object
) -> None:
    gateway, coordinator, device_id = isrc_plant(
        hass, res(NAME2, coded("Bad", "utf-8"), valueConfig=config)
    )
    reads = len(gateway.reads)
    await refused(
        hass, CREATE, device_id, "isrc_name_coding_unknown", name="Flur", confirm=True
    )
    assert gateway.sent == [] and len(gateway.reads) == reads
    # A known coding of another zone name is taken.
    coordinator.data[NAME1] = replace(coordinator.data[NAME1], resource=coded_name())
    await call(hass, CREATE, device_id, name="Flur", confirm=True)
    assert gateway.sent == [
        SentWrite("POST", "/zones", {"name": coded("Flur", "utf-8")})
    ]


@pytest.mark.parametrize(
    ("device_type", "checked"), [("icom", True), ("rrc2", True), ("k40", False)]
)
async def test_only_a_k30_k40_zone_controller_takes_the_actions(
    hass: HomeAssistant, device_type: str, checked: bool
) -> None:
    gateway, coordinator, device_id = isrc_plant(hass, device_type=device_type)
    coordinator.room_controller_checked = checked
    await refused(hass, CREATE, device_id, "isrc_not_supported", name="B", confirm=True)
    assert gateway.sent == []


async def test_without_a_zone_list_or_device_list_nothing_is_sent(hass: HomeAssistant):
    gateway, coordinator, device_id = isrc_plant(hass)
    coordinator.resources.pop(DEVICES)
    await refused(
        hass, REMOVE, device_id, "isrc_not_supported", radio_device="5", confirm=True
    )
    coordinator.resources.pop(ZONE_LIST)
    await refused(hass, DELETE, device_id, "isrc_not_supported", zone=2, confirm=True)
    assert gateway.sent == []


async def test_one_gateway_device_exactly(hass: HomeAssistant):
    gateway, _coordinator, device_id = isrc_plant(hass)
    await refused(
        hass, CREATE, [device_id, "other"], "isrc_one_gateway", name="B", confirm=True
    )
    await refused(hass, CREATE, "unknown", "isrc_no_target", name="B", confirm=True)
    assert gateway.sent == []


async def test_without_a_cloud_account_nothing_is_sent(hass: HomeAssistant):
    gateway, coordinator, device_id = isrc_plant(hass)
    coordinator.view_capabilities = replace(
        coordinator.view_capabilities, account_features=frozenset()
    )
    await refused(
        hass, CREATE, device_id, "action_needs_cloud_account", name="B", confirm=True
    )
    assert gateway.sent == []


async def test_an_unreadable_list_sends_nothing(hass: HomeAssistant):
    gateway, _coordinator, device_id = isrc_plant(hass)
    gateway.state[ZONE_LIST] = res(ZONE_LIST, "broken")
    await refused(hass, DELETE, device_id, "isrc_list_unreadable", zone=2, confirm=True)
    gateway.state[DEVICES] = res(DEVICES, "broken")
    await refused(
        hass, REMOVE, device_id, "isrc_list_unreadable", radio_device="5", confirm=True
    )
    assert gateway.sent == []


ISRC_FAILURES = [
    (403, False, "write_refused"),
    (404, False, "write_refused"),
    (412, False, "write_refused_precondition"),
    (429, False, "write_rate_limited"),
    (500, False, "write_not_confirmed"),
    (500, True, None),
    (TIMEOUT, True, None),
    (TIMEOUT, False, "write_not_confirmed"),
    (UNREADABLE, True, None),
]
ISRC_IDS = [
    "403",
    "404",
    "412",
    "429",
    "500",
    "500_applied",
    "timeout_applied",
    "timeout",
    "unreadable_applied",
]


@pytest.mark.parametrize("action", [CREATE, DELETE, REMOVE])
@pytest.mark.parametrize(("failure", "applied", "key"), ISRC_FAILURES, ids=ISRC_IDS)
async def test_the_failure_paths_of_the_actions(
    hass: HomeAssistant, action: str, failure, applied: bool, key: str | None
) -> None:
    gateway, _coordinator, device_id = isrc_plant(hass)
    data, method, path = REQUESTS[action]
    gateway.fail_next_write(failure, applied=applied)
    if key is None:
        await call(hass, action, device_id, **data, confirm=True)
    else:
        with pytest.raises(HomeAssistantError) as caught:
            await call(hass, action, device_id, **data, confirm=True)
        assert caught.value.translation_key == key
    # Exactly one request, never repeated.
    assert [(item.method, item.path) for item in gateway.sent] == [(method, path)]
    if failure in REFUSED:
        assert gateway.read_backs == []


@pytest.mark.parametrize("action", [CREATE, DELETE, REMOVE])
async def test_an_unconfirmed_change_blocks_the_same_action(
    hass: HomeAssistant, action: str
) -> None:
    gateway, _coordinator, device_id = isrc_plant(hass, apply=False)
    data, method, path = REQUESTS[action]
    with pytest.raises(HomeAssistantError) as caught:
        await call(hass, action, device_id, **data, confirm=True)
    assert caught.value.translation_key == "write_not_confirmed"
    await refused(hass, action, device_id, "isrc_change_pending", **data, confirm=True)
    assert [(item.method, item.path) for item in gateway.sent] == [(method, path)]


async def test_an_open_creation_that_shows_later_is_the_answer(
    hass: HomeAssistant,
) -> None:
    gateway, _coordinator, device_id = isrc_plant(hass, apply=False)
    with pytest.raises(HomeAssistantError) as caught:
        await call(hass, CREATE, device_id, name="Bad", confirm=True)
    assert caught.value.translation_key == "write_not_confirmed"
    # The zone shows on the gateway only later.
    gateway.state[ZONE_LIST] = zone_list(1, 2, 3)
    answer = await call(hass, CREATE, device_id, name="Bad", confirm=True)
    assert answer["result"] == "created" and answer["zones"] == [3]
    # Exactly one POST: the earlier request created the zone.
    assert gateway.write_count("POST", "/zones") == 1
    # The guard is released: a further creation is a new one.
    gateway.apply = lambda method, path, value: gateway.state.__setitem__(
        ZONE_LIST, zone_list(1, 2, 3, 4)
    )
    answer = await call(hass, CREATE, device_id, name="Flur", confirm=True)
    assert answer["zones"] == [4]
    assert gateway.write_count("POST", "/zones") == 2


NAME3 = "/zones/zone3/name"


async def test_a_creation_of_another_zone_is_refused_while_one_is_open(
    hass: HomeAssistant,
) -> None:
    gateway, _coordinator, device_id = isrc_plant(hass, apply=False)
    with pytest.raises(HomeAssistantError) as caught:
        await call(hass, CREATE, device_id, name="Bad", confirm=True)
    assert caught.value.translation_key == "write_not_confirmed"
    # Another name or another symbol while "Bad" is open: refused, nothing sent.
    await refused(
        hass, CREATE, device_id, "isrc_create_other_open", name="Flur", confirm=True
    )
    await refused(
        hass,
        CREATE,
        device_id,
        "isrc_create_other_open",
        name="Bad",
        icon="icon2",
        confirm=True,
    )
    # The same name (blanks around it do not count): the usual refusal.
    await refused(
        hass, CREATE, device_id, "isrc_change_pending", name=" Bad ", confirm=True
    )
    assert gateway.write_count("POST", "/zones") == 1
    # Still open and not shown: nothing new, no search of the plant.
    assert _coordinator.rescan_result is None
    # "Bad" shows only now: a call for "Flur" is not answered with its zone,
    # but the new zone gets a search of the plant (nothing is sent).
    gateway.state[ZONE_LIST] = zone_list(1, 2, 3)
    await refused(
        hass, CREATE, device_id, "isrc_create_other_open", name="Flur", confirm=True
    )
    assert gateway.write_count("POST", "/zones") == 1
    assert _coordinator.rescan_result == "planned"
    _coordinator.rescan_result = None
    _coordinator._rescan_due = None
    # The guard is released; "Bad" is listed now and is not created again.
    gateway.state[NAME3] = zone_name(NAME3, "Bad")
    await refused(
        hass, CREATE, device_id, "isrc_zone_name_taken", name="Bad", confirm=True
    )
    assert gateway.write_count("POST", "/zones") == 1
    assert _coordinator.rescan_result == "planned"  # zone 3 is new to it
    # "Flur" is a new zone: sent once.
    gateway.apply = lambda method, path, value: gateway.state.__setitem__(
        ZONE_LIST, zone_list(1, 2, 3, 4)
    )
    answer = await call(hass, CREATE, device_id, name="Flur", confirm=True)
    assert answer["result"] == "created" and answer["zones"] == [4]
    assert gateway.sent[-1] == SentWrite("POST", "/zones", {"name": coded("Flur")})
    assert gateway.write_count("POST", "/zones") == 2


async def test_a_zone_the_list_reading_knows_still_gets_a_search(
    hass: HomeAssistant,
) -> None:
    gateway, coordinator, device_id = isrc_plant(hass, apply=False)
    with pytest.raises(HomeAssistantError) as caught:
        await call(hass, CREATE, device_id, name="Bad", confirm=True)
    assert caught.value.translation_key == "write_not_confirmed"
    # The regular reading of the list shows zone 3 already; it has no
    # entities, as no search found a resource of it.
    gateway.state[ZONE_LIST] = zone_list(1, 2, 3)
    coordinator.data[ZONE_LIST] = replace(
        coordinator.data[ZONE_LIST], resource=zone_list(1, 2, 3)
    )
    await refused(
        hass, CREATE, device_id, "isrc_create_other_open", name="Flur", confirm=True
    )
    assert coordinator.rescan_result == "planned"
    coordinator.rescan_result = None
    coordinator._rescan_due = None
    gateway.state[NAME3] = zone_name(NAME3, "Bad")
    await refused(
        hass, CREATE, device_id, "isrc_zone_name_taken", name="Bad", confirm=True
    )
    assert coordinator.rescan_result == "planned"
    assert gateway.write_count("POST", "/zones") == 1


async def test_a_zone_a_search_found_gets_no_further_search(
    hass: HomeAssistant,
) -> None:
    gateway, coordinator, device_id = isrc_plant(hass, apply=False)
    with pytest.raises(HomeAssistantError) as caught:
        await call(hass, CREATE, device_id, name="Bad", confirm=True)
    assert caught.value.translation_key == "write_not_confirmed"
    gateway.state[ZONE_LIST] = zone_list(1, 2, 3)
    # A search found zone 3 already; no reading of it yet.
    coordinator.resources[NAME3] = zone_name(NAME3, "Bad")
    assert NAME3 not in coordinator.data
    await refused(
        hass, CREATE, device_id, "isrc_create_other_open", name="Flur", confirm=True
    )
    assert coordinator.rescan_result is None


async def test_an_unreadable_list_after_the_refusal_keeps_the_refusal(
    hass: HomeAssistant,
) -> None:
    gateway, coordinator, device_id = isrc_plant(hass, apply=False)
    with pytest.raises(HomeAssistantError) as caught:
        await call(hass, CREATE, device_id, name="Bad", confirm=True)
    assert caught.value.translation_key == "write_not_confirmed"
    gateway.state[ZONE_LIST] = zone_list(1, 2, 3)
    single = gateway.client.get_resource.side_effect
    list_reads = 0

    async def flaky(gateway_id: str, path: str):
        nonlocal list_reads
        if path == ZONE_LIST:
            list_reads += 1
            if list_reads > 1:  # the read after the refusal
                raise RequestTimeout("PointT request timed out")
        return await single(gateway_id, path)

    gateway.client.get_resource.side_effect = flaky
    await refused(
        hass, CREATE, device_id, "isrc_create_other_open", name="Flur", confirm=True
    )
    assert list_reads == 2
    assert coordinator.rescan_result is None  # left to the next search
    assert gateway.write_count("POST", "/zones") == 1


async def test_a_broken_list_after_the_refusal_keeps_the_refusal(
    hass: HomeAssistant,
) -> None:
    gateway, coordinator, device_id = isrc_plant(hass, apply=False)
    with pytest.raises(HomeAssistantError) as caught:
        await call(hass, CREATE, device_id, name="Bad", confirm=True)
    assert caught.value.translation_key == "write_not_confirmed"
    gateway.state[ZONE_LIST] = zone_list(1, 2, 3)
    single = gateway.client.get_resource.side_effect
    list_reads = 0

    async def broken(gateway_id: str, path: str):
        nonlocal list_reads
        reading = await single(gateway_id, path)
        if path == ZONE_LIST:
            list_reads += 1
            if list_reads > 1:  # the read after the refusal: no valid list
                return replace(reading, values=("broken",))
        return reading

    gateway.client.get_resource.side_effect = broken
    await refused(
        hass, CREATE, device_id, "isrc_create_other_open", name="Flur", confirm=True
    )
    assert list_reads == 2
    # A broken list names no new zone: no search, left to the next one.
    assert coordinator.rescan_result is None
    assert gateway.write_count("POST", "/zones") == 1


async def test_without_readings_a_listed_name_is_refused_and_searched(
    hass: HomeAssistant,
) -> None:
    gateway, coordinator, device_id = isrc_plant(hass, apply=False)
    gateway.state[ZONE_LIST] = zone_list(1, 2, 3)
    gateway.state[NAME3] = zone_name(NAME3, "Bad")
    # No regular reading yet (the first cycle has not ended).
    coordinator.data = None
    await refused(
        hass, CREATE, device_id, "isrc_zone_name_taken", name="Bad", confirm=True
    )
    assert gateway.sent == []
    # Zone 3 has no resource of its own: the plant is searched.
    assert coordinator.rescan_result == "planned"


async def test_a_known_name_unreadable_now_still_counts(
    hass: HomeAssistant,
) -> None:
    gateway, coordinator, device_id = isrc_plant(
        hass, coded_name(NAME2, "Bad"), apply=True
    )
    del gateway.state[NAME2]  # the fresh read answers 404
    await refused(
        hass, CREATE, device_id, "isrc_zone_name_taken", name="Bad", confirm=True
    )
    assert gateway.sent == []
    assert coordinator.rescan_result is None


@pytest.mark.parametrize("ended", ["expired", "restart"])
async def test_a_zone_that_shows_after_the_block_is_not_created_twice(
    hass: HomeAssistant, ended: str
) -> None:
    gateway, coordinator, device_id = isrc_plant(hass, apply=False)
    with pytest.raises(HomeAssistantError) as caught:
        await call(hass, CREATE, device_id, name="Bad", confirm=True)
    assert caught.value.translation_key == "write_not_confirmed"
    writes = coordinator.rrc_struct_writes
    if ended == "expired":
        clock = writes._clock
        writes._clock = lambda: clock() + PENDING_EXPIRY_SECONDS
    else:
        writes._pending.clear()  # a restart keeps no open creation
    # The zone shows with its name, which no regular reading knows yet.
    gateway.state[ZONE_LIST] = zone_list(1, 2, 3)
    gateway.state[NAME3] = zone_name(NAME3, "Bad")
    assert NAME3 not in coordinator.data
    reads = len(gateway.reads)
    assert coordinator.rescan_result is None
    await refused(
        hass, CREATE, device_id, "isrc_zone_name_taken", name=" Bad ", confirm=True
    )
    # Read fresh: the list and the name of the zone the readings do not know.
    assert NAME3 in gateway.reads[reads:]
    assert gateway.write_count("POST", "/zones") == 1
    # The zone is new to the readings: the plant is searched again.
    assert coordinator.rescan_result == "planned"


async def test_a_name_a_listed_zone_has_is_refused(hass: HomeAssistant) -> None:
    gateway, coordinator, device_id = isrc_plant(
        hass, coded_name(NAME2, "Bad"), apply=True
    )
    reads = len(gateway.reads)
    # Known from the regular readings (in their coding): a match is read
    # fresh once, a name without a match is not read.
    for name in ("Living", "Bad"):
        await refused(
            hass, CREATE, device_id, "isrc_zone_name_taken", name=name, confirm=True
        )
    assert gateway.reads[reads:].count(NAME1) == 1
    assert gateway.reads[reads:].count(NAME2) == 1
    assert gateway.sent == []
    # Known zones: no search of the plant.
    assert coordinator.rescan_result is None
    # A name that cannot be decoded, or another name, is no match.
    coordinator.data[NAME2] = replace(
        coordinator.data[NAME2],
        resource=res(
            NAME2,
            "%%%",
            valueConfig={"charset": "UTF-8", "codingType": "base64", "maxLength": 20},
        ),
    )
    answer = await call(hass, CREATE, device_id, name="Bad", confirm=True)
    assert answer["result"] == "created"
    assert gateway.sent == [
        SentWrite("POST", "/zones", {"name": coded("Bad", "utf-8")})
    ]


async def test_a_zone_renamed_in_the_app_does_not_block_its_old_name(
    hass: HomeAssistant,
) -> None:
    gateway, _coordinator, device_id = isrc_plant(
        hass, coded_name(NAME2, "Bad"), apply=True
    )
    # Renamed in the app; the regular readings still know "Bad".
    gateway.state[NAME2] = coded_name(NAME2, "Bath")
    reads = len(gateway.reads)
    answer = await call(hass, CREATE, device_id, name="Bad", confirm=True)
    assert answer["result"] == "created"
    assert gateway.reads[reads:].count(NAME2) == 1
    assert gateway.sent == [
        SentWrite("POST", "/zones", {"name": coded("Bad", "utf-8")})
    ]


async def test_a_list_unreadable_after_the_request_leaves_it_unconfirmed(
    hass: HomeAssistant,
) -> None:
    gateway, _coordinator, device_id = isrc_plant(hass)

    def broken(method: str, path: str, value: Any) -> None:
        gateway.state[ZONE_LIST] = res(ZONE_LIST, "broken")

    gateway.apply = broken
    with pytest.raises(HomeAssistantError) as caught:
        await call(hass, CREATE, device_id, name="Bad", confirm=True)
    assert caught.value.translation_key == "write_not_confirmed"
    assert gateway.write_count() == 1


@pytest.mark.parametrize(
    ("action", "path", "shown", "not_shown"),
    [
        (CREATE, ZONE_LIST, zone_list(1, 2, 3), zone_list(1, 2)),
        (DELETE, ZONE_LIST, zone_list(1), zone_list(1, 2)),
        (REMOVE, DEVICES, device_list("device1"), device_list("device1", "device5")),
    ],
)
async def test_a_later_reading_can_confirm_an_open_change(
    hass: HomeAssistant, action: str, path: str, shown, not_shown
) -> None:
    _gateway, coordinator, device_id = isrc_plant(hass, apply=False)
    data = REQUESTS[action][0]
    with pytest.raises(HomeAssistantError):
        await call(hass, action, device_id, **data, confirm=True)
    check = coordinator.rrc_write_stats._late[path].check
    assert check(shown)
    assert not check(not_shown)
    assert not check(res(path, "broken"))


@pytest.mark.parametrize(
    ("error", "key"),
    [
        (isrc_zone_admin.WriteBusy("busy"), "write_busy"),
        (
            isrc_zone_admin.AuthenticationError("signed out"),
            "write_authentication_failed",
        ),
        (isrc_zone_admin.RateLimited(30.0), "write_rate_limited"),
        (isrc_zone_admin.PointTError("other"), "write_failed"),
        (isrc_zone_admin.WriteValidationError("list"), "isrc_list_unreadable"),
    ],
)
def test_the_messages_of_a_failed_change(error, key: str) -> None:
    assert isrc_zone_admin._translated(error).translation_key == key


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("device5", "/devices/device5"),
        (" 12 ", "/devices/device12"),
        (7, "/devices/device7"),
        (True, None),
        ("device0", None),
        ("device1000", None),
        (None, None),
    ],
)
def test_the_radio_device_is_named_by_its_number(value, expected) -> None:
    assert isrc_zone_admin.device_path(value) == expected
