"""Which heat generators a gateway reports, by role, from its module list.

The cloud's ``/system/info`` and the local ``/system/basicInfo`` list the
modules of a system. Of a module the product name and the hardware type are
read, and with them its type number (``Id``) and place (``Tok``). Serial
numbers and versions are never read, kept or shown here, and the type number
and place are not part of what a restart keeps.

A module with a product name is a heat generator module (heat source, boiler,
outdoor unit, hybrid manager or other). Rows without a product name (the
gateway, the user interface) never count. The meaning of a module comes from
the versioned data table ``heat_generator_models.json`` only: a role from its
hardware type or product name, and family, construction, power and brand
family where an entry proves them. Product names and hardware types are
compared word by word (``name_match``): spaces, dots, hyphens,
underscores, case and word order do not matter, but every word must be
there. Without such a role, the component table
(``system_components``) may give one for the type number at its place, but
only from an entry whose basis is not a name. Nothing is guessed from parts
of a name; without an entry a value stays ``None``. A new model needs a new
table entry and a test, never new code.

Pure logic without Home Assistant imports.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Final
from urllib.parse import urlsplit

from .name_match import module_key, same_name, tokens

TABLE_PATH: Final = Path(__file__).with_name("heat_generator_models.json")
TABLE_SCHEMA: Final = 1

_LOGGER = logging.getLogger(__name__)

# The roles in their fixed order: the first module of the sorted list is the
# main heat generator (a heat source before a boiler before the rest). No
# entry of the model table gives the role boiler yet, and the component table
# has none: until a boiler module is observed or documented, a boiler module
# gets the role its type number has at its place, or other (X107).
ROLES: Final = ("heat_source", "boiler", "outdoor_unit", "hybrid_manager", "other")
OTHER: Final = "other"
SOURCES: Final = ("cloud", "local")

# Bounds: rows read from one answer, modules shown, text lengths.
MAX_ROWS: Final = 64
MAX_GENERATORS: Final = 16
MAX_NAME_LENGTH: Final = 255
MAX_HARDWARE_LENGTH: Final = 64
_MAX_FAMILY_LENGTH: Final = 64
_MAX_POWER_KW: Final = 10_000.0

# The fields of a cloud row that hold serial numbers or other identifiers. A
# product name or hardware type equal to one of them is never shown.
_SERIAL_FIELDS: Final = (
    "ModuleSerialNumber",
    "ProductSerialNumber",
    "No",
    "ProductUuid",
)
# A text made only of digits from this length on is a number, not a name.
_NUMBER_ONLY: Final = re.compile(r"[0-9]{8,}")
_ENTRY_FIELDS: Final = frozenset(
    {
        "match",
        "role",
        "family",
        "construction",
        "power_kw",
        "brand_family",
        "examples",
        "evidence",
    }
)
_MEANING_FIELDS: Final = ("role", "family", "construction", "power_kw", "brand_family")
# How an entry is proven: seen in the module list of a real installation, or
# stated by the manufacturer (datasheet or product page, with its address).
EVIDENCE_KINDS: Final = ("observed", "documented")
_MAX_NOTE_LENGTH: Final = 500
_MAX_SOURCE_LENGTH: Final = 500


def clean_text(value: object, limit: int = MAX_NAME_LENGTH) -> str | None:
    """A shown text: control characters and padding removed, spaces
    collapsed, cut to ``limit`` characters; ``None`` when nothing remains."""
    if not isinstance(value, str):
        return None
    text = "".join(
        character if character.isprintable() else " "
        for character in value
        if character != "�"
    )
    text = " ".join(text.split())
    # 0xFF bytes are padding of an unset field, never a name.
    if not text or not text.replace("\xff", "").strip():
        return None
    return text[:limit].rstrip() or None


@dataclass(frozen=True, slots=True)
class ModuleRow:
    """The fields of one module that are read, already cleaned.

    The type number and the place only help to find a role; they are not
    compared and not kept over a restart.
    """

    product_name: str | None
    hardware_type: str | None
    type_id: int | None = field(default=None, compare=False)
    tok: int | None = field(default=None, compare=False)


def _identifiers(values: Iterable[object]) -> frozenset[str]:
    found: set[str] = set()
    for value in values:
        if isinstance(value, bool) or value is None:
            continue
        if isinstance(value, str | int | float):
            text = " ".join(str(value).split()).casefold()
            if text:
                found.add(text)
    return frozenset(found)


def _shown(value: object, limit: int, identifiers: frozenset[str]) -> str | None:
    text = clean_text(value, limit)
    if text is None or _NUMBER_ONLY.fullmatch(text) is not None:
        return None
    if text.casefold() in identifiers:
        return None  # a serial number in a name field is never shown
    return text


def _row(
    product_name: object,
    hardware_type: object,
    identifiers: frozenset[str],
    type_id: object = None,
    tok: object = None,
) -> ModuleRow | None:
    name = _shown(product_name, MAX_NAME_LENGTH, identifiers)
    if name is None:
        return None  # the gateway, a user interface or an unnamed module
    return ModuleRow(
        name,
        _shown(hardware_type, MAX_HARDWARE_LENGTH, identifiers),
        _number(type_id),
        _number(tok),
    )


def _number(value: object) -> int | None:
    """A type or place number (1 to 6 digits), else ``None``."""
    from .component_rows import component_number

    return component_number(value)


def rows_from_cloud(values: Iterable[object]) -> tuple[ModuleRow, ...]:
    """The modules with a product name of a cloud ``/system/info`` answer."""
    rows: list[ModuleRow] = []
    for number, item in enumerate(values):
        if number >= MAX_ROWS:
            break
        if not isinstance(item, Mapping):
            continue
        identifiers = _identifiers(item.get(key) for key in _SERIAL_FIELDS)
        row = _row(
            item.get("ProductName"),
            item.get("ModuleHwIdentStr"),
            identifiers,
            item.get("Id"),
            item.get("Tok"),
        )
        if row is not None:
            rows.append(row)
    return tuple(rows)


def rows_from_local(modules: Iterable[object]) -> tuple[ModuleRow, ...]:
    """The modules with a product name of a decoded local system answer."""
    rows: list[ModuleRow] = []
    for number, module in enumerate(modules):
        if number >= MAX_ROWS:
            break
        identifiers = _identifiers(
            (
                getattr(module, "serial_number", None),
                getattr(module, "product_serial", None),
            )
        )
        row = _row(
            getattr(module, "product_name", None),
            getattr(module, "hardware", None),
            identifiers,
            getattr(module, "id", None),
            getattr(module, "token", None),
        )
        if row is not None:
            rows.append(row)
    return tuple(rows)


def unnamed_hardware_cloud(values: Iterable[object]) -> dict[str, int]:
    """Rows of a cloud answer without a product name, counted by hardware
    type (``unknown`` without one); never a serial number."""
    counts: dict[str, int] = {}
    for number, item in enumerate(values):
        if number >= MAX_ROWS:
            break
        if not isinstance(item, Mapping):
            continue
        identifiers = _identifiers(item.get(key) for key in _SERIAL_FIELDS)
        if _shown(item.get("ProductName"), MAX_NAME_LENGTH, identifiers) is not None:
            continue
        hardware = _shown(
            item.get("ModuleHwIdentStr"), MAX_HARDWARE_LENGTH, identifiers
        )
        key = hardware or "unknown"
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


def unnamed_hardware_local(modules: Iterable[object]) -> dict[str, int]:
    """The same for a decoded local answer."""
    counts: dict[str, int] = {}
    for number, module in enumerate(modules):
        if number >= MAX_ROWS:
            break
        identifiers = _identifiers(
            (
                getattr(module, "serial_number", None),
                getattr(module, "product_serial", None),
            )
        )
        name = getattr(module, "product_name", None)
        if _shown(name, MAX_NAME_LENGTH, identifiers) is not None:
            continue
        hardware = _shown(
            getattr(module, "hardware", None), MAX_HARDWARE_LENGTH, identifiers
        )
        key = hardware or "unknown"
        counts[key] = counts.get(key, 0) + 1
    return dict(sorted(counts.items()))


# --------------------------------------------------------------- data table


@dataclass(frozen=True, slots=True)
class TableEntry:
    """One table entry: what it matches and what it proves."""

    # The names of the product, compared word by word; the optional prefix
    # (for example "Logatherm") may stand in front of each or be left out.
    product_names: tuple[str, ...] | None
    hardware_type: str | None
    meaning: Mapping[str, object]
    examples: tuple[ModuleRow, ...]
    # ``observed`` or ``documented``.
    evidence: str
    optional_prefix: str | None = None

    @property
    def specificity(self) -> int:
        """Both conditions before a product name before a hardware type."""
        return (2 if self.product_names is not None else 0) + (
            1 if self.hardware_type is not None else 0
        )

    @property
    def names_product(self) -> bool:
        return self.product_names is not None

    def matches(self, row: ModuleRow) -> bool:
        if self.hardware_type is not None and not same_name(
            row.hardware_type, self.hardware_type
        ):
            return False
        return self.product_names is None or any(
            same_name(row.product_name, name, optional_prefix=self.optional_prefix)
            for name in self.product_names
        )


@dataclass(frozen=True, slots=True)
class Vocabulary:
    """The values a table entry may use, declared by the table itself."""

    constructions: frozenset[str]
    brand_families: frozenset[str]
    # Manufacturer sites a documented entry may cite: a host (its
    # subdomains included), optionally with a path prefix.
    documented_sources: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ModelTable:
    version: int
    constructions: frozenset[str]
    brand_families: frozenset[str]
    documented_sources: tuple[str, ...]
    # Most specific first, in file order within the same specificity.
    entries: tuple[TableEntry, ...]


def _optional_text(value: object, allowed: frozenset[str] | None = None) -> bool:
    if value is None:
        return True
    if not isinstance(value, str) or not value or len(value) > _MAX_FAMILY_LENGTH:
        return False
    return allowed is None or value in allowed


def _power(value: object) -> bool:
    return value is None or (
        isinstance(value, int | float)
        and not isinstance(value, bool)
        and 0 < value <= _MAX_POWER_KW
    )


def _example(value: object) -> ModuleRow:
    if not isinstance(value, Mapping) or set(value) - {"product_name", "hardware_type"}:
        raise ValueError("invalid_example")
    product_name = value.get("product_name")
    hardware_type = value.get("hardware_type")
    if clean_text(product_name) != product_name or product_name is None:
        raise ValueError("invalid_example")
    if hardware_type is not None and (
        clean_text(hardware_type, MAX_HARDWARE_LENGTH) != hardware_type
    ):
        raise ValueError("invalid_example")
    return ModuleRow(product_name, hardware_type)


def manufacturer_source(url: object, allowed: Sequence[str]) -> bool:
    """An https address on one of the declared manufacturer sites."""
    if not isinstance(url, str) or not url or len(url) > _MAX_SOURCE_LENGTH:
        return False
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").casefold()
    if parts.scheme != "https" or not host or parts.username or parts.password:
        return False
    for source in allowed:
        site, _, prefix = source.partition("/")
        site = site.casefold()
        if host != site and not host.endswith("." + site):
            continue
        path = parts.path.casefold()
        wanted = "/" + prefix.casefold().strip("/") if prefix else ""
        if not wanted or path == wanted or path.startswith(wanted + "/"):
            return True
    return False


def _evidence(value: object, vocabulary: Vocabulary) -> str:
    """``observed`` with a note; ``documented`` with a note and the address
    of the manufacturer's datasheet or product page."""
    if not isinstance(value, Mapping) or set(value) - {"kind", "note", "source"}:
        raise ValueError("invalid_evidence")
    kind, note, source = value.get("kind"), value.get("note"), value.get("source")
    if kind not in EVIDENCE_KINDS:
        raise ValueError("invalid_evidence")
    if not isinstance(note, str) or not note.strip() or len(note) > _MAX_NOTE_LENGTH:
        raise ValueError("entry_without_evidence")
    if kind == "observed" and source is not None:
        raise ValueError("invalid_evidence")
    if kind == "documented" and not manufacturer_source(
        source, vocabulary.documented_sources
    ):
        raise ValueError("source_not_manufacturer")
    return str(kind)


