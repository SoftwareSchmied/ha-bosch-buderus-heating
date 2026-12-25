"""Shape checks of stored JSON, shared by the configuration and its accesses.

Pure and without Home Assistant imports. ``configuration.py`` checks a
stored snapshot with these helpers and ``access_behaviors.py`` the stored
data of one access, so neither needs the other's private names and neither
imports the other inside a function. Error codes never contain credentials
or identifiers.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import cast

from .access_types import LOCAL_ACCESS_MARKER
from .icom_access import ICOM_ACCESS_KEY

type JsonValue = str | int | float | bool | list[JsonValue] | JsonObject | None
type JsonObject = dict[str, JsonValue]

MAX_IDENTIFIER_LENGTH = 1024
# X119: the marker of a kind of local access, as "local_access" (K40 with a
# confirmed certificate) and "icom_access" (iCom gateway).
_ACCESS_MARKER = re.compile(r"[a-z][a-z0-9_]{0,56}_access")


class ConfigurationError(ValueError):
    """Static error codes never include credentials or object identifiers."""


def require_identifier(value: object) -> str:
    """Preserve exact opaque IDs, including leading zeros and Unicode."""
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= MAX_IDENTIFIER_LENGTH
        or not value.isprintable()
        or any(character.isspace() for character in value)
    ):
        raise ConfigurationError("invalid_identifier")
    return value


def stored_object(value: JsonValue) -> JsonObject:
    """A stored JSON object; anything else is ``invalid_object``."""
    if not isinstance(value, dict):
        raise ConfigurationError("invalid_object")
    return value


def string_list(value: JsonValue) -> list[str]:
    """A stored list of strings; anything else is ``invalid_string_list``."""
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise ConfigurationError("invalid_string_list")
    return cast(list[str], value)


def check_expiry(value: JsonValue) -> None:
    """A finite number of seconds; anything else is ``invalid_credentials``."""
    if type(value) not in (int, float):
        raise ConfigurationError("invalid_credentials")
    try:
        finite = math.isfinite(cast(int | float, value))
    except OverflowError:
        finite = False
    if not finite:
        raise ConfigurationError("invalid_credentials")


def validate_cloud_credentials(data: JsonObject) -> None:
    """Validate storage shape without treating an expired token as invalid data."""
    token = data.get("access_token")
    refresh = data.get("refresh_token")
    expiry = data.get("expires_at")
    if not isinstance(token, str) or not token:
        raise ConfigurationError("invalid_credentials")
    if refresh is not None and not isinstance(refresh, str):
        raise ConfigurationError("invalid_credentials")
    check_expiry(expiry)
    if not isinstance(data.get("token_type"), str):
        raise ConfigurationError("invalid_credentials")
    string_list(data.get("scope"))


def unknown_access_marker(raw: Mapping[str, object]) -> str | None:
    """The marker of a kind of local access this version does not know.

    A later version may add a kind of local access with a marker of its own,
    like "local_access" and "icom_access". A known marker always wins; of
    several unknown ones the first in sorted order is named.
    """
    if ICOM_ACCESS_KEY in raw or LOCAL_ACCESS_MARKER in raw:
        return None
    return next(
        (key for key in sorted(raw) if _ACCESS_MARKER.fullmatch(key) is not None),
        None,
    )
