"""Cloud access and discovery dialogs on the existing configuration owner."""

from __future__ import annotations

import logging
from contextlib import suppress
from typing import Any, ClassVar, cast, override

from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlowResult
from homeassistant.data_entry_flow import UnknownFlow
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .access_behaviors import takes_api_key
from .access_types import offered_cloud_kinds
from .auth_lifecycle import async_wait_for_entry_refresh
from .bacon import flow as bacon_flow
from .bacon.models import BaconError
from .cloud_auth_flow import CloudAuthorizationFlow
from .cloud_configuration import (
    CLAIM_ABORTS,
    CloudDiscovery,
    check_cloud_selection,
    check_new_cloud,
    claim_cloud_setup,
    discover_connection,
    ensure_active_cloud_flow,
    new_cloud_configuration,
    renew_cloud_claim,
    selection_client,
    update_cloud_selection,
)
from .configuration import (
    CLOUD_KIND,
    ConfigurationError,
    ConfigurationSnapshot,
    JsonObject,
)
from .configuration_access import EntryConfiguration
from .configuration_management import ConnectionEdit, not_found_bindings
from .connection_flow import ConnectionOptionsFlow
from .const import CONF_BRAND, DOMAIN
from .entry_runtime import runtime_of
from .local_identity import (
    ComparisonRefused,
    LocalAccessRefused,
    verify_local_first_merges,
)
from .local_setup_history import cloud_sign_in_history
from .open_web_api_flow import KIND, STEP_INTRO, KeyEntryPoint
from .open_web_api_options_flow import OpenWebApiOptionsSteps
from .options_navigation import BACK
from .pointt import (
    AuthenticationError,
    AuthTokens,
    Brand,
    Gateway,
    PointTClient,
    PointTError,
    RateLimited,
)
from .pointt.transport import RateLimitBackoff

_LOGGER = logging.getLogger(__name__)

# P49b step 8: shown on the selection, which stays open; nothing is saved and
# deselecting the system keeps it as it is.
LOCAL_FIRST_ERRORS = frozenset(
    {
        "cloud_local_first_other_entry",
        "cloud_local_first_unverified",
        "cloud_local_first_local_unavailable",
        "cloud_local_first_local_busy",
        "cloud_local_first_conflict",
        # P81 (#169): the two systems could not be compared (no contradiction).
        "cloud_local_first_incomparable",
    }
)


