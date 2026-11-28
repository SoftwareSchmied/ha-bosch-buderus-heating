"""Chaos: names and entity IDs of random plants in every language.

A plant of the golden master is changed at random before a new
installation: resources left out, heating circuits, hot water circuits and
holiday slots added (copies of the first one) or removed, names of circuits
and rooms set as on the controller, in one of the 19 languages. Then:

- no entity gets an entity ID with Home Assistant's number ("_2", "_3" ...),
  but the cases ``tests/test_numbered_entity_ids.py`` names;
- no two active entities of one device have the same name, but the cases
  ``tests/test_entity_names_per_device.py`` names;
- no unique ID is given twice (Home Assistant would log and leave out the
  second entity), and a restart keeps every unique ID, entity ID, name and
  activation as they are.

The names of circuits and rooms come from a list of distinct names: two
circuits with the same name on the controller (or names Home Assistant
turns into the same entity ID) are a named case of their own.
"""

from __future__ import annotations

import base64
import random
import re
from dataclasses import replace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from hypothesis import HealthCheck, Phase, given, settings
from hypothesis import strategies as st

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.name_translations import LANGUAGES
from custom_components.bosch_buderus_heating.pointt import Resource
from tests import test_entity_names_per_device as names
from tests import test_numbered_entity_ids as numbered
from tests import test_x40_golden as golden
from tests.helpers.chaos_external import captured_logs, tracebacks
from tests.helpers.chaos_inputs import running
from tests.helpers.rrc_cloud import RrcCloud, with_containers

pytestmark = [pytest.mark.chaos, pytest.mark.usefixtures("enable_custom_integrations")]

