"""B-080: the entities of a removed access go with it (OA-11c, plan 3.16)."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from custom_components.bosch_buderus_heating.const import DOMAIN
from custom_components.bosch_buderus_heating.local_only_cleanup import (
    orphaned_connection_entity,
    remove_orphaned_connection_entities,
)
from tests.ha_test_helpers import MockConfigEntry
from tests.test_managed_pointt import Backend, running

METRIC = ":request_metrics:pointt_api_requests_total"
INTEGRATION = er.RegistryEntryDisabler.INTEGRATION


def _register(
    hass: HomeAssistant, entry, unique_id: str, *, disabled_by=INTEGRATION, **changes
) -> str:
    registry = er.async_get(hass)
    entity_id = registry.async_get_or_create(
        "sensor", DOMAIN, unique_id, config_entry=entry, disabled_by=disabled_by
    ).entity_id
    if changes:
        registry.async_update_entity(entity_id, **changes)
    return entity_id


def test_an_entity_of_a_removed_access_is_orphaned() -> None:
    """OA-11c-S09 (B-080, plan 3.16): an entity of the namespace
    ``<entry>:connection:<cid>:`` is orphaned once the access ``cid`` is
    gone; the request counts of the entry's first app access (namespace of
    the entry) once that access is gone; entities of a plant never."""
    here, legacy = ("c-here", "c-legacy"), "c-legacy"
    assert orphaned_connection_entity("e:connection:c-gone" + METRIC, "e", here, legacy)
    assert not orphaned_connection_entity(
        "e:connection:c-here" + METRIC, "e", here, legacy
    )
    assert not orphaned_connection_entity("e" + METRIC, "e", here, legacy)
    assert orphaned_connection_entity("e" + METRIC, "e", ("c-here",), legacy)
    assert not orphaned_connection_entity("gateway-one:dhwCircuits", "e", (), legacy)
    assert not orphaned_connection_entity("e:connection:", "e", (), legacy)


async def test_only_unused_entities_of_a_removed_access_are_removed(
    hass: HomeAssistant,
) -> None:
    """OA-11c-S09 (B-080, plan 3.16, E16 rule 1): of the entities of a
    removed access only the unused ones are removed (disabled by the
    integration, unchanged); enabled, user-disabled or renamed ones stay,
    like the entities of an access that is still there."""
    entry = MockConfigEntry(domain=DOMAIN)
    entry.add_to_hass(hass)
    gone = "e:connection:c-gone"
    ids = {
        "unused": _register(
            hass, entry, entry.entry_id + ":connection:c-gone" + METRIC
        ),
        "enabled": _register(
            hass,
            entry,
            entry.entry_id + ":connection:c-gone:x" + METRIC,
            disabled_by=None,
        ),
        "by_user": _register(
            hass,
            entry,
            entry.entry_id + ":connection:c-gone:y" + METRIC,
            disabled_by=er.RegistryEntryDisabler.USER,
        ),
        "renamed": _register(
            hass, entry, entry.entry_id + ":connection:c-gone:z" + METRIC, name="Mine"
        ),
        "kept_access": _register(
            hass, entry, entry.entry_id + ":connection:c-here" + METRIC
        ),
        "plant": _register(hass, entry, "gateway-one:system:outdoorTemp"),
    }
    assert gone  # the namespace form of the docstring
    removed = remove_orphaned_connection_entities(
        hass, entry.entry_id, ("c-here",), "c-legacy-here"
    )
    registry = er.async_get(hass)
    left = {kind for kind, entity_id in ids.items() if registry.async_get(entity_id)}
    assert removed == 1
    assert left == {"enabled", "by_user", "renamed", "kept_access", "plant"}


@pytest.mark.usefixtures("socket_enabled", "enable_custom_integrations")
async def test_a_start_removes_the_unused_entities_of_a_removed_access(
    hass: HomeAssistant,
) -> None:
    """OA-11c-S10 (B-080, plan 3.16): when the platforms start, the unused
    request counts of an access the entry no longer has are gone; those of
    its configured accesses and one in use stay."""
    # The transport fixtures start after the integration's normal setup phase.
    hass.config.components.add(DOMAIN)
    backend = Backend()
    async with running(hass, backend) as (entry, _cloud, owner, _):
        configured = tuple(owner.connections.snapshot.connections)
        assert configured
        unused = _register(hass, entry, entry.entry_id + ":connection:c-gone" + METRIC)
        in_use = _register(
            hass,
            entry,
            entry.entry_id + ":connection:c-gone:x" + METRIC,
            disabled_by=None,
        )
        own = _register(
            hass, entry, f"{entry.entry_id}:connection:{configured[0]}{METRIC}"
        )
        await owner.start_platforms()
        registry = er.async_get(hass)
        assert registry.async_get(unused) is None
        assert registry.async_get(in_use) is not None
        assert registry.async_get(own) is not None
