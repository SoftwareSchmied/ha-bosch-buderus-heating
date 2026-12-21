"""P19.3: the action ``get_wallbox_charge_log``: the charging sessions of a
chosen period.

The action targets the device of a wallbox and answers with its sessions
(response required). It works only while the option **Read charging
history** of the wallbox is on; otherwise it is refused without a request.
The period is given as dates (``start``, ``end``, local time of Home
Assistant); without them it is the last 30 days up to today. It covers at most
six months; a longer period or an end before the start is refused without a
request.

Exactly one request per wallbox and call (``cp0/chargelog`` with
``filter_after`` and ``filter_before``), not repeated. Of each session the
answer holds only start, end, charging duration, energy and the average power
calculated from them (``wallbox_history.charge_log_sessions``); card, user
and authentication names, session identifiers and meter serial numbers are
never part of it, of a log line or of the diagnostics. The cost is added only
with its currency (R-22: ``cost.total`` and ``cost.currency``); the answer
names the currency of the newest session that reports one, else the
configured currency of the wallbox. The names of the fields that are not read
are added to the diagnostics, as for the history.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date, datetime, time, timedelta
from typing import Any, Final

from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
    callback,
)
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.util import dt as dt_util

from .action_targets import DEVICE_TARGET_FIELDS, target_devices
from .const import DOMAIN
from .control import cloud_down_error
from .ha_compat import device_entry_ids
from .ha_schema import validation as vol
from .pointt import AuthenticationError, PointTError
from .wallbox import WallboxCoordinator
from .wallbox_flow import wallboxes_of
from .wallbox_history import MAX_SESSIONS, charge_log_sessions, history_enabled
from .wallbox_options import coordinator_settings

SERVICE_GET_WALLBOX_CHARGE_LOG: Final = "get_wallbox_charge_log"
# Without dates: the last 30 days up to today.
DEFAULT_DAYS: Final = 30
# A period covers at most this many months.
MAX_MONTHS: Final = 6
SERVICE_SCHEMA: Final = vol.Schema(
    {
        **DEVICE_TARGET_FIELDS,
        vol.Optional("start"): cv.date,
        vol.Optional("end"): cv.date,
    }
)


def _error(key: str) -> ServiceValidationError:
    return ServiceValidationError(translation_domain=DOMAIN, translation_key=key)


def _failure(key: str) -> HomeAssistantError:
    return HomeAssistantError(translation_domain=DOMAIN, translation_key=key)


@callback
def async_setup_actions(hass: HomeAssistant) -> None:
    """Register the action once, in ``async_setup``."""
    hass.services.async_register(
        DOMAIN,
        SERVICE_GET_WALLBOX_CHARGE_LOG,
        async_get_wallbox_charge_log,
        schema=SERVICE_SCHEMA,
        supports_response=SupportsResponse.ONLY,
    )


def _wallbox(hass: HomeAssistant, device_id: str) -> WallboxCoordinator:
    """The wallbox whose device ``device_id`` is."""
    device = dr.async_get(hass).async_get(device_id)
    if device is not None:
        for entry_id in device_entry_ids(device):
            entry = hass.config_entries.async_get_entry(entry_id)
            if entry is None or entry.domain != DOMAIN:
                continue
            for coordinator in wallboxes_of(entry):
                if (DOMAIN, coordinator.gateway.gateway_id) in device.identifiers:
                    return coordinator
    raise _error("wallbox_charge_log_no_target")


def months_before(day: date, months: int) -> date:
    """The same day ``months`` months earlier (the last day of a shorter
    month)."""
    index = day.year * 12 + day.month - 1 - months
    year, month = divmod(index, 12)
    month += 1
    following = date(year + (month == 12), month % 12 + 1, 1)
    return date(year, month, min(day.day, (following - timedelta(days=1)).day))


def period(data: Mapping[str, Any], today: date) -> tuple[date, date]:
    """The dates of the call: refused when the end is before the start or the
    period covers more than ``MAX_MONTHS`` months, and at the first and last
    days a date holds, where the days before the end (or the day after it)
    that make up the period do not exist."""
    end = data.get("end") or today
    try:
        start = data.get("start") or end - timedelta(days=DEFAULT_DAYS)
        earliest = months_before(end, MAX_MONTHS)
    except OverflowError, ValueError:
        raise _error("wallbox_charge_log_range") from None
    # The request asks up to the start of the day after the end.
    if end < start or start < earliest or end == date.max:
        raise _error("wallbox_charge_log_range")
    return start, end


async def async_get_wallbox_charge_log(call: ServiceCall) -> ServiceResponse:
    """Handle the devices one after the other; the first failure ends it."""
    responses: dict[str, Any] = {}
    for device_id in target_devices(call.data):
        coordinator = _wallbox(call.hass, device_id)
        responses[device_id] = await _async_read_one(coordinator, call.data)
    return responses


async def _async_read_one(
    coordinator: WallboxCoordinator, data: Mapping[str, Any]
) -> dict[str, Any]:
    if not history_enabled(coordinator_settings(coordinator)):
        raise _error("wallbox_history_disabled")
    zone = dt_util.get_default_time_zone()
    start, end = period(data, dt_util.now(zone).date())
    if (down := cloud_down_error(coordinator)) is not None:
        raise down
    after = datetime.combine(start, time.min, zone)
    before = datetime.combine(end + timedelta(days=1), time.min, zone)
    coordinator.history.requests += 1
    try:
        payload = await coordinator.client.get_wallbox_history(
            coordinator.gateway.gateway_id, "chargelog", after, before
        )
        sessions = charge_log_sessions(payload, zone)
    except AuthenticationError as err:
        raise _failure("write_authentication_failed") from err
    except PointTError as err:
        # A pause the cloud asked for in between is named as such.
        raise (
            cloud_down_error(coordinator) or _failure("wallbox_charge_log_failed")
        ) from err
    coordinator.history.note_field_names(payload)
    # charge_log_sessions checked that the answer holds a list of values.
    values = payload.get("values") if isinstance(payload, dict) else None
    response: dict[str, Any] = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "sessions": sessions,
        "truncated": isinstance(values, list) and len(values) > MAX_SESSIONS,
    }
    if sessions and "cost" in sessions[0]:
        reported = [
            item["currency"]
            for item in sessions
            if isinstance(item.get("currency"), str)
        ]
        leaf = coordinator.leaf("conf/currency")
        currency = reported[-1] if reported else (leaf.value if leaf else None)
        if isinstance(currency, str):
            response["currency"] = currency
    return response
