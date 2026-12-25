"""The setup dialog of the local access of an iCom gateway (connections menu).

Two steps: the plant of the cloud the gateway belongs to (skipped when only
one fits, or when the dialog was opened from an existing access), then the
address and the two passwords. The check reads the gateway's own ID once; only
when it is the cloud's gateway is the access saved. A system set up without a
cloud (P16.1) is checked by the rule of that setup instead: the answers decrypt
with both passwords, and a usable own ID must be the system's gateway ID; only
the address and the passwords of its access are replaced. A failed check names
its cause on the form and keeps the address.
"""

from __future__ import annotations

from typing import Any, cast

from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from . import icom_setup
from .configuration import ConfigurationError
from .configuration_management import ConfigurationManagement, ConnectionEdit
from .entry_runtime import runtime_of
from .gateway_identity import GatewayNamespace
from .ha_schema import validation as vol
from .icom_access import (
    ICOM_DEFAULT_PORT,
    IcomAccessError,
    is_icom_connection,
    load_icom_access,
)
from .icom_setup import (
    GATEWAY_NAMESPACES,
    OTHER_ID,
    IcomVerification,
    cloud_gateway_ids,
    cloud_readings,
    commit_icom_setup,
    verify_icom_access,
)
from .local_setup_history import local_setup_history
from .local_support import setup_support
from .options_navigation import NavigatingOptionsFlow
from .plant_labels import plant_choices

# The errors of the address and password form, each with its own text.
_FORM_ERRORS = frozenset(
    {
        "icom_cannot_connect",
        "icom_invalid_auth",
        "icom_no_private_password",
        "icom_busy",
        "icom_other_gateway",
        "icom_invalid_host",
        "invalid_icom_identity",
        "invalid_gateway_password",
        "invalid_private_password",
        "p16_icom_not_found",
        "p16_icom_several_found",
        "icom_no_gateway_answer",
    }
)
# Failures of the save that end the dialog with an abort text of their own.
_ABORTS = frozenset(
    {
        "configuration_changed",
        "local_already_connected",
        "local_target_unavailable",
        "local_identity_conflict",
        "identity_contract_scope_changed",
    }
)
# A system set up without a cloud: the codes of its check, shown like the
# cloud system's (the gateway at the address is not the system's).
_LOCAL_ONLY_CODES = {OTHER_ID: "icom_other_gateway"}