def _entry(item: object, vocabulary: Vocabulary) -> TableEntry:
    if not isinstance(item, Mapping) or set(item) - _ENTRY_FIELDS:
        raise ValueError("invalid_entry")
    match = item.get("match")
    if (
        not isinstance(match, Mapping)
        or not match
        or set(match) - {"product_name", "hardware_type", "optional_prefix"}
        or set(match) == {"optional_prefix"}
    ):
        raise ValueError("invalid_match")
    names = _match_names(match.get("product_name"))
    prefix = match.get("optional_prefix")
    hardware_type = match.get("hardware_type")
    if prefix is not None and (names is None or not _match_text(prefix)):
        raise ValueError("invalid_match")
    if hardware_type is not None and not _match_text(
        hardware_type, MAX_HARDWARE_LENGTH
    ):
        raise ValueError("invalid_match")
    role = item.get("role")
    if role is not None and role not in ROLES:
        raise ValueError("invalid_role")
    if not (
        _optional_text(item.get("family"))
        and _optional_text(item.get("construction"), vocabulary.constructions)
        and _optional_text(item.get("brand_family"), vocabulary.brand_families)
        and _power(item.get("power_kw"))
    ):
        raise ValueError("invalid_meaning")
    meaning = {key: item[key] for key in _MEANING_FIELDS if item.get(key) is not None}
    if not meaning:
        raise ValueError("entry_without_meaning")
    examples = item.get("examples")
    if not isinstance(examples, list) or not examples:
        raise ValueError("entry_without_examples")
    entry = TableEntry(
        names,
        hardware_type,
        meaning,
        tuple(_example(example) for example in examples),
        _evidence(item.get("evidence"), vocabulary),
        prefix,
    )
    if not all(entry.matches(example) for example in entry.examples):
        raise ValueError("example_not_matched")
    return entry


