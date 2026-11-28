"""Chaos: the dialogs of the integration with random and broken input.

The options dialog of running plants of the golden master, the setup dialog
of a new entry, the reconfiguration of an entry and the renewal of its
sign-in are walked step by step
with random choices and random input: values the form offers, values near
and beyond its limits, wrong types, empty, long and odd texts, missing and
extra fields. Every step either goes on or shows a message one can read in
every language (each error, each end of a dialog, each page and menu entry
has its text in all 19 languages, with every value its text names); no step
ends in an unexpected error or a traceback in the log; and a step that
refuses its input sends nothing and saves nothing. No request leaves Home
Assistant: every connection is refused, as on a network without the device.
"""

from __future__ import annotations

import asyncio
import re
import socket
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, time
from typing import Any
from unittest.mock import patch

import aiohttp
import pytest
from homeassistant import data_entry_flow
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import selector
from hypothesis import HealthCheck, Phase, given, settings
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.ha_schema import validation as vol
from tests import test_x40_golden as golden
from tests.helpers.chaos_external import captured_logs, tracebacks
from tests.helpers.chaos_inputs import (
    OUTCOME,
    finite,
    junk,
    missing_text,
    numbers,
    running,
    running_wallbox,
    texts,
    translation_files,
)
from tests.test_numbered_entity_ids import _forget

pytestmark = [pytest.mark.chaos, pytest.mark.usefixtures("enable_custom_integrations")]

