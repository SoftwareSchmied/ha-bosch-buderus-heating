"""The form pages of the Open Web API around its key (Plan 6.2, 6.3, 6.5;
package OA-UX1).

The setup of a new entry asks first how Home Assistant signs in to the
manufacturer's cloud (``cloud_kind``: the app account or a key of your own),
then, for the Open Web API, which gateway the system has
(``open_web_api_intro``): a K30/K40 with a key leads to the key form, a
K30/K40 without one to the steps that get a key, any other device leaves
early with a recommendation (``open_web_api_other_gateway``), before anyone
goes to the developer portal. The checked key lists the gateways; several
are offered for selection (``open_web_api_gateways``), a gateway of another
entry or one the Open Web API does not serve is only named. The
reauthentication of an Open Web API access is a menu with the kind in its
title and the links to the key list and the documentation
(``open_web_api_reauth``).

The key pages (``open_web_api_key_steps``, ``open_web_api_key``) are the
same for every way to a key (``KEY_ENTRY_WAYS``, Plan 6.3): a flow opens them
with ``open_key_pages``, names the menu they lead back to (hook OA-RES: the
backup access opens them from an offer of its own) and supplies the check
and what follows it. Every menu ends with "Back"; the key form has a
required field that starts empty and so no switch (options_navigation): it
is left through the menu before it, or with X without any effect.

Dark until the Open Web API is switched on (Plan 7.1): while its registry
row is not offered, no step of it is reached, the first page and the sign-in
of the app account stay as they are, and nothing is sent.

The key is never shown: a password field, never filled in, also not after
an error, never in a placeholder, an error or a log line.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Iterable
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Final, cast
from uuid import uuid4

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigEntryBaseFlow,
    ConfigFlowResult,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.selector import (
    BooleanSelector,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
from homeassistant.util import dt as dt_util

from . import access_matrix as matrix
from .access_guide_flow import GuideChoice
from .access_types import ACCESS_TYPES, access_type
from .cloud_auth_flow import DOCS_SITE_URL, DOCS_SITE_URL_DE
from .cloud_configuration import cloud_snapshots, foreign_identities
from .cloud_http import SecretValue
from .configuration import ConfigurationError, ConfigurationSnapshot, load_configuration
from .configuration_management import (
    ConfigurationManagement,
    ConnectionEdit,
    not_found_bindings,
    section,
)
from .const import CONF_GATEWAY_IDS, PollingProfile
from .entry_runtime import runtime_of
from .ha_schema import validation as vol
from .i18n import language_code, localize
from .managed_open_web_api import OPEN_WEB_API_KIND
from .open_web_api.client import GatewayEntry, GatewayKind
from .open_web_api.provider import entry_identity
from .open_web_api_key_entry import (
    GATEWAY_NOT_IN_ACCOUNT,
    INVALID_KEY,
    KEY_FIELD,
    KEY_INVALID_CHARS,
    MISSING_NOT_CONFIRMED,
    RATE_LIMITED,
    VALIDITY_FIELD,
    WRONG_ACCOUNT,
    KeyCheck,
    KeyEntryError,
    ListResult,
    apply_key,
    bound_gateways,
    check_key,
    entered_key,
    key_expiry,
    key_schema,
)
from .options_navigation import BACK

KIND: Final = OPEN_WEB_API_KIND
# The adapter of its bindings (R-1: the registry writes the names out).
ADAPTER: Final = next(
    name for name, adapter in ACCESS_TYPES[KIND].adapters.items() if adapter.heating
)
# The steps (names without "async_step_").
STEP_FIRST_PAGE: Final = "user"
STEP_CLOUD_KIND: Final = "cloud_kind"
STEP_CLOUD_APP: Final = "cloud_app"
STEP_INTRO: Final = "open_web_api_intro"
STEP_OTHER_GATEWAY: Final = "open_web_api_other_gateway"
STEP_KEY_STEPS: Final = "open_web_api_key_steps"
STEP_KEY: Final = "open_web_api_key"
STEP_GATEWAYS: Final = "open_web_api_gateways"
STEP_MISSING: Final = "open_web_api_key_missing"
STEP_SAVE_MISSING: Final = "open_web_api_key_save"
STEP_REAUTH: Final = "open_web_api_reauth"
STEP_LOCAL_ONLY: Final = "local_only"
STEP_GUIDE: Final = "access_guide"
# The developer portal of the manufacturer, its key list and the page of the
# documentation that gets a key (below the English or the German site).
PORTAL_URL: Final = "https://developer.bosch-homecomfortgroup.com/"
KEYS_URL: Final = f"{PORTAL_URL}console/api-keys/"
DOCS_PATH: Final = "get-started/open-web-api-key/"
# The error of a check held back by a pause with a known end (K-5).
RATE_LIMITED_UNTIL: Final = "open_web_api_rate_limited_until"
# The page after a new entry with only a K30 and "cloud and local".
NO_LOCAL_ACCESS: Final = "open_web_api_no_local"
# The gateways the guide may have answered that the Open Web API serves.
_SERVED_ANSWERS: Final = frozenset({matrix.GATEWAY_K30, matrix.GATEWAY_K40})
# Field errors of the key itself; every other error is one of the form.
_FIELD_ERRORS: Final = frozenset({KEY_INVALID_CHARS, INVALID_KEY})


class KeyEntryPoint(StrEnum):
    """The seven ways to a key of the Open Web API (Plan 6.3)."""

    SETUP = "setup"
    REAUTH = "reauth"
    ADD_ACCESS = "add_access"
    CLOUD_CHANGE = "cloud_change"
    MANAGE_KEY = "manage_key"
    REPAIR_EXPIRES = "repair_expires"
    REPAIR_READ_ONLY = "repair_read_only"


@dataclass(frozen=True, slots=True)
class KeyEntryWay:
    """One way to the key pages: the dialog it belongs to, the menu its key
    pages lead back to and the package that builds that menu."""

    point: KeyEntryPoint
    dialog: str
    return_to: str
    package: str


KEY_ENTRY_WAYS: Final[tuple[KeyEntryWay, ...]] = (
    KeyEntryWay(KeyEntryPoint.SETUP, "config", STEP_INTRO, "OA-UX1"),
    KeyEntryWay(KeyEntryPoint.REAUTH, "config", STEP_REAUTH, "OA-UX1"),
    # OA-UX2: both lead back to the menu of the key (its "Back" leads on to
    # "Add cloud access" or to the cloud change of the plant).
    KeyEntryWay(KeyEntryPoint.ADD_ACCESS, "options", STEP_INTRO, "OA-UX2"),
    KeyEntryWay(KeyEntryPoint.CLOUD_CHANGE, "options", STEP_INTRO, "OA-UX2"),
    KeyEntryWay(
        KeyEntryPoint.MANAGE_KEY, "options", "open_web_api_key_manage", "OA-UX2"
    ),
    KeyEntryWay(KeyEntryPoint.REPAIR_EXPIRES, "repair", "init", "OA-UX3"),
    KeyEntryWay(KeyEntryPoint.REPAIR_READ_ONLY, "repair", "init", "OA-UX3"),
)


def open_web_api_offered() -> bool:
    """Whether the dialogs offer the Open Web API (its registry row)."""
    access = access_type(KIND)
    return access is not None and access.offered


def gateway_label(gateway: GatewayEntry) -> str:
    """A gateway of the list as the dialog names it: its type and the last
    characters of its ID ("K40 · …2902"), never the whole ID."""
    match gateway.kind:
        case GatewayKind.K40 | GatewayKind.K30:
            name = gateway.kind.value.upper()
        case GatewayKind.ICOM:
            name = "iCom"
        case _:
            name = gateway.gateway_type.strip() or "Gateway"
    return f"{name} · …{gateway.gateway_id[-4:]}"


def served_gateways() -> str:
    """The gateways the Open Web API serves, as the dialogs name them."""
    return ", ".join(
        matrix.gateway_label(gateway)
        for gateway in matrix.guide_gateways(matrix.MODE_OPEN_WEB_API)
    )


def link_placeholders(language: object) -> dict[str, str]:
    """The links of the key pages: portal, key list and documentation (the
    German pages for German, the English ones otherwise)."""
    site = DOCS_SITE_URL_DE if language_code(language) == "de" else DOCS_SITE_URL
    return {
        "portal_url": PORTAL_URL,
        "keys_url": KEYS_URL,
        "key_docs_url": site + DOCS_PATH,
    }


def retry_time(retry_at: float | None) -> str:
    """The local time a pause of the check ends ("14:05"), empty without one."""
    if retry_at is None:
        return ""
    return dt_util.as_local(dt_util.utc_from_timestamp(retry_at)).strftime("%H:%M")


def held_elsewhere(hass: HomeAssistant, owner_id: str) -> set[str]:
    """The gateways another entry holds (``cloud_target_owned``, INV-15; an
    unreadable entry holds its gateways)."""
    return {
        value
        for namespace, _contract, value in foreign_identities(hass, owner_id)
        if namespace == "pointt_gateway"
    }


def new_open_web_api_configuration(
    hass: HomeAssistant,
    owner_id: str,
    key: str,
    validity: str,
    gateways: Iterable[str],
) -> ConfigurationSnapshot:
    """The configuration of a new entry with the Open Web API only (Plan
    6.2 step 7): one access with the checked key, one plant per selected
    gateway under the identity of the app cloud (the same entities as with
    the app account). Refused like the setup of the app account: a gateway
    of another entry (``cloud_target_owned``), a plant set up locally in
    another entry (``cloud_local_first_other_entry``)."""
    selected = sorted(set(gateways))
    if not selected:
        raise ConfigurationError("select_gateway")
    if set(selected) & held_elsewhere(hass, owner_id):
        raise ConfigurationError("cloud_target_owned")
    elsewhere = {
        str(item["value"])
        for snapshot in cloud_snapshots(hass)
        if snapshot.owner_id != owner_id
        for other in snapshot.targets.values()
        if other.kind == "local_installation"
        for item in cast(list[dict[str, Any]], other.to_data()["identities"])
        if item["namespace"] == "local_system_gateway"
    }
    if set(selected) & elsewhere:
        raise ConfigurationError("cloud_local_first_other_entry")
    connection = "connection_" + uuid4().hex
    record, settings = new_access_parts(key, validity)
    data: dict[str, Any] = {
        "revision": 0,
        "connections": {connection: record},
        "targets": {},
        "bindings": {},
        "legacy_extra": {},
    }
    options: dict[str, Any] = {
        "connections": {connection: settings},
        "targets": {},
        "bindings": {},
    }
    add_gateway_systems(data, options, connection, selected)
    return load_configuration(owner_id, data, options)


def add_gateway_systems(
    data: dict[str, Any],
    options: dict[str, Any],
    connection: str,
    gateways: Iterable[str],
) -> None:
    """A system per gateway, bound to the access with the key (the setup and
    "Search gateways"): the kind of the system and the namespace of its
    identity from the registry row (OA-RES, RV-OA-UX2 KL-7); the legacy
    identity is the one of a system of the app account, so both find the
    same system."""
    row = access_type(KIND)
    if row is None:
        raise ConfigurationError("access_kind_unknown")
    target_kind = row.target_kinds[0]
    namespace = row.adapters[ADAPTER].namespaces[0]
    for gateway in gateways:
        target_id, binding_id = "target_" + uuid4().hex, "binding_" + uuid4().hex
        locator = {"namespace": namespace, "value": gateway}
        data["targets"][target_id] = {
            "kind": target_kind,
            "identities": [{**locator, "evidence": "authenticated_listing"}],
            "legacy_identity": {"format": "pointt_v3", "gateway_id": gateway},
        }
        data["bindings"][binding_id] = {
            "connection_id": connection,
            "target_id": target_id,
            "adapter": ADAPTER,
            "locator": locator,
            "link_evidence": {"basis": "authenticated_listing", "contract": None},
        }
        options["targets"][target_id] = {"read_order": [binding_id]}
        options["bindings"][binding_id] = {"enabled": True}


def new_access_parts(key: str, validity: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """The stored record and the options of a new access with a checked key
    (the setup, "Add cloud access" and the cloud change store it alike)."""
    settings: dict[str, Any] = {
        "enabled": True,
        "polling_profile": PollingProfile.STANDARD.value,
        "key_validity": validity,
    }
    expiry = key_expiry(validity, dt_util.now().date())
    if expiry is not None:
        settings["key_expiry"] = expiry
    record: dict[str, Any] = {
        "kind": KIND,
        "auth_epoch": 0,
        "config_revision": 0,
        "credentials": {"api_key": key},
    }
    return record, settings


def gateway_notes(
    language: object,
    unserved: Iterable[GatewayEntry],
    taken: Iterable[GatewayEntry],
) -> str:
    """The lines below the selection: the gateways of the key the Open Web
    API does not serve, and those another entry holds; empty without any."""
    notes = ""
    if names := ", ".join(gateway_label(gateway) for gateway in unserved):
        notes += "\n\n" + localize(
            language,
            "Nicht über die Open Web API nutzbar: {gateways}.",
            "Not usable through the Open Web API: {gateways}.",
        ).format(gateways=names)
    if names := ", ".join(gateway_label(gateway) for gateway in taken):
        notes += "\n\n" + localize(
            language,
            "Schon in einem anderen Eintrag verwendet (dort ändern): {gateways}.",
            "Already used by another entry (change it there): {gateways}.",
        ).format(gateways=names)
    return notes


def _form_errors(check: KeyCheck) -> dict[str, str]:
    """The errors of the form for a refused check, never with the key."""
    code = cast(str, check.error)
    if code == RATE_LIMITED and check.retry_at is not None:
        code = RATE_LIMITED_UNTIL
    return {KEY_FIELD if code in _FIELD_ERRORS else "base": code}


class OpenWebApiKeyPages:
    """The key pages of every way to a key (``KEY_ENTRY_WAYS``): the steps
    that get a key and the key form. A flow opens them with
    ``open_key_pages`` and supplies ``_owa_check_key`` and ``_owa_checked``.
    The checked key stays in the flow until it is saved or the dialog is
    closed (NFR-BE-03)."""

    # The way the pages were opened from and the menu they lead back to.
    _owa_point: KeyEntryPoint = KeyEntryPoint.SETUP
    _owa_return: str = STEP_INTRO
    # Where the pages lead while the Open Web API is not offered (OA-UX-18).
    _owa_dark: str = STEP_FIRST_PAGE
    # What the flow keeps: the validity, and the key only once checked.
    _owa_validity: str | None = None
    _owa_key: SecretValue | None = None
    _owa_check: KeyCheck | None = None

    if TYPE_CHECKING:
        hass: HomeAssistant

        def async_show_form(self, **kwargs: Any) -> ConfigFlowResult: ...

        def async_show_menu(self, **kwargs: Any) -> ConfigFlowResult: ...

    def open_key_pages(self, point: KeyEntryPoint, return_to: str) -> None:
        """Open the key pages for a way to a key; ``return_to`` is the menu
        their "Back" and their button lead to (hook OA-RES)."""
        self._owa_point, self._owa_return = point, return_to
        self._owa_key = self._owa_check = None

    async def _owa_step(self, step_id: str) -> ConfigFlowResult:
        handler = cast(
            Callable[[], Awaitable[ConfigFlowResult]],
            getattr(self, f"async_step_{step_id}"),
        )
        return await handler()

    def _owa_key_form(
        self, errors: dict[str, str], retry_at: float | None = None
    ) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=STEP_KEY,
            data_schema=key_schema(True, validity=self._owa_validity),
            errors=errors,
            description_placeholders={
                **link_placeholders(self.hass.config.language),
                "retry_time": retry_time(retry_at),
            },
            last_step=False,
        )

    async def async_step_open_web_api_key_steps(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The steps that get a key from the developer portal; the button
        leads back to the menu the pages were opened from."""
        if not open_web_api_offered():
            return await self._owa_step(self._owa_dark)
        if user_input is not None:
            return await self._owa_step(self._owa_return)
        return self.async_show_form(
            step_id=STEP_KEY_STEPS,
            data_schema=vol.Schema({}),
            description_placeholders=link_placeholders(self.hass.config.language),
        )

    async def async_step_open_web_api_key(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The key and its validity (the building block of OA-4b); after an
        error the key field is empty again, the validity stays."""
        if not open_web_api_offered():
            return await self._owa_step(self._owa_dark)
        if user_input is None:
            return self._owa_key_form({})
        validity = user_input.get(VALIDITY_FIELD)
        self._owa_validity = validity if isinstance(validity, str) else None
        raw = user_input.get(KEY_FIELD, "")
        check = await self._owa_check_key(raw)
        if check.error is not None:
            return self._owa_key_form(_form_errors(check), check.retry_at)
        self._owa_key = SecretValue(entered_key(raw))
        self._owa_check = check
        return await self._owa_checked()

    async def _owa_check_key(self, raw: object) -> KeyCheck:
        """Check a key for this way (one GET /gateways)."""
        raise NotImplementedError

    async def _owa_checked(self) -> ConfigFlowResult:
        """Go on with a checked key (``_owa_key``, ``_owa_check``)."""
        raise NotImplementedError


class OpenWebApiSetupSteps(OpenWebApiKeyPages, ConfigEntryBaseFlow):
    """The pages of the Open Web API in the setup flow: the choice of the
    cloud kind, the gateway question, the early way out, the selection of
    gateways, the new entry and the reauthentication of an access."""

    # The app account was chosen on cloud_kind (the brand comes next).
    _owa_kind_chosen: bool = False

    if TYPE_CHECKING:
        _then_local: bool
        _reauth_entry: ConfigEntry | None
        _managed_edit: ConnectionEdit | None
        access_guide_choice: GuideChoice | None

        async def async_step_user(
            self, user_input: dict[str, Any] | None = None
        ) -> ConfigFlowResult: ...

        async def async_step_cloud(
            self, user_input: dict[str, Any] | None = None
        ) -> ConfigFlowResult: ...

        def async_create_entry(self, **kwargs: Any) -> ConfigFlowResult: ...

        async def async_set_unique_id(
            self, unique_id: str | None = None, *, raise_on_progress: bool = True
        ) -> ConfigEntry | None: ...

    def first_page_again(self) -> None:
        """The first page starts the choice anew (its "Back" may come from
        any page): no mode, no cloud kind, no way of the guide kept."""
        self._then_local = False
        self._owa_kind_chosen = False
        self.access_guide_choice = None

    async def cloud_kind_first(
        self, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult | None:
        """The menu ``cloud_kind`` before the brand of the app account, while
        the Open Web API is offered and nothing chose the kind yet (the
        guide, this menu); None: the sign-in of the app account goes on."""
        if (
            user_input is not None
            or self._owa_kind_chosen
            or self.access_guide_choice is not None
            or not open_web_api_offered()
        ):
            return None
        return await self.async_step_cloud_kind()

    async def async_step_cloud_kind(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """How Home Assistant signs in to the manufacturer's cloud."""
        if not open_web_api_offered():
            return await self.async_step_user()
        return self.async_show_menu(
            step_id=STEP_CLOUD_KIND,
            menu_options=[STEP_CLOUD_APP, STEP_INTRO, STEP_FIRST_PAGE],
        )

    async def async_step_cloud_app(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The app account: its sign-in as without the Open Web API."""
        self._owa_kind_chosen = True
        return await self.async_step_cloud()

    async def async_step_open_web_api_intro(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The gateway question first, with what the Open Web API brings; a
        gateway known from the guide is not asked again."""
        if not open_web_api_offered():
            return await self.async_step_user()
        self.open_key_pages(KeyEntryPoint.SETUP, STEP_INTRO)
        choice = self.access_guide_choice
        known = choice is not None and choice.gateway in _SERVED_ANSWERS
        options = [STEP_KEY, STEP_KEY_STEPS]
        if not known:
            options.append(STEP_OTHER_GATEWAY)
        options.append(STEP_GUIDE if choice is not None else STEP_CLOUD_KIND)
        return self.async_show_menu(
            step_id=STEP_INTRO,
            menu_options=options,
            description_placeholders={
                "gateways": served_gateways(),
                "minutes": str(matrix.OPEN_WEB_API_POLLING_MINUTES),
                "settings": str(matrix.OPEN_WEB_API_SETTINGS),
                "portal_url": PORTAL_URL,
            },
        )

    async def async_step_open_web_api_other_gateway(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The early way out for an iCom gateway, a K21 or an unknown device
        (B-036): the app account, or local access only, before the portal."""
        if not open_web_api_offered():
            return await self.async_step_user()
        return self.async_show_menu(
            step_id=STEP_OTHER_GATEWAY,
            menu_options=[STEP_CLOUD_APP, STEP_LOCAL_ONLY, STEP_INTRO],
            description_placeholders={"gateways": served_gateways()},
        )

    # ------------------------------------------------ the hooks of the pages
    async def _owa_check_key(self, raw: object) -> KeyCheck:
        text = raw if isinstance(raw, str) else ""
        if self._owa_point is not KeyEntryPoint.REAUTH:
            return await check_key(self.hass, text)
        entry, edit = self._reauth_entry, self._managed_edit
        assert entry is not None and edit is not None
        snapshot = ConfigurationManagement(self.hass, entry).current()
        bound = set(bound_gateways(snapshot, edit.connection_id).values())
        return await check_key(
            self.hass,
            text,
            bound=tuple(sorted(bound)),
            access=(entry.entry_id, edit.connection_id),
        )

    async def _owa_checked(self) -> ConfigFlowResult:
        if self._owa_point is KeyEntryPoint.REAUTH:
            return await self._owa_save_key(confirmed=())
        selectable, taken, unserved = self._owa_gateways()
        if not selectable:
            # Each gateway the key serves belongs to another entry (INV-15).
            return self.async_abort(reason="cloud_target_owned")
        if len(selectable) == 1 and not taken and not unserved:
            return await self._owa_create([selectable[0].gateway_id])
        return await self.async_step_open_web_api_gateways()

    # ------------------------------------------------------------ the setup
    def _owa_gateways(
        self,
    ) -> tuple[list[GatewayEntry], list[GatewayEntry], list[GatewayEntry]]:
        """The gateways of the checked key: selectable, held by another
        entry, not served by the Open Web API (iCom, unknown)."""
        check = cast(KeyCheck, self._owa_check)
        owned = held_elsewhere(self.hass, self.flow_id)
        selectable = [g for g in check.offered if g.gateway_id not in owned]
        taken = [g for g in check.offered if g.gateway_id in owned]
        unserved = [g for g in check.gateways if not g.offered]
        return selectable, taken, unserved

    async def async_step_open_web_api_gateways(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Several gateways: select; the others are named below the text."""
        if self._owa_check is None or not open_web_api_offered():
            return await self.async_step_user()
        selectable, taken, unserved = self._owa_gateways()
        if not selectable:
            # Another entry took the last free gateway meanwhile (OA-I-07).
            return self.async_abort(reason="cloud_target_owned")
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(BACK):
                return await self.async_step_open_web_api_intro()
            chosen = user_input.get(CONF_GATEWAY_IDS)
            allowed = {gateway.gateway_id for gateway in selectable}
            if (
                isinstance(chosen, list)
                and chosen
                and all(isinstance(item, str) and item in allowed for item in chosen)
            ):
                return await self._owa_create(chosen)
            errors["base"] = "select_gateway"
        notes = gateway_notes(self.hass.config.language, unserved, taken)
        schema = vol.Schema(
            {
                vol.Required(
                    CONF_GATEWAY_IDS, default=[g.gateway_id for g in selectable]
                ): SelectSelector(
                    SelectSelectorConfig(
                        options=[
                            SelectOptionDict(
                                value=gateway.gateway_id, label=gateway_label(gateway)
                            )
                            for gateway in selectable
                        ],
                        multiple=True,
                        mode=SelectSelectorMode.LIST,
                    )
                ),
                vol.Optional(BACK, default=False): BooleanSelector(),
            }
        )
        return self.async_show_form(
            step_id=STEP_GATEWAYS,
            data_schema=schema,
            errors=errors,
            description_placeholders={"not_usable": notes},
        )

    async def _owa_create(self, selected: Collection[str]) -> ConfigFlowResult:
        """The new entry with the Open Web API only (Plan 6.2 step 7)."""
        check, key = self._owa_check, self._owa_key
        if check is None or key is None or not open_web_api_offered():
            return self.async_abort(reason="invalid_flow")
        try:
            proposed = new_open_web_api_configuration(
                self.hass,
                self.flow_id,
                key.reveal(),
                self._owa_validity or "",
                selected,
            )
        except ConfigurationError as error:
            reason = str(error)
            if reason not in ("cloud_target_owned", "cloud_local_first_other_entry"):
                reason = "configuration_changed"
            return self.async_abort(reason=reason)
        chosen = [g for g in check.gateways if g.gateway_id in selected]
        identity = entry_identity(self.flow_id, chosen)
        await self.async_set_unique_id(identity.unique_id)
        extra: dict[str, Any] = {}
        if self._then_local and not any(g.kind is GatewayKind.K40 for g in chosen):
            # Only a K30: no local access to set up (Plan 6.2 step 7).
            self._then_local = False
            extra["description"] = NO_LOCAL_ACCESS
        return self.async_create_entry(
            title=identity.title,
            data=proposed.to_data(),
            options=proposed.to_options(),
            **extra,
        )

    # --------------------------------------------------- reauthentication
    async def async_step_open_web_api_reauth(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """A new key for an access whose key the portal refuses (401): a menu
        with the kind in its title and the links to the key list and the
        documentation."""
        if (
            self._reauth_entry is None
            or self._managed_edit is None
            or not open_web_api_offered()
        ):
            return self.async_abort(reason="connection_settings_required")
        self.open_key_pages(KeyEntryPoint.REAUTH, STEP_REAUTH)
        return self.async_show_menu(
            step_id=STEP_REAUTH,
            menu_options=[STEP_KEY, STEP_KEY_STEPS],
            description_placeholders=link_placeholders(self.hass.config.language),
        )

    def _owa_missing(self) -> list[str]:
        """The switched-on bound gateways the checked key does not reach."""
        entry, edit = self._reauth_entry, self._managed_edit
        check = cast(KeyCheck, self._owa_check)
        assert entry is not None and edit is not None
        snapshot = ConfigurationManagement(self.hass, entry).current()
        settings = section(snapshot.to_options(), "bindings")
        bound = bound_gateways(snapshot, edit.connection_id)
        return sorted(
            {
                gateway
                for binding, gateway in bound.items()
                if settings[binding].get("enabled")
                and check.results.get(gateway) is not ListResult.LISTED
            }
        )

    async def async_step_open_web_api_key_missing(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The gateways the new key does not reach, named before it is saved
        (tolerant like the app, Plan 6.3)."""
        if self._owa_check is None:
            return await self.async_step_open_web_api_reauth()
        missing = self._owa_missing()
        return self.async_show_menu(
            step_id=STEP_MISSING,
            menu_options=[STEP_SAVE_MISSING, STEP_KEY],
            description_placeholders={
                "missing": ", ".join(f"…{gateway[-4:]}" for gateway in missing)
            },
        )

    async def async_step_open_web_api_key_save(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Save the new key; the gateways named before rest."""
        if self._owa_check is None:
            return await self.async_step_open_web_api_reauth()
        return await self._owa_save_key(confirmed=self._owa_missing())

    async def _owa_save_key(self, *, confirmed: Collection[str]) -> ConfigFlowResult:
        """Save the checked key of the access (apply_key, one save)."""
        entry, edit = self._reauth_entry, self._managed_edit
        key, check = self._owa_key, self._owa_check
        if entry is None or edit is None or key is None or check is None:
            return self.async_abort(reason="invalid_flow")
        try:
            await apply_key(
                self.hass,
                entry,
                edit,
                key.reveal(),
                validity=self._owa_validity or "",
                check=check,
                confirmed=confirmed,
            )
        except ConfigurationError as error:
            reason = str(error)
            if reason == MISSING_NOT_CONFIRMED:
                return await self.async_step_open_web_api_key_missing()
            if reason == WRONG_ACCOUNT:
                self._owa_key = self._owa_check = None
                return self._owa_key_form({"base": GATEWAY_NOT_IN_ACCOUNT})
            return self.async_abort(reason="configuration_changed")
        except KeyEntryError:
            return self.async_abort(reason="configuration_changed")
        self._owa_key = None
        # The managed entry starts the access again with the new key.
        restart = getattr(runtime_of(entry), "schedule_reauthentication", None)
        if callable(restart):
            self.hass.loop.call_soon(restart)
        if missing := not_found_bindings(self.hass, entry, edit.connection_id):
            return self.async_abort(
                reason="reauth_successful_targets_missing",
                description_placeholders={"count": str(len(missing))},
            )
        return self.async_abort(reason="reauth_successful")
