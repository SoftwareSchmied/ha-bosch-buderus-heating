"""The new entry of the setup flow, stored as every save stores it (Plan 3.18).

``CheckedNewEntryFlow`` comes first in the classes of the setup flow: every
entry it creates goes through ``checked_new_entry`` (the projection for the
released versions, the check of the loader and the save rules), as each
save of ``ConfigurationManagement`` does.
"""

from __future__ import annotations

from typing import Any, override

from homeassistant.config_entries import SOURCE_IGNORE, ConfigFlow, ConfigFlowResult

from .configuration import ConfigurationError, json_object
from .save_rules import checked_new_entry


class CheckedNewEntryFlow(ConfigFlow):
    """The creation of a new entry of the setup flow (see the module docstring)."""

    @override
    def async_create_entry(self, **kwargs: Any) -> ConfigFlowResult:
        """Plan 3.18: a new entry is stored as every save stores it (the
        projection for the released versions, the check, the save rules).
        An ignored discovery is an entry without any configuration."""
        if self.source == SOURCE_IGNORE:
            return super().async_create_entry(**kwargs)
        try:
            data, options, minor = checked_new_entry(
                self.flow_id,
                json_object(kwargs["data"]),
                json_object(kwargs.get("options") or {}),
                self.MINOR_VERSION,
            )
        except ConfigurationError:
            return self.async_abort(reason="configuration_changed")
        result = super().async_create_entry(
            **{**kwargs, "data": data, "options": options}
        )
        result["minor_version"] = minor
        return result
