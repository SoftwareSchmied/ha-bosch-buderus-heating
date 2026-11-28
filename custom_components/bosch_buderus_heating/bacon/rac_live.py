"""Newest live values of the additional-cloud air conditioners (P21.4).

The history service of the cloud also lists the extended records a unit
sends while it runs: among others the electrical power in W, the outdoor
temperature in °C and the compressor frequency in Hz. One bounded query every
five minutes reads the records of the last two hours and keeps the newest
one, only while at least one live value of that unit is enabled and the unit
is online. A record older than two hours is not shown as current. The units
are taken as named above; that is expected, not confirmed on a real unit.
"""

from __future__ import annotations

import math
from time import time
from typing import TYPE_CHECKING, Any, Final
from weakref import WeakKeyDictionary, ref

from .client import BaconClient
from .models import BaconError
from .rac_energy import RacEnergy, fetch, schema_refusal

if TYPE_CHECKING:
    from .access import BaconAccess

INTERVAL: Final = 300.0
# The query window; a newer record is shown, an older one is not current.
WINDOW: Final = 2 * 60 * 60
LIMIT: Final = 100
MEASURED_AT: Final = "measured_at"
# Sensor key -> field of the record and the local plausibility range (not a
# manufacturer limit).
VALUES: Final = {
    "power": ("currentRealTimePower", 0.0, 20_000.0),
    "outdoor_temperature": ("outdoorTemp", -50.0, 70.0),
    "compressor_frequency": ("compFreq", 0.0, 300.0),
}
QUERY: Final = (
    "query racExtended($serialNumber: ID!, $since: AWSTimestamp!, $limit: Int) "
    "{ extended: listRacExtendedRecords(serialNumber: $serialNumber, "
    "timestamp: { gt: $since }, limit: $limit) { items { timestamp "
    + " ".join(field for field, _low, _high in VALUES.values())
    + " } } }"
)


def _body(serial: str) -> dict[str, Any]:
    return {
        "operationName": "racExtended",
        "query": QUERY,
        "variables": {
            "serialNumber": serial,
            "since": int(time()) - WINDOW,
            "limit": LIMIT,
        },
    }


def _finite(value: object) -> float | None:
    if (type(value) is int or type(value) is float) and math.isfinite(value):
        return float(value)
    return None


def newest(body: object) -> dict[str, float]:
    """The valid values of the newest record and its time (``measured_at``).

    No record in the window is an empty result. A query the service does not
    know (a schema error and no records) stops the live values for the
    session; X80: any other error answer is retried with the usual wait.
    """
    data = body.get("data") if isinstance(body, dict) else None
    extended = data.get("extended") if isinstance(data, dict) else None
    items = extended.get("items") if isinstance(extended, dict) else None
    if not isinstance(items, list):
        if isinstance(body, dict) and body.get("errors"):
            if schema_refusal(body):
                raise BaconError("history_unsupported")
            # The usual wait after a failed query, no named pause.
            raise BaconError("history_error", 0)
        raise BaconError("invalid_history")
    records = [
        (stamp, item)
        for item in items
        if isinstance(item, dict)
        and (stamp := _finite(item.get("timestamp"))) is not None
        and stamp > 0
    ]
    if not records:
        return {}
    stamp, record = max(records, key=lambda pair: pair[0])
    result = {MEASURED_AT: stamp}
    for key, (field, low, high) in VALUES.items():
        value = _finite(record.get(field))
        if value is not None and low <= value <= high:
            result[key] = value
    return result


async def fetch_live(client: BaconClient, serial: str) -> dict[str, float]:
    return await fetch(client, serial, _body, newest)


def current(
    values: dict[str, float], key: str, now: float | None = None
) -> float | None:
    """A value of a record from the last two hours, else None."""
    stamp = values.get(MEASURED_AT)
    if stamp is None or (time() if now is None else now) - stamp > WINDOW:
        return None
    return values.get(key)


_FEEDS: WeakKeyDictionary[Any, dict[str, RacEnergy]] = WeakKeyDictionary()


def feed(account: BaconAccess, serial: str) -> RacEnergy:
    """The one shared live feed of a device."""
    feeds = _FEEDS.setdefault(account, {})
    if serial not in feeds:
        feeds[serial] = RacEnergy(
            ref(account), serial, fetcher=fetch_live, interval=INTERVAL
        )
    return feeds[serial]
