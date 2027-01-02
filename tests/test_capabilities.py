"""What a gateway and a plant view can do (plan 3.5, package R8).

R8-S01 freezes, before the refactor, the flags of every coordinator class and
the refusal of the actions only the cloud carries out
(tests/fixtures/capabilities/view_flags_before_r8.json, recorded with the
code before R8); the flags are read the way the other modules read them,
with ``getattr(view, name, False)``. The other tests check the capabilities
themselves, the guards that ask ``offers()``, ``blocked_by_access`` and the
architecture rule R-4 (AR-04). Every value is synthetic.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError

from custom_components.bosch_buderus_heating import (
    coordinator,
    icom_plant,
    managed_aircon,
    managed_local_plant,
    managed_pointt,
    managed_wallbox,
)
from custom_components.bosch_buderus_heating.access_types import ACCESS_TYPES
from custom_components.bosch_buderus_heating.capabilities import (
    APP_GATEWAY,
    APP_VIEW,
    GATEWAY_TREE_VIEW,
    LOCAL_READINGS_VIEW,
    AccessBlock,
    GatewayCapabilities,
    ViewCapabilities,
    capable_coordinators,
    view_capabilities,
)
from custom_components.bosch_buderus_heating.cloud_only_actions import (
    refuse_unless,
    refuse_without_cloud,
)
from custom_components.bosch_buderus_heating.heating_climate import (
    HeatingCircuitClimate,
)
from custom_components.bosch_buderus_heating.pointt import Gateway
from custom_components.bosch_buderus_heating.variable_tariff import (
    TARIFF_ENABLE_PATH,
    tariff_locks_write,
)
from custom_components.bosch_buderus_heating.write_policies import (
    GENERIC_CONTEXT,
    ControlContext,
)
from custom_components.bosch_buderus_heating.writes import assess_control
from tests.helpers.write_contract import ContractGateway, contract_coordinator
from tests.test_heating_controls import scalar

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
    marked.view_capabilities = replace(
        marked.view_capabilities, switched_off_cloud=True
    )
    found["icom_plant_marked"] = _report(marked)
    marked.view_capabilities = replace(
        marked.view_capabilities, switched_off_cloud=False
    )
    found["icom_plant_unmarked"] = _report(marked)
    return found


def test_r8_s01_the_view_flags_and_refusals_stay_as_recorded() -> None:
    """R8-S01: the flags of each coordinator class and the refusal of a
    cloud-only action are those recorded before R8."""
    assert observed() == json.loads(FROZEN.read_text("utf-8"))


# ------------------------------------------------------------- capabilities

CIRCUIT = "/heatingCircuits/hc1"
MODE = CIRCUIT + "/operationMode"
MANUAL = CIRCUIT + "/manualRoomSetpoint"
CONTROL_TYPE = CIRCUIT + "/controlType"
ROOM = CIRCUIT + "/roomtemperature"


def _only(*paths: str, writes: tuple[str, ...] | None = None) -> ViewCapabilities:
    """A view whose access offers only these paths (and writes ``writes``)."""
    return ViewCapabilities(
        gateway=GatewayCapabilities(
            paths_read=frozenset(paths),
            paths_write=None if writes is None else frozenset(writes),
        )
    )


def test_r8_s02_the_app_offers_what_is_known_and_a_set_offers_its_paths() -> None:
    """R8-S02: the app cloud offers and writes every known path; a gateway
    with a path list offers only those and writes only the listed ones; a
    readable path it does not write is blocked by the access."""
    assert APP_GATEWAY.offers(MODE) and APP_GATEWAY.writes(MODE)
    assert APP_VIEW.offers(CONTROL_TYPE) and APP_VIEW.blocked_by_access(MODE) is None
    view = _only(MODE, MANUAL, writes=(MANUAL,))
    assert view.offers(MODE) and view.offers(MANUAL)
    assert not view.offers(CONTROL_TYPE)
    assert view.gateway.writes(MANUAL) and not view.gateway.writes(MODE)
    assert view.blocked_by_access(MODE) is AccessBlock.ACCESS_KIND
    assert view.blocked_by_access(MANUAL) is None
    # A path not offered at all is not blocked: there is nothing to show.
    assert view.blocked_by_access(CONTROL_TYPE) is None
    assert view.gateway.offered({MODE: 1, CONTROL_TYPE: 2}) == {MODE: 1}
    assert APP_GATEWAY.offered({MODE: 1, CONTROL_TYPE: 2}) == {MODE: 1, CONTROL_TYPE: 2}
    assert AccessBlock.ACCESS_KIND == "blocked_by_access"


def test_r8_s02_the_views_carry_the_functions_of_their_account() -> None:
    """R8-S02: a view without a cloud account carries no function; the app
    view and the read-only local view are not restricted; a cloud account
    that lacks a function (later kinds, from the registry) lacks only that."""
    assert APP_VIEW.carries() and APP_VIEW.carries("holidays")
    assert not GATEWAY_TREE_VIEW.carries() and GATEWAY_TREE_VIEW.without_cloud
    assert not GATEWAY_TREE_VIEW.lacks("holidays")
    assert LOCAL_READINGS_VIEW.carries() and not LOCAL_READINGS_VIEW.without_cloud
    row = next(iter(ACCESS_TYPES.values()))
    account = replace(APP_VIEW, account_features=frozenset(row.account_features))
    assert account.carries("holidays") and not account.lacks("holidays")
    narrow = replace(APP_VIEW, account_features=frozenset({"signals"}))
    assert narrow.lacks("holidays") and not narrow.carries("holidays")
    assert narrow.carries() and narrow.carries("signals")


def test_r8_s03_the_flags_of_a_coordinator_come_from_its_capabilities() -> None:
    """R8-S03: a coordinator sets only its capabilities; every flag the
    other modules read is derived from them, and a flag cannot be assigned
    (W2 close-out: the setters are gone, Plan 3.5)."""
    view = object.__new__(coordinator.BoschBuderusDataUpdateCoordinator)
    assert view.view_capabilities is APP_VIEW
    view.view_capabilities = LOCAL_READINGS_VIEW
    assert view.read_only_view and not view.reads_gateway_tree
    assert not view.without_cloud and not view.for_switched_off_cloud
    view.view_capabilities = replace(GATEWAY_TREE_VIEW, switched_off_cloud=True)
    assert view.reads_gateway_tree and view.without_cloud
    assert view.for_switched_off_cloud and not view.read_only_view
    view.view_capabilities = replace(view.view_capabilities, switched_off_cloud=False)
    assert view.view_capabilities == GATEWAY_TREE_VIEW
    for flag in FLAG_NAMES:
        with pytest.raises(AttributeError):
            setattr(view, flag, True)
    assert view.view_capabilities == GATEWAY_TREE_VIEW
    restricted = _only(MODE)
    view.view_capabilities = restricted
    assert view.offers(MODE) and not view.offers(CONTROL_TYPE)
    assert view_capabilities(view) is restricted
    assert view_capabilities(SimpleNamespace(without_cloud=True)) is APP_VIEW
    assert managed_local_plant.LocalPlantCoordinator.view_capabilities is (
        LOCAL_READINGS_VIEW
    )
    assert icom_plant.IcomPlantCoordinator.view_capabilities is GATEWAY_TREE_VIEW


async def test_r8_s03_the_write_context_carries_the_view(hass: HomeAssistant) -> None:
    """R8-S03: the write context of a coordinator holds its capabilities;
    the app keeps the plain context, and a context equals the one of a plant
    shown otherwise."""
    gateway = ContractGateway(scalar(MODE, "manual", options=("manual", "auto")))
    plant = contract_coordinator(hass, gateway)
    assert plant.control_context() is GENERIC_CONTEXT
    plant.view_capabilities = _only(MODE)
    context = plant.control_context()
    assert context.capabilities is plant.view_capabilities
    assert context == GENERIC_CONTEXT and hash(context) == hash(GENERIC_CONTEXT)
    plant.view_capabilities = APP_VIEW
    assert plant.control_context().capabilities is APP_VIEW


def _climate(hass: HomeAssistant, control_type: str = "room") -> Any:
    gateway = ContractGateway(
        scalar(MODE, "manual", options=("off", "manual", "auto")),
        scalar(MANUAL, 20),
        scalar(ROOM, 21, writable=False),
        scalar(CONTROL_TYPE, control_type, writable=False),
    )
    plant = contract_coordinator(hass, gateway)
    entity = HeatingCircuitClimate(plant, CIRCUIT)
    entity.hass = hass
    return gateway, plant, entity


async def test_r8_s04_a_guard_the_access_does_not_offer_counts_as_never_reported(
    hass: HomeAssistant,
) -> None:
    """R8-S04 (INV-24, F-31): the control type guard of the climate reads a
    path the active access does not offer like one the circuit never
    reported: a change in manual goes through without it; under the app the
    guard still refuses a control type changed since it was shown."""
    gateway, plant, entity = _climate(hass)
    gateway.state[CONTROL_TYPE] = scalar(CONTROL_TYPE, "external", writable=False)
    assert entity._control_type_guard() == (plant.resources[CONTROL_TYPE],)
    with pytest.raises(HomeAssistantError):
        await entity.async_set_temperature(temperature=22)
    assert gateway.sent == []
    plant.view_capabilities = _only(MODE, MANUAL, ROOM)
    assert entity._control_type_guard() == ()
    await entity.async_set_temperature(temperature=22)
    assert [(item.path, item.value) for item in gateway.sent] == [(MANUAL, 22)]


def test_r8_s05_the_expected_parts_are_those_the_access_offers() -> None:
    """R8-S05: the parts of the inventory the coordinator expects are
    filtered once by ``offers()``; the search for missing parts, the missing
    controls and the not-found logic take them from there."""
    view = object.__new__(coordinator.BoschBuderusDataUpdateCoordinator)
    view.gateway = Gateway("gateway-1")
    stored = {MODE: "mode", CONTROL_TYPE: "type"}
    view.inventory = SimpleNamespace(expected=lambda gateway_id, origin: dict(stored))
    assert view._expected_resources() == stored
    view.view_capabilities = _only(MODE)
    assert view._expected_resources() == {MODE: "mode"}
    view.inventory = None
    assert view._expected_resources() == {}


def test_r8_s06_blocked_by_access_leaves_the_choice_of_the_policy_alone() -> None:
    """R8-S06: ``blocked_by_access`` is empty for the app cloud and names
    the access for a readable path it does not write; the policy, the
    rejection and the options stay those of the plain assessment."""
    resource = scalar(MODE, "manual", options=("off", "manual", "auto"))
    plain = assess_control(resource, GENERIC_CONTEXT)
    assert plain.blocked_by_access is None and plain.eligible
    assert assess_control(resource).blocked_by_access is None
    context = ControlContext(capabilities=_only(MODE, writes=()))
    blocked = assess_control(resource, context)
    assert blocked.blocked_by_access is AccessBlock.ACCESS_KIND
    assert replace(blocked, blocked_by_access=None) == plain
    writable = ControlContext(capabilities=_only(MODE, writes=(MODE,)))
    assert assess_control(resource, writable) == plain


def test_r8_s07_dialogs_and_actions_ask_the_view() -> None:
    """R8-S07: the coordinators of the dialogs leave out only a view whose
    cloud account lacks the function; a view without any cloud account
    stays (its dialog or action names the missing cloud account), and the
    actions refuse it as before."""
    app = object.__new__(coordinator.BoschBuderusDataUpdateCoordinator)
    tree = object.__new__(coordinator.BoschBuderusDataUpdateCoordinator)
    tree.view_capabilities = GATEWAY_TREE_VIEW
    narrow = object.__new__(coordinator.BoschBuderusDataUpdateCoordinator)
    narrow.view_capabilities = replace(APP_VIEW, account_features=frozenset({"x"}))
    double = SimpleNamespace()
    every = (app, tree, narrow, double)
    assert capable_coordinators(every) == every
    assert capable_coordinators(every, "holidays") == (app, tree, double)
    for view in (app, narrow, double):
        refuse_unless(view)
    refuse_unless(narrow, "x")
    with pytest.raises(ServiceValidationError) as raised:
        refuse_unless(narrow, "holidays")
    assert raised.value.translation_key == "action_needs_cloud_account"
    with pytest.raises(ServiceValidationError) as raised:
        refuse_without_cloud(tree)
    assert raised.value.translation_key == "action_needs_cloud_account"


def test_r8_s08_the_tariff_guard_asks_whether_the_access_offers_it() -> None:
    """R8-S08: the tariff guard of an iCom write is left out when the active
    access does not offer the tariff switch."""
    path = next(
        candidate
        for candidate in (MANUAL, MODE, "/dhwCircuits/dhw1/operationMode")
        if tariff_locks_write(candidate)
    )
    tariff = scalar(TARIFF_ENABLE_PATH, "on", options=("on", "off"))
    view = object.__new__(coordinator.BoschBuderusDataUpdateCoordinator)
    view.data = {}
    view.resources = {TARIFF_ENABLE_PATH: tariff}
    icom = ControlContext(icom=True)
    assert view._tariff_guard(path, icom) is tariff
    view.view_capabilities = _only(path)
    assert view._tariff_guard(path, icom) is None


# ------------------------------------------------------------------- AR-04

PACKAGE = ROOT / "custom_components" / "bosch_buderus_heating"
PLATFORMS = (
    "binary_sensor",
    "button",
    "calendar",
    "climate",
    "date",
    "event",
    "fan",
    "humidifier",
    "number",
    "select",
    "sensor",
    "switch",
    "text",
    "time",
    "update",
    "water_heater",
)
# R-4: the coordinator, the entities and the write path.
R4_SCOPE = tuple(
    sorted(
        {path.name for path in PACKAGE.glob("coordinator*.py")}
        | {path.name for path in PACKAGE.glob("write*.py")}
        | {f"{name}.py" for name in PLATFORMS}
        | {
            "aircon_climate.py",
            "capabilities.py",
            "control.py",
            "heating_climate.py",
            "pointt_water_heater.py",
            "rrc_climate.py",
            "zone_climate.py",
        }
    )
)
# A class of a provider (its client, connection, source or session).
PROVIDER_CLASS = re.compile(
    r"(Client|Connection|Source|Session|Account|Provider|Driver|Transport)$"
)
# The registry's questions about a kind of access.
KIND_QUESTIONS = frozenset(
    {
        "access_type",
        "adapter_type",
        "forgettable_adapter",
        "inventory_family",
        "is_cloud_kind",
        "is_heating_cloud",
        "reauthenticates",
    }
)
# The classes with a run loop: the neutral cloud source and the local sources.
RUN_ALLOWED = frozenset(
    {
        "managed_cloud_source.py:ManagedCloudSource",
        "managed_local.py:LocalSource",
        "icom_source.py:IcomSource",
    }
)
# Today's other classes with a method ``run``: a frozen list that only shrinks.
RUN_FROZEN = frozenset(
    {
        # The account of the devices beside the heating plants.
        "bacon/session.py:BaconAccount",
        "managed_bacon.py:BaconSource",
        # The protocol a source fulfils, and the update pump of a source.
        "connection_runtime.py:SourceDriver",
        "managed_updates.py:SourceUpdates",
        # Not a runtime loop: renames entity IDs once.
        "entity_id_names.py:EntityIdNames",
    }
)


def _tree(rel: str) -> ast.Module:
    return ast.parse((PACKAGE / rel).read_text(encoding="utf-8"), filename=rel)


def r4_branches(scope: tuple[str, ...] = R4_SCOPE) -> list[str]:
    """Each place in the scope of R-4 that branches on the kind of access or
    on a provider class, or imports the Open Web API."""
    values = {
        value
        for access in ACCESS_TYPES.values()
        for value in (access.kind, *access.adapters)
    }
    found: list[str] = []
    for rel in scope:
        for node in ast.walk(_tree(rel)):
            where = f"{rel}:{getattr(node, 'lineno', 0)}"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                # A question asked through its module (access_types.is_cloud_kind).
                if node.func.attr in KIND_QUESTIONS:
                    found.append(f"{where} asks {node.func.attr}")
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id in KIND_QUESTIONS:
                    found.append(f"{where} asks {node.func.id}")
                if node.func.id == "isinstance" and len(node.args) == 2:
                    kinds = node.args[1]
                    items = kinds.elts if isinstance(kinds, ast.Tuple) else [kinds]
                    for item in items:
                        name = getattr(item, "id", None) or getattr(item, "attr", "")
                        if PROVIDER_CLASS.search(name):
                            found.append(f"{where} isinstance {name}")
            elif isinstance(node, ast.Compare):
                parts: list[ast.expr] = []
                for part in (node.left, *node.comparators):
                    # The items of ``x in ("pointt", …)`` count one by one.
                    if isinstance(part, ast.Tuple | ast.Set | ast.List):
                        parts.extend(part.elts)
                    else:
                        parts.append(part)
                # A ``.kind`` against a literal of no access kind is another
                # kind (a softener's capability, say); a literal kind counts
                # by its value below.
                literal = any(isinstance(part, ast.Constant) for part in parts)
                seen: list[str] = []
                for part in parts:
                    if isinstance(part, ast.Attribute) and part.attr == "adapter":
                        seen.append(f"{where} compares an adapter")
                    elif (
                        isinstance(part, ast.Attribute)
                        and part.attr == "kind"
                        and not literal
                    ):
                        seen.append(f"{where} compares a kind")
                    elif isinstance(part, ast.Name) and part.id in (
                        "CLOUD_KIND",
                        "LOCAL_KIND",
                    ):
                        seen.append(f"{where} compares {part.id}")
                    elif isinstance(part, ast.Constant) and part.value in values:
                        seen.append(f"{where} compares {part.value!r}")
                found.extend(dict.fromkeys(seen))
            elif (
                isinstance(node, ast.ImportFrom)
                and (
                    "open_web_api" in (node.module or "")
                    # from . import open_web_api
                    or any("open_web_api" in alias.name for alias in node.names)
                )
            ) or (
                isinstance(node, ast.Import)
                and any("open_web_api" in alias.name for alias in node.names)
            ):
                found.append(f"{where} imports open_web_api")
    return found


def run_loops() -> frozenset[str]:
    """Every class of the integration that defines a method ``run``."""
    found: set[str] = set()
    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(PACKAGE).as_posix()
        for node in ast.walk(_tree(rel)):
            if isinstance(node, ast.ClassDef) and any(
                isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef)
                and item.name == "run"
                for item in node.body
            ):
                found.add(f"{rel}:{node.name}")
    return frozenset(found)


def test_ar04_the_coordinator_entities_and_writes_never_branch_on_the_kind() -> None:
    """AR-04 (R-4): the coordinator, the entities and the write path never
    branch on the kind of access or a provider class, and no platform
    imports the Open Web API."""
    assert r4_branches() == []


def test_ar04_one_cloud_run_loop() -> None:
    """AR-04 (R-4): besides the neutral cloud source and the local sources
    no class defines a run loop; today's other places only go away."""
    loops = run_loops()
    assert loops >= RUN_ALLOWED
    assert loops - RUN_ALLOWED <= RUN_FROZEN, sorted(loops - RUN_ALLOWED - RUN_FROZEN)


