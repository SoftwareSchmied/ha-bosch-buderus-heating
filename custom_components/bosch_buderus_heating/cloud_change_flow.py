"""The dialog of the cloud change of one plant (Plan 4.5, 6.4; package OA-UX2).

``cloud_change`` asks for one plant and the kind of cloud it gets: every
kind the registry offers (OA-RES: the choices come from the rows, never from
a name), and "no cloud" for a plant that keeps its local access. The access
of that kind is the stored one, checked again without a side effect (G2),
or a new one from the sign-in step its row names (``credential_step``; the
Open Web API: the key pages). Nothing is stored until the confirmation
menu ``cloud_change_confirm`` ("Switch now" · "← Back") is answered; its
text names what changes for this plant (``describe_cloud_change``, Plan 6.4),
the switch is missing while the daily requests of the Open Web API are used
up (G7). Removing the old access is offered when it serves nothing else;
away from an access with a key it reads "Switch now and remove the key" and
the outcome page names the way to revoke the key in the portal (Plan 6.4,
B-038). A change of the plant that is being sent is named at once (G8,
RV-OA-7-N: no wait of up to 75 s without a word). The command
``async_cloud_change`` stores with one save; the outcome page returns to
the list of accesses.

Dark until a second kind of cloud is offered (Plan 7.1): with only the app
account there is no entry, no text and no request of this dialog.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping
from time import monotonic
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from homeassistant.config_entries import ConfigEntry, ConfigFlowResult
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from . import access_matrix as matrix
from . import cloud_change_notes as sections
from .access_behaviors import takes_api_key
from .access_commands import (
    CHECK_EXPIRED,
    MODULES_UNKNOWN,
    NOT_LISTED,
    NOT_OFFERED,
    OLD_ACCESS_IN_USE,
    OTHER_SYSTEM,
    TARGET_OWNED,
    CloudChangeRequest,
    CloudCheck,
    NewAccess,
    cloud_bindings,
    plant_gateway_id,
)
from .access_steps import AccessSteps
from .access_types import access_type, offered_cloud_kinds
from .cloud_change import (
    FIRST_VALUES_LIMIT,
    REFRESH_RUNNING,
    SETUP_OPEN,
    WRITE_IN_FLIGHT,
    async_cloud_change,
)
from .cloud_change_notes import (
    ChangeNote,
    Control,
    PlantFacts,
    describe_cloud_change,
    plant_mode,
)
from .cloud_configuration import ensure_active_cloud_flow, selection_client
from .configuration import ConfigurationError, ConfigurationSnapshot
from .configuration_management import CloudChangeEdit, ConfigurationManagement
from .entity_scheme import resource_unique_id
from .entry_runtime import runtime_of
from .gateway_exchange import module_fingerprints
from .ha_schema import validation as vol
from .i18n import localize
from .managed_open_web_api import async_web_catalogs
from .open_web_api_key_entry import ListResult, check_key, check_plant
from .options_navigation import BACK, NavigatingOptionsFlow
from .plant_inputs import gateway_class as model_class_of
from .plant_labels import plant_choices
from .save_rules import refusal_reason
from .write_service import write_in_flight

STEP: Final = "cloud_change"
STEP_CONFIRM: Final = "cloud_change_confirm"
STEP_SWITCH: Final = "cloud_change_switch"
STEP_SWITCH_REMOVE: Final = "cloud_change_switch_remove"
# Plan 6.4 (B-038): away from an access with a key, "Switch now and remove
# the key" with the hint to revoke it in the portal (RV-OA-UX2 W-2).
STEP_SWITCH_REMOVE_KEY: Final = "cloud_change_switch_remove_key"
CHANGED: Final = "cloud_changed"
CHANGED_KEY_REMOVED: Final = "cloud_changed_key_removed"
TARGET_FIELD: Final = "target"
KIND_FIELD: Final = "to_kind"
# The choice "no cloud" (the plant keeps only its local access).
NO_CLOUD: Final = "none"
# The dialog's own refusals.
SAME_KIND: Final = "cloud_change_same_kind"
ACCESS_FIRST: Final = "cloud_change_access_first"
# What a refused change names on the form (the command's codes and those of
# a check of the target kind).
KNOWN_REFUSALS: Final = frozenset(
    {
        WRITE_IN_FLIGHT,
        REFRESH_RUNNING,
        SETUP_OPEN,
        NOT_OFFERED,
        CHECK_EXPIRED,
        NOT_LISTED,
        OTHER_SYSTEM,
        TARGET_OWNED,
        OLD_ACCESS_IN_USE,
        SAME_KIND,
        ACCESS_FIRST,
        "open_web_api_invalid_key",
        "open_web_api_gateway_not_in_account",
        "open_web_api_rate_limited",
        "cannot_connect",
    }
)
# The class of a gateway in the access matrix by the model the view names.
_MODEL_CLASS: Final[Mapping[str, str]] = MappingProxyType(
    {
        model.lower(): gateway_class
        for gateway_class, models in matrix.GATEWAY_MODELS.items()
        for model in models
    }
)

type PlantCheck = Callable[[CloudChangeSteps, str, str], Awaitable[CloudCheck]]


def cloud_change_offered(snapshot: ConfigurationSnapshot) -> bool:
    """Whether the dialogs offer the cloud change: a second kind of cloud is
    offered and the entry has a plant with a cloud identity."""
    return len(offered_cloud_kinds()) > 1 and any(
        plant_gateway_id(snapshot, target_id) is not None
        for target_id in snapshot.targets
    )


def matrix_class(model_class: object) -> str:
    """The class of a gateway in the access matrix from its model class
    (plant_inputs.gateway_class: "k40", "mx300", ...); "other" if unknown."""
    if not isinstance(model_class, str):
        return matrix.GATEWAY_OTHER
    return _MODEL_CLASS.get(model_class.lower(), matrix.GATEWAY_OTHER)


def active_cloud_kind(snapshot: ConfigurationSnapshot, target_id: str) -> str | None:
    """The kind of the cloud a plant uses now (None: none)."""
    mode = plant_mode(snapshot, target_id)
    access = matrix.ACCESS_MODES.get(mode or "")
    return None if access is None else access.cloud


def _view(entry: ConfigEntry[Any], target_id: str) -> Any:
    runtime = runtime_of(entry)
    connections = getattr(runtime, "connections", None)
    views = getattr(connections, "target_views", None)
    return views().get(target_id) if callable(views) else None


def _driver(entry: ConfigEntry[Any], connection_id: str | None) -> Any:
    if connection_id is None:
        return None
    connections = getattr(runtime_of(entry), "connections", None)
    driver = getattr(connections, "connection_driver", None)
    return driver(connection_id) if callable(driver) else None


def view_gateway_class(entry: ConfigEntry[Any], target_id: str) -> str | None:
    """The class of the plant's gateway from its running view; None
    without one (the check of the target kind names it then)."""
    gateway = getattr(_view(entry, target_id), "gateway", None)
    return None if gateway is None else matrix_class(model_class_of(gateway))


def _limit_text(language: object, quota: int, window: int) -> str:
    hours = max(1, round(window / 3600))
    return localize(
        language,
        "höchstens {quota} Änderungen je {hours} h",
        "at most {quota} changes per {hours} h",
    ).format(quota=quota, hours=hours)


async def plant_facts(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    snapshot: ConfigurationSnapshot,
    target_id: str,
    to_kind: str | None,
    connection_id: str | None,
) -> PlantFacts:
    """What the confirmation page needs besides the modes (Plan 6.4), from
    what Home Assistant already holds: the controls of the plant's view
    (who reads and writes them, the write limits of the pin, the climate
    "off" the Open Web API does not offer), the budget level of a running
    access of the target kind, whether the old access serves more and
    whether the matrix carries the gateway. Opening the page sends nothing."""
    language = hass.config.language
    view = _view(entry, target_id)
    gateway = plant_gateway_id(snapshot, target_id) or ""
    resources = cast(Mapping[str, Any], getattr(view, "resources", None) or {})
    local = any(
        binding.target_id == target_id
        and (row := access_type(snapshot.connections[binding.connection_id].kind))
        is not None
        and row.role_in_plant == "local"
        for binding in snapshot.bindings.values()
    )
    web = matrix.MODE_OPEN_WEB_API
    involves_web = web in (
        (plant_mode(snapshot, target_id) or "").removesuffix("L"),
        (matrix.cloud_mode(to_kind, local) or "").removesuffix("L"),
    )
    reads: frozenset[str] = frozenset()
    puts: frozenset[str] = frozenset()
    limits: dict[str, str] = {}
    if involves_web:
        catalogs = await async_web_catalogs(hass)
        reads = frozenset().union(*(c.read_paths for c in catalogs.values()))
        puts = frozenset().union(*(c.put_paths for c in catalogs.values()))
        for catalog in catalogs.values():
            for path in puts:
                limit = catalog.write_limit(path)
                if limit is not None and path not in limits:
                    limits[path] = _limit_text(language, limit.quota, limit.window)
    registry = er.async_get(hass)
    entities = {
        item.unique_id: item
        for item in er.async_entries_for_config_entry(registry, entry.entry_id)
    }
    controls: list[Control] = []
    for path, resource in sorted(resources.items()):
        metadata = getattr(resource, "metadata", None)
        writable = bool(getattr(metadata, "writable", False)) or path in puts
        found = entities.get(resource_unique_id(gateway, path))
        if not writable or found is None:
            continue
        read_by = {"A"} | ({"O"} if path in reads else set())
        write_by = {"A"} | ({"O"} if path in puts else set())
        if local:
            read_by.add("L")
        controls.append(
            Control(
                found.entity_id,
                frozenset(read_by),
                frozenset(write_by),
                limits=MappingProxyType({"O": limits[path]} if path in limits else {}),
            )
        )
    if involves_web:
        off = localize(language, "kein „Aus“", 'no "off"')
        controls.extend(
            Control(
                item.entity_id,
                frozenset({"A", "O"}),
                frozenset({"A", "O"}),
                restrictions=MappingProxyType({"O": off}),
            )
            for item in entities.values()
            if item.domain == "climate"
            and gateway
            and str(item.unique_id).startswith(gateway)
        )
    old = {
        snapshot.bindings[key].connection_id
        for key in cloud_bindings(snapshot, target_id)
    }
    serves_more = any(
        binding.connection_id in old and binding.target_id != target_id
        for binding in snapshot.bindings.values()
    )
    level = getattr(_driver(entry, connection_id), "quota_level", None)
    gateway_class = view_gateway_class(entry, target_id)
    mode = matrix.cloud_mode(to_kind, local)
    offered = matrix.ACCESS_MATRIX.get(gateway_class or "")
    return PlantFacts(
        controls=tuple(controls),
        quota_level=level if isinstance(level, str) else "normal",
        old_access_serves_more=serves_more,
        gateway_supported=offered is None or mode is None or offered[mode].offered,
    )


def _names(note: ChangeNote) -> str:
    more = note.count - len(note.names)
    shown = ", ".join(note.names)
    return f"{shown} (+{more})" if more > 0 else shown


def render_notes(
    language: object,
    notes: Iterable[ChangeNote],
    *,
    exhausted: bool,
    to_kind: str | None,
) -> str:
    """The sections of the page as text (server language, like the other
    built notes of the dialogs); the hint on the first values last."""
    lines: list[str] = []
    for note in notes:
        detail = "; ".join(note.detail)
        match note.section:
            case sections.CONTROLS_GAINED:
                text = localize(
                    language,
                    "Neu bedienbar ({count}): {names}",
                    "Can be changed now ({count}): {names}",
                )
            case sections.CONTROLS_BLOCKED:
                text = localize(
                    language,
                    "Nur noch lesbar ({count}): {names}",
                    "Read only from now on ({count}): {names}",
                )
            case sections.FEATURES_RESTRICTED:
                text = localize(
                    language, "Eingeschränkt: {detail}", "Restricted: {detail}"
                )
            case sections.CONTROLS_LIMITED:
                text = localize(
                    language,
                    "Mit Schreibgrenze: {detail}",
                    "With a write limit: {detail}",
                )
            case sections.CONTROLS_WITHOUT_SOURCE:
                text = localize(
                    language,
                    "Ohne Quelle ({count}): {names}",
                    "Without a source ({count}): {names}",
                )
            case sections.CADENCE:
                text = localize(
                    language, "Abfragetakt: {detail}", "Polling interval: {detail}"
                )
                detail = " → ".join(note.detail)
            case sections.RECORDINGS if "daily" in note.detail:
                text = localize(
                    language,
                    "Aufzeichnungen künftig einmal täglich.",
                    "Recordings once a day from now on.",
                )
            case sections.RECORDINGS:
                text = localize(
                    language,
                    "Aufzeichnungen wieder stündlich.",
                    "Recordings hourly again.",
                )
            case sections.DEVICES_WITHOUT_ACCESS:
                text = localize(
                    language,
                    "Nur über die App ({count}): {names}",
                    "Only through the app ({count}): {names}",
                )
            case sections.GATEWAYS_UNSUPPORTED:
                text = localize(
                    language,
                    "Die gewählte Cloud unterstützt diesen Gateway-Typ nicht.",
                    "The chosen cloud does not support this type of gateway.",
                )
            case sections.OLD_ACCESS_UNUSED:
                text = localize(
                    language,
                    "Der bisherige Cloud-Zugang bedient danach keine Anlage mehr.",
                    "The previous cloud access serves no system afterwards.",
                )
            case sections.BUDGET:
                text = localize(
                    language,
                    "Die Anfragen des Tages sind knapp: Werte kommen anfangs seltener.",
                    "The daily requests are scarce: values come less often at first.",
                )
            case _:
                continue
        lines.append(
            "- " + text.format(count=note.count, names=_names(note), detail=detail)
        )
    if exhausted:
        lines.append(
            localize(
                language,
                "Die Anfragen des Tages sind aufgebraucht: morgen erneut wechseln.",
                "The daily requests are used up: try the change again tomorrow.",
            )
        )
    elif to_kind is not None:
        lines.append(
            localize(
                language,
                "Kommen binnen {hours} h keine Werte, meldet Home Assistant das "
                "unter Reparaturen; zurück geht es über „Cloud-Zugang einer "
                "Anlage ändern“.",
                "If no values come within {hours} h, Home Assistant reports it "
                'under Repairs; the way back is "Change the cloud access of a '
                'system".',
            ).format(hours=round(FIRST_VALUES_LIMIT.total_seconds() / 3600))
        )
    return "\n".join(lines)


async def _check_key_access(
    flow: CloudChangeSteps, connection_id: str, target_id: str
) -> CloudCheck:
    """G2 for a stored access with a key: its list in its own scope and one
    module read of the plant's gateway (its stored fingerprint compared)."""
    management = flow._management()
    snapshot = management.current()
    credentials = snapshot.connections[connection_id].to_data().get("credentials")
    key = credentials.get("api_key") if isinstance(credentials, dict) else None
    gateway = plant_gateway_id(snapshot, target_id)
    if not isinstance(key, str) or gateway is None:
        raise ConfigurationError("configuration_changed")
    access = (flow._entry.entry_id, connection_id)
    check = await check_key(flow.hass, key, bound=(gateway,), access=access)
    if check.error is not None:
        raise ConfigurationError(check.error)
    found = next((g for g in check.gateways if g.gateway_id == gateway), None)
    fingerprints = module_fingerprints(flow.hass, flow._entry.entry_id)
    await fingerprints.async_load()
    modules = await check_plant(
        flow.hass, key, gateway, fingerprints.get(target_id), access=access
    )
    return CloudCheck(
        monotonic(),
        check.results.get(gateway) is ListResult.LISTED,
        web_gateway_class(found),
        modules,
    )


