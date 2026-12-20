"""LAT01 C, corrections: one entity per path (the local one first), the
reserve of the proposal, the burner of a hybrid system, values not read yet
and the values "Use local values for existing entities" would add."""

from __future__ import annotations

import pytest

from custom_components.bosch_buderus_heating import connection_status
from custom_components.bosch_buderus_heating.local_fast import (
    BOILER_PROPOSAL,
    HEAT_PUMP_PROPOSAL,
    HYBRID_BURNER,
    RESERVE_PROPOSAL,
    fast_choice,
    path_eligible,
    propose,
)
from custom_components.bosch_buderus_heating.local_polling.policy import FAST_LIMIT
from tests.test_lat01c_fast import _gave, request
from tests.test_managed_local import prepared as prepared

POWER = "/heatSources/compressor/powerElecActual"
MODULATION = "/heatSources/actualModulation"
SPEED = "/heatSources/hs1/refrigerant/compressorActualSpeed"
STATUS = "/heatSources/hs1/refrigerant/status"
HEATER = "/heatSources/Source/eHeater/status"
HEATER_POWER = "/heatSources/eHeater/powerElecActual"
SUPPLY = "/heatSources/actualSupplyTemperature"
RETURN = "/heatSources/returnTemperature"
TC1 = "/heatSources/additionalHeater/flowTemp"
TC3 = "/heatSources/hs1/supplyFlowCondenserTemp"
FLAME = "/heatSources/flameStatus"
FLOW = "/heatSources/hs1/pumpVolumeFlow"
PUMP = "/heatSources/hs1/refrigerant/heatCarrierPumpSpeed"
HOT_GAS = "/heatSources/hs1/refrigerant/hotGasTemp"
FAN = "/heatSources/hs1/oduFanSpeed"
TL2 = "/heatSources/sensors/evaporatorTemp_tl2"
RESERVE = [FLOW, PUMP, HOT_GAS, FAN, TL2]
# The usual plant with cloud and local access (#111, #81): the table gives
# 9 values (the compressor speed is disabled), one place is free.
NINE = [POWER, MODULATION, STATUS, HEATER, HEATER_POWER, SUPPLY, RETURN, TC1, TC3]


# ------------------------------------------------------------- proposal


def test_the_reserve_holds_live_data_points_only():
    for forms in RESERVE_PROPOSAL:
        for template in forms:
            assert path_eligible(template.replace("{hs}", "hs1")), template


def test_free_places_are_filled_from_the_reserve_in_its_order():
    assert propose([*NINE, *RESERVE]) == [*NINE, FLOW]
    # Four table values (cloud and local access, local values off): six
    # places from the reserve, in its order, each form once.
    four = [POWER, STATUS, HEATER_POWER, TC1]
    assert propose([*four, *reversed(RESERVE)]) == [*four, *RESERVE]
    # Two heat sources: hs1 before hs2 within a rank.
    second = "/heatSources/hs2/pumpVolumeFlow"
    assert propose([POWER, second, FLOW]) == [POWER, FLOW, second]
    # A full table leaves no place.
    full = [*NINE, SPEED]
    assert propose([*full, *RESERVE]) == [
        POWER,
        MODULATION,
        SPEED,
        STATUS,
        HEATER,
        HEATER_POWER,
        SUPPLY,
        RETURN,
        TC1,
        TC3,
    ]
    assert len(propose([*full, *RESERVE])) == FAST_LIMIT


def test_a_boiler_keeps_its_table_and_takes_the_reserve_for_free_places():
    boiler = [MODULATION, FLAME, SUPPLY, RETURN]
    assert propose(boiler) == boiler
    assert propose([*boiler, "/heatSources/hs1/pumpVolumeFlow"]) == [*boiler, FLOW]
    assert [forms[0] for forms in BOILER_PROPOSAL] == boiler


