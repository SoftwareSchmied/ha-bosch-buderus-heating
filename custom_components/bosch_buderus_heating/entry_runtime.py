"""Typed access to the running owner of a config entry."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, cast

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry

    from .managed_entry import ManagedEntry
    from .runtime import BoschBuderusRuntimeData

type EntryRuntime = BoschBuderusRuntimeData | ManagedEntry


def runtime_of(entry: ConfigEntry[Any] | None) -> EntryRuntime | None:
    """Return what setup stored on the entry.

    None before setup, after Home Assistant discarded it and without an entry.
    Setup stores only these two owners (__init__.py, managed_entry.py).
    """
    return cast("EntryRuntime | None", getattr(entry, "runtime_data", None))
