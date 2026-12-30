"""P15: maintenance and performance measures of 0.9.3-beta.8 (X105, X106, X51).

Pure rearrangements: each measure keeps the answers of the code it replaced.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from custom_components.bosch_buderus_heating import (
    derived_inputs,
    energy_contracts,
    local_state,
)
from custom_components.bosch_buderus_heating.local_state import (
    LocalCondition,
    LocalSourceState,
)
from custom_components.bosch_buderus_heating.pointt import Resource, ResourceMetadata
from custom_components.bosch_buderus_heating.update_gate import PassMemo, per_pass
from tests.test_local_auth import auth_gateway as auth_gateway
from tests.test_local_budget_transport import budget as budget
from tests.test_local_probe import CONTEXT
from tests.test_local_transport import certificates as certificates
from tests.test_managed_local import prepared as prepared
from tests.test_managed_local import ready


# ------------------------------------------------------------------ X105
class _Coordinator:
    """A coordinator with weak references, as the real one."""

    def __init__(self, data, local=()):
        self.data = data
        self.local_selection = SimpleNamespace(
            local_only_observations=lambda: dict.fromkeys(local)
        )


_PATTERN = re.compile(r"/heatSources/hs1/.*")


def test_known_paths_are_kept_per_coordinator_and_follow_changed_paths():
    derived_inputs._KNOWN.clear()
    first = _Coordinator(dict.fromkeys(["/heatSources/hs1/a", "/dhwCircuits/x"]))
    second = _Coordinator(dict.fromkeys(["/heatSources/hs1/b"]), ["/heatSources/hs1/c"])
    for _ in range(3):
        assert derived_inputs.known_paths(first, _PATTERN) == ("/heatSources/hs1/a",)
        assert derived_inputs.known_paths(second, _PATTERN) == (
            "/heatSources/hs1/b",
            "/heatSources/hs1/c",
        )
    # Each coordinator keeps its own answer: the other one never replaces it.
    assert derived_inputs._KNOWN[first][_PATTERN][1] == ("/heatSources/hs1/a",)
    assert len(derived_inputs._KNOWN) == 2
    # New snapshots, snapshots changed in place and new local paths are asked
    # again.
    first.data = dict.fromkeys(["/heatSources/hs1/a", "/heatSources/hs1/z"])
    assert derived_inputs.known_paths(first, _PATTERN) == (
        "/heatSources/hs1/a",
        "/heatSources/hs1/z",
    )
    first.data["/heatSources/hs1/y"] = None
    assert derived_inputs.known_paths(first, _PATTERN)[1] == "/heatSources/hs1/y"
    second.local_selection = SimpleNamespace(local_only_observations=dict)
    assert derived_inputs.known_paths(second, _PATTERN) == ("/heatSources/hs1/b",)
    # Gone with its coordinator.
    del first
    assert len(derived_inputs._KNOWN) == 1


def test_the_set_of_known_paths_is_built_once_per_update_pass(monkeypatch):
    derived_inputs._KNOWN.clear()
    coordinator = _Coordinator(dict.fromkeys(["/heatSources/hs1/a"]))
    built = []
    original = derived_inputs._all_paths

    def counting(c):
        built.append(1)
        return original(c)

    monkeypatch.setattr(derived_inputs, "_all_paths", counting)
    coordinator.pass_memo = PassMemo(coordinator.data)
    for pattern in (_PATTERN, re.compile(r"/dhw.*"), _PATTERN):
        derived_inputs.known_paths(coordinator, pattern)
    assert len(built) == 1
    coordinator.pass_memo = None
    derived_inputs.known_paths(coordinator, _PATTERN)
    assert len(built) == 2


def _energy(path, value):
    return Resource(
        path,
        values=({"compressor": value},),
        metadata=ResourceMetadata(resource_type="emonValue", unit="kWh"),
    )


def test_the_same_energy_path_of_two_gateways_keeps_both_assessments():
    energy_contracts._ASSESSED.clear()
    one = _energy("/heatSources/emon/total", 1.0)
    two = _energy("/heatSources/emon/total", 2.0)
    first = energy_contracts.assess_energy(one)
    second = energy_contracts.assess_energy(two)
    assert energy_contracts.assess_energy(one) is first
    assert energy_contracts.assess_energy(two) is second
    assert first != second


def test_the_oldest_energy_assessment_makes_room():
    energy_contracts._ASSESSED.clear()
    kept = [
        _energy(f"/heatSources/emon/p{n}", float(n))
        for n in range(energy_contracts._MAX_ASSESSED + 1)
    ]
    answers = [energy_contracts.assess_energy(resource) for resource in kept]
    assert len(energy_contracts._ASSESSED) == energy_contracts._MAX_ASSESSED
    assert id(kept[0]) not in energy_contracts._ASSESSED
    assert energy_contracts.assess_energy(kept[-1]) is answers[-1]


def _state(context):
    return LocalSourceState(context, LocalCondition.INITIALIZING)


def test_a_published_state_check_keeps_the_contexts_used_last():
    local_state._VALIDATED.clear()
    contexts = [
        CONTEXT.identity.__class__(
            CONTEXT.identity.namespace,
            CONTEXT.identity.owner_id,
            CONTEXT.identity.connection_id,
            generation,
        )
        for generation in range(local_state._MAX_VALIDATED + 1)
    ]
    for context in contexts[:3]:
        _state(context)
    _state(contexts[0])  # used again: the second one is now the oldest
    _state(contexts[3])
    _state(contexts[4])
    assert set(local_state._VALIDATED) == {contexts[0], *contexts[2:]}
    # Every generation of the connection goes with it.
    local_state.forget_validated(CONTEXT.identity.connection_id)
    assert not local_state._VALIDATED
    local_state._VALIDATED.clear()


async def test_a_stopped_local_access_keeps_no_checked_views(hass, prepared):
    local_state._VALIDATED.clear()
    state = await ready(hass, prepared)
    connection = state.context.connection_id
    assert any(c.connection_id == connection for c in local_state._VALIDATED)
    await prepared.runtime.close()
    assert not any(c.connection_id == connection for c in local_state._VALIDATED)


def test_an_answer_is_shared_within_one_update_pass_only():
    calls = []
    coordinator = SimpleNamespace(data={}, pass_memo=None)

    def compute():
        calls.append(1)
        return len(calls)

    # Outside a pass: worked out every time.
    assert per_pass(coordinator, "k", compute) == 1
    assert per_pass(coordinator, "k", compute) == 2
    coordinator.pass_memo = PassMemo(coordinator.data)
    assert per_pass(coordinator, "k", compute) == 3
    assert per_pass(coordinator, "k", compute) == 3
    assert per_pass(coordinator, "other", compute) == 4
    # New snapshots within the pass: asked again.
    coordinator.data = {}
    assert per_pass(coordinator, "k", compute) == 5


async def test_the_holiday_readings_are_worked_out_once_per_update_pass(hass):
    from unittest.mock import patch

    from custom_components.bosch_buderus_heating import calendar
    from custom_components.bosch_buderus_heating.calendar import (
        BoschBuderusHolidayCalendar,
    )
    from custom_components.bosch_buderus_heating.holidays import HOLIDAY_LIST_PATH
    from tests.test_calendar import _coordinator as calendar_coordinator

    periods = Resource(
        path=HOLIDAY_LIST_PATH,
        value=[
            {
                "id": "one",
                "start": "2030-01-02T00:00:00Z",
                "end": "2030-01-05T00:00:00Z",
            }
        ],
        has_value=True,
    )
    coordinator = calendar_coordinator(hass, (periods,))
    entities = [BoschBuderusHolidayCalendar(coordinator) for _ in range(3)]
    parsed = []
    original = calendar.parse_holiday_state

    def counting(*args, **kwargs):
        parsed.append(1)
        return original(*args, **kwargs)

    seen = []

    def listener():
        assert coordinator.pass_memo is not None
        seen.extend(
            (entity.available, entity.event, entity._state) for entity in entities
        )

    remove = coordinator.async_add_listener(listener)
    with patch.object(calendar, "parse_holiday_state", counting):
        coordinator.async_update_listeners()
        # One parse of the shown and one of the current readings for all.
        assert len(parsed) == 2
        assert len({id(state) for *_, state in seen}) == 1
        assert coordinator.pass_memo is None
        # Outside a pass every question is worked out again.
        assert entities[0]._state == entities[0]._state
        assert len(parsed) == 4
    remove()  # no refresh timer stays behind


class _Lifecycle:
    def __init__(self):
        self.unloads = []

    def async_on_unload(self, callback):
        self.unloads.append(callback)


class _DiscoveryCoordinator:
    def __init__(self, data):
        self.data = data
        self.listeners = []
        self.stored = {}

    def async_add_listener(self, listener):
        self.listeners.append(listener)
        return lambda: None

    def stored_resources(self):
        return self.stored

    def pass_(self):
        for listener in self.listeners:
            listener()


def _fake_entity(shown, built):
    class Fake:
        def __init__(self, coordinator, root):
            self.root = root
            built.append(root)

        @property
        def available(self):
            return shown.get(self.root, False)

    return Fake


@pytest.mark.parametrize("platform", ["zone", "water_heater"])
def test_a_circuit_not_shown_yet_is_not_built_again_on_every_pass(
    monkeypatch, platform
):
    from custom_components.bosch_buderus_heating import (
        pointt_water_heater,
        zone_climate,
    )

    shown, built, added = {}, [], []
    if platform == "zone":
        root = "/zones/zone1"
        paths = [f"{root}/heating/operationMode", "/gateway/x"]
        monkeypatch.setattr(zone_climate, "ZoneClimate", _fake_entity(shown, built))
        monkeypatch.setattr(
            zone_climate, "context_of", lambda c: SimpleNamespace(rrc_plant=False)
        )
        track = zone_climate.track_zone_climates
    else:
        root = "/dhwCircuits/dhw1"
        paths = [f"{root}/operationMode", "/gateway/x"]
        monkeypatch.setattr(
            pointt_water_heater, "PointTWaterHeater", _fake_entity(shown, built)
        )
        track = pointt_water_heater.track_pointt_water_heaters
    coordinator = _DiscoveryCoordinator(dict.fromkeys(paths))
    track(_Lifecycle(), coordinator, added.extend)
    for _ in range(5):
        coordinator.pass_()
    # One probe for the circuit, never a new one while it stays unavailable.
    assert built == [root] and not added
    shown[root] = True
    coordinator.pass_()
    assert [entity.root for entity in added] == [root]
    count = len(built)
    coordinator.pass_()
    assert len(built) == count and len(added) == 1


# ------------------------------------------------------------------ X106
_HUGE = 10**400


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (21, 21.0),
        (-3.5, -3.5),
        (True, None),
        (float("nan"), None),
        (float("inf"), None),
        (_HUGE, None),
        ("21", None),
        (None, None),
    ],
)
def test_one_number_check_for_every_reading(value, expected):
    from custom_components.bosch_buderus_heating.numbers import (
        finite,
        finite_number,
    )

    assert finite_number(value) == expected
    assert finite(value) is (expected is not None)


@pytest.mark.parametrize(
    ("value", "limit", "expected"),
    [
        ("21.5", None, 21.5),
        (" 7 ", None, 7.0),
        ("nan", None, None),
        ("1e400", None, None),
        ("", None, None),
        ("x" * 33, 32, None),
        ("1" * 32, 32, float("1" * 32)),
        (_HUGE, None, None),
        (False, None, None),
        (3, 32, 3.0),
    ],
)
def test_a_number_as_text_follows_the_same_check(value, limit, expected):
    from custom_components.bosch_buderus_heating.numbers import (
        finite_number_or_text,
    )

    assert finite_number_or_text(value, max_length=limit) == expected


def test_a_whole_number_beyond_a_float_is_no_value_in_any_helper():
    """Each former copy of the check now gives None instead of an error."""
    from custom_components.bosch_buderus_heating import (
        aircon_program_rules,
        rrc_system_entities,
        tbso_hours,
        wallbox,
        wallbox_history,
        wallbox_leaves,
    )
    from custom_components.bosch_buderus_heating.bacon import dhw, rac_energy, rac_live
    from custom_components.bosch_buderus_heating.recordings import parse

    for helper in (
        aircon_program_rules._number,
        rrc_system_entities._number,
        tbso_hours._finite,
        wallbox._number,
        wallbox_history._number,
        wallbox_leaves._finite,
        dhw._number,
        rac_live._finite,
        parse._number,
    ):
        assert helper(_HUGE) is None, helper
    assert rac_energy._number(_HUGE, 1.5) == 1.5
    # The rules of each place stay: text and the sign as before.
    assert wallbox._number("12.5") == 12.5
    assert wallbox._number("-1") is None
    assert wallbox_history._number(-1) is None
    assert wallbox_leaves._finite("-1") == -1.0
    assert dhw._number(45) == 45 and type(dhw._number(45)) is int


@pytest.mark.parametrize(
    "text",
    [
        b'{"value": 21, "value": 85}',
        b'{"a": [{"id": 1, "id": 1}]}',
        '{"x": {"y": 1, "y": 2}}',
    ],
)
def test_an_answer_naming_a_key_twice_is_refused_like_locally(text):
    from custom_components.bosch_buderus_heating.json_answer import (
        JsonAnswerError,
        load_answer,
    )
    from custom_components.bosch_buderus_heating.local_api.errors import (
        LocalResourceError,
    )
    from custom_components.bosch_buderus_heating.local_api.json import load_json

    with pytest.raises(JsonAnswerError, match="duplicate_key"):
        load_answer(text)
    with pytest.raises(LocalResourceError):
        load_json(text if isinstance(text, bytes) else text.encode())


def test_an_answer_with_distinct_keys_reads_as_before():
    from custom_components.bosch_buderus_heating.json_answer import load_answer

    assert load_answer(b'{"a": 1, "b": {"a": 2}, "c": [{"a": 3}, {}]}') == {
        "a": 1,
        "b": {"a": 2},
        "c": [{"a": 3}, {}],
    }


@pytest.mark.usefixtures("socket_enabled")
@pytest.mark.parametrize("way", [pytest.param("token", id="sign_in"), "list"])
async def test_a_budget_closed_while_stopping_sends_nothing_on_both_ways(
    budget, auth_gateway, certificates, monkeypatch, way
):
    """17-06: Home Assistant stops while a sign-in request starts."""
    from unittest.mock import AsyncMock

    from custom_components.bosch_buderus_heating import local_auth
    from custom_components.bosch_buderus_heating.local_auth import (
        AuthProblem,
        AuthState,
        request_local_token,
    )
    from custom_components.bosch_buderus_heating.local_budget import (
        LocalBudgetError,
    )
    from tests.test_local_auth import LABEL

    calls, _, binding = await auth_gateway()

    async def closed(*args, **kwargs):
        raise LocalBudgetError("local_budget_closed")

    monkeypatch.setattr(budget, "start_http", closed)
    if way == "token":
        persist = AsyncMock()
        outcome = await request_local_token(
            CONTEXT,
            LABEL,
            binding,
            is_current=lambda: True,
            on_response=persist,
            budget=budget,
        )
        assert outcome.state == AuthState.NOT_SENT
        assert outcome.problem == AuthProblem.BUDGET_BUSY
        persist.assert_awaited_once_with(outcome)
    else:
        async with budget.slot(is_current=lambda: True, active_reserve=5) as lease:
            reply = await local_auth._bearer_exchange(
                CONTEXT,
                "token",
                binding,
                path="/auth/token",
                form=None,
                is_current=lambda: True,
                budget=budget,
                lease=lease,
            )
        assert not reply.sent and reply.problem == AuthProblem.BUDGET_BUSY
    assert not calls


_PACKAGE = Path(__file__).parents[1] / "custom_components" / "bosch_buderus_heating"
_COORDINATOR_MODULES = (
    "capabilities.py",
    "coordinator.py",
    "managed_pointt.py",
    "managed_local_plant.py",
    "managed_open_web_api.py",
    "icom_plant.py",
)


def _read_by_name() -> dict[str, list[str]]:
    """Every ``getattr(coordinator, "name", …)`` of the package, by name."""
    found: dict[str, list[str]] = {}
    for path in _PACKAGE.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "getattr"
                and len(node.args) >= 2
                and isinstance(node.args[1], ast.Constant)
                and isinstance(node.args[1].value, str)
                and (
                    (
                        isinstance(node.args[0], ast.Name)
                        and node.args[0].id == "coordinator"
                    )
                    or (
                        isinstance(node.args[0], ast.Attribute)
                        and node.args[0].attr == "coordinator"
                    )
                )
            ):
                found.setdefault(node.args[1].value, []).append(
                    f"{path.relative_to(_PACKAGE)}:{node.lineno}"
                )
    return found


def _coordinator_members() -> set[str]:
    """The members the coordinator classes define (class or instance)."""
    from homeassistant.helpers.update_coordinator import DataUpdateCoordinator

    members = {name for name in dir(DataUpdateCoordinator)}
    members |= {"hass", "config_entry", "data"}  # set in its constructor
    for name in _COORDINATOR_MODULES:
        tree = ast.parse((_PACKAGE / name).read_text(encoding="utf-8"))
        for cls in (n for n in tree.body if isinstance(n, ast.ClassDef)):
            for node in ast.walk(cls):
                if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
                    members.add(node.name)
                elif isinstance(node, ast.AnnAssign) and isinstance(
                    node.target, ast.Name
                ):
                    members.add(node.target.id)
                elif isinstance(node, ast.Assign):
                    members |= {t.id for t in node.targets if isinstance(t, ast.Name)}
                if isinstance(node, ast.Attribute) and (
                    isinstance(node.value, ast.Name) and node.value.id == "self"
                ):
                    members.add(node.attr)
    return members


def test_every_member_read_by_name_is_a_listed_coordinator_member():
    """17-07: a renamed member cannot switch a feature off unnoticed."""
    from custom_components.bosch_buderus_heating.coordinator_view import (
        VIEW_MEMBERS,
    )

    read = _read_by_name()
    assert read, "the scan found nothing"
    assert set(read) <= VIEW_MEMBERS, {
        name: places for name, places in read.items() if name not in VIEW_MEMBERS
    }
    missing = VIEW_MEMBERS - _coordinator_members()
    assert not missing, missing


@pytest.mark.parametrize(
    ("path", "subkey", "key"),
    [
        (
            "/heatingCircuits/hc1/operationMode",
            None,
            "heatingCircuits:hc1:operationMode",
        ),
        (
            "/system/sensors/temperatures/outdoor_t1",
            None,
            "system:sensors:temperatures:outdoor_t1",
        ),
        ("/heatSources/emon/total", "compressor", "heatSources:emon:total:compressor"),
        ("dhwCircuits/dhw1/", "", "dhwCircuits:dhw1"),
    ],
)
def test_the_key_of_a_unique_id_keeps_its_form(path, subkey, key):
    """17-08: the key every platform builds its unique IDs from."""
    from custom_components.bosch_buderus_heating import number, select, sensor, switch
    from custom_components.bosch_buderus_heating.entity_keys import semantic_key

    assert semantic_key(path, subkey) == key
    # Until the sensor platform takes it from entity_keys as well, its own
    # copy must give the very same keys.
    assert sensor._semantic_key(path, subkey) == key
    for platform in (number, select, switch):
        assert platform._semantic_key is semantic_key


def test_the_removed_registry_entries_are_used_only_while_the_registry_keeps_them():
    """19-04: a release without ``deleted_entities`` only loses the restore."""
    from unittest.mock import Mock

    from custom_components.bosch_buderus_heating.ha_compat import (
        deleted_entity,
        forget_deleted_entity,
    )

    key = ("sensor", "bosch_buderus_heating", "gw:local:x")
    without = Mock(spec=["async_schedule_save"])
    assert deleted_entity(without, key) is None
    forget_deleted_entity(without, key)
    without.async_schedule_save.assert_not_called()

    kept = object()
    registry = Mock(spec=["deleted_entities", "async_schedule_save"])
    registry.deleted_entities = {key: kept}
    assert deleted_entity(registry, key) is kept
    assert deleted_entity(registry, ("sensor", "x", "y")) is None
    forget_deleted_entity(registry, key)
    assert registry.deleted_entities == {}
    registry.async_schedule_save.assert_called_once()