class IcomSetupFlow(NavigatingOptionsFlow):
    """Set up (or change) the local access of an iCom gateway."""

    _entry: ConfigEntry[Any]
    _connection_edit: ConnectionEdit | None
    _icom_target: str | None = None
    _icom_host = ""

    def _icom_snapshot(self) -> Any:
        return ConfigurationManagement(self.hass, self._entry).current()

    def _icom_gateways(self, snapshot: Any) -> dict[str, str]:
        """The plants this dialog may set an access up (or change it) for."""
        return icom_gateways(
            self.hass,
            self._entry.entry_id,
            snapshot,
            getattr(self, "_connection_edit", None),
        )

    async def async_step_icom_setup(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if setup_support(self.hass) is None:
            return self.async_abort(reason="local_setup_unavailable")
        try:
            snapshot = self._icom_snapshot()
        except ConfigurationError:
            return self.async_abort(reason="configuration_changed")
        gateways = self._icom_gateways(snapshot)
        if not gateways:
            return self.async_abort(reason="icom_target_required")
        if user_input is not None:
            if user_input.get("target") not in gateways:
                return self.async_abort(reason="configuration_changed")
            self._icom_target = user_input["target"]
        elif len(gateways) == 1:
            self._icom_target = next(iter(gateways))
        else:
            return self.async_show_form(
                step_id="icom_setup",
                data_schema=vol.Schema(
                    {
                        vol.Required("target"): SelectSelector(
                            SelectSelectorConfig(
                                options=plant_choices(
                                    self.hass, snapshot.owner_id, gateways
                                )
                            )
                        )
                    }
                ),
            )
        self._icom_host = self._icom_stored_host(snapshot, self._icom_target)
        return await self.async_step_icom_access()

    @staticmethod
    def _icom_stored_host(snapshot: Any, target_id: str | None) -> str:
        """The address of an iCom access this plant already has, if any."""
        for binding in snapshot.bindings.values():
            if binding.target_id != target_id:
                continue
            data = snapshot.connections[binding.connection_id].to_data()
            if not is_icom_connection(data):
                continue
            try:
                return load_icom_access(data).host
            except IcomAccessError:
                return ""
        return ""

    async def async_step_icom_access_local_only(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The same form for a plant without a cloud, with its own text."""
        return await self.async_step_icom_access(user_input)

    async def async_step_icom_access(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        target = self._icom_target
        if target is None or setup_support(self.hass) is None:
            return self.async_abort(reason="configuration_changed")
        try:
            local_only = _local_only(self._icom_snapshot(), target)
        except ConfigurationError:
            return self.async_abort(reason="configuration_changed")
        errors: dict[str, str] = {}
        placeholders = {"found": ""}
        typed: dict[str, str] = {}
        if user_input is not None:
            self._icom_host = str(user_input.get("host", "")).strip()
            # X90: offered again after an error, only in this answer.
            typed = {
                key: user_input[key]
                for key in ("gateway_password", "private_password")
                if isinstance(user_input.get(key), str) and user_input[key]
            }
            try:
                result = await self._icom_save(target, user_input)
            except ConfigurationError as error:
                code = _LOCAL_ONLY_CODES.get(str(error), str(error))
                self._icom_attempt(code)
                if code in _ABORTS:
                    return self.async_abort(reason=code)
                errors["base"] = code if code in _FORM_ERRORS else "icom_cannot_connect"
                placeholders["found"] = str(getattr(error, "found", ""))
            else:
                self._icom_attempt(None)
                return result
        schema = vol.Schema(
            {
                vol.Optional("host", default=self._icom_host): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.TEXT)
                ),
                vol.Required("gateway_password"): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
                vol.Required("private_password"): TextSelector(
                    TextSelectorConfig(type=TextSelectorType.PASSWORD)
                ),
            }
        )
        return self.async_show_form(
            # A plant without a cloud has neither a cloud way nor the choice
            # of local values: its form names its local access only.
            step_id="icom_access_local_only" if local_only else "icom_access",
            data_schema=self.add_suggested_values_to_schema(schema, typed)
            if errors and typed
            else schema,
            errors=errors,
            description_placeholders=placeholders,
        )

    def _icom_attempt(self, error: str | None) -> None:
        """Note the check in the entry's history: codes only, never data."""
        try:
            local_setup_history(self.hass, self._entry.entry_id).add(
                "icom_access", error
            )
        except Exception:  # the history only explains; it never stops a dialog
            return

    async def _icom_save(
        self, target_id: str, user_input: dict[str, Any]
    ) -> ConfigFlowResult:
        snapshot = self._icom_snapshot()
        gateway = self._icom_gateways(snapshot).get(target_id)
        if gateway is None:
            raise ConfigurationError("configuration_changed")
        # A plant without a cloud is checked like at its setup (P16.1).
        local_only = _local_only(snapshot, target_id)
        gateway_password = str(user_input.get("gateway_password", ""))
        private_password = str(user_input.get("private_password", ""))
        host = str(user_input.get("host") or "").strip()
        port = icom_setup.SETUP_PORT if local_only else ICOM_DEFAULT_PORT
        if not host:
            # P16.3: no address: the gateway is searched in the home network;
            # only an answer that decrypts with the passwords counts (for a
            # plant without a cloud: only its own gateway).
            from .icom_address import setup_search

            found = await setup_search(
                self.hass,
                gateway_password,
                private_password,
                expected=gateway if local_only else None,
            )
            host, port = found.host, found.port
            self._icom_host = host
        verification: IcomVerification
        if local_only:
            verification = await icom_setup.verify_icom_local_only(
                async_get_clientsession(self.hass),
                target_id=target_id,
                gateway_id=gateway,
                port=port,
                host=host,
                gateway_password=gateway_password,
                private_password=private_password,
            )
        else:
            owner = runtime_of(self._entry)
            verification = await verify_icom_access(
                async_get_clientsession(self.hass),
                target_id=target_id,
                gateway_id=gateway,
                port=port,
                host=host,
                gateway_password=gateway_password,
                private_password=private_password,
                also_accepted=cloud_gateway_ids(owner, snapshot, target_id),
                cloud_readings=cloud_readings(owner, snapshot, target_id),
            )
        commit_icom_setup(ConfigurationManagement(self.hass, self._entry), verification)
        self._icom_target = None
        return await self.async_return_to_menu(
            "connections",
            "icom_local_only_connected" if local_only else "icom_connected",
        )


def gateway_is_icom(hass: HomeAssistant, entry_id: str, gateway_id: str) -> bool | None:
    """Whether the cloud listed this gateway as an iCom gateway (X77).

    From the entry's stored discovery inventory (the reported device type);
    None while it is not known (not read yet, or no type reported).
    """
    from .discovery_inventory import discovery_inventory
    from .icom_profile import is_icom_gateway

    inventory = discovery_inventory(hass, entry_id)
    if not inventory.loaded:
        return None
    stored = inventory.gateway(gateway_id)
    if stored is None or stored.gateway.device_type is None:
        return None
    return is_icom_gateway(stored.gateway)


def icom_gateways(
    hass: HomeAssistant,
    entry_id: str,
    snapshot: Any,
    edit: ConnectionEdit | None = None,
) -> dict[str, str]:
    """The plants an iCom access may be set up (or changed) for, by gateway.

    A plant of the cloud whose gateway is not known as another kind (X77), or
    a plant set up without a cloud that has an iCom access already (its data
    can be changed; a new one needs a cloud).
    """
    result: dict[str, str] = {}
    for key, target in snapshot.targets.items():
        namespace = GATEWAY_NAMESPACES.get(target.kind)
        if namespace is None:
            continue
        if namespace is GatewayNamespace.K40_LOCAL and not _has_icom_access(
            snapshot, key
        ):
            continue
        if edit is not None and not any(
            binding.connection_id == edit.connection_id and binding.target_id == key
            for binding in snapshot.bindings.values()
        ):
            continue
        identities = cast(list[dict[str, Any]], target.to_data()["identities"])
        gateway = next(
            (item["value"] for item in identities if item["namespace"] == namespace),
            None,
        )
        if not isinstance(gateway, str):
            continue
        if (
            namespace is GatewayNamespace.POINTT
            and not _has_icom_access(snapshot, key)
            and gateway_is_icom(hass, entry_id, gateway) is False
        ):
            continue  # a K40/MX400 or another gateway of the cloud
        result[key] = gateway
    return result


def icom_plant(hass: HomeAssistant, entry_id: str, snapshot: Any, key: str) -> bool:
    """Whether a plant is known to have an iCom gateway (X77)."""
    target = snapshot.targets.get(key)
    if target is None:
        return False
    if _has_icom_access(snapshot, key):
        return True
    data = target.to_data()
    details = data.get("local_details")
    if isinstance(details, dict) and details.get("device_type") == "icom":
        return True
    if target.kind != "pointt_object":
        return False
    return any(
        item.get("namespace") == GatewayNamespace.POINTT
        and isinstance(item.get("value"), str)
        and gateway_is_icom(hass, entry_id, item["value"]) is True
        for item in cast(list[dict[str, Any]], data.get("identities") or ())
    )


def _local_only(snapshot: Any, target_id: str) -> bool:
    """Whether the plant was set up without a cloud (P16.1)."""
    target = snapshot.targets.get(target_id)
    return target is not None and target.kind == "local_installation"


def _has_icom_access(snapshot: Any, target_id: str) -> bool:
    """Whether a plant is bound to an iCom access (never to another kind)."""
    return any(
        binding.target_id == target_id
        and is_icom_connection(snapshot.connections[binding.connection_id].to_data())
        for binding in snapshot.bindings.values()
    )
