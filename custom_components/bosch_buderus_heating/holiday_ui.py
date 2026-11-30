"""Small native-form extension for the holiday delete action."""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path
from typing import Any, override

from homeassistant.core import HomeAssistant
from homeassistant.helpers.selector import BooleanSelector, SelectSelector, TextSelector

from .ha_schema import validation as vol
from .i18n import dialog_config
from .log_helpers import log_failure

DELETE_FIELD = "holiday_delete"
_REGISTERED = "bosch_buderus_heating.holiday_ui"
_LOGGER = logging.getLogger(__name__)


class HolidayAssignmentSelector(SelectSelector):
    """Keep native selection validation while controlling mode visibility."""

    @override
    def serialize(self) -> dict[str, Any]:
        native = super().serialize()
        return {
            "selector": {
                "bosch-buderus-holiday-assignment": {
                    **native["selector"]["select"],
                    **dialog_config("holiday"),
                }
            }
        }


class HolidayDeleteSelector(BooleanSelector):
    """Render a button while keeping the action a server-validated boolean."""

    selector_type = "bosch-buderus-holiday-delete"

    def __init__(self, entry_id: str = "") -> None:
        super().__init__()
        # The button recognises its own flow by the options flow handler,
        # since older frontends do not tell the flow form its domain.
        self.entry_id = entry_id

    @override
    def serialize(self) -> dict[str, Any]:
        return {
            "selector": {
                self.selector_type: {
                    **dialog_config("holiday"),
                    "entry_id": self.entry_id,
                }
            }
        }


class HolidayDateTimeSelector(TextSelector):
    """Keep date and minute-only clock together, including an empty new date.

    X57.1: the end (``last``) also shows when normal operation returns.
    """

    selector_type = "bosch-buderus-holiday-datetime"

    def __init__(self, *, creating: bool, last: bool = False) -> None:
        super().__init__()
        self._creating = creating
        self._last = last

    @override
    def serialize(self) -> dict[str, Any]:
        return {
            "selector": {
                self.selector_type: {
                    "default_time": "08:00" if self._creating else "",
                    "last": self._last,
                    **dialog_config("holiday"),
                }
            }
        }


class HolidayDateSelector(TextSelector):
    """X57.1: one day of a holiday of whole days, as a date field.

    The last day (``last``) offers days from the first day on and shows the
    length of the holiday and the day normal operation returns. The value
    stays an ISO date, as from a date selector.
    """

    selector_type = "bosch-buderus-holiday-date"

    def __init__(self, *, last: bool, calendar: dict[str, Any] | None = None) -> None:
        super().__init__()
        self._last = last
        self._calendar = calendar

    @override
    def serialize(self) -> dict[str, Any]:
        return {
            "selector": {
                self.selector_type: {
                    "last": self._last,
                    **({"calendar": self._calendar} if self._calendar else {}),
                    **dialog_config("holiday"),
                }
            }
        }


class HolidayDateRangeSelector(HolidayDateSelector):
    """Two server fields shown together in one date-range picker."""

    selector_type = "bosch-buderus-holiday-date-range"


class HolidayFormSchema(vol.Schema):
    """Allow opening confirmation without validating an unsaved draft."""

    @override
    def __call__(self, data: Any, *, context: Any = None) -> Any:
        if (
            isinstance(data, dict)
            and data.get(DELETE_FIELD) is True
            and DELETE_FIELD in self.schema
        ):
            # This action only opens confirmation. Nothing from the draft is
            # written. Keep known inputs so cancellation can restore them.
            if any(key not in self.schema for key in data):
                raise vol.Invalid("Unknown holiday field")
            return dict(data)
        if context is not None:
            return super().__call__(data, context=context)
        return super().__call__(data)


async def async_setup_holiday_ui(hass: HomeAssistant) -> None:
    """Register the selector once, without adding a panel or a cloud API."""
    await _async_register_module(hass, _REGISTERED, "holiday-dialog")


async def async_setup_controls_ui(hass: HomeAssistant) -> None:
    """Load the controls selector through the same supported frontend hook."""
    await _async_register_module(
        hass, "bosch_buderus_heating.controls_ui", "controls-dialog"
    )


async def async_setup_schedule_ui(hass: HomeAssistant) -> None:
    """TP-07: load the read-only weekly view through the same hook."""
    await _async_register_module(
        hass, "bosch_buderus_heating.schedule_ui", "schedule-week"
    )


async def _async_register_module(hass: HomeAssistant, key: str, name: str) -> None:
    if key in hass.data or "frontend" not in hass.config.components:
        return

    from homeassistant.components.frontend import add_extra_js_url
    from homeassistant.components.http import (  # type: ignore[attr-defined,unused-ignore]
        StaticPathConfig,
    )

    source = Path(__file__).parent / "www" / f"{name}.js"
    try:
        content = await hass.async_add_executor_job(source.read_bytes)
        version = hashlib.sha256(content).hexdigest()[:16]
        url = f"/bosch_buderus_heating/{name}-{version}.js"
        await hass.http.async_register_static_paths(
            [StaticPathConfig(url, str(source), cache_headers=True)]
        )
        add_extra_js_url(hass, url)
    except (OSError, ValueError, RuntimeError) as error:
        # Only one optional dialog form is affected; the appliances, their
        # entities and the remaining options must still start.
        log_failure(
            _LOGGER,
            logging.WARNING,
            "The dialog module %s could not be loaded, so its form cannot be "
            "shown; everything else starts normally",
            name,
            error=error,
        )
        return
    hass.data[key] = url