LONG_RUN = settings.default.max_examples > 100
# One example installs a plant twice: a few in the normal run, 25 for each
# of the plants in the long run (2000 // 80).
EXAMPLES = max(3, settings.default.max_examples // 80)
BASES = (
    tuple(
        name
        for name, plant in golden.PLANTS.items()
        if plant.kind == "pointt" and plant.options in ({}, {"local": True})
    )
    if LONG_RUN
    else (
        "connectkey_programs_ab",
        "holidays_legacy",
        "icom_gateway",
        "k40_cloud",
        "rrc_ct200",
    )
)
# Names of circuits and rooms as one sets them on a controller, each with
# an entity ID of its own (no two give the same one).
NAMES = (
    "Kitchen",
    "Ground floor",
    "Ob\u00fdva\u010dka",
    "K\u00fape\u013e\u0148a",
    "\u03a0\u03b1\u03b9\u03b4\u03b9\u03ba\u03cc",
    "\u5b50\u4f9b\u90e8\u5c4b",
    "Floor 2",
    "B\u00fcro",
    "Atelier",
    "Dachgeschoss",
    "Living room",
    "Garage",
    "Sauna",
    "Workshop",
)
# The families of numbered parts a plant may have several of: the root,
# the part's name and how many at most (copies of the first one, which
# stays).
FAMILIES = (
    ("/heatingCircuits", "hc", 4),
    ("/dhwCircuits", "dhw", 2),
    ("/system/holidayModes", "hm", 8),
)
KEPT = ("/gateway/", "/system/info", "/system/bus", "/zones/list", "/devices/list")
SETTINGS = settings(
    max_examples=EXAMPLES,
    # Each example installs its plant anew on the same Home Assistant.
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
    # An example takes seconds: a problem is reported as found.
    phases=(Phase.explicit, Phase.reuse, Phase.generate),
)


def _parts(tree: dict[str, Resource], root: str, prefix: str) -> set[int]:
    pattern = re.compile(rf"{re.escape(root)}/{prefix}([0-9]+)(?:/|$)")
    return {int(match[1]) for path in tree if (match := pattern.match(path))}


def _copy(
    tree: dict[str, Resource], root: str, prefix: str, source: int, to: int
) -> dict[str, Resource]:
    """The resources of one part copied to another number."""
    head, new = f"{root}/{prefix}{source}", f"{root}/{prefix}{to}"
    return {
        new + path[len(head) :]: replace(resource, path=new + path[len(head) :])
        for path, resource in tree.items()
        if path == head or path.startswith(head + "/")
    }


def _named(resource: Resource, name: str) -> Resource:
    """A name as the controller sends it (a room of a room controller in
    Base64)."""
    value = name
    if resource.path.startswith("/zones/"):
        value = base64.b64encode(name.encode()).decode("ascii")
    return replace(resource, value=value, has_value=True)


@st.composite
def plants(draw: st.DrawFn, base: str) -> tuple[dict[str, Resource], str]:
    """A plant changed at random from ``base`` and a language."""
    built = golden.PLANTS[base].build()
    tree: dict[str, Resource] = {
        path: resource
        for path, resource in built.tree.items()
        if resource.metadata.resource_type != "refEnum"
    }
    chance = random.Random(draw(st.integers(0, 2**32)))
    share = draw(st.sampled_from([1.0, 1.0, 0.9, 0.6, 0.3]))
    # What tells the gateway and its system and lists its parts stays, as on
    # every real gateway; any reading below may be missing.
    tree = {
        path: item
        for path, item in tree.items()
        if path.startswith(KEPT) or chance.random() < share
    } or tree
    for root, prefix, most in FAMILIES:
        present = sorted(_parts(tree, root, prefix))
        count = draw(st.integers(0, most))
        if not present:
            continue
        for number in present[1:]:
            if number > count:
                tree = {
                    path: item
                    for path, item in tree.items()
                    if not re.match(rf"{re.escape(root)}/{prefix}{number}(?:/|$)", path)
                }
        for number in range(1, count + 1):
            if number not in present:
                tree.update(_copy(tree, root, prefix, present[0], number))
    shuffled = list(NAMES)
    chance.shuffle(shuffled)
    named = sorted(
        path
        for path in tree
        if re.fullmatch(r"/(heatingCircuits|dhwCircuits|zones)/[a-z]+[0-9]+/name", path)
    )
    for path, name in zip(named, shuffled, strict=False):
        # A copied part gets a name of its own; a part of the plant keeps
        # its name now and then.
        if path not in built.tree or draw(st.booleans()):
            tree[path] = _named(tree[path], name)
    language = draw(st.sampled_from(LANGUAGES))
    return with_containers(tree), language


def _registry(hass: HomeAssistant) -> dict[str, tuple[Any, ...]]:
    return {
        f"{item.domain} {item.unique_id}": (
            item.entity_id,
            item.original_name,
            item.disabled_by,
            item.device_id,
        )
        for item in er.async_get(hass).entities.values()
        if item.platform == DOMAIN
    }


async def _install(hass: HomeAssistant, base: str, tree: dict[str, Resource]) -> None:
    plant = golden.PLANTS[base]
    built = plant.build()
    # A reading left out is one the gateway does not have (HTTP 404), not a
    # failing one: this test is about names, not outages.
    cloud = RrcCloud(tree, forbidden=set(built.forbidden), missing_as_500=False)
    async with running(hass, cloud, plant.gateway, local="local" in plant.options):
        pass


@pytest.mark.parametrize("base", BASES)
@SETTINGS
@given(data=st.data())
async def test_random_plants_give_their_own_entity_ids_and_names(
    hass: HomeAssistant, base: str, data: st.DataObject
) -> None:
    tree, language = data.draw(plants(base), label="plant")
    await numbered._forget(hass)
    hass.config.language = language
    problems: list[str] = []
    with captured_logs() as records:
        with numbered.recorded() as found:
            await _install(hass, base, tree)
        first = _registry(hass)
        given_ids = {entity_id: key for key, (entity_id, *_rest) in first.items()}
        for entity_id, wanted in found:
            key = given_ids.get(entity_id, "? ?")
            if not numbered.allowed(base, language, key.split(" ", 1)[1]):
                problems.append(f"{language}: {entity_id} ({wanted} taken)")
        for group in names.same_names(hass):
            others = [
                entity_id
                for entity_id, unique_id, _name in group
                if not names.allowed(base, language, unique_id)
            ]
            if len(others) > 1:
                problems.append(f"{language}: one name {group[0][2]!r} {others}")
        # A restart: the same plant once more.
        with numbered.recorded() as again:
            await _install(hass, base, tree)
        if (second := _registry(hass)) != first:
            changed = sorted(
                key
                for key in first.keys() | second.keys()
                if first.get(key) != second.get(key)
            )
            problems.append(f"{language}: the restart changed {changed[:10]}")
        problems.extend(f"{language}: after the restart {item}" for item in again)
    problems += [
        f"{language}: {record.getMessage()}"
        for record in records
        if "does not generate unique IDs" in record.getMessage()
    ]
    problems += tracebacks(records)
    assert problems == []