def _match_text(value: object, limit: int = MAX_NAME_LENGTH) -> bool:
    """A name of a match: clean text with at least one letter or digit."""
    return (
        isinstance(value, str)
        and clean_text(value, limit) == value
        and bool(tokens(value))
    )


def _match_names(value: object) -> tuple[str, ...] | None:
    """The product names of a match: one name or a list of names."""
    if value is None:
        return None
    names = [value] if isinstance(value, str) else value
    if (
        not isinstance(names, list)
        or not names
        or not all(_match_text(name) for name in names)
    ):
        raise ValueError("invalid_match")
    return tuple(names)


def parse_table(data: object) -> ModelTable:
    """Validate the table; any fault rejects the whole table."""
    if not isinstance(data, Mapping) or data.get("schema") != TABLE_SCHEMA:
        raise ValueError("unsupported_table")
    version = data.get("table_version")
    constructions = data.get("constructions")
    brand_families = data.get("brand_families")
    sources = data.get("documented_sources")
    entries = data.get("entries")
    if (
        not isinstance(version, int)
        or isinstance(version, bool)
        or version < 1
        or not isinstance(constructions, list)
        or not isinstance(brand_families, list)
        or not isinstance(sources, list)
        or not isinstance(entries, list)
        or not all(isinstance(item, str) and item for item in constructions)
        or not all(isinstance(item, str) and item for item in brand_families)
        or not all(
            isinstance(item, str)
            and re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}(/[A-Za-z0-9._/-]+)?", item)
            for item in sources
        )
    ):
        raise ValueError("invalid_table")
    vocabulary = Vocabulary(
        frozenset(constructions), frozenset(brand_families), tuple(sources)
    )
    parsed = [_entry(item, vocabulary) for item in entries]
    ordered = sorted(
        enumerate(parsed), key=lambda pair: (-pair[1].specificity, pair[0])
    )
    return ModelTable(
        version,
        vocabulary.constructions,
        vocabulary.brand_families,
        vocabulary.documented_sources,
        tuple(entry for _, entry in ordered),
    )


