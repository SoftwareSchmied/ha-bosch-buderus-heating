"""B-040: "Cloud control available" for new O/OL plants (OA-11c, plan 7.1)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating.access_types import (
    ACCESS_TYPES,
    LEGACY_MINOR,
    control_status_shown,
)
from custom_components.bosch_buderus_heating.binary_sensor import (
    BoschBuderusCloudControlBinarySensor,
)


def _sensor(binding: object | None) -> BoschBuderusCloudControlBinarySensor:
    coordinator = SimpleNamespace(
        gateway=SimpleNamespace(gateway_id="gateway-one"),
        source=SimpleNamespace(binding=binding),
    )
    return BoschBuderusCloudControlBinarySensor(coordinator)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("adapter", "enabled"),
    [
        ("open_web_api", True),
        ("pointt", False),
        ("bacon", False),
        ("k40_local", False),
        (None, False),
    ],
)
def test_cloud_control_starts_switched_on_only_for_a_new_access_kind(
    adapter: str | None, enabled: bool
) -> None:
    """OA-11c-S08 (B-040, plan 3.16 and 7.1): the sensor "Cloud control
    available" starts switched on for a plant served through the Open Web
    API (O, OL), never for the app cloud or a coordinator without a binding
    (the registry entry of an existing plant keeps its state anyway)."""
    binding = None if adapter is None else SimpleNamespace(adapter=adapter)
    assert _sensor(binding).entity_registry_enabled_default is enabled
    assert control_status_shown(binding) is enabled


def test_only_access_kinds_unknown_to_released_versions_switch_it_on() -> None:
    """OA-11c-S08 (B-040): the rule follows the registry; of today's kinds
    only the Open Web API (an entry of minor version 3) switches it on, every
    kind the released versions know (minor version up to 2) keeps it off."""
    shown = {
        adapter
        for access in ACCESS_TYPES.values()
        for adapter in access.adapters
        if control_status_shown(SimpleNamespace(adapter=adapter))
    }
    assert shown == {"open_web_api"}
    assert LEGACY_MINOR == 2
