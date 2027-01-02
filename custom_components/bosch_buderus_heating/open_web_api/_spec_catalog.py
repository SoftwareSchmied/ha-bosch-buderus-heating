"""The pinned Open Web API catalogs: positive list and write limits (plan 3.6).

The positive list is no list of its own. A read is allowed when the read
catalog of the pinned web variant accepts its path (the templates with their
enumerations ``hc1…hc4``, ``dhw1…dhw2``, ``hs1…hs6``, ``zone1…zone16``,
``device1…device32`` …); a write when the path is one of the 28 concrete paths
of the 10 PUT templates; and the platform endpoints (``GET /gateways``) are
listed by hand. An unknown gateway type has no catalog: nothing is allowed.

The write limits come from ``x-rate-limits`` of the pin. They are for display
and documentation only: there is no write book and no lock from this table;
a lock follows server evidence alone (plan 3.10).

The generated tables (``_spec_schemas``, ``_spec_k40_web``, ``_spec_k30_web``)
are large. Only ``load_web_catalog`` imports them, and
``async_load_web_catalog`` runs it in Home Assistant's import executor, never
in the event loop.
"""

from __future__ import annotations

import itertools
import threading
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from types import ModuleType
from typing import Any, Final, Protocol, TypeVar

from ..local_api.catalog import ResourceCatalog, ResourceDefinition

K40_WEB: Final = "k40-web"
K30_WEB: Final = "k30-web"
WEB_PROFILES: Final = (K40_WEB, K30_WEB)
# The access kind of the Open Web API (access_matrix.ACCESS).
OPEN_WEB_API: Final = "open_web_api"
PLATFORM_BASE_URL: Final = "https://api.bosch-homecomfortgroup.com"
PLATFORM_ENDPOINTS: Final = frozenset({("GET", "/gateways")})
# GET /gateways is described in the platform's own specification of the
# developer portal, not in the gateway specifications pinned here. Its page
# parameter is not confirmed yet: until it is, further pages are only
# reported (plan 3.9).
GATEWAY_LIST_PAGE_PARAMETER: Final[str | None] = None

_T = TypeVar("_T")


class ImportExecutor(Protocol):
    """The part of Home Assistant that imports in its executor."""

    def async_add_import_executor_job(
        self, target: Callable[..., _T], *args: Any
    ) -> Awaitable[_T]: ...


@dataclass(frozen=True, slots=True)
class WriteLimit:
    """At most ``quota`` PUTs of a template in ``window`` seconds (pin).

    Only shown and documented ("at most 2 in 24 h"); nothing is booked or
    refused from it.
    """

    template: str
    quota: int
    window: int


def _expand(template: str, parameters: Mapping[str, tuple[str, ...]]) -> list[str]:
    names = [name for name in parameters if "{" + name + "}" in template]
    return [
        template.format_map(dict(zip(names, values, strict=True)))
        for values in itertools.product(*(parameters[name] for name in names))
    ]


def _path_options(definition: ResourceDefinition) -> dict[str, tuple[str, ...]]:
    return {
        parameter.name: tuple(str(option) for option in parameter.options)
        for parameter in definition.parameters
        if parameter.location == "path"
    }


class WebCatalog:
    """The catalog of one pinned Open Web API variant (k40-web, k30-web)."""

    __slots__ = (
        "_write_templates",
        "api_key_header",
        "info_version",
        "local_only",
        "profile",
        "put_paths",
        "rate_limits",
        "read_paths",
        "reads",
        "server_url",
        "source_commit",
        "source_sha256",
        "write_limits",
    )

    def __init__(
        self, profile: str, tables: ModuleType, shared_schemas: Mapping[str, Any]
    ) -> None:
        self.profile = profile
        self.info_version: str = tables.INFO_VERSION
        self.source_commit: str = tables.SOURCE_COMMIT
        self.source_sha256: str = tables.SOURCE_SHA256
        self.server_url: str = tables.SERVER_URL
        self.api_key_header: str = tables.API_KEY_HEADER
        self.rate_limits: Mapping[str, tuple[int, int]] = {
            policy: (quota, window) for policy, quota, window in tables.RATE_LIMITS
        }
        self.reads = ResourceCatalog(
            profile, tables.OPERATIONS, {**shared_schemas, **tables.SCHEMAS}
        )
        self.read_paths = frozenset(
            path
            for definition in self.reads.definitions
            for path in _expand(definition.template, _path_options(definition))
        )
        limits: dict[str, WriteLimit] = {}
        templates: dict[str, str] = {}
        for template, write in tables.PUTS.items():
            (quota, window) = next(
                (quota, window)
                for policy, quota, window in write["limits"]
                if policy == "write"
            )
            limits[template] = WriteLimit(template, quota, window)
            options = {
                parameter["name"]: tuple(parameter["schema"].get("enum", ()))
                for parameter in write["parameters"]
                if parameter["in"] == "path"
            }
            paths = dict.fromkeys(_expand(template, options), template)
            if not paths:
                # A path parameter without an enumeration (a $ref, say) would
                # leave the template unwritable without a word.
                raise ValueError(f"no concrete path for PUT {template}")
            templates |= paths
        self.write_limits: Mapping[str, WriteLimit] = limits
        self._write_templates = templates
        self.put_paths = frozenset(templates)
        self.local_only: frozenset[str] = frozenset(tables.LOCAL_ONLY)

    def allows(self, method: str, path: str) -> bool:
        """Whether the positive list allows this request to the gateway."""
        if method == "GET":
            return path in self.read_paths
        if method == "PUT":
            return path in self.put_paths
        return False

    def write_limit(self, path: str) -> WriteLimit | None:
        """The pinned write limit of a concrete PUT path, for display."""
        template = self._write_templates.get(path)
        return None if template is None else self.write_limits[template]


def is_platform_endpoint(method: str, path: str) -> bool:
    """A request to the platform (not to a gateway) the positive list allows."""
    return (method, path) in PLATFORM_ENDPOINTS


def local_only_under(kind: str, catalog: WebCatalog | None = None) -> frozenset[str]:
    """The read templates only the local access delivers while ``kind`` is
    the active cloud: none under the app cloud, which delivers every known
    path; under the Open Web API those its pinned variant lacks (k40-web has
    no ``/signals``)."""
    if kind != OPEN_WEB_API:
        return frozenset()
    if catalog is None:
        raise ValueError("the Open Web API needs its loaded catalog")
    return catalog.local_only


def _tables(profile: str) -> ModuleType:
    if profile == K40_WEB:
        from . import _spec_k40_web

        return _spec_k40_web
    if profile == K30_WEB:
        from . import _spec_k30_web

        return _spec_k30_web
    raise ValueError(f"no Open Web API catalog for {profile!r}")


_LOADED: dict[str, WebCatalog] = {}
_LOCK = threading.Lock()


def load_web_catalog(profile: str) -> WebCatalog:
    """Import the generated tables and build the catalog once (blocking).

    Run it in the import executor (``async_load_web_catalog``).
    """
    with _LOCK:
        if (catalog := _LOADED.get(profile)) is None:
            tables = _tables(profile)
            from . import _spec_schemas

            catalog = _LOADED[profile] = WebCatalog(
                profile, tables, _spec_schemas.SCHEMAS
            )
        return catalog


async def async_load_web_catalog(hass: ImportExecutor, profile: str) -> WebCatalog:
    """The catalog of a variant, its tables imported in the import executor."""
    if (catalog := _LOADED.get(profile)) is not None:
        return catalog
    return await hass.async_add_import_executor_job(load_web_catalog, profile)
