"""Read stored files the way the released versions read them (plan 8.1).

One copy of the old loading code lives in bosch_buderus_heating/ beside this
file; build.py copies it from the tags and MANIFEST.json holds the checksums
(test_open_web_api_infra.py checks them). Every function answers in plain
data so that a test can compare it with the current code, and the answers
are cached per content hash: a suite loads the same file many times.

Answers: ("ok", value) when the old version reads the file, ("ignored", why)
when it starts without it (the setup still works) and ("refused", why) when
it does not load the entry at all.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from types import SimpleNamespace
from typing import Any, Final

from .bosch_buderus_heating import configuration as _configuration
from .bosch_buderus_heating import platforms as _platforms
from .bosch_buderus_heating import store_loaders as _loaders

TAGS: Final = ("v0.9.5", "v0.9.6-beta.1")
# config_flow.VERSION / MINOR_VERSION of both tags.
FLOW_VERSION: Final = 4
FLOW_MINOR_VERSION: Final = 2
# Store versions of the three files in both tags.
STORE_VERSION: Final = 1
_PLATFORMS: Final = {
    "v0.9.5": _platforms.PLATFORMS_V0_9_5,
    "v0.9.6-beta.1": _platforms.PLATFORMS_V0_9_6_BETA_1,
}
_cache: dict[str, tuple[str, Any]] = {}
stats = {"hits": 0, "misses": 0}


def _key(*parts: object) -> str:
    text = json.dumps(parts, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def _cached(name: str, parts: tuple[object, ...], work: Any) -> tuple[str, Any]:
    key = _key(name, *parts)
    if key in _cache:
        stats["hits"] += 1
        return _cache[key]
    stats["misses"] += 1
    result = work()
    _cache[key] = result
    return result


def _check_tag(tag: str) -> None:
    if tag not in TAGS:
        raise ValueError(f"unknown tag {tag!r}")


def _envelope(stored: object) -> tuple[str, Any]:
    """HA's Store: a newer major version or a missing envelope is not read."""
    if stored is None:
        return "ok", None
    if not isinstance(stored, dict) or "data" not in stored:
        return "ignored", "no_envelope"
    version = stored.get("version")
    if type(version) is not int or version > STORE_VERSION:
        return "ignored", "newer_store_version"
    if version < STORE_VERSION:
        return "ignored", "older_store_version"
    return "ok", stored["data"]


def _snapshot(snapshot: Any) -> dict[str, Any]:
    return {
        "revision": snapshot.revision,
        "connections": sorted(snapshot.connections),
        "targets": sorted(snapshot.targets),
        "bindings": sorted(snapshot.bindings),
        "kinds": sorted({item.kind for item in snapshot.connections.values()}),
    }


def load_entry(
    tag: str,
    owner_id: str,
    data: object,
    options: object,
    *,
    version: int,
    minor_version: int,
) -> tuple[str, Any]:
    """async_migrate_entry and the configuration check of the old version."""
    _check_tag(tag)

    def work() -> tuple[str, Any]:
        if type(version) is not int or version > FLOW_VERSION:
            return "refused", "newer_entry_version"
        if version < FLOW_VERSION:
            return "refused", "conversion_not_modelled"
        try:
            snapshot = _configuration.load_configuration(
                owner_id, data, options, version=version, minor_version=minor_version
            )
        except _configuration.ConfigurationError as error:
            # The old setup reports the stored configuration and retries.
            return "refused", str(error)
        return "ok", _snapshot(snapshot)

    return _cached(
        "entry", (tag, owner_id, data, options, version, minor_version), work
    )


def _run(coroutine: Any) -> None:
    """The old load awaits only the stand-in store: no event loop needed, so
    it also works inside a running test loop."""
    try:
        coroutine.send(None)
    except StopIteration:
        return
    coroutine.close()
    raise RuntimeError("the old loader waited for something real")


class _Store:
    def __init__(self, data: object) -> None:
        self._data = data

    async def async_load(self) -> object:
        return self._data


def load_inventory(
    tag: str, stored: object, owner_id: str, targets: list[str]
) -> tuple[str, Any]:
    """ConnectionInventory.load of the old version (Store envelope included)."""
    _check_tag(tag)

    def work() -> tuple[str, Any]:
        state, data = _envelope(stored)
        if state != "ok":
            return state, data
        inventory = _loaders.ConnectionInventory.__new__(_loaders.ConnectionInventory)
        snapshot = SimpleNamespace(targets=dict.fromkeys(targets))
        inventory.hass = None
        inventory.entry = SimpleNamespace(entry_id=owner_id, snapshot=snapshot)
        inventory._store = _Store(data)
        inventory._entities = {}
        inventory._removed = False
        inventory._writable = True
        inventory.healthy = True
        previous = _loaders.PLATFORMS
        _loaders.PLATFORMS = _PLATFORMS[tag]
        try:
            _run(inventory.load())
        finally:
            _loaders.PLATFORMS = previous
        if not inventory.healthy:
            return "ignored", "invalid_inventory"
        return "ok", sorted(
            (item.platform, item.unique_id) for item in inventory.entities
        )

    return _cached("inventory", (tag, stored, owner_id, sorted(targets)), work)


def load_discovery(tag: str, stored: object, now: datetime) -> tuple[str, Any]:
    """The discovery inventory as the old version keeps it after loading."""
    _check_tag(tag)

    def work() -> tuple[str, Any]:
        state, data = _envelope(stored)
        if state != "ok":
            return state, data
        return "ok", {
            gateway_id: {
                "device_type": item.gateway.device_type,
                "resources": sorted(item.resources),
                "templates": sorted(item.templates),
            }
            for gateway_id, item in _loaders._gateways(data, now)
        }

    return _cached("discovery", (tag, stored, now.isoformat()), work)


def load_counters(tag: str, stored: object) -> tuple[str, Any]:
    """The shown counters as the old version keeps them after loading."""
    _check_tag(tag)

    def work() -> tuple[str, Any]:
        state, data = _envelope(stored)
        if state != "ok":
            return state, data
        return "ok", {
            key: {
                "source": row.source,
                "values": dict(row.values),
                "confirmed": None if row.confirmed is None else sorted(row.confirmed),
                "since": row.since,
            }
            for key, row in _loaders._rows(data)
        }

    return _cached("counters", (tag, stored), work)


def clear_cache() -> None:
    _cache.clear()
    stats.update(hits=0, misses=0)


__all__ = [
    "TAGS",
    "clear_cache",
    "load_counters",
    "load_discovery",
    "load_entry",
    "load_inventory",
    "stats",
]
