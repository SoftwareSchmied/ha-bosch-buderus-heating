"""P06.8: the names of the heating and hot water circuits on K30/K40.

A text control, disabled by default, where the gateway reports the name as
writable with a known coding (``valueConfig``); written in that coding, read
back decoded. Never on iCom or a room controller. The fixtures here are
synthetic.
"""

from __future__ import annotations

import base64
import json
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.exceptions import ServiceValidationError

from custom_components.bosch_buderus_heating import text as text_platform
from custom_components.bosch_buderus_heating.device import _configured_logical_name
from custom_components.bosch_buderus_heating.diagnostics import (
    switch_program_write_diagnostics,
)
from custom_components.bosch_buderus_heating.pointt import WriteNotConfirmed
from custom_components.bosch_buderus_heating.pointt.models import Gateway
from custom_components.bosch_buderus_heating.program_names import (
    decoded_name,
    encode_name,
    is_circuit_name_path,
    k30_k40_gateway,
    value_config,
)
from custom_components.bosch_buderus_heating.switch_program_service import (
    SwitchProgramService,
)
from custom_components.bosch_buderus_heating.write_policies import (
    ContractRejected,
    ControlContext,
)
from tests import test_dynamic_controls
from tests.program_kind_helpers import CountingGateway, resource

HC_NAME = "/heatingCircuits/hc1/name"
DHW_NAME = "/dhwCircuits/dhw1/name"


def coded(text: str, codec: str) -> str:
    return base64.b64encode(text.encode(codec)).decode("ascii")


def item(path=HC_NAME, *, value=None, charset="UTF-16", coding="base64", **extra):
    """A synthetic circuit name."""
    config = {"charset": charset, "codingType": coding, "maxLength": 20}
    result = {
        "id": path,
        "type": "stringValue",
        "writeable": 1,
        "value": coded("Heizkreis", "utf-16-be") if value is None else value,
        "valueConfig": config,
    }
    result.update(extra)
    return result


@pytest.fixture
def environment(hass, enable_custom_integrations):
    yield from test_dynamic_controls.environment.__wrapped__(hass)


def gateway_for(environment, *items, device_type="k40") -> CountingGateway:
    coordinator, client, _ = environment
    coordinator.gateway = Gateway(
        coordinator.gateway.gateway_id, device_type=device_type
    )
    coordinator._switch_program_service = SwitchProgramService(
        client, sleep=AsyncMock()
    )
    return CountingGateway(
        coordinator, client, {entry["id"]: entry for entry in (items or (item(),))}
    )


# The control ------------------------------------------------------------------


@pytest.mark.parametrize("path", [HC_NAME, DHW_NAME, "/heatingCircuits/hc12/name"])
def test_circuit_names_are_recognised(path):
    assert is_circuit_name_path(path)


@pytest.mark.parametrize("path", ["/zones/zone1/name", "/heatingCircuits/hc1/nameA"])
def test_other_names_are_not_circuit_names(path):
    assert not is_circuit_name_path(path)


@pytest.mark.parametrize(
    ("device_type", "expected"),
    [
        ("k40", True),
        ("K40RF", True),
        ("mx300", True),
        ("k30", True),
        ("icom", False),
        ("rrc2", False),
        ("commodule", False),
        (None, False),
    ],
)
def test_only_k30_and_k40_gateways_get_circuit_names(device_type, expected):
    assert k30_k40_gateway(device_type) is expected


def test_a_control_per_writable_circuit_name_disabled_by_default():
    resources = {
        HC_NAME: resource(item()),
        DHW_NAME: resource(item(DHW_NAME, charset="UTF-8", value=coded("WW", "utf-8"))),
    }
    found = {
        description.resource_path: description
        for description in text_platform.descriptions(resources, circuit_names=True)
    }
    assert set(found) == {HC_NAME, DHW_NAME}
    for description in found.values():
        assert description.translation_key == "circuit_name"
        assert description.entity_registry_enabled_default is False
        assert description.native_max == 20
        assert description.key in ("heatingCircuits:hc1:name", "dhwCircuits:dhw1:name")
    # Not on other gateways and not on a room controller.
    assert text_platform.descriptions(resources) == ()
    assert (
        text_platform.descriptions(
            resources, ControlContext(rrc_plant=True), circuit_names=True
        )
        == ()
    )


@pytest.mark.parametrize(
    "change",
    [
        {"writeable": 0},
        {"valueConfig": None},
        {"valueConfig": {"charset": "EBCDIC", "codingType": "base64", "maxLength": 20}},
        {"valueConfig": {"charset": "UTF-8", "codingType": "base64", "maxLength": 0}},
        {"value": "not base64!"},
    ],
)
def test_no_control_without_a_writable_known_coding(change):
    entry = item() | change
    if entry.get("valueConfig") is None:
        entry.pop("valueConfig")
    assert (
        text_platform.descriptions({HC_NAME: resource(entry)}, circuit_names=True) == ()
    )


