"""Set a new private password on an iCom gateway after a reset (R-12).

A gateway whose private password was reset answers with the key of an empty
private password; the local access then cannot read. Only in that state the
repair "Set private password" offers to set a new one, the way the old device
apps do: one PUT of ``/gateway/userpassword``, encrypted with the key of the
reset state. A password that is set is never changed here.

Before anything is sent, one read must decrypt with the key of the reset state
(the gateway is in that state right now); otherwise nothing is sent. After the
one request (never repeated) a read with the new password confirms it; only
then is the new password saved for the access, which then starts again with
it. Expected behaviour, untested on a real gateway.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Final

from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN
from .icom_client import PATH_PROBLEMS, IcomClient, IcomError, IcomProblem
from .icom_crypto import derive_key, reset_key
from .icom_identity import PROOF_PATHS

if TYPE_CHECKING:
    import aiohttp
    from homeassistant.core import HomeAssistant

    from .icom_access import IcomAccess

_LOGGER = logging.getLogger(__name__)

ISSUE_PREFIX: Final = "icom_private_password_reset_"
TRANSLATION_KEY: Final = "icom_private_password_reset"
USER_PASSWORD_PATH: Final = "/gateway/userpassword"
MIN_LENGTH: Final = 4
MAX_LENGTH: Final = 16

# Outcomes (fixed codes, also the abort reasons of the repair).
SET: Final = "set"
NOT_RESET: Final = "icom_password_not_reset"
UNREACHABLE: Final = "icom_password_unreachable"
REFUSED: Final = "icom_password_refused"
NOT_CONFIRMED: Final = "icom_password_not_confirmed"


def valid_new_password(value: object) -> bool:
    """4 to 16 printable ASCII characters, used exactly as typed."""
    return (
        isinstance(value, str)
        and MIN_LENGTH <= len(value) <= MAX_LENGTH
        and value.isascii()
        and value.isprintable()
    )


def issue_id(entry_id: str, connection_id: str) -> str:
    return f"{ISSUE_PREFIX}{entry_id}_{connection_id}"


def show_issue(hass: HomeAssistant, entry_id: str, connection_id: str) -> None:
    """The repair of an access whose gateway answers in the reset state."""
    ir.async_create_issue(
        hass,
        DOMAIN,
        issue_id(entry_id, connection_id),
        is_fixable=True,
        is_persistent=False,
        severity=ir.IssueSeverity.WARNING,
        translation_key=TRANSLATION_KEY,
        data={"entry_id": entry_id, "connection_id": connection_id},
    )


def withdraw_issue(hass: HomeAssistant, entry_id: str, connection_id: str) -> None:
    ir.async_delete_issue(hass, DOMAIN, issue_id(entry_id, connection_id))


async def _key_fits(client: IcomClient) -> bool | None:
    """Whether the gateway's answer decrypts with the client's key.

    A path every iCom gateway answers is read; a missing path tries the
    next. None when no answer decides (no connection, busy, every path
    missing).
    """
    for path in PROOF_PATHS:
        try:
            await client.get(path, first=True)
        except IcomError as error:
            if error.problem is IcomProblem.UNUSABLE:
                return True  # a text of this gateway: the key fits
            if error.problem is IcomProblem.UNDECRYPTABLE:
                return False
            if error.problem in PATH_PROBLEMS:
                continue
            return None
        return True
    return None


async def async_set_private_password(
    session: aiohttp.ClientSession, access: IcomAccess, new_password: str
) -> str:
    """Set the new private password once; returns an outcome code.

    Nothing is sent unless the gateway answers in the reset state right now.
    The one request is never repeated; its result is only taken from the
    read that follows.
    """
    if not valid_new_password(new_password):
        raise ValueError("invalid_private_password")
    reset = IcomClient(
        session, access.host, reset_key(access.gateway_password), port=access.port
    )
    state = await _key_fits(reset)
    if state is None:
        return UNREACHABLE
    if not state:
        # A private password is set (or another one): never changed here.
        return NOT_RESET
    refused = False
    try:
        await reset.write(USER_PASSWORD_PATH, new_password, method="PUT")
    except IcomError as error:
        if error.sent is False:
            return UNREACHABLE  # the request never left
        refused = error.status is not None and 400 <= error.status < 500
    confirm = IcomClient(
        session,
        access.host,
        derive_key(access.gateway_password, new_password),
        port=access.port,
    )
    confirmed = await _key_fits(confirm)
    if confirmed:
        _LOGGER.info("The new private password of the iCom gateway is confirmed")
        return SET
    if refused and confirmed is False:
        return REFUSED
    return NOT_CONFIRMED
