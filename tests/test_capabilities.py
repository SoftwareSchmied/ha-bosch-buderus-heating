"""What a gateway and a plant view can do (plan 3.5, package R8).

R8-S01 freezes, before the refactor, the flags of every coordinator class and
the refusal of the actions only the cloud carries out
(tests/fixtures/capabilities/view_flags_before_r8.json, recorded with the
code before R8); the flags are read the way the other modules read them,
with ``getattr(view, name, False)``.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from homeassistant.exceptions import ServiceValidationError

from custom_components.bosch_buderus_heating import (
    coordinator,
    icom_plant,
    managed_aircon,
    managed_local_plant,
    managed_pointt,
    managed_wallbox,
)
from custom_components.bosch_buderus_heating.cloud_only_actions import (
    refuse_without_cloud,
)

ROOT = Path(__file__).resolve().parents[1]
FROZEN = ROOT / "tests" / "fixtures" / "capabilities" / "view_flags_before_r8.json"
VIEW_CLASSES: dict[str, type[Any]] = {
    "cloud": coordinator.BoschBuderusDataUpdateCoordinator,
    "managed_cloud": managed_pointt.ManagedPointTCoordinator,
    "local_plant": managed_local_plant.LocalPlantCoordinator,
    "icom_plant": icom_plant.IcomPlantCoordinator,
    "aircon": managed_aircon.ManagedAirconCoordinator,
    "wallbox": managed_wallbox.ManagedWallboxCoordinator,
}
FLAGS = (
    "read_only_view",
    "reads_gateway_tree",
    "without_cloud",
    "for_switched_off_cloud",
)


def _view(name: str, cloud_state: str | None = None) -> Any:
    """A coordinator of the class without its start (no Home Assistant):
    the flags of the class and, for an iCom plant, its cloud state."""
    view = object.__new__(VIEW_CLASSES[name])
    if name == "icom_plant":
        view._host = SimpleNamespace(
            runtime=SimpleNamespace(cloud_state=lambda target: cloud_state),
            binding=SimpleNamespace(target_id="target-1"),
        )
    return view


def _refusal(view: Any) -> str | None:
    try:
        refuse_without_cloud(view)
    except ServiceValidationError as err:
        return err.translation_key
    return None


def _report(view: Any) -> dict[str, Any]:
    return {
        **{flag: getattr(view, flag, False) is True for flag in FLAGS},
        "refusal": _refusal(view),
    }


def observed() -> dict[str, dict[str, Any]]:
    """Every recorded case: each class, an iCom plant whose cloud access is
    switched off, and one marked for a switched-off cloud and unmarked again
    (as the runtime does when that access is removed, P85)."""
    found = {name: _report(_view(name)) for name in VIEW_CLASSES}
    found["icom_plant_cloud_off"] = _report(_view("icom_plant", "off"))
    marked = _view("icom_plant", "off")
    marked.for_switched_off_cloud = True
    found["icom_plant_marked"] = _report(marked)
    marked.for_switched_off_cloud = False
    found["icom_plant_unmarked"] = _report(marked)
    return found


def test_r8_s01_the_view_flags_and_refusals_stay_as_recorded() -> None:
    """R8-S01: the flags of each coordinator class and the refusal of a
    cloud-only action are those recorded before R8."""
    assert observed() == json.loads(FROZEN.read_text("utf-8"))
