"""The kinds of access as data: one frozen row per kind, nothing else.

This module is the registry of the kinds of access (Plan 3.4). It holds only
descriptors: no functions inside the rows, no Home Assistant imports and no
behaviour. Behaviour is registered elsewhere, keyed by names from these rows:

- ``access_behaviors.py``: the check of the stored credentials (by
  ``credentials_schema``) and the driver factory (by ``driver_factory``);
- the flow mixin ``access_steps.AccessSteps``: the dialog step of each kind
  (``credential_step``, ``reauth_step``).

The values of kinds, adapters, markers and brands are written out only here
(and in the few storage modules named in the architecture test of rule R-1);
other code asks the helpers at the end of this module.

Interface for later packages (kept narrow on purpose):

- ``ACCESS_TYPES``: kind -> ``AccessType``, in a fixed order;
- ``access_type(kind)``, ``adapter_type(adapter)``;
- ``is_cloud_kind(kind)``, ``reauthenticates(kind)``,
  ``is_heating_cloud(adapter)``, ``inventory_family(adapter)``,
  ``forgettable_adapter(adapter)``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Literal

type RoleInPlant = Literal["cloud", "local"]
# The newest entry minor version the released versions (0.9.5, 0.9.6-beta.1)
# write; an access kind with a higher ``min_minor`` is new with this version.
LEGACY_MINOR = 2

# The markers that tell local accesses apart in their stored data.
LOCAL_ACCESS_MARKER = "local_access"
ICOM_ACCESS_MARKER = "icom_access"


@dataclass(frozen=True, slots=True)
class AdapterType:
    """The protocol of a binding: what a binding with this adapter may link."""

    # The resource namespace this adapter shares with others (never used for
    # entities).
    family: str
    # The identity namespaces a binding's locator may use.
    namespaces: tuple[str, ...]
    # Serves a heating plant: at most one active binding per plant.
    heating: bool


@dataclass(frozen=True, slots=True)
class AccessKindUi:
    """Menu, status, test and repair keys of a kind, as used today."""

    # The menu entries of an access of this kind (beside the common ones).
    menu: tuple[str, ...] = ()
    # The status text key of the access in the list of accesses, or None
    # when the label is built from the access (as "LAN · <address>").
    label: str | None = None
    # The status text key of the last successful answer.
    last_success: str | None = None
    # The result code of "Test connection" when the sign-in is needed, and
    # the code of an access with one of these markers instead.
    test_auth: str | None = None
    test_auth_by_marker: Mapping[str, str] = field(
        default_factory=lambda: MappingProxyType({})
    )
    # The translation keys of the repairs this kind raises.
    repairs: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class AccessType:
    """One kind of access. Fields that do not apply stay at their defaults."""

    kind: str
    role_in_plant: RoleInPlant
    # Adapter -> its descriptor; every binding of this kind uses one of them.
    adapters: Mapping[str, AdapterType]
    # The target kinds this kind of access links today.
    target_kinds: tuple[str, ...]
    # The name of the credential check in access_behaviors.CREDENTIAL_CHECKS.
    credentials_schema: str
    # The name of the driver factory in access_behaviors.DRIVER_FACTORIES.
    driver_factory: str
    # Markers that tell accesses of this kind apart in their stored data.
    markers: tuple[str, ...] = ()
    # The brands an access of this kind is stored with ("brand").
    brands: tuple[str, ...] = ()
    # Dialog steps (names without "async_step_"): the sign-in of a new access
    # and the renewal through Home Assistant's reauthentication; None: none.
    credential_step: str | None = None
    reauth_step: str | None = None
    # None, or the quota policy of the request gate.
    quota_policy: object | None = None
    # Whether this kind may hand over local single entities (LO-2, LO-5).
    local_handover: bool | None = None
    # Limits of accesses of this kind per entry and in all entries.
    max_per_entry: int | None = None
    max_global: int | None = None
    # Rank in a conflict between two clouds; the smaller number wins.
    seniority: int | None = None
    # The storage minor version an entry needs for data of this kind.
    min_minor: int = 1
    # Options whose change needs no restart.
    live_options: tuple[str, ...] = ()
    ui: AccessKindUi = field(default_factory=AccessKindUi)
    # Adapters whose deselected gateways the access menu offers to forget.
    forget_adapters: tuple[str, ...] = ()
    # Functions of the account itself.
    account_features: tuple[str, ...] = ()
    # Offered in the dialogs (the feature switch: a row is switched dark,
    # never removed, once it was offered).
    offered: bool = True
    # A binding of this kind may hold the role "reserve" (the backup access,
    # RESERVE.md 2, RS-1), and the dialogs offer it (switch as ``offered``).
    reserve_role: bool = False
    reserve_offered: bool = False

    @property
    def namespaces(self) -> tuple[str, ...]:
        """The identity namespaces of all adapters of this kind."""
        return tuple(
            namespace
            for adapter in self.adapters.values()
            for namespace in adapter.namespaces
        )

    @property
    def families(self) -> Mapping[str, str]:
        """Adapter -> resource family."""
        return MappingProxyType(
            {name: adapter.family for name, adapter in self.adapters.items()}
        )


ACCESS_TYPES: Mapping[str, AccessType] = MappingProxyType(
    {
        "singlekey_cloud": AccessType(
            kind="singlekey_cloud",
            role_in_plant="cloud",
            adapters=MappingProxyType(
                {
                    "pointt": AdapterType(
                        family="pointt",
                        namespaces=("pointt_gateway",),
                        heating=True,
                    ),
                    "bacon": AdapterType(
                        family="bacon",
                        namespaces=("bacon_device",),
                        heating=False,
                    ),
                }
            ),
            target_kinds=("pointt_object", "standalone_device"),
            credentials_schema="app_tokens",
            driver_factory="cloud",
            brands=("bosch", "buderus"),
            credential_step="cloud",
            reauth_step="reauth_confirm",
            local_handover=True,
            max_global=1,
            seniority=10,
            min_minor=1,
            live_options=(),
            ui=AccessKindUi(
                menu=(
                    "connection_discover",
                    "connection_polling",
                    "connection_reauthenticate",
                    "cloud_change",
                    "connection_forget",
                ),
                label="cloud",
                last_success="last_cloud",
                test_auth="auth_cloud",
                repairs=("cloud_targets_not_found",),
            ),
            forget_adapters=("pointt", "bacon"),
            account_features=(
                "signals",
                "tariffs",
                "holidays",
                "switch_programs",
                "clock",
                "firmware",
                "wallbox",
                "additional_devices",
                "room_controllers",
                "installer_values",
            ),
        ),
        "k40_local": AccessType(
            kind="k40_local",
            role_in_plant="local",
            adapters=MappingProxyType(
                {
                    "k40_local": AdapterType(
                        family="k40_local",
                        namespaces=("local_system_gateway",),
                        heating=False,
                    ),
                }
            ),
            target_kinds=("pointt_object", "local_installation"),
            credentials_schema="local_credentials",
            driver_factory="local",
            markers=(LOCAL_ACCESS_MARKER, ICOM_ACCESS_MARKER),
            credential_step="local_setup",
            # Renewed through its own setup in the access menu, not through
            # Home Assistant's reauthentication.
            reauth_step=None,
            min_minor=2,
            live_options=("local_fast",),
            ui=AccessKindUi(
                menu=(
                    "local_polling",
                    "local_fast",
                    "local_values",
                    "local_setup",
                    "icom_setup",
                    "local_tokens",
                ),
                label=None,
                last_success="last_local",
                test_auth="auth_local",
                test_auth_by_marker=MappingProxyType({ICOM_ACCESS_MARKER: "auth_icom"}),
                repairs=(
                    "local_certificate_changed",
                    "local_start_certificate",
                    "local_start_incomplete",
                    "local_start_unrecognized",
                    "local_start_response",
                ),
            ),
        ),
        # Offered since OA-ON (switched dark with ``offered=False``: stored
        # entries with it still load, no dialog offers it, no binding starts
        # its source). Its bindings use the resource family of the app cloud
        # and both identity namespaces (Plan 3.4, 3.17).
        "open_web_api": AccessType(
            kind="open_web_api",
            role_in_plant="cloud",
            adapters=MappingProxyType(
                {
                    "open_web_api": AdapterType(
                        family="pointt",
                        namespaces=("pointt_gateway", "open_web_api_gateway"),
                        heating=True,
                    ),
                }
            ),
            target_kinds=("pointt_object", "local_installation"),
            credentials_schema="open_web_api_key",
            driver_factory="web_api",
            credential_step="open_web_api_intro",
            reauth_step="open_web_api_reauth",
            local_handover=False,
            max_per_entry=1,
            seniority=20,
            # K06: the first save of such an access raises the entry to 3.
            min_minor=3,
            live_options=("key_expiry", "key_validity"),
            # OA-UX2: the access menu of a key access (Plan 6.5); "cloud_change"
            # shows only while two kinds of cloud are offered.
            ui=AccessKindUi(
                menu=(
                    "connection_discover",
                    "connection_polling",
                    "open_web_api_key_manage",
                    "cloud_change",
                    "connection_forget",
                ),
                label="key_access",
                last_success="last_cloud",
                test_auth="auth_open_web_api",
            ),
            forget_adapters=("open_web_api",),
            offered=True,
            reserve_role=True,
            reserve_offered=False,
        ),
    }
)

_ADAPTERS: Mapping[str, tuple[str, AdapterType]] = MappingProxyType(
    {
        name: (access.kind, adapter)
        for access in ACCESS_TYPES.values()
        for name, adapter in access.adapters.items()
    }
)


def access_type(kind: str) -> AccessType | None:
    """The row of a kind; None for a kind this version does not know."""
    return ACCESS_TYPES.get(kind)


def adapter_type(adapter: str) -> tuple[str, AdapterType] | None:
    """The kind and descriptor of an adapter; None for an unknown adapter."""
    return _ADAPTERS.get(adapter)


def is_cloud_kind(kind: str) -> bool:
    """Whether a kind of access is a cloud access."""
    access = ACCESS_TYPES.get(kind)
    return access is not None and access.role_in_plant == "cloud"


def offered_cloud_kinds() -> tuple[str, ...]:
    """The kinds of cloud access the dialogs offer, oldest first (OA-RES:
    the choices of the dialogs come from the rows, never from a name)."""
    return tuple(
        access.kind
        for access in sorted(
            ACCESS_TYPES.values(),
            key=lambda row: 1000 if row.seniority is None else row.seniority,
        )
        if access.role_in_plant == "cloud" and access.offered
    )


def reauthenticates(kind: str) -> bool:
    """Whether an access of this kind is renewed through Home Assistant's
    reauthentication (it names a ``reauth_step``)."""
    access = ACCESS_TYPES.get(kind)
    return access is not None and access.reauth_step is not None


def is_heating_cloud(adapter: str) -> bool:
    """Whether bindings with this adapter are the cloud of a heating plant."""
    found = _ADAPTERS.get(adapter)
    return (
        found is not None
        and found[1].heating
        and ACCESS_TYPES[found[0]].role_in_plant == "cloud"
    )


def heating_cloud_binding(binding: object) -> bool:
    """Whether a stored binding is one of the cloud of a heating plant (the
    command layer asks this instead of reading the adapter)."""
    adapter = getattr(binding, "adapter", None)
    return isinstance(adapter, str) and is_heating_cloud(adapter)


def inventory_family(adapter: str) -> str | None:
    """The resource family of an adapter; None for an unknown adapter."""
    found = _ADAPTERS.get(adapter)
    return None if found is None else found[1].family


def counter_origin(binding: object | None) -> str | None:
    """The origin of a counter read through ``binding`` (plan 3.15, B-079):
    its adapter; None for no binding or an adapter of no kind."""
    adapter = getattr(binding, "adapter", None)
    return adapter if isinstance(adapter, str) and adapter in _ADAPTERS else None


def control_status_shown(binding: object | None) -> bool:
    """B-040 (plan 3.16 and 7.1): whether the sensor "Cloud control
    available" starts switched on for a plant served through ``binding``:
    only for an access kind the released versions do not know (it needs a
    newer entry format), so no existing plant changes."""
    adapter = getattr(binding, "adapter", None)
    found = _ADAPTERS.get(adapter) if isinstance(adapter, str) else None
    access = ACCESS_TYPES.get(found[0]) if found is not None else None
    return access is not None and access.min_minor > LEGACY_MINOR


def forgettable_adapter(adapter: str) -> bool:
    """Whether the access menu offers to forget deselected gateways of it."""
    return any(adapter in access.forget_adapters for access in ACCESS_TYPES.values())
