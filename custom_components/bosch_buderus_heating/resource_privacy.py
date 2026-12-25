"""Which resource paths are private, for every source alike (Plan 3.19, B-026).

One rule for the app cloud, the local access and the Open Web API: a path
that names an identifier, an address, a name, network, update or licence
data of the plant never becomes an entity, a diagnosis value or an inventory
value. It joins the rules that exist: ``is_private_resource`` and
``is_identifier_path`` (resource_catalog.py, used for the inventory) and the
segment rule ``private_path`` of the local plant view.
"""

from __future__ import annotations

from functools import lru_cache

from .local_plant_view import private_path
from .resource_catalog import is_identifier_path


@lru_cache(maxsize=4096)
def is_private_path(path: str) -> bool:
    """Whether a resource path is private, whatever source reads it."""
    return private_path(path) or is_identifier_path(path)