def test_ar04_the_lint_sees_each_branch_on_the_kind(tmp_path: Path) -> None:
    """AR-04: the lint finds each kind of branch it looks for (a probe file
    beside the package, read like one of it)."""
    probe = tmp_path / "probe.py"
    probe.write_text(
        "from .open_web_api import x\n"
        "def f(binding, client, kind):\n"
        "    if binding.adapter == 'pointt' or kind == CLOUD_KIND:\n"
        "        return isinstance(client, PointTClient) or is_cloud_kind(kind)\n",
        encoding="utf-8",
    )
    found = " ".join(r4_branches((str(probe),)))
    for expected in (
        "imports open_web_api",
        "compares an adapter",
        "compares 'pointt'",
        "compares CLOUD_KIND",
        "isinstance PointTClient",
        "asks is_cloud_kind",
    ):
        assert expected in found, expected


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("from . import open_web_api\n", "imports open_web_api"),
        (
            "import custom_components.bosch_buderus_heating.open_web_api\n",
            "imports open_web_api",
        ),
        (
            "def f(b):\n    return b.adapter_name in ('icom', 'pointt')\n",
            "compares 'pointt'",
        ),
        ("def f(k):\n    return access_types.is_cloud_kind(k)\n", "asks is_cloud_kind"),
        ("def f(c, other):\n    return c.kind == other.kind\n", "compares a kind"),
    ],
    ids=["relative_import", "absolute_import", "tuple", "module_question", "kind"],
)
def test_ar04_the_lint_sees_the_other_forms_of_r4(
    tmp_path: Path, source: str, expected: str
) -> None:
    """AR-04 (RV-R8 W1): the lint also finds the relative and the absolute
    import of the Open Web API, a value inside ``x in (…)``, a question asked
    through its module and a comparison of a kind; a probe with only neutral
    code finds nothing."""
    probe = tmp_path / "probe.py"
    probe.write_text(source, encoding="utf-8")
    found = [item.split(" ", 1)[1] for item in r4_branches((str(probe),))]
    assert found == [expected]
    neutral = tmp_path / "neutral.py"
    neutral.write_text(
        "from . import capabilities\n"
        "def f(c, view):\n"
        "    return c.name in ('a', 'b') or view.offers('/x') or c.size == 2\n",
        encoding="utf-8",
    )
    assert r4_branches((str(neutral),)) == []


