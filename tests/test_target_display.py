"""CH-05, OA-I-26, OA-T-29 and the R7 hooks: what a plant shows (Plan 3.14).

``display_for(target)`` answers per plant what its entities show: the data
its active cloud binding published, else a view kept for a cloud binding of
the plant (the previous binding's view handed to the plant), else the plant's
view from its local readings, else nothing. CH-05 holds it to the views of
today: for the recorded entries of CH-01
(tests/fixtures/characterization/plant_access_ch01.json) with random runtime
states, recorded with the code before ``display_for``
(tests/fixtures/characterization/target_display_ch05.json), the view and the
entities the state listener reports unavailable stay the same.
"""

from __future__ import annotations

import json
import random
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from custom_components.bosch_buderus_heating.connection_runtime import (
    ConnectionPhase,
    ConnectionRuntime,
)
from custom_components.bosch_buderus_heating.managed_entry import ManagedEntry
from tests.test_plant_access import RECORDED as CH01_RECORDED
from tests.test_plant_access import _runtime

ROOT = Path(__file__).resolve().parents[1]
CH05_RECORDED = ROOT / "tests" / "fixtures" / "characterization" / (
    "target_display_ch05.json"
)
# The adapters whose sources publish entities (and record them) today.
_RECORDING = ("pointt", "bacon")
_LOCAL = "k40_local"


class _View:
    """A published or kept view: only what the runtime asks of it."""

    def __init__(self, label: str, *, local: bool) -> None:
        self.label = label
        self._local = local

    def retain_for_local(self) -> bool:
        return self._local


def _state(runtime: ConnectionRuntime, rng: random.Random) -> dict[str, Any]:
    """Give the never-started runtime a random state of today: published
    data, views kept for local readings (or not worth keeping), the views of
    plants shown alone and published local readings. Returns the labels."""
    published: dict[str, _View] = {}
    count = 0

    def view(local: bool) -> _View:
        nonlocal count
        count += 1
        return _View(f"view-{count}", local=local)

    for key, binding in runtime.snapshot.bindings.items():
        if binding.adapter == _LOCAL:
            if rng.random() < 0.5:
                published[key] = view(True)
            continue
        if binding.adapter not in _RECORDING:
            continue  # an adapter of a later version: never runs today
        draw = rng.random()
        if draw < 0.35:
            published[key] = view(rng.random() < 0.7)
        elif draw < 0.7:
            runtime._retained[key] = (view(rng.random() < 0.7), object())
    for target_id in runtime.target_view_gateways():
        if rng.random() < 0.6:
            runtime._target_views[target_id] = view(True)
    runtime.source_data = published.get  # type: ignore[method-assign]
    runtime.source_phase = lambda key: (  # type: ignore[method-assign]
        ConnectionPhase.READY if key in published else ConnectionPhase.STOPPED
    )

    def label(data: object) -> str | None:
        return data.label if isinstance(data, _View) else None

    return {
        target_id: {
            "bindings": {
                key: {
                    "source": label(runtime.source_data(key)),
                    "display": label(runtime.display_data(key)),
                }
                for key, binding in runtime.snapshot.bindings.items()
                if binding.target_id == target_id
            },
            "target_view": label(runtime.target_views().get(target_id)),
        }
        for target_id in runtime.snapshot.targets
    }


def _items(runtime: ConnectionRuntime) -> list[SimpleNamespace]:
    """One recorded entity per binding that records entities, and one of a
    removed binding for each plant whose cloud binding is gone."""
    items = []
    for key, binding in runtime.snapshot.bindings.items():
        if binding.adapter in _RECORDING:
            items.append(
                SimpleNamespace(
                    platform="sensor",
                    unique_id=f"{key}:value",
                    target_id=binding.target_id,
                    binding_id=key,
                )
            )
    for target_id in runtime.snapshot.targets:
        if not any(
            binding.target_id == target_id and binding.adapter in _RECORDING
            for binding in runtime.snapshot.bindings.values()
        ):
            items.append(
                SimpleNamespace(
                    platform="sensor",
                    unique_id=f"gone-{target_id}:value",
                    target_id=target_id,
                    binding_id=f"gone-{target_id}",
                )
            )
    return items


class _Inventory:
    """The entity inventory as the state listener uses it."""

    def __init__(self, items: list[SimpleNamespace]) -> None:
        self.entities = tuple(items)
        self.restored: list[str] = []

    def restore_unavailable(
        self,
        *,
        bindings: set[str] | None = None,
        targets: set[str] | None = None,
    ) -> None:
        self.restored.extend(
            item.unique_id
            for item in self.entities
            if (bindings is not None and item.binding_id in bindings)
            or (targets is not None and item.target_id in targets)
        )


def _restored(runtime: ConnectionRuntime) -> list[str]:
    """The entities the state listener reports unavailable at its first call."""
    inventory = _Inventory(_items(runtime))
    owner = SimpleNamespace(
        connections=runtime,
        inventory=inventory,
        _unavailable=set(),
        _sync_setup_issue=lambda: None,
        _sync_not_found_issues=lambda: None,
        schedule_reauthentication=lambda: None,
        _keep_templates=lambda: None,
    )
    ManagedEntry._state_changed(owner)  # type: ignore[arg-type]
    return sorted(inventory.restored)


def observe(case: dict[str, Any], seed: int) -> dict[str, Any]:
    """The views and the unavailable entities of one recorded entry in the
    random runtime state of ``seed``."""
    runtime = _runtime(deepcopy_json(case["data"]), deepcopy_json(case["options"]))
    targets = _state(runtime, random.Random(seed))
    return {"targets": targets, "restored": _restored(runtime)}


def deepcopy_json(value: Any) -> Any:
    return json.loads(json.dumps(value))


def record(seeds: int = 3) -> dict[str, Any]:
    """Record CH-05 with the code at hand (run once before display_for)."""
    cases = json.loads(CH01_RECORDED.read_text("utf-8"))["cases"]
    return {
        "about": "CH-05: views and unavailable entities per CH-01 entry and seed",
        "cases": [
            {"case": index, "seed": seed, "expected": observe(case, seed)}
            for index, case in enumerate(cases)
            for seed in range(seeds)
        ],
    }