def test_a_hybrid_system_proposes_the_burner_after_the_refrigerant_circuit():
    paths = [POWER, MODULATION, STATUS, HEATER, HEATER_POWER, SUPPLY, FLAME, *RESERVE]
    assert propose(paths, hybrid=True) == [
        POWER,
        MODULATION,
        STATUS,
        FLAME,
        HEATER,
        HEATER_POWER,
        SUPPLY,
        *RESERVE[:3],
    ]
    # A heat pump alone reports the flame status too: never proposed.
    assert FLAME not in propose(paths)
    assert propose(paths)[:6] == [
        POWER,
        MODULATION,
        STATUS,
        HEATER,
        HEATER_POWER,
        SUPPLY,
    ]
    # A boiler has it in its table anyway, hybrid or not.
    assert propose([MODULATION, FLAME], hybrid=True) == [MODULATION, FLAME]
    assert HYBRID_BURNER == (FLAME,)
    assert all(FLAME not in forms for forms in HEAT_PUMP_PROPOSAL)


# ------------------------------------------------------------ the choice


def _owned(p):
    """The entry of the prepared plant as a managed entry (only its
    connections are used)."""
    from custom_components.bosch_buderus_heating.managed_entry import ManagedEntry

    owner = ManagedEntry.__new__(ManagedEntry)
    owner.connections = p.runtime
    p.entry.runtime_data = owner
    return p.entry


async def _plant(hass, p, *entities):
    from custom_components.bosch_buderus_heating.entity_use import entity_use
    from tests.test_entity_use import entity, register
    from tests.test_managed_local import ready

    await ready(hass, p)
    use = entity_use(hass, p.entry)
    ids = {}
    for unique_id, path, local, enabled in entities:
        use.note("sensor", entity(unique_id, path, shows_local_reading=local))
        ids[unique_id] = register(
            hass, p.entry, "sensor", unique_id, disabled=not enabled
        )
    use.refresh()
    service = p.runtime.connection_driver("local").sources["local"].service
    return _owned(p), service, ids


def _not_read(service, path):
    """Known to the access, not asked for yet (shortly after a start)."""
    service.inventory.add(request(path), service._clock())
    record = service.inventory.records[path]
    assert not record.confirmed and record.last_attempt is None


async def test_one_entity_per_path_the_local_one_first(hass, prepared):
    from custom_components.bosch_buderus_heating.configuration_management import (
        ConfigurationManagement,
    )

    entry, service, ids = await _plant(
        hass,
        prepared,
        ("000123:a_cloud", MODULATION, False, True),
        ("000123:b_local", MODULATION, True, True),
        ("000123:c_cloud_only", SUPPLY, False, True),
    )
    management = ConfigurationManagement(hass, entry)
    management.set_local_values(management.edit("local"), True)
    for path in (MODULATION, SUPPLY):
        _gave(service, service._clock(), path)
    choice = fast_choice(hass, entry, "local")
    assert choice.candidates == {
        ids["000123:b_local"]: MODULATION,
        ids["000123:c_cloud_only"]: SUPPLY,
    }
    assert choice.selected == [ids["000123:b_local"], ids["000123:c_cloud_only"]]
    # Saved paths open with the local entity as well.
    management.set_local_fast(management.edit("local"), True, [SUPPLY, MODULATION])
    choice = fast_choice(hass, entry, "local")
    assert choice.selected == [ids["000123:c_cloud_only"], ids["000123:b_local"]]


async def test_values_not_read_yet_are_counted_and_a_saved_one_stays(hass, prepared):
    from custom_components.bosch_buderus_heating.configuration_management import (
        ConfigurationManagement,
    )

    entry, service, ids = await _plant(
        hass,
        prepared,
        ("000123:power", POWER, True, True),
        ("000123:status", STATUS, True, True),
        ("000123:flow", FLOW, True, True),
    )
    _gave(service, service._clock(), POWER)
    _not_read(service, STATUS)
    _not_read(service, FLOW)
    choice = fast_choice(hass, entry, "local")
    # Not proposed before the gateway answered them: the page says so.
    assert choice.selected == [ids["000123:power"]]
    assert choice.pending == {STATUS, FLOW}
    # A saved choice is never changed by it: the saved path stays chosen.
    management = ConfigurationManagement(hass, entry)
    management.set_local_fast(management.edit("local"), True, [POWER, STATUS])
    choice = fast_choice(hass, entry, "local")
    assert choice.selected == [ids["000123:power"], ids["000123:status"]]
    assert choice.paths_of(choice.selected) == [POWER, STATUS]
    assert choice.pending == {FLOW} and choice.ignored == {}
    # Once read, it is offered and proposed like any other.
    _gave(service, service._clock(), FLOW)
    management.set_local_fast(management.edit("local"), False, [])
    assert fast_choice(hass, entry, "local").pending == {STATUS}


