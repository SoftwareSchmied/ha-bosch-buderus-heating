"""Chaos (names, entity IDs, migrations, dialogs and actions): shared helpers.

Strategies for random and broken input, a running plant of the golden master
behind the fake cloud, and the check that a message of the integration has
its text in every language.
"""

from __future__ import annotations

import json
import re
import string
import traceback
from collections.abc import AsyncIterator, Iterable, Iterator
from contextlib import ExitStack, asynccontextmanager, contextmanager
from copy import deepcopy
from functools import cache
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.name_translations import LANGUAGES
from custom_components.bosch_buderus_heating.pointt import Gateway
from tests.helpers.managed_runtime import wait_for_sources
from tests.helpers.rrc_cloud import Clock, RrcCloud, cloud_patches

COMPONENT = Path(__file__).parents[2] / "custom_components" / DOMAIN
PACKAGE_FILES = str(COMPONENT)
PACKAGE = "custom_components.bosch_buderus_heating"

# Texts that broke parsers elsewhere or sit on a limit.
EDGE_TEXTS: tuple[str, ...] = (
    "",
    " ",
    "\t",
    "x" * 300,
    "\u00fc\u20ac\U0001f600",
    "\x00",
    "nan",
    "NaN",
    "inf",
    "-inf",
    "1e400",
    "-1",
    "0",
    "\uff12",
    "hc1",
    "hc0",
    "HC1",
    " hc1 ",
    "hc99999999999999999999",
    "dhw1",
    "zn1",
    "00:00",
    "24:00",
    "23:59:59",
    "12:00:30",
    "9999-12-31",
    "0001-01-01",
    "2026-02-30",
    "2026-11-28",
    "2100-12-31",
    "true",
    "on",
    "off",
    "Eco",
    "comfort",
    "{",
    "[]",
    "null",
    "' OR 1=1 --",
    "../../etc/passwd",
)
texts = st.one_of(
    st.sampled_from(EDGE_TEXTS),
    st.text(max_size=12),
    st.text(alphabet=string.ascii_letters + string.digits + "_-:.", max_size=24),
)
numbers = st.one_of(
    st.integers(-(2**70), 2**70),
    st.floats(allow_nan=True, allow_infinity=True),
    st.sampled_from([0, 1, -1, 0.5, 10**400, 1e308, -0.0, 5, 21.5, 48, 49, 40.5]),
)
scalars = st.one_of(st.none(), st.booleans(), numbers, texts)
junk = st.recursive(
    scalars,
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(st.text(max_size=8), inner, max_size=3)
    ),
    max_leaves=6,
)


@cache
def translation_files() -> dict[str, dict[str, Any]]:
    """Language -> its translation file."""
    return {
        language: json.loads(
            (COMPONENT / "translations" / f"{language}.json").read_text(
                encoding="utf-8"
            )
        )
        for language in LANGUAGES
    }


def _at(document: Any, keys: Iterable[str]) -> Any:
    for key in keys:
        if not isinstance(document, dict) or key not in document:
            return None
        document = document[key]
    return document


def missing_text(*keys: str) -> list[str]:
    """The languages without a text at this place (none when all have it)."""
    return [
        language
        for language, document in translation_files().items()
        if not isinstance(_at(document, keys), str) or not _at(document, keys)
    ]


_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")


def from_this_integration(error: BaseException) -> bool:
    """Raised in the code of this integration (not by Home Assistant)."""
    frames = traceback.extract_tb(error.__traceback__)
    return bool(frames) and frames[-1].filename.startswith(PACKAGE_FILES)


def message_problem(error: BaseException) -> str | None:
    """Why the message of a refused action is not understandable, else None.

    A message of this integration has its text in every language and gets
    every value its text names; a message of Home Assistant (another
    translation domain) is its own. A message of this integration without
    a translation is no message one can read in one's language."""
    if not isinstance(error, HomeAssistantError):
        return f"{type(error).__name__}: {error}"
    if error.translation_domain is None:
        if from_this_integration(error):
            return f"untranslated {type(error).__name__}: {error}"
        return None
    if error.translation_domain != DOMAIN:
        return None
    key = str(error.translation_key)
    if missing := missing_text("exceptions", key, "message"):
        return f"{key}: no text in {missing}"
    given = set(error.translation_placeholders or {})
    for language, document in translation_files().items():
        text = _at(document, ("exceptions", key, "message"))
        if not (named := set(_PLACEHOLDER.findall(text))) <= given:
            return f"{key}: {language} names {sorted(named - given)}"
    return None


# Messages about the outcome of a request that was sent (not confirmed,
# refused by the gateway, failed, ...): they may follow a sent write. Every
# other message refuses the input, and nothing may have been sent for it.
OUTCOME = re.compile(
    r".*(failed|not_confirmed|unconfirmed|not_activated|rejected|refused|busy"
    r"|rate_limit|auth|timeout|uncertain|unexpected|pending).*"
)


