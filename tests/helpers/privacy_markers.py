"""Privacy markers for the plant model (X40, invariant I7).

``tests/fixtures/x40-privacy-markers.json`` holds the module list of a K40-class
gateway as the cloud (``/system/info``) and the local access
(``/system/basicInfo``) report it, with the marker ``PRIVACYMARK`` in every
identifying field: serial and module numbers (``No``, ``ProductSerialNumber``,
``ModuleSerialNumber``), the product UUID, the gateway ID of the local answer,
a product name that is the row's own serial number, a version that is an
identifier of the same row, and software and article identifiers
(``SwIdenStr``, ``ProductTtn``, ``ModuleTtn``) with unsafe characters.

``gather_channels`` collects every place a value of the plant can reach in
Home Assistant: states, attributes, restore data, the device registry, the
diagnostics of the entry and of each device, the anonymized inventory, the log
and the stored files. ``assert_no_markers`` fails with the names of the
channels that contain a marker (never with the values).

Open Web API channels (OA-T0, plan 8.1): ``log_channel`` (every logger at
DEBUG, aiohttp and homeassistant included, with exception texts),
``issue_channel`` (repairs with their placeholders), ``flow_channel`` (form
and abort placeholders, errors), ``exception_channel`` (texts, arguments,
notes and causes), ``request_gate_channel`` and ``cloud_pauses_channel``
(the two stored files) and ``gate_diagnostics_channel``.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable, Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from custom_components.bosch_buderus_heating.local_api.catalog import request_for_path
from custom_components.bosch_buderus_heating.local_api.decoder import decode_resource
from custom_components.bosch_buderus_heating.local_api.models import LocalObservation
from custom_components.bosch_buderus_heating.pointt import Resource
from custom_components.bosch_buderus_heating.pointt.parsers import parse_resource

FIXTURE = Path(__file__).parents[1] / "fixtures" / "x40-privacy-markers.json"
MARKER = "PRIVACYMARK"


def fixture() -> dict[str, Any]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def system_info() -> Resource:
    """The cloud module list with the markers."""
    return parse_resource(fixture()["system_info"])


def basic_info(
    context: Any, observed_at: datetime, observed_monotonic: float
) -> LocalObservation:
    """The local module list with the markers, decoded like a local read."""
    body = fixture()["basic_info"]
    return decode_resource(
        request_for_path("/system/basicInfo"),
        json.dumps(body).encode(),
        context=context,
        observed_at=observed_at,
        observed_monotonic=observed_monotonic,
    )


def _text(value: Any) -> str:
    return json.dumps(value, default=repr, sort_keys=True, ensure_ascii=False)


def device_rows(hass: HomeAssistant, entry_id: str) -> list[dict[str, Any]]:
    """Every field of the entry's devices that a user or an export can see."""
    return [
        {
            "identifiers": sorted(map(list, device.identifiers)),
            "connections": sorted(map(list, device.connections)),
            "name": device.name,
            "name_by_user": device.name_by_user,
            "model": device.model,
            "model_id": device.model_id,
            "manufacturer": device.manufacturer,
            "sw_version": device.sw_version,
            "hw_version": device.hw_version,
            "serial_number": device.serial_number,
            "configuration_url": device.configuration_url,
            "area_id": device.area_id,
        }
        for device in dr.async_entries_for_config_entry(dr.async_get(hass), entry_id)
    ]


def state_channels(hass: HomeAssistant) -> dict[str, str]:
    states = hass.states.async_all()
    return {
        "states": _text(sorted((item.entity_id, item.state) for item in states)),
        "attributes": _text(
            sorted((item.entity_id, dict(item.attributes)) for item in states)
        ),
    }


async def restore_channel(hass: HomeAssistant, storage: Mapping[str, Any]) -> str:
    """The restore data of every entity, as Home Assistant stores it."""
    from homeassistant.helpers import restore_state

    data = restore_state.async_get(hass)
    await data.async_dump_states()
    return _text(storage.get(restore_state.STORAGE_KEY))


async def diagnostics_channels(
    hass: HomeAssistant, entry: ConfigEntry
) -> dict[str, str]:
    """The diagnostics of the entry and of each device, and the anonymized
    inventory built from the entry's diagnostics."""
    from custom_components.bosch_buderus_heating.diagnostics import (
        async_get_config_entry_diagnostics,
        async_get_device_diagnostics,
    )
    from custom_components.bosch_buderus_heating.inventory import (
        build_anonymized_inventory,
    )

    report = await async_get_config_entry_diagnostics(hass, entry)
    channels = {
        "diagnostics": _text(report),
        "anonymized_inventory": _text(build_anonymized_inventory(report)),
    }
    for index, device in enumerate(
        dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    ):
        channels[f"device_diagnostics_{index}"] = _text(
            await async_get_device_diagnostics(hass, entry, device)
        )
    return channels


def storage_channel(storage: Mapping[str, Any]) -> str:
    """Every stored file (the calculated values, the discovery inventory, ...)."""
    return _text(dict(storage))