# The flags derived from the capabilities: no module sets them (Plan 3.5);
# the runtime clears a view's mark through its capabilities (P85).
FLAG_NAMES = frozenset(
    {"read_only_view", "reads_gateway_tree", "without_cloud", "for_switched_off_cloud"}
)
FLAG_SETTERS: dict[str, int] = {}


def test_r8_s09_no_module_sets_a_derived_flag() -> None:
    """R8-S09: the flags are only derived (Plan 3.5); a class or an instance
    sets ``view_capabilities``, never a flag itself."""
    found: dict[str, int] = {}
    for path in sorted(PACKAGE.rglob("*.py")):
        rel = path.relative_to(PACKAGE).as_posix()
        if rel == "capabilities.py":
            continue
        for node in ast.walk(_tree(rel)):
            targets: list[ast.expr] = []
            if isinstance(node, ast.Assign):
                targets = list(node.targets)
            elif isinstance(node, ast.AugAssign) or (
                # A bare annotation (the protocol of the members) sets nothing.
                isinstance(node, ast.AnnAssign) and node.value is not None
            ):
                targets = [node.target]
            for target in targets:
                name = (
                    target.attr
                    if isinstance(target, ast.Attribute)
                    else getattr(target, "id", None)
                )
                if name in FLAG_NAMES:
                    found[rel] = found.get(rel, 0) + 1
    assert found == FLAG_SETTERS
