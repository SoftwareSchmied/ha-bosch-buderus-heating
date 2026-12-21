"""Strict account, topic and event contracts for the Bacon foundation."""

from __future__ import annotations

import base64
import hashlib
import json
import math
import re
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from ..json_answer import load_answer
from .info import Fault

# The device list of every region, on the claiming service without a region.
CLAIM_V2_URL = "https://claiming.bacon.bosch-tt-cw.com/v2/users/self/devices"
# The earlier list of the EU region: the fallback while the list above is not
# offered (P18.1).
CLAIM_V1_EU_URL = "https://claiming.euc1.bacon.bosch-tt-cw.com/v1/users/self/devices"
CLAIM_URL = CLAIM_V1_EU_URL
LIVE_URL = "https://claiming.bacon.bosch-tt-cw.com/v1/users/self/live"
# Region of the account -> host part of its broker and history service. The
# first one is the default: an account without a usable region is in the EU.
REGIONS = {"eu": "euc1", "us": "use1"}
DEFAULT_REGION = "eu"
# Longest region text that is looked at; a longer one is no region.
MAX_REGION_LENGTH = 32
MAX_BYTES = 128 * 1024
MAX_DEVICES = 128
CONF_BACON_IDS = "bacon_device_ids"
CONF_BACON_ACCOUNT = "bacon_account"
USER_AGENT = "DashApp/3.7.0 (iOS-Release)"


class BaconError(Exception):
    """Only reviewed error categories are exposed to diagnostics."""

    def __init__(self, category: str, retry_after: float = 60) -> None:
        super().__init__(category)
        self.category = category
        self.retry_after = retry_after


def identifier(value: object) -> str:
    """Reject topic injection and ambiguous separators before any request."""
    if (
        not isinstance(value, str)
        or re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", value) is None
    ):
        raise BaconError("invalid_identifier")
    return value


def token_subject(token: str) -> str:
    """Extract routing information; only the server authenticates the JWT."""
    try:
        if len(token) > 32768:
            raise ValueError
        parts = token.split(".")
        if len(parts) != 3:
            raise ValueError
        payload = json.loads(base64.urlsafe_b64decode(parts[1] + "==="))
        return identifier(payload["sub"])
    except (ValueError, KeyError, TypeError, BaconError) as err:
        raise BaconError("authentication") from err


def account_key(subject: str) -> str:
    return hashlib.sha256(identifier(subject).encode()).hexdigest()


def device_key(subject: str, serial: str) -> str:
    return (
        "bacon:"
        + hashlib.sha256(
            (identifier(subject) + "/" + identifier(serial)).encode()
        ).hexdigest()
    )


def device_list(payload: object) -> tuple[str, ...]:
    if not isinstance(payload, list) or len(payload) > MAX_DEVICES:
        raise BaconError("invalid_device_list")
    result = tuple(identifier(item) for item in payload)
    if len(result) != len(set(result)):
        raise BaconError("invalid_device_list")
    return result


def broker_host(region: str) -> str:
    """The MQTT broker of a region (EU for an unknown one)."""
    return (
        f"broker.{REGIONS.get(region, REGIONS[DEFAULT_REGION])}.bacon.bosch-tt-cw.com"
    )


def regional_live_url(region: str) -> str:
    """The active-client report on the claiming service of a region (P21.8)."""
    host = REGIONS.get(region, REGIONS[DEFAULT_REGION])
    return f"https://claiming.{host}.bacon.bosch-tt-cw.com/v1/users/self/live"


def history_url(region: str) -> str:
    """The history service of a region (EU for an unknown one)."""
    host = REGIONS.get(region, REGIONS[DEFAULT_REGION])
    return f"https://history.{host}.bacon.bosch-tt-cw.com/graphql"


BROKER = broker_host(DEFAULT_REGION)


def _region_of(value: object) -> str | None:
    """``eu``/``us`` for a region text starting like that, in any case."""
    if not isinstance(value, str) or len(value) > MAX_REGION_LENGTH:
        return None
    text = value.strip().casefold()
    return next((region for region in REGIONS if text.startswith(region)), None)