@pytest.mark.parametrize(
    ("device_type", "allowed"), [("k40", True), ("MX300", True), ("commodule", False)]
)
def test_the_platform_asks_for_circuit_names_only_on_k30_k40(
    environment, device_type, allowed
):
    coordinator, _client, _ = environment
    coordinator.gateway = Gateway("synthetic-gateway", device_type=device_type)
    # The platform scope of Home Assistant: the room name tracker of a room
    # controller (R-16) registers its listener there.
    unloads: list = []
    entry = SimpleNamespace(
        coordinators=(coordinator,), wallboxes=(), async_on_unload=unloads.append
    )
    track = MagicMock()
    original = text_platform.track_control_entities
    text_platform.track_control_entities = track
    try:
        text_platform._setup_entities(entry, [].extend)
    finally:
        text_platform.track_control_entities = original
        for unload in unloads:
            unload()
    build = track.call_args.args[3]
    assert build.keywords == {"circuit_names": allowed}


# Coding ----------------------------------------------------------------------


def test_utf16_refuses_characters_beyond_single_code_units():
    config = value_config(resource(item()))
    with pytest.raises(ContractRejected, match="program_name_charset"):
        encode_name("Bad \U0001f6c1", config)
    assert base64.b64decode(encode_name("Fußboden", config)).decode("utf-16-be") == (
        "Fußboden"
    )


@pytest.mark.parametrize(
    ("text", "issue"),
    [("", "program_name_empty"), ("x" * 21, "program_name_too_long")],
)
def test_an_empty_or_too_long_name_is_not_written(text, issue):
    with pytest.raises(ContractRejected, match=issue):
        encode_name(text, value_config(resource(item())))


# Writing (the real coordinator write) ------------------------------------------


async def test_a_utf16_name_is_written_once_and_shown(environment, caplog):
    caplog.set_level(logging.DEBUG)
    gateway = gateway_for(environment)
    (description,) = text_platform.descriptions(
        {HC_NAME: gateway.read(HC_NAME)}, circuit_names=True
    )
    entity = text_platform.ProgramNameText(gateway.coordinator, description)
    entity.hass = gateway.coordinator.hass
    assert entity.native_value == "Heizkreis"
    await entity.async_set_value("Fußboden")
    assert gateway.value_puts == [(HC_NAME, coded("Fußboden", "utf-16-be"))]
    assert decoded_name(gateway.coordinator.data[HC_NAME].resource) == "Fußboden"
    assert entity.native_value == "Fußboden"
    # A name is user input: never in the log.
    assert "Fußboden" not in caplog.text and "Heizkreis" not in caplog.text


async def test_a_utf8_name_is_written_and_the_device_shows_it_as_text(environment):
    gateway = gateway_for(
        environment, item(DHW_NAME, charset="UTF-8", value=coded("Speicher", "utf-8"))
    )
    await gateway.coordinator.async_write_program_name(
        gateway.read(DHW_NAME), "Bad & Küche"
    )
    assert gateway.value_puts == [(DHW_NAME, coded("Bad & Küche", "utf-8"))]
    assert (
        _configured_logical_name(
            gateway.coordinator, "/dhwCircuits/dhw1/actualTemp", "dhw1"
        )
        == "Bad & Küche"
    )


async def test_an_ascii_name_refuses_umlauts_and_sends_nothing(environment):
    gateway = gateway_for(
        environment, item(charset="US-ASCII", coding="ascii", value="Heizung")
    )
    (description,) = text_platform.descriptions(
        {HC_NAME: gateway.read(HC_NAME)}, circuit_names=True
    )
    entity = text_platform.ProgramNameText(gateway.coordinator, description)
    entity.hass = gateway.coordinator.hass
    with pytest.raises(ServiceValidationError) as err:
        await entity.async_set_value("Küche")
    assert err.value.translation_key == "program_name_charset"
    assert gateway.puts == 0


async def test_a_name_changed_in_the_app_sends_nothing(environment):
    gateway = gateway_for(environment)
    shown = gateway.read(HC_NAME)
    gateway.change(HC_NAME, value=coded("Anders", "utf-16-be"))
    with pytest.raises(ContractRejected, match="program_name_changed"):
        await gateway.coordinator.async_write_program_name(shown, "Fußboden")
    assert gateway.puts == 0


async def test_an_unconfirmed_name_is_not_sent_again(environment):
    gateway = gateway_for(environment)
    gateway.ignore_writes = True
    with pytest.raises(WriteNotConfirmed):
        await gateway.coordinator.async_write_program_name(
            gateway.read(HC_NAME), "Fußboden"
        )
    assert len(gateway.value_puts) == 1


@pytest.mark.parametrize(
    ("device_type", "issue"), [("k40", None), ("commodule", "circuit_name_not_offered")]
)
def test_the_diagnostics_name_no_circuit_name(environment, device_type, issue):
    gateway = gateway_for(environment, device_type=device_type)
    names = switch_program_write_diagnostics(gateway.coordinator)["program_names"]
    assert names[HC_NAME] == {"editable": issue is None, "issue": issue}
    assert "Heizkreis" not in json.dumps(names)