def load_table(path: Path = TABLE_PATH) -> ModelTable:
    return parse_table(json.loads(path.read_text(encoding="utf-8")))


# Without a valid table nothing has a meaning and no entity is created.
EMPTY_TABLE: Final = ModelTable(0, frozenset(), frozenset(), (), ())


def load_shipped_table(path: Path = TABLE_PATH) -> ModelTable | None:
    """The shipped table, or ``None`` with one warning if it is missing or
    faulty; the rest of the integration works without it."""
    try:
        return load_table(path)
    except Exception as err:  # a faulty table never stops the integration
        _LOGGER.warning(
            "The heat generator model table could not be loaded (%s); "
            "the heat generator sensor is not created",
            type(err).__name__,
        )
        return None


# Read once on import (in the import executor), never in the event loop.
_SHIPPED: Final = load_shipped_table()
TABLE: Final = _SHIPPED if _SHIPPED is not None else EMPTY_TABLE
TABLE_AVAILABLE: Final = _SHIPPED is not None


# ------------------------------------------------------------ interpretation


@dataclass(frozen=True, slots=True)
class Generator:
    """One heat generator module and what the table proves about it."""

    role: str
    product_name: str
    hardware_type: str | None
    family: str | None
    construction: str | None
    power_kw: float | int | None
    brand_family: str | None
    # A table entry for its product proves its meaning.
    known: bool

    def attribute(self) -> dict[str, object]:
        return {
            "role": self.role,
            "product_name": self.product_name,
            "hardware_type": self.hardware_type,
            "family": self.family,
            "construction": self.construction,
            "power_kw": self.power_kw,
        }

    def sort_key(self) -> tuple[int, str, str, str]:
        return (
            ROLES.index(self.role),
            self.product_name.casefold(),
            self.product_name,
            self.hardware_type or "",
        )