# ---------------------------------------------------- Open Web API channels
DOMAIN = "bosch_buderus_heating"
REQUEST_GATE_STORE = f"{DOMAIN}.request_gate"
CLOUD_PAUSES_STORE = f"{DOMAIN}.cloud_pauses"
LOGGERS = ("", "aiohttp", "homeassistant", "custom_components")


def capture_all_logs(caplog: pytest.LogCaptureFixture) -> None:
    """Every logger at DEBUG (call before the code under test runs)."""
    for name in LOGGERS:
        caplog.set_level(logging.DEBUG, logger=name or None)


def log_channel(caplog: pytest.LogCaptureFixture) -> str:
    """Messages, raw arguments and exception texts of every record."""
    formatter = logging.Formatter()
    rows = []
    for record in caplog.records:
        rows.append(
            [
                record.name,
                record.getMessage(),
                repr(record.args),
                formatter.formatException(record.exc_info) if record.exc_info else "",
                record.stack_info or "",
            ]
        )
    return _text(rows)


def issue_channel(hass: HomeAssistant) -> str:
    """Repairs of the integration: IDs, placeholders, data and links."""
    from homeassistant.helpers import issue_registry as ir

    rows = [
        {
            "issue_id": issue.issue_id,
            "translation_key": issue.translation_key,
            "placeholders": issue.translation_placeholders,
            "data": issue.data,
            "learn_more_url": issue.learn_more_url,
        }
        for (domain, _issue_id), issue in sorted(ir.async_get(hass).issues.items())
        if domain == DOMAIN
    ]
    return _text(rows)


def flow_channel(results: Iterable[Mapping[str, Any]]) -> str:
    """Form and abort placeholders, errors, titles and reasons of flow steps."""
    keys = ("step_id", "reason", "title", "errors", "description_placeholders")
    return _text([{key: result.get(key) for key in keys} for result in results])


def exception_channel(errors: Iterable[BaseException]) -> str:
    """Text, arguments, notes and the whole cause chain of each exception."""
    rows = []
    for error in errors:
        seen: set[int] = set()
        current: BaseException | None = error
        while current is not None and id(current) not in seen:
            seen.add(id(current))
            rows.append(
                [
                    type(current).__name__,
                    str(current),
                    repr(current.args),
                    list(getattr(current, "__notes__", ())),
                ]
            )
            current = current.__cause__ or current.__context__
    return _text(rows)


def _stores(storage: Mapping[str, Any], prefix: str) -> dict[str, Any]:
    return {key: value for key, value in storage.items() if key.startswith(prefix)}


def request_gate_channel(storage: Mapping[str, Any]) -> str:
    """The stored request gate (all entries' files)."""
    return _text(_stores(storage, REQUEST_GATE_STORE))


def cloud_pauses_channel(storage: Mapping[str, Any]) -> str:
    """The rows of the stored cloud pauses."""
    rows = [
        (value.get("data") or {}).get("pauses", value.get("data"))
        for value in _stores(storage, CLOUD_PAUSES_STORE).values()
        if isinstance(value, Mapping)
    ]
    return _text(rows)


def gate_diagnostics_channel(
    report: Mapping[str, Any], keys: tuple[str, ...] = ("request_gate", "open_web_api")
) -> str:
    """The gate parts of a diagnostics report, wherever they are nested."""
    found: list[Any] = []

    def walk(value: Any) -> None:
        if isinstance(value, Mapping):
            for key, item in value.items():
                if key in keys:
                    found.append(item)
                walk(item)
        elif isinstance(value, list | tuple):
            for item in value:
                walk(item)

    walk(report)
    return _text(found)


def open_web_api_channels(
    *,
    hass: HomeAssistant | None = None,
    storage: Mapping[str, Any] | None = None,
    caplog: pytest.LogCaptureFixture | None = None,
    flows: Iterable[Mapping[str, Any]] = (),
    errors: Iterable[BaseException] = (),
    diagnostics: Mapping[str, Any] | None = None,
) -> dict[str, str]:
    """The Open Web API channels that the given sources fill."""
    channels: dict[str, str] = {
        "flow": flow_channel(flows),
        "exception": exception_channel(errors),
    }
    if caplog is not None:
        channels["log"] = log_channel(caplog)
    if hass is not None:
        channels["issues"] = issue_channel(hass)
    if storage is not None:
        channels["request_gate"] = request_gate_channel(storage)
        channels["cloud_pauses"] = cloud_pauses_channel(storage)
    if diagnostics is not None:
        channels["gate_diagnostics"] = gate_diagnostics_channel(diagnostics)
    return channels


def assert_no_markers(channels: Mapping[str, str], marker: str = MARKER) -> None:
    """No channel contains the marker; the failure names channels only."""
    assert channels, "no channel was gathered"
    found = sorted(
        name for name, text in channels.items() if marker.casefold() in text.casefold()
    )
    if found:
        pytest.fail(f"Privacy marker found in: {', '.join(found)}")
