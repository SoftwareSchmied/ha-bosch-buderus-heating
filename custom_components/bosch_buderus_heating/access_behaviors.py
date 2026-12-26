"""Behaviour of the kinds of access, keyed by the names in their registry rows.

The rows in ``access_types.py`` are data only. What a kind does lives here:

- ``CREDENTIAL_CHECKS``: the check of an access's stored data by the row's
  ``credentials_schema``; ``configuration.py`` checks stored accesses only
  through ``credential_check(kind)``, without a branch per kind. Error codes
  never contain credentials.
- ``DRIVER_FACTORIES`` and ``driver_factories(...)``: the driver factory of
  each kind by the row's ``driver_factory``.

No Home Assistant import at module level: the factories are imported when
they are built. The checks use the shape helpers of ``storage_shape.py``,
as ``configuration.py`` does; this module imports nothing from
``configuration.py``.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from importlib import import_module
from types import MappingProxyType
from typing import TYPE_CHECKING, Any, cast

from .access_types import ACCESS_TYPES, ICOM_ACCESS_MARKER, LOCAL_ACCESS_MARKER
from .icom_access import load_icom_access
from .local_credentials import LOCAL_STORAGE_MINOR_VERSION, load_local_access
from .open_web_api.key_format import KeyFormatError, check_key_format
from .storage_shape import (
    ConfigurationError,
    JsonObject,
    check_expiry,
    require_identifier,
    stored_object,
    string_list,
    unknown_access_marker,
    validate_cloud_credentials,
)

if TYPE_CHECKING:
    from homeassistant.config_entries import ConfigEntry
    from homeassistant.core import HomeAssistant

    from .connection_runtime import ConnectionRuntime, DriverFactory

# Checks the stored data of one access: (stored access, storage minor version).
type CredentialCheck = Callable[[JsonObject, int], None]


def check_app_account(raw: JsonObject, minor_version: int) -> None:
    """An app account: brand, tokens and optional account evidence."""
    access = ACCESS_TYPES[require_identifier(raw.get("kind"))]
    if raw.get("brand") not in access.brands:
        raise ConfigurationError("invalid_brand")
    validate_cloud_credentials(stored_object(raw.get("credentials")))
    if raw.get("account_evidence") is not None:
        stored_object(raw["account_evidence"])


def check_local_access(raw: JsonObject, minor_version: int) -> None:
    """A local access, checked by its marker (Plan 3.4: as today)."""
    if ICOM_ACCESS_MARKER in raw:
        # An iCom gateway's access (encrypted local HTTP); same storage level.
        if minor_version < LOCAL_STORAGE_MINOR_VERSION:
            raise ConfigurationError("unsupported_local_storage_version")
        try:
            load_icom_access(raw)
        except ValueError as error:
            raise ConfigurationError(str(error)) from None
    elif LOCAL_ACCESS_MARKER in raw:
        if minor_version < LOCAL_STORAGE_MINOR_VERSION:
            raise ConfigurationError("unsupported_local_storage_version")
        try:
            load_local_access(raw)
        except ValueError as error:
            raise ConfigurationError(str(error)) from None
    elif unknown_access_marker(raw) is not None:
        # X119: a kind of local access of a later version. It is kept, unused,
        # instead of making the whole entry unreadable; nothing of it is read.
        if minor_version < LOCAL_STORAGE_MINOR_VERSION:
            raise ConfigurationError("unsupported_local_storage_version")
    else:
        credentials = stored_object(raw.get("credentials"))
        if not isinstance(credentials.get("token"), str) or not credentials["token"]:
            raise ConfigurationError("invalid_credentials")
        if "open_api.read" not in string_list(credentials.get("scope")):
            raise ConfigurationError("invalid_local_scope")
        expiry = credentials.get("expires_at")
        if expiry is not None:
            check_expiry(expiry)
        endpoint = stored_object(raw.get("endpoint"))
        host = require_identifier(endpoint.get("host"))
        if any(character in host for character in "/\\?#@"):
            raise ConfigurationError("invalid_endpoint")
        port = endpoint.get("port")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ConfigurationError("invalid_endpoint")
        if endpoint.get("transport") != "https_local_api":
            raise ConfigurationError("invalid_endpoint")


def check_open_web_api_key(raw: JsonObject, minor_version: int) -> None:
    """An access of the Open Web API: a key in ``credentials.api_key``, not
    empty and of limited length (Plan 3.17, 6.3). Further fields of a later
    version stay as stored; the error never names the key."""
    credentials = stored_object(raw.get("credentials"))
    try:
        check_key_format(credentials.get("api_key"))
    except KeyFormatError:
        raise ConfigurationError("invalid_credentials") from None


# The credentials schema of a kind whose access is a key (Plan 6.3).
API_KEY_CREDENTIALS = "open_web_api_key"

CREDENTIAL_CHECKS: Mapping[str, CredentialCheck] = MappingProxyType(
    {
        "app_tokens": check_app_account,
        "local_credentials": check_local_access,
        API_KEY_CREDENTIALS: check_open_web_api_key,
    }
)


def takes_api_key(kind: str) -> bool:
    """Whether an access of the kind signs in with a key (``replace_key``,
    the resting state "key stored")."""
    access = ACCESS_TYPES.get(kind)
    return access is not None and access.credentials_schema == API_KEY_CREDENTIALS


def credential_check(kind: str) -> CredentialCheck | None:
    """The check of a kind's stored data; None for a kind this version does
    not know (such an access is kept as stored and never started)."""
    access = ACCESS_TYPES.get(kind)
    return None if access is None else CREDENTIAL_CHECKS[access.credentials_schema]


# Factory name of a registry row -> "module:class" in this package. The
# modules are loaded with the integration (managed_entry.py imports them, in
# Home Assistant's import executor), so building the factories in the event
# loop finds them in sys.modules and reads no file.
DRIVER_FACTORIES: Mapping[str, str] = MappingProxyType(
    {
        "cloud": "managed_cloud:CloudDriverFactory",
        "local": "managed_local:LocalDriverFactory",
        "web_api": "managed_open_web_api:OpenWebApiDriverFactory",
    }
)


def driver_factory_class(name: str) -> Callable[..., DriverFactory]:
    """The factory class of a name in DRIVER_FACTORIES.

    The full module name: Home Assistant lets import_module run in the event
    loop only for a name already in sys.modules, and a relative name never
    is one, so it warned about a blocking call on every start."""
    attribute = DRIVER_FACTORIES[name].partition(":")[2]
    return cast(
        "Callable[..., DriverFactory]",
        getattr(import_module(factory_module(name)), attribute),
    )


def factory_module(name: str) -> str:
    """The full name of the module of a factory in DRIVER_FACTORIES."""
    return f"{__package__}.{DRIVER_FACTORIES[name].partition(':')[0]}"


def driver_factories(
    hass: HomeAssistant,
    entry: ConfigEntry[Any],
    runtime: Callable[[], ConnectionRuntime],
) -> dict[str, DriverFactory]:
    """The driver factory of every kind, in the order of the registry."""
    return {
        kind: driver_factory_class(access.driver_factory)(hass, entry, runtime)
        for kind, access in ACCESS_TYPES.items()
    }