# The component table as the default of ``interpret_row``: the shipped one.
SHIPPED_COMPONENTS: Final = object()


def component_role(
    row: ModuleRow, components: object = SHIPPED_COMPONENTS
) -> str | None:
    """The role the component table gives the type number at its place.

    Only roles a heat generator module can have count, and only from entries
    whose basis is not a name (``ComponentTable.role`` keeps to those).
    Without a type number, without a table or without such an entry:
    ``None``.
    """
    if row.type_id is None:
        return None
    from .system_components import ComponentTable, load_table

    table = load_table() if components is SHIPPED_COMPONENTS else components
    if not isinstance(table, ComponentTable):
        return None
    role = table.role(row.type_id, row.tok)
    if role is None or role.role not in ROLES or role.role == OTHER:
        return None
    return role.role


def interpret_row(
    row: ModuleRow,
    table: ModelTable = TABLE,
    components: object = SHIPPED_COMPONENTS,
) -> Generator:
    """The meaning of one module: per field, the most specific entry that
    sets it; a module no entry describes is ``other`` without meaning.

    The role comes from the product name or the hardware type first; without
    such an entry from the type number at its place (see
    ``component_role``, for example a module without a hardware type), else
    it is ``other``.
    """
    meaning: dict[str, object] = {}
    known = False
    for entry in table.entries:
        if not entry.matches(row):
            continue
        known = known or entry.names_product
        for key, value in entry.meaning.items():
            meaning.setdefault(key, value)
    if "role" not in meaning and (role := component_role(row, components)):
        meaning["role"] = role
    power = meaning.get("power_kw")
    return Generator(
        role=str(meaning.get("role", OTHER)),
        product_name=row.product_name or "",
        hardware_type=row.hardware_type,
        family=_text_or_none(meaning.get("family")),
        construction=_text_or_none(meaning.get("construction")),
        power_kw=power if isinstance(power, int | float) else None,
        brand_family=_text_or_none(meaning.get("brand_family")),
        known=known,
    )