class WallboxCloud:
    """A wallbox of the golden master behind a fake cloud: reads answer from
    its fixture, each write is recorded (method, setting or command, value)
    and shows in the next reading."""

    def __init__(self, data: dict[str, Any]) -> None:
        self.data = data
        self.writes: list[tuple[str, str, Any]] = []

    async def section(self, _gateway: str, name: str) -> Any:
        return deepcopy(self.data[name])

    async def leaf(self, _gateway: str, path: str) -> Any:
        from custom_components.bosch_buderus_heating.pointt import ResourceNotFound

        if path not in self.data.get("leaves", {}):
            raise ResourceNotFound(path, 404)
        return deepcopy(self.data["leaves"][path])

    async def gateway_state(self, _gateway: str, path: str) -> Any:
        from custom_components.bosch_buderus_heating.pointt import ResourceNotFound

        if path not in self.data.get("gateway", {}):
            raise ResourceNotFound(path, 404)
        return deepcopy(self.data["gateway"][path])

    async def history(self, _gateway: str, _kind: str, _start: Any, _end: Any) -> Any:
        return {"values": []}

    async def put(self, _gateway: str, leaf: str, value: Any) -> None:
        self.writes.append(("PUT", leaf, value))
        section, _, name = leaf.partition("/")
        values = self.data.get(section, {}).get("values")
        if isinstance(values, dict) and name in values:
            values[name] = value
        if isinstance(item := self.data.get("leaves", {}).get(leaf), dict):
            item["value"] = value

    async def post(self, _gateway: str, command: str, body: Any) -> None:
        self.writes.append(("POST", command, body))


@asynccontextmanager
async def running_wallbox(
    hass: HomeAssistant, name: str, *, history: bool = True
) -> AsyncIterator[tuple[Any, WallboxCloud]]:
    """The wallbox plant ``name`` of the golden master set up until the block
    ends, with its charging history on; one entry per Home Assistant."""
    from tests import test_x40_golden as golden
    from tests.test_wallbox_history import entry as wallbox_entry

    plant = golden.PLANTS[name]
    cloud = WallboxCloud(plant.build())
    client = f"{PACKAGE}.PointTClient"
    entry = next(iter(hass.config_entries.async_entries(DOMAIN)), None)
    with ExitStack() as stack:
        for item in (
            patch(f"{client}.get_gateways", AsyncMock(return_value=(plant.gateway,))),
            patch(f"{client}.get_wallbox_section", side_effect=cloud.section),
            patch(f"{client}.get_wallbox_leaf", side_effect=cloud.leaf),
            patch(
                f"{client}.get_wallbox_gateway_state", side_effect=cloud.gateway_state
            ),
            patch(f"{client}.get_wallbox_history", side_effect=cloud.history),
            patch(f"{client}.put_wallbox_setting", side_effect=cloud.put),
            patch(f"{client}.post_wallbox_command", side_effect=cloud.post),
            patch(f"{PACKAGE}.async_setup_notifications", AsyncMock(return_value=())),
        ):
            stack.enter_context(item)
        stack.enter_context(quick_read_back())
        if entry is None:
            entry = wallbox_entry(hass, history=history)
            hass.config_entries.async_update_entry(
                entry, data={**entry.data, "gateway_ids": [plant.gateway.gateway_id]}
            )
        assert await hass.config_entries.async_setup(entry.entry_id)
        try:
            await wait_for_sources(hass, entry, 1)
            await hass.async_block_till_done()
            yield entry, cloud
        finally:
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()


@contextmanager
def quick_read_back() -> Iterator[None]:
    """Writes read back at once: the same schedule, without its waits (the
    fake cloud shows a write with the next reading)."""
    from custom_components.bosch_buderus_heating import writes

    original = writes.WriteService.read_back_delays

    def delays(self: Any, *args: Any, **kwargs: Any) -> tuple[float, ...]:
        return tuple(0.0 for _ in original(self, *args, **kwargs))

    with ExitStack() as stack:
        stack.enter_context(
            patch.object(writes.WriteService, "read_back_delays", delays)
        )
        for target, value in (
            (f"{PACKAGE}.coordinator.ICOM_READ_BACK_DELAYS", (0.0,) * 4),
            (f"{PACKAGE}.wallbox_control.READ_BACK_DELAYS", (0.0,) * 10),
        ):
            stack.enter_context(patch(target, value))
        yield


@asynccontextmanager
async def running(
    hass: HomeAssistant,
    cloud: RrcCloud,
    gateway: Gateway,
    clock: Clock | None = None,
    *,
    local: bool = False,
) -> AsyncIterator[Any]:
    """The managed entry of the golden master set up against ``cloud`` until
    the block ends: one entry per Home Assistant, set up again for each
    block (Home Assistant keeps its registry entries in between). ``local``:
    with the local readings of the K40 capture, as the golden plant
    ``k40_cloud_local``."""
    from tests import test_x40_golden as golden

    entry = next(iter(hass.config_entries.async_entries(DOMAIN)), None)
    entry = entry or golden.managed_entry(hass, gateway)
    with ExitStack() as stack:
        stack.enter_context(cloud_patches(cloud, clock or Clock(), gateway))
        stack.enter_context(quick_read_back())
        if local:
            stack.enter_context(golden.local_readings())
        assert await hass.config_entries.async_setup(entry.entry_id)
        try:
            await wait_for_sources(hass, entry, 1)
            await hass.async_block_till_done()
            yield entry
        finally:
            assert await hass.config_entries.async_unload(entry.entry_id)
            await hass.async_block_till_done()


def finite(value: Any) -> bool:
    """A value JSON holds without NaN or infinity."""
    try:
        json.dumps(value, allow_nan=False, default=str)
    except ValueError:
        return False
    return True