LONG_RUN = settings.default.max_examples > 100
# One example sets up a plant and walks its dialog: a few in the normal run,
# fifty per plant in the long run (2000 // 40).
EXAMPLES = max(3, settings.default.max_examples // 40)
STEPS = 30 if LONG_RUN else 14
SETTINGS = settings(
    max_examples=EXAMPLES,
    # Each example sets up its entry and removes it again.
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
    # An example takes seconds: a found problem is reported as it was found
    # (each step names its input), not shrunk for minutes.
    phases=(Phase.explicit, Phase.reuse, Phase.generate),
)
OPTION_PLANTS = (
    tuple(name for name, plant in golden.PLANTS.items() if plant.kind == "pointt")
    if LONG_RUN
    else (
        "connectkey_programs_ab",
        "holidays_legacy",
        "icom_gateway",
        "k40_cloud",
        "pointt_air_conditioner",
        "rrc_ct200",
    )
)
_INDEX = st.integers(0, 2**16)
_PLACEHOLDER = re.compile(r"(?<!{){([a-z_0-9]+)}(?!})")


@contextmanager
def no_network() -> Iterator[None]:
    """Every connection of Home Assistant is refused, as on a network
    without the device or the cloud."""

    async def refused(*_args: Any, **_kwargs: Any) -> Any:
        raise aiohttp.ClientOSError(111, "Connection refused")

    async def connect(*_args: Any, **_kwargs: Any) -> Any:
        raise ConnectionRefusedError(111, "Connection refused")

    async def unknown(*_args: Any, **_kwargs: Any) -> Any:
        raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")

    with (
        patch.object(aiohttp.BaseConnector, "connect", refused),
        patch.object(asyncio.BaseEventLoop, "create_connection", connect),
        patch.object(asyncio.BaseEventLoop, "getaddrinfo", unknown),
    ):
        yield


# --- input for a form -------------------------------------------------------------


def _choices(validator: Any) -> list[Any] | None:
    """The values a validator offers, if it names them."""
    if isinstance(validator, selector.SelectSelector):
        return [
            option["value"] if isinstance(option, dict) else option
            for option in validator.config.get("options", ())
        ]
    container = getattr(validator, "container", None)
    if container is not None and type(validator).__name__ == "In":
        return list(container)
    return None


def _plausible(draw: st.DrawFn, validator: Any) -> Any:
    """A value of the kind the field takes, often one it offers."""
    index = draw(_INDEX)
    share = draw(st.floats(-0.1, 1.1))
    flag = draw(st.booleans())
    other = draw(texts)
    choices = _choices(validator)
    if choices is not None:
        if not choices:
            return other
        value = choices[index % len(choices)]
        if isinstance(validator, selector.SelectSelector) and validator.config.get(
            "multiple"
        ):
            return [value] if flag else choices[: index % (len(choices) + 1)]
        return value
    if isinstance(validator, selector.NumberSelector):
        low = validator.config.get("min", -100)
        high = validator.config.get("max", 100)
        step = validator.config.get("step", 1)
        value = low + share * (high - low)
        if isinstance(step, int | float) and step > 0 and flag:
            value = low + round((value - low) / step) * step
        return value
    if isinstance(validator, selector.BooleanSelector):
        return flag
    if isinstance(validator, selector.DateSelector):
        # A day within a year or so of the day the tests are set to.
        day = date(2026, 11, 20).toordinal() + index % 900 - 300
        return date.fromordinal(day).isoformat()
    if isinstance(validator, selector.TimeSelector):
        return time(index % 24, (index // 24) % 60).isoformat()
    if isinstance(validator, selector.ObjectSelector):
        return _object_value(draw, validator, index, flag)
    if isinstance(validator, selector.TextSelector):
        return other
    if validator in (bool,) or getattr(validator, "__name__", "") == "boolean":
        return flag
    if validator in (int, float) or type(validator).__name__ in ("Coerce", "Range"):
        return draw(numbers)
    inner = getattr(validator, "validators", None)
    if inner:
        return _plausible(draw, inner[index % len(inner)])
    return other


def _object_value(draw: st.DrawFn, validator: Any, index: int, flag: bool) -> Any:
    """The draft of the controls dialog: changes of offered controls."""
    rows = getattr(validator, "rows", None)
    if not isinstance(rows, list) or not rows:
        return draw(junk)
    changes: dict[str, Any] = {}
    for _ in range(draw(st.integers(0, 3))):
        row = rows[draw(_INDEX) % len(rows)]
        options = [item.get("value") for item in row.get("options") or ()]
        low, high = row.get("minimum"), row.get("maximum")
        pick = draw(_INDEX)
        share = draw(st.floats(-0.2, 1.2))
        other = draw(scalar_junk)
        if options and flag:
            value = options[pick % len(options)]
        elif isinstance(low, int | float) and isinstance(high, int | float):
            value = low + share * (high - low)
        else:
            value = other
        changes[str(row.get("key"))] = value
    action = draw(st.sampled_from(["apply", "apply", "refresh", "other"]))
    return {"changes": changes, "action": action, "active": "system"}


scalar_junk = st.one_of(st.none(), st.booleans(), numbers, texts)


def _fields(schema: Any) -> list[tuple[str, bool, Any]]:
    """The fields of a form: name, required, validator."""
    found = []
    for key, validator in getattr(schema, "schema", {}).items():
        name = getattr(key, "schema", key)
        if not isinstance(name, str):
            continue
        required = type(key).__name__ == "Required"
        found.append((name, required, validator))
    return found


@st.composite
def form_input(draw: st.DrawFn, schema: Any) -> dict[str, Any]:
    """Input for a form: as offered, with one field wrong, all wrong, or
    nothing; required fields left out now and then; an extra field."""
    mode = draw(st.sampled_from(["offered", "offered", "one", "all", "empty"]))
    fields = _fields(schema) if schema is not None else []
    wrong = draw(_INDEX) % len(fields) if fields else -1
    data: dict[str, Any] = {}
    for position, (name, required, validator) in enumerate(fields):
        keep = draw(st.integers(0, 9))
        good = _plausible(draw, validator)
        bad = draw(junk)
        if mode == "empty" or (keep == 0 and required) or (keep == 1 and not required):
            continue
        data[name] = (
            bad if mode == "all" or (position == wrong and mode == "one") else good
        )
    if draw(st.integers(0, 9)) == 0:
        data[draw(texts)] = draw(junk)
    return data


# --- the checks of one step -----------------------------------------------------


def _texts(*keys: str) -> dict[str, str]:
    """The text at this place in each language that has one."""
    found = {}
    for language, document in translation_files().items():
        node: Any = document
        for key in keys:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, str):
            found[language] = node
    return found


def _named(*keys: str, given: set[str]) -> list[str]:
    """The values a text names that the step does not give."""
    return [
        f"{language} {'.'.join(keys)} names {sorted(missing)}"
        for language, text in _texts(*keys).items()
        if (missing := set(_PLACEHOLDER.findall(text)) - given)
    ]


def _look(result: Any, section: str) -> list[str]:
    """What a step shows that is not readable in every language."""
    problems: list[str] = []
    kind = result["type"]
    given = set(result.get("description_placeholders") or {})
    if kind in (FlowResultType.FORM, FlowResultType.MENU):
        step = result["step_id"]
        if missing := [
            language
            for language, document in translation_files().items()
            if not isinstance(document.get(section, {}).get("step", {}).get(step), dict)
        ]:
            problems.append(f"step {step}: no texts in {missing}")
        for part in ("title", "description"):
            problems += _named(section, "step", step, part, given=given)
        for key in (result.get("errors") or {}).values():
            if missing := missing_text(section, "error", key):
                problems.append(f"error {key} of {step}: no text in {missing}")
            problems += _named(section, "error", key, given=given)
        if kind is FlowResultType.MENU:
            # A list of steps, or steps with their labels: the steps either way.
            for option in result["menu_options"]:
                if missing := missing_text(
                    section, "step", step, "menu_options", option
                ):
                    problems.append(f"menu {step}.{option}: no text in {missing}")
    elif kind is FlowResultType.ABORT:
        reason = result["reason"]
        if missing := missing_text(section, "abort", reason):
            problems.append(f"end {reason}: no text in {missing}")
        problems += _named(section, "abort", reason, given=given)
    return problems


class Walk:
    """A walk through one dialog with the problems it found."""

    def __init__(
        self, hass: HomeAssistant, manager: Any, section: str, start: Any, cloud: Any
    ) -> None:
        self.hass = hass
        self.manager = manager
        self.section = section
        self.start = start
        self.cloud = cloud
        self.problems: list[str] = []
        self.path: list[str] = []

    def _saved(self) -> Any:
        return [
            (dict(entry.data), dict(entry.options))
            for entry in self.hass.config_entries.async_entries(DOMAIN)
        ]

    def _writes(self) -> int:
        return len(self.cloud.writes) if self.cloud is not None else 0

    async def _guarded(self, call: Any) -> Any:
        try:
            async with asyncio.timeout(30):
                return await call
        except TimeoutError:
            self.problems.append(f"{self.path[-3:]}: no answer within 30 s")
            return None

    async def configure(self, flow_id: str, user_input: Any) -> Any:
        """One submitted step; None when its input was refused by the form."""
        saved, writes = self._saved(), self._writes()
        try:
            result = await self._guarded(
                self.manager.async_configure(flow_id, user_input)
            )
        except data_entry_flow.InvalidData, vol.Invalid:
            result = None
            refused = True
        except data_entry_flow.UnknownFlow:
            return None
        except Exception as err:
            self.problems.append(
                f"{self.path[-3:]} {user_input!r}: {type(err).__name__}: {err}"
            )
            return None
        else:
            refused = (
                result is not None
                and result["type"] is FlowResultType.FORM
                and bool(result.get("errors"))
            )
        await self.hass.async_block_till_done()
        errors = (result.get("errors") or {}) if result is not None else {}
        if refused and not any(OUTCOME.fullmatch(key) for key in errors.values()):
            if self._writes() != writes:
                self.problems.append(
                    f"{self.path[-3:]} {user_input!r}: refused ({errors or 'form'}) "
                    f"but sent "
                    f"{self.cloud.writes[writes:]}"
                )
            if self._saved() != saved:
                self.problems.append(
                    f"{self.path[-3:]} {user_input!r}: refused but saved"
                )
        if self.cloud is not None:
            self.problems.extend(
                f"sent no number: {item}"
                for item in self.cloud.writes[writes:]
                if not finite(item[2])
            )
        return result

    async def run(self, data: st.DataObject, steps: int) -> None:
        result = await self._guarded(self.start())
        for _ in range(steps):
            if result is None or result["type"] in (
                FlowResultType.ABORT,
                FlowResultType.CREATE_ENTRY,
                FlowResultType.EXTERNAL_STEP,
            ):
                if (
                    result is not None
                    and result["type"] is FlowResultType.EXTERNAL_STEP
                ):
                    self.manager.async_abort(result["flow_id"])
                result = await self._guarded(self.start())
                if result is None:
                    return
            self.path.append(str(result.get("step_id", result["type"])))
            self.problems += [
                f"{self.path[-1]}: {p}" for p in _look(result, self.section)
            ]
            flow_id = result["flow_id"]
            if result["type"] is FlowResultType.SHOW_PROGRESS:
                await self.hass.async_block_till_done()
                user_input: Any = None
            elif result["type"] is FlowResultType.MENU:
                options = list(result["menu_options"])
                user_input = {"next_step_id": options[data.draw(_INDEX) % len(options)]}
            else:
                schema = result.get("data_schema")
                # A page without fields (a result, a confirmation) mostly goes
                # on; now and then it gets input it does not take.
                plain = not _fields(schema) and data.draw(st.integers(0, 4)) > 0
                user_input = {} if plain else data.draw(form_input(schema))
            following = await self.configure(flow_id, user_input)
            if following is not None:
                result = following
        if result is not None and result["type"] not in (
            FlowResultType.ABORT,
            FlowResultType.CREATE_ENTRY,
        ):
            self.manager.async_abort(result["flow_id"])


@pytest.mark.parametrize("name", OPTION_PLANTS)
@SETTINGS
@given(data=st.data())
async def test_the_options_dialog_with_random_input(
    hass: HomeAssistant, name: str, data: st.DataObject
) -> None:
    plant = golden.PLANTS[name]
    cloud = plant.build()
    # Each example on a new entry, so that a change one example saved does
    # not change the dialog of the next one.
    await _forget(hass)
    with captured_logs() as records, no_network():
        async with running(hass, cloud, plant.gateway) as entry:
            walk = Walk(
                hass,
                hass.config_entries.options,
                "options",
                lambda: hass.config_entries.options.async_init(entry.entry_id),
                cloud,
            )
            await walk.run(data, STEPS)
    assert walk.problems + tracebacks(records) == []


@pytest.mark.parametrize("name", ["wallbox_cp0", "wallbox_cp0_control"])
@SETTINGS
@given(data=st.data())
async def test_the_options_dialog_of_a_wallbox_with_random_input(
    hass: HomeAssistant, name: str, data: st.DataObject
) -> None:
    await _forget(hass)
    with captured_logs() as records, no_network():
        async with running_wallbox(hass, name) as (entry, cloud):
            walk = Walk(
                hass,
                hass.config_entries.options,
                "options",
                lambda: hass.config_entries.options.async_init(entry.entry_id),
                cloud,
            )
            await walk.run(data, STEPS)
    assert walk.problems + tracebacks(records) == []


@SETTINGS
@given(data=st.data())
async def test_the_setup_dialog_with_random_input(
    hass: HomeAssistant, data: st.DataObject
) -> None:
    with captured_logs() as records, no_network():
        walk = Walk(
            hass,
            hass.config_entries.flow,
            "config",
            lambda: hass.config_entries.flow.async_init(
                DOMAIN, context={"source": "user"}
            ),
            None,
        )
        await walk.run(data, STEPS)
    assert walk.problems + tracebacks(records) == []


@SETTINGS
@given(data=st.data())
async def test_the_reconfiguration_with_random_input(
    hass: HomeAssistant, data: st.DataObject
) -> None:
    plant = golden.PLANTS["k40_cloud"]
    cloud = plant.build()
    await _forget(hass)
    with captured_logs() as records, no_network():
        async with running(hass, cloud, plant.gateway) as entry:
            walk = Walk(
                hass,
                hass.config_entries.flow,
                "config",
                lambda: hass.config_entries.flow.async_init(
                    DOMAIN,
                    context={"source": "reconfigure", "entry_id": entry.entry_id},
                ),
                cloud,
            )
            await walk.run(data, STEPS)
    assert walk.problems + tracebacks(records) == []


@SETTINGS
@given(data=st.data())
async def test_the_sign_in_renewal_with_random_input(
    hass: HomeAssistant, data: st.DataObject
) -> None:
    plant = golden.PLANTS["k40_cloud"]
    cloud = plant.build()
    await _forget(hass)
    with captured_logs() as records, no_network():
        async with running(hass, cloud, plant.gateway) as entry:
            walk = Walk(
                hass,
                hass.config_entries.flow,
                "config",
                lambda: hass.config_entries.flow.async_init(
                    DOMAIN,
                    context={"source": "reauth", "entry_id": entry.entry_id},
                    data=dict(entry.data),
                ),
                cloud,
            )
            await walk.run(data, STEPS)
    assert walk.problems + tracebacks(records) == []
