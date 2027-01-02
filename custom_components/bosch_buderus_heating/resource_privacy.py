"""Which resource paths are private, for every source alike (Plan 3.19, B-026).

One rule for the resources of the app cloud and the Open Web API, whichever
access reads them: a path that names an identifier, an address, network data
or a secret of the plant never becomes an entity, a diagnosis value or an
inventory value. It joins the two rules of the resources:
``is_private_resource`` (the private paths and prefixes, the Wi-Fi of the
gateway) and ``is_identifier_path`` (a leaf or parent that names an
identifier or an address: the MAC and IPv4 address of the Ethernet port as
well). The discovery inventory keeps only the description of such a
resource, whatever access found it (``discovery_inventory.stored_resource``).

The segment rule ``private_path`` of the local plant view is stricter
(every network, update and licence segment, every name) and decides the
local readings only: for the resources of a cloud it would retire entities
shown today, such as the time zone, the software update and the names of
programs, circuits and zones (OA-PRIV).
"""

from __future__ import annotations

from functools import lru_cache

from .resource_catalog import is_identifier_path, is_private_resource


@lru_cache(maxsize=4096)
def is_private_path(path: str) -> bool:
    """Whether a resource path is private, whatever source reads it."""
    return is_private_resource(path) or is_identifier_path(path)