class CloudOptionsFlow(
    OpenWebApiOptionsSteps, CloudAuthorizationFlow, ConnectionOptionsFlow
):
    """Use one bounded sign-in flow and retain the entry throughout it."""

    _AUTH_STEP_ID: ClassVar[str] = "cloud_auth"
    _AUTH_MISSING_REASON: ClassVar[str] = "configuration_changed"
    _cloud_brand: Brand | None = None
    _cloud_tokens: AuthTokens | None = None
    _cloud_before: ConfigurationSnapshot | None = None
    _cloud_discovery: CloudDiscovery | None = None
    _selection_discovery: CloudDiscovery | None = None
    _cloud_backoff: RateLimitBackoff | None = None
    # A new sign-in of this cloud access, started in this dialog.
    _cloud_reauth: ConnectionEdit | None = None

    # OA-UX2: the app account was chosen in "Add cloud access".
    _cloud_app_chosen: bool = False

    def _missing_clouds(self) -> list[str]:
        """The offered kinds of cloud the entry has no access of (OA-RES:
        from the registry rows)."""
        present = {
            connection.kind
            for connection in self._management().current().connections.values()
        }
        return [kind for kind in offered_cloud_kinds() if kind not in present]

    def cloud_add_available(self) -> bool:
        try:
            return bool(self._missing_clouds())
        except ConfigurationError:
            return False

    async def async_step_connection_add_cloud_kind(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The menu of the kinds of cloud the entry still lacks (B-037)."""
        return await self.async_step_connection_add_cloud()

    async def async_step_connection_add_cloud_app(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The app account chosen in "Add cloud access": its sign-in."""
        self._cloud_app_chosen = True
        return await self.async_step_connection_add_cloud()

    async def async_step_connection_add_cloud(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        from .config_flow import BRAND_SCHEMA

        if user_input is None and not self._cloud_app_chosen:
            try:
                missing = self._missing_clouds()
            except ConfigurationError:
                return self.async_abort(reason="configuration_changed")
            if KIND in missing:
                # B-037: a menu of the kinds still missing; the key of the
                # Open Web API opens its key menu, the app account its
                # sign-in below.
                self.open_web_api_way(KeyEntryPoint.ADD_ACCESS, "connection_add_cloud")
                self._back_target = "init"
                return self.async_show_menu(
                    step_id="connection_add_cloud_kind",
                    menu_options=[
                        *(
                            ["connection_add_cloud_app"]
                            if CLOUD_KIND in missing
                            else []
                        ),
                        STEP_INTRO,
                        BACK,
                    ],
                )
        self._cloud_app_chosen = False

        try:
            claim_cloud_setup(
                self.hass, self.flow_id, cast(dict[str, Any], self.context)
            )
            self._cloud_before = self._management().current()
        except ConfigurationError as error:
            return self._claim_abort(error)
        if user_input is None:
            return self.async_show_form(
                step_id="connection_add_cloud", data_schema=BRAND_SCHEMA
            )
        self._cloud_brand = Brand(user_input["brand"])
        self._cloud_backoff = RateLimitBackoff()
        await self._async_prepare_sign_in()  # L-49
        return self._start_authorization()

    def _note_comparison(self, step: str, error: ConfigurationError) -> None:
        """P81 (#169): keep why a comparison of the cloud's and the local
        system refused to join them, as a fixed reason without any value;
        #179: also why the local access of an iCom system could not compare.

        In the sign-in dialog it is the detail of the attempt the dialog
        notes anyway (``access_checked``); otherwise (a selection on an
        existing cloud access, which notes no sign-in) an attempt of its own
        with the dialog step.
        """
        if not isinstance(error, ComparisonRefused | LocalAccessRefused):
            return
        if self._auth_checking:
            self._auth_detail = error.reason
            return
        try:
            cloud_sign_in_history(self.hass, self._entry.entry_id).add(
                step, str(error), detail=error.reason
            )
        except Exception:  # the history only explains; it never stops a dialog
            _LOGGER.debug("Cloud comparison attempt not noted")

    def _claim_abort(self, error: ConfigurationError) -> ConfigFlowResult:
        return self._save_refused(error, CLAIM_ABORTS)

    def _cloud_taken_over(self) -> ConfigFlowResult | None:
        if renew_cloud_claim(cast(dict[str, Any], self.context)):
            return None
        return self.async_abort(reason="cloud_setup_taken_over")

    async def async_step_cloud_auth(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """The shared sign-in step under the name of this dialog."""
        return await self.async_step_auth(user_input)

    @override
    def _auth_brand(self) -> Brand | None:
        return self._cloud_brand

    @override
    async def _auth_blocked(
        self, user_input: dict[str, Any] | None
    ) -> ConfigFlowResult | None:
        if self._cloud_backoff is None:
            return self.async_abort(reason=self._AUTH_MISSING_REASON)
        if user_input is None:
            return None
        try:
            if self._cloud_reauth is None:
                check_new_cloud(self.hass, self.flow_id)
            else:
                ensure_active_cloud_flow(self.hass, self.flow_id)
            self._cloud_backoff.raise_if_active()
        except ConfigurationError as error:
            return self._claim_abort(error)
        except RateLimited:
            return self.async_show_form(
                step_id="cloud_retry", errors={"base": "cloud_rate_limited"}
            )
        return None

    @override
    def _auth_service_failed(self, error: PointTError) -> ConfigFlowResult:
        assert self._cloud_backoff is not None
        # The code is spent: the retry step issues a new link.
        self._oauth_flow = None
        if isinstance(error, RateLimited):
            self._cloud_backoff.activate(error.retry_after or 300)
            return self.async_show_form(
                step_id="cloud_retry", errors={"base": "cloud_rate_limited"}
            )
        return self.async_show_form(
            step_id="cloud_retry", errors={"base": "cannot_connect"}
        )

    @override
    async def _auth_succeeded(self, tokens: AuthTokens) -> ConfigFlowResult:
        self._cloud_tokens = tokens
        if self._cloud_reauth is not None:
            return await self._finish_reauthentication()
        return await self._discover_new_cloud()

    async def async_step_connection_reauthenticate(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Sign in again here: the same sign-in page as for a new access."""
        return await self._begin_reauthentication()

    async def _begin_reauthentication(
        self, *, error: str | None = None
    ) -> ConfigFlowResult:
        """The sign-in page for this access; error says why it is needed."""
        edit = self._connection_edit
        try:
            if edit is None or self._management().edit(edit.connection_id) != edit:
                return self.async_abort(reason="configuration_changed")
            kind = self._management().current().connections[edit.connection_id].kind
            if kind != CLOUD_KIND:
                return self.async_abort(reason="configuration_changed")
            brand = Brand(
                EntryConfiguration(self._entry, edit.connection_id).cloud_data()[
                    CONF_BRAND
                ]
            )
        except ConfigurationError, KeyError, ValueError:
            return self.async_abort(reason="configuration_changed")
        self._cloud_reauth = edit
        self._cloud_brand = brand
        self._cloud_tokens = None
        self._cloud_backoff = RateLimitBackoff()
        await self._async_prepare_sign_in()  # L-49
        if error is not None:
            return self._restart_authorization(error=error)
        return self._start_authorization()

    async def _finish_reauthentication(self) -> ConfigFlowResult:
        """Store the new sign-in once the account is confirmed, as the
        renewed sign-in under "Attention required" does."""
        edit, tokens = self._cloud_reauth, self._cloud_tokens
        assert edit is not None and tokens is not None
        try:
            await self._management().async_reauthenticate(
                edit,
                tokens,
                request_guard=lambda: ensure_active_cloud_flow(self.hass, self.flow_id),
            )
        except ConfigurationError as error:
            if str(error) in ("reauth_wrong_account", "reauth_no_targets"):
                return self.async_abort(reason=str(error))
            if str(error) in ("reauth_targets_missing", "unverifiable_targets"):
                # The same tokens cannot change the result; only a new
                # sign-in, possibly with the right account, can.
                self._cloud_tokens = None
                return self._restart_authorization(error="reauth_targets_missing")
            return self.async_abort(reason="configuration_changed")
        except AuthenticationError:
            self._cloud_tokens = None
            return self._restart_authorization(error="invalid_auth")
        except BaconError as error:
            if error.category in {"authentication", "account_changed"}:
                self._cloud_tokens = None
                return self._restart_authorization(error="invalid_auth")
            return self.async_show_form(
                step_id="cloud_retry",
                errors={
                    "base": "cloud_rate_limited"
                    if error.category == "rate_limited"
                    else "cannot_connect"
                },
            )
        except RateLimited:
            # A cloud pause; retrying after it keeps this sign-in.
            return self.async_show_form(
                step_id="cloud_retry", errors={"base": "cloud_rate_limited"}
            )
        except PointTError:
            return self.async_show_form(
                step_id="cloud_retry", errors={"base": "cannot_connect"}
            )
        self._cloud_reauth = None
        self._cloud_tokens = None
        # The access check of this sign-in ends with its success: a later
        # error of the same dialog, or closing it, is no failed sign-in.
        self._auth_outcome(None)
        from .managed_entry import ManagedEntry

        runtime = runtime_of(self._entry)
        if isinstance(runtime, ManagedEntry):
            self.hass.loop.call_soon(runtime.schedule_reauthentication)
        self._end_pending_reauth(edit.connection_id)
        missing = not_found_bindings(self.hass, self._entry, edit.connection_id)
        menu = "connection"
        try:
            self._connection_edit = self._management().edit(edit.connection_id)
        except ConfigurationError, KeyError, ValueError:
            self._connection_edit = None
            menu = "connections"
        if missing:
            # Renewed; a repair note names the systems that were not found.
            return await self.async_return_to_menu(
                menu, "reauth_successful_targets_missing", {"count": str(len(missing))}
            )
        return await self.async_return_to_menu(menu, "reauth_successful")

    def _end_pending_reauth(self, connection_id: str) -> None:
        """A renewed sign-in waiting under "Attention required" is done."""
        flows = self.hass.config_entries.flow
        for flow in flows.async_progress_by_handler(DOMAIN):
            context = flow.get("context", {})
            if (
                context.get("source") == SOURCE_REAUTH
                and context.get("entry_id") == self._entry.entry_id
                and context.get("connection_id") in (connection_id, None)
            ):
                with suppress(UnknownFlow):
                    flows.async_abort(flow["flow_id"])

    async def async_step_cloud_retry(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if taken_over := self._cloud_taken_over():
            return taken_over
        if self._cloud_backoff is None or self._cloud_brand is None:
            return self.async_abort(reason="configuration_changed")
        try:
            self._cloud_backoff.raise_if_active()
        except RateLimited:
            return self.async_show_form(
                step_id="cloud_retry", errors={"base": "cloud_rate_limited"}
            )
        if self._cloud_tokens is None:
            await self._async_prepare_sign_in()  # L-49
            return self._show_or_start_authorization()
        if self._cloud_reauth is not None:
            return await self._finish_reauthentication()
        return await self._discover_new_cloud()

    async def _discover_new_cloud(self) -> ConfigFlowResult:
        assert self._cloud_tokens is not None and self._cloud_backoff is not None
        try:
            check_new_cloud(self.hass, self.flow_id)
            self._cloud_backoff.raise_if_active()
            session = async_get_clientsession(self.hass)
            gateways = await PointTClient(
                session, self._cloud_tokens.access_token, backoff=self._cloud_backoff
            ).get_gateways()
            try:
                devices, account = await bacon_flow.discover(
                    session, self._cloud_tokens
                )
            except BaconError as error:
                if not gateways or error.category in {
                    "authentication",
                    "account_changed",
                }:
                    raise
                # X89: like the first setup, the heating gateways stay
                # selectable while the additional cloud does not answer; its
                # pause never pauses the heating cloud.
                self._cloud_discovery = CloudDiscovery(
                    gateways, (), "", bacon_unavailable=True
                )
            else:
                self._cloud_discovery = CloudDiscovery(gateways, devices, account)
        except ConfigurationError as error:
            return self._claim_abort(error)
        except AuthenticationError:
            self._cloud_tokens = None
            return self._restart_authorization(error="invalid_auth")
        except BaconError as error:
            if error.category in {"authentication", "account_changed"}:
                self._cloud_tokens = None
                return self._restart_authorization(error="invalid_auth")
            return self.async_show_form(
                step_id="cloud_retry",
                errors={
                    "base": "cloud_rate_limited"
                    if error.category == "rate_limited"
                    else "cannot_connect"
                },
            )
        except PointTError:
            return self.async_show_form(
                step_id="cloud_retry", errors={"base": "cannot_connect"}
            )
        if not self._cloud_discovery.gateways and not self._cloud_discovery.devices:
            return self.async_show_form(
                step_id="cloud_retry", errors={"base": "no_gateways"}
            )
        return await self.async_step_cloud_select()

    async def async_step_cloud_select(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        from .config_flow import _gateway_schema, _single_gateway

        if taken_over := self._cloud_taken_over():
            return taken_over
        if (
            self._cloud_discovery is None
            or self._cloud_tokens is None
            or self._cloud_brand is None
            or self._cloud_before is None
        ):
            return self.async_abort(reason="configuration_changed")
        errors = {}
        if user_input is not None:
            gateways = set(user_input.get("gateway_ids", []))
            devices = set(user_input.get("bacon_device_ids", []))
            try:
                current = self._management().current()
                # Preserve unrelated notification edits, but reject changed ownership.
                if current.to_data() != self._cloud_before.to_data():
                    raise ConfigurationError("configuration_changed")
                check_new_cloud(self.hass, self.flow_id)
                self._cloud_discovery.validate(gateways, devices)
                # 8A-a: a plant of this entry joins the cloud only after a
                # fresh comparison of both systems.
                proofs = await verify_local_first_merges(
                    self.hass,
                    current,
                    gateways,
                    lambda: PointTClient(
                        async_get_clientsession(self.hass),
                        cast(AuthTokens, self._cloud_tokens).access_token,
                        backoff=self._cloud_backoff,
                        request_guard=lambda: ensure_active_cloud_flow(
                            self.hass, self.flow_id
                        ),
                    ),
                    "new_cloud",
                )
                current = self._management().current()
                if current.to_data() != self._cloud_before.to_data():
                    raise ConfigurationError("configuration_changed")
                proposed = new_cloud_configuration(
                    self.hass,
                    self._entry.entry_id,
                    self.flow_id,
                    self._cloud_brand,
                    self._cloud_tokens,
                    self._cloud_discovery,
                    gateways,
                    devices,
                    current,
                    proofs=proofs,
                )
                self._management().connect_cloud(current, proposed)
            except ConfigurationError as error:
                if str(error) == "cloud_selection_expired":
                    self._cloud_discovery = None
                    return self.async_show_form(
                        step_id="cloud_retry", errors={"base": str(error)}
                    )
                if str(error) not in {
                    "select_gateway",
                    "cloud_target_owned",
                    "cloud_selection_expired",
                    "cloud_selection_changed",
                    "cannot_connect",
                    *LOCAL_FIRST_ERRORS,
                }:
                    return self._claim_abort(error)
                self._note_comparison("cloud_select", error)
                errors = {"base": str(error)}
            except BaconError:
                errors = {"base": "invalid_auth"}
            except AuthenticationError:
                self._cloud_tokens = None
                return self._restart_authorization(error="invalid_auth")
            except RateLimited:
                errors = {"base": "cloud_rate_limited"}
            except PointTError:
                errors = {"base": "cannot_connect"}
            else:
                return self.async_create_entry(title="", data=dict(self._entry.options))
        return self.async_show_form(
            step_id="cloud_select",
            data_schema=bacon_flow.extend_schema(
                _gateway_schema(
                    self._cloud_discovery.gateways,
                    selected=_single_gateway(
                        self._cloud_discovery.gateways, self._cloud_discovery.devices
                    ),
                ),
                self._cloud_discovery.devices,
                has_gateways=bool(self._cloud_discovery.gateways),
            ),
            errors=errors
            or (
                {"base": "bacon_selection_unavailable"}
                if self._cloud_discovery.bacon_unavailable
                else {}
            ),
        )

    async def async_step_connection_discover(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        from .config_flow import _gateway_schema

        edit = self._connection_edit
        if edit is None:
            return self.async_abort(reason="configuration_changed")
        stored = self._management().current().connections.get(edit.connection_id)
        if stored is not None and takes_api_key(stored.kind):
            # OA-UX2: "Search gateways" of a key access (one list).
            return await self.open_web_api_rescan()
        errors: dict[str, str] = {}
        try:
            if self._management().edit(edit.connection_id) != edit:
                raise ConfigurationError("configuration_changed")
            config = EntryConfiguration(self._entry, edit.connection_id)
            if self._selection_discovery is None:
                self._selection_discovery = await discover_connection(
                    self._management(),
                    edit,
                    request_guard=lambda: ensure_active_cloud_flow(
                        self.hass, self.flow_id
                    ),
                )
            discovery = self._selection_discovery
            if user_input is not None:
                chosen = set(user_input.get("gateway_ids", []))
                devices = set(user_input.get("bacon_device_ids", []))
                if discovery.bacon_unavailable:
                    # X89: the stored selection of the additional cloud stays.
                    devices = self._kept_bacon_devices(edit)
                check_cloud_selection(
                    self._management(), edit, discovery, chosen, devices
                )
                try:
                    # 8A-a: a plant of this entry joins the cloud only after
                    # a fresh comparison of both systems. The cloud client is
                    # only created when such a plant is selected.
                    proofs = await verify_local_first_merges(
                        self.hass,
                        self._management().current(),
                        chosen,
                        lambda: selection_client(
                            self._management(),
                            edit.connection_id,
                            request_guard=lambda: ensure_active_cloud_flow(
                                self.hass, self.flow_id
                            ),
                        ),
                        edit.connection_id,
                    )
                    # A token rotation running right now is saved first; the
                    # selection is then built on the saved tokens (AUTH-3).
                    try:
                        await async_wait_for_entry_refresh(
                            self.hass, self._entry.entry_id
                        )
                    except Exception as err:  # the saved tokens are used anyway
                        _LOGGER.debug(
                            "Waiting for a running token renewal failed (%s)",
                            type(err).__name__,
                        )
                    update_cloud_selection(
                        self._management(),
                        edit,
                        discovery,
                        chosen,
                        devices,
                        proofs=proofs,
                    )
                except ConfigurationError as error:
                    if str(error) not in LOCAL_FIRST_ERRORS:
                        raise
                    self._note_comparison("connection_discover", error)
                    errors = {"base": str(error)}
                else:
                    # The selection is saved; back to the connection's menu.
                    self._selection_discovery = None
                    return await self._connection_saved()
            old = config.cloud_data()
        except ConfigurationError as error:
            if str(error) == "cloud_connection_disabled":
                return self.async_abort(reason="cloud_connection_disabled")
            if str(error) in {
                "cloud_selection_expired",
                "cloud_selection_changed",
                "cloud_target_owned",
                "cannot_connect",
            }:
                self._selection_discovery = None
                return self.async_show_form(
                    step_id="connection_discover_retry", errors={"base": str(error)}
                )
            return self._save_refused(error)
        except AuthenticationError:
            return await self._begin_reauthentication(error="invalid_auth")
        except RateLimited as error:
            return self._discover_paused(error)
        except BaconError as error:
            if error.category in {"authentication", "account_changed"}:
                return await self._begin_reauthentication(error="invalid_auth")
            return self.async_show_form(
                step_id="connection_discover_retry",
                errors={
                    "base": "cloud_rate_limited"
                    if error.category == "rate_limited"
                    else "cannot_connect"
                },
            )
        except PointTError:
            return self.async_show_form(
                step_id="connection_discover_retry", errors={"base": "cannot_connect"}
            )
        if discovery.bacon_unavailable and not errors:
            errors = {"base": "bacon_selection_unavailable"}
        gateways = {g.gateway_id: g for g in discovery.gateways}
        for gateway in old["gateway_ids"]:
            gateways.setdefault(gateway, Gateway(gateway))
        selected = {
            (b.adapter, str(cast(JsonObject, b.to_data()["locator"])["value"]))
            for key, b in self._management().current().bindings.items()
            if b.connection_id == edit.connection_id
            and self._entry.options["bindings"][key]["enabled"]
        }
        schema = _gateway_schema(
            tuple(gateways.values()),
            selected=[v for v in old["gateway_ids"] if ("pointt", v) in selected],
        )
        return self.async_show_form(
            step_id="connection_discover",
            data_schema=bacon_flow.extend_schema(
                schema,
                # X89: without an answer of the additional cloud its devices
                # are not offered; the stored selection is kept on saving.
                ()
                if discovery.bacon_unavailable
                else tuple(
                    sorted(set(discovery.devices) | set(old["bacon_device_ids"]))
                ),
                selected=[
                    v for v in old["bacon_device_ids"] if ("bacon", v) in selected
                ],
                has_gateways=bool(gateways),
            ),
            errors=errors,
        )

    def _kept_bacon_devices(self, edit: ConnectionEdit) -> set[str]:
        """The devices of the additional cloud selected now (X89)."""
        old = EntryConfiguration(self._entry, edit.connection_id).cloud_data()
        enabled = {
            str(cast(JsonObject, b.to_data()["locator"])["value"])
            for key, b in self._management().current().bindings.items()
            if b.connection_id == edit.connection_id
            and b.adapter == "bacon"
            and self._entry.options["bindings"][key]["enabled"]
        }
        return {v for v in old["bacon_device_ids"] if v in enabled}

    def _discover_paused(self, error: RateLimited) -> ConfigFlowResult:
        """A cloud pause, with its end when known; nothing was saved."""
        from datetime import UTC, datetime, timedelta

        from homeassistant.util import dt as dt_util

        self._selection_discovery = None
        seconds = error.retry_after
        if seconds is None or seconds <= 0:
            return self.async_show_form(
                step_id="connection_discover_retry",
                errors={"base": "cloud_rate_limited"},
            )
        until = dt_util.as_local(datetime.now(UTC) + timedelta(seconds=seconds))
        return self.async_show_form(
            step_id="connection_discover_retry",
            errors={"base": "cloud_rate_limited_until"},
            description_placeholders={
                "until": until.strftime(
                    "%H:%M"
                    if until.date() == dt_util.now().date()
                    else "%Y-%m-%d %H:%M"
                )
            },
        )

    def _form_left(self, step_id: str) -> None:
        if step_id == "connection_discover":
            # The next search asks the cloud again.
            self._selection_discovery = None
        super()._form_left(step_id)

    async def async_step_connection_discover_retry(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        self._selection_discovery = None
        return await self.async_step_connection_discover()
