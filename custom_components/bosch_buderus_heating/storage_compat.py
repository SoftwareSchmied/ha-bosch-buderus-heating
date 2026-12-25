"""The one place that knows what the released versions read (plan 3.18).

0.9.5 and 0.9.6-beta.1 read the configuration entry of this version and
three of its side files: the entity inventory, the discovery inventory and
the shown counters. Every write of these goes through a projection here, so
that a later version can store more without an older version refusing the
entry or discarding a whole file:

- ``project_entry``: the entry, in every save of ``ConfigurationManagement``
  (the read order of existing bindings, the mark ``local_plant`` and the
  minor version after K06);
- ``project_inventory`` and ``project_inventory_record``: the entity
  inventory and each of its records;
- ``project_counter_row``: one row of the shown counters;
- ``project_description``: one stored description of the discovery
  inventory.

``RULES`` names every rule with the released versions that need it. When
none of them is a version one can go back to (plan 9.4), the rule and its
projection are removed.

For everything this version stores the projections give what it stored
before this module existed (tests/test_storage_compat.py), with one
exception the released versions need: a record of the entity inventory of a
platform 0.9.5 does not have (the date entity of 0.9.6) is stored in
``later_entities`` beside the records, because 0.9.5 reads only
``entities`` and discards the whole inventory for one record it cannot
read. 0.9.5 rewrites the file without that field; its registry entry
stays, and the record comes back under the same entity ID when the entity
is set up again after the upgrade. An inventory 0.9.6-beta.1 wrote with a
date record in ``entities`` (a hybrid plant) is therefore not written as
it was stored: the first save moves that record to ``later_entities`` and
keeps every other record as it was. The comparison with the recorded
formats covers the content of the files, not the order of their keys; the
order of the records is kept.

Not solvable here: 0.9.5 removes the entity of the Wi-Fi IPv4 address of
0.9.6 from the entity registry, because for 0.9.5 that path is private (a
"never entity" path in its own code). An upgrade creates it again; only a
note before going back can tell the user.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final, cast

from .access_types import access_type, adapter_type, inventory_family, is_heating_cloud
from .configuration import ConfigurationSnapshot
from .storage_shape import JsonObject, JsonValue

# K06: the minor version the setup flow advertises (config_flow MINOR_VERSION)
# and the highest one this version knows. An entry is raised above the
# advertised one only by content that needs it (a kind of access with a
# higher ``min_minor`` or a binding role); 0.9.5 and 0.9.6-beta.1 warn at
# every start for an entry above 2.
ADVERTISED_MINOR: Final = 2
KNOWN_MAX_MINOR: Final = 3
# The optional role of a binding (options.bindings), content of minor 3.
BINDING_ROLE: Final = "role"
# The released versions one can go back to.
RELEASED: Final = ("0.9.5", "0.9.6-beta.1")
# The entity inventory as 0.9.5 and 0.9.6-beta.1 read it: exactly these
# fields, these adapters and the platforms of 0.9.5 (0.9.6-beta.1 added
# "date"). Records beyond it are stored in LATER_ENTITIES.
INVENTORY_FIELDS: Final = frozenset(
    {
        "platform",
        "unique_id",
        "target_id",
        "binding_id",
        "adapter",
        "semantic_key",
        "resource_path",
    }
)
INVENTORY_ADAPTERS: Final = frozenset({"pointt", "bacon", "k40_local"})
INVENTORY_PLATFORMS: Final = frozenset(
    {
        "binary_sensor",
        "button",
        "calendar",
        "climate",
        "event",
        "fan",
        "humidifier",
        "number",
        "select",
        "sensor",
        "switch",
        "text",
        "time",
        "update",
        "water_heater",
    }
)
LATER_ENTITIES: Final = "later_entities"
# The sources of a shown counter the released versions read; a row with
# another source is skipped there.
COUNTER_SOURCES: Final = frozenset({"local", "cloud"})
COUNTER_FIELDS: Final = frozenset({"source", "values", "confirmed", "since"})


@dataclass(frozen=True, slots=True)
class CompatRule:
    """One rule of the way back: what is stored how, and for which versions."""

    name: str
    # The stored file: "entry", "inventory", "counters" or "descriptions".
    stored: str
    # The released versions that need the rule; it ends with the last one.
    needed_by: tuple[str, ...]
    why: str


RULES: Final = (
    CompatRule(
        "entry_minor_version",
        "entry",
        RELEASED,
        "an entry stays on the advertised minor version unless its content "
        "needs more (K06); older versions warn at every start above it",
    ),
    CompatRule(
        "entry_read_order",
        "entry",
        RELEASED,
        "the read order names only existing bindings; older versions refuse "
        "the entry otherwise",
    ),
    CompatRule(
        "entry_local_plant",
        "entry",
        RELEASED,
        "a plant whose cloud access was removed while it was switched on keeps "
        "its local readings shown (local_plant); older versions show it "
        "without values otherwise",
    ),
    CompatRule(
        "inventory_record_shape",
        "inventory",
        RELEASED,
        "a record keeps exactly the known fields and the adapter of its "
        "family; older versions discard the whole inventory otherwise",
    ),
    CompatRule(
        "inventory_later_platforms",
        "inventory",
        ("0.9.5",),
        "a record of a platform 0.9.5 does not have (date) is stored in "
        "later_entities, which 0.9.5 ignores; the first save moves such a "
        "record of an inventory 0.9.6-beta.1 wrote out of entities",
    ),
    CompatRule(
        "counter_source",
        "counters",
        RELEASED,
        "a row this version writes has a source the older versions know "
        "(local, cloud); unknown fields of a stored row and rows of another "
        "source stay as they were stored",
    ),
    CompatRule(
        "description_fields",
        "descriptions",
        RELEASED,
        "a description keeps the fields the older versions read, as this "
        "version writes them",
    ),
)


def required_minor(data: JsonObject, options: JsonObject) -> int | None:
    """The minor version the stored content needs above the advertised one.

    None when nothing needs more than ``ADVERTISED_MINOR``: such an entry
    keeps the minor version it has (OA-M-16). A kind of access this
    version does not know adds nothing.
    """
    needed = [0]
    connections = data.get("connections")
    if isinstance(connections, dict):
        for raw in connections.values():
            kind = raw.get("kind") if isinstance(raw, dict) else None
            access = access_type(kind) if isinstance(kind, str) else None
            if access is not None:
                needed.append(access.min_minor)
    bindings = options.get("bindings")
    if isinstance(bindings, dict) and any(
        isinstance(option, dict) and BINDING_ROLE in option
        for option in bindings.values()
    ):
        needed.append(KNOWN_MAX_MINOR)
    top = max(needed)
    return top if top > ADVERTISED_MINOR else None


def _local_adapter(adapter: object) -> bool:
    found = adapter_type(adapter) if isinstance(adapter, str) else None
    access = access_type(found[0]) if found is not None else None
    return access is not None and access.role_in_plant == "local"


def _keep_read_order(data: JsonObject, options: JsonObject) -> None:
    """A read order names only bindings that still exist."""
    bindings, targets = data.get("bindings"), options.get("targets")
    if not isinstance(bindings, dict) or not isinstance(targets, dict):
        return
    for target in targets.values():
        if not isinstance(target, dict):
            continue
        order = target.get("read_order")
        if isinstance(order, list) and any(key not in bindings for key in order):
            target["read_order"] = [key for key in order if key in bindings]


def _mark_local_plants(
    before: ConfigurationSnapshot, data: JsonObject, options: JsonObject
) -> None:
    """R1 (P49b): a plant keeps showing its local readings (``local_plant``)
    when the cloud access of a switched-on cloud binding was removed and the
    plant has a local access. The mark is only ever set here, never removed."""
    connections, bindings = data.get("connections"), data.get("bindings")
    targets = options.get("targets")
    if not (
        isinstance(connections, dict)
        and isinstance(bindings, dict)
        and isinstance(targets, dict)
    ):
        return
    removed = set(before.connections) - set(connections)
    if not removed:
        return
    local = {
        binding.get("target_id")
        for binding in bindings.values()
        if isinstance(binding, dict) and _local_adapter(binding.get("adapter"))
    }
    switched_on = cast(JsonObject, before.to_options()["bindings"])
    for key, binding in before.bindings.items():
        option = switched_on.get(key)
        target = targets.get(binding.target_id)
        if (
            binding.connection_id in removed
            and is_heating_cloud(binding.adapter)
            and isinstance(option, dict)
            and option.get("enabled") is True
            and binding.target_id in local
            and isinstance(target, dict)
        ):
            target["local_plant"] = True


def project_entry(
    before: ConfigurationSnapshot,
    data: JsonObject,
    options: JsonObject,
    minor_version: int,
) -> tuple[JsonObject, JsonObject, int]:
    """The entry as it is stored, from the change a save was asked for.

    Changes ``data`` and ``options`` in place and returns them with the
    minor version to store: the requested one, raised by content that
    needs more (K06), never lowered. The caller checks the result.
    """
    _keep_read_order(data, options)
    _mark_local_plants(before, data, options)
    needed = required_minor(data, options)
    return (
        data,
        options,
        minor_version if needed is None else max(minor_version, needed),
    )


def project_inventory_record(record: JsonObject) -> tuple[JsonObject, bool]:
    """One record as it is stored, and whether the released versions read it.

    The adapter is stored as its family (the same name for every adapter
    this version has). A record of another field set, adapter or platform
    stays as it is and belongs in ``LATER_ENTITIES``.
    """
    adapter = record.get("adapter")
    family = inventory_family(adapter) if isinstance(adapter, str) else None
    stored = (
        record if family is None or family == adapter else {**record, "adapter": family}
    )
    readable = (
        stored.keys() == INVENTORY_FIELDS
        and stored.get("platform") in INVENTORY_PLATFORMS
        and stored.get("adapter") in INVENTORY_ADAPTERS
    )
    return stored, readable


def project_inventory(
    owner_id: str, records: Iterable[JsonObject], kept: Iterable[JsonValue] = ()
) -> JsonObject:
    """The entity inventory as it is stored.

    ``kept``: records of ``LATER_ENTITIES`` this version does not use
    (written by a later version); they stay as they were. The field is only
    written when it has records, so today's files stay as they were.
    """
    entities: list[JsonValue] = []
    later: list[JsonValue] = []
    for record in records:
        stored, readable = project_inventory_record(record)
        (entities if readable else later).append(stored)
    later.extend(kept)
    data: JsonObject = {"owner_id": owner_id, "entities": entities}
    if later:
        data[LATER_ENTITIES] = later
    return data


def project_counter_row(row: JsonObject, kept: Mapping[str, JsonValue]) -> JsonObject:
    """One row of the shown counters as it is stored.

    ``row`` holds what this version knows (``COUNTER_FIELDS``, a source
    out of ``COUNTER_SOURCES``); ``kept`` the fields of the stored row this
    version does not know, written back beside them unchanged.
    """
    if not kept:
        return row
    return {
        **{key: value for key, value in kept.items() if key not in COUNTER_FIELDS},
        **row,
    }


def project_description(description: JsonObject) -> JsonObject:
    """One stored description of the discovery inventory as it is stored:
    the fields the released versions read, as this version writes them."""
    return description