async def test_a_saved_value_stays_chosen_after_a_restart_until_read(hass, prepared):
    """RV095B2 W1: after a restart a saved value restored from the schedule
    (known, not read again yet) stays chosen and is shown as not read now;
    saving the page keeps it."""
    from custom_components.bosch_buderus_heating.configuration_management import (
        ConfigurationManagement,
    )
    from custom_components.bosch_buderus_heating.local_polling.storage import (
        checkpoint,
        restore,
    )

    entry, service, ids = await _plant(
        hass,
        prepared,
        ("000123:power", POWER, True, True),
        ("000123:status", STATUS, True, True),
    )
    now = service._clock()
    for path in (POWER, STATUS):
        _gave(service, now, path)
    management = ConfigurationManagement(hass, entry)
    management.set_local_fast(management.edit("local"), True, [POWER, STATUS])
    # The restart: the schedule is saved and restored; only POWER answered.
    restore(service.planner, checkpoint(service.planner, now), now)
    _gave(service, now, POWER)
    record = service.inventory.records[STATUS]
    assert record.confirmed and record.invalid and record.last_attempt is None
    choice = fast_choice(hass, entry, "local")
    assert choice.selected == [ids["000123:power"], ids["000123:status"]]
    assert choice.paths_of(choice.selected) == [POWER, STATUS]
    assert choice.unread == {STATUS} and choice.ignored == {}
    # Read again: an ordinary chosen value.
    _gave(service, now, STATUS)
    assert fast_choice(hass, entry, "local").unread == set()


async def test_a_saved_value_the_gateway_does_not_give_now_stays_chosen(hass, prepared):
    """RV095B2 F3: a saved value that answers 404 now stays chosen (shown as
    not read now); the access reads it fast again once it gives a value."""
    from custom_components.bosch_buderus_heating.configuration_management import (
        ConfigurationManagement,
    )
    from custom_components.bosch_buderus_heating.local_read import (
        ReadResult,
        ReadState,
    )

    entry, service, ids = await _plant(
        hass,
        prepared,
        ("000123:power", POWER, True, True),
        ("000123:status", STATUS, True, True),
    )
    now = service._clock()
    for path in (POWER, STATUS):
        _gave(service, now, path)
    management = ConfigurationManagement(hass, entry)
    management.set_local_fast(management.edit("local"), True, [POWER, STATUS])
    item = request(STATUS)
    service.inventory.accept(
        ReadResult(item, ReadState.PATH_ERROR, 404, problem="not_found"), now
    )
    choice = fast_choice(hass, entry, "local")
    assert choice.paths_of(choice.selected) == [POWER, STATUS]
    assert choice.unread == {STATUS} and choice.ignored == {}
    # A path not saved is not offered while the gateway does not give it.
    management.set_local_fast(management.edit("local"), True, [POWER])
    choice = fast_choice(hass, entry, "local")
    assert ids["000123:status"] not in choice.candidates
    assert choice.unread == set()


async def test_a_failed_value_is_not_pending(hass, prepared):
    entry, service, _ids = await _plant(
        hass, prepared, ("000123:status", STATUS, True, True)
    )
    _not_read(service, STATUS)
    service.inventory.records[STATUS].last_attempt = service._clock()
    assert fast_choice(hass, entry, "local").pending == set()