async def _check_app_access(
    flow: CloudChangeSteps, connection_id: str, target_id: str
) -> CloudCheck:
    """G2 for the stored app account: its list of gateways (as its sign-in;
    the app compares no modules)."""
    management = flow._management()
    gateway = plant_gateway_id(management.current(), target_id)
    client = selection_client(
        management,
        connection_id,
        request_guard=lambda: ensure_active_cloud_flow(flow.hass, flow.flow_id),
    )
    try:
        listed = await client.get_gateways()
    except Exception as error:  # every failure of the list is "no answer"
        raise ConfigurationError("cannot_connect") from error
    found = next((g for g in listed if g.gateway_id == gateway), None)
    return CloudCheck(
        monotonic(),
        found is not None,
        matrix_class(model_class_of(found))
        if found is not None
        else matrix.GATEWAY_OTHER,
        MODULES_UNKNOWN,
    )


def web_gateway_class(gateway: Any) -> str:
    """The class in the access matrix of a gateway of the Open Web API list."""
    kind = getattr(getattr(gateway, "kind", None), "value", None)
    return (
        kind
        if kind in (matrix.GATEWAY_K40, matrix.GATEWAY_K30, matrix.GATEWAY_ICOM)
        else matrix.GATEWAY_OTHER
    )


# G2 by the form of the stored credentials (the registry's credentials_schema;
# OA-RES and OA-UX-19: a new kind brings its check as data).
PLANT_CHECKS: Mapping[str, PlantCheck] = MappingProxyType(
    {"open_web_api_key": _check_key_access, "app_tokens": _check_app_access}
)