def claim_records(
    payload: object, selected: Collection[str] = ()
) -> tuple[tuple[str, ...], str]:
    """The serial numbers and the region of a device list in record form.

    Each record is an object; only its serial number and its region are
    read, every other field (names, users, dates) is dropped at once. A
    record without a valid serial number is left out, so one odd record
    does not hide the other devices. A list that is no list, too long, has
    a serial number twice or no valid record at all is invalid. The region
    is the one most records name (``eu...`` or ``us...``); a tie or no
    usable region is the EU. X97: only the records of the ``selected``
    devices vote; when none of them names a usable region, all records do.
    """
    if not isinstance(payload, list) or len(payload) > MAX_DEVICES:
        raise BaconError("invalid_device_list")
    serials: list[str] = []
    named: list[tuple[str, str]] = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        try:
            serial = identifier(item.get("serialNumber"))
        except BaconError:
            continue
        serials.append(serial)
        if (region := _region_of(item.get("region"))) is not None:
            named.append((serial, region))
    if (payload and not serials) or len(serials) != len(set(serials)):
        raise BaconError("invalid_device_list")
    chosen = [region for serial, region in named if serial in selected]
    votes = dict.fromkeys(REGIONS, 0)
    for region in chosen or [region for _serial, region in named]:
        votes[region] += 1
    best = max(votes.values())
    region = next(
        (name for name, count in votes.items() if best and count == best),
        DEFAULT_REGION,
    )
    return tuple(serials), region


def object_payload(payload: bytes | str) -> dict[str, Any]:
    if len(payload) > MAX_BYTES:
        raise BaconError("invalid_payload")
    try:
        result = load_answer(payload)
        # Limit nesting and reject nonfinite values without leaking raw data.
        pending = [(result, 0)]
        while pending:
            value, depth = pending.pop()
            if depth > 16 or (isinstance(value, float) and not math.isfinite(value)):
                raise ValueError
            if isinstance(value, dict):
                pending.extend((v, depth + 1) for v in value.values())
            elif isinstance(value, list):
                pending.extend((v, depth + 1) for v in value)
        if not isinstance(result, dict):
            raise ValueError
        return result
    except (ValueError, UnicodeError) as err:
        raise BaconError("invalid_payload") from err


def topic(subject: str, serial: str, suffix: str) -> str:
    return f"users/{identifier(subject)}/devices/{identifier(serial)}/{suffix}"


@dataclass(frozen=True, slots=True)
class Shadow:
    version: int
    timestamp: int
    reported: dict[str, Any] = field(repr=False)
    desired: dict[str, Any] = field(repr=False)


def shadow(payload: dict[str, Any]) -> Shadow:
    version, timestamp, state = (
        payload.get("version"),
        payload.get("timestamp"),
        payload.get("state"),
    )
    if (
        type(version) is not int
        or version < 0
        or type(timestamp) is not int
        or timestamp < 0
        or not isinstance(state, dict)
        or not isinstance(state.get("reported", {}), dict)
        or not isinstance(state.get("desired", {}), dict)
    ):
        raise BaconError("invalid_shadow")
    return Shadow(
        version, timestamp, state.get("reported", {}), state.get("desired", {})
    )


@dataclass(slots=True)
class Device:
    serial: str = field(repr=False)
    online: bool | None = None
    error_present: bool | None = None
    info_timestamp: int = -1
    info_received_at: float = 0
    # Last device-originated, non-retained message on any channel.
    alive_at: float | None = None
    # Last answer to our own state read (never a sign of life); diagnostics only.
    state_answered_at: float | None = None
    model: str | None = None
    # F-06: the reported fault (``errorInfo``); see ``info.Fault``.
    fault: Fault | None = field(default=None, repr=False)
    # L-36: versions and radio signal of the information message, as sent.
    firmware_version: str | None = None
    hardware_version: str | None = None
    gateway_firmware: str | None = None
    signal_strength: int | float | str | None = None
    signal_quality: int | float | str | None = None
    # L-35: the reported schedule configuration (``shadows/schedule``).
    schedule: dict[str, Any] | None = field(default=None, repr=False)
    schedule_generation: int = 0
    state: Shadow | None = field(default=None, repr=False)
    metadata: dict[str, Any] = field(default_factory=dict, repr=False)
    sensor: dict[str, Any] = field(default_factory=dict, repr=False)
    sensor_timestamp: int = -1
    sensor_received_at: float = 0
    sensor_fields_received_at: dict[str, float] = field(
        default_factory=dict, repr=False
    )
    sensor_generation: int = 0
    metadata_generation: int = 0
    state_received_at: float = 0
    state_fields_received_at: dict[str, float] = field(default_factory=dict, repr=False)
    state_fields_version: dict[str, int] = field(default_factory=dict, repr=False)
    # X109: the version of each field's last report pushed by the unit (an
    # update, never the answer to a state read, which refreshes every field).
    state_fields_pushed: dict[str, int] = field(default_factory=dict, repr=False)
    state_snapshot_version: int = -1
    # Counts accepted reported-field observations to separate device reports.
    state_reports: int = 0
    received_at: float = 0
    generation: int = 0
    state_generation: int = 0
    uncertain: bool = False