async def test_the_values_local_values_would_add(hass, prepared):
    from custom_components.bosch_buderus_heating.configuration_management import (
        ConfigurationManagement,
    )

    entry, service, _ids = await _plant(
        hass,
        prepared,
        ("000123:modulation", MODULATION, False, True),
        ("000123:supply", SUPPLY, False, True),
        ("000123:return", RETURN, False, False),
        ("000123:power", POWER, True, True),
    )
    for path in (MODULATION, SUPPLY, RETURN, POWER):
        _gave(service, service._clock(), path)
    management = ConfigurationManagement(hass, entry)
    management.set_local_values(management.edit("local"), False)
    choice = fast_choice(hass, entry, "local")
    # Enabled cloud entities of paired readings; not the disabled one.
    assert choice.more_local == {MODULATION, SUPPLY}
    management.set_local_values(management.edit("local"), True)
    choice = fast_choice(hass, entry, "local")
    assert choice.more_local == set()
    assert set(choice.candidates.values()) == {MODULATION, SUPPLY, POWER}


async def test_without_the_choice_of_local_values_nothing_is_added(
    hass, prepared, monkeypatch
):
    from custom_components.bosch_buderus_heating import local_fast

    entry, service, _ids = await _plant(
        hass, prepared, ("000123:modulation", MODULATION, False, True)
    )
    _gave(service, service._clock(), MODULATION)
    monkeypatch.setattr(local_fast, "local_values_enabled", lambda *args: False)
    assert fast_choice(hass, entry, "local").more_local == {MODULATION}
    monkeypatch.setattr(local_fast, "local_values_choice_applies", lambda *args: False)
    assert fast_choice(hass, entry, "local").more_local == set()


async def test_a_hybrid_system_gets_the_burner(hass, prepared, monkeypatch):
    from types import SimpleNamespace

    from custom_components.bosch_buderus_heating import plant_inputs

    entry, service, ids = await _plant(
        hass,
        prepared,
        ("000123:power", POWER, True, True),
        ("000123:flame", FLAME, True, True),
    )
    for path in (POWER, FLAME):
        _gave(service, service._clock(), path)
    # A heat pump: no burner.
    choice = fast_choice(hass, entry, "local")
    assert not choice.hybrid and choice.selected == [ids["000123:power"]]
    # Without a known plant kind, a resource of the hybrid control the
    # access has read marks a hybrid system.
    _gave(service, service._clock(), "/heatSources/hybrid/activeHeatSource")
    choice = fast_choice(hass, entry, "local")
    assert choice.hybrid
    assert choice.selected == [ids["000123:power"], ids["000123:flame"]]
    # A resource of the hybrid control not answered yet says nothing.
    record = service.inventory.records["/heatSources/hybrid/activeHeatSource"]
    record.confirmed = False
    assert not fast_choice(hass, entry, "local").hybrid
    record.confirmed = True
    # The plant model decides when it knows the kind.
    plants = {"kind": "heat_pump"}
    monkeypatch.setattr(
        plant_inputs,
        "current_plant",
        lambda source: SimpleNamespace(
            plant_kind=plants["kind"], hybrid=plants["kind"] == "hybrid"
        ),
    )
    assert not fast_choice(hass, entry, "local").hybrid
    plants["kind"] = "hybrid"
    service.inventory.records.pop("/heatSources/hybrid/activeHeatSource")
    assert fast_choice(hass, entry, "local").hybrid


# ------------------------------------------------------------- the texts


def test_the_status_text_has_no_fast_reads_and_the_menu_entry_names_them(
    monkeypatch,
):
    """The fast reads leave the status text built by the server; the menu
    entry names their state with a translation of its own."""
    import inspect

    source = inspect.getsource(connection_status)
    assert "fast_reason" not in source and "Fast reads" not in source
    states = {"value": None}
    from types import SimpleNamespace

    monkeypatch.setattr(
        connection_status, "_runtime", lambda entry: SimpleNamespace(snapshot=None)
    )
    monkeypatch.setattr(
        connection_status,
        "_fast_status",
        lambda connections, snapshot, key: states["value"],
    )
    assert connection_status.fast_menu_entry(None, "local") == ("local_fast", 0)
    states["value"] = (3, None)
    assert connection_status.fast_menu_entry(None, "local") == ("local_fast_on", 3)
    # RV095B2 F5: on, but nothing read fast (all chosen entities disabled, or
    # no value from the gateway yet): not "on (0/10)".
    states["value"] = (0, None)
    assert connection_status.fast_menu_entry(None, "local") == ("local_fast_none", 0)
    for reason in ("brake", "pause", "hold", "load"):
        states["value"] = (2, reason)
        assert connection_status.fast_menu_entry(None, "local") == (
            f"local_fast_{reason}",
            2,
        )


