"""OA-5a-N4: the paired readings of the read plan in OL (B2, plan 3.9).

The plan of an OL binding leaves out the paired readings the cloud does not
read while their local value is valid. Which ones: the readings the local
access can give by its inventory (not what it shows at the moment), less
those the cloud reads all the same (adjustable through the cloud, or read by
a control or a calculation: coordinator._CLOUD_COPY_IN_USE). A change of
that set is followed by a new plan only once it has held for 24 h, so a
local outage or a short change starts no new source (and costs no start
reads). The harness tests run the real client of the Open Web API against
the simulator of OA-T0 on one test clock.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.bosch_buderus_heating import managed_open_web_api
from custom_components.bosch_buderus_heating.local_selection import (
    LocalSelection,
    eligible_path,
)
from custom_components.bosch_buderus_heating.managed_open_web_api import (
    LOCAL_REBUILD_SECONDS,
    REBUILD_LOCAL_READINGS,
    OpenWebApiCoordinator,
    OpenWebApiSource,
)
from custom_components.bosch_buderus_heating.pointt.models import (
    Resource,
    ResourceMetadata,
)
from custom_components.bosch_buderus_heating.read_plan import open_web_api_read_plan
from tests.models.ha_chaos import ChaosHarness
from tests.test_open_web_api_recovery import SETTLE, run_for, running

pytestmark = pytest.mark.usefixtures("socket_enabled")

RETURN = "/heatSources/returnTemperature"
OUTDOOR = "/system/sensors/temperatures/outdoor_t1"
WATER = "/dhwCircuits/dhw1/actualTemp"
PRESSURE = "/heatSources/systemPressure"  # read by a control (cloud copy)
COMPRESSOR = "/heatSources/compressor/status"  # the stand-in's cloud path
STAND_IN = "/heatSources/hs1/refrigerant/status"
UNPAIRED = "/heatingCircuits/hc1/notPaired"


def _view(path: str, *, value: bool = True, problem: str | None = None) -> Any:
    """A resource view of the local inventory (path, observation, problem)."""
    return SimpleNamespace(
        request=SimpleNamespace(path=path),
        observation=object() if value else None,
        problem=problem,
    )


def _selection(states: dict[str, Any]) -> LocalSelection:
    """A selection whose local bindings publish ``states`` (None: none)."""
    runtime = Mock()
    runtime.local_state.side_effect = states.get
    selection = LocalSelection(runtime, "plant")
    selection._local_bindings = lambda: list(states)  # type: ignore[method-assign]
    return selection


def test_oa_5a_n4_s01_the_local_access_offers_what_its_inventory_knows() -> None:
    """OA-5a-N4-S01 (B2): the paired readings the local access offers are
    the ones its inventory knows, read or not (also without a current value,
    as during an outage), less those the gateway answered as missing and
    never gave; one that gave a value and is missing for now still counts. A
    stand-in counts for its cloud path, an unpaired reading never. While no
    local source has published an inventory (none, or an empty one) nothing
    is known."""
    selection = _selection(
        {
            "local-1": SimpleNamespace(
                resources=(
                    _view(RETURN),
                    _view(OUTDOOR, value=False),  # known, no value now
                    _view(WATER, value=False, problem="not_found"),  # never there
                    _view(PRESSURE, problem="not_found"),  # gave a value before
                    _view(STAND_IN),
                    _view(UNPAIRED),
                )
            ),
            "local-2": None,
        }
    )
    assert eligible_path(COMPRESSOR) and not eligible_path(UNPAIRED)
    assert selection.offered_paths() == {RETURN, OUTDOOR, PRESSURE, COMPRESSOR} | (
        {STAND_IN} if eligible_path(STAND_IN) else set()
    )
    assert _selection({"local-1": None}).offered_paths() is None
    assert (
        _selection({"local-1": SimpleNamespace(resources=())}).offered_paths() is None
    )
    assert _selection({}).offered_paths() is None


def _resource(path: str, *, writable: bool = False) -> Resource:
    return Resource(path, metadata=ResourceMetadata(writable=writable))


@pytest.mark.parametrize("local", [True, False])
def test_oa_5a_n4_s04_the_plan_leaves_out_only_what_the_cloud_skips(
    local: bool,
) -> None:
    """OA-5a-N4-S04 (B2): in OL the plan leaves out a paired reading only if
    the local access offers it, it cannot be adjusted through the cloud and
    no control or calculation reads it from the cloud
    (_CLOUD_COPY_IN_USE); without a published local inventory, and in O,
    every reading counts (the plan reads less, never more)."""
    resources = {
        RETURN: _resource(RETURN),
        OUTDOOR: _resource(OUTDOOR),  # not in the local inventory
        WATER: _resource(WATER, writable=True),
        PRESSURE: _resource(PRESSURE),
        UNPAIRED: _resource(UNPAIRED),
    }
    source = SimpleNamespace(
        _base_plan=lambda: (open_web_api_read_plan("standard", local=local), local),
        connection=SimpleNamespace(runtime=Mock()),
        binding=SimpleNamespace(target_id="plant"),
        _resources=lambda gateway, given: given,
    )

    def skipped(offered: frozenset[str] | None) -> frozenset[str]:
        with patch.object(managed_open_web_api, "LocalSelection") as selection:
            selection.return_value.offered_paths.return_value = offered
            return OpenWebApiSource.local_skipped(source, Mock(), resources)  # type: ignore[arg-type]

    offered = frozenset({RETURN, WATER, PRESSURE, UNPAIRED})
    assert skipped(offered) == ({RETURN} if local else set())
    assert skipped(None) == set()
    assert skipped(frozenset()) == set()


def _coordinator(skipped: dict[str, frozenset[str]]) -> Any:
    """An OL coordinator with only what _follow_plan reads: its plan was
    built with the paired readings {RETURN}; the source gives ``skipped``
    and records each new start it is asked for."""
    coordinator = object.__new__(OpenWebApiCoordinator)
    asked: list[str] = []
    source = SimpleNamespace(
        connection=SimpleNamespace(quota=lambda gateway_id: 1000),
        local_skipped=lambda gateway, resources=None: skipped["now"],
        rebuild_read_plan=lambda reason: asked.append(reason) or True,
    )
    coordinator._owa_source = source
    coordinator.gateway = SimpleNamespace(gateway_id="gateway-1")
    coordinator._plan_quota = 1000
    coordinator._quota_since = None
    coordinator._rebuild_reason = None
    coordinator._rebuild_asked = False
    coordinator._built_skipped = frozenset({RETURN})
    coordinator._local_since = None
    coordinator.asked = asked
    return coordinator


def test_oa_5a_n4_s03_a_new_plan_follows_a_change_that_holds_for_a_day() -> None:
    """OA-5a-N4-S03 (B2, as with q): other paired readings offered by the
    local access start a new plan (REBUILD_LOCAL_READINGS) only once the
    difference has held for 24 h; one that ends before starts the time anew;
    the new start is asked for once."""
    skipped = {"now": frozenset({RETURN})}
    coordinator = _coordinator(skipped)
    assert LOCAL_REBUILD_SECONDS == 86400
    assert coordinator._follow_plan(0.0) is None
    skipped["now"] = frozenset({RETURN, OUTDOOR})
    assert coordinator._follow_plan(10.0) is None
    assert coordinator._follow_plan(10.0 + LOCAL_REBUILD_SECONDS - 1) is None
    skipped["now"] = frozenset({RETURN})  # back before the day is over
    assert coordinator._follow_plan(10.0 + LOCAL_REBUILD_SECONDS - 0.5) is None
    skipped["now"] = frozenset()
    start = 10.0 + LOCAL_REBUILD_SECONDS
    assert coordinator._follow_plan(start) is None
    assert coordinator._follow_plan(start + LOCAL_REBUILD_SECONDS - 1) is None
    assert coordinator.asked == []
    end = start + LOCAL_REBUILD_SECONDS
    assert coordinator._follow_plan(end) == REBUILD_LOCAL_READINGS
    assert coordinator._follow_plan(end + 60) is None
    assert coordinator.asked == [REBUILD_LOCAL_READINGS]


async def test_oa_5a_n4_s02_an_ol_plan_counts_by_the_local_inventory(
    hass: HomeAssistant,
    enable_custom_integrations: None,
    hass_storage: dict[str, Any],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OA-5a-N4-S02 (B2; AK-24, OA-P-02 in short): an OL entry with the real
    client against the simulator. After the start the plan counts every path
    of the inventory the Open Web API offers, less the paired readings the
    local access offers by its inventory that the cloud skips. A local
    outage of two hours keeps that inventory (nothing offered goes, unlike
    the local values shown) and starts no new source."""
    monkeypatch.setattr(managed_open_web_api, "source_offered", lambda: True)
    async with ChaosHarness(
        hass, "OL", hass_storage=hass_storage, tmp_path=tmp_path
    ) as harness:
        await run_for(harness, SETTLE)
        coordinator = running(harness)
        source = coordinator._owa_source
        gateway = coordinator.gateway
        selection = LocalSelection(source.connection.runtime, source.binding.target_id)
        offered = selection.offered_paths()
        assert offered, "the local access published no inventory"
        catalog = source.connection.catalog(gateway)
        inventory = {
            path: resource
            for path, resource in source._resources(gateway, None).items()
            if catalog is None or catalog.allows("GET", path)
        }
        skipped = source.local_skipped(gateway)
        assert skipped, "no paired reading left to the local access"
        assert skipped == {
            path
            for path, resource in inventory.items()
            if path in offered
            and eligible_path(path)
            and not resource.metadata.writable
            and path not in {PRESSURE, "/dhwCircuits/dhw1/currentSetpoint"}
        }
        assert sum(source.plan_counts(gateway).values()) == len(inventory) - len(
            skipped
        )
        assert set(selection.local_observations()) & skipped
        harness.outage("local", True)
        await run_for(harness, 2 * 3600)
        # None of them is shown any more (a plan by the values shown would
        # count them all again); the inventory and the plan's set stay.
        assert not set(selection.local_observations()) & skipped
        assert selection.offered_paths() >= offered  # type: ignore[operator]
        assert source.local_skipped(gateway) >= skipped
        assert running(harness) is coordinator
        assert not coordinator._rebuild_asked
        harness.outage("local", False)
