"""Stand-ins for the parts of the old loaders that the copy leaves out.

Written by hand (not from a tag). Each stand-in only keeps a file readable
that the old version reads; none of them rejects data:

- ConfigurationManagement: the old inventory loader asks it for the targets
  of the entry; here they come from the copied configuration loader.
- stored_resource and _not_kept: the old discovery loader drops private
  values and paths it never reads (privacy and catalog rules of the whole
  old package). They remove single records, never a file; the copy keeps
  those records, so it checks readability, not that filtering. The real old
  code runs in the separate process test (tests/helpers/old_code_process.py).
"""

from __future__ import annotations

from typing import Any

from .configuration import ConfigurationSnapshot


class ConfigurationManagement:
    def __init__(self, hass: Any, entry: Any) -> None:
        self.entry = entry

    def current(self) -> ConfigurationSnapshot:
        return self.entry.snapshot


def stored_resource(resource: Any) -> Any:
    return resource


def _not_kept(gateway: Any, resources: Any) -> set[str]:
    return set()
