"""The actions that only the cloud carries out (P13.1, P17b).

Setting the gateway clock (``set_gateway_clock``) and the holiday of a
heating circuit on a CAN bus (``set_can_bus_holiday``) are sent only through
the cloud access, never through the local access of an iCom gateway. A
system set up without a cloud account (P16b) therefore refuses them, before
any request, with a message that says so; the other checks of an action
(target, permission, values) would only name a consequence. Holidays are
changed only through the cloud as well: the holiday calendar of such a
system offers no change and refuses one with the same message.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from homeassistant.exceptions import ServiceValidationError

from .const import DOMAIN
from .ha_compat import device_entry_ids

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

CLOUD_ACCOUNT_KEY: Final = "action_needs_cloud_account"


def cloud_account_error() -> ServiceValidationError:
    """The refusal of an action that only the cloud carries out."""
    return ServiceValidationError(
        translation_domain=DOMAIN, translation_key=CLOUD_ACCOUNT_KEY
    )


def refuse_without_cloud(coordinator: object) -> None:
    """Refuse the action for a system without a cloud account."""
    if getattr(coordinator, "without_cloud", False) is True:
        raise cloud_account_error()


def refuse_cloudless_device(hass: HomeAssistant, device: Any) -> None:
    """Refuse the action when ``device`` is the gateway of a system of this
    integration that is shown without a cloud account."""
    from .managed_entry import ManagedEntry

    for entry_id in device_entry_ids(device):
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            continue
        runtime = getattr(entry, "runtime_data", None)
        if not isinstance(runtime, ManagedEntry):
            continue
        for view in runtime.connections.target_views().values():
            model = getattr(view, "plant_model", None)
            if model is None:
                continue
            if (DOMAIN, model.gateway_device.identifier) in device.identifiers:
                refuse_without_cloud(view)