class CloudChangeSteps(AccessSteps[ConfigFlowResult], NavigatingOptionsFlow):
    """The steps of the cloud change in the options dialog."""

    _cc_parent: str = "connections"
    _cc_target: str | None = None
    _cc_kind: str | None = None
    _cc_connection: str | None = None
    _cc_new: NewAccess | None = None
    _cc_check: CloudCheck | None = None
    _cc_edit: CloudChangeEdit | None = None

    if TYPE_CHECKING:
        _entry: ConfigEntry[Any]
        _connection_edit: Any

        def _management(self) -> ConfigurationManagement: ...

    # ------------------------------------------------------------- choice
    def _cc_plants(self, snapshot: ConfigurationSnapshot) -> dict[str, str]:
        return {
            target_id: gateway
            for target_id in snapshot.targets
            if (gateway := plant_gateway_id(snapshot, target_id)) is not None
        }

    def _cc_form(self, errors: dict[str, str] | None = None) -> ConfigFlowResult:
        snapshot = self._management().current()
        plants = self._cc_plants(snapshot)
        kinds = list(offered_cloud_kinds())
        local = any(
            (row := access_type(connection.kind)) is not None
            and row.role_in_plant == "local"
            for connection in snapshot.connections.values()
        )
        if local:
            kinds.append(NO_CLOUD)
        target = self._cc_target if self._cc_target in plants else next(iter(plants))
        current = active_cloud_kind(snapshot, target)
        kind = (
            self._cc_kind
            if self._cc_kind in kinds
            else next((item for item in kinds if item != current), kinds[0])
        )
        schema = vol.Schema(
            {
                vol.Required(TARGET_FIELD, default=target): SelectSelector(
                    SelectSelectorConfig(
                        options=plant_choices(self.hass, self._entry.entry_id, plants),
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Required(KIND_FIELD, default=kind or NO_CLOUD): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(value=item, label=item) for item in kinds
                        ],
                        translation_key="cloud_change_kind",
                        mode=SelectSelectorMode.LIST,
                    )
                ),
            }
        )
        return self.async_show_form(
            step_id=STEP,
            data_schema=schema,
            errors=errors or {},
            back_to=self._cc_parent,
        )

    def _preselect_plant(self, snapshot: Any, connection_id: str) -> None:
        self._cc_target = next(
            (
                binding.target_id
                for binding in snapshot.bindings.values()
                if binding.connection_id == connection_id
                and plant_gateway_id(snapshot, binding.target_id) is not None
            ),
            None,
        )

    def open_cloud_change(self, parent: str) -> None:
        """Start the dialog anew; "Back without saving" leads to ``parent``."""
        self._cc_parent = parent
        self._cc_target = self._cc_kind = self._cc_connection = None
        self._cc_new = self._cc_check = self._cc_edit = None

    async def async_step_cloud_change(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """One plant and the kind of cloud it gets."""
        snapshot = self._management().current()
        if not cloud_change_offered(snapshot):
            return await self._show_menu("init")
        if user_input is None:
            return self._cc_form()
        target = str(user_input.get(TARGET_FIELD, ""))
        choice = str(user_input.get(KIND_FIELD, ""))
        kind = None if choice == NO_CLOUD else choice
        if target not in self._cc_plants(snapshot) or (
            kind is not None and kind not in offered_cloud_kinds()
        ):
            return self._cc_form({"base": "configuration_changed"})
        self._cc_target, self._cc_kind = target, kind
        self._cc_connection = None
        self._cc_new = self._cc_check = self._cc_edit = None
        if kind == active_cloud_kind(snapshot, target):
            return self._cc_form({"base": SAME_KIND})
        if write_in_flight(self.hass, target):
            # G8 at once (RV-OA-7-N): a change is being sent right now.
            return self._cc_form({"base": WRITE_IN_FLIGHT})
        gateway_class = view_gateway_class(self._entry, target)
        start = plant_mode(snapshot, target) or ""
        mode = matrix.cloud_mode(kind, start.endswith("L"))
        offered = matrix.ACCESS_MATRIX.get(gateway_class or "")
        if offered is not None and mode is not None and not offered[mode].offered:
            return self._cc_form({"base": NOT_OFFERED})
        if kind is None:
            return await self.async_step_cloud_change_confirm()
        existing = sorted(
            key for key, item in snapshot.connections.items() if item.kind == kind
        )
        access = access_type(kind)
        if existing and access is not None:
            check = PLANT_CHECKS.get(access.credentials_schema)
            if check is None:
                return self._cc_form({"base": ACCESS_FIRST})
            try:
                self._cc_check = await check(self, existing[0], target)
            except ConfigurationError as error:
                return self._cc_form({"base": refusal_reason(error, KNOWN_REFUSALS)})
            self._cc_connection = existing[0]
            return await self.async_step_cloud_change_confirm()
        step = self.access_step(kind, "credential")
        if step is None:
            return self._cc_form({"base": ACCESS_FIRST})
        self.cloud_change_credentials(kind)
        return await step()

    def cloud_change_credentials(self, kind: str) -> None:
        """Hook: the sign-in step of ``kind`` is opened for the cloud change
        (the key pages of the Open Web API know their way back by it)."""

    def cloud_change_key_links(self) -> Mapping[str, str]:
        """Hook: the links of the page after a key was removed with the old
        access (the list of keys in the portal, to revoke it there)."""
        return {}

    async def cloud_change_new_access(
        self, access: NewAccess, check: CloudCheck
    ) -> ConfigFlowResult:
        """Go on with a new access from the sign-in step of the target kind."""
        self._cc_new, self._cc_check, self._cc_connection = access, check, None
        return await self.async_step_cloud_change_confirm()

    # ------------------------------------------------------ confirmation
    async def async_step_cloud_change_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """What changes for this plant, as a menu: "Switch now" · "← Back"."""
        target, kind = self._cc_target, self._cc_kind
        management = self._management()
        snapshot = management.current()
        if target is None or target not in snapshot.targets:
            return await self.async_step_cloud_change()
        try:
            if self._cc_edit is None:
                self._cc_edit = management.cloud_change_edit(
                    target, self._cc_connection
                )
        except ConfigurationError:
            return self.async_abort(reason="configuration_changed")
        facts = await plant_facts(
            self.hass, self._entry, snapshot, target, kind, self._cc_connection
        )
        notes = describe_cloud_change(snapshot, target, kind, facts)
        exhausted = (
            kind is not None
            and matrix.CLOUD_MODES.get(kind) == matrix.MODE_OPEN_WEB_API
            and facts.quota_level == "exhausted"
        )
        options: list[str] = []
        if not exhausted:
            options.append(STEP_SWITCH)
            old = {
                snapshot.bindings[key].connection_id
                for key in cloud_bindings(snapshot, target)
            } - {self._cc_connection}
            if old and not facts.old_access_serves_more:
                keyed = all(
                    takes_api_key(snapshot.connections[key].kind)
                    for key in old
                    if key in snapshot.connections
                )
                options.append(STEP_SWITCH_REMOVE_KEY if keyed else STEP_SWITCH_REMOVE)
        options.append(BACK)
        self._back_target = STEP
        gateway = plant_gateway_id(snapshot, target) or target
        return self.async_show_menu(
            step_id=STEP_CONFIRM,
            menu_options=options,
            description_placeholders={
                "system": f"…{gateway[-4:]}",
                "notes": render_notes(
                    self.hass.config.language, notes, exhausted=exhausted, to_kind=kind
                ),
            },
        )

    async def async_step_cloud_change_switch(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._cc_switch(remove=False)

    async def async_step_cloud_change_switch_remove(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        return await self._cc_switch(remove=True)

    async def async_step_cloud_change_switch_remove_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Away from an access with a key: switch, remove the key from Home
        Assistant and name the way to revoke it in the portal (B-038)."""
        return await self._cc_switch(remove=True, key=True)

    async def _cc_switch(self, *, remove: bool, key: bool = False) -> ConfigFlowResult:
        """One save through the command (Plan 4.5 step 5/6)."""
        target, edit = self._cc_target, self._cc_edit
        if target is None or edit is None:
            return await self.async_step_cloud_change()
        if write_in_flight(self.hass, target):
            return self._cc_form({"base": WRITE_IN_FLIGHT})
        request = CloudChangeRequest(
            target,
            self._cc_kind,
            connection_id=self._cc_connection,
            new_access=self._cc_new,
            binding_id="binding_" + uuid4().hex,
            check=self._cc_check,
            remove_old_access=remove,
        )
        try:
            await async_cloud_change(
                self.hass, self._management(), edit, request, flow_id=self.flow_id
            )
        except ConfigurationError as error:
            self._cc_edit = None
            return self._cc_form({"base": refusal_reason(error, KNOWN_REFUSALS)})
        self.open_cloud_change(self._cc_parent)
        self._connection_edit = None
        if key:
            return await self.async_return_to_menu(
                "connections", CHANGED_KEY_REMOVED, self.cloud_change_key_links()
            )
        return await self.async_return_to_menu("connections", CHANGED)