def _text_or_none(value: object) -> str | None:
    return value if isinstance(value, str) else None


@dataclass(frozen=True, slots=True)
class HeatGenerators:
    """The heat generators of one answer, in their stable order."""

    rows: tuple[ModuleRow, ...]
    generators: tuple[Generator, ...]
    source: str
    table_version: int
    # When the answer was read; not part of what is shown.
    observed_at: datetime | None = field(default=None, compare=False)

    @property
    def primary(self) -> Generator:
        return self.generators[0]

    @property
    def known(self) -> bool:
        return all(item.known for item in self.generators)

    @property
    def state(self) -> str:
        return self.primary.product_name

    @property
    def _first_outdoor_unit(self) -> Generator | None:
        """The first outdoor unit in the stable order (one of a cascade)."""
        return next(
            (item for item in self.generators if item.role == "outdoor_unit"),
            None,
        )

    @property
    def outdoor_unit(self) -> str | None:
        outdoor = self._first_outdoor_unit
        return outdoor.product_name if outdoor is not None else None

    def attributes(self) -> dict[str, object]:
        primary = self.primary
        outdoor = self._first_outdoor_unit
        return {
            "heat_generators": [
                item.attribute() for item in self.generators[:MAX_GENERATORS]
            ],
            "primary": {
                "family": primary.family,
                "construction": primary.construction,
                "power_kw": primary.power_kw,
                "brand_family": primary.brand_family,
                # The power class belongs to the outdoor unit.
                "outdoor_power_kw": outdoor.power_kw if outdoor else None,
            },
            "outdoor_unit": self.outdoor_unit,
            "source": self.source,
            "table_version": self.table_version,
            "known": self.known,
        }

    def same_modules(self, other: HeatGenerators) -> bool:
        """The same modules, whatever the spelling of their names."""
        return _module_keys(self.rows) == _module_keys(other.rows)

    def to_data(self) -> dict[str, object]:
        """What a restart keeps: the read fields and the source, no meaning
        (it is worked out again with the table of the running version)."""
        return {
            "rows": [[row.product_name, row.hardware_type] for row in self.rows],
            "source": self.source,
        }


def interpret(
    rows: Sequence[ModuleRow],
    source: str,
    *,
    observed_at: datetime | None = None,
    table: ModelTable = TABLE,
    components: object = SHIPPED_COMPONENTS,
) -> HeatGenerators | None:
    """The heat generators of one answer; ``None`` without any."""
    if source not in SOURCES:
        raise ValueError("unknown_source")
    if not rows:
        return None
    ordered = tuple(sorted(rows[:MAX_ROWS], key=_row_key))
    generators = tuple(
        sorted(
            (interpret_row(row, table, components) for row in ordered),
            key=Generator.sort_key,
        )
    )
    return HeatGenerators(ordered, generators, source, table.version, observed_at)


def _module_keys(
    rows: Iterable[ModuleRow],
) -> list[tuple[tuple[str, ...] | None, tuple[str, ...] | None]]:
    return sorted(
        ((module_key(row.product_name), module_key(row.hardware_type)) for row in rows),
        key=repr,
    )


def _row_key(row: ModuleRow) -> tuple[str, str]:
    return row.product_name or "", row.hardware_type or ""


def from_data(data: object, table: ModelTable = TABLE) -> HeatGenerators | None:
    """The kept heat generators of a restart; ``None`` for anything invalid."""
    if not isinstance(data, Mapping):
        return None
    source, raw_rows = data.get("source"), data.get("rows")
    if source not in SOURCES or not isinstance(raw_rows, list):
        return None
    rows: list[ModuleRow] = []
    for item in raw_rows[:MAX_ROWS]:
        if not isinstance(item, list) or len(item) != 2:
            return None
        row = _row(item[0], item[1], frozenset())
        if row is None:
            return None
        rows.append(row)
    return interpret(rows, str(source), table=table)


