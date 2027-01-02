"""The actions that only the cloud carries out (P13.1, P17b).

Setting the gateway clock (``set_gateway_clock``) and the holiday of a
heating circuit on a CAN bus (``set_can_bus_holiday``) are sent only through
the cloud access, never through the local access of an iCom gateway. A
system set up without a cloud account (P16b), or whose cloud access is
switched off (X152), therefore refuses them, before any request, with a
message that says so; the other checks of an action
(target, permission, values) would only name a consequence. Holidays are
changed only through the cloud as well: the holiday calendar of such a
system offers no change and refuses one with the same message.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Final

from homeassistant.exceptions import ServiceValidationError

from .capabilities import view_capabilities
from .const import DOMAIN
from .entry_runtime import runtime_of
from .ha_compat import device_entry_ids

if TYPE_CHECKING:
    from homeassistant.core import HomeAssistant

CLOUD_ACCOUNT_KEY: Final = "action_needs_cloud_account"
# X152: the system has a cloud access, only switched off.
CLOUD_SWITCHED_OFF_KEY: Final = "action_needs_cloud_switched_on"


def cloud_account_error(*, switched_off: bool = False) -> ServiceValidationError:
    """The refusal of an action that only the cloud carries out."""
    return ServiceValidationError(
        translation_domain=DOMAIN,
        translation_key=CLOUD_SWITCHED_OFF_KEY if switched_off else CLOUD_ACCOUNT_KEY,
    )


def refuse_unless(coordinator: object, feature: str | None = None) -> None:
    """Refuse the action unless the view of the system carries ``feature``
    of the cloud account (Plan 3.5; ``None``: the account itself): a system
    without a cloud account, or (X152) one whose cloud access is switched
    off, says so."""
    if not view_capabilities(coordinator).carries(feature):
        raise cloud_account_error(
            switched_off=getattr(coordinator, "cloud_switched_off", False) is True
        )


def refuse_without_cloud(coordinator: object) -> None:
    """Refuse the action for a system shown without a cloud: one without a
    cloud account, or (X152) one whose cloud access is switched off."""
    refuse_unless(coordinator)


def refuse_cloudless_device(hass: HomeAssistant, device: Any) -> None:
    """Refuse the action when ``device`` is the gateway of a system of this
    integration that is shown without a cloud account."""
    from .managed_entry import ManagedEntry

    for entry_id in device_entry_ids(device):
        entry = hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != DOMAIN:
            continue
        runtime = runtime_of(entry)
        if not isinstance(runtime, ManagedEntry):
            continue
        for view in runtime.connections.target_views().values():
            model = getattr(view, "plant_model", None)
            if model is None:
                continue
            if (DOMAIN, model.gateway_device.identifier) in device.identifiers:
                refuse_without_cloud(view)