def test_every_menu_entry_and_note_has_its_translation():
    import json
    from pathlib import Path

    from custom_components.bosch_buderus_heating.local_fast import REASONS

    root = Path(connection_status.__file__).parent
    notes = {
        "load",
        "load_unknown",
        "no_choice",
        "pending",
        "unread",
        "more_local",
        *(f"ignored_{reason}" for reason in REASONS),
    }
    for path in sorted((root / "translations").glob("*.json")):
        step = json.loads(path.read_text(encoding="utf-8"))["options"]["step"]
        menu = step["connection"]["menu_options"]
        for entry in ("on", "none", *connection_status.FAST_MENU_REASONS):
            assert menu[f"local_fast_{entry}"].startswith(menu["local_fast"]), path
        assert "{fast_count}" in menu["local_fast_on"]
        sections = step["local_fast"]["sections"]
        assert set(sections) == notes, path
        assert "{" not in step["local_fast"]["description"], path


@pytest.mark.parametrize(("value", "shown"), [(4.4, "4"), (4.6, "5"), (50.0, "50")])
def test_reads_per_minute_are_whole_numbers(value, shown):
    from custom_components.bosch_buderus_heating.connection_flow import _per_minute

    assert _per_minute(value) == shown


async def test_a_path_not_read_fast_is_named_by_its_local_entity(hass, prepared):
    from custom_components.bosch_buderus_heating.configuration_management import (
        ConfigurationManagement,
    )

    entry, _service, ids = await _plant(
        hass,
        prepared,
        ("000123:a_cloud", MODULATION, False, False),
        ("000123:b_local", MODULATION, True, False),
    )
    management = ConfigurationManagement(hass, entry)
    management.set_local_fast(management.edit("local"), True, [MODULATION, POWER])
    choice = fast_choice(hass, entry, "local")
    assert choice.ignored == {
        MODULATION: (ids["000123:b_local"], "disabled"),
        POWER: (POWER, "no_entity"),
    }


def test_the_notes_of_the_page_and_their_numbers():
    from types import SimpleNamespace

    from custom_components.bosch_buderus_heating.connection_flow import _fast_notes
    from custom_components.bosch_buderus_heating.local_polling.capacity import (
        FastEstimate,
    )

    choice = SimpleNamespace(
        running=True,
        estimate=lambda paths: FastEstimate(9, 17, 50.0, 1),
        candidates={},
        ignored={
            SUPPLY: ("sensor.supply", "not_shown"),
            RETURN: ("sensor.return", "not_shown"),
            POWER: (POWER, "no_entity"),
        },
        pending={STATUS},
        unread=set(),
        more_local={SUPPLY, RETURN},
    )
    notes, placeholders = _fast_notes(choice, [])
    assert notes == [
        "load",
        "no_choice",
        "ignored_no_entity",
        "ignored_not_shown",
        "pending",
        "more_local",
    ]
    assert placeholders["now"] == "9" and placeholders["fast"] == "17"
    assert placeholders["extra"] == "50"
    assert placeholders["ignored_not_shown"] == "sensor.supply, sensor.return"
    assert placeholders["ignored_no_entity"] == POWER
    assert placeholders["pending"] == "1" and placeholders["more_local"] == "2"
    assert placeholders["ignored_disabled"] == ""
    choice = SimpleNamespace(
        running=False,
        estimate=None,
        candidates={"sensor.power": POWER},
        ignored={},
        pending=set(),
        unread=set(),
        more_local=set(),
    )
    assert _fast_notes(choice, [POWER])[0] == ["load_unknown"]