def with_places(
    shown: HeatGenerators | None,
    components: Iterable[object],
    *,
    table: ModelTable = TABLE,
) -> HeatGenerators | None:
    """Kept heat generators with the type number and place of each module.

    A restart keeps only product names and hardware types; the plant model
    keeps the component list with type numbers and places. A module gets
    them when exactly one kind of component (place and type number) has its
    product name and hardware type (compared word by word). Otherwise it
    stays without them.
    """
    if shown is None:
        return None
    found: dict[
        tuple[tuple[str, ...] | None, tuple[str, ...] | None],
        set[tuple[int, int | None]],
    ] = {}
    for item in components:
        type_id = getattr(item, "type_id", None)
        if not isinstance(type_id, int):
            continue
        key = (
            _key_of(getattr(item, "product_name", None)),
            _key_of(getattr(item, "hardware_type", None)),
        )
        found.setdefault(key, set()).add((type_id, getattr(item, "tok", None)))
    rows: list[ModuleRow] = []
    changed = False
    for row in shown.rows:
        places = found.get(
            (module_key(row.product_name), module_key(row.hardware_type)), set()
        )
        if row.type_id is None and len(places) == 1:
            ((type_id, tok),) = places
            rows.append(ModuleRow(row.product_name, row.hardware_type, type_id, tok))
            changed = True
        else:
            rows.append(row)
    if not changed:
        return shown
    return interpret(rows, shown.source, observed_at=shown.observed_at, table=table)


def _key_of(value: object) -> tuple[str, ...] | None:
    return module_key(value) if isinstance(value, str) else None


def choose(
    cloud: HeatGenerators | None,
    local: HeatGenerators | None,
    last: HeatGenerators | None,
) -> tuple[HeatGenerators | None, bool]:
    """The heat generators to show, and whether the two sources disagree.

    One source alone is shown as it is. When both agree, the source shown
    last keeps naming them, so answers of the two sources in turn change
    nothing; otherwise the newer answer names the source. When they
    disagree, the answer that matches the last shown one stays; without such
    an answer the newer one is shown. Without any answer the last shown one
    stays.
    """
    if cloud is None or local is None:
        return (cloud or local or last), False
    newer, older = (local, cloud) if _newer(local, cloud) else (cloud, local)
    if cloud.same_modules(local):
        if last is not None and last.same_modules(newer):
            for candidate in (newer, older):
                if candidate.source == last.source:
                    return candidate, False
        return newer, False
    if last is not None:
        for candidate in (newer, older):
            if candidate.same_modules(last):
                return candidate, True
    return newer, True


def _newer(first: HeatGenerators, second: HeatGenerators) -> bool:
    if first.observed_at is None:
        return False
    if second.observed_at is None:
        return True
    return first.observed_at > second.observed_at


def diagnostics(
    cloud: HeatGenerators | None,
    local: HeatGenerators | None,
    shown: HeatGenerators | None = None,
) -> dict[str, Any]:
    """Product names, hardware types and roles only; no serial numbers.

    ``shown``: what the sensor shows, so the report names the same answer.
    """
    chosen, conflict = choose(cloud, local, shown)

    def modules(item: HeatGenerators | None) -> list[dict[str, object]]:
        if item is None:
            return []
        return [
            {
                "role": generator.role,
                "product_name": generator.product_name,
                "hardware_type": generator.hardware_type,
            }
            for generator in item.generators
        ]

    report: dict[str, Any] = {
        "table_version": TABLE.version,
        "cloud_modules": None if cloud is None else len(cloud.rows),
        "local_modules": None if local is None else len(local.rows),
        "source": None if chosen is None else chosen.source,
        "known": None if chosen is None else chosen.known,
        "conflict": conflict,
        "modules": modules(chosen),
        # Modules without a table entry for their product: report them, so
        # the table can grow.
        "unmapped_modules": [
            item
            for item, generator in zip(
                modules(chosen),
                chosen.generators if chosen is not None else (),
                strict=True,
            )
            if not generator.known
        ],
    }
    if conflict:
        other = local if chosen is cloud else cloud
        report["other_source_modules"] = modules(other)
    return report
